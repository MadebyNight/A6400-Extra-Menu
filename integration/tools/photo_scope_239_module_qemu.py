"""Offline PhotoScope239 SMOD capture through the real Mod Loader v2 entry point."""

import argparse
import binascii
import hashlib
import io
import importlib.util
import json
import os
from pathlib import Path
import secrets
import shutil
import struct
import subprocess
import sys
import tempfile
import time

from photo_scope_239_import_probe import linux_memory
from photo_scope_239_qemu import BIONZ_COMMIT, PROBE, guest_uptime, hold_guest_shutter, inspect_jpeg, wait_guest_clock
from photo_scope_239_native_playback import check_serial, digest
from photo_scope_239_trace import ARM_PATH, TRACE_PATH, blank_receipt, decode_trace


def verify_guest_log(data):
    if b'Entering exception monitor' in data:
        raise RuntimeError('Guest entered exception monitor; the run cannot continue as a valid baseline')


def verify_diagnostic(module, mode):
    if module[12:44].split(b'\0')[0] != '照片 2.39:1'.encode() or f'diag-{mode}\n'.encode() not in module:
        raise ValueError('Incorrect diagnostic identity')
    expected = [0x15ad5058, 0x15ac0f4a]
    if mode == 'copy':
        expected[:0] = [0x079dfe9a, 0x075dc43a, 0x075dc462, 0x0755794c, 0x079bd1a4, 0x079bb770, 0x04cf5ac8, 0x15b90188]
    elif mode != 'guides':
        expected.insert(0, 0x075c14a4)
    if struct.unpack_from('<I', module, 64)[0] != len(expected) or any(
            struct.unpack_from('<I', module, 68 + index * 40)[0] != address
            for index, address in enumerate(expected)):
        raise ValueError('Unexpected diagnostic hooks')
    if mode != 'trace' and any(token in module for token in (b'jpeg-cropped', b'/proc/self/pagemap')):
        raise ValueError('Read-only diagnostic includes writer paths')
    if mode == 'guides' and b'/proc/meminfo' in module:
        raise ValueError('Guide-only module includes capture memory checks')
    return [hex(address) for address in expected]


def verify_copy(original, duplicate):
    from PIL import Image, ImageChops

    data = duplicate.read_bytes()
    with Image.open(original) as source, Image.open(io.BytesIO(data)) as picture:
        if source.size not in ((6000, 3376), (6000, 4000)) or picture.size != (6000, 2512):
            raise ValueError('Unexpected source or independent copy geometry')
        metadata = picture.getexif()
        details = metadata.get_ifd(0x8769)
        if (metadata.get(0x110) != 'ILCE-6400' or metadata.get(0x112) != 1 or
                (details.get(0xa002), details.get(0xa003)) != picture.size):
            raise ValueError('Incorrect independent copy EXIF')
        top = (source.height - picture.height) // 2
        center = source.crop((0, top, 6000, top + picture.height))
        if ImageChops.difference(center, picture).getbbox():
            raise ValueError('Independent JPEG differs from source center')
        thumbnail = metadata.get_ifd(-1)
        start, length = thumbnail.get(513, 0), thumbnail.get(514, 0)
        tiff = picture.info['exif'][6:]
        if (start < 8 or length < 4 or start + length != len(tiff) or thumbnail.get(259) != 6 or
                thumbnail.get(274) != 1 or (thumbnail.get(256), thumbnail.get(257)) != (160, 67)):
            raise ValueError('Invalid independent thumbnail directory')
        with Image.open(io.BytesIO(tiff[start:start + length])) as preview:
            preview.load()
            if preview.size != (160, 67):
                raise ValueError('Incorrect independent thumbnail')
    return {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest(), 'crc32': f'{binascii.crc32(data):08x}',
            'source_sha256': hashlib.sha256(original.read_bytes()).hexdigest(), 'top': top,
            'center_pixels_match': True, 'thumbnail': [160, 67], 'size': [6000, 2512]}


def verify_album_screen(screenshot, duplicate):
    from PIL import Image, ImageChops, ImageStat

    bounds = (152, 231, 488, 419)
    with Image.open(screenshot) as lcd, Image.open(duplicate) as picture:
        if lcd.size != (640, 480) or picture.size != (6000, 2512):
            raise ValueError('Unexpected LCD or copy geometry')
        displayed = lcd.convert('RGB').crop(bounds)
        reference = picture.convert('RGB').resize(displayed.size, Image.Resampling.BOX)
        difference = ImageChops.difference(displayed, reference)
        errors = ImageStat.Stat(difference).mean
        if min(ImageStat.Stat(reference).stddev) < 35 or max(errors) > 12:
            raise ValueError('Album bitmap does not match the captured test pattern')
        return {'bounds': bounds, 'rgb_mean_absolute_errors': errors}


def seed_collisions(sd):
    files = {'100MSDCF/DSC00001.JPG': b'existing picture; never replace',
             '100MSDCF/DSC00002.TM0': b'previous interrupted write; never reuse'}
    with sd.open('rb') as stream:
        partition = struct.unpack_from('<I', stream.read(512), 454)[0] * 512
    image = ['-i', f'{sd}@@{partition}']
    for folder in ('SCOPE239', 'SCOPE239/100MSDCF'):
        subprocess.run(['mmd', *image, f'::/{folder}'], check=True, timeout=15)
    for name, content in files.items():
        subprocess.run(['mcopy', *image, '-', f'::/SCOPE239/{name}'], input=content, check=True, timeout=15)
    return files


def menu_positions(modules):
    names = [module[12:44].split(b'\0')[0] for module in modules]
    if len(set(names)) != len(names) or not all(names):
        raise ValueError('Cannot identify unique module rows')
    ordered = sorted(names)
    return [ordered.index(name) for name in names]


