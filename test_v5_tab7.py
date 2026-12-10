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
            (build / "PhotoScope239.mod").write_bytes(module)
            (package / "bootstrap-local.sh").write_bytes(bootstrap + b"# corrupted\n")
            with self.assertRaisesRegex(ValueError, "integrity"):
                packages.build_photo_scope_update(base, build, root / "corrupt", installer=installer)
            self.assertFalse((root / "corrupt").exists())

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
