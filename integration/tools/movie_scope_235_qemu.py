"""Exercise the stock movie marker extension through Mod Loader and real recording keys."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from photo_scope_239_qemu import BIONZ_COMMIT, PROBE, guest_uptime


def run(args):
    if args.out_dir.exists():
        raise ValueError('Use a new report directory')
    args.out_dir.mkdir(parents=True)
    PROBE.inspect_firmware(args.firmware_root)
    commit = subprocess.check_output(['git', '-C', '/opt/bionz', 'rev-parse', 'HEAD'], text=True).strip()
    if commit != BIONZ_COMMIT:
        raise ValueError('Unexpected runner source')
    sys.path.insert(0, '/opt/bionz')
    from tools.research import qemu_packaged_runner as packaged
    from tools.research.qemu_wbi_media_flows import validate_mp4_clip, validate_avchd_mts
    from PIL import Image

    packaged.DEFAULT_ULOGIO = args.data_dir / 'ulogio.bin'
    os.environ['CAIF_CAPTURE_SYNC'] = '1'
    original_env = packaged.build_wbi_env

    def movie_env(**kwargs):
        env = original_env(**kwargs)
        env.update(EMOUNT_LENS=args.lens, PL330_DMA='1', AUDIO_IO='1', CODEC_LIMITS='1',
                   CODEC_REPORT='/tmp/movie-codec.jsonl')
        return env

    packaged.build_wbi_env = movie_env
    module = args.build_dir / 'MovieScope235.mod'
    report = {'camera_accessed': False, 'hardware_verified': False, 'sensor_pixels': False,
              'code_injected_by_gdb': False, 'bionz_commit': commit, 'mode': args.mode,
              'module_sha256': hashlib.sha256(module.read_bytes()).hexdigest(), 'result': 'error',
              'stock_control': args.stock,
              'menu_check': args.menu_check, 'photo_loaded': args.with_photo,
              'model_options': {'EMOUNT_LENS': args.lens, 'PL330_DMA': '1', 'AUDIO_IO': '1', 'CODEC_LIMITS': '1'},
              'record_seconds': args.record_seconds, 'record_clock': 'wall' if args.wall_time else 'guest'}
    try:
        with tempfile.TemporaryDirectory(prefix='movie-scope-') as temporary:
            scratch = Path(temporary)
            sd = scratch / 'sd.img'
            packaged.create_sdhc_fat32_image(sd, size_gib=4)
            serial = None
            try:
                with packaged.PackagedSession(scratch / 'run', args.data_dir, sd_image=sd,
                                               loader=None if args.stock else args.build_dir / 'loader',
                                               mod=None if args.stock else module,
                                               timeout_s=120) as session:
                    serial = scratch / 'run' / 'serial.log'

                    def wait_guest(seconds):
                        start = guest_uptime(session.sh('cat /proc/uptime'))
                        deadline = time.monotonic() + 300
                        while guest_uptime(session.sh('cat /proc/uptime')) < start + seconds:
                            if time.monotonic() >= deadline:
                                raise TimeoutError('Guest clock stopped')
                            time.sleep(0.5)

                    def shot(tag):
                        frame, _ = session.screendump(tag)
                        Image.open(frame).save(args.out_dir / f'{tag}.png')

                    def press(name, tag):
                        rear, _ = packaged.load_frontends()
                        session.qmp.command('send-key', keys=[{'type': 'qcode', 'data': rear.KEYS[name]}],
                                            **{'hold-time': 120})
                        wait_guest(2)
                        shot(f'{tag}-{name}')

                    menu_visited = False
                    selected = 2

                    def select_mode(choice, tag):
                        nonlocal menu_visited, selected
                        navigation = ('menu', 'center') if menu_visited else (
                            'menu', 'disp', 'drive', 'exposure', 'center')
                        for index, key in enumerate(navigation):
                            press(key, f'{tag}-open-{index}')
                        while selected != choice:
                            key = 'disp' if selected > choice else 'exposure'
                            press(key, f'{tag}-option-{selected}')
                            selected += -1 if selected > choice else 1
                        press('center', f'{tag}-apply')
                        saved = session.sh('cat /tmp/a6400-movie-scope.cfg 2>/dev/null').strip()
                        if saved != 'MS23' + chr(choice):
                            raise RuntimeError(f'MENU did not save display choice {choice}: {saved!r}')
                        report.setdefault('menu_choices', []).append(choice)
                        print(f'MENU selected {choice}', flush=True)
                        press('menu', f'{tag}-exit')
                        menu_visited = True

                    report['boot'] = session.wait_liveview(120)
                    print('QEMU liveview ready', flush=True)
                    if not session.insert_sd():
                        raise RuntimeError('SD mount failed')
                    session.sh('dmesg -n 1')
                    wait_guest(12)
                    if not args.stock:
                        rear, moddev = packaged.load_frontends()
                        modules = [module]
                        if args.with_photo:
                            modules.append(args.build_dir / 'PhotoScope239.mod')
                        transfer = moddev.ModDev(session.console, session.loader, modules,
                                                nudge=lambda: rear.press_control(session.qmp, 'menu'),
                                                staged=session.staged)
                        transfer.wait_menu(240)
                        transfer.install()
                        if args.mode != 'off' and not args.menu_check:
                            choice = 1 if args.mode == 'mask' else 0
                            transfer.push('/tmp/a6400-movie-scope.cfg', b'MS23' + bytes([choice]))
                        session.press('menu', settle=0)
                        wait_guest(5)
                        shot('default-off-menu')
                        loader_log = session.sh('cat /tmp_bt/mods/mod_loader.log')
                        report['loader'] = {'installed': True, 'events': list(transfer.status.get('events', [])),
                                            'loader_log': loader_log, 'mod_on': 'mod_on' in loader_log}
                        if not report['loader']['mod_on']:
                            raise RuntimeError('Movie module did not load')
                        session.press('menu', settle=0)
                        wait_guest(5)
                        report['default_status'] = session.sh('cat /tmp_bt/mods/movie_scope_235.state 2>/dev/null')
                        if args.menu_check:
                            if int(report['default_status'].split()[0], 16) != 2:
                                raise RuntimeError('Fresh video display mode was not OFF')
                            final_choice = {'lines': 0, 'mask': 1, 'off': 2}[args.mode]
                            for index, choice in enumerate((0, 1, 2, final_choice)):
                                select_mode(choice, f'choice-{index}-{choice}')
                    shot('photo-standby')
                    report['status_standby'] = session.sh('cat /tmp_bt/mods/movie_scope_235.state 2>/dev/null')
                    report['saved_choice'] = session.sh('cat /tmp/a6400-movie-scope.cfg 2>/dev/null')
                    choice = {'lines': 0, 'mask': 1, 'off': 2}[args.mode]
                    if not args.stock and args.mode != 'off' and report['saved_choice'].strip() != 'MS23' + chr(choice):
                        raise RuntimeError('Guest did not receive the saved display mode')
                    session.press('movie', settle=0)
                    if args.wall_time:
                        time.sleep(args.record_seconds)
                    else:
                        wait_guest(args.record_seconds)
                    print('Movie recording started', flush=True)
                    shot('movie-recording-lcd')
                    report['status_recording'] = session.sh('cat /tmp_bt/mods/movie_scope_235.state 2>/dev/null')
                    if args.evf_check:
                        session.press('eye-sensor', settle=0)
                        time.sleep(3) if args.wall_time else wait_guest(5)
                        shot('movie-recording-evf')
                        session.press('eye-sensor', settle=0)
                        time.sleep(3) if args.wall_time else wait_guest(5)
                        shot('movie-recording-lcd-return')
                    session.press('movie', settle=0)
                    time.sleep(20) if args.wall_time else wait_guest(45)
                    shot('movie-stopped')
                    session.press('menu', settle=0)
                    wait_guest(3)
                    shot('menu')
                    report['module_log'] = session.sh('cat /tmp_bt/mods/movie_scope_235.state 2>/dev/null')
                    session.press('menu', settle=0)
                    wait_guest(3)
                    session.eject_sd()
                    wait_guest(3)
            finally:
                if serial and serial.exists():
                    shutil.copyfile(serial, args.out_dir / 'serial.log')
                report['files'] = packaged.export_sd_tree(sd, args.out_dir / 'capture')
                codec = Path('/tmp/movie-codec.jsonl')
                if codec.exists():
                    shutil.copyfile(codec, args.out_dir / codec.name)
            report['clips'] = []
            for path in sorted((args.out_dir / 'capture').rglob('*')):
                if path.suffix.lower() == '.mp4':
                    clip = validate_mp4_clip(path.read_bytes())
                elif path.suffix.lower() == '.mts':
                    clip = validate_avchd_mts(path.read_bytes())
                else:
                    continue
                report['clips'].append({'path': str(path.relative_to(args.out_dir / 'capture')),
                                        'sha256': hashlib.sha256(path.read_bytes()).hexdigest(), **clip})
                if path.suffix.lower() == '.mp4':
                    subprocess.run(['ffmpeg', '-v', 'error', '-i', str(path), '-map', '0:v:0',
                                    '-f', 'null', '-'], check=True, capture_output=True, timeout=60)
                    frames = subprocess.check_output(['ffmpeg', '-v', 'error', '-i', str(path),
                                                      '-map', '0:v:0', '-f', 'framemd5', '-'], timeout=60)
                    report['clips'][-1]['decoded_video_sha256'] = hashlib.sha256(frames).hexdigest()
                    report['clips'][-1]['ffmpeg_decode_passed'] = True
            if not report['clips']:
                raise RuntimeError('No recorded movie on the virtual card')
            report['result'] = 'recorded'
    except Exception as error:
        report['error'] = f'{type(error).__name__}: {error}'
    (args.out_dir / 'report.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report, indent=2))
    return 0 if report['result'] == 'recorded' else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--firmware-root', type=Path, required=True)
    parser.add_argument('--data-dir', type=Path, required=True)
    parser.add_argument('--build-dir', type=Path, required=True)
    parser.add_argument('--out-dir', type=Path, required=True)
    parser.add_argument('--mode', choices=('off', 'lines', 'mask'), required=True)
    parser.add_argument('--record-seconds', type=float, default=15)
    parser.add_argument('--evf-check', action='store_true')
    parser.add_argument('--menu-check', action='store_true', help='Select every mode through the real module menu')
    parser.add_argument('--with-photo', action='store_true', help='Load the default-OFF photo module alongside video')
    parser.add_argument('--wall-time', action='store_true', help='Use the established short-clip wall-clock recipe')
    parser.add_argument('--lens', choices=('none', 'selp1650'), default='none')
    parser.add_argument('--stock', action='store_true', help='Record without installing Mod Loader or SMOD')
    return run(parser.parse_args())


if __name__ == '__main__':
    raise SystemExit(main())
