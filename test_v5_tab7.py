"""Host-only unit tests for V5.3.0 Tab 7 open-source tooling and tables."""
from pathlib import Path
import hashlib
import importlib.util
import io
import json
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parent
V5_ROOT = REPO_ROOT / "v5-tab7"


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


class V5Tab7Tests(unittest.TestCase):
    def test_v5_tree_layout_and_required_files(self):
        required = [
            "mlv2/core_qemu.c",
            "mlv2/mlv2.h",
            "mlv2/mlv2_sys.h",
            "mlv2/mlv2_guard.c",
            "mlv2/package.py",
            "mods/film_sim_tab7.c",
            "mods/sd_raw_reader.h",
            "mods/film_sim_tab7_data.h",
            "mods/sd_lut_pack.c",
            "mods/shutter_sound.c",
            "mods/perf_fix.c",
            "mods/display_cal.c",
            "mods/cine422.c",
            "mods/safe_reset.c",
            "mods/rear_lcd_60fps.c",
            "mods/wifi_5ghz.c",
            "mods/mods_tab_look_qemu.c",
            "tools/build_tab7.sh",
            "tools/pack_mod_v2.py",
            "tools/gen_data.py",
            "tools/make_tab_icon_zh.py",
            "tools/cube2a6400.py",
            "tools/reset_stock_isp.c",
            "tools/freekb.c",
            "tools/build_color_reset_pkg.py",
            "tools/build_v5_packages.py",
        ]
        for rel in required:
            self.assertTrue((V5_ROOT / rel).is_file(), f"missing {rel}")

    def test_pack_mod_v2_helpers_and_submenu(self):
        pm = load_module("pack_mod_v2", V5_ROOT / "tools" / "pack_mod_v2.py")
        self.assertEqual(pm.fnv1a_32(b""), 0x811C9DC5)
        tmpl, fix = pm.thumb_abs_template(0x15BB5318, 0x25, 12)
        self.assertEqual(len(tmpl), 12)
        self.assertEqual(fix, 8)
        sub = pm.pack_submenu_table([("LUT 快捷鍵", 0, ["長按 MENU", "長按 C1"])], 0, 8, 0x41)
        magic, n_items, bss_off, _, cfg_off = struct.unpack_from("<IBBHI", sub, 0)
        self.assertEqual(magic, pm.SUBMENU_MAGIC)
        self.assertEqual(n_items, 1)
        self.assertEqual(bss_off, 0)
        self.assertEqual(cfg_off, 0x41)
        smod = pm.pack_smod_v2("TestMod", b"\x00\xbf\x00\xbf", on_off=1, bss_size=8)
        self.assertEqual(smod[:4], b"SMOD")

    def test_reviewed_literal_relocations_reject_thumb_branch_table_data(self):
        packer = load_module('photo_relocations', V5_ROOT / 'tools/pack_mod_v2.py')
        allowed = {'libmpr.so': ['0x79dfea7']}
        report = [{'lib': 'libmpr.so', 'value': '0x79dfea7'}]
        packer.check_reloc_allowlist(report, allowed, allowed)
        with self.assertRaises(ValueError):
            packer.check_reloc_allowlist(report, [*allowed, 'libSysDef.so'], allowed)
        for value in ('0x57b0008', '0x57b057b', '0x79dfea6'):
            with self.assertRaises(ValueError):
                packer.check_reloc_allowlist([{'lib': 'libmpr.so', 'value': value}], allowed, allowed)

    def test_gen_data_packs_only(self):
        gd = load_module("gen_data", V5_ROOT / "tools" / "gen_data.py")
        with tempfile.TemporaryDirectory() as td:
            pdir = Path(td) / "lut_packs"
            gd.emit_packs(pdir)
            files = sorted(p.name for p in pdir.glob("*.bin"))
            self.assertEqual(len(files), 4)
            for fn in files:
                blob = (pdir / fn).read_bytes()
                self.assertEqual(len(blob), 40)
                self.assertEqual(blob[:4], b"FSLP")

    def test_cube2a6400_identity_and_demo_pack(self):
        c2a = load_module("cube2a6400", V5_ROOT / "tools" / "cube2a6400.py")
        with tempfile.TemporaryDirectory() as td:
            cube_path = Path(td) / "identity.cube"
            lines = ["TITLE \"Identity\"", "LUT_3D_SIZE 2"]
            for b in (0, 1):
                for g in (0, 1):
                    for r in (0, 1):
                        lines.append(f"{r:.6f} {g:.6f} {b:.6f}")
            cube_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            size, title, domain_min, domain_max, grid = c2a.parse_cube(cube_path)
            self.assertEqual(size, 2)
            self.assertEqual(title, "Identity")
            self.assertEqual(domain_min, [0.0, 0.0, 0.0])
            self.assertEqual(domain_max, [1.0, 1.0, 1.0])
            self.assertEqual(len(grid), 8)
            out_bin = Path(td) / "identity.bin"
            c2a.convert_single_cube(cube_path, out_bin, "IDENTITY")
            blob = out_bin.read_bytes()
            self.assertEqual(len(blob), 1888)
            self.assertEqual(blob[:4], b"FLUT")

    def test_photo_delivery_preserves_existing_installer_and_rejects_auto_on(self):
        packages = load_module("scope_packages", V5_ROOT / "tools/build_v5_packages.py")
        packer = load_module("scope_packer", V5_ROOT / "tools/pack_mod_v2.py")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            base, build = root / "base", root / "build"
            package = base / "local-boot-package"
            (package / "persistent").mkdir(parents=True)
            (build / "loader").mkdir(parents=True)
            (base / "installer.exe").write_bytes(b"unchanged executable")
            originals = {"core.bin": b"old core", "mlv2.req": b"old request",
                         "mlv2_guard_compact.elf": b"old guard", "FilmSimLUT.mod": b"unchanged LUT"}
            buffer = io.BytesIO()
            artifacts = []
            with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
                for name, data in originals.items():
                    entry = tarfile.TarInfo(name)
                    entry.size = len(data)
                    archive.addfile(entry, io.BytesIO(data))
                    artifacts.append({"dest": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()})
            tar_data = buffer.getvalue()
            bootstrap = packages.make_bootstrap_sh('old', hashlib.sha256(tar_data).hexdigest(),
                                                    len(tar_data)).encode()
            bootstrap = re.sub(rb'if test "\$LIBOBJ_REV" = "2019" && test -f "\$STAGE/(?:Photo|Movie)Scope.*?\nfi\n',
                               b'', bootstrap, flags=re.DOTALL)
            (package / "persistent/a6400-film-boot-v15.tar").write_bytes(tar_data)
            (package / "bootstrap-local.sh").write_bytes(bootstrap)
            manifest = {"package_id": "old", "edition": "fixture", "artifacts": artifacts,
                        "boot_tar_sha256": hashlib.sha256(tar_data).hexdigest(), "boot_tar_bytes": len(tar_data),
                        "bootstrap_sha256": hashlib.sha256(bootstrap).hexdigest()}
            (package / "manifest.json").write_text(json.dumps(manifest))
            for name in ("core.bin", "mlv2.req", "mlv2_guard_arm"):
                (build / "loader" / name).write_bytes(b"new " + name.encode())
            module = packer.pack_smod_v2("超宽幅", b"\x00\xbf\x00\xbf", on_off=1, bss_size=8192)
            (build / "PhotoScope239.mod").write_bytes(module)
            destination = packages.build_photo_scope_update(base, build, root / "delivery")
            self.assertEqual((destination / "installer.exe").read_bytes(), b"unchanged executable")
            final_package = destination / "local-boot-package"
            final_manifest = json.loads((final_package / "manifest.json").read_text())
            final_bootstrap = (final_package / "bootstrap-local.sh").read_bytes()
            self.assertEqual(hashlib.sha256(final_bootstrap).hexdigest(), final_manifest["bootstrap_sha256"])
            self.assertIn(b'if test "$LIBOBJ_REV" = "2019"; then', final_bootstrap)
            with tarfile.open(final_package / "persistent/a6400-film-boot-v15.tar") as archive:
                self.assertEqual(archive.extractfile("FilmSimLUT.mod").read(), originals["FilmSimLUT.mod"])
                self.assertEqual(archive.extractfile("PhotoScope239.mod").read(), module)
                self.assertEqual(archive.extractfile("core.bin").read(), b"new core.bin")
            submenu = packer.pack_submenu_table([
                ("構圖輔助", 2, ["2.35:1 參考線", "2.35:1 黑幕", "關閉"])], 0, 128, 1)
            movie = packer.pack_smod_v2("視頻寬銀幕", b"\x00\xbf\x00\xbf", on_off=1, off_off=1,
                                       bss_size=128, flags=44) + submenu
            (build / "MovieScope235.mod").write_bytes(movie)
            combined = packages.build_photo_scope_update(base, build, root / "combined", include_movie=True)
            with tarfile.open(combined / "local-boot-package/persistent/a6400-film-boot-v15.tar") as archive:
                self.assertEqual(archive.extractfile("PhotoScope239.mod").read(), module)
                self.assertEqual(archive.extractfile("MovieScope235.mod").read(), movie)
                self.assertEqual(archive.extractfile("FilmSimLUT.mod").read(), originals["FilmSimLUT.mod"])
            self.assertIn('"$STAGE/MovieScope235.mod"',
                          (combined / "local-boot-package/bootstrap-local.sh").read_text())
            bad_movie = bytearray(movie)
            bad_movie[-139] = 1
            (build / "MovieScope235.mod").write_bytes(bad_movie)
            with self.assertRaisesRegex(ValueError, "initially select OFF"):
                packages.build_photo_scope_update(base, build, root / "invalid-movie", include_movie=True)
            self.assertFalse((root / "invalid-movie").exists())
            (base / "a6400_win_deploy.exe").write_bytes(b"old installer")
            with self.assertRaisesRegex(ValueError, "rebuilt recovery-checked installer"):
                packages.build_photo_scope_update(base, build, root / "missing-installer")
            installer = root / "a6400_win_deploy.exe"
            installer.write_bytes(b"rebuilt installer")
            cli = subprocess.run([sys.executable, str(V5_ROOT / "tools/build_v5_packages.py"),
                                  "--photo-scope-base", str(base), "--photo-scope-build", str(build),
                                  "--photo-scope-out", str(root / "cli-delivery"),
                                  "--windows-installer", str(installer)], capture_output=True, text=True)
            self.assertEqual(cli.returncode, 0, cli.stderr)
            self.assertEqual((root / "cli-delivery/a6400_win_deploy.exe").read_bytes(), installer.read_bytes())
            self.assertEqual((package / "bootstrap-local.sh").read_bytes(), bootstrap)
            with self.assertRaises(ValueError):
                packages.build_photo_scope_update(base, build, destination)
            auto_on = bytearray(module)
            struct.pack_into("<I", auto_on, 8, struct.unpack_from("<I", auto_on, 8)[0] | 8)
            (build / "PhotoScope239.mod").write_bytes(auto_on)
            with self.assertRaisesRegex(ValueError, "default-OFF"):
                packages.build_photo_scope_update(base, build, root / "auto-on", installer=installer)
            self.assertFalse((root / "auto-on").exists())
            diagnostic = packer.pack_smod_v2("照片 2.39:1", b"\x00\xbf\x00\xbf", on_off=1, bss_size=4096)
            (build / "PhotoScope239.mod").write_bytes(diagnostic)
            with self.assertRaisesRegex(ValueError, "default-OFF"):
                packages.build_photo_scope_update(base, build, root / "diagnostic", installer=installer)
            self.assertFalse((root / "diagnostic").exists())
            (build / "PhotoScope239.mod").write_bytes(module)
            (package / "bootstrap-local.sh").write_bytes(bootstrap + b"# corrupted\n")
            with self.assertRaisesRegex(ValueError, "integrity"):
                packages.build_photo_scope_update(base, build, root / "corrupt", installer=installer)
            self.assertFalse((root / "corrupt").exists())

    def test_photo_acceptance_allows_only_pinned_read_only_variants(self):
        acceptance = load_module("acceptance", REPO_ROOT / "integration/tools/photo_scope_239_acceptance.py")
        packer = load_module("scope_packer", V5_ROOT / "tools/pack_mod_v2.py")
        with self.assertRaisesRegex(ValueError, "Only A"):
            acceptance.prepare(None, None, "trace")
        for mode in ("guides", "parse"):
            targets = [0x15AD5058, 0x15AC0F4A]
            if mode == "parse":
                targets.insert(0, 0x075C14A4)
            module = packer.pack_smod_v2("照片 2.39:1", f"diag-{mode}\n".encode().ljust(16, b"\0"),
                                         flags=4, bss_size=4096, on_off=1,
                                         hooks=[(target, b"aa", b"bb", 0) for target in targets])
            with self.assertRaisesRegex(ValueError, "digest"):
                acceptance.check_module(mode, module)
            with patch.dict(acceptance.MODES, {mode: ("test", acceptance.digest(module))}):
                acceptance.check_module(mode, module)
                with self.assertRaisesRegex(ValueError, "digest"):
                    acceptance.check_module("parse" if mode == "guides" else "guides", module)
                with self.assertRaisesRegex(ValueError, "digest"):
                    acceptance.check_module(mode, module + b"changed")
            invalid = [module + marker for marker in (b"jpeg-cropped", b"/proc/self/pagemap", b"photo239-443.once")]
            for offset, value in ((8, 12), (52, 8192), (64, 0), (68, 0)):
                invalid.append(module[:offset] + struct.pack("<I", value) + module[offset + 4:])
            for changed in invalid:
                with patch.dict(acceptance.MODES, {mode: ("test", acceptance.digest(changed))}):
                    with self.assertRaisesRegex(ValueError, "identity"):
                        acceptance.check_module(mode, changed)

    def test_photo_acceptance_requires_exact_boot_identity(self):
        acceptance = load_module("acceptance", REPO_ROOT / "integration/tools/photo_scope_239_acceptance.py")
        old_hash, new_hash = "a" * 64, "b" * 64
        old_id = f"package={old_hash[:16]} ".encode()
        new_id = f"package={new_hash[:16]} ".encode()
        original = f"BUNDLE_SHA={old_hash}\nBUNDLE_BYTES=123\n".encode() + old_id * 2
        expected = f"BUNDLE_SHA={new_hash}\nBUNDLE_BYTES=90\n".encode() + new_id * 2
        self.assertEqual(acceptance.replace_boot(original, old_hash, 123, new_hash, 90), expected)
        for bad in (original + old_id, original[:-1], original + b"BUNDLE_BYTES=123\n",
                    original + old_hash.encode(), original.replace(b"123", b"1234")):
            with self.assertRaises(ValueError):
                acceptance.replace_boot(bad, old_hash, 123, new_hash, 90)

    def test_photo_acceptance_rejects_wrong_input_and_existing_destination(self):
        acceptance = load_module("acceptance", REPO_ROOT / "integration/tools/photo_scope_239_acceptance.py")
        with self.assertRaisesRegex(ValueError, "input digest"):
            acceptance.checked_archive(Path(__file__), acceptance.BASE_SHA)
        with self.assertRaisesRegex(ValueError, "input digest"):
            acceptance.prepare_copy(Path(__file__), None)
        with self.assertRaisesRegex(ValueError, "Only A"):
            acceptance.prepare(None, None, "copy")
        with self.assertRaises(FileExistsError):
            acceptance.build(None, None, REPO_ROOT)

    def test_copy_candidate_pairs_the_boot_tested_core_and_module_with_original_installer(self):
        acceptance = load_module('acceptance', REPO_ROOT / 'integration/tools/photo_scope_239_acceptance.py')
        root = REPO_ROOT / 'artifacts/test-reports'
        guides = root / 'guides-combo-457/recovery-A/A6400-444-A-guides-Controlled.zip'
        review = root / 'scope-offline-460/PhotoScope239-460-OFFLINE-REVIEW-NOT-INSTALLER.zip'
        if not guides.is_file():
            guides = Path('/inputs') / guides.name
        if not review.is_file():
            review = Path('/review') / review.name
        if not guides.is_file() or not review.is_file():
            self.skipTest('Pinned 444 A and 460 review archives unavailable')
        with self.assertRaisesRegex(ValueError, 'input digest'):
            acceptance.prepare_copy(guides, guides)
        with zipfile.ZipFile(guides) as archive:
            original = {name.split('/', 1)[1]: archive.read(name) for name in archive.namelist()}
        with zipfile.ZipFile(review) as archive:
            tested = {'core.bin': archive.read('build-copy10/loader/core.bin'),
                      'PhotoScope239.mod': archive.read('build-copy10/PhotoScope239.copy.smod-test')}
        files = acceptance.prepare_copy(guides, review)
        changed = {name for name in original if original[name] != files[name]}
        self.assertEqual(set(original), set(files))
        self.assertEqual(changed, {acceptance.BOOT, acceptance.BUNDLE, acceptance.MANIFEST,
                                   acceptance.NOTE, acceptance.SUMS})
        manifest = json.loads(files[acceptance.MANIFEST])
        self.assertEqual(manifest['package_id'], '70f26e335c67d07f')
        self.assertEqual(manifest['boot_tar_sha256'], acceptance.digest(files[acceptance.BUNDLE]))
        self.assertEqual(manifest['bootstrap_sha256'], acceptance.digest(files[acceptance.BOOT]))
        self.assertFalse(manifest['hardware_verified'])
        self.assertEqual(manifest['diagnostic_mode'], 'copy')
        self.assertNotIn(b'7817c2f5c288c090', files[acceptance.BOOT])
        with tarfile.open(fileobj=io.BytesIO(original[acceptance.BUNDLE]), mode='r:gz') as previous, \
                tarfile.open(fileobj=io.BytesIO(files[acceptance.BUNDLE]), mode='r:gz') as candidate:
            self.assertEqual(candidate.getnames(), previous.getnames())
            self.assertEqual(len(candidate.getnames()), 25)
            for entry in manifest['artifacts']:
                name = entry['dest']
                data = candidate.extractfile(name).read()
                self.assertEqual(data, tested.get(name, previous.extractfile(name).read()))
                self.assertEqual((entry['size'], entry['sha256']), (len(data), acceptance.digest(data)))
        with patch.object(acceptance.gzip, 'compress', return_value=bytes(32)):
            with self.assertRaisesRegex(ValueError, 'tested copy10 bytes'):
                acceptance.prepare_copy(guides, review)

    def test_guides_combo_only_adds_pinned_movie_to_the_display_only_base(self):
        acceptance = load_module('acceptance', REPO_ROOT / 'integration/tools/photo_scope_239_acceptance.py')
        root = REPO_ROOT / 'artifacts/test-reports/scope-acceptance-444/candidates'
        guides = root / 'A6400-444-A-guides-Controlled.zip'
        previous = root.parent.parent / 'scope-review-438/A6400-PhotoMovieScope-Offline-20261212-Candidate.zip'
        if not guides.is_file() or not previous.is_file():
            guides = Path('/inputs') / guides.name
            previous = Path('/inputs') / previous.name
        if not guides.is_file() or not previous.is_file():
            self.skipTest('Pinned 444 and 438 archives unavailable')

        def components(data):
            with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as archive:
                return {member.name: (member.mode, archive.extractfile(member).read()) for member in archive}

        def inventory(path):
            with zipfile.ZipFile(path) as archive:
                return {name.split('/', 1)[1]: archive.read(name) for name in archive.namelist()}

        original = inventory(guides)
        old = components(original[acceptance.BUNDLE])
        movie = components(inventory(previous)[acceptance.BUNDLE])[acceptance.MOVIE][1]
        with self.assertRaisesRegex(ValueError, 'movie module digest'):
            acceptance.prepare_guides_combo(guides, movie + b'changed')
        with self.assertRaisesRegex(ValueError, 'input digest'):
            acceptance.prepare_guides_combo(previous, movie)
        files = acceptance.prepare_guides_combo(guides, movie)
        compress = acceptance.gzip.compress

        def alternate_header(data, **options):
            compressed = compress(data, **options)
            return compressed[:9] + b'\xff' + compressed[10:]

        with patch.object(acceptance.gzip, 'compress', alternate_header):
            self.assertEqual(acceptance.prepare_guides_combo(guides, movie), files)
        self.assertEqual(set(files), set(original))
        for name in acceptance.REQUIRED - {acceptance.NOTE, acceptance.MANIFEST, acceptance.BUNDLE, acceptance.BOOT}:
            self.assertEqual(files[name], original[name])
        self.assertEqual(components(files[acceptance.BUNDLE]), old | {acceptance.MOVIE: (0o644, movie)})
        manifest = json.loads(files[acceptance.MANIFEST])
        self.assertEqual(manifest['package_id'], acceptance.digest(files[acceptance.BUNDLE])[:16])
        self.assertEqual(manifest['bootstrap_sha256'], acceptance.digest(files[acceptance.BOOT]))
        self.assertFalse(manifest['hardware_verified'])
        self.assertEqual(len(manifest['artifacts']), 26)
        self.assertEqual(files[acceptance.BOOT].count(b'stage_MovieScope235'), 1)
        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder)
            acceptance.write_candidate(destination, acceptance.COMBO, files)
            acceptance.verify_candidate(destination, acceptance.COMBO, files)
            with self.assertRaises(FileExistsError):
                acceptance.write_candidate(destination, acceptance.COMBO, files)
            with self.assertRaisesRegex(ValueError, 'Mismatched'):
                acceptance.verify_candidate(destination, acceptance.COMBO, original)

    @unittest.skipUnless(shutil.which("sh"), "POSIX shell unavailable")
    def test_installer_rollback_removes_hook_and_preserves_other_preload_entries(self):
        deploy = load_module("scope_rollback", REPO_ROOT / "tools/pmca_deploy_v3_clite.py")
        for another_hook in (False, True):
            with self.subTest(another_hook=another_hook), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / "etc").mkdir()
                (root / "tmp").mkdir()
                preload = root / "etc/ld.so.preload"
                preload.write_text("/etc/a6400-autoexec.so\n" + ("/etc/other.so\n" if another_hook else ""))
                for name in ("etc/a6400-autoexec.so", "tmp/autoexec.sh", "tmp/a6400-film-boot-v15.tar"):
                    (root / name).write_text("fixture")
                steps = [re.sub(r"/(etc|tmp)/", lambda match: f"{root}/{match[1]}/", step)
                         .replace("/bin/busybox ", "") for step in deploy.build_rollback_steps()]
                result = subprocess.run(["sh", "-e", "-c", "\n".join(steps)], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                for name in ("etc/a6400-autoexec.so", "tmp/autoexec.sh", "tmp/a6400-film-boot-v15.tar"):
                    self.assertFalse((root / name).exists())
                if another_hook:
                    self.assertEqual(preload.read_text(), "/etc/other.so\n")
                else:
                    self.assertFalse(preload.exists())


if __name__ == "__main__":
    unittest.main()