def first_menu_row_visible(path):
    from PIL import Image

    with Image.open(path) as image:
        if image.size != (640, 480):
            raise ValueError('Unexpected menu surface dimensions')
        surface = image.convert('RGB')
    divider = surface.crop((90, 429, 550, 430)).convert('L').getextrema()
    row = surface.crop((18, 125, 622, 174))
    pixels = row.get_flattened_data() if hasattr(row, 'get_flattened_data') else row.getdata()
    orange = sum(red > 110 and red > green * 1.5 and green > 20 and blue < 50 for red, green, blue in pixels)
    return 140 <= divider[0] <= divider[1] <= 165 and orange > row.width * row.height * 0.65


def confirm_photo_menu(directory, tag, session, wait_guest, screenshot):
    initial = directory / f'{tag}.png'
    if first_menu_row_visible(initial):
        return initial
    wait_guest(2)
    screenshot(tag + '-settled')
    settled = directory / f'{tag}-settled.png'
    if first_menu_row_visible(settled):
        return settled
    if not photo_hud_restored(directory / 'default-off.png', settled):
        raise RuntimeError('Unknown screen after MENU; stopped before navigation')
    session.press('menu', settle=0)
    wait_guest(3)
    screenshot(tag + '-retry')
    retry = directory / f'{tag}-retry.png'
    if not first_menu_row_visible(retry):
        raise RuntimeError('MENU did not open on the first row after retry')
    return retry


def read_guest_trace(session, ticket, out_dir):
    receipt = bytearray(4096)
    for slot in range(8):
        chunk = session.sh(f'busybox dd if={TRACE_PATH} bs=512 skip={slot} count=1 2>/dev/null').strip('\n')
        if len(chunk) != 512:
            raise ValueError(f'Incomplete virtual trace slot {slot}: {len(chunk)} bytes')
        receipt[slot * 512:(slot + 1) * 512] = chunk.encode('latin1')
    (out_dir / 'trace.bin').write_bytes(receipt)
    return decode_trace(bytes(receipt), ticket)


def recording_visible(path):
    from PIL import Image

    with Image.open(path) as image:
        if image.size != (640, 480):
            raise ValueError('Unexpected recording surface dimensions')
        region = image.convert('RGB').crop((70, 349, 120, 380))
        pixels = region.get_flattened_data() if hasattr(region, 'get_flattened_data') else region.getdata()
        return sum(red > 150 and green < 90 and blue < 90 for red, green, blue in pixels) >= 40


def sample_movie_memory(session, report, cycle, stage):
    reply = session.sh('cat /proc/uptime /proc/meminfo')
    report.setdefault('movie_memory_kib', []).append({
        'cycle': cycle, 'stage': stage, 'uptime': guest_uptime(reply), **linux_memory(reply)})


def first_clip_snapshot(sd):
    name = 'PRIVATE/M4ROOT/CLIP/C0001.MP4'
    try:
        with sd.open('rb') as stream:
            partition = struct.unpack_from('<I', stream.read(512), 454)[0] * 512
        result = subprocess.run(['mcopy', '-i', f'{sd}@@{partition}', f'::/{name}', '-'],
                                env={**os.environ, 'MTOOLS_SKIP_CHECK': '1'}, capture_output=True, timeout=5)
    except (OSError, struct.error, subprocess.TimeoutExpired) as error:
        return {'path': name, 'error': str(error)}
    if result.returncode:
        return {'path': name, 'error': result.stderr.decode(errors='replace').strip(), 'returncode': result.returncode}
    return {'path': name, 'bytes': len(result.stdout), 'sha256': hashlib.sha256(result.stdout).hexdigest()}


def movie_file_receipts(directory, before=None):
    receipts = []
    for path in sorted(directory.rglob('*')):
        if path.suffix.lower() not in ('.mp4', '.mts') or not path.is_file():
            continue
        receipt = {'path': path.relative_to(directory).as_posix(), 'bytes': path.stat().st_size, 'sha256': digest(path)}
        if before and before['path'] == receipt['path'] and 'sha256' in before:
            receipt['matches_before_second_key'] = before == receipt
        receipts.append(receipt)
    return receipts


def codec_events(data):
    return [json.loads(line) for line in data.splitlines(keepends=True) if line.endswith(b'\n') and line.strip()]


def before_movie_key(path, cycle):
    data = path.read_bytes() if path.exists() else b''
    if data and not data.endswith(b'\n'):
        raise ValueError('Incomplete codec event before movie key')
    sequence = [event['ev'] for event in codec_events(data) if event['ev'] in ('enc_start', 'enc_stop')]
    if sequence != ['enc_start', 'enc_stop'] * (cycle - 1):
        raise ValueError('Unexpected encoder sequence before movie key')
    return data


def recording_progress(path, before):
    data = path.read_bytes() if path.exists() else b''
    if not data.startswith(before):
        raise ValueError('Codec history changed during recording')
    events = codec_events(data[len(before):])
    encoding = [event for event in events if event['ev'] in ('enc_start', 'enc_stop')]
    if encoding and (len(encoding) != 1 or encoding[0]['ev'] != 'enc_start' or encoding[0].get('valid') is not True):
        raise ValueError('Unexpected encoder sequence while waiting for REC')
    return {'encoder': bool(encoding), 'new_channels': [event['ch'] for event in events if event['ev'] == 'create_ch']}


PHOTO_PROCESSING = ('jpeg-cropped', 'crop-failed', 'parse-ok', 'copy-ms', 'copy-saved', 'copy-failed', 'memory-low')


