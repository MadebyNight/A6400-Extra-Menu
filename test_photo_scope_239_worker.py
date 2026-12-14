import ctypes
import io
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib

from test_photo_scope_239_copy import Card, FLUSHED, HANDLE, OWNER, RAW_REPORT, REPORT, SOURCE, TARGET, WRITTEN, Word


ROOT = Path(__file__).resolve().parent
BASE = 0x10000
DATA = 0x200000
MAIN_SP = 0x308000
WORKER_SP = 0x408000
SCRATCH = 0x500000
PIXELS = 0x600000
MENU = 0x700000
STOP = 0x800000
STACK = 32 * 1024
CAPACITY = 60 * 1024
START_KIB = 1024 + 32 + 60 + 32
COPY_KIB = 1024 + 32
VIEW_KIB = 1024 + 32 + 64
MOVIE_MODE = 0x1573a2d0
LABEL = 0x157356d0
FIRST = 0x04cf7478
NEXT = 0x04cf7634
TIMERS = {0x05d18000 + offset: name for offset, name in (
    (0x83ff5e, 'now'), (0x8401f4, 'later'), (0x8427c2, 'add'), (0x84281c, 'remove'))}
PTHREAD = {0x0407f25c: 'init', 0x0407f2a8: 'detach', 0x0407f3d8: 'stack',
           0x0407e2f0: 'create', 0x0407f290: 'destroy'}
FS = {0x04cf8544: 'stat', 0x04cf8bac: 'free_space', 0x04cf9f84: 'open', 0x04cf6388: 'close',
      0x04cf6588: 'read', 0x04cf67b0: 'write', 0x04cf7328: 'flush', 0x04cf7e6c: 'mkdir', 0x04cf7c68: 'rename'}


class WorkerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which('zig') or not shutil.which('bash'):
            raise unittest.SkipTest('Diagnostic toolchain unavailable')
        import unicorn
        from unicorn import arm_const as arm
        from elftools.elf.elffile import ELFFile

        cls.unicorn, cls.arm = unicorn, arm
        with tempfile.TemporaryDirectory() as work:
            output = Path(work) / 'copy'
            environment = dict(os.environ, OUT_DIR=str(output), PYTHONDONTWRITEBYTECODE='1')
            subprocess.run(['bash', str(ROOT / 'v5-tab7/tools/build_tab7.sh'), '--photo-diagnostic', 'copy'],
                           cwd=work, env=environment, check=True, stdout=subprocess.PIPE)
            with (output / 'photo_scope_239.elf').open('rb') as stream:
                elf = ELFFile(stream)
                cls.code = elf.get_section_by_name('.text').data()
                cls.symbols = {entry.name: BASE + entry['st_value']
                               for entry in elf.get_section_by_name('.symtab').iter_symbols()}

    def setUp(self):
        unicorn, arm = self.unicorn, self.arm
        self.vm = machine = unicorn.Uc(unicorn.UC_ARCH_ARM, unicorn.UC_MODE_THUMB)
        self.bss = self.symbols['__smod_bss']
        self.assertEqual(self.bss, BASE + len(self.code))
        machine.mem_map(BASE, (len(self.code) + 4096 + 4095) & ~4095)
        machine.mem_write(BASE, self.code)
        machine.mem_map(DATA, 4096)
        for top in (MAIN_SP, WORKER_SP):
            machine.mem_map(top - STACK, STACK)
        machine.reg_write(arm.UC_ARM_REG_C1_C0_2, 0xf00000)
        machine.reg_write(arm.UC_ARM_REG_FPEXC, 0x40000000)
        machine.hook_add(unicorn.UC_HOOK_INTR, self.interrupt)
        for start, length in ((0x0407e000, 0x2000), (0x04cf6000, 0x4000), (MOVIE_MODE & ~4095, 4096)):
            machine.mem_map(start, length)
            machine.hook_add(unicorn.UC_HOOK_CODE, self.external, begin=start, end=start + length - 1)
        self.library_check = self.symbols['supported_library'] & ~1
        machine.hook_add(unicorn.UC_HOOK_CODE, self.external, begin=self.library_check, end=self.library_check)
        self.card = Card()
        self.free_kib = START_KIB
        self.failure = None
        self.descriptor = None
        self.log = []
        self.resources = []
        self.worker = None
        self.context = None
        self.sleeps = 0
        self.patterns = []
        self.labels = []
        self.first_status = 2
        self.movie_mode = 0

    def args(self, count):
        return tuple(self.vm.reg_read(self.arm.UC_ARM_REG_R0 + index) for index in range(count))

    def string(self, address):
        return bytes(self.vm.mem_read(address, 64)).split(b'\0', 1)[0]

    def words(self, address, count):
        return struct.unpack(f'<{count}I', self.vm.mem_read(address, count * 4))

    def interrupt(self, machine, number, data):
        self.assertEqual(number, 2)
        result = self.syscall(machine.reg_read(self.arm.UC_ARM_REG_R7), *self.args(3))
        machine.reg_write(self.arm.UC_ARM_REG_R0, result & 0xffffffff)

    def syscall(self, number, first, second, third):
        if number == 5:
            self.assertIsNone(self.descriptor)
            path = self.string(first)
            if path == b'/proc/meminfo':
                self.assertEqual(second, 0)
                self.meminfo = f'MemTotal: 112544 kB\nMemFree: {self.free_kib} kB\nCached: 9000 kB\n'.encode()
                self.descriptor = 10
            else:
                self.assertEqual((path, second), (b'/tmp_bt/mods/photo_scope_239.log', 0x441))
                self.descriptor = 11
            return self.descriptor
        if number == 3:
            self.assertEqual((first, self.descriptor), (10, 10))
            chunk, self.meminfo = self.meminfo[:third], self.meminfo[third:]
            if chunk:
                self.vm.mem_write(second, chunk)
            return len(chunk)
        if number == 4:
            self.assertEqual((first, self.descriptor), (11, 11))
            self.log.append(bytes(self.vm.mem_read(second, third)))
            return third
        if number == 6:
            self.assertEqual(first, self.descriptor)
            self.descriptor = None
        elif number == 39:
            self.assertEqual(self.string(first), b'/tmp_bt/mods')
        elif number == 192:
            if second == STACK:
                self.assertEqual(self.args(6), (0, STACK, 3, 0x8022, 0xffffffff, 0))
                if self.failure == 'pixels':
                    return -12
                self.resources.append('pixels')
                self.vm.mem_map(PIXELS, STACK)
                return PIXELS
            self.assertEqual(self.args(6), (0, CAPACITY, 3, 0x8022, 0xffffffff, 0))
            self.resources.append('mmap')
            if self.failure == 'mmap':
                return -12
            self.vm.mem_map(SCRATCH, CAPACITY)
            self.vm.mem_write(SCRATCH, b'\xa5' * CAPACITY)
            return SCRATCH
        elif number == 91:
            self.assertIn((first, second), ((SCRATCH, CAPACITY), (PIXELS, STACK)))
            self.resources.append('munmap' if first == SCRATCH else 'release-pixels')
            self.vm.mem_unmap(first, second)
        elif number == 224:
            return 73
        elif number == 156:
            self.assertEqual((first, second, *self.words(third, 1)), (0, 0, 0))
        elif number == 97:
            self.assertEqual((first, second, third), (0, 0, 10))
            if self.failure == 'priority':
                return -1
        elif number == 162:
            self.assertEqual(self.words(first, 2), (0, 50000000))
            self.sleeps += 1
            if self.sleeps >= self.pause_at:
                self.vm.emu_stop()
        elif number == 263:
            self.assertEqual(first, 1)
            self.vm.mem_write(second, struct.pack('<2I', self.sleeps // 20, self.sleeps % 20 * 50000000))
        else:
            self.fail(f'Unexpected ARM syscall {number}')
        return 0

    def external(self, machine, address, size, data):
        if address == self.library_check:
            result = 1
        elif address == MOVIE_MODE:
            result = self.movie_mode
        elif address == LABEL:
            self.labels.append(self.string(self.args(2)[1]))
            result = 0
        elif address in TIMERS:
            result = 19 if TIMERS[address] == 'add' else 0
        elif address == FIRST:
            pattern, mode, record = self.args(3)
            self.assertEqual((mode, record), (128, SCRATCH))
            self.patterns.append(self.string(pattern))
            result = self.first_status
            if not result:
                entries = {self.card.root + b'\\*': (self.card.folder[-8:], 0x10),
                           self.card.folder + b'\\*': (self.card.name, 0x20)}
                name, attributes = entries[self.patterns[-1]]
                machine.mem_write(record, struct.pack('<I4xQ', record + 1186, len(self.card.files[self.card.target])))
                machine.mem_write(record + 38, bytes([attributes]))
                machine.mem_write(record + 1186, name + b'\0')
        elif address == NEXT:
            self.assertEqual(self.args(1), (SCRATCH,))
            result = 2
        elif address in PTHREAD:
            result = self.pthread(PTHREAD[address], *self.args(4))
        else:
            self.assertIn(address, FS)
            result = self.filesystem(FS[address], *self.args(3))
        machine.reg_write(self.arm.UC_ARM_REG_R0, result & 0xffffffff)
        machine.reg_write(self.arm.UC_ARM_REG_PC, machine.reg_read(self.arm.UC_ARM_REG_LR))

    def pthread(self, operation, first, second, entry, argument):
        self.resources.append(operation)
        if operation == 'init':
            self.attributes = first
        elif operation == 'create':
            self.assertEqual((second, entry, argument), (self.attributes, self.symbols['scope_worker'], SCRATCH))
            self.assertEqual(self.vm.mem_read(SCRATCH, CAPACITY)[::4096], bytes(CAPACITY // 4096))
            if self.failure == 'create':
                return 11
            self.vm.mem_write(first, struct.pack('<I', 1))
            self.worker = entry, argument
        else:
            self.assertEqual(first, self.attributes)
            if operation != 'destroy':
                self.assertEqual(second, 1 if operation == 'detach' else STACK)
        return 0

    def filesystem(self, operation, first, second, third):
        function = getattr(self.card, operation)
        if operation in ('stat', 'free_space', 'open'):
            fields = (Word * (1 if operation == 'open' else 16))()
            path = first if operation == 'free_space' else self.string(first)
            status = function(path, fields, third) if operation == 'open' else function(path, fields)
            self.vm.mem_write(second, bytes(fields))
            return status
        if operation == 'mkdir':
            return function(self.string(first))
        if operation == 'rename':
            return function(self.string(first), self.string(second))
        if operation in ('flush', 'close'):
            return function(first)
        self.assertLessEqual(third, 8192)
        if operation == 'write':
            return function(first, bytes(self.vm.mem_read(second, third)), third)
        buffer = ctypes.create_string_buffer(third)
        count = function(first, buffer, third)
        if count > 0:
            self.vm.mem_write(second, buffer.raw[:count])
        return count

    def enter(self, stack, *arguments):
        for index, value in enumerate(arguments):
            self.vm.reg_write(self.arm.UC_ARM_REG_R0 + index, value)
        self.vm.reg_write(self.arm.UC_ARM_REG_SP, stack)
        self.vm.reg_write(self.arm.UC_ARM_REG_LR, STOP | 1)

    def call(self, name, *arguments):
        self.enter(MAIN_SP, *arguments)
        self.vm.emu_start(self.symbols[name], STOP, count=100000)
        self.assertEqual(self.vm.reg_read(self.arm.UC_ARM_REG_PC), STOP, name)
        self.assertEqual(self.vm.reg_read(self.arm.UC_ARM_REG_SP), MAIN_SP)
        self.assertIsNone(self.descriptor)
        return self.args(1)[0]

    def run_worker(self, sleeps=1):
        self.pause_at = self.sleeps + sleeps
        if self.context is None:
            entry, argument = self.worker
            self.enter(WORKER_SP, argument)
        else:
            self.vm.context_restore(self.context)
            entry = self.vm.reg_read(self.arm.UC_ARM_REG_PC) | 1
        self.vm.emu_start(entry, STOP, timeout=60000000)
        self.assertIsNone(self.descriptor)
        self.assertEqual(self.sleeps, self.pause_at)
        if sleeps:
            self.assertNotEqual(self.vm.reg_read(self.arm.UC_ARM_REG_PC), STOP)
            self.context = self.vm.context_save()
        else:
            self.assertEqual(self.vm.reg_read(self.arm.UC_ARM_REG_PC), STOP)
            self.assertEqual(self.vm.reg_read(self.arm.UC_ARM_REG_SP), WORKER_SP)
            self.assertEqual(self.args(1), (0,))
            self.assertEqual(self.resources.count('munmap'), 1)
            self.assert_gate(0, 0)

    def assert_gate(self, active, running, phase=0, pending=0):
        self.assertEqual(self.words(self.bss + 2560 + 4, 5), (0, phase, active, running, pending))

    def assert_result(self, status, saved=0):
        completed, errors, current = self.words(self.bss + 8, 3)
        self.assertEqual((completed, errors, current & 255), (saved, 0, status))

    def enable(self, available=True):
        self.assertEqual(self.call('photo_scope_239_on', 1), 0)
        self.assertEqual(self.words(self.bss, 1), (1,))
        self.assertEqual(self.words(self.bss + 1024, 1), (1,))
        self.assertEqual(self.log[-2:], [b'diag-copy\n', b'enabled\n'])
        self.assertEqual(self.worker is not None, available)
        self.assert_gate(int(available), int(available))
        self.assert_result(0 if available else 1)
        if not available:
            self.assertIn(b'worker-unavailable\n', self.log)
            self.assertFalse(self.card.events)

    def capture(self, reported=REPORT):
        path, report, handle, written, flushed = (DATA + offset for offset in (0, 64, 128, 192, 320))
        self.vm.mem_write(path, self.card.source + b'\0')
        self.vm.mem_write(report, reported + b'\0')
        self.vm.mem_write(handle, struct.pack('<I', HANDLE))
        response = list(WRITTEN)
        response[8] = report
        self.vm.mem_write(written, struct.pack('<18I', *response))
        self.vm.mem_write(flushed, struct.pack('<5I', *FLUSHED))
        self.call('scope_note_start', 1)
        self.call('scope_note_open', 0, path, handle, 7)
        self.call('scope_note_close', 0, HANDLE)
        self.call('scope_note_record', response[2], 0)
        self.call('scope_note_write', OWNER, written)
        self.assert_gate(1, 1, phase=4)
        self.call('scope_note_flush', OWNER, flushed)
        self.assert_gate(1, 1, phase=5, pending=1)

    def shutdown(self, waiting=False):
        self.assertEqual(self.call('photo_scope_239_off', 0), 0)
        self.assertEqual(self.words(self.bss, 1), (0,))
        self.assertEqual(self.words(self.bss + 1024, 1), (0,))
        self.assert_gate(0, 1)
        self.assertNotIn('munmap', self.resources)
        if waiting:
            self.run_worker()
            self.assertNotIn('munmap', self.resources)
        self.run_worker(sleeps=0)
        self.assertFalse(self.card.handles)
        self.assertEqual(self.resources.count('pixels'), self.resources.count('release-pixels'))

    def prepare_album(self, drive=b'A', save=True):
        self.viewer = self.bss + 2688
        self.vm.mem_map(MENU, 4096)
        self.vm.mem_write(MENU + 0x1f0, struct.pack('<I', 7))
        self.vm.mem_map(0x07086000, 4096)
        self.vm.mem_write(0x0708644c, struct.pack('<2I', 0x07086450, DATA + 512))
        for page in {address & ~4095 for address in (*TIMERS, LABEL)}:
            self.vm.mem_map(page, 4096)
            self.vm.hook_add(self.unicorn.UC_HOOK_CODE, self.external, begin=page, end=page + 4095)
        self.card = Card(drive + SOURCE[1:], drive + TARGET[1:])
        self.enable()
        if save:
            from test_photo_scope_239_picture import with_thumbnail
            from test_photo_scope_239_stream import frame

            self.card.files[self.card.source] = with_thumbnail(frame(3376), 3376)
            self.capture()
            self.run_worker()
            self.assert_result(5, saved=1)
            self.assertIn(self.card.target, self.card.files)
            self.card.events.clear()

    def request_album(self, label=b'Reading...', language=2):
        self.vm.mem_write(DATA + 400, struct.pack('<3I', MENU, language, 1))
        self.assertEqual(self.call('photo_scope_239_on', DATA + 400), 1)
        self.assertEqual(self.labels[-1], label)

    def read_album(self, error=0, message=None):
        self.request_album()
        self.run_worker()
        fields = self.words(self.viewer, 10)
        self.assertEqual((fields[0], fields[9]), (4 if error else 3, error))
        self.assertFalse(self.card.handles)
        if message:
            self.call('scope_view_poll', 19, 0, self.viewer)
            self.assertEqual(self.labels[-1], message)
        self.call('scope_menu_close', MENU)
        self.assertEqual(self.words(self.viewer, 1), (0,))
        self.assertEqual(self.resources.count('pixels'), self.resources.count('release-pixels'))

    def test_recent_b_copy_bypasses_enumeration_and_reads_once(self):
        self.prepare_album(b'B')
        self.first_status = 0x80000086
        self.free_kib = VIEW_KIB
        target = self.card.target
        saved = self.card.files[target]
        self.read_album()
        self.assertFalse(self.patterns)
        self.assertEqual(self.card.read_bytes[target], len(saved))
        self.assertEqual({name for operation, name in self.card.events}, {target})
        self.assertEqual({operation for operation, name in self.card.events}, {'stat', 'open', 'read', 'close'})
        self.assertIn(f'{zlib.crc32(saved):08x}\n'.encode(), self.log[self.log.index(b'view-crc\n') + 1:])
        self.assertEqual(self.resources.count('pixels'), 1)
        self.shutdown()

    def test_recent_mismatch_cannot_fall_back_to_other_copies(self):
        self.prepare_album()
        saved = self.card.files[TARGET]
        self.card.files[TARGET] = saved[:-1]
        self.read_album(16, b'Check copy')
        self.assertNotIn('pixels', self.resources)
        changed = bytearray(saved)
        changed[changed.index(b'ILCE-6400')] = ord('X')
        self.card.files[TARGET] = bytes(changed)
        self.read_album(16, b'Check copy')
        self.assertEqual(self.card.read_bytes[TARGET], len(saved))
        self.assertNotIn(b'view-crc\n', self.log)
        self.card.files[TARGET] = saved
        self.card.inject('open', TARGET, occurrence=2)
        self.read_album(4, b'Unavailable')
        self.assertFalse(self.card.pending)
        self.assertFalse(self.patterns)
        self.shutdown()

    def test_interrupted_read_closes_file_and_releases_pixels(self):
        self.prepare_album()
        self.card.inject('read', TARGET, effect=0, occurrence=2)
        self.read_album(5, b'Unavailable')
        self.assertFalse(self.card.pending)
        self.assertNotIn(b'view-crc\n', self.log)
        self.assertFalse(self.patterns)
        self.assertEqual(self.card.events[-1], ('close', TARGET))
        self.shutdown()

    def test_recent_low_memory_and_allocation_failure_are_not_empty(self):
        self.prepare_album()
        self.free_kib = VIEW_KIB - 1
        self.read_album(3, b'Low memory')
        self.free_kib = VIEW_KIB
        self.failure = 'pixels'
        self.read_album(3, b'Low memory')
        self.assertNotIn('pixels', self.resources)
        self.assertFalse(self.patterns)
        self.assertNotIn(('open', TARGET), self.card.events)
        self.shutdown()

    def test_unmount_discards_recent_without_reading_old_drive(self):
        self.prepare_album(b'B')
        self.call('scope_note_unmount')
        self.read_album(1, b'No copies')
        self.assertEqual(self.patterns, [b'A:\\SCOPE239\\*'])
        self.assertFalse(self.card.events)
        self.shutdown()

    def test_unmount_before_worker_cancels_pending_view_without_io(self):
        self.prepare_album()
        self.request_album()
        self.call('scope_note_unmount')
        self.run_worker()
        fields = self.words(self.viewer, 10)
        self.assertEqual((fields[0], fields[9]), (4, 17))
        self.call('scope_view_poll', 19, 0, self.viewer)
        self.assertFalse(self.patterns or self.card.events)
        self.assertNotIn('pixels', self.resources)
        self.assertIn(b'view-closed\n', self.log)
        self.shutdown()

    def test_unmount_before_display_releases_decoded_pixels(self):
        self.prepare_album()
        self.request_album()
        self.run_worker()
        self.assertEqual(self.words(self.viewer, 1), (3,))
        self.assertIn(b'view-crc\n', self.log)
        self.call('scope_note_unmount')
        self.call('scope_view_poll', 19, 0, self.viewer)
        self.assertEqual(self.words(self.viewer, 1), (0,))
        self.assertNotIn(b'view-shown\n', self.log)
        self.assertEqual(self.resources.count('release-pixels'), 1)
        self.assertIn(b'view-closed\n', self.log)
        self.shutdown()

    def test_new_capture_discards_recent_even_before_commit(self):
        self.prepare_album()
        self.call('scope_note_start', 2)
        self.first_status = 0x80000086
        self.read_album(15, b'Scan failed')
        self.assertEqual(self.patterns, [b'A:\\SCOPE239\\*'])
        self.assertFalse(self.card.events)
        self.shutdown()

    def test_disable_reenable_invalidates_even_when_worker_is_reused(self):
        self.prepare_album()
        self.call('photo_scope_239_off', 0)
        self.assertEqual(self.call('photo_scope_239_on', 1), 0)
        self.read_album(1, b'No copies')
        self.assertEqual(self.resources.count('create'), 1)
        self.assertFalse(self.card.events)
        self.shutdown()

    def test_reenabled_history_enumerates_saved_volume_until_unmount_even_while_off(self):
        self.prepare_album(b'B')
        self.call('photo_scope_239_off', 0)
        self.assertEqual(self.call('photo_scope_239_on', 1), 0)
        self.first_status = 0
        self.read_album()
        self.assertNotIn(b'view-recent\n', self.log)
        self.assertEqual(self.patterns, [self.card.root + b'\\*', self.card.folder + b'\\*'])
        self.assertEqual(self.card.read_bytes[self.card.target], len(self.card.files[self.card.target]))
        self.call('photo_scope_239_off', 0)
        self.call('scope_note_unmount')
        self.assertEqual(self.call('photo_scope_239_on', 1), 0)
        self.first_status = 2
        self.read_album(1, b'No copies')
        self.assertEqual(self.patterns[-1], b'A:\\SCOPE239\\*')
        self.shutdown()

    def test_slow_paired_save_then_fresh_read_deadline_without_old_album_scan(self):
        from test_photo_scope_239_picture import with_thumbnail
        from test_photo_scope_239_stream import frame

        self.prepare_album(save=False)
        self.card = Card(paired=True)
        self.card.files[SOURCE] = with_thumbnail(frame(3376), 3376)
        original = dict(self.card.files)
        self.capture(RAW_REPORT)
        self.assert_result(3)
        self.request_album('副本另存中'.encode(), language=1)
        for tick in range(220):
            self.call('scope_view_poll', 19, 0, self.viewer)
        self.assertEqual(self.labels, ['副本另存中'.encode()])
        self.assertFalse(self.patterns or self.card.events)
        self.assertNotIn('pixels', self.resources)
        self.run_worker()
        self.assert_result(5, saved=1)
        self.assertEqual({name: self.card.files[name] for name in original}, original)
        self.assertGreater(self.card.read_bytes[self.card.raw], 0)
        self.call('scope_view_poll', 19, 0, self.viewer)
        self.assertEqual(self.labels[-1], '读取中'.encode())
        self.assertEqual(self.words(self.viewer, 7)[6], 0)
        self.run_worker()
        self.assertEqual(self.words(self.viewer, 1), (3,))
        self.assertIn(b'view-recent\n', self.log)
        self.assertFalse(self.patterns)
        self.shutdown()

    def test_wait_failure_does_not_show_history_and_manual_retry_is_allowed(self):
        self.prepare_album(save=False)
        self.card.inject('stat', SOURCE)
        self.capture()
        self.request_album(b'Saving copy')
        self.run_worker()
        self.call('scope_view_poll', 19, 0, self.viewer)
        self.assertEqual(self.labels[-1], b'Not saved')
        self.assertFalse(self.patterns)
        self.read_album(1, b'No copies')
        self.shutdown()

    def test_busy_wait_has_deadline_and_does_not_cancel_worker(self):
        self.prepare_album(save=False)
        self.capture()
        self.request_album(b'Saving copy')
        for tick in range(600):
            self.call('scope_view_poll', 19, 0, self.viewer)
        self.assertEqual(self.labels, [b'Saving copy', b'Timeout'])
        self.assertEqual(self.words(self.viewer, 1), (0,))
        self.assert_gate(1, 1, phase=5, pending=1)
        self.request_album(b'Saving copy')
        self.call('scope_menu_close', MENU)
        self.free_kib = COPY_KIB - 1
        self.run_worker(41)
        self.assert_result(2)
        self.assertFalse(self.patterns or self.card.events)
        self.shutdown()

    def test_movie_mode_cancels_wait_and_stale_save_status_before_io(self):
        self.prepare_album(save=False)
        self.capture()
        self.request_album(b'Saving copy')
        self.movie_mode = 1
        self.run_worker()
        self.call('scope_view_poll', 19, 0, self.viewer)
        self.assert_result(4)
        self.assertIn(b'view-closed\n', self.log)
        self.movie_mode = 0
        self.read_album(1, b'No copies')
        self.assertFalse(self.card.events)
        self.shutdown()

    def test_movie_mode_closes_view_without_marking_a_completed_copy_unsaved(self):
        self.prepare_album()
        self.request_album()
        self.movie_mode = 1
        self.call('scope_view_poll', 19, 0, self.viewer)
        self.assert_result(5, saved=1)
        self.assertIn(b'view-closed\n', self.log)
        self.assertFalse(self.patterns or self.card.events)
        self.shutdown()

    def test_next_single_during_pressure_supersedes_waiter_without_stale_io(self):
        from test_photo_scope_239_picture import with_thumbnail
        from test_photo_scope_239_stream import frame

        self.prepare_album(save=False)
        self.capture()
        self.free_kib = COPY_KIB - 1
        self.run_worker()
        self.request_album(b'Saving copy')
        later = Card(SOURCE.replace(b'01.JPG', b'02.JPG'), TARGET.replace(b'01.JPG', b'02.JPG'), paired=True)
        later.files[later.source] = with_thumbnail(frame(4000), 4000)
        later.files.update(self.card.files)
        self.card = later
        originals = dict(later.files)
        self.capture(RAW_REPORT.replace(b'01.ARW', b'02.ARW'))
        self.call('scope_view_poll', 19, 0, self.viewer)
        self.assertIn(b'view-closed\n', self.log)
        self.free_kib = START_KIB
        self.run_worker(2)
        self.assert_result(5, saved=1)
        self.assertEqual({name: later.files[name] for name in originals}, originals)
        self.assertNotIn(TARGET, later.files)
        self.assertIn(later.target, later.files)
        self.assertNotIn(SOURCE, [name for operation, name in later.events])
        self.read_album()
        self.assertFalse(self.patterns)
        self.shutdown()

    def test_failed_copy_does_not_publish_a_recent_path(self):
        self.prepare_album(save=False)
        self.card.inject('stat', SOURCE)
        self.capture()
        self.run_worker()
        self.assertIn(b'copy-failed\n', self.log)
        self.card.events.clear()
        self.read_album(1, b'No copies')
        self.assertFalse(self.card.events)
        self.shutdown()

    def test_rename_without_final_size_check_never_publishes(self):
        from test_photo_scope_239_picture import with_thumbnail
        from test_photo_scope_239_stream import frame

        self.prepare_album(save=False)
        self.card.files[SOURCE] = with_thumbnail(frame(3376), 3376)
        self.card.inject('stat', TARGET, occurrence=3)
        self.capture()
        self.run_worker()
        self.assertIn(TARGET, self.card.files)
        self.assertFalse(self.card.pending)
        self.assertEqual(self.words(self.bss + 16, 1)[0] & 255, 6)
        self.card.events.clear()
        self.read_album(1, b'No copies')
        self.assertFalse(self.card.events)
        self.shutdown()

    def test_on_low_memory_keeps_guides_without_allocation(self):
        self.free_kib = START_KIB - 1
        self.enable(available=False)
        self.assertIn(b'memory-low\n', self.log)
        self.assertEqual(self.resources, [])

    def test_on_mmap_failure_does_not_start_thread(self):
        self.failure = 'mmap'
        self.enable(available=False)
        self.assertEqual(self.resources, ['mmap'])

    def test_on_create_failure_releases_workspace(self):
        self.failure = 'create'
        self.enable(available=False)
        self.assertEqual(self.resources, ['mmap', 'init', 'detach', 'stack', 'create', 'destroy', 'munmap'])

    def test_priority_failure_stops_worker(self):
        self.enable()
        self.failure = 'priority'
        self.run_worker(sleeps=0)
        self.assert_result(1)
        self.assertIn(b'worker-scheduler\n', self.log)
        self.assertFalse(self.card.events)

    def test_persistent_pressure_drops_job_without_card_io_or_late_retry(self):
        self.enable()
        self.capture()
        self.free_kib = COPY_KIB - 1
        self.run_worker(40)
        self.assert_gate(1, 1)
        self.assertNotIn(b'memory-low\n', self.log)
        self.run_worker()
        self.assert_result(2)
        self.assertIn(b'memory-low\n', self.log)
        self.free_kib = COPY_KIB
        self.run_worker()
        self.shutdown()
        self.assertFalse(self.card.events)

    def test_unmount_while_waiting_cancels_copy(self):
        self.enable()
        self.capture()
        self.free_kib = COPY_KIB - 1
        self.run_worker()
        self.call('scope_note_unmount')
        self.free_kib = COPY_KIB
        self.run_worker()
        self.assert_result(0)
        self.shutdown()
        self.assertFalse(self.card.events)

    def test_off_during_pressure_cancels_before_releasing_workspace(self):
        self.enable()
        self.capture()
        self.free_kib = COPY_KIB - 1
        self.run_worker()
        self.free_kib = COPY_KIB
        self.shutdown(waiting=True)
        self.assertFalse(self.card.events)

    def test_recovery_copies_once_and_off_releases_workspace(self):
        from PIL import Image
        from test_photo_scope_239_picture import with_thumbnail
        from test_photo_scope_239_stream import frame

        original = with_thumbnail(frame(3376), 3376)
        self.card.files[SOURCE] = original
        self.enable()
        self.capture()
        self.free_kib = COPY_KIB - 1
        self.run_worker(3)
        self.assertFalse(self.card.events)
        self.free_kib = COPY_KIB
        self.run_worker()
        self.assert_gate(1, 1)
        self.assert_result(5, saved=1)
        self.assertEqual(self.log.count(b'copy-saved\n'), 1)
        self.assertFalse(self.card.handles)
        self.assertEqual(set(self.card.files), {SOURCE, TARGET})
        self.assertEqual(self.card.files[SOURCE], original)
        with Image.open(io.BytesIO(self.card.files[TARGET])) as image:
            self.assertEqual(image.size, (6000, 2512))
            image.load()
        events = list(self.card.events)
        self.run_worker()
        self.shutdown()
        self.assertEqual(self.card.events, events)


if __name__ == '__main__':
    unittest.main()
