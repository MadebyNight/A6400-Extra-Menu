"""Observe stock playback using a disposable card and synthetic copy10 media only."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile


ORIGINAL = 'DCIM/100MSDCF/DSC00001.JPG'
RAW = 'DCIM/100MSDCF/DSC00001.ARW'
COPY = 'SCOPE239/100MSDCF/DSC00001.JPG'
FIXTURES = {
    ORIGINAL: '2b2502de1c7f2b3bad9368c118dd8a75ed46dbae5eecea6e00b0e68e1a79b47e',
    RAW: '34f6c9ee30102258b51a4c111cff7bf94eb277f6aa4155de270d925497304cb7',
    COPY: '299a8c85dd73b4c1658ebaae0cda7ccead57124c5307169f3b56e1b4b607f28d',
}
DESTINATIONS = {'outside': COPY, 'sibling': 'DCIM/100MSDCF/DSC00002.JPG',
                'folder': 'DCIM/101SCOPE/DSC00001.JPG', 'prefix': 'DCIM/100MSDCF/SCP00001.JPG'}
REPAIR_RGB = 'd69c88216e3f362021c279b680d989fcaf6294948f930813081ebb742bfeaa97'
QEMU_SHA = '272fff10459049e543a1e1e14b8663b9fa21af644a37345496fd81ff58e21531'
DATE_KEYS = ('play', 'iso', 'drive')
FOLDER_KEYS = ('play', 'exposure', 'center', 'iso', 'center', 'center', 'iso', 'drive')
CATALOG_FRAMES = {
    'recover-item': '0212037c7b6a84658a585eb4fd305e7c7d1fb5ba75d1675c4fc9aaa6705c7afd',
    'check': '21c79ff138edb3b2e630bf8990f3c7e8f9fab48711f3927166622ff2ed8908bd',
    'recover-confirm': '2cb3ce129da013ef15e73cd8aef980074eecf448e48242cc3f03bca90657fc38',
    'complete': '90391880bd3f01fcfa1f3ac1c6dac7bbd5db283aae4b213164d6cbf2370664a3',
}
INDEXED_CONFIRM = '83ca5b1523f395ac939fa50af192fc5a130c6a076d9403f64800afe9dcfd325c'


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def seed(layout, fixtures):
    destination = DESTINATIONS[layout]
    files = {}
    for name, expected in FIXTURES.items():
        data = (fixtures / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError('Not the approved synthetic fixture: ' + name)
        target = destination if name == COPY else name
        if target in files:
            raise ValueError('Would overwrite a fixture')
        files[target] = data
    return files


def audit_media(initial, final):
    for path, checksum in initial.items():
        if path.startswith(('DCIM/', 'SCOPE239/')) and final.get(path) != checksum:
            raise ValueError('Missing or altered original, RAW or copy: ' + path)
    return sorted(path for path in final.keys() - initial.keys() if path.startswith(('DCIM/', 'SCOPE239/')))


def verify_next_shot(names, requested):
    if not requested and names:
        raise RuntimeError('Unexpected new media')
    if requested and (len(names) != 1 or not names[0].startswith('DCIM/') or not names[0].endswith('.JPG')):
        raise RuntimeError('Expected exactly one new stock JPEG')


def stock_size(image):
    image.load()
    if image.format not in ('JPEG', 'MPO') or image.size != (6000, 4000):
        raise RuntimeError(f'Unexpected stock still: {image.format} {image.size}')
    return list(image.size)


def check_serial(data):
    if data.count(b'Machine: ARM-CXD900X0') != 1 or any(token in data for token in (
            b'Entering exception monitor', b'Unhandled fault:', b'Kernel panic', b'Out of memory: Kill process')):
        raise RuntimeError('Expected one uninterrupted guest boot')


def inspect_screen(screen, photo):
    from PIL import Image, ImageChops, ImageStat

    with Image.open(screen) as frame, Image.open(photo) as source:
        if frame.size != (640, 480) or source.size != (6000, 2512):
            raise ValueError('Unexpected image geometry')
        expected = source.resize((640, 358), Image.Resampling.LANCZOS).convert('RGB')
        actual = frame.crop((0, 62, 640, 420)).convert('RGB')
        region = (10, 15, 630, 240)
        difference = ImageChops.difference(expected.crop(region), actual.crop(region))
        error = ImageStat.Stat(difference).mean
        border = ImageStat.Stat(frame.crop((100, 36, 535, 55))).mean
        lower = ImageStat.Stat(frame.crop((100, 425, 535, 437))).mean
        pixels = hashlib.sha256(frame.convert('RGB').tobytes()).hexdigest()
        return {'rgb_mae': error, 'upper_bar_rgb': border, 'lower_bar_rgb': lower, 'rgb_sha256': pixels,
                'wide_match': max(error + border + lower) < 8 and max(ImageStat.Stat(expected).stddev) > 40,
                'repair_prompt': pixels == REPAIR_RGB}


def check_screen(metrics, live=False):
    if metrics['repair_prompt']:
        raise RuntimeError('Unexpected catalog repair prompt; stopping')
    if live and metrics['nonblack'] < 250000:
        raise RuntimeError('No reliable live image; stopping before further keys')


def stock_catalog(press, screen, indexed):
    for key in ('menu', 'disp', *('iso',) * 4, 'exposure', *('iso',) * 5, *('exposure',) * 5):
        press(key)
    for label, expected in CATALOG_FRAMES.items():
        if indexed and label == 'recover-confirm':
            expected = INDEXED_CONFIRM
        if screen(label)['rgb_sha256'] != expected:
            raise RuntimeError('Unexpected stock menu frame before confirmation: ' + label)
        press('center')
    screen('after-recovery')
    press('shutter-half')
    check_screen(screen('return-live'), live=True)


def export_hashes(packaged, card, destination):
    if destination.exists():
        raise ValueError('Export path already used')
    packaged.export_sd_tree(card, destination)
    return {item.relative_to(destination).as_posix(): digest(item) for item in destination.rglob('*') if item.is_file()}


def prepare_catalog(args, root, packaged, photo, report, card, data, files):
    from PIL import Image

    packaged.create_sdhc_fat32_image(card, size_gib=4)
    serial = root / 'first/serial.log'
    try:
        with packaged.PackagedSession(root / 'first', data, sd_image=card, timeout_s=120) as session:
            report['first_boot'] = session.wait_liveview(120)
            if session.loader or session.mod or session.staged or not session.insert_sd():
                raise RuntimeError('Cannot initialize plain virtual card')
            session.sh('dmesg -n 1')

            def wait(seconds):
                photo.wait_guest_clock(lambda: photo.guest_uptime(session.sh('cat /proc/uptime')), seconds)

            wait(12)
            frame, count = session.screendump('first-live')
            with Image.open(frame) as image:
                image.save(args.out_dir / 'first-live.png')
            check_screen(dict(inspect_screen(frame, args.fixtures / COPY), nonblack=count), live=True)
            photo.hold_guest_shutter(session.qmp, wait)
            wait(20)
            session.press('play', settle=0)
            wait(8)
            frame, count = session.screendump('date')
            with Image.open(frame) as image:
                image.save(args.out_dir / 'first-date.png')
            check_screen(dict(inspect_screen(frame, args.fixtures / COPY), nonblack=count), live=True)
            session.press('shutter-half', settle=0)
            wait(4)
            session.eject_sd()
            wait(3)
        check_serial(serial.read_bytes())
    finally:
        if serial.exists():
            shutil.copyfile(serial, args.out_dir / 'first-serial.log')
    original = export_hashes(packaged, card, root / 'first-export')
    if ORIGINAL not in original or not any(name.startswith('AVF_INFO/') for name in original):
        raise RuntimeError('Missing stock photo or catalog')
    with Image.open(root / 'first-export' / ORIGINAL) as picture:
        report['first_format'] = picture.format
        report['first_size'] = stock_size(picture)
    duplicate = DESTINATIONS[args.layout]
    if duplicate in original or not card.is_file() or card.is_symlink() or card.parent != root:
        raise ValueError('Unexpected virtual card or duplicate name')
    with card.open('rb') as stream:
        offset = struct.unpack_from('<I', stream.read(512), 454)[0] * 512
    image = ['-i', f'{card}@@{offset}']
    if args.layout == 'outside':
        subprocess.run(['mmd', *image, '::/SCOPE239'], check=True, timeout=15)
    if args.layout in ('outside', 'folder'):
        subprocess.run(['mmd', *image, '::/' + duplicate.rsplit('/', 1)[0]], check=True, timeout=15)
    subprocess.run(['mcopy', '-n', *image, '-', '::/' + duplicate], input=files[duplicate], check=True, timeout=15)
    seeded = export_hashes(packaged, card, root / 'seed-export')
    if seeded != {**original, duplicate: FIXTURES[COPY]}:
        raise ValueError('Unexpected changes while adding a single fixture')
    report['seed'] = seeded
    print('Cold boot with intact stock catalog:', duplicate, flush=True)


def observe(args, root, packaged, photo, report):
    from PIL import Image

    data = Path(os.environ['DATA_DIR'])
    packaged.DEFAULT_ULOGIO = data / 'ulogio.bin'
    original_env = packaged.build_wbi_env

    def environment(**options):
        env = original_env(**options)
        env['EMOUNT_LENS'] = 'selp1650'
        return env

    packaged.build_wbi_env = environment
    files = seed(args.layout, args.fixtures)
    card = root / 'sd.img'
    if args.indexed:
        prepare_catalog(args, root, packaged, photo, report, card, data, files)
    else:
        report['seed'] = {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}
        packaged.create_sdhc_fat32_image(card, size_gib=4, files=files)
    del files
    serial = root / 'guest/serial.log'
    try:
        with packaged.PackagedSession(root / 'guest', data, sd_image=card, timeout_s=120) as session:
            if session.loader or session.mod or session.staged:
                raise RuntimeError('Expected stock firmware only')

            def uptime():
                photo.verify_guest_log(serial.read_bytes())
                return photo.guest_uptime(session.sh('cat /proc/uptime'))

            def wait(seconds):
                photo.wait_guest_clock(uptime, seconds)

            def screen(label):
                frame, count = session.screendump(label)
                path = args.out_dir / (label + '.png')
                with Image.open(frame) as image:
                    image.save(path)
                result = inspect_screen(path, args.fixtures / COPY)
                report['screens'][label] = dict(result, nonblack=count, sha256=digest(path))
                print(label, count, 'wide', result['wide_match'], flush=True)
                check_screen(report['screens'][label], live=label in ('live', 'exit', 'next-shot'))
                return report['screens'][label]

            def press(control):
                session.press(control, settle=0)
                report['keys'].append(control)
                wait(8 if control in ('play', 'center') else 4)

            report['boot'] = session.wait_liveview(120)
            if not session.insert_sd():
                raise RuntimeError('FAT32 fixture mount failed')
            session.sh('dmesg -n 1')
            wait(14)
            screen('live')
            if args.stock_catalog:
                press('play')
                screen('before-recovery')
                press('shutter-half')
                check_screen(screen('before-menu'), live=True)
                stock_catalog(press, screen, args.indexed)
            for index, control in enumerate(args.keys):
                press(control)
                screen(f'{index:02}-{control}')
            press('shutter-half')
            wait(1)
            screen('exit')
            if args.next_shot:
                photo.hold_guest_shutter(session.qmp, wait)
                wait(22)
                screen('next-shot')
            session.eject_sd()
            wait(3)
        check_serial(serial.read_bytes())
        export = root / 'export'
        final = export_hashes(packaged, card, export)
        report['export'] = final
        report['new_media'] = audit_media(report['seed'], final)
        verify_next_shot(report['new_media'], args.next_shot)
        if args.next_shot:
            with Image.open(export / report['new_media'][0]) as frame:
                report['next_format'] = frame.format
                report['next_size'] = stock_size(frame)
    finally:
        packaged.build_wbi_env = original_env
        for path in (serial, root / 'guest/driver.log'):
            if path.exists():
                shutil.copyfile(path, args.out_dir / path.name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--layout', choices=DESTINATIONS, required=True)
    parser.add_argument('--fixtures', type=Path, required=True)
    parser.add_argument('--out-dir', type=Path, required=True)
    parser.add_argument('--bionz-root', type=Path, default=Path('/opt/bionz'))
    parser.add_argument('--next-shot', action='store_true')
    parser.add_argument('--indexed', action='store_true', help='Cold boot the same card after a stock shot and an offline addition')
    parser.add_argument('--stock-catalog', action='store_true', help='Simulated sibling only: check stock recovery against known UI frames')
    parser.add_argument('--keys', nargs='+', choices=('play', 'iso', 'drive', 'center', 'disp', 'exposure'))
    args = parser.parse_args()
    if args.stock_catalog and (args.layout != 'sibling' or args.keys):
        parser.error('--stock-catalog requires --layout sibling and fixed controls')
    args.keys = args.keys or (DATE_KEYS if args.stock_catalog or args.indexed else FOLDER_KEYS)
    import photo_scope_239_module_qemu as photo
    from photo_scope_239_qemu import BIONZ_COMMIT
    commit = subprocess.check_output(['git', '-C', str(args.bionz_root), 'rev-parse', 'HEAD'], text=True).strip()
    if commit != BIONZ_COMMIT or digest(Path(os.environ['A6400_QEMU_DIR']) / 'build/qemu-system-arm') != QEMU_SHA:
        raise ValueError('Unverified simulator')
    sys.path.insert(0, str(args.bionz_root))
    from tools.research import qemu_packaged_runner as packaged
    args.out_dir.mkdir(parents=True, exist_ok=False)
    report = dict(camera_accessed=False, hardware_verified=False, module_loaded=False, layout=args.layout, indexed=args.indexed,
                  qemu_sha256=QEMU_SHA, bionz_commit=commit, stock_catalog=args.stock_catalog, next_shot=args.next_shot,
                  keys=[], screens={}, result='error')
    try:
        with tempfile.TemporaryDirectory(prefix='stock-playback-') as scratch:
            observe(args, Path(scratch), packaged, photo, report)
        report['result'] = 'observed'
    except Exception as error:
        report['error'] = str(error)
        raise
    finally:
        (args.out_dir / 'report.json').write_text(json.dumps(report, indent=2) + '\n')
        print('Result:', report['result'], report.get('new_media'), flush=True)


if __name__ == '__main__':
    main()
