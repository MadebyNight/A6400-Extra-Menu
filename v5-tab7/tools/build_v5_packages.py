#!/usr/bin/env python3
"""Build standalone Windows WSL2 One-Click Installer ZIP for Sony A6400 (FW 2.00):
Tab 7 Chinese Mods Menu (mlv2) + Native Transparent ViewCreativeStyle LUT + V4.3 3-Sound Shutter.

Reuses the proven A6400-Extra-Menu WSL2 offline deployer (Alpine Linux + Sony-PMCA-RE + usbipd-win)
without modifying bionz-x-research or A6400-Extra-Menu.
"""
import hashlib
import io
import json
import os
import re
import shutil
import struct
import sys
import tarfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
V5_ROOT = TOOLS_DIR.parent
REPO_ROOT = V5_ROOT.parent
MODS_OUT = Path(os.environ.get("OUT_DIR", str(V5_ROOT / "build")))
MLV2_OUT = MODS_OUT / "mlv2"
EXTRA_REPO = REPO_ROOT
WSL_OFFLINE_ZIP = Path(os.environ["WSL_BASE_ZIP"]) if os.environ.get("WSL_BASE_ZIP") else None
PCM_DIR = Path(os.environ.get("ASSETS_DIR", str(REPO_ROOT / "assets")))

