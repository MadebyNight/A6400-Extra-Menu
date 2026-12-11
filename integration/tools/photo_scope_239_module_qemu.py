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

from photo_scope_239_qemu import BIONZ_COMMIT, PROBE, guest_uptime, hold_guest_shutter, inspect_jpeg, wait_guest_clock


def verify_guest_log(data):
    if b'Entering exception monitor' in data:
        raise RuntimeError('Guest entered exception monitor; the run cannot continue as a valid baseline')


def recording_visible(path):
    from PIL import Image

    with Image.open(path) as image:
        pixels = image.convert('RGB').crop((0, 330, 130, 415)).getdata()
        return sum(red > 150 and green < 90 and blue < 90 for red, green, blue in pixels) >= 40


def verify_outputs(images, cropped_names, native_wide=False, stock_wide=None):
    if not images or len(images) != len(cropped_names):
        raise ValueError('The virtual card does not contain every requested shot')
    for name, cropped in cropped_names.items():
        image = images[name]
        wide = native_wide if stock_wide is None else stock_wide
        height = 2512 if cropped else (3376 if wide else 4000)
        preview = ([1920, 803] if native_wide else [1616, 676]) if cropped else ([1920, 1080] if wide else [1616, 1080])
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


def inspect_masks(path, rows=(89, 391), span=(80, 380)):
    from PIL import Image

    image = Image.open(path).convert('RGB')
    if image.size != (640, 480):
        raise ValueError('Mask receipt requires the native 640x480 LCD surface')
    bands = (range(rows[0] - 16, rows[0] - 4), range(rows[1] + 4, rows[1] + 16))
    coverage = [sum(max(image.getpixel((x, y))) <= 3 for y in band for x in range(*span)) /
                (len(band) * (span[1] - span[0])) for band in bands]
    center = [image.getpixel((x, 240)) for x in range(*span)]
    levels = [sum(pixel) / 3 for pixel in center]
    contrast = max(levels) - min(levels)
    center_black = sum(max(pixel) <= 3 for pixel in center) / len(center)
    # Check both sides of each boundary, across the viewport. Bottom HUD icons
    # occupy x=390..540, so use the unobstructed strip for opacity and sample
    # the full width near the top edge, where the synthetic source is bright.
    viewport = (50, 590) if rows == (89, 391) else (0, 640)
    edge_span = range(viewport[0] + 4, viewport[1] - 4)
    # Native SteadyShot OFF icon appears at x=375..425 after half-press.
    # It is a HUD layer above the LCD 16:9 mask, not a hole in the mask.
    inside_span = [x for x in edge_span if rows != (61, 419) or not 375 <= x <= 425]
    top_inside = sum(max(image.getpixel((x, rows[0] - 4))) <= 3 for x in inside_span) / len(inside_span)
    top_outside = sum(max(image.getpixel((x, rows[0] + 4))) > 3 for x in edge_span) / len(edge_span)
    bottom_inside = sum(max(image.getpixel((x, rows[1] + 4))) <= 3 for x in range(*span)) / (span[1] - span[0])
    bottom_outside = sum(max(image.getpixel((x, rows[1] - 4))) > 3 for x in range(*span)) / (span[1] - span[0])
    edges = [top_inside, top_outside, bottom_inside, bottom_outside]
    valid_center = contrast >= 30 and center_black < 0.6
    return {'rows': list(rows), 'coverage': coverage, 'center_contrast': contrast,
            'center_black_fraction': center_black,
            'span': list(span), 'edge_coverage': edges, 'valid_center': valid_center,
            'visible': all(value >= 0.95 for value in coverage + edges) and valid_center}


def verify_unmasked(path, rows=(89, 391)):
    receipt = inspect_masks(path, rows)
    if (not receipt['valid_center'] or receipt['visible'] or
            any(value >= 0.95 for value in receipt['coverage'])):
        raise ValueError('OFF requires a visible synthetic source and no scope bands')
    return receipt


def verify_center_unchanged(before, after):
    from PIL import Image, ImageChops

    region = (80, 120, 380, 340)  # Above/below HUD, inside both native viewports.
    first = Image.open(before).convert('RGB').crop(region)
    second = Image.open(after).convert('RGB').crop(region)
    if ImageChops.difference(first, second).getbbox():
        raise ValueError('Photo mask changed the retained synthetic scene')
    return {'region': list(region), 'identical': True}


