"""Offline PhotoScope239 SMOD capture through the real Mod Loader v2 entry point."""

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import time

from photo_scope_239_qemu import BIONZ_COMMIT, PROBE, guest_uptime, hold_guest_shutter, inspect_jpeg


def verify_outputs(images, cropped_names):
    if not images or len(images) != len(cropped_names):
        raise ValueError('The virtual card does not contain every requested shot')
    for name, cropped in cropped_names.items():
        image = images[name]
        height = 2512 if cropped else 4000
        preview = [1616, 676] if cropped else [1616, 1080]
        thumbnail = [160, 67] if cropped else [160, 120]
        if ([image['width'], image['height']] != [6000, height] or
                image['exif_size'] != [6000, height] or image['frame_sizes'] != [[6000, height], preview] or
                image['thumbnail_size'] != thumbnail or
                not image['preview_rgb_mae'] or
                any(channel > 8 for metric in image['preview_rgb_mae'] for channel in metric)):
            raise ValueError(f'JPEG, EXIF, preview or thumbnail verification failed for {name}')


def inspect_guides(path, rows=(89, 390), span=(60, 580)):
    from PIL import Image

    image = Image.open(path).convert('RGB')
    if image.size != (640, 480):
        raise ValueError('Guide receipt requires the native 640x480 LCD surface')
    coverage = []
    for y in rows:
        changed = 0
        for x in range(*span):
            pixel = image.getpixel((x, y))
            above = image.getpixel((x, y - 1))
            below = image.getpixel((x, y + 1))
            # RGBA4444 0xfff8 uses alpha 8/15. A white test bar at 235
            # therefore changes by only ten levels, while a black bar changes by 136.
            references = (above, below)
            if (max(pixel) - min(pixel) <= 3 and any(
                    max(abs(value - (255 * 136 + background * 119) // 255)
                        for value, background in zip(pixel, reference)) <= 3 and
                    max(abs(value - background) for value, background in zip(pixel, reference)) >= 6
                    for reference in references)):
                changed += 1
        coverage.append(changed / (span[1] - span[0]))
    return {'rows': list(rows), 'coverage': coverage, 'visible': all(value >= 0.8 for value in coverage)}


def run(args):
    if args.out_dir.exists():
        raise ValueError('Choose a new report directory')
    args.out_dir.mkdir(parents=True)
    PROBE.inspect_firmware(args.firmware_root)
    commit = subprocess.check_output(['git', '-C', str(args.bionz_root), 'rev-parse', 'HEAD'], text=True).strip()
    if commit != BIONZ_COMMIT:
        raise ValueError('Unexpected QEMU runner source')
    sys.path.insert(0, str(args.bionz_root))
    from tools.research import qemu_packaged_runner as packaged
    from tools.research.qemu_media import verify_arw
    from PIL import Image

    report = {'camera_accessed': False, 'sensor_pixels': False, 'hardware_verified': False,
              'bionz_commit': commit, 'shots': args.shots, 'raw_jpeg': args.raw_jpeg,
              'raw_only': args.raw_only,
              'code_injected_by_gdb': False, 'loader': None, 'result': 'error'}
    qemu_root = Path(os.environ.get('A6400_QEMU_DIR', str(packaged.DEFAULT_QEMU_DIR)))
    for name, path in (('qemu_binary_sha256', qemu_root / 'build/qemu-system-arm'),
                       ('qemu_sa_model_sha256', qemu_root / 'hw/misc/cxd90014_sa.c')):
        report[name] = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
    packaged.DEFAULT_ULOGIO = args.data_dir / 'ulogio.bin'
    # Use the existing model's documented capture handshake recovery for repeat shots.
    os.environ['CAIF_CAPTURE_SYNC'] = '1'
    try:
        with tempfile.TemporaryDirectory(prefix='photo-scope-module-') as temporary:
            scratch = Path(temporary)
            module = scratch / 'PhotoScope239.mod'
            original = (args.build_dir / 'PhotoScope239.mod').read_bytes()
            fixture = bytearray(original)
            if struct.unpack_from('<2I', fixture) != (0x444F4D53, 2):
                raise ValueError('Expected SMOD v2')
            flags = struct.unpack_from('<I', fixture, 8)[0]
            if flags & 8:
                raise ValueError('Delivery module must default OFF')
            if not args.menu_check:
                struct.pack_into('<I', fixture, 8, flags | 8)
            module.write_bytes(fixture)
            modules = [module]
            if args.with_movie:
                modules.append(args.build_dir / 'MovieScope235.mod')
                report['movie_module_sha256'] = hashlib.sha256(modules[-1].read_bytes()).hexdigest()
            report['module_sha256'] = hashlib.sha256(original).hexdigest()
            report['fixture_sha256'] = hashlib.sha256(fixture).hexdigest()
            report['fixture_auto_on'] = not args.menu_check
            report['release_auto_on'] = bool(flags & 8)
            sd = scratch / 'sd.img'
            packaged.create_sdhc_fat32_image(sd, size_gib=4)
            exported = args.out_dir / 'capture'
            serial = None
            menu_visited = False
            try:
                with packaged.PackagedSession(scratch / 'run', args.data_dir, sd_image=sd,
                                               loader=args.build_dir / 'loader', mod=module,
                                               timeout_s=120) as session:
                    serial = scratch / 'run' / 'serial.log'

                    def uptime():
                        for attempt in range(3):
                            try:
                                return guest_uptime(session.sh('cat /proc/uptime'))
                            except ValueError:
                                if attempt == 2:
                                    raise

                    def wait_guest(seconds):
                        start = uptime()
                        deadline = time.monotonic() + 120
                        while uptime() < start + seconds:
                            if time.monotonic() >= deadline:
                                raise TimeoutError('Guest clock did not advance')
                            time.sleep(0.5)

                    def screenshot(tag):
                        path, _ = session.screendump(tag)
                        Image.open(path).save(args.out_dir / f'{tag}.png')

                    def wait_capture_file(number, cropped=False):
                        stage = scratch / f'file-completion-{number}'
                        before, after = stage / 'before', stage / 'after'
                        before.mkdir(parents=True)
                        folder = after / 'DCIM/100MSDCF'
                        folder.mkdir(parents=True)
                        kind = 'ARW' if args.raw_only else 'JPG'
                        name = f'DSC{number:05}.{kind}'
                        target = folder / name
                        with sd.open('rb') as stream:
                            partition = struct.unpack_from('<I', stream.read(512), 454)[0] * 512
                        deadline = time.monotonic() + args.timeout
                        previous = None
                        while time.monotonic() < deadline:
                            copied = subprocess.run(
                                ['mcopy', '-o', '-i', f'{sd}@@{partition}',
                                 f'::/DCIM/100MSDCF/{name}', str(target)],
                                env={**os.environ, 'MTOOLS_SKIP_CHECK': '1'},
                                capture_output=True, timeout=15)
                            if copied.returncode == 0:
                                try:
                                    if args.raw_only:
                                        verified = verify_arw(before, after, expected_size=(6048, 4024))
                                        if verified['preview_size'] != [1616, 1080]:
                                            raise ValueError('RAW full-frame preview changed')
                                    else:
                                        verify_outputs({name: inspect_jpeg(target)}, {name: cropped})
                                    digest = hashlib.sha256(target.read_bytes()).hexdigest()
                                    if digest == previous:
                                        field = 'raw_completion' if args.raw_only else 'jpeg_completion'
                                        report.setdefault(field, []).append({
                                            'number': number, 'sha256': digest, 'bytes': target.stat().st_size})
                                        return
                                    previous = digest
                                except (OSError, ValueError, RuntimeError):
                                    previous = None
                            wait_guest(2)
                        raise TimeoutError(f'{kind} file {name} did not complete on the virtual card')

                    def toggle_menu(tag):
                        nonlocal menu_visited
                        rear, _ = packaged.load_frontends()
                        # Sony remembers the tab, while core rebuilds its rows at index 1.
                        keys = ('menu', 'center') if menu_visited else (
                            'menu', 'disp', 'drive', 'exposure', 'center')
                        if args.with_movie:
                            keys = (*keys[:-1], 'exposure', keys[-1])
                        for index, name in enumerate(keys):
                            session.qmp.command('send-key', keys=[{'type': 'qcode', 'data': rear.KEYS[name]}],
                                                **{'hold-time': 120})
                            wait_guest(2)
                            screenshot(f'{tag}-menu-{index}-{name}')
                        session.press('menu', settle=0)
                        wait_guest(3)
                        menu_visited = True

                    report['boot'] = session.wait_liveview(120)
                    print('QEMU liveview ready', flush=True)
                    if not session.insert_sd():
                        raise RuntimeError('Virtual SD did not mount')
                    session.sh('dmesg -n 1')
                    wait_guest(12)
                    if args.raw_jpeg or args.raw_only:
                        rear, _ = packaged.load_frontends()
                        steps = [('menu', 3), ('center', 2.5), ('disp', 1.7)]
                        if args.raw_only:
                            steps.append(('disp', 1.7))
                        steps.extend([('center', 2.5), ('menu', 5.5)])
                        for index, (name, seconds) in enumerate(steps):
                            session.qmp.command('send-key', keys=[{'type': 'qcode', 'data': rear.KEYS[name]}],
                                                **{'hold-time': 120})
                            wait_guest(seconds)
                            screenshot(f'raw-menu-{index}')
                    if args.menu_check:
                        rear, moddev = packaged.load_frontends()
                        dev = moddev.ModDev(session.console, session.loader, modules,
                                           nudge=lambda: rear.press_control(session.qmp, 'menu'),
                                           staged=session.staged)
                        dev.wait_menu(240)
                        if args.ram_package:
                            spec = importlib.util.spec_from_file_location(
                                'ram_deployer', Path(__file__).resolve().parents[2] / 'tools/pmca_deploy_v3_clite.py')
                            deployer = importlib.util.module_from_spec(spec)
                            spec.loader.exec_module(deployer)
                            _, _, bundle, entries, _ = deployer.read_package(args.ram_package / 'local-boot-package')
                            if dict(entries).get('PhotoScope239.mod') != original:
                                raise ValueError('RAM package and build contain different photo modules')
                            session.sh('busybox mount -t tmpfs -o size=8192k tmpfs /tmp_bt')
                            session.sh('busybox mkdir -p /tmp_bt/v3c_up')
                            dev.place(moddev.GUEST_GUARD, session.loader / 'mlv2_guard_arm')
                            session.sh('busybox chmod 700 /tmp_bt/mlv2_guard')
                            dev.push('/tmp_bt/v3c_up/new-boot.tar', bundle.read_bytes())
                            report['ram_load_steps'] = []
                            for step in deployer.build_ram_load_steps():
                                output = session.sh(step + '; echo __RAM_RC=$?')
                                if '__RAM_RC=0' not in output:
                                    raise RuntimeError('RAM load failed: ' + output)
                                report['ram_load_steps'].append({'command': step, 'output': output})
                            output = session.sh('test ! -e /etc/ld.so.preload && test ! -e /tmp/autoexec.sh; echo __RAM_RC=$?')
                            if '__RAM_RC=0' not in output:
                                raise RuntimeError('RAM load unexpectedly installed startup files')
                            report['ram_startup_files_absent'] = True
                        else:
                            dev.install()
                        session.press('menu', settle=0)
                        wait_guest(5)
                        screenshot('default-off-menu')
                        loader_log = session.sh('cat /tmp_bt/mods/mod_loader.log')
                        report['loader'] = {
                            'installed': True, 'events': list(dev.status.get('events', [])),
                            'loader_log': loader_log, 'core_load': 'core_load' in loader_log,
                            'mod_on': 'mod_on' in loader_log, 'auto_on': 'auto_on' in loader_log,
                        }
                        if not report['loader']['core_load']:
                            raise RuntimeError('Mod Loader did not list the delivery module')
                        if not args.with_movie and (report['loader']['mod_on'] or report['loader']['auto_on']):
                            raise RuntimeError('Delivery module unexpectedly enabled itself')
                        if args.with_movie:
                            report['movie_default_status'] = session.sh('cat /tmp_bt/mods/movie_scope_235.state')
                            if [int(value, 16) for value in report['movie_default_status'].split()[:2]] != [2, 1]:
                                raise RuntimeError('Companion movie module was not verified and OFF')
                            if 'enabled' in session.sh('cat /tmp_bt/mods/photo_scope_239.log 2>/dev/null'):
                                raise RuntimeError('Photo module unexpectedly enabled itself')
                        session.press('menu', settle=0)
                        wait_guest(3)
                        screenshot('default-off')
                        report['default_off_guides'] = inspect_guides(args.out_dir / 'default-off.png')
                        if report['default_off_guides']['visible']:
                            raise RuntimeError('Default OFF still showed scope guides')
                        toggle_menu('enable')
                        report['menu_on_log'] = session.sh('cat /tmp_bt/mods/photo_scope_239.log')
                        if 'enabled' not in report['menu_on_log']:
                            raise RuntimeError('MENU did not enable the delivery module')
                    else:
                        report['loader'] = session.load_mod(args.out_dir)
                        if not report['loader']['mod_on']:
                            raise RuntimeError('Mod Loader did not enable PhotoScope239')
                    print('Mod Loader enabled PhotoScope239', flush=True)
                    wait_guest(5)
                    screenshot('before_shutter')
                    report['lcd_guides'] = inspect_guides(args.out_dir / 'before_shutter.png')
                    if not report['lcd_guides']['visible']:
                        raise RuntimeError('LCD scope guides were absent from the photo view')
                    if args.evf_check:
                        session.press('eye-sensor', settle=0)
                        wait_guest(6)
                        screenshot('evf-guides')
                        report['evf_guides'] = inspect_guides(args.out_dir / 'evf-guides.png',
                                                             (106, 373), (10, 630))
                        if not report['evf_guides']['visible']:
                            raise RuntimeError('EVF scope guides were absent')
                        session.press('eye-sensor', settle=0)
                        wait_guest(6)
                        screenshot('lcd-after-evf')
                        if not inspect_guides(args.out_dir / 'lcd-after-evf.png')['visible']:
                            raise RuntimeError('LCD scope guides did not return after EVF')
                    expected = {}
                    for shot in range(args.shots):
                        before = session.sh('cat /tmp_bt/mods/photo_scope_239.log 2>/dev/null')
                        completed = before.count('jpeg-cropped')
                        hold_guest_shutter(session.qmp, wait_guest)
                        print(f'Shutter {shot + 1} sent', flush=True)
                        if args.raw_only:
                            wait_capture_file(shot + 1)
                            wait_guest(5)
                            screenshot(f'raw-shot-{shot + 1}')
                            continue
                        deadline = time.monotonic() + args.timeout
                        while time.monotonic() < deadline:
                            log = session.sh('cat /tmp_bt/mods/photo_scope_239.log 2>/dev/null')
                            if log.count('jpeg-cropped') > completed:
                                break
                            if 'crop-failed' in log:
                                raise RuntimeError('Module rejected the capture parameters')
                            if serial.exists() and b'Entering exception monitor' in serial.read_bytes():
                                raise RuntimeError('Guest entered exception monitor')
                            time.sleep(2)
                        else:
                            raise TimeoutError('Module did not finish the requested crop')
                        wait_capture_file(shot + 1, cropped=True)
                        wait_guest(10)
                        screenshot(f'shot-{shot + 1}')
                        expected[f'DCIM/100MSDCF/DSC{shot + 1:05}.JPG'] = True
                    if args.playback_check:
                        session.press('play', settle=0)
                        wait_guest(10)
                        screenshot('cropped-playback')
                        report['playback_guides'] = inspect_guides(args.out_dir / 'cropped-playback.png')
                        if report['playback_guides']['visible']:
                            raise RuntimeError('Photo guides remained over playback')
                        session.press('shutter-half', settle=0)
                        wait_guest(5)
                        screenshot('photo-after-playback')
                        report['guides_after_playback'] = inspect_guides(args.out_dir / 'photo-after-playback.png')
                        if not report['guides_after_playback']['visible']:
                            raise RuntimeError('Photo guides did not return after playback')
                    if args.off_check:
                        toggle_menu('off')
                        log = session.sh('cat /tmp_bt/mods/photo_scope_239.log')
                        if 'disabled' not in log:
                            raise RuntimeError('MENU navigation did not switch the module OFF')
                        screenshot('module-off')
                        report['lcd_guides_off'] = inspect_guides(args.out_dir / 'module-off.png')
                        if report['lcd_guides_off']['visible']:
                            raise RuntimeError('LCD guides remained after switching OFF')
                        hold_guest_shutter(session.qmp, wait_guest)
                        print('Stock shutter after OFF sent', flush=True)
                        wait_capture_file(args.shots + 1)
                        screenshot('stock-after-off')
                        if not args.raw_only:
                            expected[f'DCIM/100MSDCF/DSC{args.shots + 1:05}.JPG'] = False
                    report['module_log'] = session.sh('cat /tmp_bt/mods/photo_scope_239.log')
                    if args.cold_boot_check and args.off_check:
                        toggle_menu('on-before-cold-boot')
                        report['before_cold_boot_log'] = session.sh('cat /tmp_bt/mods/photo_scope_239.log')
                        if report['before_cold_boot_log'].rfind('enabled') < report['before_cold_boot_log'].rfind('disabled'):
                            raise RuntimeError('Module did not return ON before the cold boot')
                    session.eject_sd()
                    wait_guest(3)
                if serial and serial.exists():
                    shutil.copyfile(serial, args.out_dir / 'serial.log')
                if args.cold_boot_check:
                    with packaged.PackagedSession(scratch / 'cold-boot', args.data_dir, sd_image=sd,
                                                   loader=args.build_dir / 'loader', mod=module,
                                                   timeout_s=120) as session:
                        serial = scratch / 'cold-boot' / 'serial.log'
                        report['cold_boot'] = {'boot': session.wait_liveview(120)}
                        if not session.insert_sd():
                            raise RuntimeError('Virtual SD did not mount after the cold boot')
                        session.sh('dmesg -n 1')
                        wait_guest(12)
                        if args.ram_package:
                            output = session.sh('test ! -e /tmp_bt/mods/PhotoScope239.mod && '
                                                'test ! -e /etc/ld.so.preload && test ! -e /tmp/autoexec.sh; '
                                                'echo __RAM_CLEARED=$?')
                            if '__RAM_CLEARED=0' not in output:
                                raise RuntimeError('Cold boot retained RAM module or persistent startup files')
                            report['cold_boot']['ram_cleared_before_reload'] = True
                        rear, moddev = packaged.load_frontends()
                        dev = moddev.ModDev(session.console, session.loader, modules,
                                           nudge=lambda: rear.press_control(session.qmp, 'menu'),
                                           staged=session.staged)
                        dev.wait_menu(240)
                        dev.install()
                        session.press('menu', settle=0)
                        wait_guest(5)
                        loader_log = session.sh('cat /tmp_bt/mods/mod_loader.log')
                        report['cold_boot']['loader_log'] = loader_log
                        if ('core_load' not in loader_log or
                                (not args.with_movie and ('mod_on' in loader_log or 'auto_on' in loader_log))):
                            raise RuntimeError('Cold-boot delivery module did not remain OFF')
                        if args.with_movie:
                            movie_status = session.sh('cat /tmp_bt/mods/movie_scope_235.state')
                            report['cold_boot']['movie_status'] = movie_status
                            if [int(value, 16) for value in movie_status.split()[:2]] != [2, 1]:
                                raise RuntimeError('Cold-boot companion movie module did not remain OFF')
                        session.press('menu', settle=0)
                        wait_guest(3)
                        screenshot('cold-boot-default-off')
                        report['cold_boot']['guides'] = inspect_guides(args.out_dir / 'cold-boot-default-off.png')
                        if report['cold_boot']['guides']['visible']:
                            raise RuntimeError('Cold boot retained scope guides')
                        # Camera Backup may reset photo quality in this model. Verify
                        # a stock JPEG independently of the first boot's RAW selection.
                        hold_guest_shutter(session.qmp, wait_guest)
                        number = args.shots + int(args.off_check) + 1
                        wait_capture_file(number)
                        screenshot('cold-boot-stock-shot')
                        report['cold_boot']['module_log'] = session.sh('cat /tmp_bt/mods/photo_scope_239.log 2>/dev/null')
                        if 'jpeg-cropped' in report['cold_boot']['module_log']:
                            raise RuntimeError('Cold boot unexpectedly cropped a new photo')
                        if not args.raw_only:
                            expected[f'DCIM/100MSDCF/DSC{number:05}.JPG'] = False
                        session.eject_sd()
                        wait_guest(3)
            finally:
                if serial and serial.exists():
                    target = 'cold-boot-serial.log' if serial.parent.name == 'cold-boot' else 'serial.log'
                    shutil.copyfile(serial, args.out_dir / target)
                report['files'] = packaged.export_sd_tree(sd, exported)
            report['jpegs'] = {str(path.relative_to(exported)): inspect_jpeg(path)
                               for path in exported.rglob('*.JPG')}
            if args.raw_only:
                if report['jpegs'] or 'jpeg-cropped' in report['module_log']:
                    raise ValueError('RAW-only mode unexpectedly produced a cropped JPEG')
            else:
                verify_outputs(report['jpegs'], expected)
            if args.raw_jpeg or args.raw_only:
                raw_files = sorted(exported.rglob('*.ARW'))
                if len(raw_files) != args.shots + int(args.off_check):
                    raise ValueError('RAW mode did not produce every requested ARW file')
                report['raw'] = []
                for raw in raw_files:
                    before = scratch / raw.stem
                    before.mkdir()
                    for other in raw_files:
                        if other != raw:
                            marker = before / other.relative_to(exported)
                            marker.parent.mkdir(parents=True, exist_ok=True)
                            marker.touch()
                    result = verify_arw(before, exported, expected_size=(6048, 4024))
                    if result['preview_size'] != [1616, 1080]:
                        raise ValueError('RAW full-frame preview changed')
                    data = raw.read_bytes()
                    offset = result['strip_offset']
                    result['raw_strip_sha256'] = hashlib.sha256(
                        data[offset:offset + result['strip_bytes']]).hexdigest()
                    report['raw'].append(result)
                if args.off_check:
                    raw_hashes = [entry['raw_strip_sha256'] for entry in report['raw']]
                    report['raw_synthetic_samples_match_off'] = len(set(raw_hashes)) == 1
                    if not report['raw_synthetic_samples_match_off']:
                        raise ValueError('Synthetic RAW samples changed between module ON and OFF')
            report['result'] = 'captured'
    except Exception as error:
        report['error'] = f'{type(error).__name__}: {error}'
    finally:
        (args.out_dir / 'report.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report, indent=2))
    return 0 if report['result'] == 'captured' else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--firmware-root', type=Path, required=True)
    parser.add_argument('--data-dir', type=Path, required=True)
    parser.add_argument('--build-dir', type=Path, required=True)
    parser.add_argument('--out-dir', type=Path, required=True)
    parser.add_argument('--bionz-root', type=Path, default=Path('/opt/bionz'))
    parser.add_argument('--shots', type=int, choices=range(1, 17), default=2)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--raw-jpeg', action='store_true')
    mode.add_argument('--raw-only', action='store_true')
    parser.add_argument('--off-check', action='store_true')
    parser.add_argument('--evf-check', action='store_true')
    parser.add_argument('--playback-check', action='store_true',
                        help='Inspect cropped playback, absence of guides and return to photo view')
    parser.add_argument('--menu-check', action='store_true',
                        help='Keep the exact delivery SMOD and enable it through MENU from default OFF')
    parser.add_argument('--with-movie', action='store_true',
                        help='Load MovieScope235 alongside the default-OFF photo module')
    parser.add_argument('--ram-package', type=Path,
                        help='Execute the installer RAM-only steps with this validated package')
    parser.add_argument('--cold-boot-check', action='store_true',
                        help='After ending ON, cold boot a fresh guest and verify default OFF plus a stock photo')
    parser.add_argument('--timeout', type=float, default=300)
    args = parser.parse_args()
    if args.cold_boot_check and (not args.menu_check or args.raw_only):
        parser.error('--cold-boot-check requires --menu-check and JPEG output')
    if args.with_movie and not args.menu_check:
        parser.error('--with-movie requires --menu-check')
    if args.ram_package and (not args.menu_check or args.with_movie):
        parser.error('--ram-package requires --menu-check and loads only PhotoScope239')
    return run(args)


if __name__ == '__main__':
    raise SystemExit(main())
