"""Run the compiled movie marker extension on ARM with bounded native UI calls."""

from pathlib import Path
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent


class RecordingTests(unittest.TestCase):
    def test_transition_memory_is_a_guest_sample_not_cache_or_peak(self):
        from unittest.mock import Mock

        sys.path.insert(0, str(ROOT / 'integration/tools'))
        try:
            from photo_scope_239_module_qemu import sample_movie_memory
        finally:
            sys.path.pop(0)
        session = Mock()
        reply = ('/ # cat /proc/uptime /proc/meminfo\r\n114.63 69.41\r\nMemTotal: 112544 kB\r\n'
                 'MemFree:  1052 kB\r\nCached: 50000 kB\r\nSwapTotal: 0 kB\r\n/ # ')
        session.sh.return_value = reply
        report = {}
        sample_movie_memory(session, report, 2, 'first_check')
        self.assertEqual(report['movie_memory_kib'], [{'cycle': 2, 'stage': 'first_check', 'uptime': 114.63,
                                                       'MemTotal': 112544, 'MemFree': 1052, 'SwapTotal': 0}])
        for invalid in (reply.replace('114.63', '114'), reply.replace('MemFree:', 'Cached:'),
                        reply.replace('1052', '112545'), reply + '\nMemFree: invalid kB'):
            session.sh.return_value = invalid
            with self.subTest(reply=invalid), self.assertRaises(ValueError):
                sample_movie_memory(session, report, 2, 'start_timeout')
        self.assertEqual(len(report['movie_memory_kib']), 1)

    def test_menu_receipts_require_each_selection_on_the_movie_row_even_when_repeated(self):
        sys.path.insert(0, str(ROOT / 'integration/tools'))
        try:
            from movie_scope_235_qemu import verify_movie_menu
        finally:
            sys.path.pop(0)
        choices = [0, 1, 2, 2]
        log = ('popup_open 00000102\npopup_sel 00000100\n'
               'popup_open 00000100\npopup_sel 00000101\n'
               'popup_open 00000101\nmod_off 1d3ae000\npopup_sel 00000102\n'
               'popup_open 00000102\npopup_sel 00000102\n')
        verify_movie_menu(log, 1, choices)
        verify_movie_menu(log.replace('0000010', '0000000'), 0, choices)
        for invalid in (log.rsplit('popup_open', 1)[0], log.replace('00000101', '00000001'),
                        log.replace('popup_open 00000100', 'popup_open 00000102'), log + log):
            with self.subTest(log=invalid), self.assertRaises(ValueError):
                verify_movie_menu(invalid, 1, choices)

    def test_album_reenable_cannot_mask_a_later_failed_off_or_processing_while_off(self):
        sys.path.insert(0, str(ROOT / 'integration/tools'))
        try:
            from photo_scope_239_module_qemu import verify_photo_switches
        finally:
            sys.path.pop(0)
        history = 'enabled\ncopy-saved\ndisabled\nfree-kib\n00000548\nenabled\nview-closed\n'
        expected = ['enabled', 'disabled', 'enabled', 'disabled']
        verify_photo_switches(history + 'copy-saved\ndisabled\n', expected)
        for invalid in (history, history + 'disabled\ncopy-ms\n',
                        history.replace('free-kib', 'copy-failed') + 'disabled\n'):
            with self.subTest(log=invalid), self.assertRaises(ValueError):
                verify_photo_switches(invalid, expected)

    def test_second_key_snapshot_compares_bytes_without_writing_the_image(self):
        from unittest.mock import patch

        sys.path.insert(0, str(ROOT / 'integration/tools'))
        try:
            from photo_scope_239_module_qemu import first_clip_snapshot, movie_file_receipts
        finally:
            sys.path.pop(0)
        with tempfile.TemporaryDirectory() as folder, patch.object(subprocess, 'run') as read:
            root = Path(folder)
            card = root / 'sd.img'
            sector = bytearray(512)
            struct.pack_into('<I', sector, 454, 2048)
            card.write_bytes(sector)
            clip = root / 'PRIVATE/M4ROOT/CLIP/C0001.MP4'
            clip.parent.mkdir(parents=True)
            clip.with_suffix('.XML').write_bytes(b'not a clip')
            read.return_value = subprocess.CompletedProcess([], 0, b'first', b'')
            before = first_clip_snapshot(card)
            self.assertEqual(read.call_args.args[0], ['mcopy', '-i', f'{card}@@1048576',
                                                      '::/PRIVATE/M4ROOT/CLIP/C0001.MP4', '-'])
            self.assertEqual(before['sha256'], hashlib.sha256(b'first').hexdigest())
            self.assertEqual(movie_file_receipts(root, before), [])
            clip.write_bytes(b'')
            self.assertEqual(movie_file_receipts(root, before)[0]['bytes'], 0)
            self.assertFalse(movie_file_receipts(root, before)[0]['matches_before_second_key'])
            clip.write_bytes(b'other')
            self.assertFalse(movie_file_receipts(root, before)[0]['matches_before_second_key'])
            clip.write_bytes(b'first')
            clip.with_name('C0002.mp4').write_bytes(b'second')
            first, second = movie_file_receipts(root, before)
            self.assertTrue(first['matches_before_second_key'])
            self.assertNotIn('matches_before_second_key', second)
            self.assertEqual(second['bytes'], 6)
            self.assertEqual(card.read_bytes(), sector)

    def test_unreadable_snapshot_is_not_an_empty_or_matching_file(self):
        from unittest.mock import patch

        sys.path.insert(0, str(ROOT / 'integration/tools'))
        try:
            from photo_scope_239_module_qemu import first_clip_snapshot, movie_file_receipts
        finally:
            sys.path.pop(0)
        with tempfile.TemporaryDirectory() as folder, patch.object(subprocess, 'run') as read:
            root = Path(folder)
            card = root / 'sd.img'
            card.write_bytes(bytes(512))
            read.return_value = subprocess.CompletedProcess([], 1, b'partial', b'file not found')
            before = first_clip_snapshot(card)
            self.assertEqual(before['error'], 'file not found')
            clip = root / before['path']
            clip.parent.mkdir(parents=True)
            clip.write_bytes(b'partial')
            self.assertNotIn('matches_before_second_key', movie_file_receipts(root, before)[0])
            read.side_effect = subprocess.TimeoutExpired('mcopy', 5)
            self.assertIn('error', first_clip_snapshot(card))

    def test_transition_rejects_photo_processing_before_first_still(self):
        sys.path.insert(0, str(ROOT / 'integration/tools'))
        try:
            from photo_scope_239_module_qemu import verify_photo_idle
        finally:
            sys.path.pop(0)
        loaded = 'diag-copy\nenabled\n'
        verify_photo_idle('', False)
        verify_photo_idle(loaded, True)
        with self.assertRaises(ValueError):
            verify_photo_idle(loaded, False)
        for event in ('jpeg-cropped', 'crop-failed', 'parse-ok', 'copy-ms', 'copy-saved', 'copy-failed',
                      'memory-low', 'disabled', 'disabled\nenabled'):
            with self.subTest(event=event), self.assertRaises(ValueError):
                verify_photo_idle(loaded + event + '\n', True)
        with self.assertRaises(ValueError):
            verify_photo_idle('', True)

    def test_stock_idle_interval_removes_only_the_two_menu_keys(self):
        from unittest.mock import Mock, call

        sys.path.insert(0, str(ROOT / 'integration/tools'))
        try:
            from photo_scope_239_module_qemu import stock_recording_interval
        finally:
            sys.path.pop(0)
        session = Mock()
        stock_recording_interval(session, session.wait, session.screen, False)
        self.assertEqual(session.mock_calls, [call.press('menu', settle=0), call.wait(10),
                                              call.screen('stock-menu-between'), call.press('menu', settle=0),
                                              call.wait(3)])
        session.reset_mock()
        stock_recording_interval(session, session.wait, session.screen, True)
        self.assertEqual(session.mock_calls, [call.wait(10), call.screen('stock-idle-between'), call.wait(3)])

    def test_stock_double_recording_control_excludes_loader_and_mixed_modes(self):
        from types import SimpleNamespace

        sys.path.insert(0, str(ROOT / 'integration/tools'))
        try:
            from photo_scope_239_module_qemu import stock_movie_control
        finally:
            sys.path.pop(0)
        options = dict(stock_movie=True, movie_check=True, movie_once=False, movie_mode='off',
                       movie_lens='selp1650', raw_jpeg=True, native_wide=True, shots=1,
                       diagnostic=None, ram_package=None, with_movie=False, with_lut=False,
                       menu_check=False, off_check=False, evf_check=False, fn_check=False,
                       playback_check=False, cold_boot_check=False)
        self.assertFalse(stock_movie_control(SimpleNamespace(stock_movie=False)))
        self.assertTrue(stock_movie_control(SimpleNamespace(**options)))
        for name, value in options.items():
            if name != 'stock_movie':
                replacement = {'movie_lens': 'none', 'movie_mode': 'mask', 'shots': 2,
                               'diagnostic': 'guides', 'ram_package': Path('.')}.get(name, not value)
                with self.subTest(name=name), self.assertRaises(ValueError):
                    stock_movie_control(SimpleNamespace(**(options | {name: replacement})))

    def test_menu_navigation_rejects_liveview_or_highlight_without_menu(self):
        from PIL import Image

        sys.path.insert(0, str(ROOT / 'integration/tools'))
        try:
            from movie_scope_235_qemu import first_menu_row_visible
        finally:
            sys.path.pop(0)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'display.png'
            image = Image.new('RGB', (640, 480), (120, 120, 120))
            image.save(path)
            self.assertFalse(first_menu_row_visible(path))
            image.paste((195, 75, 0), (18, 125, 622, 174))
            image.save(path)
            self.assertFalse(first_menu_row_visible(path))
            image.paste((153, 153, 153), (0, 429, 640, 430))
            image.save(path)
            self.assertTrue(first_menu_row_visible(path))
            image.paste((0, 0, 0), (18, 125, 622, 174))
            image.save(path)
            self.assertFalse(first_menu_row_visible(path))

    def test_photo_menu_waits_then_retries_only_from_confirmed_liveview(self):
        from PIL import Image
        from unittest.mock import Mock

        sys.path.insert(0, str(ROOT / 'integration/tools'))
        try:
            from photo_scope_239_module_qemu import confirm_photo_menu
        finally:
            sys.path.pop(0)
        live = Image.new('RGB', (640, 480), (120, 120, 120))
        live.paste('white', (275, 0, 375, 34))
        menu = Image.new('RGB', live.size, (153, 153, 153))
        menu.paste((195, 75, 0), (18, 125, 622, 174))
        unknown = Image.new('RGB', live.size, 'black')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            live.save(root / 'default-off.png')
            live.save(root / 'open.png')
            session = Mock()
            menu.save(root / 'open-settled.png')
            self.assertEqual(confirm_photo_menu(root, 'open', session, session.wait, session.screen),
                             root / 'open-settled.png')
            unknown.save(root / 'open-settled.png')
            with self.assertRaisesRegex(RuntimeError, 'Unknown screen'):
                confirm_photo_menu(root, 'open', session, session.wait, session.screen)
            session.press.assert_not_called()
            live.save(root / 'open-settled.png')
            live.save(root / 'open-retry.png')
            with self.assertRaisesRegex(RuntimeError, 'after retry'):
                confirm_photo_menu(root, 'open', session, session.wait, session.screen)
            session.press.assert_called_once_with('menu', settle=0)
            session.reset_mock()
            menu.save(root / 'open-retry.png')
            self.assertEqual(confirm_photo_menu(root, 'open', session, session.wait, session.screen),
                             root / 'open-retry.png')
            session.press.assert_called_once_with('menu', settle=0)

    def test_encoder_start_must_belong_to_the_current_recording(self):
        sys.path.insert(0, str(ROOT / 'integration/tools'))
        try:
            from photo_scope_239_module_qemu import before_movie_key, recording_progress
        finally:
            sys.path.pop(0)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'events.jsonl'
            first = before_movie_key(path, 1)
            self.assertFalse(recording_progress(path, first)['encoder'])
            channel = b'{"ev":"create_ch","ch":1}\n'
            start = b'{"ev":"enc_start","valid":true}\n'
            stop = b'{"ev":"enc_stop"}\n'
            path.write_bytes(channel + start)
            self.assertEqual(recording_progress(path, first), {'encoder': True, 'new_channels': [1]})
            path.write_bytes(channel + start + stop)
            second = before_movie_key(path, 2)
            self.assertEqual(recording_progress(path, second), {'encoder': False, 'new_channels': []})
            for partial in (b'', start[:10], start[:-1]):
                path.write_bytes(second + channel + partial)
                self.assertEqual(recording_progress(path, second), {'encoder': False, 'new_channels': [1]})
            path.write_bytes(second + start)
            self.assertEqual(recording_progress(path, second), {'encoder': True, 'new_channels': []})
            for invalid in (start, second + start + start, second + start.replace(b'true', b'false'),
                            second + stop, second + start + stop):
                path.write_bytes(invalid)
                with self.assertRaises(ValueError):
                    recording_progress(path, second)

    def test_reject_missing_previous_cycle_and_encoder_started_before_key(self):
        sys.path.insert(0, str(ROOT / 'integration/tools'))
        try:
            from photo_scope_239_module_qemu import before_movie_key
        finally:
            sys.path.pop(0)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'events.jsonl'
            start = b'{"ev":"enc_start","valid":true}\n'
            previous = start + b'{"ev":"enc_stop"}\n'
            for cycle, data in ((1, start), (2, b''), (2, start), (2, previous + start), (2, previous + start[:-1])):
                path.write_bytes(data)
                with self.subTest(cycle=cycle, data=data), self.assertRaises(ValueError):
                    before_movie_key(path, cycle)

    def test_movie_row_follows_the_guide_identity_and_saved_frames_match_each_cycle(self):
        sys.path.insert(0, str(ROOT / 'integration/tools'))
        try:
            from movie_scope_235_qemu import menu_positions, movie_navigation, verify_clip_counts
        finally:
            sys.path.pop(0)
        movie, guides, old = [bytes(12) + name.encode() for name in ('視頻寬銀幕', '照片 2.39:1', '超宽幅')]
        self.assertEqual(menu_positions([movie, guides]), [1, 0])
        self.assertEqual(menu_positions([movie, old]), [0, 1])
        self.assertEqual(movie_navigation(1, False), ('menu', 'disp', 'drive', 'exposure', 'exposure', 'center'))
        self.assertEqual(movie_navigation(1, True), ('menu', 'exposure', 'center'))
        self.assertEqual(movie_navigation(0, True), ('menu', 'center'))
        encoder = [{'frames': 30}, {'frames': 60}]
        clips = [{'decoded_frames': 30}, {'decoded_frames': 60}]
        verify_clip_counts(encoder, clips)
        for invalid in ([], clips[:1], clips[::-1], [{'decoded_frames': 90}]):
            with self.assertRaisesRegex(ValueError, 'frame counts'):
                verify_clip_counts(encoder, invalid)

    def test_decode_requires_every_video_sample(self):
        from types import ModuleType
        from unittest.mock import patch

        sys.path.insert(0, str(ROOT / 'integration/tools'))
        try:
            from movie_scope_235_qemu import verify_recorded_clips
        finally:
            sys.path.pop(0)
        tables = ModuleType('tools.research.qemu_codec_report')
        tables.mp4_track_sample_bytes = lambda data: [{'handler': 'vide', 'samples': 2}]
        media = ModuleType('tools.research.qemu_wbi_media_flows')
        media.validate_mp4_clip = media.validate_avchd_mts = lambda data: {'format': 'MP4'}
        with tempfile.TemporaryDirectory() as folder, patch.dict(sys.modules, {tables.__name__: tables, media.__name__: media}), \
                patch.object(subprocess, 'check_output') as decode:
            directory = Path(folder)
            (directory / 'C0001.MP4').write_bytes(b'test')
            decode.return_value = b'# video\n0, frame1\n'
            with self.assertRaises(ValueError):
                verify_recorded_clips(directory, 1)
            decode.return_value += b'0, frame2\n'
            self.assertEqual(verify_recorded_clips(directory, 1)[0]['decoded_frames'], 2)
            self.assertIn('-ignore_editlist', decode.call_args.args[0])
            with self.assertRaises(ValueError):
                verify_recorded_clips(directory, 2)

    def test_display_distinguishes_marker_modes_and_rejects_black_viewfinder(self):
        from PIL import Image

        sys.path.insert(0, str(ROOT / 'integration/tools'))
        try:
            from movie_scope_235_qemu import inspect_movie_surface, recording_visible
        finally:
            sys.path.pop(0)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'view.png'
            Image.new('RGB', (640, 384), 'red').save(path)
            with self.assertRaises(ValueError):
                recording_visible(path)
            for evf, top, bottom in ((False, 62, 418), (True, 114, 366)):
                for mode in ('lines', 'mask', 'off'):
                    image = Image.new('L', (640, 480), 128)
                    if mode == 'lines':
                        image.paste(255, (0, top - 4, 640, top))
                        image.paste(255, (0, bottom, 640, bottom + 4))
                    if mode == 'mask':
                        image.paste(0, (0, 0, 640, top))
                        image.paste(0, (0, bottom, 640, 480))
                    image.save(path)
                    for expected in ('lines', 'mask', 'off'):
                        self.assertEqual(inspect_movie_surface(path, expected, evf)['valid'], mode == expected)
                    image.paste(0, (0, top, 640, bottom))
                    image.save(path)
                    self.assertFalse(inspect_movie_surface(path, mode, evf)['valid'])

    def test_recordings_require_distinct_complete_encoder_cycles(self):
        sys.path.insert(0, str(ROOT / 'integration/tools'))
        try:
            from movie_scope_235_qemu import verify_recording_events
        finally:
            sys.path.pop(0)
        start = {'ev': 'enc_start', 'valid': True, 'fps': 59.94, 'width': 1920, 'height': 1080}
        stop = {'ev': 'enc_stop', 'why': 'final_picture', 'frames': 60, 'au_dropped': 0}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'codec.jsonl'
            for events in ([], [start], [start, stop], [start, start, stop, stop],
                           [start, stop, start, {**stop, 'frames': 0}],
                           [start, stop, start, {**stop, 'au_dropped': 1}],
                           [start, stop, start, {**stop, 'why': 'unrealize'}],
                           [start, stop, start, {**stop, 'why': 'restart'}],
                           [start, stop, {**start, 'valid': 'false'}, stop],
                           [start, stop, {**start, 'valid': False}, stop]):
                with self.subTest(events=events), self.assertRaises(ValueError):
                    path.write_text('\n'.join(map(json.dumps, events)))
                    verify_recording_events(path, 2)
            path.write_text('\n'.join(map(json.dumps, [start, stop, {'ev': 'create_ch'}, start, stop])))
            self.assertEqual([clip['frames'] for clip in verify_recording_events(path, 2)], [60, 60])


class MovieScopeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which('zig'):
            raise unittest.SkipTest('ARM compiler unavailable')
        from elftools.elf.elffile import ELFFile

        cls.temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temporary.cleanup)
        objects = []
        for name in ('movie_scope_235.c', 'movie_scope_235_trampoline.S'):
            output = Path(cls.temporary.name) / (name + '.o')
            subprocess.run(['zig', 'cc', '-target', 'thumb-linux-gnueabi', '-mcpu=cortex_a5-neon',
                            '-mfloat-abi=softfp', '-mfpu=vfpv3-d16', '-Os', '-ffreestanding',
                            '-fno-builtin', '-nostdlib', '-fno-stack-protector', '-fno-unwind-tables',
                            '-fno-asynchronous-unwind-tables', '-fpie', '-fvisibility=hidden',
                            '-Wall', '-Wextra', '-Werror', '-c',
                            str(ROOT / 'v5-tab7/mods' / name), '-o', str(output)], check=True)
            objects.append(str(output))
        elf_path = Path(cls.temporary.name) / 'movie.elf'
        subprocess.run(['zig', 'ld.lld', '--build-id=none', '-T', str(ROOT / 'v5-tab7/mlv2/mod_v2.ld'),
                        *objects, '-o', str(elf_path)], check=True,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        with elf_path.open('rb') as stream:
            elf = ELFFile(stream)
            cls.symbols = {s.name: s['st_value'] for s in elf.get_section_by_name('.symtab').iter_symbols()}
            cls.code = elf.get_section_by_name('.text').data()

    def machine(self):
        import unicorn
        from unicorn import arm_const as arm

        vm = unicorn.Uc(unicorn.UC_ARCH_ARM, unicorn.UC_MODE_THUMB)
        for address, size in ((0x10000, 0x10000), (0x200000, 0x20000), (0x300000, 0x30000),
                              (0x400000, 0x10000), (0x800000, 0x10000), (0x631E000, 0x1000)):
            vm.mem_map(address, size)
        vm.mem_write(0x10000, self.code)
        vm.reg_write(arm.UC_ARM_REG_C1_C0_2, 0xF00000)
        vm.reg_write(arm.UC_ARM_REG_FPEXC, 0x40000000)
        return vm

    def call(self, vm, name, arguments=(), stack=b''):
        from unicorn import arm_const as arm

        for index, value in enumerate(arguments):
            vm.reg_write(getattr(arm, f'UC_ARM_REG_R{index}'), value)
        vm.mem_write(0x21F000, stack or bytes(16))
        for index in range(4, 12):
            vm.reg_write(getattr(arm, f'UC_ARM_REG_R{index}'), 0x70000000 + index)
        vm.reg_write(arm.UC_ARM_REG_SP, 0x21F000)
        vm.reg_write(arm.UC_ARM_REG_LR, 0x800001)
        vm.emu_start((0x10000 + self.symbols[name]) | 1, 0x800000, count=5000000)
        self.assertEqual(vm.reg_read(arm.UC_ARM_REG_PC), 0x800000)
        self.assertEqual(vm.reg_read(arm.UC_ARM_REG_SP), 0x21F000)
        self.assertEqual([vm.reg_read(getattr(arm, f'UC_ARM_REG_R{i}')) for i in range(4, 12)],
                         [0x70000000 + i for i in range(4, 12)])

    def test_three_states_preserve_native_inner_edges_and_restore_colors(self):
        import unicorn
        from unicorn import arm_const as arm

        vm = self.machine()
        bss = 0x10000 + self.symbols['__smod_bss']
        widget, frame = 0x300000, 0x310000
        lines = widget + 0xFB8
        records = 0x400000
        vm.mem_write(lines, struct.pack('<I', 0x320000))
        vm.mem_write(0x320028, struct.pack('<I', 0x800101))
        vm.mem_write(lines + 0x1E4, struct.pack('<I', records))
        vm.mem_write(lines + 0x1EC, b'\x02')
        colors = (b'\x11\x22\x33\x88', b'\x66\x77\x88\x99')
        for index, color in enumerate(colors):
            vm.mem_write(records + index * 44 + 34, color)
        drawn, colored = [], []

        def native(machine, address, _size, _data):
            r = [machine.reg_read(getattr(arm, f'UC_ARM_REG_R{i}')) for i in range(4)]
            if address == 0x631E054:
                self.assertEqual(r[0], lines + 0x15C)
                color = bytes(machine.mem_read(r[2], 4))
                colored.append((r[1], color))
                machine.mem_write(records + r[1] * 44 + 34, color)
            elif address == (0x10000 + self.symbols['movie_scope_235_original_line']) & ~1:
                width, height = struct.unpack('<2f', machine.mem_read(machine.reg_read(arm.UC_ARM_REG_SP), 8))
                drawn.append((r[0], r[1], *struct.unpack('<2f', struct.pack('<2I', r[2], r[3])), width, height))
            elif address == 0x800100:
                machine.reg_write(arm.UC_ARM_REG_R0, struct.unpack('<I', struct.pack('<f', 480.0))[0])
            else:
                return
            machine.reg_write(arm.UC_ARM_REG_PC, machine.reg_read(arm.UC_ARM_REG_LR))

        vm.hook_add(unicorn.UC_HOOK_CODE, native)

        def syscall(machine, _number, _data):
            self.assertEqual(machine.reg_read(arm.UC_ARM_REG_R7), 5)
            machine.reg_write(arm.UC_ARM_REG_R0, 0xFFFFFFFE)

        vm.hook_add(unicorn.UC_HOOK_INTR, syscall)
        for mode in (1, 0, 2, 1):
            vm.mem_write(bss, bytes([mode, 0, 0, 0]) + struct.pack('<I', 1))
            vm.mem_write(frame, b'\xA5' * 128)
            self.call(vm, 'movie_scope_235_adjust', (widget, frame, 1))
            locals_after = bytes(vm.mem_read(frame, 128))
            expected = bytearray(b'\xA5' * 128)
            if mode < 2:
                expected[0x47], expected[0x45] = 1, 7
            self.assertEqual(locals_after, bytes(expected))
            for index, y in enumerate((110.0, 366.0)):
                coords = struct.unpack('<2I', struct.pack('<2f', 32.0, y))
                self.call(vm, 'movie_scope_235_line', (lines, index, *coords), struct.pack('<2f', 576.0, 4.0))
                expected_y = 0.0 if mode == 1 and index == 0 else y
                expected_height = (y + 4 if index == 0 else 480 - y) if mode == 1 else 4.0
                self.assertEqual(drawn[-1], (lines, index, 32.0, expected_y, 576.0, expected_height))
            if mode != 1:
                self.assertEqual([bytes(vm.mem_read(records + i * 44 + 34, 4)) for i in range(2)], list(colors))
            else:
                self.assertEqual([bytes(vm.mem_read(records + i * 44 + 34, 4)) for i in range(2)], [b'\0\0\0\xff'] * 2)
            self.call(vm, 'movie_scope_235_finished')
            self.assertEqual(struct.unpack('<I', vm.mem_read(bss + 8, 4))[0], 0)
        # Photo/overlay contexts retain every original setting and line size.
        vm.mem_write(frame, b'\xA5' * 128)
        self.call(vm, 'movie_scope_235_adjust', (widget, frame, 0))
        self.assertEqual(bytes(vm.mem_read(frame, 128)), b'\xA5' * 128)
        self.assertEqual([bytes(vm.mem_read(records + index * 44 + 34, 4)) for index in range(2)], list(colors))
        colored.clear()
        updated = b'\x30\x40\x50\x60'
        vm.mem_write(records + 34, updated)
        for mode, context in ((2, 1), (0, 1), (1, 0)):
            vm.mem_write(bss, bytes([mode]))
            self.call(vm, 'movie_scope_235_adjust', (widget, frame, context))
            self.call(vm, 'movie_scope_235_finished')
        self.assertEqual(colored, [])
        self.assertEqual(bytes(vm.mem_read(records + 34, 4)), updated)
        coords = struct.unpack('<2I', struct.pack('<2f', 0, 58))
        self.call(vm, 'movie_scope_235_adjust', (widget, frame, 1))
        self.call(vm, 'movie_scope_235_line', (lines, 0, *coords), struct.pack('<2f', 640, 4))
        self.call(vm, 'movie_scope_235_finished')
        self.call(vm, 'movie_scope_235_adjust', (widget, frame, 0))
        self.assertEqual(colored, [(0, b'\0\0\0\xff'), (0, updated)])
        colored.clear()
        self.call(vm, 'movie_scope_235_adjust', (widget, frame, 1))
        vm.mem_write(lines + 0x1EC, b'\x01')
        self.call(vm, 'movie_scope_235_line', (lines, 0, *coords), struct.pack('<2f', 640, 4))
        self.assertEqual(colored, [])
        self.assertEqual(drawn[-1], (lines, 0, 0.0, 58.0, 640.0, 4.0))

    def test_unknown_libraries_stay_in_passthrough(self):
        import unicorn
        from unicorn import arm_const as arm

        vm = self.machine()
        bss = 0x10000 + self.symbols['__smod_bss']
        vm.mem_write(bss, bytes([1, 0, 0, 0]))

        def syscall(machine, _number, _data):
            self.assertEqual(machine.reg_read(arm.UC_ARM_REG_R7), 5)
            machine.reg_write(arm.UC_ARM_REG_R0, 0xFFFFFFFE)

        vm.hook_add(unicorn.UC_HOOK_INTR, syscall)
        self.call(vm, 'movie_scope_235_life', (3,))
        self.assertEqual(bytes(vm.mem_read(bss, 8)), bytes([2]) + bytes(7))
        # Unsupported builds must return without reading an unknown widget.
        vm.mem_write(0x310000, b'\xA5' * 128)
        self.call(vm, 'movie_scope_235_adjust', (0x90000000, 0x310000, 1))
        self.assertEqual(bytes(vm.mem_read(0x310000, 128)), b'\xA5' * 128)

    def test_saved_modes_and_invalid_configs_use_the_real_lifecycle(self):
        root = os.environ.get('A6400_SCOPE_FIRMWARE_ROOT')
        if not root:
            self.skipTest('Original firmware unavailable')
        import unicorn
        from unicorn import arm_const as arm

        libdir = Path(root) / '0700_part_image/dev/nflasha15_unpacked/lib'
        libraries = {f'/usr/lib/{name}': (libdir / name).read_bytes()
                     for name in ('libObj.so', 'viewUnified2.so')}
        for saved, expected in ((None, 2), (b'', 2), (b'MS23', 2), (b'BAD!\x01', 2),
                                (b'MS23\xff', 2), (b'MS23\x01extra', 2),
                                (b'MS23\x00', 0), (b'MS23\x01', 1), (b'MS23\x02', 2)):
            with self.subTest(saved=saved):
                vm = self.machine()
                opened, written = {}, {}
                fault = None
                config_writes = 0

                def syscall(machine, _number, _data):
                    nonlocal config_writes
                    number = machine.reg_read(arm.UC_ARM_REG_R7)
                    r = [machine.reg_read(getattr(arm, f'UC_ARM_REG_R{i}')) for i in range(3)]
                    result = 0
                    if number == 5:
                        path = bytes(machine.mem_read(r[0], 128)).split(b'\0')[0].decode()
                        data = saved if path.endswith('.cfg') else libraries.get(path)
                        if r[1] & 1:
                            result = 30 + len(opened)
                            opened[result] = [path, b'', 0]
                            written[path] = bytearray()
                        elif data is None:
                            result = -2
                        else:
                            result = 3 + len(opened)
                            opened[result] = [path, data, 0]
                    elif number == 19:
                        entry = opened[r[0]]
                        entry[2] = len(entry[1]) if r[2] == 2 else r[1]
                        result = entry[2]
                    elif number == 3:
                        entry = opened[r[0]]
                        chunk = entry[1][entry[2]:entry[2] + r[2]]
                        machine.mem_write(r[1], chunk)
                        entry[2] += len(chunk)
                        result = len(chunk)
                    elif number == 4:
                        path = opened[r[0]][0]
                        result = r[2]
                        if path.endswith('.new'):
                            config_writes += 1
                            if fault == 'full':
                                result = -28
                            elif fault == 'short':
                                result = -4 if config_writes == 1 else min(2, r[2])
                        if result > 0:
                            written[path].extend(machine.mem_read(r[1], result))
                    elif number == 38:
                        source, destination = (bytes(machine.mem_read(pointer, 64)).split(b'\0')[0].decode()
                                               for pointer in r[:2])
                        self.assertEqual(source, destination + '.new')
                        if fault == 'rename':
                            result = -5
                        else:
                            written[destination] = written.pop(source)
                    elif number != 6:
                        raise AssertionError(number)
                    machine.reg_write(arm.UC_ARM_REG_R0, result & 0xFFFFFFFF)

                vm.hook_add(unicorn.UC_HOOK_INTR, syscall)
                bss = 0x10000 + self.symbols['__smod_bss']
                self.call(vm, 'movie_scope_235_life', (3,))
                self.assertEqual(bytes(vm.mem_read(bss, 8)), bytes([expected, 0, 0, 0, 1, 0, 0, 0]))
                self.assertNotIn('/tmp/a6400-movie-scope.cfg', written)
                for mode in (0, 1, 2):
                    vm.mem_write(bss, bytes([mode]))
                    self.call(vm, 'movie_scope_235_life', (2,))
                    self.assertEqual(written['/tmp/a6400-movie-scope.cfg'], b'MS23' + bytes([mode]))
                vm.mem_write(bss, b'\x01')
                self.call(vm, 'movie_scope_235_life', (0,))
                self.assertEqual(written['/tmp/a6400-movie-scope.cfg'], b'MS23\x02')
                for fault in ('full', 'rename', 'short'):
                    config_writes = 0
                    vm.mem_write(bss, b'\x01')
                    self.call(vm, 'movie_scope_235_life', (2,))
                    failed = fault != 'short'
                    self.assertEqual(bytes(vm.mem_read(bss, 2)), bytes((1, failed)))
                    self.assertEqual(written['/tmp/a6400-movie-scope.cfg'], b'MS23\x02' if failed else b'MS23\x01')

    def test_native_hook_windows_and_update_trampoline_preserve_the_call(self):
        root = os.environ.get('A6400_SCOPE_FIRMWARE_ROOT')
        if not root:
            self.skipTest('Original firmware unavailable')
        import unicorn
        from unicorn import arm_const as arm

        libdir = Path(root) / '0700_part_image/dev/nflasha15_unpacked/lib'
        view = (libdir / 'viewUnified2.so').read_bytes()
        obj = (libdir / 'libObj.so').read_bytes()
        self.assertEqual(view[0x53A4B4:0x53A4C0].hex(), '2de9f04395b002af05460e46')
        self.assertEqual(view[0x53A648:0x53A654].hex(), '05f5445393f858002bf05cff')
        self.assertEqual(obj[0x41B1E4:0x41B1F0].hex(), 'f0b52ded028b83b000af0446')
        vm = self.machine()
        vm.mem_map(0x15B20000, 0x1000)
        reached = []

        def native(machine, address, _size, _data):
            if address != 0x15B204C0:
                return
            # Execute the actual trampoline prologue before replacing the
            # remainder of the stock update with its ABI-equivalent return.
            reached.append(address)
            sp = machine.reg_read(arm.UC_ARM_REG_SP)
            self.assertEqual(sp & 7, 0)
            self.assertEqual(machine.reg_read(arm.UC_ARM_REG_R5), 0x300000)
            self.assertEqual(machine.reg_read(arm.UC_ARM_REG_R6), 0x310000)
            saved = struct.unpack('<7I', machine.mem_read(sp + 0x54, 28))
            for index, value in zip(range(4, 10), saved):
                machine.reg_write(getattr(arm, f'UC_ARM_REG_R{index}'), value)
            machine.reg_write(arm.UC_ARM_REG_SP, sp + 0x54 + 28)
            machine.reg_write(arm.UC_ARM_REG_R0, 0x12345678)
            machine.reg_write(arm.UC_ARM_REG_PC, saved[-1])

        vm.hook_add(unicorn.UC_HOOK_CODE, native)
        self.call(vm, 'movie_scope_235_update', (0x300000, 0x310000))
        self.assertEqual(reached, [0x15B204C0])
        self.assertEqual(vm.reg_read(arm.UC_ARM_REG_R0), 0x12345678)

    def test_native_235_marker_uses_the_original_horizontal_bounds(self):
        root = os.environ.get('A6400_SCOPE_FIRMWARE_ROOT')
        if not root:
            self.skipTest('Original firmware unavailable')
        import unicorn
        from unicorn import arm_const as arm

        data = (Path(root) / '0700_part_image/dev/nflasha15_unpacked/lib/viewUnified2.so').read_bytes()
        # The original horizontal marker drawer publishes y=110 and y=366 for
        # a 480-high canvas retaining 260 lines. Its lower edge is y+4.
        self.assertEqual(data[0x565E60:0x565E6A].hex(), 'f0b52ded048b85b002af')
        vm = self.machine()
        # Use the original virtual addresses because literal data are PC relative.
        vm.mem_map(0x560000, 0x10000)
        vm.mem_write(0x565E60, data[0x565E60:0x565F54])
        vm.mem_map(0x150000, 0x6000)
        widget, table = 0x300000, 0x320000
        vm.mem_write(widget, struct.pack('<I', table))
        vm.mem_write(table + 0x24, struct.pack('<2I', 0x800101, 0x800105))
        native_lines = []

        def native(machine, address, _size, _data):
            if address in (0x800100, 0x800104):
                value = 640.0 if address == 0x800100 else 480.0
                machine.reg_write(arm.UC_ARM_REG_R0, struct.unpack('<I', struct.pack('<f', value))[0])
            elif address == 0x153A80:
                machine.mem_write(machine.reg_read(arm.UC_ARM_REG_R0), bytes(8))
            elif address == 0x565C00:
                machine.reg_write(arm.UC_ARM_REG_R0, 1)
            elif address == 0x155CC4:
                r = [machine.reg_read(getattr(arm, f'UC_ARM_REG_R{i}')) for i in range(4)]
                xy = struct.unpack('<2f', struct.pack('<2I', *r[2:]))
                wh = struct.unpack('<2f', machine.mem_read(machine.reg_read(arm.UC_ARM_REG_SP), 8))
                native_lines.append((r[1], *xy, *wh))
            else:
                return
            machine.reg_write(arm.UC_ARM_REG_PC, machine.reg_read(arm.UC_ARM_REG_LR))

        vm.hook_add(unicorn.UC_HOOK_CODE, native)
        # The rear LCD's logical pixels are displayed on a 16:9 panel.
        # Native 364-high LCD and 260-high EVF bounds therefore differ.
        for height, top, bottom in ((260.0, 110.0, 366.0), (364.0, 58.0, 418.0)):
            with self.subTest(height=height):
                native_lines.clear()
                vm.mem_write(widget + 0x1E4, struct.pack('<3f', 4.0, 640.0, height))
                vm.reg_write(arm.UC_ARM_REG_R0, widget)
                vm.reg_write(arm.UC_ARM_REG_SP, 0x21F000)
                vm.reg_write(arm.UC_ARM_REG_LR, 0x800001)
                vm.emu_start(0x565E61, 0x800000, count=10000)
                self.assertEqual(vm.reg_read(arm.UC_ARM_REG_PC), 0x800000)
                self.assertEqual(native_lines, [(0, 0.0, top, 640.0, 4.0),
                                                (1, 0.0, bottom, 640.0, 4.0)])

    def test_native_aspect_seven_selects_lcd_and_evf_dimensions(self):
        root = os.environ.get('A6400_SCOPE_FIRMWARE_ROOT')
        if not root:
            self.skipTest('Original firmware unavailable')
        import unicorn
        from unicorn import arm_const as arm

        data = (Path(root) / '0700_part_image/dev/nflasha15_unpacked/lib/viewUnified2.so').read_bytes()
        for panel_169, widget_169, expected_height in ((0, 0, 260.0), (1, 0, 260.0), (1, 1, 364.0)):
            with self.subTest(panel_169=panel_169, widget_169=widget_169):
                vm = self.machine()
                vm.mem_map(0x15B20000, 0x1000)
                vm.mem_write(0x15B2079E, data[0x53A79E:0x53AA90])
                vm.mem_map(0x15738000, 0x1000)
                vm.mem_map(0x15B4C000, 0x1000)
                vm.mem_write(0x303158, bytes([widget_169]))
                vm.mem_write(0x310045, b'\x07')
                bounds = []

                def native(machine, address, _size, _data):
                    if address == 0x157387EC:
                        machine.reg_write(arm.UC_ARM_REG_R0, panel_169)
                    elif address == 0x15B4C356:
                        self.assertEqual(machine.reg_read(arm.UC_ARM_REG_R0), 0x300DB8)
                        bits = [machine.reg_read(getattr(arm, f'UC_ARM_REG_R{i}')) for i in (1, 2)]
                        bounds.append(struct.unpack('<2f', struct.pack('<2I', *bits)))
                    elif address == 0x15B4C254:
                        self.assertEqual(machine.reg_read(arm.UC_ARM_REG_R1), 3)
                        machine.emu_stop()
                        return
                    else:
                        return
                    machine.reg_write(arm.UC_ARM_REG_PC, machine.reg_read(arm.UC_ARM_REG_LR))

                vm.hook_add(unicorn.UC_HOOK_CODE, native)
                vm.reg_write(arm.UC_ARM_REG_R5, 0x300000)
                vm.reg_write(arm.UC_ARM_REG_R7, 0x310000)
                vm.reg_write(arm.UC_ARM_REG_SP, 0x21F000)
                vm.emu_start(0x15B2079F, 0x800000, count=10000)
                self.assertEqual(bounds, [(640.0, expected_height)])


if __name__ == '__main__':
    unittest.main()
