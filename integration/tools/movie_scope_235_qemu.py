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

from photo_scope_239_qemu import BIONZ_COMMIT, PROBE, guest_uptime, wait_guest_clock
from photo_scope_239_module_qemu import (before_movie_key, first_menu_row_visible, menu_positions, movie_file_receipts,
                                         photo_hud_restored, recording_progress, recording_visible, sample_movie_memory,
                                         verify_unmasked)
from photo_scope_239_native_playback import check_serial


def movie_navigation(position, visited):
    opening = ('menu',) if visited else ('menu', 'disp', 'drive', 'exposure')
    return (*opening, *('exposure',) * position, 'center')


def verify_movie_menu(log, position, choices):
    selected = 2
    expected = []
    for choice in choices:
        expected.append(f'popup_open {position << 8 | selected:08x}')
        expected.append(f'popup_sel {position << 8 | choice:08x}')
        selected = choice
    actual = [line for line in log.splitlines() if line.startswith(('popup_open ', 'popup_sel '))]
    if not expected or actual != expected:
        raise ValueError('Movie menu row or selection sequence mismatch')


def verify_clip_counts(encoder, clips):
    if not encoder or [entry['frames'] for entry in encoder] != [clip['decoded_frames'] for clip in clips]:
        raise ValueError('Saved video frame counts differ from encoder cycles')


def verify_recording_events(path, expected):
    events = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    encoding = [event for event in events if event['ev'] in ('enc_start', 'enc_stop')]
    if [event['ev'] for event in encoding] != ['enc_start', 'enc_stop'] * expected:
        raise ValueError(f'Expected {expected} complete encoder cycles')
    clips = []
    for start, stop in zip(encoding[::2], encoding[1::2]):
        if (start.get('valid') is not True or stop.get('frames', 0) <= 0 or stop.get('au_dropped') != 0 or
                stop.get('why') not in ('final_picture', 'enc_stop_cmd')):
            raise ValueError('Invalid encoder start, empty recording or dropped access units')
        clips.append({key: start[key] for key in ('width', 'height', 'fps')} | {'frames': stop['frames']})
    return clips


def inspect_movie_surface(path, mode, evf=False):
    from PIL import Image

    with Image.open(path) as source:
        if source.size != (640, 480):
            raise ValueError('Unexpected movie surface dimensions')
        surface = source.convert('L')
    top, bottom = (114, 366) if evf else (62, 418)

    def fraction(start, end, low, high):
        histogram = surface.crop((180, start, 360, end)).histogram()
        return sum(histogram[low:high + 1]) / ((end - start) * 180)

    center = fraction(160, 260, 24, 255)
    bands = [fraction(start, end, 0, 16) for start, end in ((top - 16, top - 4), (bottom + 4, bottom + 16))]
    edges = [fraction(start, end, 240, 255) for start, end in ((top - 4, top), (bottom, bottom + 4))]
    inside = [fraction(start, end, 24, 255) for start, end in ((top, top + 2), (bottom - 2, bottom))]
    outside = [fraction(start, end, 0, 16) for start, end in ((top - 2, top), (bottom, bottom + 2))]
    valid = center > 0.9 and min(inside) > 0.85
    if mode == 'mask':
        valid = valid and min(bands + outside) > 0.85
    elif mode == 'lines':
        valid = valid and max(bands) < 0.15 and min(edges) > 0.85
    elif mode == 'off':
        valid = valid and max(bands + edges) < 0.15
    else:
        raise ValueError('Unknown movie marker choice')
    return {'valid': valid, 'center_visible': center, 'black_bands': bands, 'white_edges': edges,
            'inside_visible': inside, 'outside_black': outside, 'rows': [top, bottom]}