def verify_photo_switches(log, expected):
    switches = []
    for event in log.splitlines():
        if event in ('enabled', 'disabled'):
            switches.append(event)
        elif event in PHOTO_PROCESSING and switches and switches[-1] == 'disabled':
            raise ValueError('Capture processing continued after OFF')
    if switches != expected:
        raise ValueError('Unexpected photo module switch sequence')


def verify_photo_idle(log, require_enabled):
    verify_photo_switches(log, ['enabled'] if require_enabled else [])
    if any(event in PHOTO_PROCESSING for event in log.splitlines()):
        raise ValueError('Photo processing reported before the first still')


def stock_movie_control(args):
    if not args.stock_movie:
        return False
    if (not args.movie_check or args.movie_once or args.movie_mode != 'off' or args.movie_lens != 'selp1650'
            or not args.raw_jpeg or not args.native_wide or args.shots != 1 or args.diagnostic or args.ram_package
            or args.with_movie or args.with_lut or args.menu_check or args.off_check or args.evf_check
            or args.fn_check or args.playback_check or args.cold_boot_check):
        raise ValueError('Stock control requires two selp1650 recordings then one native-wide RAW+JPEG without mods')
    return True


def stock_recording_interval(session, wait_guest, screenshot, skip_menu):
    if not skip_menu:
        session.press('menu', settle=0)
    wait_guest(10)
    screenshot('stock-idle-between' if skip_menu else 'stock-menu-between')
    if not skip_menu:
        session.press('menu', settle=0)
    wait_guest(3)


def photo_hud_restored(reference, path):
    from PIL import Image, ImageChops

    with Image.open(reference) as original, Image.open(path) as current:
        if original.size != (640, 480) or current.size != original.size:
            return False
        region = (275, 0, 469, 34)
        before = original.convert('L').crop(region)
        after = current.convert('L').crop(region)
        if before.getextrema()[1] - before.getextrema()[0] < 100:
            return False
        different = sum(ImageChops.difference(before, after).histogram()[33:])
        return different < before.width * before.height * 0.04 and not recording_visible(path)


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


def verify_raw_names(raw_files, exported, count):
    expected = {f'DCIM/100MSDCF/DSC{number:05}.ARW' for number in range(1, count + 1)}
    actual = {path.relative_to(exported).as_posix() for path in raw_files}
    if actual != expected:
        raise ValueError(f'Unexpected RAW filenames, missing {sorted(expected - actual)}, extra {sorted(actual - expected)}')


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
    difference = ImageChops.difference(first, second)
    pixels = difference.get_flattened_data() if hasattr(difference, 'get_flattened_data') else difference.getdata()
    changed = sum(max(pixel) > 32 for pixel in pixels)
    fraction = changed / (first.width * first.height)
    if fraction > 0.08:
        raise ValueError(f'Toggling the photo module changed {fraction:.1%} of the menu surface')
    return {'changed_fraction': fraction, 'maximum_fraction': 0.08}