PKG_NAME = "A6400-Tab7-LUT-3Sound-WSL2-OneClick"
DIST_BASE = Path(os.environ.get("DIST_DIR", str(MODS_OUT / "dist")))
DIST_ROOT = DIST_BASE / PKG_NAME
DIST_ZIP = DIST_BASE / f"{PKG_NAME}.zip"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def build_photo_scope_update(base: Path, build: Path, destination: Path, *, include_movie: bool = False,
                             installer: Path | None = None) -> Path:
    """Update an existing installer while preserving its other modules and tools."""
    if destination.exists():
        raise ValueError("Choose a new delivery directory")
    if (base / "a6400_win_deploy.exe").exists() and (installer is None or not installer.is_file()):
        raise ValueError("Windows delivery requires the rebuilt recovery-checked installer")
    package = base / "local-boot-package"
    manifest = json.loads((package / "manifest.json").read_text(encoding="utf-8"))
    original_tar = (package / "persistent/a6400-film-boot-v15.tar").read_bytes()
    bootstrap = (package / "bootstrap-local.sh").read_bytes()
    if (sha256_bytes(original_tar) != manifest["boot_tar_sha256"] or
            len(original_tar) != manifest["boot_tar_bytes"] or
            sha256_bytes(bootstrap) != manifest["bootstrap_sha256"]):
        raise ValueError("Base package integrity check failed")
    replacements = {
        "core.bin": (build / "loader/core.bin").read_bytes(),
        "mlv2.req": (build / "loader/mlv2.req").read_bytes(),
        "mlv2_guard_compact.elf": (build / "loader/mlv2_guard_arm").read_bytes(),
        "PhotoScope239.mod": (build / "PhotoScope239.mod").read_bytes(),
    }
    if "freekb.elf" in {entry["dest"] for entry in manifest["artifacts"]}:
        replacements["freekb.elf"] = (build / "freekb.elf").read_bytes()
    module = replacements["PhotoScope239.mod"]
    if (len(module) < 68 or struct.unpack_from("<2I", module) != (0x444F4D53, 2) or
            struct.unpack_from("<I", module, 8)[0] & 8 or
            module[12:44].split(b"\0")[0].decode("utf-8") != "超宽幅"):
        raise ValueError("PhotoScope239 delivery must use the default-OFF 超宽幅 module")
    added_modules = {"PhotoScope239.mod"}
    if include_movie:
        movie = (build / "MovieScope235.mod").read_bytes()
        if (len(movie) < 220 or struct.unpack_from("<2I", movie) != (0x444F4D53, 2) or
                struct.unpack_from("<I", movie, 8)[0] != 44 or
                movie[12:44].split(b"\0")[0].decode("utf-8") != "視頻寬銀幕" or
                struct.unpack_from("<IBB", movie, len(movie) - 152) != (0x554E4D53, 1, 0) or
                movie[-140:-138] != b"\x03\x02"):
            raise ValueError("MovieScope235 delivery must restore a saved mode and initially select OFF")
        replacements["MovieScope235.mod"] = movie
        added_modules.add("MovieScope235.mod")
    known = {entry["dest"]: entry for entry in manifest["artifacts"]}
    output = io.BytesIO()
    artifacts = []
    with tarfile.open(fileobj=io.BytesIO(original_tar), mode="r:*") as source, \
            tarfile.open(fileobj=output, mode="w:gz", format=tarfile.USTAR_FORMAT) as target:
        members = source.getmembers()
        names = [entry.name for entry in members]
        if len(names) != len(set(names)) or set(names) != set(known):
            raise ValueError("Base archive differs from its manifest")
        for entry in members:
            if not entry.isfile() or entry.name.startswith("/") or ".." in Path(entry.name).parts:
                raise ValueError("Unsafe base archive member")
            data = source.extractfile(entry).read()
            if len(data) != known[entry.name]["size"] or sha256_bytes(data) != known[entry.name]["sha256"]:
                raise ValueError(f"Base artifact integrity check failed for {entry.name}")
            data = replacements.pop(entry.name, data)
            entry.size = len(data)
            target.addfile(entry, io.BytesIO(data))
            artifacts.append({**known[entry.name], "size": len(data), "sha256": sha256_bytes(data)})
        if set(replacements) != added_modules:
            raise ValueError("Base installer is missing required Mod Loader artifacts")
        for name in sorted(added_modules):
            payload = replacements[name]
            entry = tarfile.TarInfo(name)
            entry.size, entry.mode, entry.mtime = len(payload), 0o644, 1764200000
            target.addfile(entry, io.BytesIO(payload))
            artifacts.append({"dest": entry.name, "size": len(payload), "mode": entry.mode,
                              "role": "mod_2019", "sha256": sha256_bytes(payload)})
    data = output.getvalue()
    tar_hash = sha256_bytes(data)
    text = harden_bootstrap(bootstrap.decode("utf-8"))
    for field, value in (("BUNDLE_SHA", tar_hash), ("BUNDLE_BYTES", str(len(data)))):
        text, count = re.subn(rf"^{field}=[^\n]+$", f"{field}={value}", text, flags=re.MULTILINE)
        if count != 1:
            raise ValueError(f"Base bootstrap has no unique {field}")
    anchor = 'if test "$LIBOBJ_REV" = "2019" || test "$LIBOBJ_REV" = "2021"; then'
    if text.count(anchor) != 1 or "PhotoScope239.mod" in text:
        raise ValueError("Unrecognized base module staging")
    staging = ''.join(f'    "$BB" cp "$STAGE/{name}" "$RAM/mods/{name}" || fail stage_{name.split(".")[0]}\n'
                      for name in sorted(added_modules))
    text = text.replace(anchor, 'if test "$LIBOBJ_REV" = "2019"; then\n' + staging + 'fi\n' + anchor)
    text = text.replace(manifest["package_id"], tar_hash[:16])
    edition = "+PhotoScope239-MovieScope235" if include_movie else "+PhotoScope239-Safety"
    manifest.update(package_id=tar_hash[:16], edition=manifest["edition"] + edition,
                    built_utc=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    base_boot_tar_sha256=manifest["boot_tar_sha256"],
                    boot_tar_sha256=tar_hash, boot_tar_bytes=len(data),
                    bootstrap_sha256=sha256_bytes(text.encode("utf-8")), artifacts=artifacts)
    shutil.copytree(base, destination)
    if installer is not None:
        shutil.copyfile(installer, destination / "a6400_win_deploy.exe")
    tools = destination / "tools"
    tools.mkdir(exist_ok=True)
    (tools / "pmca_deploy_v3_clite.py").write_text(
        patch_pmca_deployer((REPO_ROOT / "tools/pmca_deploy_v3_clite.py").read_text(encoding="utf-8")),
        encoding="utf-8")
    package = destination / "local-boot-package"
    (package / "persistent/a6400-film-boot-v15.tar").write_bytes(data)
    (package / "bootstrap-local.sh").write_bytes(text.encode("utf-8"))
    (package / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    sums = [f"{sha256_bytes(path.read_bytes())}  {path.relative_to(destination).as_posix()}"
            for path in sorted(destination.rglob("*")) if path.is_file() and path.name != "SHA256SUMS.txt"]
    (destination / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="utf-8")
    return destination


def build_boot_tar_gz() -> tuple[bytes, list[dict]]:
    """Build gzip-compressed a6400-film-boot-v15.tar (~110 KB) with universal 2019+2021 FW 2.00 support."""
    pcm_dir = PCM_DIR
    for fn in ("a6400-charo-connect.pcm", "a6400-charo-shutter.pcm", "a6400-charo-push.pcm"):
        if not (pcm_dir / fn).exists():
            raise SystemExit(f"Missing {pcm_dir / fn}; supply 24 kHz Sony SDS ADPCM PCMs via ASSETS_DIR=/path/to/pcm_dir")
    files_to_pack = [
        ("mlv2_guard_compact.elf", MLV2_OUT / "mlv2_guard_compact.elf", 0o755, "guard"),
        ("freekb.elf", MODS_OUT / "freekb.elf", 0o755, "helper"),
        ("mlv2.req", MLV2_OUT / "mlv2.req", 0o644, "request"),
        ("core.bin", MLV2_OUT / "core.bin", 0o644, "core"),
        ("FilmSimLUT.mod", MODS_OUT / "FilmSimLUT.mod", 0o644, "mod"),
        ("SD_LUT_Pack.mod", MODS_OUT / "SD_LUT_Pack.mod", 0o644, "mod"),
        ("RearLcd60fps.mod", MODS_OUT / "RearLcd60fps.mod", 0o644, "mod"),
        ("Wifi5GHz.mod", MODS_OUT / "Wifi5GHz.mod", 0o644, "mod"),
        ("DisplayCal.mod", MODS_OUT / "DisplayCal.mod", 0o644, "mod"),
        ("PhotoScope239.mod", MODS_OUT / "PhotoScope239.mod", 0o644, "mod_2019"),
        ("MovieScope235.mod", MODS_OUT / "MovieScope235.mod", 0o644, "mod_2019"),
        ("ModsTabLook_2019.mod", MODS_OUT / "ModsTabLook_qemu.mod", 0o644, "mod_2019"),
        ("ModsTabLook_2021.mod", MODS_OUT / "release" / "ModsTabLook_2021.mod", 0o644, "mod_2021"),
        ("Cine422.mod", MODS_OUT / "Cine422.mod", 0o644, "mod"),
        ("SafeReset.mod", MODS_OUT / "SafeReset.mod", 0o644, "mod"),
        ("ShutterSound_2019.mod", MODS_OUT / "release" / "ShutterSound_2019.mod", 0o644, "mod_2019"),
        ("ShutterSound_2021.mod", MODS_OUT / "release" / "ShutterSound_2021.mod", 0o644, "mod_2021"),
        ("PerfFix_2019.mod", MODS_OUT / "release" / "PerfFix_2019.mod", 0o644, "mod_2019"),
        ("PerfFix_2021.mod", MODS_OUT / "release" / "PerfFix_2021.mod", 0o644, "mod_2021"),
        ("SilentShutterUnlock_2019.mod", MODS_OUT / "release" / "SilentShutterUnlock_2019.mod", 0o644, "mod_2019"),
        ("SilentShutterUnlock_2021.mod", MODS_OUT / "release" / "SilentShutterUnlock_2021.mod", 0o644, "mod_2021"),
        ("DoubleExp_2019.mod", MODS_OUT / "release" / "DoubleExp_2019.mod", 0o644, "mod_2019"),
        ("DoubleExp_2021.mod", MODS_OUT / "release" / "DoubleExp_2021.mod", 0o644, "mod_2021"),
        ("LutSwipe_2019.mod", MODS_OUT / "release" / "LutSwipe_2019.mod", 0o644, "mod_2019"),
        ("LutSwipe_2021.mod", MODS_OUT / "release" / "LutSwipe_2021.mod", 0o644, "mod_2021"),
        ("FocusBracket_2019.mod", MODS_OUT / "release" / "FocusBracket_2019.mod", 0o644, "mod_2019"),
        ("FocusBracket_2021.mod", MODS_OUT / "release" / "FocusBracket_2021.mod", 0o644, "mod_2021"),
        ("dexp_worker.elf", MODS_OUT / "dexp_worker.elf", 0o755, "helper"),
        ("pcm/a6400-charo-connect.pcm", pcm_dir / "a6400-charo-connect.pcm", 0o644, "pcm"),
        ("pcm/a6400-charo-shutter.pcm", pcm_dir / "a6400-charo-shutter.pcm", 0o644, "pcm"),
        ("pcm/a6400-charo-push.pcm", pcm_dir / "a6400-charo-push.pcm", 0o644, "pcm"),
    ]
    lut_packs_dir = MODS_OUT / "lut_packs"
    for p in sorted(lut_packs_dir.glob("*.bin")):
        files_to_pack.append((f"lut_packs/{p.name}", p, 0o644, "lut_pack"))

    buf = io.BytesIO()
    artifacts = []
    with tarfile.open(fileobj=buf, mode="w:gz", format=tarfile.USTAR_FORMAT, compresslevel=9) as tf:
        seen_dirs: set[str] = set()
        for arcname, src_path, mode, role in files_to_pack:
            if "/" in arcname:
                parent = arcname.rsplit("/", 1)[0]
                if parent not in seen_dirs:
                    seen_dirs.add(parent)
                    td = tarfile.TarInfo(name=parent)
                    td.type = tarfile.DIRTYPE
                    td.mode = 0o755
                    td.uid = 0
                    td.gid = 0
                    td.mtime = 1764200000
                    tf.addfile(td)
            data = src_path.read_bytes()
            ti = tarfile.TarInfo(name=arcname)
            ti.size = len(data)
            ti.mode = mode
            ti.uid = 0
            ti.gid = 0
            ti.mtime = 1764200000
            tf.addfile(ti, io.BytesIO(data))
            artifacts.append({
                "dest": arcname,
                "mode": mode,
                "role": role,
                "size": len(data),
                "sha256": sha256_bytes(data),
            })
    return buf.getvalue(), artifacts


def harden_bootstrap(text: str) -> str:
    """Apply the same startup safety checks to the template and preserved installers."""
    extract = '"$BB" tar -xzf "$SOURCE" -C "$STAGE" || fail tar_extract\n'
    staging = '# Stage core.bin + universal mods'
    if text.count(extract) != 1 or text.count(staging) != 1:
        raise ValueError("Unrecognized bootstrap staging boundaries")
    begin = text.index(extract) + len(extract)
    end = text.index(staging, begin)
    text = text[:begin] + '''
# A failed or unavailable SD reader must never enable injection.
"$BB" chmod 700 "$STAGE/freekb.elf" || fail sd_guard_permissions
_sdg_out=$("$STAGE/freekb.elf" --sd-guard 2>&1)
_sdg_rc=$?
log "TAB7_MLV2_SD_GUARD rc=$_sdg_rc out=$_sdg_out"
case "$_sdg_rc" in
    0) ;;
    10|11)
        log "TAB7_MLV2_SKIP reason=sd_guard code=$_sdg_rc"
        "$BB" rm -rf "$STAGE" 2>/dev/null || true
        exit 0 ;;
    *) fail sd_guard_error ;;
esac
if disabled; then exit 0; fi

''' + text[end:]
    marker = '# Persist the attempt before injection.'
    begin = text.index(marker if marker in text else '# V5.1 Boot Guard')
    end = text.index('# Run guarded ptrace install', begin)
    text = text[:begin] + '''# Persist the attempt before injection. Two incomplete attempts disable loading.
_gc=0
if test -e "$GUARD"; then
    test -f "$GUARD" && test ! -L "$GUARD" || fail boot_guard_type
    _raw=$("$BB" cat "$GUARD") || fail boot_guard_read
    case "$_raw" in
        [0-9]|[0-9][0-9]) _gc=$_raw ;;
        *) fail boot_guard_invalid ;;
    esac
fi
if test "$_gc" -ge 2; then
    log "TAB7_MLV2_BOOT_GUARD_TRIPPED fails=$_gc"
    "$BB" rm -rf "$STAGE" 2>/dev/null || true
    exit 0
fi
test ! -L "$GUARD.new" || fail boot_guard_type
echo $((_gc + 1)) > "$GUARD.new" || fail boot_guard_write
"$BB" sync || fail boot_guard_sync
test "$("$BB" cat "$GUARD.new")" = "$((_gc + 1))" || fail boot_guard_verify
"$BB" mv "$GUARD.new" "$GUARD" || fail boot_guard_commit
"$BB" sync || fail boot_guard_sync
test "$("$BB" cat "$GUARD")" = "$((_gc + 1))" || fail boot_guard_verify
_guard_armed=1
log "TAB7_MLV2_BOOT_GUARD_ARMED try=$((_gc + 1))"
if disabled; then exit 0; fi

''' + text[end:]
    return text


def make_bootstrap_sh(pkg_id: str, tar_sha256: str, tar_bytes: int) -> str:
    return harden_bootstrap(f"""#!/bin/sh
# Sony A6400 Tab 7 (mlv2) + Native Transparent ViewCreativeStyle LUT + V4.3 3-Sound Shutter
# Universal for BOTH ILCE-6400 FW 2.00 (2019 early rev & 2021 factory rev)!
# Persistent RAM boot script installed as /tmp/autoexec.sh (invoked by /etc/a6400-autoexec.so).
# Zero SD writes, zero runtime flash bloat; remove via --rollback or /tmp/disable_hook.
set -u
umask 077
export PATH=/usr/bin:/bin:/sbin:/usr/sbin
BB=/bin/busybox
RAM=/tmp_bt
SOURCE=/tmp/a6400-film-boot-v15.tar
STAGE=$RAM/mlv2_stage
BOOTLOG=$RAM/a6400-film-boot.log
PERSISTLOG=/tmp/a6400-film-boot.log
GUARD=/tmp/a6400-boot.guard
BUNDLE_SHA={tar_sha256}
BUNDLE_BYTES={tar_bytes}

disabled() {{
    test -e /tmp/disable_hook || test -e /tmp/a6400-mlv2.disable || test -e "$RAM/a6400-film.DISABLE" || test -e "$RAM/mlv2.DISABLE"
}}

if disabled; then
    exit 0
fi

# Ensure /tmp_bt exists and is a writable 4 MB tmpfs (safe headroom for mlv2 + 3 V4.3 PCMs).
test -d "$RAM" && test ! -L "$RAM" || exit 1
if "$BB" grep -q " $RAM tmpfs " /proc/mounts 2>/dev/null; then
    "$BB" mount -o remount,size=4096k "$RAM" 2>/dev/null || true
else
    "$BB" mount -t tmpfs -o size=4096k tmpfs "$RAM" || exit 1
fi

# Prevent duplicate boot execution
if ! "$BB" mkdir "$RAM/mlv2-boot.lock" 2>/dev/null; then
    exit 0
fi

# Reset persistent boot log (~1 KB max) so --diag can read last cold-boot log after rebooting to service mode.
: > "$PERSISTLOG" 2>/dev/null || true

log() {{
    echo "$1" >> "$BOOTLOG" 2>/dev/null || true
    echo "$1" >> "$PERSISTLOG" 2>/dev/null || true
}}

exec >> "$BOOTLOG" 2>&1 || exit 1
log "TAB7_MLV2_BOOT_BEGIN package={pkg_id} pid=$$"

fail() {{
    log "TAB7_MLV2_BOOT_FAIL stage=$1"
    "$BB" rm -rf "$STAGE" 2>/dev/null || true
    exit 1
}}

hash_is() {{
    test -f "$1" && test ! -L "$1" || return 1
    if _h=$("$BB" sha256sum "$1" 2>/dev/null); then
        test "${{_h%% *}}" = "$2"
        return $?
    fi
    _h=$(/usr/bin/openssl dgst -sha256 "$1" 2>/dev/null) || return 1
    test "${{_h##* }}" = "$2"
}}

# Verify persistent bundle integrity before touching RAM
hash_is "$SOURCE" "$BUNDLE_SHA" || fail bundle_sha_mismatch
_sz=$("$BB" wc -c < "$SOURCE") || fail bundle_size_read
set -- $_sz
test "$#" = 1 && test "$1" = "$BUNDLE_BYTES" || fail bundle_size_mismatch

# Extract bundle early into /tmp_bt RAM so freekb.elf --filesize replaces 53 MB of wc -c eMMC reads!
"$BB" rm -rf "$STAGE"
"$BB" mkdir -p "$STAGE" "$RAM/mlv2" "$RAM/mods" || fail mkdir_stage
"$BB" ln -sf "$RAM/mods/film_sim_live.log" "$RAM/a6400-film-capture.runtime.log" 2>/dev/null || true
"$BB" ln -sf "$RAM/mods/mod_loader.log" "$RAM/a6400-film-capture.manifest" 2>/dev/null || true
"$BB" ln -sf "$RAM/mods/shutter_sound.log" "$RAM/a6400-film-capture.job.log" 2>/dev/null || true
"$BB" tar -xzf "$SOURCE" -C "$STAGE" || fail tar_extract
"$BB" chmod 700 "$STAGE/freekb.elf" 2>/dev/null || true

# Log viewUnified2.so size via 0.05 ms stat() (2019 = 11530552 B, 2021 = 11530508 B).
VU_SZ=$("$STAGE/freekb.elf" --filesize /usr/lib/viewUnified2.so 2>/dev/null || echo 0)
set -- $VU_SZ
VU_SZ=${{1:-0}}
log "TAB7_MLV2_VU sz=$VU_SZ"

detect_libobj_rev() {{
    _lsz="${{1:-0}}"
    if test "$_lsz" = "20862756"; then
        echo "2021"
        return 0
    fi
    if test "$_lsz" = "20860436"; then
        echo "2019"
        return 0
    fi
    # Fallback: probe 4 KB block #1949 (<1 ms) for 2021 (0x79d4b6, off 1206) or 2019 (0x79d526, off 1318)
    _sig21=$("$BB" dd if=/usr/lib/libObj.so bs=4096 skip=1949 count=1 2>/dev/null | "$BB" dd bs=1 skip=1206 count=4 2>/dev/null | "$BB" od -tx1 2>/dev/null || true)
    case "$_sig21" in
        *f8*b5*00*af*) echo "2021"; return 0 ;;
    esac
    _sig19=$("$BB" dd if=/usr/lib/libObj.so bs=4096 skip=1949 count=1 2>/dev/null | "$BB" dd bs=1 skip=1318 count=4 2>/dev/null | "$BB" od -tx1 2>/dev/null || true)
    case "$_sig19" in
        *f8*b5*00*af*) echo "2019"; return 0 ;;
    esac
    # Unknown future libObj.so rev: still load universal FilmSimLUT.mod (zero libObj deps!) safely!
    echo "unknown"
}}

LIBOBJ_SZ=$("$STAGE/freekb.elf" --filesize /usr/lib/libObj.so 2>/dev/null || echo 0)
set -- $LIBOBJ_SZ
LIBOBJ_SZ=${{1:-0}}
LIBOBJ_REV=$(detect_libobj_rev "$LIBOBJ_SZ")
log "TAB7_MLV2_LIBOBJ rev=$LIBOBJ_REV sz=$LIBOBJ_SZ"
if test -f /tmp/a6400-lut-last.log; then
    _ll=""
    while IFS= read -r _ln; do
        _ll="${{_ll}}${{_ln}}|"
    done < /tmp/a6400-lut-last.log 2>/dev/null || true
    log "PREV_LUT_LOG $_ll"
fi

# Reclaim obsolete legacy V3c/compat backup duplicates on tiny nflasha10 (~424 KB) safely
# (never touches /tmp/images/*.ltt, /etc/a6400-autoexec.so, or active /tmp/a6400-film-boot-v15.tar).
"$BB" rm -f /tmp/a6400-film-boot-v15.tar.pre-* /tmp/a6400-autoexec.so.pre-* /tmp/autoexec.sh.pre-* 2>/dev/null || true

# Wait up to 120s for im.elf and required Sony shared libraries to finish mapping
find_im_pid() {{
    for _p in /proc/[0-9]*; do
        if test -r "$_p/comm"; then
            _c=$("$BB" cat "$_p/comm" 2>/dev/null || true)
            if test "$_c" = "im.elf"; then
                echo "${{_p#/proc/}}"
                return 0
            fi
        fi
    done
    return 1
}}

_rem=120
IMP=""
while test "$_rem" -gt 0; do
    if disabled; then log "TAB7_MLV2_BOOT_DISABLED"; exit 0; fi
    IMP=$(find_im_pid || true)
    if test -n "$IMP" &&
       "$BB" grep -q '/libtestcmd\.so$' "/proc/$IMP/maps" 2>/dev/null &&
       "$BB" grep -q '/viewUnified2\.so$' "/proc/$IMP/maps" 2>/dev/null &&
       "$BB" grep -q '/libObj\.so$' "/proc/$IMP/maps" 2>/dev/null; then
        break
    fi
    if test $((_rem % 15)) -eq 0; then
        log "TAB7_MLV2_WAIT rem=$_rem imp=${{IMP:-none}}"
    fi
    _rem=$((_rem - 1))
    "$BB" sleep 1
done
test -n "$IMP" || fail wait_im_timeout
log "TAB7_MLV2_IM_READY pid=$IMP rem=$_rem"
if test "$_rem" -lt 120; then
    "$BB" sleep 1
fi

# V5.4 Option A SD-Card Pull-to-Stop + A6400_OFF Emergency Killswitch (100% read-only raw block reader)
_sdg_out=$("$STAGE/freekb.elf" --sd-guard 2>&1)
_sdg_rc=$?
log "TAB7_MLV2_SD_GUARD rc=$_sdg_rc out=$_sdg_out"
if test "$_sdg_rc" = "11"; then
    log "TAB7_MLV2_SKIP reason=no_sd_card (Option A pull-to-stop; insert SD card to enable Tab 7)"
    "$BB" rm -rf "$STAGE" 2>/dev/null || true
    exit 0
fi
if test "$_sdg_rc" = "10"; then
    log "TAB7_MLV2_SKIP reason=sd_killswitch_file (A6400_OFF detected in SD root)"
    "$BB" rm -rf "$STAGE" 2>/dev/null || true
    exit 0
fi

# V5.4.4 SD WAV Shutter Sound Boot Scanner (scans /SOUNDS/*.wav -> 24kHz Sony SDS ADPCM, max 5)
_wav_out=$("$STAGE/freekb.elf" --scan-wav "$RAM/mods" 2>&1 || true)
log "TAB7_MLV2_SD_WAV $_wav_out"

# Stage core.bin + universal mods + detected 2019/2021 libObj mods + PCMs + LUT packs
"$BB" cp "$STAGE/core.bin" "$RAM/mlv2/core.bin.tmp" || fail stage_core
"$BB" mv -f "$RAM/mlv2/core.bin.tmp" "$RAM/mlv2/core.bin" || fail mv_core
"$BB" cp "$STAGE/FilmSimLUT.mod" "$RAM/mods/FilmSimLUT.mod" || fail stage_lut_mod
"$BB" cp "$STAGE/SD_LUT_Pack.mod" "$RAM/mods/SD_LUT_Pack.mod" || fail stage_sdpack_mod
if test -f "$STAGE/RearLcd60fps.mod"; then
    "$BB" cp "$STAGE/RearLcd60fps.mod" "$RAM/mods/RearLcd60fps.mod" || fail stage_lcd60_mod
fi
if test -f "$STAGE/Wifi5GHz.mod"; then
    "$BB" cp "$STAGE/Wifi5GHz.mod" "$RAM/mods/Wifi5GHz.mod" || fail stage_wifi5g_mod
fi
if test -f "$STAGE/DisplayCal.mod"; then
    "$BB" cp "$STAGE/DisplayCal.mod" "$RAM/mods/DisplayCal.mod" || fail stage_dcal_mod
fi
if test "$LIBOBJ_REV" = "2019" && test -f "$STAGE/PhotoScope239.mod"; then
    "$BB" cp "$STAGE/PhotoScope239.mod" "$RAM/mods/PhotoScope239.mod" || fail stage_scope239_mod
fi
if test -f "$STAGE/Cine422.mod"; then
    "$BB" cp "$STAGE/Cine422.mod" "$RAM/mods/Cine422.mod" || fail stage_cine422_mod
fi
if test -f "$STAGE/SafeReset.mod"; then
    "$BB" cp "$STAGE/SafeReset.mod" "$RAM/mods/SafeReset.mod" || fail stage_safereset_mod
fi
if test "$LIBOBJ_REV" = "2019" && test -f "$STAGE/MovieScope235.mod"; then
    "$BB" cp "$STAGE/MovieScope235.mod" "$RAM/mods/MovieScope235.mod" || fail stage_scope235_mod
fi
if test "$LIBOBJ_REV" = "2019" || test "$LIBOBJ_REV" = "2021"; then
    "$BB" cp "$STAGE/ShutterSound_${{LIBOBJ_REV}}.mod" "$RAM/mods/ShutterSound.mod" || fail stage_ss_mod
    if test -f "$STAGE/PerfFix_${{LIBOBJ_REV}}.mod"; then
        "$BB" cp "$STAGE/PerfFix_${{LIBOBJ_REV}}.mod" "$RAM/mods/PerfFix.mod" || fail stage_pf_mod
    fi
    if test -f "$STAGE/SilentShutterUnlock_${{LIBOBJ_REV}}.mod"; then
        "$BB" cp "$STAGE/SilentShutterUnlock_${{LIBOBJ_REV}}.mod" "$RAM/mods/SilentShutterUnlock.mod" || fail stage_ssu_mod
    fi
    if test -f "$STAGE/DoubleExp_${{LIBOBJ_REV}}.mod"; then
        "$BB" cp "$STAGE/DoubleExp_${{LIBOBJ_REV}}.mod" "$RAM/mods/DoubleExp.mod" || fail stage_dexp_mod
    fi
    if test -f "$STAGE/LutSwipe_${{LIBOBJ_REV}}.mod"; then
        "$BB" cp "$STAGE/LutSwipe_${{LIBOBJ_REV}}.mod" "$RAM/mods/LutSwipe.mod" || fail stage_ls_mod
    fi
    if test -f "$STAGE/FocusBracket_${{LIBOBJ_REV}}.mod"; then
        "$BB" cp "$STAGE/FocusBracket_${{LIBOBJ_REV}}.mod" "$RAM/mods/FocusBracket.mod" || fail stage_fb_mod
    fi
    if test -f "$STAGE/dexp_worker.elf"; then
        "$BB" cp "$STAGE/dexp_worker.elf" "$RAM/mods/dexp_worker.elf" || fail stage_dexp_worker
        "$BB" chmod 700 "$RAM/mods/dexp_worker.elf" 2>/dev/null || true
    fi
else
    log "TAB7_MLV2_SAFE_DEGRADE libObj_rev=$LIBOBJ_REV (universal FilmSimLUT+Tab7 active)"
fi

if test -d "$STAGE/pcm"; then
    for _pc in "$STAGE"/pcm/*.pcm; do
        if test -f "$_pc"; then
            "$BB" cp "$_pc" "$RAM/mods/" || fail stage_pcm
        fi
    done
    "$BB" chmod 644 "$RAM"/mods/*.pcm 2>/dev/null || true
fi
if test -d "$STAGE/lut_packs"; then
    for _lp in "$STAGE"/lut_packs/*.bin; do
        if test -f "$_lp"; then
            "$BB" cp "$_lp" "$RAM/mods/" || fail stage_lut_pack
        fi
    done
fi

# V5.1 Boot Guard (2-strike auto-fuse): if two prior boots failed during hook install,
# automatically skip plugin injection on the 3rd boot so the camera boots 100% stock Sony!
_gc=0
if test -f "$GUARD"; then
    _raw=$("$BB" cat "$GUARD" 2>/dev/null || echo 0)
    case "$_raw" in
        [0-9]|[0-9][0-9]) _gc=$_raw ;;
        *) _gc=0 ;;
    esac
fi
if test "$_gc" -ge 2; then
    log "TAB7_MLV2_BOOT_GUARD_TRIPPED fails=$_gc (auto-skipping plugin; remove $GUARD or re-install to reset)"
    "$BB" rm -rf "$STAGE" 2>/dev/null || true
    exit 0
fi

# Protect tiny nflasha10 VFAT (never write guard if <256 KiB free!).
# BusyBox v1.13.4 on A6400 lacks df/awk; use bundled static ARM statvfs helper freekb.elf!
"$BB" chmod 700 "$STAGE/freekb.elf" 2>/dev/null || true
_free_kb=$("$STAGE/freekb.elf" /tmp 2>/dev/null || true)
case "$_free_kb" in
    [0-9]|[0-9][0-9]|[0-9][0-9][0-9]|[0-9][0-9][0-9][0-9]|[0-9][0-9][0-9][0-9][0-9]|[0-9][0-9][0-9][0-9][0-9][0-9]) ;;
    *) _free_kb=$("$BB" df -k /tmp 2>/dev/null | "$BB" awk 'NR==2{{print $4}}' 2>/dev/null || echo 9999) ;;
esac
case "$_free_kb" in
    [0-9]*) ;;
    *) _free_kb=9999 ;;
esac
_guard_armed=0
if test "$_free_kb" -ge 256; then
    echo $((_gc + 1)) > "$GUARD" 2>/dev/null && "$BB" sync 2>/dev/null || true
    _guard_armed=1
    log "TAB7_MLV2_BOOT_GUARD_ARMED try=$((_gc + 1)) free_kb=$_free_kb"
else
    log "TAB7_MLV2_FLASH_LOW free_kb=$_free_kb (skipping flash guard write)"
fi

# Run guarded ptrace install (checks exact stock bytes before patching; rolls back on error)
"$BB" chmod 700 "$STAGE/mlv2_guard_compact.elf"
_chk=$("$STAGE/mlv2_guard_compact.elf" check "$STAGE/mlv2.req" 2>&1) || true
log "$_chk"
case "$_chk" in
    *"hooks=stock"*)
        _ins=$("$STAGE/mlv2_guard_compact.elf" install "$STAGE/mlv2.req" 2>&1) || {{ log "${{_ins:-}}"; fail guard_install; }}
        log "${{_ins:-}}"
        log "TAB7_MLV2_INSTALLED pid=$IMP"
        ;;
    *"hooks=v1"*)
        _upg=$("$STAGE/mlv2_guard_compact.elf" upgrade "$STAGE/mlv2.req" 2>&1) || {{ log "${{_upg:-}}"; fail guard_upgrade; }}
        log "${{_upg:-}}"
        log "TAB7_MLV2_UPGRADED pid=$IMP"
        ;;
    *"hooks=v2"*)
        log "TAB7_MLV2_ALREADY_ACTIVE pid=$IMP"
        ;;
    *)
        fail guard_unexpected_state
        ;;
esac

"$BB" rm -rf "$STAGE"

# Verify im.elf survived 3s after hook injection before disarming boot.guard
if test "$_guard_armed" = "1"; then
    "$BB" sleep 3
    if test -d "/proc/$IMP"; then
        "$BB" rm -f "$GUARD" 2>/dev/null && "$BB" sync 2>/dev/null || true
        log "TAB7_MLV2_BOOT_GUARD_OK pid=$IMP"
    else
        log "TAB7_MLV2_BOOT_GUARD_IM_DIED pid=$IMP (guard kept at $((_gc + 1)))"
        exit 1
    fi
fi

if test -x "$RAM/mods/dexp_worker.elf"; then
    "$RAM/mods/dexp_worker.elf" --daemon </dev/null >/dev/null 2>&1 &
    log "TAB7_MLV2_DEXP_DAEMON pid=$!"
fi

log "TAB7_MLV2_BOOT_OK package={pkg_id} rev=$LIBOBJ_REV"
exit 0
""")


def patch_pmca_deployer(src_text: str) -> str:
    """Adapt pmca_deploy_v3_clite.py cleanly for Tab 7 LUT + 3-Sound package."""
    # 1. Suppress false "charo=0" warning when ShutterSound_qemu.mod embeds the 3 V4.3 PCMs
    old_charo = '''def check_package_charo_notice(extra_items, assume_yes=False, interactive=None):
    """Warn (and optionally confirm) when deploying a charo=0 package without custom shutter sounds."""'''
    new_charo = '''def check_package_charo_notice(extra_items, assume_yes=False, interactive=None):
    """Warn (and optionally confirm) when deploying a charo=0 package without custom shutter sounds."""
    return True  # V4.3 3-sound PCMs are embedded directly inside ShutterSound_qemu.mod'''
    assert old_charo in src_text, "missing check_package_charo_notice"
    src_text = src_text.replace(old_charo, new_charo, 1)

    # 2. Prevent /dev/nflasha10 (/etc & /tmp shared flash) ENOSPC by cleaning stale .new / .pre-* / legacy PCMs
    #    instead of duplicating 110KB+ mod files as .pre-v3c-backup inside tiny /dev/nflasha10.
    old_backup = '''def build_backup_steps():
    targets = (
        "/etc/ld.so.preload",
        "/tmp/autoexec.sh",
        "/tmp/a6400-film-boot-v15.tar",
        HOOK_CAMERA_PATH,
    )
    steps = []
    for t in targets:
        steps.append(f"P={t}; B=$P.pre-v3c-backup")
        steps.append("test ! -f $P || test -f $B || /bin/busybox cp -p $P $B")
    steps.append("/bin/busybox sync")
    return steps'''
    new_backup = '''def build_backup_steps():
    # /etc and /tmp share tiny /dev/nflasha10 on A6400; never duplicate 100KB+ mod files as .pre-v3c-backup.
    # Clean stale .new / .pre-* backups and legacy external charo PCMs (now embedded in ShutterSound_qemu.mod)
    # so fresh installs & upgrades never hit "cp: write error: No space left on device".
    return [
        "/bin/busybox rm -f /etc/a6400-autoexec.so.new /etc/ld.so.preload.new /tmp/autoexec.sh.new /tmp/a6400-film-boot-v15.tar.new",
        "/bin/busybox rm -f /etc/a6400-autoexec.so.pre-* /etc/ld.so.preload.pre-* /tmp/autoexec.sh.pre-* /tmp/a6400-film-boot-v15.tar.pre-*",
        "/bin/busybox rm -f /tmp/a6400-charo-*.pcm /tmp/a6400-hook-err.log /tmp/a6400-film-boot.log /tmp/a6400-boot.guard /tmp/a6400-mtf.cfg",
        "/bin/busybox sync",
    ]'''
    assert old_backup in src_text, "missing build_backup_steps"
    src_text = src_text.replace(old_backup, new_backup, 1)

    # 3. Add mlv2 + LUT + ShutterSound + boot.guard + df -h /etc /tmp logs to --diag output
    old_diag = '''        ("IM_MAPS", '/bin/busybox sh -c \\'for p in /proc/[0-9]*; do test "$(cat $p/comm 2>/dev/null)" = im.elf && grep -E "libObj|viewUnified2|libtestcmd|CautionConfig" $p/maps; done\\' 2>&1 || true'),'''
    new_diag = r'''        ("FLASH_DF", "/bin/busybox df -h /etc /tmp /tmp_bt 2>&1; /bin/busybox ls -la /etc /tmp /usr/lib/libObj.so 2>&1 || true"),
        ("BOOT_GUARD", "/bin/busybox cat /tmp/a6400-boot.guard 2>&1 || echo clean"),
        ("PERSIST_BOOTLOG", "/bin/busybox cat /tmp/a6400-film-boot.log 2>&1 || true"),
        ("PERSIST_LUTLOG", "/bin/busybox cat /tmp/a6400-lut-last.log 2>&1 || true"),
        ("MLV2_LOG", "/bin/busybox cat /tmp_bt/mlv2/log 2>&1 || true"),
        ("MODS_LS", "/bin/busybox ls -la /tmp_bt/mlv2 /tmp_bt/mods 2>&1 || true"),
        ("LUT_LOG", "/bin/busybox cat /tmp_bt/mods/film_sim_live.log 2>&1 || true"),
        ("SHUTTER_LOG", "/bin/busybox cat /tmp_bt/mods/shutter_sound.log 2>&1 || true"),
        ("IM_MAPS", '/bin/busybox sh -c \'for p in /proc/[0-9]*; do test "$(cat $p/comm 2>/dev/null)" = im.elf && grep -E "libObj|viewUnified2|libtestcmd" $p/maps; done\' 2>&1 || true'),'''
    assert old_diag in src_text, "missing IM_MAPS in build_diag_commands"
    src_text = src_text.replace(old_diag, new_diag, 1)
    return src_text


def patch_wsl_deploy_cmd(src_text: str) -> str:
    """Update banner & post-install instructions in wsl_deploy.cmd for Tab 7 LUT + 3-Sound.

    IMPORTANT: Keep 100% pure ASCII and ZERO unescaped ')' inside if (...) blocks,
    and ALWAYS write with Windows CRLF line endings!
    """
    src_text = src_text.replace("\r\n", "\n")
    src_text = src_text.replace(
        "echo   Sony A6400 / A6100 - WSL2 Offline One-Click Deployer",
        "echo   Sony A6400 [FW 2.00] Tab 7 LUT + V4.3 3-Sound WSL2 One-Click Deployer",
    )
    src_text = src_text.replace(
        "echo   2. SD Card: /A6400/TEST/ folder created",
        "echo   2. Bluetooth = ON [Auto-adapts to TC / SC / English]",
    )
    old_next = (
        "    echo   Next: Unplug USB -^> Make sure Bluetooth=ON ^& Touch=ON -^>\n"
        "    echo         Power off -^> Pull battery 10s -^> Power on -^>\n"
        "    echo         Wait 10s -^> Tap screen once -^> Wait 2s -^>\n"
        "    echo         Hold MENU + Magnifier [AEL] for 2s"
    )
    new_next = (
        "    echo   Next: Unplug USB -^> Make sure Bluetooth=ON [Airplane=OFF] -^>\n"
        "    echo         Power off -^> Pull battery 10s -^> Power on -^>\n"
        "    echo         Wait 10s -^> Press MENU -^> Move to Tab 7 [Mods] -^>\n"
        "    echo         1. [Film Sim LUT] = Native transparent LUT picker + live ISP\n"
        "    echo         2. [Shutter Sound] = V4.3 3 sounds [Charo / Bling / iPhone]"
    )
    assert old_next in src_text, "missing Next instructions block in wsl_deploy.cmd"
    src_text = src_text.replace(old_next, new_next, 1)
    return src_text.replace("\n", "\r\n")


def make_bat_launcher(action: str) -> bytes:
    """Bulletproof pure-ASCII Windows .bat launcher (CRLF, UTF-16 $env UAC, /k keep-open, ZIP check)."""
    lines = [
        "@echo off",
        "setlocal",
        'set "A6400_DIR=%~dp0"',
        'set "A6400_CMD=%~dp0tools\\wsl_deploy.cmd"',
        f'set "A6400_ACT={action}"',
        'if not exist "%A6400_CMD%" goto :err_extract',
        "fltmc >nul 2>&1",
        "if %errorlevel% equ 0 goto :run_now",
        "echo [*] Requesting Windows Administrator permission [UAC]...",
        'set "PS_EXE=%SystemRoot%\\System32\\WindowsPowerShell\\v1.0\\powershell.exe"',
        'if not exist "%PS_EXE%" set "PS_EXE=powershell.exe"',
        '"%PS_EXE%" -NoProfile -Command "try { $d=$env:A6400_DIR; if($d.Length -gt 3){$d=$d.TrimEnd([char]92)}; $c=$env:A6400_CMD; $a=$env:A6400_ACT; $q=[char]34; $arg=\'/k cd /d \'+$q+$d+$q+\' & call \'+$q+$c+$q+\' \'+$a+\' & echo. & echo [Done] Press any key to close... & pause & exit\'; Start-Process -FilePath \'cmd.exe\' -Verb RunAs -ArgumentList $arg -ErrorAction Stop } catch { exit 1 }"',
        "if %errorlevel% neq 0 goto :err_uac",
        "exit /b 0",
        ":err_extract",
        "echo ========================================================",
        "echo   [ERROR] Missing tools\\wsl_deploy.cmd !",
        "echo   Please EXTRACT the entire ZIP file to a folder first.",
        "echo   Do NOT double-click this .bat directly inside the ZIP!",
        "echo ========================================================",
        "echo.",
        "pause",
        "exit /b 1",
        ":err_uac",
        "echo ========================================================",
        "echo   [ERROR] Admin elevation was cancelled or blocked.",
        "echo   Please RIGHT-CLICK this .bat file and choose:",
        'echo     "Run as administrator"',
        "echo ========================================================",
        "echo.",
        "pause",
        "exit /b 1",
        ":run_now",
        'cd /d "%~dp0"',
        'call "%A6400_CMD%" %A6400_ACT%',
        'set "RC=%errorlevel%"',
        "echo.",
        "echo [Done] Exit code=%RC%. Press any key to close...",
        "pause",
        "exit /b %RC%",
    ]
    return ("\r\n".join(lines) + "\r\n").encode("ascii")


def make_nowsl_bat_launcher(exe_args: str, post_note: str = "") -> bytes:
    """Bulletproof pure-ASCII Windows .bat launcher for Win-NoWSL package."""
    cmd_call = f"a6400_win_deploy.exe {exe_args}".strip()
    note_part = f" & echo. & echo {post_note}" if post_note else ""
    lines = [
        "@echo off",
        "setlocal",
        'set "A6400_DIR=%~dp0"',
        'set "A6400_EXE=%~dp0a6400_win_deploy.exe"',
        'if not exist "%A6400_EXE%" goto :err_extract',
        "fltmc >nul 2>&1",
        "if %errorlevel% equ 0 goto :run_now",
        "echo [*] Requesting Windows Administrator permission [UAC]...",
        'set "PS_EXE=%SystemRoot%\\System32\\WindowsPowerShell\\v1.0\\powershell.exe"',
        'if not exist "%PS_EXE%" set "PS_EXE=powershell.exe"',
        f'"%PS_EXE%" -NoProfile -Command "try {{ $d=$env:A6400_DIR; if($d.Length -gt 3){{$d=$d.TrimEnd([char]92)}}; $q=[char]34; $arg=\'/k cd /d \'+$q+$d+$q+\' & chcp 65001 >nul & {cmd_call}{note_part} & echo. & echo [Done] Press any key to close... & pause & exit\'; Start-Process -FilePath \'cmd.exe\' -Verb RunAs -ArgumentList $arg -ErrorAction Stop }} catch {{ exit 1 }}"',
        "if %errorlevel% neq 0 goto :err_uac",
        "exit /b 0",
        ":err_extract",
        "echo ========================================================",
        "echo   [ERROR] Missing a6400_win_deploy.exe !",
        "echo   Please EXTRACT the entire ZIP file to a folder first.",
        "echo   Do NOT double-click this .bat directly inside the ZIP!",
        "echo ========================================================",
        "echo.",
        "pause",
        "exit /b 1",
        ":err_uac",
        "echo ========================================================",
        "echo   [ERROR] Admin elevation was cancelled or blocked.",
        "echo   Please RIGHT-CLICK this .bat file and choose:",
        'echo     "Run as administrator"',
        "echo ========================================================",
        "echo.",
        "pause",
        "exit /b 1",
        ":run_now",
        "chcp 65001 >nul",
        'cd /d "%~dp0"',
        cmd_call,
        'set "RC=%errorlevel%"',
    ]
    if post_note:
        lines.append("echo.")
        lines.append(f"echo {post_note}")
    lines.extend([
        "echo.",
        "echo [Done] Exit code=%RC%. Press any key to close...",
        "pause",
        "exit /b %RC%",
    ])
    return ("\r\n".join(lines) + "\r\n").encode("ascii")


def make_cube_bat() -> bytes:
    lines = [
        "@echo off",
        "setlocal",
        'if "%~1"=="" goto :usage',
        'set "PY_CMD="',
        'where python >nul 2>&1 && set "PY_CMD=python"',
        'if "%PY_CMD%"=="" where py >nul 2>&1 && set "PY_CMD=py -3"',
        'if "%PY_CMD%"=="" goto :no_python',
        '%PY_CMD% "%~dp0tools\\cube2a6400.py" "%~1"',
        "echo.",
        "pause",
        "exit /b %errorlevel%",
        ":no_python",
        "echo [ERROR] Python 3 not found. Please install Python 3 first.",
        "echo.",
        "pause",
        "exit /b 1",
        ":usage",
        "echo ======================================================================",
        "echo   Sony A6400 V5.1 .cube 3D LUT Converter [5x9x9 RefAdr 3D Fit]",
        "echo ======================================================================",
        "echo.",
        "echo Usage: Drag and drop a .cube file [or a folder of .cube files]",
        "echo        onto this .bat icon!",
        "echo Copy output .bin files to your SD card at: \\A6400\\LUT\\",
        "echo [Supports FAT32 and 64GB-512GB exFAT SD cards, mountless read-only]",
        "echo.",
        "pause",
        "exit /b 0",
    ]
    return ("\r\n".join(lines) + "\r\n").encode("ascii")


def lint_win_batch_tree(root: Path) -> None:
    """Fail-fast validator: enforce CRLF, pure ASCII, and zero unescaped ')' inside blocks."""
    for p in sorted(list(root.rglob("*.bat")) + list(root.rglob("*.cmd"))):
        raw_bytes = p.read_bytes()
        crlf = raw_bytes.count(b"\r\n")
        lf = raw_bytes.count(b"\n")
        assert crlf > 0 and crlf == lf, f"{p}: non-CRLF line endings (CRLF={crlf}, LF={lf})"
        non_ascii = [b for b in raw_bytes if b >= 128]
        assert not non_ascii, f"{p}: contains {len(non_ascii)} non-ASCII bytes (breaks GBK/Big5 cmd.exe)"
        depth = 0
        for lineno, raw_line in enumerate(raw_bytes.decode("ascii").splitlines(), 1):
            s = raw_line.strip()
            if not s or s.lower().startswith("rem ") or s.startswith(":"):
                continue
            is_echo = s.lower().startswith("echo")
            in_q = False
            i = 0
            while i < len(s):
                c = s[i]
                if c == "^" and not in_q and i + 1 < len(s):
                    i += 2
                    continue
                if c == '"':
                    in_q = not in_q
                elif not in_q:
                    if c == "(" and not is_echo:
                        depth += 1
                    elif c == ")":
                        if is_echo and depth > 0:
                            raise AssertionError(f"{p}:{lineno}: unescaped ')' inside block: {s}")
                        if depth > 0:
                            depth -= 1
                i += 1
        assert depth == 0, f"{p}: unclosed '(' block (depth={depth})"


def make_readme(pkg_id: str, tar_size: int, tar_sha: str, flavor: str = "WSL2") -> bytes:
    mode_title = (
        f"Windows WSL2 全離線一鍵安裝包 ({PKG_NAME})"
        if flavor == "WSL2"
        else "Windows 免 WSL 原生一鍵安裝包 (A6400-Tab7-LUT-3Sound-Win-NoWSL)"
    )
    text = f"""========================================================================
  Sony A6400 (FW 2.00) V5next Universal — UI 60fps 加速 ＋ VPH 機背螢幕校色 ＋ 自訂 LUT 快捷鍵與 SD 18 格 ＋ V4.3 連拍三聲快門
  {mode_title}
========================================================================

【V5next 重大升級亮點（2019 / 2021 雙出廠版全通吃，8 大原生硬體/UI 零負擔模組）】
  - ★【V5next 升級 `快門聲音`（`ShutterSound_2019/2021.mod`，移植 V4.3 連拍引擎）】：
      1. 支援 **0ms 快速單點極速響應** ＋ **長按連拍（`180ms` 首段 → `95ms` 高頻連發 `A-A-A-A-A-A`）**，採用 `InfraInput(0xa7)` 原生硬體按鍵狀態輪詢搭配 `KEY_SHUTTER_FULL` 零延遲觸發，徹底修復 V5.x 長按連拍只響第一下的問題！
      2. 保留 `日文 Charo` / `冰冰冰 Bling` / `iPhone 快門` / `靜音關閉` / `原廠預設` 5 檔切換、跨重開機記憶與 5 檔 LUT 快捷鍵召喚。
  - ★【V5next 新增 `UI 60fps 加速`（`PerfFix_2019/2021.mod`，開機自動記憶）】：
      1. 針對 Sony 原廠選單按鍵重複延遲過長與過場動畫緩慢痛點，解除 `WidgetSystem` 30fps 步進鎖定（切至真 60fps），加速按鍵連發反應、將選單動畫壓縮至 2~4 影格並加快 `GEN_GridList` 捲動插值（`0.65f`）！
      2. 讓 A6400 翻選單、轉撥盤、開彈窗跟手程度瞬間跨代升級（Tab 7 可自由開關並跨重開機記憶）。
  - ★【V5next 新增 `螢幕校色`（`DisplayCal.mod`，CXD90045 VPH 硬體 3×3 CCM 純 RAM 校色）】：
      1. 直接調節機背螢幕專屬硬體輸出通道（`0xF3445300..0xF3445314`），徹底修正 A6400 原廠螢幕偏綠發灰問題！
      2. **100% 僅影響機背螢幕預覽，絕不影響拍出的 JPG、RAW（.ARW）、錄影（.MP4）、HDMI 或 CamShadow**！
      3. Tab 7 內建 5 檔一鍵切換：`Apple P3 去綠` / `D65 標準中性` / `暖調電影屏` / `戶外鮮豔` / `原廠預設`，內建 150ms 保活且跨重開機記憶（2019/2021 雙版通用）。
  - ★【V5next 升級 `載入 SD LUT 包`：LUT 快捷鍵自選 ＋ SD 卡自訂 LUT 擴充至 18 格】：
      1. 新增「**LUT 快捷鍵**」子選單：可依個人習慣自由選擇 `長按 MENU`（預設）/ `長按 C1` / `長按 C2(刪)` / `長按 AEL` / `關閉`，跨重開機記憶，隨時長按 ~0.55 秒一鍵召喚原生透明 LUT 浮層！
      2. SD 卡自訂 `.bin` 上限由 6 格暴增至 **18 格**！選單新增「**純SD卡 18格**」模式，把全部 18 格槽位都留給你在 SD 卡 `\\A6400\\LUT\\` 放的自訂 `.cube` 濾鏡！
  - ★【完整承襲 V5.2.7 / V5.2.6 / V5.2.5 穩定基線】：
      1. **Postmortem #31 全管線 ISP 5 點保活（`EC+FC+A0/A1/B2+CC_TUNING+RefAdr0` 60ms 輪詢）＋ 半按快門自動鎖定 LUT**（僅按 `MENU` 取消還原，杜絕切完濾鏡成片脫色）。
      2. **`5GHz Wi-Fi`（`Wifi5GHz.mod`）與 `螢幕 60fps`（`RearLcd60fps.mod`）完全解耦**，純 RAM 零修改 `/usr` 與 `Backup.bin`。
      3. **`KEY_POWER_OFF` 關機瞬間同步還原原廠 ISP ＋ 純正出廠快照防汙染**，絕不殘留濾鏡至 `CamShadow`。
      4. **原廠 0x33/0x34/0x35 連拍三聲快門、免掛載唯讀 exFAT/FAT32 SD 直讀、`freekb.elf` 空間護盾、`boot.guard` 雙次防崩自動熔斷**（已精簡移除第三方選單觸控外掛，完全保持 Sony 原生觸控對焦／回放行為）。

【⚠️ 開機沒看到第 7 分頁「模組」？必查這 1 項！】
  我們的免刷 `/usr` 觸發鏈是透過相機開機初始化藍牙時機自動啟動的，因此：
    ★ 請確認相機選單「網路 → 藍牙設定 → 藍牙功能」＝ **開（ON）**！
    ※ 若關閉藍牙功能，開機將不會載入第 7 分頁（打開藍牙並重新開機即可立刻恢復）。

【⚠️ P / A / S / M 全模式生效必看（非常重要！）】
  我們的硬體 ISP LUT 掛載在 Sony 原廠「標準（Std.）」色彩管線上，因此拍照／錄影前請確認：
    1. 相機原廠「相片設定檔（Picture Profile / PP）」＝ 關（OFF）
    2. 相機原廠「相片效果（Picture Effect）」＝ 關（OFF）
    3. 相機原廠「風格設定（Creative Style）」＝ 標準（Std.）
    4. 檔案格式選「JPEG」或「RAW+JPEG」（純 RAW 原片保留不套色）
  ※ 設完這 3 項，**P / A / S / M 全模式（含人眼／動物眼控對焦）皆可即時取景變色＋硬體直出！**
  ※ **注意**：請勿使用機頂**綠色 AUTO（iAuto）**檔——iAuto 偵測到人臉會自動把場景切去「人像（Portrait）」而跳過標準檔 LUT，請改用 `P / A / S / M` 檔即可正常套用 LUT 與人眼對焦！

【V5.1.1 安全升級版核心亮點（修復 2021 版 viewUnified2 攔截 ＋ 全鏈路 ISP 診斷）】
  1. ★【V5.1.1 全面通吃 2019 / 2021 雙工廠版 FW 2.00】：
     - 放行 2019 版（11,530,552 B）與 2021 工廠版（11,530,508 B）`viewUnified2.so`，
       全面由 `mlv2_guard` 精確核對原生機器碼指紋把關（相容即啟動、不相容安全拒寫）。
     - 新增 `/dev/mem` `O_RDWR` 自動降級回退、解除單次未匹配永久鎖死，並於 `ok_lock` 輸出
       `isp_apply` / `isp_fc_pa` 寫入讀回遙測，一輪日誌即可確認硬體 ISP 是否命中！
  2. ★【V5.1 安全優先】boot.guard 雙次防崩自動熔斷保護 ＋ nflasha10 空間護盾：
     - 若開機載入插件連續兩次發生未預期中斷，第 3 次開機將自動跳過插件、恢復 100% 原廠開機！
     - 寫入保護旗標前自動檢查 /tmp（nflasha10）剩餘空間（<256 KB 拒寫），徹底保護原廠字型。
     - 寫入 /dev/mem 前強制唯讀指紋驗證（Tier-1 2021/2019 雙版 ＋ Tier-2 全域掃描），不吻合拒寫 1 位元組。
  2. ★【V5.1 重大突破】純 C 免掛載唯讀 exFAT (64-bit) ＋ FAT32 SD 卡自訂 LUT 直讀：
     - 原廠 A6400 Linux 核心沒有 exFAT 驅動；V5.1 內建零依賴唯讀 exFAT/FAT32 解析器，
       直接唯讀解析 /dev/mmca1（絕不掛載、絕不寫卡），**32GB FAT32 與 64GB~512GB exFAT 記憶卡全面通吃**！
     - 支援熱插拔自動掃描：插上記憶卡後直接進 Tab 7 開啟「膠片模擬 LUT」即自動載入，免重開機！
  3. ★【V5.1 色彩精度飛躍】完整三階段硬體 ISP 擬合（含 5x9x9 RefAdr 3D 色彩網格）：
     - 升級版 cube2a6400.py 將 .cube 擬合為「96 點 EC/FC 曲線 ＋ 行和守恆 3x3 矩陣 ＋ 5x9x9 RefAdr 3D LUT」，
       色彩誤差 ΔE76 降至 ~0.6~1.5（肉眼極難分辨），並支援拖曳單檔或整個資料夾批次轉換！
     - 全程走 BIONZ X 硬體 ISP 管線直出，0% CPU 負擔、不掉 11fps 連拍、RAW 原片 100% 保留。
  4. 全球全語系自動適配 ＋ 原生 7 槽位調色 ＋ V4.3 三聲快門：
     - 自動偵測相機系統語系，即時切換「繁體中文 / 简体中文 / English」。
     - 底部 7 格微調（對比/陰影/飽和/高光/色溫/色調/強度）＋ 跨重開機配方記憶 ＋ 原廠關閉自動歸零。
     - V4.3 三聲快門（日文 Charo / 冰冰冰 Bling / iPhone / 靜音 / 原廠預設）跨重開機記憶。

【SD 卡自訂 LUT 怎麼操作？（常見疑問解答）】
  Q：執行「一鍵開始安裝.bat」時，會順便把 LUT 寫進我的 SD 卡嗎？
  A：**不會！** 安裝程式只會把外掛安裝到相機內部系統，**完全不會去動你的 SD 卡**（保護你的照片資料）。
     你原本相機裡已經內建了 **10 款經典膠片模擬**（免插特殊 SD 卡就能直接用）。
     如果你想額外載入最多 8 款 SD 卡自訂濾鏡，只需自己用讀卡機把檔案放進 SD 卡即可：
       步驟 1：打開本安裝包裡的【SD卡濾鏡包_複製A6400到SD卡根目錄】資料夾
       步驟 2：把裡面的整個【A6400】資料夾直接複製到你的相機 SD 卡根目錄（路徑變成 SD卡:\\A6400\\LUT\\*.bin）
               （已附贈 6 款 V5.1 精調 3D 濾鏡：Classic Neg / Sony FL / GR Positive / Classic Chrome+ / Kodachrome 64 / Cine TealOrg）
       步驟 3：想轉換自己的 .cube？把 .cube 檔（或整個資料夾）拖曳到【一鍵轉換CUBE為相機LUT.bat】，
               再把產生的 .bin 複製進 SD 卡的 \\A6400\\LUT\\ 即可（FAT32 與 64GB~512GB exFAT 卡皆直接支援！）。

【事前準備（★ 第一條為硬性必要前提！）】
  1. ★【必須開啟】相機「藍牙功能 = 開」（飛航模式 = 關，完全不需配對手機）！
  2. 請先把整個 ZIP 完整解壓縮到**純英文路徑資料夾**（例如 `C:\\A6400`，不要在壓縮檔內直接雙擊，也避免中文路徑觸發 PyInstaller 暫存目錄錯誤）。
  3. 僅適用 Sony ILCE-6400 韌體 2.00（2019 / 2021 雙出廠版自動通吃，不限地區語系）。
  4. 相機 USB 連線 =「大容量儲存裝置（Mass Storage）」、USB LUN 設定 =「多個（Multi）」。
  5. 相機開機 → 用可傳數據的 USB 線連接電腦 → 等 8 秒。

【一鍵安裝、使用與回滾】
  - 安裝：右鍵「以系統管理員身分執行」→【一鍵開始安裝.bat】
  - 刷完後：拔掉 USB 線 → 相機關機 → 拔電池等 10 秒 → 裝回電池開機 → 等 10 秒。
  - 按 MENU → 切到最右邊第 7 分頁「模組 / Mods」即可使用全部功能！
  - 100% 無痕還原原廠：執行【一鍵回滾還原原廠.bat】，刷完拔線拔電池 10 秒即恢復完全原廠。
  - 導出相機診斷日誌：執行【一鍵導出相機日誌.bat】產生 a6400-camera-log.txt。

【完全免費開源 · 嚴禁倒賣 · 歡迎請作者喝杯咖啡】
  - 本專案 100% 免費開源（https://github.com/PCIEARIA/A6400-Extra-Menu），如果你在閒魚／淘寶花錢買到本安裝包，請立即申請退款並檢舉！
  - 如果這個套件讓你的 A6400 更好玩，歡迎給 GitHub 倉庫點個 Star 或透過 GitHub Sponsors（https://github.com/sponsors/PCIEARIA）支持持續維護！

【版本校驗資訊】
  - Edition: V5next-Universal | package_id={pkg_id}
  - boot_tar={tar_size} B | sha256={tar_sha}
"""
    return ("\ufeff" + text.replace("\n", "\r\n")).encode("utf-8")


def main():
    if DIST_ROOT.exists():
        shutil.rmtree(DIST_ROOT)
    (DIST_ROOT / "offline").mkdir(parents=True)
    (DIST_ROOT / "tools").mkdir(parents=True)
    (DIST_ROOT / "local-boot-package" / "persistent").mkdir(parents=True)

    # 1. Build gzipped camera boot tarball
    boot_tar_bytes, artifacts = build_boot_tar_gz()
    tar_sha = sha256_bytes(boot_tar_bytes)
    pkg_id = tar_sha[:16]

    boot_tar_dst = DIST_ROOT / "local-boot-package" / "persistent" / "a6400-film-boot-v15.tar"
    boot_tar_dst.write_bytes(boot_tar_bytes)

    # 2. Write bootstrap-local.sh (LF line endings for camera BusyBox ash!)
    boot_sh_text = make_bootstrap_sh(pkg_id, tar_sha, len(boot_tar_bytes))
    boot_sh_bytes = boot_sh_text.encode("utf-8")
    boot_sh_dst = DIST_ROOT / "local-boot-package" / "bootstrap-local.sh"
    boot_sh_dst.write_bytes(boot_sh_bytes)
    boot_sh_dst.chmod(0o755)

    # 3. Write manifest.json
    manifest = {
        "package_id": pkg_id,
        "edition": "Tab7-NativeLUT-Burst3Sound-Perf60-VphCal-Hotkeys18-V5next-Universal",
        "built_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "target_firmware": "ILCE-6400 FW 2.00 (2019/2021 Universal + UI 60fps PerfFix + VPH LCD Color Cal + Custom LUT Hotkeys & 18-Slot SD LUT + 5-Point Full-Pipeline ISP Keepalive + 5GHz Wi-Fi + RearLcd60fps + 0x33-0x35 Burst/Rapid Shutter + boot.guard)",
        "bootstrap_sha256": sha256_bytes(boot_sh_bytes),
        "boot_tar_sha256": tar_sha,
        "boot_tar_bytes": len(boot_tar_bytes),
        "extra_persistent_files": [],
        "artifacts": artifacts,
    }
    (DIST_ROOT / "local-boot-package" / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    # 4. Copy & adapt tools from A6400-Extra-Menu + V5.1 cube2a6400 converter & 6 curated SD LUTs
    pmca_src = (EXTRA_REPO / "tools" / "pmca_deploy_v3_clite.py").read_text(encoding="utf-8")
    (DIST_ROOT / "tools" / "pmca_deploy_v3_clite.py").write_text(patch_pmca_deployer(pmca_src), encoding="utf-8")
    shutil.copy2(EXTRA_REPO / "tools" / "build_autoexec_hook.py", DIST_ROOT / "tools" / "build_autoexec_hook.py")
    shutil.copy2(EXTRA_REPO / "tools" / "usbipd_watch.cmd", DIST_ROOT / "tools" / "usbipd_watch.cmd")
    shutil.copy2(Path(__file__).resolve().parent / "cube2a6400.py", DIST_ROOT / "tools" / "cube2a6400.py")
    wsl_cmd_src = (EXTRA_REPO / "tools" / "wsl_deploy.cmd").read_text(encoding="utf-8")
    (DIST_ROOT / "tools" / "wsl_deploy.cmd").write_bytes(patch_wsl_deploy_cmd(wsl_cmd_src).encode("ascii"))
    shutil.copy2(EXTRA_REPO / "docs" / "WINDOWS-WSL2-FAQ.md", DIST_ROOT / "WINDOWS-WSL2-FAQ.md")

    # Regenerate fresh V5.1 6-LUT starter pack (with full 5x9x9 RefAdr 3D LUT fitting!)
    import subprocess, sys
    custom_lut_cache = MODS_OUT / "custom_lut"
    if custom_lut_cache.exists():
        shutil.rmtree(custom_lut_cache)
    custom_lut_cache.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [sys.executable, str(Path(__file__).resolve().parent / "cube2a6400.py"), "--demo-pack", str(custom_lut_cache)],
        check=True,
    )
    sd_copy_dir = DIST_ROOT / "SD卡濾鏡包_複製A6400到SD卡根目錄" / "A6400" / "LUT"
    sd_copy_dir.mkdir(parents=True, exist_ok=True)
    for bf in sorted(custom_lut_cache.glob("*.bin")):
        shutil.copy2(bf, sd_copy_dir / bf.name)

    # 5. Extract offline WSL2 runtime assets when WSL_BASE_ZIP is supplied
    if WSL_OFFLINE_ZIP and WSL_OFFLINE_ZIP.exists():
        with zipfile.ZipFile(WSL_OFFLINE_ZIP, "r") as zf:
            for member in zf.infolist():
                bn = os.path.basename(member.filename)
                if bn in ("a6400-alpine-wsl.tar.gz", "usbipd-win.msi", "wsl_update_x64.msi"):
                    dst = DIST_ROOT / "offline" / bn
                    with zf.open(member) as src_f, open(dst, "wb") as dst_f:
                        shutil.copyfileobj(src_f, dst_f)
                    print(f"staged offline/{bn} ({dst.stat().st_size:,} B)")

    # 6. Write .bat one-click launchers & README + validate all Windows batch files!
    (DIST_ROOT / "一鍵開始安裝.bat").write_bytes(make_bat_launcher("install"))
    (DIST_ROOT / "一鍵回滾還原原廠.bat").write_bytes(make_bat_launcher("rollback"))
    (DIST_ROOT / "一鍵導出相機日誌.bat").write_bytes(make_bat_launcher("diag"))
    (DIST_ROOT / "一鍵清理WSL環境.bat").write_bytes(make_bat_launcher("cleanup"))
    (DIST_ROOT / "一鍵轉換CUBE為相機LUT.bat").write_bytes(make_cube_bat())
    (DIST_ROOT / "README-使用說明.txt").write_bytes(make_readme(pkg_id, len(boot_tar_bytes), tar_sha, "WSL2"))
    # Public build never bundles payment QR images
    lint_win_batch_tree(DIST_ROOT)
    print("lint_win_batch_tree(WSL2): PASS (100% CRLF, 100% ASCII, 0 unescaped parens)")

    # 7. Generate SHA256SUMS.txt inside WSL2 dist folder
    sums = []
    for p in sorted(DIST_ROOT.rglob("*")):
        if p.is_file() and p.name != "SHA256SUMS.txt":
            rel = p.relative_to(DIST_ROOT).as_posix()
            sums.append(f"{sha256_bytes(p.read_bytes())}  {rel}")
    (DIST_ROOT / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="utf-8")

    # 8. Zip the entire WSL2 standalone folder
    if DIST_ZIP.exists():
        DIST_ZIP.unlink()
    with zipfile.ZipFile(DIST_ZIP, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zout:
        for p in sorted(DIST_ROOT.rglob("*")):
            if p.is_file():
                arc = f"{PKG_NAME}/{p.relative_to(DIST_ROOT).as_posix()}"
                ct = zipfile.ZIP_STORED if p.suffix in (".gz", ".msi") else zipfile.ZIP_DEFLATED
                zout.write(p, arcname=arc, compress_type=ct)

    # 9. Automatically sync & rebuild Windows NoWSL standalone package too!
    nowsl_name = "A6400-Tab7-LUT-3Sound-Win-NoWSL"
    nowsl_root = DIST_BASE / nowsl_name
    nowsl_zip = DIST_BASE / f"{nowsl_name}.zip"
    if nowsl_root.exists():
        if (nowsl_root / "local-boot-package").exists():
            shutil.rmtree(nowsl_root / "local-boot-package")
        shutil.copytree(DIST_ROOT / "local-boot-package", nowsl_root / "local-boot-package")
        (nowsl_root / "tools").mkdir(exist_ok=True)
        shutil.copy2(Path(__file__).resolve().parent / "cube2a6400.py", nowsl_root / "tools" / "cube2a6400.py")
        shutil.copy2(DIST_ROOT / "tools" / "pmca_deploy_v3_clite.py", nowsl_root / "tools" / "pmca_deploy_v3_clite.py")
        shutil.copy2(DIST_ROOT / "tools" / "build_autoexec_hook.py", nowsl_root / "tools" / "build_autoexec_hook.py")
        if (nowsl_root / "bonus_sd_luts").exists():
            shutil.rmtree(nowsl_root / "bonus_sd_luts")
        sd_dst_nowsl = nowsl_root / "SD卡濾鏡包_複製A6400到SD卡根目錄"
        if sd_dst_nowsl.exists():
            shutil.rmtree(sd_dst_nowsl)
        shutil.copytree(DIST_ROOT / "SD卡濾鏡包_複製A6400到SD卡根目錄", sd_dst_nowsl)
        (nowsl_root / "一鍵開始安裝.bat").write_bytes(
            make_nowsl_bat_launcher(
                "",
                "[Tab 7] Unplug USB -^> Power off -^> Pull battery 10s -^> Power on -^> MENU Tab 7 [Mods]",
            )
        )
        (nowsl_root / "一鍵回滾還原原廠.bat").write_bytes(make_nowsl_bat_launcher("--rollback"))
        (nowsl_root / "一鍵抓取相機Log診斷.bat").write_bytes(
            make_nowsl_bat_launcher("--diag --diag-out a6400-camera-log.txt")
        )
        (nowsl_root / "一鍵還原預設讀卡機.bat").write_bytes(make_nowsl_bat_launcher("--restore-driver"))
        (nowsl_root / "一鍵轉換CUBE為相機LUT.bat").write_bytes(make_cube_bat())
        (nowsl_root / "README-Windows免WSL一鍵安裝說明.txt").write_bytes(
            make_readme(pkg_id, len(boot_tar_bytes), tar_sha, "NoWSL")
        )
        # Public build never bundles payment QR images
        lint_win_batch_tree(nowsl_root)
        print("lint_win_batch_tree(NoWSL): PASS (100% CRLF, 100% ASCII, 0 unescaped parens)")
        nsums = []
        for p in sorted(nowsl_root.rglob("*")):
            if p.is_file() and p.name != "SHA256SUMS.txt":
                rel = p.relative_to(nowsl_root).as_posix()
                nsums.append(f"{sha256_bytes(p.read_bytes())}  {rel}")
        (nowsl_root / "SHA256SUMS.txt").write_text("\n".join(nsums) + "\n", encoding="utf-8")
        if nowsl_zip.exists():
            nowsl_zip.unlink()
        with zipfile.ZipFile(nowsl_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zout:
            for p in sorted(nowsl_root.rglob("*")):
                if p.is_file():
                    arc = f"{nowsl_name}/{p.relative_to(nowsl_root).as_posix()}"
                    zout.write(p, arcname=arc, compress_type=zipfile.ZIP_DEFLATED)

    print(f"\n=== V5.4.4-Universal PACKAGE READY ===")
    print(f"PackageID: {pkg_id}")
    print(f"Boot TAR:  {boot_tar_dst.stat().st_size:,} B (sha256={tar_sha})")
    print(f"WSL2 ZIP:  {DIST_ZIP} ({DIST_ZIP.stat().st_size / (1024*1024):.2f} MB)")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        import argparse
        parser = argparse.ArgumentParser(description="Build a PhotoScope239 update from an existing installer")
        parser.add_argument("--photo-scope-base", type=Path, required=True)
        parser.add_argument("--photo-scope-build", type=Path, required=True)
        parser.add_argument("--photo-scope-out", type=Path, required=True)
        parser.add_argument("--include-movie-scope", action="store_true")
        parser.add_argument("--windows-installer", type=Path,
                            help="Rebuilt recovery-checked a6400_win_deploy.exe for a Windows base package")
        args = parser.parse_args()
        print(build_photo_scope_update(args.photo_scope_base, args.photo_scope_build, args.photo_scope_out,
                                       include_movie=args.include_movie_scope, installer=args.windows_installer))
    else:
        main()