def verify_menu_surface(before, after):
    from PIL import Image, ImageChops

    first, second = Image.open(before).convert('RGB'), Image.open(after).convert('RGB')
    if first.size != second.size:
        raise ValueError('Menu surface size changed during the toggle')
    changed = sum(max(pixel) > 32 for pixel in ImageChops.difference(first, second).getdata())
    fraction = changed / (first.width * first.height)
    if fraction > 0.08:
        raise ValueError(f'Toggling the photo module changed {fraction:.1%} of the menu surface')
    return {'changed_fraction': fraction, 'maximum_fraction': 0.08}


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
              'native_wide': args.native_wide,
              'code_injected_by_gdb': False, 'loader': None, 'result': 'error'}
    display_failures = []
    qemu_root = Path(os.environ.get('A6400_QEMU_DIR', str(packaged.DEFAULT_QEMU_DIR)))
    for name, path in (('qemu_binary_sha256', qemu_root / 'build/qemu-system-arm'),
                       ('qemu_sa_model_sha256', qemu_root / 'hw/misc/cxd90014_sa.c')):
        report[name] = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
    packaged.DEFAULT_ULOGIO = args.data_dir / 'ulogio.bin'
    # Use the existing model's documented capture handshake recovery for repeat shots.
    os.environ['CAIF_CAPTURE_SYNC'] = '1'
    original_env = packaged.build_wbi_env
    if args.movie_check:
        def movie_env(**kwargs):
            env = original_env(**kwargs)
            env.update(EMOUNT_LENS=args.movie_lens, PL330_DMA='1', AUDIO_IO='1', CODEC_LIMITS='1')
            return env
        packaged.build_wbi_env = movie_env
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
            if args.with_lut:
                modules.append(args.build_dir / 'FilmSimLUT.mod')
                report['lut_module_sha256'] = hashlib.sha256(modules[-1].read_bytes()).hexdigest()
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
                        if serial.exists():
                            verify_guest_log(serial.read_bytes())
                        for attempt in range(3):
                            try:
                                return guest_uptime(session.sh('cat /proc/uptime'))
                            except ValueError:
                                if attempt == 2:
                                    raise

                    def wait_guest(seconds):
                        wait_guest_clock(uptime, seconds)

                    def screenshot(tag):
                        path, _ = session.screendump(tag)
                        Image.open(path).save(args.out_dir / f'{tag}.png')

                    def wait_capture_file(number, cropped=False, stock_wide=None):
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
                        last_error = None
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
                                        preview = [1920, 1080] if args.native_wide else [1616, 1080]
                                        if verified['preview_size'] != preview:
                                            raise ValueError('Unexpected native RAW preview size')
                                    else:
                                        verify_outputs({name: inspect_jpeg(target)}, {name: cropped}, args.native_wide, stock_wide)
                                    digest = hashlib.sha256(target.read_bytes()).hexdigest()
                                    if digest == previous:
                                        field = 'raw_completion' if args.raw_only else 'jpeg_completion'
                                        report.setdefault(field, []).append({
                                            'number': number, 'sha256': digest, 'bytes': target.stat().st_size})
                                        return
                                    previous = digest
                                except (OSError, ValueError, RuntimeError) as error:
                                    last_error = f'{type(error).__name__}: {error}'
                                    previous = None
                            wait_guest(2)
                        report['module_log'] = session.sh('cat /tmp_bt/mods/photo_scope_239.log 2>/dev/null')
                        report['file_completion_error'] = last_error
                        screenshot(f'incomplete-{number}')
                        raise TimeoutError(f'{kind} file {name} did not complete on the virtual card: {last_error}')

                    def toggle_menu(tag):
                        nonlocal menu_visited
                        rear, _ = packaged.load_frontends()
                        # Sony remembers the tab, while core rebuilds its rows at index 1.
                        keys = ('menu', 'center') if menu_visited else (
                            'menu', 'disp', 'drive', 'exposure', 'center')
                        extra_rows = int(args.with_movie) + int(args.with_lut)
                        keys = (*keys[:-1], *('exposure',) * extra_rows, keys[-1])
                        for index, name in enumerate(keys):
                            session.qmp.command('send-key', keys=[{'type': 'qcode', 'data': rear.KEYS[name]}],
                                                **{'hold-time': 120})
                            wait_guest(2)
                            screenshot(f'{tag}-menu-{index}-{name}')
                        if tag == 'enable':
                            report['menu_surface'] = verify_menu_surface(
                                args.out_dir / f'{tag}-menu-{len(keys) - 2}-{keys[-2]}.png',
                                args.out_dir / f'{tag}-menu-{len(keys) - 1}-{keys[-1]}.png')
                        session.press('menu', settle=0)
                        wait_guest(3)
                        menu_visited = True

                    report['boot'] = session.wait_liveview(120)
                    verify_guest_log(serial.read_bytes())
                    print('QEMU liveview ready', flush=True)
                    if not session.insert_sd():
                        raise RuntimeError('Virtual SD did not mount')
                    session.sh('dmesg -n 1')
                    wait_guest(12)
                    if args.menu_check or args.raw_jpeg or args.raw_only:
                        rear, _ = packaged.load_frontends()
                        # Reconfirm the requested native quality in every mode.
                        # A JPEG-only boot can expose a black synthetic surface
                        # until the format menu publishes the capture context.
                        steps = [('menu', 3), ('center', 2.5)]
                        if args.raw_jpeg or args.raw_only:
                            steps.append(('disp', 1.7))
                        if args.raw_only:
                            steps.append(('disp', 1.7))
                        steps.extend([('center', 2.5), ('menu', 5.5)])
                        for index, (name, seconds) in enumerate(steps):
                            session.qmp.command('send-key', keys=[{'type': 'qcode', 'data': rear.KEYS[name]}],
                                                **{'hold-time': 120})
                            wait_guest(seconds)
                            screenshot(f'raw-menu-{index}')
                    if args.native_wide:
                        # User-selected stock 16:9, retained through ON and OFF.
                        # The format menu above leaves the cursor on File Format.
                        rear, _ = packaged.load_frontends()
                        for index, name in enumerate(('menu', 'exposure', 'exposure', 'exposure',
                                                       'center', 'exposure', 'center', 'menu')):
                            session.qmp.command('send-key', keys=[{'type': 'qcode', 'data': rear.KEYS[name]}],
                                                **{'hold-time': 120})
                            wait_guest(3)
                            screenshot(f'native-wide-{index}-{name}')
                        screenshot('native-wide-reference')
                        if args.fn_check:
                            session.press('fn', settle=0)
                            wait_guest(3)
                            screenshot('native-wide-fn')
                            session.press('fn', settle=0)
                            wait_guest(3)
                        # Keep 16:9 selected, but restore the native menu row
                        # used by the established Mods-tab navigation below.
                        for name in ('menu', 'disp', 'disp', 'disp', 'menu'):
                            session.qmp.command('send-key', keys=[{'type': 'qcode', 'data': rear.KEYS[name]}],
                                                **{'hold-time': 120})
                            wait_guest(2)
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
                        if args.with_lut:
                            # FilmSimLUT sorts first. Open its native action,
                            # choose the current preset and confirm ISP apply.
                            for index, name in enumerate(('menu', 'disp', 'drive', 'exposure', 'center', 'center')):
                                session.press(name, settle=0)
                                wait_guest(4)
                                screenshot(f'lut-select-{index}-{name}')
                            report['lut_log'] = session.sh('cat /tmp_bt/mods/film_sim_live.log 2>/dev/null')
                            if not all(token in report['lut_log'] for token in
                                       ('live_open_cs', 'ok_lock', 'isp_apply')):
                                raise RuntimeError('FilmSimLUT selection or ISP apply did not complete')
                            menu_visited = True  # Native picker returns to the remembered Mods tab.
                        screenshot('default-off')
                        report['default_off_guides'] = verify_unmasked(
                            args.out_dir / 'default-off.png', (61, 419) if args.native_wide else (89, 391))
                        if args.movie_check:
                            session.press('movie', settle=0)
                            wait_guest(3)  # Let the native start transition finish before STOP.
                            screenshot('default-off-movie')
                            if not recording_visible(args.out_dir / 'default-off-movie.png'):
                                raise RuntimeError('Stock recording did not reach the visible REC state')
                            session.press('movie', settle=0)
                            wait_guest(30)
                            screenshot('default-off-movie-return')
                            if recording_visible(args.out_dir / 'default-off-movie-return.png'):
                                raise RuntimeError('Stock recording did not stop; photo toggle was not attempted')
                        if args.fn_check:
                            session.press('fn', settle=0)
                            wait_guest(3)
                            screenshot('default-off-fn')
                            session.press('fn', settle=0)
                            wait_guest(3)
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
                    lcd_rows = (61, 419) if args.native_wide else (89, 391)
                    report['lcd_guides'] = inspect_masks(args.out_dir / 'before_shutter.png', lcd_rows)
                    if args.menu_check:
                        report['retained_scene'] = verify_center_unchanged(
                            args.out_dir / ('native-wide-reference.png' if args.native_wide else 'default-off.png'),
                            args.out_dir / 'before_shutter.png')
                    if not report['lcd_guides']['visible']:
                        report['module_log'] = session.sh('cat /tmp_bt/mods/photo_scope_239.log 2>/dev/null')
                        display_failures.append('LCD photo mask absent or center not visible')
                    if args.movie_check:
                        session.press('movie', settle=0)
                        wait_guest(3)
                        screenshot('enabled-movie')
                        if not recording_visible(args.out_dir / 'enabled-movie.png'):
                            raise RuntimeError('Recording with photo ON did not reach the visible REC state')
                        report['movie_surface'] = verify_menu_surface(
                            args.out_dir / 'default-off-movie.png', args.out_dir / 'enabled-movie.png')
                        report['movie_retained_scene'] = verify_center_unchanged(
                            args.out_dir / 'default-off-movie.png', args.out_dir / 'enabled-movie.png')
                        session.press('movie', settle=0)
                        wait_guest(30)
                        screenshot('photo-after-movie')
                        if recording_visible(args.out_dir / 'photo-after-movie.png'):
                            raise RuntimeError('Recording with photo ON did not stop')
                        report['guides_after_movie'] = inspect_masks(args.out_dir / 'photo-after-movie.png', lcd_rows)
                        if not report['guides_after_movie']['visible']:
                            display_failures.append('Photo mask did not return after movie')
                    if args.fn_check:
                        session.press('fn', settle=0)
                        wait_guest(3)
                        screenshot('enabled-fn')
                        report['fn_surface'] = verify_menu_surface(
                            args.out_dir / ('native-wide-fn.png' if args.native_wide else 'default-off-fn.png'),
                            args.out_dir / 'enabled-fn.png')
                        session.press('fn', settle=0)
                        wait_guest(3)
                        screenshot('photo-after-fn')
                        report['guides_after_fn'] = inspect_masks(args.out_dir / 'photo-after-fn.png', lcd_rows)
                        if not report['guides_after_fn']['visible']:
                            display_failures.append('Photo mask did not return after Fn')
                    if args.evf_check:
                        session.press('eye-sensor', settle=0)
                        wait_guest(6)
                        screenshot('evf-guides')
                        report['evf_guides'] = inspect_masks(args.out_dir / 'evf-guides.png',
                                                             (106, 374))
                        if not report['evf_guides']['visible']:
                            display_failures.append('EVF photo mask absent or center not visible')
                        session.press('eye-sensor', settle=0)
                        wait_guest(6)
                        screenshot('lcd-after-evf')
                        if not inspect_masks(args.out_dir / 'lcd-after-evf.png', lcd_rows)['visible']:
                            display_failures.append('LCD photo mask did not return after EVF')
                    expected = {}
                    for shot in range(args.shots):
                        before = session.sh('cat /tmp_bt/mods/photo_scope_239.log 2>/dev/null')
                        completed = before.count('jpeg-cropped')
                        hold_guest_shutter(session.qmp, wait_guest)
                        print(f'Shutter {shot + 1} sent', flush=True)
                        if args.raw_only:
                            wait_capture_file(shot + 1, cropped=True)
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
                        report['playback_guides'] = inspect_masks(args.out_dir / 'cropped-playback.png')
                        if report['playback_guides']['visible']:
                            raise RuntimeError('Photo guides remained over playback')
                        session.press('shutter-half', settle=0)
                        wait_guest(5)
                        screenshot('photo-after-playback')
                        report['guides_after_playback'] = inspect_masks(args.out_dir / 'photo-after-playback.png', lcd_rows)
                        if not report['guides_after_playback']['visible']:
                            display_failures.append('Photo mask did not return after playback')
                    if args.off_check:
                        toggle_menu('off')
                        log = session.sh('cat /tmp_bt/mods/photo_scope_239.log')
                        if 'disabled' not in log:
                            raise RuntimeError('MENU navigation did not switch the module OFF')
                        screenshot('module-off')
                        report['lcd_guides_off'] = verify_unmasked(args.out_dir / 'module-off.png', lcd_rows)
                        if args.menu_check:
                            report['off_retained_scene'] = verify_center_unchanged(
                                args.out_dir / 'default-off.png', args.out_dir / 'module-off.png')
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
                        verify_guest_log(serial.read_bytes())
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
                        report['cold_boot']['guides'] = verify_unmasked(args.out_dir / 'cold-boot-default-off.png')
                        # Camera Backup may reset photo quality in this model. Verify
                        # a stock JPEG independently of the first boot's RAW selection.
                        hold_guest_shutter(session.qmp, wait_guest)
                        number = args.shots + int(args.off_check) + 1
                        # This fresh guest uses the factory 3:2 Backup input.
                        wait_capture_file(number, stock_wide=False)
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
                               for path in (exported / 'DCIM').rglob('*.JPG')}
            if args.raw_only:
                if report['jpegs'] or 'jpeg-cropped' in report['module_log']:
                    raise ValueError('RAW-only mode unexpectedly produced a cropped JPEG')
            else:
                cold_name = f'DCIM/100MSDCF/DSC{args.shots + int(args.off_check) + 1:05}.JPG'
                if set(report['jpegs']) != set(expected):
                    raise ValueError('The virtual card contains missing or unexpected JPEG files')
                for name, cropped in expected.items():
                    verify_outputs({name: report['jpegs'][name]}, {name: cropped}, args.native_wide,
                                   False if args.cold_boot_check and name == cold_name else None)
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
                    preview = [1920, 1080] if args.native_wide else [1616, 1080]
                    if result['preview_size'] != preview:
                        raise ValueError('Unexpected native RAW preview size')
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
            report['capture_files_verified'] = True
            report['display_failures'] = display_failures
            if display_failures:
                raise RuntimeError('; '.join(display_failures))
            report['result'] = 'captured'
    except Exception as error:
        report['error'] = f'{type(error).__name__}: {error}'
    finally:
        packaged.build_wbi_env = original_env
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
    parser.add_argument('--native-wide', action='store_true',
                        help='Select stock 16:9 before loading; verify ON/OFF keep it and RAW samples are unchanged')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--raw-jpeg', action='store_true')
    mode.add_argument('--raw-only', action='store_true')
    parser.add_argument('--off-check', action='store_true')
    parser.add_argument('--evf-check', action='store_true')
    parser.add_argument('--fn-check', action='store_true',
                        help='Compare Fn with default OFF and verify the photo masks return')
    parser.add_argument('--movie-check', action='store_true',
                        help='Compare movie recording with photo OFF/ON, then return to stills')
    parser.add_argument('--movie-lens', choices=('none', 'selp1650'), default='selp1650',
                        help='Explicit lens model for movie transition control runs')
    parser.add_argument('--playback-check', action='store_true',
                        help='Inspect cropped playback, absence of guides and return to photo view')
    parser.add_argument('--menu-check', action='store_true',
                        help='Keep the exact delivery SMOD and enable it through MENU from default OFF')
    parser.add_argument('--with-movie', action='store_true',
                        help='Load MovieScope235 alongside the default-OFF photo module')
    parser.add_argument('--with-lut', action='store_true',
                        help='Select FilmSimLUT before toggling the default-OFF photo module')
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
    if args.with_lut and not args.menu_check:
        parser.error('--with-lut requires --menu-check')
    if args.fn_check and not args.menu_check:
        parser.error('--fn-check requires --menu-check')
    if args.native_wide and not args.menu_check:
        parser.error('--native-wide requires --menu-check')
    if args.movie_check and not args.menu_check:
        parser.error('--movie-check requires --menu-check')
    if args.ram_package and (not args.menu_check or args.with_movie or args.with_lut):
        parser.error('--ram-package requires --menu-check and loads only PhotoScope239')
    return run(args)


if __name__ == '__main__':
    raise SystemExit(main())
