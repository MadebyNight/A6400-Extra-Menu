---
name: a6400-macos-install
description: Automatically install, upgrade, diagnose (--diag), or roll back (--rollback) Sony A6400 / A6100 Extra-Menu on macOS (Apple Silicon & Intel) without Windows, WSL2, or Zadig. Use when a macOS user asks to install, update, troubleshoot, or uninstall A6400-Extra-Menu on their Sony ILCE-6400 (FW 2.00) or ILCE-6100 (FW 1.00).
---

# A6400 / A6100 Extra-Menu — macOS AI Installer Skill

> **Cross-Agent Skill** (Claude Code · Antigravity · Cursor · Codex · Hermes · OpenClaw)  
> Deploy official [`PCIEARIA/A6400-Extra-Menu`](https://github.com/PCIEARIA/A6400-Extra-Menu) releases directly from macOS (Apple Silicon & Intel) using the cross-platform `pmca_deploy_v3_clite.py` + `Sony-PMCA-RE` (`darwin` backend). No Windows, WSL2, VM, or Zadig required.  
> **Community Credits**: macOS volume-unmount, USB-hijack (`Photos` / `Image Capture`), USB PID diagnostics, and Apple Silicon + 2021 A6400 hardware verification originally pioneered by `@wenxixixi-miao` ([Issue #16](https://github.com/PCIEARIA/A6400-Extra-Menu/issues/16) / [PR #17](https://github.com/PCIEARIA/A6400-Extra-Menu/pull/17)).

---

## Hard Safety Rules (NEVER Violate)

1. **Supported Models & Firmware ONLY**:
   - `ILCE-6400` on **FW 2.00** (2019 & 2021 factory revisions — auto-detected)
   - `ILCE-6100` on **FW 1.00** (2019 & 2021 factory revisions — auto-detected)
   - Never flash an A6400 package onto an A6100 or vice versa; stop immediately if the user's firmware version does not match.
2. **Never Interrupt Deployment**: Once `pmca_deploy_v3_clite.py` begins uploading (~5–15 minutes, ~1,500 serial chunks), **never Ctrl-C, never unplug USB, and never run parallel USB probes**. The camera LCD turning black is normal Service Mode.
3. **Never Modify `/usr` or `WBI1`**, and **never co-install** with other `/etc/ld.so.preload` mods (e.g. `DevCrashDay/a6400`).
4. **Always Verify Package Integrity Before Connecting**: Check `manifest.json` `boot_tar_sha256` against `persistent/a6400-film-boot-v15.tar`, and verify `package/hook-stub.bin` exists before running `install`.
5. **Emergency Stock Boot / Clean Upgrade (`V5.4.2+` / `A6100 V5.3.1+`)**: Eject the SD card (or place an empty `A6400_OFF` file in the SD root) and cold-boot (remove battery 10 s) to boot 100% pure stock without touching flash.

---

## Step 1 — Confirm Camera Model, Firmware & Goal

Ask the user (briefly) before running any USB commands:
1. **Camera model & firmware**: `ILCE-6400 (FW 2.00)` or `ILCE-6100 (FW 1.00)`?
2. **Action**: `install` (new install / upgrade), `diag` (read-only camera log & verification), `rollback` (remove hook & restore stock), or `color-reset` (15 KB Stock Color Reset Patch for `CamShadow` tint)?
3. **Camera settings checklist** (ask user to confirm all):
   - Battery > 50%
   - **Bluetooth Function = ON**, **Airplane Mode = OFF** (no phone pairing needed)
   - **MENU → Setup 4 → USB Connection = Mass Storage**, **USB LUN Setting = Multi**
   - Data-capable Micro-USB cable (not charge-only)

---

## Step 2 — Prepare macOS Workspace (`$HOME/a6400-mac`)

Check **Homebrew `libusb`** first! Without `libusb`, `pyusb` fails on macOS with `usb.core.NoBackendError: No backend available`.

```bash
set -e
WORKDIR="$HOME/a6400-mac"
mkdir -p "$WORKDIR" && cd "$WORKDIR"

# 1. Verify libusb (mandatory for pyusb on macOS)
if [ ! -f /opt/homebrew/lib/libusb-1.0.dylib ] && [ ! -f /usr/local/lib/libusb-1.0.dylib ]; then
  echo "libusb not found — installing via Homebrew..."
  brew install libusb
fi

# 2. Clone Sony-PMCA-RE & create isolated Python venv
[ -d Sony-PMCA-RE ] || git clone --depth 1 https://github.com/ma1co/Sony-PMCA-RE
[ -d venv ] || python3 -m venv venv
./venv/bin/pip install --quiet --upgrade pip
./venv/bin/pip install --quiet -r Sony-PMCA-RE/requirements.txt
```

---

## Step 3 — Fetch & Verify Latest Official Release (No Hardcoded Versions)

Download the **`Win-NoWSL`** ZIP from GitHub Releases (macOS uses only `local-boot-package/`, `tools/pmca_deploy_v3_clite.py`, `tools/build_autoexec_hook.py`, and `hook-stub.bin` inside it — never run `.exe`/`.dll`/`.bat`):

- **For A6400**: query `https://api.github.com/repos/PCIEARIA/A6400-Extra-Menu/releases/latest` and pick the asset matching `A6400-Tab7-LUT-3Sound-Win-NoWSL-*.zip` (or `A6400-Factory-Color-Reset-Patch-*.zip` for `color-reset`).
- **For A6100**: query `https://api.github.com/repos/PCIEARIA/A6400-Extra-Menu/releases` and pick the newest release tag containing `a6100` and its `A6100-Tab7-LUT-3Sound-Win-NoWSL-*.zip` asset.

```bash
cd "$HOME/a6400-mac"
MODEL="A6400" # Set to "A6100" for ILCE-6100

python3 - "$MODEL" <<'PY'
import json, sys, urllib.request

model = sys.argv[1]
if model == "A6400":
    rel = json.loads(urllib.request.urlopen(
        "https://api.github.com/repos/PCIEARIA/A6400-Extra-Menu/releases/latest"
    ).read())
    prefix = "A6400-Tab7-LUT-3Sound-Win-NoWSL-"
else:
    rels = json.loads(urllib.request.urlopen(
        "https://api.github.com/repos/PCIEARIA/A6400-Extra-Menu/releases"
    ).read())
    rel = next(r for r in rels if "a6100" in r["tag_name"].lower())
    prefix = "A6100-Tab7-LUT-3Sound-Win-NoWSL-"

asset = next(a for a in rel["assets"] if a["name"].startswith(prefix) and a["name"].endswith(".zip"))
print(f"TAG={rel['tag_name']}\nNAME={asset['name']}\nURL={asset['browser_download_url']}")
urllib.request.urlretrieve(asset["browser_download_url"], "pkg.zip")
PY

rm -rf pkgx package
unzip -q pkg.zip -d pkgx
# Handle either nested top-level folder or flat zip layout
if [ -d pkgx/local-boot-package ]; then
  mv pkgx package
else
  mv pkgx/* package && rmdir pkgx
fi
chmod -R u+w package

# Ensure tools/build_autoexec_hook.py is present (needed on first-time stock cameras; older ZIPs omitted it)
if [ ! -f package/tools/build_autoexec_hook.py ]; then
  curl -fsSL -o package/tools/build_autoexec_hook.py \
    https://raw.githubusercontent.com/PCIEARIA/A6400-Extra-Menu/main/tools/build_autoexec_hook.py
fi

# Fail-closed integrity check
python3 - <<'PY'
import hashlib, json, pathlib
pkg = pathlib.Path("package")
for req in [
    pkg / "local-boot-package/manifest.json",
    pkg / "local-boot-package/persistent/a6400-film-boot-v15.tar",
    pkg / "tools/pmca_deploy_v3_clite.py",
    pkg / "tools/build_autoexec_hook.py",
    pkg / "hook-stub.bin",
]:
    assert req.is_file(), f"Missing required file: {req}"
m = json.loads((pkg / "local-boot-package/manifest.json").read_text())
tar = (pkg / "local-boot-package/persistent/a6400-film-boot-v15.tar").read_bytes()
sha = hashlib.sha256(tar).hexdigest()
exp = m.get("boot_tar_sha256") or m.get("bundle_sha256")
assert not exp or sha == exp, f"SHA mismatch: {sha} != {exp}"
assert len(tar) < 160 * 1024, f"boot tar exceeds 160 KB safety cap: {len(tar)}"
print("VERIFIED OK | package_id:", m.get("package_id", sha[:16]), "| boot_tar:", len(tar), "B")
PY
```

Record the printed `package_id` to match against `--diag` after cold boot.

---

## Step 4 — Unmount Sony Volumes, Quit USB-Grabbing Apps & Verify USB PID

Ask the user to **power on the camera, plug in USB, and wait 8 seconds**, then run:

```bash
# 1. Unmount auto-mounted external Sony/ILCE volumes (PMCA requires exclusive USB access)
for v in /Volumes/*; do
  [ -d "$v" ] || continue
  info=$(diskutil info "$v" 2>/dev/null) || continue
  case "$info" in
    *Sony*|*SONY*|*ILCE*)
      echo "$info" | grep -q "Internal: *No" && {
        diskutil unmount "$v" >/dev/null 2>&1 || diskutil unmount force "$v" >/dev/null 2>&1
        echo "Unmounted: $v"
      }
      ;;
  esac
done

# 2. Quit macOS apps that hijack camera USB interfaces
osascript -e 'tell application "Photos" to quit' >/dev/null 2>&1 || true
osascript -e 'tell application "Image Capture" to quit' >/dev/null 2>&1 || true

# 3. Check Sony USB VID 0x054C PID
"$HOME/a6400-mac/venv/bin/python" - <<'PY'
import usb.core
PIDS = {
    0x0ca8: "A6400 Mass Storage (OK)",
    0x0ca9: "A6400 MTP (WRONG — switch camera USB Connection to Mass Storage)",
    0x0d12: "A6100 Mass Storage (OK)",
    0x0336: "Service Mode (A6400/A6100)",
    0x02a9: "Service Mode (A6100/Sony)",
}
devs = list(usb.core.find(find_all=True, idVendor=0x054C) or [])
if not devs:
    raise SystemExit("NO Sony USB device found — check cable, camera power, or run with sudo")
for d in devs:
    print(f"054c:{d.idProduct:04x} -> {PIDS.get(d.idProduct, 'Unknown PID')}")
PY
```

Do **not** proceed to Step 5 until a valid Mass Storage PID (`054c:0ca8` for A6400, `054c:0d12` for A6100) is detected.

---

## Step 5 — Execute Action (`sudo` Required on macOS for Raw USB)

Tell the user they will be prompted for their macOS login password and that **`install` takes 5–15 minutes — do NOT unplug or interrupt even when the camera LCD goes black**.

- **Install / Upgrade**:
  ```bash
  cd "$HOME/a6400-mac"
  sudo ./venv/bin/python package/tools/pmca_deploy_v3_clite.py package/local-boot-package \
    --pmca-dir Sony-PMCA-RE --auto-hook-stub package/hook-stub.bin --safe-serial
  ```
  Success marker: `V3_CLITE_DEPLOY_OK package=<package_id>` and `exit=0`.

- **Read-Only Diagnostics (`--diag`)**:
  ```bash
  cd "$HOME/a6400-mac"
  sudo ./venv/bin/python package/tools/pmca_deploy_v3_clite.py --diag --pmca-dir Sony-PMCA-RE
  ```

- **Rollback to 100% Stock (`--rollback`)**:
  ```bash
  cd "$HOME/a6400-mac"
  sudo ./venv/bin/python package/tools/pmca_deploy_v3_clite.py --rollback --pmca-dir Sony-PMCA-RE
  ```

---

## Step 6 — Cold Boot & Verification Criteria

After `V3_CLITE_DEPLOY_OK`, instruct the user:
1. Unplug USB → power off camera → **remove battery for 10 seconds** → reinsert battery.
2. Make sure an **SD card is inserted** (V5.4.2+ / A6100 V5.3.1+ boots stock when no SD card is present).
3. Power on → wait 10 seconds → press `MENU` → navigate to the rightmost **Tab 7 ("Mods / 模組")**.
4. Remind the user: before using Film Simulation LUTs, set **Picture Profile = OFF**, **Picture Effect = OFF**, **Creative Style = Standard**; before assigning `C1`/`C2`/`AEL` as a LUT hotkey, set that key to **`Not Set`** in Sony's `Custom Key (Shoot)` menu.

If running `--diag` to verify hardware success, check all 4 indicators:
- `TAB7_MLV2_INSTALLED` → `TAB7_MLV2_BOOT_GUARD_OK` → `TAB7_MLV2_BOOT_OK package=<package_id>` (matches Step 3)
- `free_kb` in `BOOT_GUARD_ARMED` is healthy (not near 0; `/etc` and `/tmp` share 12 MiB `nflasha10`)
- Switching LUTs changes `isp_apply` while `isp_fc_pa` stays constant (confirms live hardware ISP writes)

## Quick Troubleshooting

| Symptom | Fix |
| --- | --- |
| `usb.core.NoBackendError` | Run `brew install libusb` and verify `/opt/homebrew/lib/libusb-1.0.dylib` (Apple Silicon) or `/usr/local/lib/libusb-1.0.dylib` (Intel) |
| PMCA cannot see camera / timeout | Re-run Step 4 `diskutil unmount` + quit `Photos`/`Image Capture`; if stuck in Service Mode, remove battery 10 s and power back on |
| `No space left on device` during upload | Run `--rollback` first to clean `nflasha10` leftovers, then re-run `install` |
| Installed OK but no Tab 7 after boot | Check **Bluetooth = ON** (`Airplane Mode = OFF`) and confirm an **SD card is inserted** (without an `A6400_OFF` file) |
| Legacy upgrade gets USB busy / timeout | Eject SD card (or add `A6400_OFF`), cold-boot with battery pull 10 s into pure stock, then run `install` |
