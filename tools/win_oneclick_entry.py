#!/usr/bin/env python3
"""Bundled Windows one-click entry point for A6400/A6100 deployment without WSL2 or Zadig GUI."""
import os
import sys
import time
import traceback
from pathlib import Path

import build_autoexec_hook  # ensure bundled for blank-camera patching
import pmca_deploy_v3_clite as deployer
import win_usb_driver as windrv


def run_smoke_test(root, meipass):
    """Verify bundled PMCA dependencies, libusb0 backend, and hook-stub.bin inside frozen EXE."""
    from pmca.commands.usb import senserShellCommand  # noqa: F401
    import usb.backend.libusb0 as b0

    stub_candidates = [root / "hook-stub.bin"]
    if meipass:
        stub_candidates.append(Path(meipass) / "hook-stub.bin")
    if not any(p.is_file() for p in stub_candidates):
        raise RuntimeError("Missing bundled hook-stub.bin")
    if b0.get_backend() is None:
        raise RuntimeError("libusb0 backend (libusb0.dll) could not load")
    install = deployer.build_install_steps(True, [])
    if (not install[0].startswith(": > /tmp/disable_hook") or
            any("rm -f /tmp/disable_hook" in step for step in install) or
            any(step == "/bin/busybox rm -f /tmp/a6400-film-boot-v15.tar"
                for step in deployer.build_backup_steps())):
        raise RuntimeError("Bundled installer recovery checks failed")
    if not callable(deployer.read_package) or not callable(deployer.finish_install):
        raise RuntimeError("Bundled installer is missing package validation")
    print("WIN_ONECLICK_RECOVERY_OK", flush=True)
    print("WIN_ONECLICK_SMOKE_OK", flush=True)


def base_dir():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def run_deployer_argv(argv):
    old_argv = sys.argv
    sys.argv = argv
    try:
        deployer.main()
        return 0
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 1
    finally:
        sys.argv = old_argv


def parse_lang_arg(argv):
    """Extract `--lang tc|sc` or `--lang=...` and return (lang, remaining_argv)."""
    lang = ""
    rest = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("--lang", "-l") and i + 1 < len(argv):
            lang = argv[i + 1].strip().lower()
            i += 2
            continue
        if a.startswith("--lang="):
            lang = a.split("=", 1)[1].strip().lower()
            i += 1
            continue
        rest.append(a)
        i += 1
    if lang not in ("", "tc", "sc"):
        raise SystemExit(f"Unsupported --lang '{lang}' (use 'tc' or 'sc')")
    return lang, rest


def select_package_dir(root, lang="", interactive=None):
    """Select Traditional Chinese (tc) or Simplified Chinese (sc) package directory."""
    root = Path(root)
    pkg_tc = root / "local-boot-package-tc"
    pkg_sc = root / "local-boot-package-sc"
    pkg_single = root / "local-boot-package"

    if lang == "sc":
        if pkg_sc.is_dir():
            return pkg_sc
        raise FileNotFoundError(f"找不到簡體中文套件目錄：{pkg_sc}")
    if lang == "tc":
        if pkg_tc.is_dir():
            return pkg_tc
        if pkg_single.is_dir():
            return pkg_single
        raise FileNotFoundError(f"找不到繁體中文套件目錄：{pkg_tc}")

    if pkg_tc.is_dir() and pkg_sc.is_dir():
        is_tty = sys.stdin.isatty() if interactive is None else bool(interactive)
        if not is_tty:
            return pkg_tc
        print(
            "\n請選擇要安裝的介面語言版本（務必與相機系統語言一致）：\n"
            "  [1] 繁體中文版（相機系統語言請設為「繁體中文」）\n"
            "  [2] 簡體中文版（相機系統語言請設為「简体中文」）",
            flush=True,
        )
        while True:
            ans = input("請輸入 1 或 2（直接按 Enter 預設 1 繁體中文）：").strip().lower()
            if ans in ("", "1", "tc"):
                print("[*] 已選擇：繁體中文版", flush=True)
                return pkg_tc
            if ans in ("2", "sc"):
                print("[*] 已選擇：簡體中文版", flush=True)
                return pkg_sc
            print("輸入無效，請輸入 1 或 2。", flush=True)

    if pkg_tc.is_dir():
        return pkg_tc
    if pkg_sc.is_dir():
        return pkg_sc
    if pkg_single.is_dir():
        return pkg_single
    raise FileNotFoundError(f"找不到開機套件目錄：{pkg_single}")


def _enable_win_vt():
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        h = k32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_uint32()
        if k32.GetConsoleMode(h, ctypes.byref(mode)):
            if k32.SetConsoleMode(h, mode.value | 0x0004):
                return True
    except Exception:
        pass
    return False