def run(args):
    stock = stock_movie_control(args)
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
              'code_injected_by_gdb': False, 'loader': None, 'stock_movie': stock, 'result': 'error'}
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
        from movie_scope_235_qemu import inspect_movie_surface, verify_clip_counts, verify_recorded_clips, verify_recording_events

        codec = args.out_dir.resolve() / 'movie-codec.jsonl'
        report['movie_cycles'] = 1 if args.movie_once else 2
        report['movie_mode'] = args.movie_mode
        report['movie_guest_seconds'] = args.movie_seconds
        movie_choice = {'lines': 0, 'mask': 1, 'off': 2}[args.movie_mode]

    if args.movie_check or args.movie_lens:
        report['lens'] = args.movie_lens or 'selp1650'

        def movie_env(**kwargs):
            env = original_env(**kwargs)
            env['EMOUNT_LENS'] = report['lens']
            if args.movie_check:
                env.update(PL330_DMA='1', AUDIO_IO='1', CODEC_LIMITS='1', CODEC_REPORT=str(codec))
            return env
        packaged.build_wbi_env = movie_env
    try:
        with tempfile.TemporaryDirectory(prefix='photo-scope-module-') as temporary:
            scratch = Path(temporary)
            module = None if stock else scratch / 'PhotoScope239.mod'
            diagnostic = args.diagnostic
            should_crop = not stock and diagnostic not in ('guides', 'parse', 'copy')
            modules = []
            if not stock:
                if diagnostic:
                    original = (args.build_dir / f'PhotoScope239.{diagnostic}.smod-test').read_bytes()
                    report['diagnostic'] = diagnostic
                    report['hooks'] = verify_diagnostic(original, diagnostic)
                    if diagnostic == 'copy':
                        report['loader_files'] = {name: hashlib.sha256((args.build_dir / 'loader' / name).read_bytes()).hexdigest()
                                                  for name in ('core.bin', 'mlv2.req', 'mlv2_guard_arm')}
                else:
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
                modules.append(module)
                report['module_sha256'] = hashlib.sha256(original).hexdigest()
                report['fixture_sha256'] = hashlib.sha256(fixture).hexdigest()
                report['fixture_auto_on'] = not args.menu_check
                report['release_auto_on'] = bool(flags & 8)
            if args.with_movie:
                modules.append(args.build_dir / 'MovieScope235.mod')
                report['movie_module_sha256'] = hashlib.sha256(modules[-1].read_bytes()).hexdigest()
            if args.with_lut:
                modules.append(args.build_dir / 'FilmSimLUT.mod')
                report['lut_module_sha256'] = hashlib.sha256(modules[-1].read_bytes()).hexdigest()
            positions = menu_positions([path.read_bytes() for path in modules]) if modules else []
            report['menu_positions'] = dict(zip((path.name for path in modules), positions))
            sd = scratch / 'sd.img'
            packaged.create_sdhc_fat32_image(sd, size_gib=4)
            preserved = seed_collisions(sd) if args.collision_check else {}
            exported = args.out_dir / 'capture'
            serial = None
            menu_visited = False
            try:
                with packaged.PackagedSession(scratch / 'run', args.data_dir, sd_image=sd,
                                               loader=None if stock else args.build_dir / 'loader', mod=module,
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

                    def start_movie(tag, cycle):
                        if args.movie_memory:
                            sample_movie_memory(session, report, cycle, 'before_key')
                        if cycle == 2:
                            report['before_second_key'] = first_clip_snapshot(sd)
                        before = before_movie_key(codec, cycle)
                        session.press('movie', settle=0)
                        wait_guest(args.movie_seconds)
                        for attempt in range(13):
                            screenshot(tag)
                            visible = recording_visible(args.out_dir / f'{tag}.png')
                            progress = recording_progress(codec, before)
                            report.setdefault('recording_checks', []).append({
                                'cycle': cycle, 'rec': visible, **progress, 'uptime': uptime()})
                            if args.movie_memory and not attempt:
                                sample_movie_memory(session, report, cycle, 'first_check')
                            if visible and progress['encoder']:
                                if args.with_movie:
                                    surface = inspect_movie_surface(args.out_dir / f'{tag}.png', args.movie_mode)
                                    report.setdefault('recording_surfaces', []).append(surface)
                                    if not surface['valid']:
                                        display_failures.append(f'Movie marker mismatch during recording {cycle}')
                                return
                            if not attempt:
                                screenshot(tag + '-initial')
                            if attempt < 12:
                                wait_guest(1)
                        if args.movie_memory:
                            sample_movie_memory(session, report, cycle, 'start_timeout')
                        raise RuntimeError(f'Recording {cycle} did not confirm REC and encoder start together')

                    def stop_movie(tag, reference, cycles):
                        session.press('movie', settle=0)
                        for attempt in range(12):
                            wait_guest(5)
                            screenshot(tag)
                            if photo_hud_restored(args.out_dir / f'{reference}.png', args.out_dir / f'{tag}.png'):
                                report['encoder'] = verify_recording_events(codec, cycles)
                                report.setdefault('returned_to_photo', []).append(cycles)
                                wait_guest(10)
                                screenshot(tag)
                                if not photo_hud_restored(args.out_dir / f'{reference}.png', args.out_dir / f'{tag}.png'):
                                    raise RuntimeError(f'Photo HUD did not stay visible after recording {cycles}')
                                if args.movie_memory:
                                    sample_movie_memory(session, report, cycles, 'returned')
                                return
                        if args.movie_memory:
                            sample_movie_memory(session, report, cycles, 'stop_timeout')
                        raise RuntimeError(f'Photo HUD did not return after recording {cycles}')

                    def wait_capture_file(number, cropped=False, stock_wide=None):
                        if not args.raw_only:
                            wait_one_file(number, 'JPG', cropped, stock_wide)
                        if args.raw_only or (args.raw_jpeg and stock_wide is None):
                            wait_one_file(number, 'ARW', cropped, stock_wide)

                    def wait_one_file(number, kind, cropped, stock_wide):
                        stage = scratch / f'file-completion-{number}-{kind}'
                        before, after = stage / 'before', stage / 'after'
                        before.mkdir(parents=True)
                        folder = after / 'DCIM/100MSDCF'
                        folder.mkdir(parents=True)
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
                                    if kind == 'ARW':
                                        verified = verify_arw(before, after, expected_size=(6048, 4024))
                                        preview = [1920, 1080] if args.native_wide else [1616, 1080]
                                        if verified['preview_size'] != preview:
                                            raise ValueError('Unexpected native RAW preview size')
                                    else:
                                        verify_outputs({name: inspect_jpeg(target)}, {name: cropped}, args.native_wide, stock_wide)
                                    digest = hashlib.sha256(target.read_bytes()).hexdigest()
                                    if digest == previous:
                                        field = 'raw_completion' if kind == 'ARW' else 'jpeg_completion'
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
                        keys = (*keys[:-1], *('exposure',) * positions[0], keys[-1])
                        for index, name in enumerate(keys):
                            session.qmp.command('send-key', keys=[{'type': 'qcode', 'data': rear.KEYS[name]}],
                                                **{'hold-time': 120})
                            wait_guest(2)
                            frame = f'{tag}-menu-{index}-{name}'
                            screenshot(frame)
                            screen = args.out_dir / f'{frame}.png'
                            if diagnostic == 'copy' and name == 'menu':
                                screen = confirm_photo_menu(args.out_dir, frame, session, wait_guest, screenshot)
                            if index == len(keys) - 2:
                                before_toggle = screen
                        if tag == 'enable':
                            report['menu_surface'] = verify_menu_surface(before_toggle, screen)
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
                    if args.native_wide or args.reselect_aspect:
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
                        if args.reselect_aspect:
                            for index, name in enumerate(('menu', 'center', 'disp', 'center', 'menu')):
                                session.qmp.command('send-key', keys=[{'type': 'qcode', 'data': rear.KEYS[name]}],
                                                    **{'hold-time': 120})
                                wait_guest(3)
                                screenshot(f'restore-aspect-{index}-{name}')
                            report['reselected_3_2'] = True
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
                    if stock:
                        session.press('menu', settle=0)
                        wait_guest(5)
                        screenshot('default-off-menu')
                        session.press('menu', settle=0)
                        wait_guest(3)
                        screenshot('default-off')
                        report['default_off_guides'] = verify_unmasked(args.out_dir / 'default-off.png', (61, 419))
                        start_movie('default-off-movie', 1)
                        stop_movie('default-off-movie-return', 'default-off', 1)
                        report['stock_menu_between'] = not args.stock_skip_menu
                        stock_recording_interval(session, wait_guest, screenshot, args.stock_skip_menu)
                    elif args.menu_check:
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
                            if diagnostic == 'trace':
                                ticket = secrets.token_hex(4).encode()
                                dev.push(TRACE_PATH, blank_receipt(ticket))
                                dev.push(ARM_PATH, ticket)
                                report['trace_ticket'] = ticket.decode()
                            if args.movie_check and args.movie_mode != 'off':
                                dev.push('/tmp/a6400-movie-scope.cfg', b'MS23' + bytes([movie_choice]))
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
                            selected = movie_choice if args.movie_check else 2
                            if [int(value, 16) for value in report['movie_default_status'].split()[:2]] != [selected, 1]:
                                raise RuntimeError('Companion movie module verification or choice mismatch')
                            if 'enabled' in session.sh('cat /tmp_bt/mods/photo_scope_239.log 2>/dev/null'):
                                raise RuntimeError('Photo module unexpectedly enabled itself')
                        if diagnostic == 'copy':
                            report['startup_menu_visible'] = first_menu_row_visible(args.out_dir / 'default-off-menu.png')
                        if report.get('startup_menu_visible', True):
                            session.press('menu', settle=0)
                        else:
                            verify_unmasked(args.out_dir / 'default-off-menu.png', (61, 419) if args.native_wide else (89, 391))
                        wait_guest(3)
                        if args.with_lut:
                            keys = ('menu', 'disp', 'drive', *('exposure',) * (1 + positions[-1]), 'center', 'center')
                            for index, name in enumerate(keys):
                                session.qmp.command('send-key', keys=[{'type': 'qcode', 'data': rear.KEYS[name]}],
                                                    **{'hold-time': 120})
                                wait_guest(4)
                                screenshot(f'lut-select-{index}-{name}')
                            report['lut_log'] = session.sh('cat /tmp_bt/mods/film_sim_live.log 2>/dev/null')
                            if not all(token in report['lut_log'] for token in
                                       ('live_open_cs', 'ok_lock', 'isp_apply')):
                                raise RuntimeError('FilmSimLUT selection or ISP apply did not complete')
                            menu_visited = True  # Native picker returns to the remembered Mods tab.
                        screenshot('default-off')
                        if diagnostic == 'copy' and not inspect_masks(args.out_dir / 'default-off.png')['valid_center']:
                            screenshot('default-off-unready')
                            session.press('shutter-half', settle=0)
                            wait_guest(5)
                            screenshot('default-off')
                            report['default_off_half_press'] = True
                        report['default_off_guides'] = verify_unmasked(
                            args.out_dir / 'default-off.png', (61, 419) if args.native_wide else (89, 391))
                        if args.movie_check and not args.movie_once:
                            start_movie('default-off-movie', 1)
                            stop_movie('default-off-movie-return', 'default-off', 1)
                        if args.fn_check:
                            session.press('fn', settle=0)
                            wait_guest(3)
                            screenshot('default-off-fn')
                            session.press('fn', settle=0)
                            wait_guest(3)
                        toggle_menu('enable')
                        report['menu_on_log'] = session.sh('cat /tmp_bt/mods/photo_scope_239.log')
                        if diagnostic == 'copy':
                            report['loader_after_on'] = session.sh('cat /tmp_bt/mods/mod_loader.log')
                            report['memory_enabled'] = session.sh('cat /proc/meminfo')
                            if any(event in report['menu_on_log'] for event in ('worker-unavailable', 'worker-scheduler')) and not args.raw_only:
                                raise RuntimeError('Menu in guide-only fallback: no copy worker')
                        verify_photo_switches(report['menu_on_log'], ['enabled'])
                        if diagnostic and f'diag-{diagnostic}' not in report['menu_on_log']:
                            raise RuntimeError('Diagnostic activation marker missing')
                    else:
                        report['loader'] = session.load_mod(args.out_dir)
                        if not report['loader']['mod_on']:
                            raise RuntimeError('Mod Loader did not enable PhotoScope239')
                    print('Stock movie control' if stock else 'Mod Loader enabled PhotoScope239', flush=True)
                    wait_guest(5)
                    screenshot('before_shutter')
                    lcd_rows = (61, 419) if args.native_wide else (89, 391)
                    report['lcd_guides'] = inspect_masks(args.out_dir / 'before_shutter.png', lcd_rows)
                    if args.menu_check:
                        report['retained_scene'] = verify_center_unchanged(
                            args.out_dir / ('native-wide-reference.png' if args.native_wide else 'default-off.png'),
                            args.out_dir / 'before_shutter.png')
                    if stock:
                        verify_unmasked(args.out_dir / 'before_shutter.png', lcd_rows)
                        report['retained_scene'] = verify_center_unchanged(
                            args.out_dir / 'native-wide-reference.png', args.out_dir / 'before_shutter.png')
                    elif not report['lcd_guides']['visible']:
                        report['module_log'] = session.sh('cat /tmp_bt/mods/photo_scope_239.log 2>/dev/null')
                        display_failures.append('LCD photo mask absent or center not visible')
                    if args.movie_check:
                        start_movie('enabled-movie', report['movie_cycles'])
                        if not args.movie_once and not stock:
                            try:
                                report['movie_surface'] = verify_menu_surface(
                                    args.out_dir / 'default-off-movie.png', args.out_dir / 'enabled-movie.png')
                                report['movie_retained_scene'] = verify_center_unchanged(
                                    args.out_dir / 'default-off-movie.png', args.out_dir / 'enabled-movie.png')
                            except ValueError as error:
                                display_failures.append(str(error))
                                report['display_failures'] = display_failures
                        stop_movie('photo-after-movie', 'before_shutter', report['movie_cycles'])
                        report['before_still'] = session.sh('cat /tmp_bt/mods/photo_scope_239.log 2>/dev/null')
                        verify_photo_idle(report['before_still'], not stock)
                        report['guides_after_movie'] = inspect_masks(args.out_dir / 'photo-after-movie.png', lcd_rows)
                        if stock:
                            verify_unmasked(args.out_dir / 'photo-after-movie.png', lcd_rows)
                        elif not report['guides_after_movie']['visible']:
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
                        deny_memory = args.deny_copy_memory and shot == 0
                        if deny_memory:
                            report['memory_before_fixture'] = session.sh('cat /proc/meminfo')
                            output = session.sh("busybox grep -q ' /tmp_bt tmpfs ' /proc/mounts && "
                                                "echo 'MemFree: 1052 kB' > /tmp_bt/fixture-meminfo && "
                                                "busybox mount -o bind /tmp_bt/fixture-meminfo /proc/meminfo && cat /proc/meminfo")
                            if output.strip() != 'MemFree: 1052 kB':
                                raise RuntimeError('Could not set the guest memory reading fixture')
                            report['simulated_free_kib'] = 1052
                        before = session.sh('cat /tmp_bt/mods/photo_scope_239.log 2>/dev/null')
                        marker = 'parse-ok' if diagnostic == 'parse' else 'jpeg-cropped'
                        if diagnostic == 'copy':
                            marker = 'copy-failed' if args.collision_check and not shot else 'copy-saved'
                            if deny_memory:
                                marker = 'memory-low'
                        completed = before.count(marker)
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
                            if stock or diagnostic == 'guides' or log.count(marker) > completed:
                                break
                            if diagnostic == 'copy' and any(log.count(event) > before.count(event) for event in
                                                            ('copy-failed', 'memory-low')):
                                report['module_log'] = log
                                wait_capture_file(shot + 1)
                                raise RuntimeError('Copy rejected; stock files independently checked')
                            if log.count('crop-failed') > before.count('crop-failed'):
                                report['module_log'] = log
                                if diagnostic == 'trace':
                                    report['trace'] = read_guest_trace(session, ticket, args.out_dir)
                                wait_capture_file(shot + 1)
                                report['uncropped_output_verified'] = True
                                report['module_log'] = session.sh('cat /tmp_bt/mods/photo_scope_239.log')
                                raise RuntimeError('Module rejected the capture parameters')
                            if serial.exists() and b'Entering exception monitor' in serial.read_bytes():
                                raise RuntimeError('Guest entered exception monitor')
                            time.sleep(2)
                        else:
                            report['module_log'] = session.sh('cat /tmp_bt/mods/photo_scope_239.log')
                            screenshot(f'shutter-timeout-{shot + 1}')
                            raise TimeoutError(f'Module did not report {marker}')
                        wait_capture_file(shot + 1, cropped=should_crop)
                        if deny_memory:
                            restored = session.sh('busybox umount /proc/meminfo && cat /proc/meminfo')
                            if 'MemTotal:' not in restored or 'Cached:' not in restored:
                                raise RuntimeError('Guest memory fixture not removed')
                            report['memory_after_fixture'] = restored
                        wait_guest(10)
                        screenshot(f'shot-{shot + 1}')
                        if diagnostic == 'copy':
                            receipt = inspect_masks(args.out_dir / f'shot-{shot + 1}.png', lcd_rows)
                            report.setdefault('after_shot', []).append(receipt)
                            if not receipt['visible']:
                                display_failures.append(f'Photo mask did not return after shot {shot + 1}')
                        expected[f'DCIM/100MSDCF/DSC{shot + 1:05}.JPG'] = should_crop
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
                    expected_switches = ['enabled']
                    if args.album_check:
                        if args.album_reenable:
                            toggle_menu('album-off')
                            screenshot('album-off')
                            report['album_disabled'] = verify_unmasked(args.out_dir / 'album-off.png', lcd_rows)
                            toggle_menu('album-on')
                            report['album_reenabled'] = session.sh('cat /tmp_bt/mods/photo_scope_239.log')
                            events = report['album_reenabled'].splitlines()
                            expected_switches.extend(['disabled', 'enabled'])
                            verify_photo_switches(report['album_reenabled'], expected_switches)
                            if any(event in events for event in ('worker-unavailable', 'worker-scheduler')):
                                raise RuntimeError('Album re-enable did not restart the worker')
                        rear, _ = packaged.load_frontends()
                        for index, name in enumerate(('menu', *('exposure',) * len(modules), 'center')):
                            session.qmp.command('send-key', keys=[{'type': 'qcode', 'data': rear.KEYS[name]}],
                                                **{'hold-time': 120})
                            wait_guest(2)
                            screenshot(f'album-menu-{index}-{name}')
                            if name == 'menu':
                                confirm_photo_menu(args.out_dir, f'album-menu-{index}-{name}', session, wait_guest, screenshot)
                        report['album_log'] = []
                        report['album_memory_before'] = session.sh('cat /proc/meminfo')
                        for index in range(args.album_pages or min(args.shots - int(args.collision_check or args.deny_copy_memory), 2)):
                            if index:
                                session.press('center', settle=0)
                            wait_guest(4)
                            screenshot(f'album-copy-{index}')
                            report['album_log'].append(session.sh('cat /tmp_bt/mods/photo_scope_239.log'))
                        if args.album_eject:
                            session.eject_sd()
                            wait_guest(5)
                            screenshot('album-ejected')
                            report['eject_log'] = session.sh('cat /tmp_bt/mods/photo_scope_239.log')
                            if 'view-closed' not in report['eject_log']:
                                raise RuntimeError('Album still active after virtual card removal')
                            if not session.insert_sd():
                                raise RuntimeError('Virtual SD remount failed')
                            wait_guest(10)
                        session.press('shutter-half' if args.album_half_exit else 'menu', settle=0)
                        wait_guest(5)
                        screenshot('album-exit')
                        report['album_memory_after'] = session.sh('cat /proc/meminfo')
                        report['album_after_exit'] = inspect_masks(args.out_dir / 'album-exit.png', lcd_rows)
                        if not report['album_after_exit']['visible']:
                            display_failures.append('Photo view did not return after closing the album')
                    if args.off_check:
                        toggle_menu('off')
                        log = session.sh('cat /tmp_bt/mods/photo_scope_239.log')
                        expected_switches.append('disabled')
                        verify_photo_switches(log, expected_switches)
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
                    report['module_log'] = session.sh('cat /tmp_bt/mods/photo_scope_239.log 2>/dev/null')
                    if diagnostic == 'copy':
                        report['memory_after'] = session.sh('cat /proc/meminfo')
                    if stock and report['module_log'].strip():
                        raise RuntimeError('Unexpected module log in stock control')
                    if diagnostic:
                        events = report['module_log'].splitlines()
                        if diagnostic == 'trace':
                            report['trace'] = read_guest_trace(session, ticket, args.out_dir)
                            if report['trace']['status'] != 'committed' or 'trace-error' in events:
                                raise RuntimeError('Trace did not verify the entire module transaction')
                        if 'crop-failed' in events or (not should_crop and 'jpeg-cropped' in events):
                            raise RuntimeError('Unexpected failure or modification during diagnostic')
                        if diagnostic == 'guides' and any(event in events for event in ('free-kib', 'parse-ok')):
                            raise RuntimeError('Unexpected image processing during display-only test')
                        verify_photo_switches(report['module_log'], expected_switches)
                    if args.cold_boot_check and args.off_check:
                        toggle_menu('on-before-cold-boot')
                        report['before_cold_boot_log'] = session.sh('cat /tmp_bt/mods/photo_scope_239.log')
                        verify_photo_switches(report['before_cold_boot_log'], [*expected_switches, 'enabled'])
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
                        if any(token in report['cold_boot']['module_log'] for token in ('jpeg-cropped', 'enabled', 'copy-ms', 'copy-saved')):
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
                if args.movie_check:
                    report['movie_files'] = movie_file_receipts(exported, report.get('before_second_key'))
            check_serial((args.out_dir / 'serial.log').read_bytes())
            if args.cold_boot_check:
                check_serial((args.out_dir / 'cold-boot-serial.log').read_bytes())
            if args.movie_check:
                report['clips'] = verify_recorded_clips(exported, report['movie_cycles'])
                verify_clip_counts(report['encoder'], report['clips'])
            report['jpegs'] = {str(path.relative_to(exported)): inspect_jpeg(path)
                               for path in (exported / 'DCIM').rglob('*.JPG')}
            if diagnostic == 'copy':
                copies = exported / 'SCOPE239'
                first_copy = int(args.collision_check or args.deny_copy_memory)
                names = [] if args.raw_only else [f'100MSDCF/DSC{index + 1:05}.JPG'
                                                  for index in range(first_copy, args.shots)]
                if sorted(str(path.relative_to(copies)) for path in copies.rglob('*') if path.is_file()) != sorted([*preserved, *names]):
                    raise ValueError('Missing, extra or unfinished independent copy')
                if preserved:
                    if any((copies / name).read_bytes() != content for name, content in preserved.items()):
                        raise ValueError('Existing picture or interrupted temporary file changed')
                    report['preserved'] = {name: hashlib.sha256(content).hexdigest() for name, content in preserved.items()}
                report['copies'] = {name: verify_copy(exported / 'DCIM' / name, copies / name) for name in names}
                events = report['module_log'].splitlines()
                if args.deny_copy_memory and (events.count('memory-low') != 1 or 'copy-ms' not in events or
                                             events.index('memory-low') > events.index('copy-ms') or
                                             'free-kib\n0000041c\nmemory-low' not in report['module_log']):
                    raise ValueError('Missing verified low-memory rejection before normal recovery')
                receipts = [(events[index - 2], events[index - 1]) for index, event in enumerate(events)
                            if event == 'copy-saved' and index >= 6 and events[index - 6] == 'copy-ms'
                            and events[index - 4] == '00000000']
                failures = [events[index - 4] for index, event in enumerate(events) if event == 'copy-failed' and
                            index >= 6 and events[index - 6] == 'copy-ms']
                if receipts != [(f"{entry['bytes']:08x}", entry['crc32']) for entry in report['copies'].values()] or \
                        events.count('copy-saved') != len(names) or events.count('copy-failed') != int(args.collision_check) or \
                        failures != (['00000007'] if args.collision_check else []):
                    raise ValueError('Exported copies differ from ordered worker receipts')
                if args.album_check:
                    if events.count('view-closed') != 1 or 'view-failed' in events or 'view-thread' in events:
                        raise ValueError('Viewer did not close cleanly')
                    if args.album_reenable and 'view-recent' in events:
                        raise ValueError('History check used a stale direct read')
                    report['album_screens'] = []
                    for index, log in enumerate(report['album_log']):
                        name = names[-1 - (index % len(names))]
                        entry = report['copies'][name]
                        recent = log.rsplit('view-crc\n', 1)
                        if log.count('view-shown') != index + 1 or len(recent) != 2 or not recent[1].startswith(entry['crc32'] + '\n'):
                            raise ValueError('Copy viewer did not read the requested JPEG')
                        report['album_screens'].append(verify_album_screen(args.out_dir / f'album-copy-{index}.png', copies / name))
                for key, extension in [('jpeg_completion', 'JPG'), ('raw_completion', 'ARW')]:
                    for receipt in report.get(key, []):
                        path = exported / 'DCIM/100MSDCF' / f'DSC{receipt["number"]:05}.{extension}'
                        if hashlib.sha256(path.read_bytes()).hexdigest() != receipt['sha256']:
                            raise ValueError('Original changed between capture and card export')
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
                verify_raw_names(raw_files, exported, args.shots + int(args.off_check))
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
    except KeyboardInterrupt:
        report['result'] = 'interrupted'
        raise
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
    parser.add_argument('--build-dir', type=Path)
    parser.add_argument('--stock-movie', action='store_true', help='Stock double recording control, no loader or SMOD')
    parser.add_argument('--stock-skip-menu', action='store_true',
                        help='Keep the stock interval but do not open MENU between recordings')
    parser.add_argument('--diagnostic', choices=('guides', 'parse', 'trace', 'copy'))
    parser.add_argument('--out-dir', type=Path, required=True)
    parser.add_argument('--bionz-root', type=Path, default=Path('/opt/bionz'))
    parser.add_argument('--shots', type=int, choices=range(1, 17), default=2)
    parser.add_argument('--native-wide', action='store_true',
                        help='Select stock 16:9 before loading; verify ON/OFF keep it and RAW samples are unchanged')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--raw-jpeg', action='store_true')
    mode.add_argument('--raw-only', action='store_true')
    parser.add_argument('--off-check', action='store_true')
    parser.add_argument('--reselect-aspect', action='store_true', help='Use native MENU to select 16:9 and return to 3:2')
    parser.add_argument('--evf-check', action='store_true')
    parser.add_argument('--fn-check', action='store_true',
                        help='Compare Fn with default OFF and verify the photo masks return')
    parser.add_argument('--movie-check', action='store_true',
                        help='Compare movie recording with photo OFF/ON, then return to stills')
    parser.add_argument('--movie-memory', action='store_true', help='Sample guest memory at recording transitions')
    parser.add_argument('--movie-once', action='store_true',
                        help='Isolate one recording with photo ON, then save a photo')
    parser.add_argument('--movie-mode', choices=('off', 'lines', 'mask'), default='off',
                        help='Restore this movie aid in the combined transition test')
    parser.add_argument('--movie-seconds', type=float, choices=(1.5, 2, 3), default=3,
                        help='Guest seconds per short recording before checking REC and sending STOP')
    parser.add_argument('--movie-lens', choices=('none', 'selp1650'),
                        help='Lens model for stills or transitions (default: none for stills, selp1650 for movies)')
    parser.add_argument('--playback-check', action='store_true',
                        help='Inspect cropped playback, absence of guides and return to photo view')
    parser.add_argument('--album-check', action='store_true', help='Open the in-camera copy viewer and return to stills')
    parser.add_argument('--album-half-exit', action='store_true', help='Exit the copy viewer with a half press')
    parser.add_argument('--album-pages', type=int, choices=range(1, 17), help='Exercise repeated previous/wrap navigation')
    parser.add_argument('--album-eject', action='store_true', help='Remove and reinsert the virtual SD while viewing a copy')
    parser.add_argument('--album-reenable', action='store_true', help='Switch OFF then ON before browsing history')
    failure = parser.add_mutually_exclusive_group()
    failure.add_argument('--collision-check', action='store_true', help='Preseed an existing JPEG and an interrupted temporary on the synthetic SD')
    failure.add_argument('--deny-copy-memory', action='store_true', help='Simulate a 1052 KiB MemFree reading for shot 1 only in the guest')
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
    if args.reselect_aspect and (not args.menu_check or args.native_wide or args.diagnostic != 'copy'):
        parser.error('--reselect-aspect requires a 3:2 copy test with --menu-check')
    if args.album_check and (args.raw_only or args.diagnostic != 'copy'):
        parser.error('--album-check requires a JPEG copy test')
    if (args.album_half_exit or args.album_pages or args.album_eject or args.album_reenable) and not args.album_check:
        parser.error('Album navigation options require --album-check')
    if args.album_pages and args.collision_check:
        parser.error('Collision test includes a non-image sentinel; cannot also page through all copies')
    if (args.collision_check or args.deny_copy_memory) and (args.diagnostic != 'copy' or args.raw_only or args.shots < 2):
        parser.error('Recovery checks require two or more JPEG shots in a copy test')
    if args.movie_memory and not args.movie_check:
        parser.error('--movie-memory requires --movie-check')
    if args.stock_skip_menu and not args.stock_movie:
        parser.error('--stock-skip-menu requires --stock-movie')
    if args.stock_movie:
        try:
            stock_movie_control(args)
        except ValueError as error:
            parser.error(str(error))
        return run(args)
    if not args.build_dir:
        parser.error('--build-dir required for module tests')
    if args.diagnostic == 'copy' and (not args.menu_check or args.ram_package):
        parser.error('Copy test requires --menu-check and no installer')
    if args.diagnostic and args.diagnostic != 'copy' and (not args.menu_check or args.raw_only or args.ram_package or args.shots != 1):
        parser.error('Diagnostics require --menu-check --shots 1 with JPEG and no installer')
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
    if args.movie_once and not args.movie_check:
        parser.error('--movie-once requires --movie-check')
    if args.movie_mode != 'off' and not (args.movie_check and args.with_movie):
        parser.error('--movie-mode requires --movie-check and --with-movie')
    if args.ram_package and (not args.menu_check or args.with_movie or args.with_lut):
        parser.error('--ram-package requires --menu-check and loads only PhotoScope239')
    return run(args)


if __name__ == '__main__':
    raise SystemExit(main())