def verify_recorded_clips(directory, expected):
    from tools.research.qemu_codec_report import mp4_track_sample_bytes
    from tools.research.qemu_wbi_media_flows import validate_mp4_clip, validate_avchd_mts

    clips = []
    for path in sorted(directory.rglob('*')):
        options = []
        samples = None
        if path.suffix.lower() == '.mp4':
            data = path.read_bytes()
            clip = validate_mp4_clip(data)
            tracks = [track for track in mp4_track_sample_bytes(data) if track['handler'] == 'vide']
            if len(tracks) != 1 or not tracks[0]['samples']:
                raise ValueError(f'Expected one populated video track in {path.name}')
            samples = tracks[0]['samples']
            options = ['-ignore_editlist', '1']
        elif path.suffix.lower() == '.mts':
            clip = validate_avchd_mts(path.read_bytes())
        else:
            continue
        frames = subprocess.check_output(['ffmpeg', '-v', 'error', '-xerror', *options, '-i', str(path),
                                          '-map', '0:v:0', '-fps_mode', 'passthrough', '-f', 'framemd5', '-'], timeout=90)
        frame_count = sum(bool(line) and not line.startswith(b'#') for line in frames.splitlines())
        if not frame_count or (samples is not None and frame_count != samples):
            raise ValueError(f'Incomplete decode of {path.name}: {frame_count} frames for {samples} samples')
        clips.append({'path': str(path.relative_to(directory)), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                      **clip, 'video_samples': samples, 'decoded_frames': frame_count,
                      'decoded_video_sha256': hashlib.sha256(frames).hexdigest(),
                      'ffmpeg_decode_passed': True})
    if len(clips) != expected:
        raise ValueError(f'Expected {expected} saved clips, found {len(clips)}')
    return clips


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
    from PIL import Image

    packaged.DEFAULT_ULOGIO = args.data_dir / 'ulogio.bin'
    os.environ['CAIF_CAPTURE_SYNC'] = '1'
    original_env = packaged.build_wbi_env

    codec = args.out_dir.resolve() / 'movie-codec.jsonl'

    def movie_env(**kwargs):
        env = original_env(**kwargs)
        env.update(EMOUNT_LENS=args.lens, PL330_DMA='1', AUDIO_IO='1', CODEC_LIMITS='1',
                   CODEC_REPORT=str(codec))
        return env

    packaged.build_wbi_env = movie_env
    module = args.build_dir / 'MovieScope235.mod'
    modules = [module]
    if args.with_photo:
        modules.append(args.build_dir / 'PhotoScope239.mod')
    positions = menu_positions([path.read_bytes() for path in modules])
    report = {'camera_accessed': False, 'hardware_verified': False, 'sensor_pixels': False,
              'code_injected_by_gdb': False, 'bionz_commit': commit, 'mode': args.mode,
              'module_sha256': hashlib.sha256(module.read_bytes()).hexdigest(), 'result': 'error',
              'stock_control': args.stock,
              'menu_check': args.menu_check, 'photo_loaded': args.with_photo,
              'model_options': {'EMOUNT_LENS': args.lens, 'PL330_DMA': '1', 'AUDIO_IO': '1', 'CODEC_LIMITS': '1'},
              'record_seconds': args.record_seconds, 'record_clock': 'wall' if args.wall_time else 'guest'}
    if not args.stock:
        report['menu_positions'] = dict(zip((path.name for path in modules), positions))
        if args.with_photo:
            report['photo_module_sha256'] = hashlib.sha256(modules[1].read_bytes()).hexdigest()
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
                        wait_guest_clock(lambda: guest_uptime(session.sh('cat /proc/uptime')), seconds)

                    def shot(tag):
                        frame, _ = session.screendump(tag)
                        Image.open(frame).save(args.out_dir / f'{tag}.png')

                    def movie_surface(tag, evf=False):
                        for attempt in range(4):
                            if attempt:
                                wait_guest(0.5)
                            shot(tag)
                            result = inspect_movie_surface(args.out_dir / f'{tag}.png', args.mode, evf)
                            if result['valid']:
                                break
                        report.setdefault('surfaces', {})[tag] = result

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
                        navigation = movie_navigation(positions[0], menu_visited)
                        for index, key in enumerate(navigation):
                            press(key, f'{tag}-open-{index}')
                            if key == 'menu' and not first_menu_row_visible(args.out_dir / f'{tag}-open-{index}-menu.png'):
                                raise RuntimeError('MENU did not open on the first row; navigation stopped')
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
                        if not report['loader']['mod_on'] or 'mod_on_rejected' in loader_log:
                            raise RuntimeError('Movie module did not load')
                        report['startup_menu_visible'] = first_menu_row_visible(args.out_dir / 'default-off-menu.png')
                        if report['startup_menu_visible']:
                            session.press('menu', settle=0)
                            wait_guest(5)
                        else:
                            verify_unmasked(args.out_dir / 'default-off-menu.png')
                        report['default_status'] = session.sh('cat /tmp_bt/mods/movie_scope_235.state 2>/dev/null')
                        if int(report['default_status'].split()[1], 16) != 1:
                            raise RuntimeError('Video module did not verify the target libraries')
                        if args.menu_check:
                            if int(report['default_status'].split()[0], 16) != 2:
                                raise RuntimeError('Fresh video display mode was not OFF')
                            final_choice = {'lines': 0, 'mask': 1, 'off': 2}[args.mode]
                            for index, choice in enumerate((0, 1, 2, final_choice)):
                                select_mode(choice, f'choice-{index}-{choice}')
                            report['menu_log'] = session.sh('cat /tmp_bt/mods/mod_loader.log')
                            verify_movie_menu(report['menu_log'], positions[0], report['menu_choices'])
                    shot('photo-standby')
                    if args.lens != 'none':
                        verify_unmasked(args.out_dir / 'photo-standby.png')
                    report['status_standby'] = session.sh('cat /tmp_bt/mods/movie_scope_235.state 2>/dev/null')
                    report['saved_choice'] = session.sh('cat /tmp/a6400-movie-scope.cfg 2>/dev/null')
                    choice = {'lines': 0, 'mask': 1, 'off': 2}[args.mode]
                    if not args.stock and args.mode != 'off' and report['saved_choice'].strip() != 'MS23' + chr(choice):
                        raise RuntimeError('Guest did not receive the saved display mode')
                    if args.movie_memory:
                        sample_movie_memory(session, report, 1, 'before_key')
                    before = before_movie_key(codec, 1)
                    session.press('movie', settle=0)
                    if args.wall_time:
                        time.sleep(args.record_seconds)
                    else:
                        wait_guest(args.record_seconds)
                    movie_surface('movie-recording-lcd')
                    check = {'rec': recording_visible(args.out_dir / 'movie-recording-lcd.png'),
                             **recording_progress(codec, before)}
                    report['recording_check'] = check
                    if args.movie_memory:
                        sample_movie_memory(session, report, 1, 'first_check')
                    if not check['rec'] or not check['encoder']:
                        raise RuntimeError('Recording did not confirm REC and encoder start together')
                    print('Movie recording started', flush=True)
                    report['status_recording'] = session.sh('cat /tmp_bt/mods/movie_scope_235.state 2>/dev/null')
                    if args.evf_check:
                        session.press('eye-sensor', settle=0)
                        wait_guest(1)
                        movie_surface('movie-recording-evf', True)
                        session.press('eye-sensor', settle=0)
                        wait_guest(1)
                        movie_surface('movie-recording-lcd-return')
                    session.press('movie', settle=0)
                    time.sleep(20) if args.wall_time else wait_guest(45)
                    shot('movie-stopped')
                    report['photo_hud_restored'] = photo_hud_restored(
                        args.out_dir / 'photo-standby.png', args.out_dir / 'movie-stopped.png')
                    if args.movie_memory:
                        stage = 'returned' if report['photo_hud_restored'] else 'stop_timeout'
                        sample_movie_memory(session, report, 1, stage)
                    if not report['photo_hud_restored']:
                        raise RuntimeError('Photo HUD did not return after recording')
                    if args.lens != 'none':
                        verify_unmasked(args.out_dir / 'movie-stopped.png')
                    session.press('menu', settle=0)
                    wait_guest(3)
                    shot('menu')
                    report['module_log'] = session.sh('cat /tmp_bt/mods/movie_scope_235.state 2>/dev/null')
                    if args.with_photo:
                        report['photo_log'] = session.sh('cat /tmp_bt/mods/photo_scope_239.log 2>/dev/null')
                        if any(token in report['photo_log'] for token in ('enabled', 'diag-', 'unsupported-library')):
                            raise RuntimeError('Video menu unexpectedly activated the photo module')
                    session.press('menu', settle=0)
                    wait_guest(3)
                    session.eject_sd()
                    wait_guest(3)
            finally:
                if serial and serial.exists():
                    shutil.copyfile(serial, args.out_dir / 'serial.log')
                report['files'] = packaged.export_sd_tree(sd, args.out_dir / 'capture')
                report['movie_files'] = movie_file_receipts(args.out_dir / 'capture')
            report['encoder'] = verify_recording_events(codec, 1)
            report['clips'] = verify_recorded_clips(args.out_dir / 'capture', 1)
            verify_clip_counts(report['encoder'], report['clips'])
            check_serial((args.out_dir / 'serial.log').read_bytes())
            if not all(surface['valid'] for surface in report['surfaces'].values()):
                raise ValueError('Movie display or synthetic scene verification failed')
            report['result'] = 'recorded'
    except KeyboardInterrupt:
        report['result'] = 'interrupted'
        raise
    except Exception as error:
        report['error'] = f'{type(error).__name__}: {error}'
    finally:
        packaged.build_wbi_env = original_env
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
    parser.add_argument('--movie-memory', action='store_true', help='Sample guest memory at recording transitions')
    parser.add_argument('--menu-check', action='store_true', help='Select every mode through the real module menu')
    parser.add_argument('--with-photo', action='store_true', help='Load the default-OFF photo module alongside video')
    parser.add_argument('--wall-time', action='store_true', help='Use the established short-clip wall-clock recipe')
    parser.add_argument('--lens', choices=('none', 'selp1650'), default='none')
    parser.add_argument('--stock', action='store_true', help='Record without installing Mod Loader or SMOD')
    args = parser.parse_args()
    if args.stock and (args.with_photo or args.menu_check or args.mode != 'off'):
        parser.error('--stock requires --mode off without modules or menu selection')
    return run(args)


if __name__ == '__main__':
    raise SystemExit(main())