def print_bt_red_warning():
    use_ansi = _enable_win_vt() or sys.platform != "win32"
    r = "\033[91;1m" if use_ansi else ""
    z = "\033[0m" if use_ansi else ""
    print(
        f"{r}!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!\n"
        "  【重要必開！】相機一定要開啟「藍牙功能 = 開」(飛航模式 = 關)！\n"
        "  [IMPORTANT] CAMERA BLUETOOTH MUST BE ON (Airplane=OFF)!\n"
        "  - 完全不用配對手機，只要切到「開」；不開藍牙 100% 沒選單！\n"
        "  - 同時確認「觸控操作 = 開」，刷完拔電池 10 秒再輕觸螢幕！\n"
        f"!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!{z}",
        flush=True,
    )


def main():
    if "-h" in sys.argv[1:] or "--help" in sys.argv[1:]:
        sys.exit(run_deployer_argv(["pmca_deploy_v3_clite.py", "--help"]))

    root = base_dir()
    meipass = getattr(sys, "_MEIPASS", "")
    extra_paths = [str(root)] + ([str(meipass)] if meipass else [])
    os.environ["PATH"] = os.pathsep.join(extra_paths) + os.pathsep + os.environ.get("PATH", "")

    if "--smoke-test" in sys.argv[1:]:
        run_smoke_test(root, meipass)
        sys.exit(0)

    if "--restore-driver" in sys.argv:
        sys.exit(windrv.restore_default_drivers())

    if sys.stdin.isatty() and not any(a in sys.argv[1:] for a in ("--diag", "--rollback", "--smoke-test")):
        print(
            "========================================================\n"
            "  A6400 / A6100 Windows 免 WSL2 / 免 Zadig 一鍵部署工具\n"
            "  版本：V4.1 SLEM (hany) — 無需 WSL2、無需安裝 Python\n"
            "  1. 安裝時可選擇「繁體中文」或「簡體中文」介面\n"
            "  2. 相機設為：USB連線 = 大容量儲存、USB LUN = 多重\n"
            "  3. 記憶卡先建好 /A6400/TEST/，插線後靜置 8 秒再繼續\n"
            "========================================================",
            flush=True,
        )
        print_bt_red_warning()

    lang, rem = parse_lang_arg(sys.argv[1:])
    wdi_exe = root / "wdi-simple.exe"
    hook_file = root / "a6400-autoexec.so"
    stub_candidates = [root / "hook-stub.bin"]
    if meipass:
        stub_candidates.append(Path(meipass) / "hook-stub.bin")
    stub_file = next((p for p in stub_candidates if p.is_file()), None)

    passthrough = [a for a in rem if a != "--no-auto-driver"]
    auto_driver = "--no-auto-driver" not in rem and sys.platform == "win32" and wdi_exe.is_file()

    if any(a in ("--diag", "--rollback") for a in passthrough):
        argv = ["pmca_deploy_v3_clite.py", *passthrough, "--safe-serial", "--yes"]
        if auto_driver:
            windrv.ensure_mass_storage_driver(wdi_exe)
        rc = run_deployer_argv(argv)
        if rc == 1 and auto_driver:
            if windrv.ensure_service_driver(wdi_exe):
                time.sleep(2.0)
                rc = run_deployer_argv(argv)
        sys.exit(rc)

    try:
        pkg_dir = select_package_dir(root, lang=lang)
    except FileNotFoundError as exc:
        print(f"[!] {exc}", file=sys.stderr)
        sys.exit(1)

    argv = ["pmca_deploy_v3_clite.py", str(pkg_dir), "--safe-serial", "--yes"]
    if "--ram-once" in passthrough:
        pass
    elif hook_file.is_file():
        argv.extend(["--install-hook", str(hook_file)])
    elif stub_file is not None:
        argv.extend(["--auto-hook-stub", str(stub_file)])
    argv.extend(passthrough)

    if auto_driver:
        windrv.ensure_mass_storage_driver(wdi_exe)

    rc = run_deployer_argv(argv)
    if rc == 1 and auto_driver:
        print("[*] 偵測到切換服務模式後可能需要補綁 054C:0336 驅動，正在自動處理...", flush=True)
        if windrv.ensure_service_driver(wdi_exe):
            time.sleep(2.0)
            rc = run_deployer_argv(argv)
    if rc == 0 and "--ram-once" in passthrough:
        print("照片模块已临时加载，默认关闭。保持本次供电，通过模组菜单开启“超宽幅”。重启会清除加载。", flush=True)
        print("退出 USB 服务模式后的连续使用仍需真机确认。", flush=True)
    elif rc == 0:
        print_bt_red_warning()
        print(
            "========================================================\n"
            "  [+] 安裝完成！接下來請依序操作：\n"
            "  1. 拔掉 USB 線 -> 確認相機「藍牙功能 = 開」且「觸控操作 = 開」\n"
            "  2. 關機 -> 取出電池等 10 秒 -> 裝回再開機\n"
            "  3. 開機靜置等 10 秒 -> 輕觸螢幕並放開一次 -> 等 2 秒\n"
            "  4. 同時長按「MENU + 放大鏡(AEL)」2 秒即可叫出選單！\n"
            "  ※ 如需讓電腦恢復正常讀卡機，請雙擊「一鍵還原預設讀卡機.bat」。\n"
            "========================================================",
            flush=True,
        )
    sys.exit(rc)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        traceback.print_exc()
        sys.exit(1)
