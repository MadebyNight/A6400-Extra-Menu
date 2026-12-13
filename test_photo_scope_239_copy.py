from collections import Counter
import ctypes
from itertools import groupby
import os
from pathlib import Path
import shutil
import subprocess
import unittest
import zlib

from test_photo_scope_239_raw import SIZE as RAW_SIZE, header


ROOT = Path(__file__).resolve().parent
BLOCK = 8192
SOURCE = b'A:\\DCIM\\100MSDCF\\DSC00001.JPG'
REPORT = b'ms:/DCIM/100MSDCF/DSC00001.JPG'
RAW_REPORT = b'ms:/DCIM/100MSDCF/DSC00001.ARW'
TARGET = b'A:\\SCOPE239\\100MSDCF\\DSC00001.JPG'
PAYLOAD = bytes(range(251)) * 72 + b'\xff\xd9'
PREFIX = b'original metadata'
JPEG = PREFIX + PAYLOAD
RAW_HEADER = bytes(header())
ABSENT = 0x80000051
ERROR = 0x80000001
OWNER = 314
HANDLE = 42
Word = ctypes.c_uint32
Words = ctypes.POINTER(Word)
PathBytes = ctypes.c_char_p
WRITTEN = (Word * 18)(*([0] * 17 + [1]))
FLUSHED = (Word * 5)(0, 1, 0, 0, 1)


class HostFs(ctypes.Structure):
    _fields_ = [
        ('stat', ctypes.CFUNCTYPE(Word, PathBytes, Words)),
        ('free_space', ctypes.CFUNCTYPE(Word, Word, Words)),
        ('mkdir', ctypes.CFUNCTYPE(Word, PathBytes)),
        ('open', ctypes.CFUNCTYPE(Word, PathBytes, Words, Word)),
        ('read', ctypes.CFUNCTYPE(ctypes.c_int, Word, ctypes.c_void_p, Word)),
        ('write', ctypes.CFUNCTYPE(ctypes.c_int, Word, ctypes.c_void_p, Word)),
        ('flush', ctypes.CFUNCTYPE(Word, Word)),
        ('close', ctypes.CFUNCTYPE(Word, Word)),
        ('rename', ctypes.CFUNCTYPE(Word, PathBytes, PathBytes)),
    ]


class Card:
    def __init__(self, source=SOURCE, target=TARGET, paired=False):
        self.source, self.target = source, target
        self.raw = source[:-3] + b'ARW'
        self.folder, self.name = target.rsplit(b'\\', 1)
        self.root = self.folder.rsplit(b'\\', 1)[0]
        self.slots = [target[:-3] + f'TM{index}'.encode() for index in range(8)]
        self.directories = set()
        self.files = {source: JPEG}
        self.sizes = {}
        self.stamps = {}
        if paired:
            self.files[self.raw] = RAW_HEADER
            self.sizes[self.raw] = RAW_SIZE
        self.space = [1 << 20, 1 << 19, 0, 512, 8]
        self.limit = BLOCK
        self.handles = {}
        self.read_bytes = Counter()
        self.events = []
        self.counts = Counter()
        self.pending = {}
        self.injected_at = None
        self.errors = []

    def callbacks(self):
        def checked(function):
            def invoke(*args):
                try:
                    return function(*args)
                except Exception as error:
                    self.errors.append(error)
                    return -1
            return invoke
        return HostFs(*(signature(checked(getattr(self, name))) for name, signature in HostFs._fields_))

    def inject(self, operation, path, effect=ERROR, occurrence=1):
        self.pending[operation, path, occurrence] = effect

    def event(self, operation, path):
        key = operation, path
        self.events.append(key)
        self.counts[key] += 1
        effect = self.pending.pop((operation, path, self.counts[key]), None)
        if effect is not None:
            self.injected_at = len(self.events)
        return effect() if callable(effect) else effect

    def stat(self, path, fields):
        if self.event('stat', path):
            return ERROR
        ctypes.memset(fields, 0, 16 * ctypes.sizeof(Word))
        if path in self.directories:
            ctypes.cast(fields, ctypes.POINTER(ctypes.c_uint8))[30] = 0x10
        elif path in self.files:
            size = self.sizes.get(path, len(self.files[path]))
            fields[0], fields[1] = size & 0xffffffff, size >> 32
            fields[2] = self.stamps.get(path, 0)
        else:
            return ABSENT
        return 0

    def free_space(self, drive, fields):
        if drive != self.source[0]:
            raise AssertionError(('drive', drive))
        if self.event('free', self.source[:1]):
            return ERROR
        for index, value in enumerate(self.space):
            fields[index] = value
        return 0

    def mkdir(self, path):
        if path != self.root and (path != self.folder or self.root not in self.directories):
            raise AssertionError(('mkdir', path))
        if self.event('mkdir', path) or path in self.files or path in self.directories:
            return ERROR
        self.directories.add(path)
        return 0

    def open(self, path, handle, mode):
        if mode == 1:
            if self.event('open', path) or path not in self.files:
                return ERROR
        elif mode == 6 and path in self.slots and self.folder in self.directories:
            if self.event('create', path):
                return ERROR
            self.files.setdefault(path, b'')
        else:
            raise AssertionError(('open', path, mode))
        handle[0] = 100 + len(self.events)
        self.handles[handle[0]] = path, mode, 0
        return 0

    def read(self, handle, destination, length):
        path, mode, position = self.handles[handle]
        if mode != 1 or not 0 < length <= BLOCK:
            raise AssertionError(('read', path, mode, length))
        reply = self.event('read', path)
        if reply is not None:
            return reply
        data = self.files[path][position:position + min(length, self.limit)]
        ctypes.memmove(destination, data, len(data))
        self.handles[handle] = path, mode, position + len(data)
        self.read_bytes[path] += len(data)
        return len(data)

    def write(self, handle, source, length):
        path, mode, _position = self.handles[handle]
        if mode != 6 or not 0 < length <= BLOCK:
            raise AssertionError(('write', path, mode, length))
        reply = self.event('write', path)
        count = length if reply is None else reply
        self.files[path] += ctypes.string_at(source, min(length, max(count, 0)))
        return count

    def flush(self, handle):
        path, mode, _position = self.handles[handle]
        if mode != 6:
            raise AssertionError(('flush', path))
        return self.event('flush', path) or 0

    def close(self, handle):
        path, _mode, _position = self.handles.pop(handle)
        return self.event('close', path) or 0

    def rename(self, path, name):
        if path not in self.slots or name != self.name or self.target in self.files or self.handles:
            raise AssertionError(('rename', path, name, self.handles))
        if self.event('rename', path):
            return ERROR
        self.files[self.target] = self.files.pop(path)
        return 0


def load_host():
    with os.fdopen(os.memfd_create('copy.o'), 'wb') as obj, os.fdopen(os.memfd_create('copy.so'), 'wb') as lib:
        source, output = (f'/proc/self/fd/{handle.fileno()}' for handle in (obj, lib))
        subprocess.run(['cc', '-pipe', '-std=c11', '-Os', '-Wall', '-Wextra', '-Werror', '-ffreestanding',
                        '-fno-builtin', '-fPIC', '-I', str(ROOT / 'v5-tab7/mods'), '-c',
                        str(ROOT / 'host-tests/photo_scope_239_copy.c'), '-o', source],
                       pass_fds=(obj.fileno(),), check=True)
        subprocess.run(['ld', '-shared', '-z', 'defs', source, '-o', output],
                       pass_fds=(obj.fileno(), lib.fileno()), check=True)
        host = ctypes.CDLL(f'/dev/fd/{lib.fileno()}')
    for name, result, *arguments in [
        ('reset', None), ('switch', None, Word), ('unmount', None), ('record', None), ('begin', None, Word),
        ('opened', None, ctypes.c_int, PathBytes, Words, Word), ('closed', None, ctypes.c_int, Word),
        ('recorded', None, Word, Word), ('written', None, Word, Words, PathBytes),
        ('flushed', None, Word, Words), ('take', PathBytes),
        ('copy', ctypes.c_int, ctypes.POINTER(HostFs), Word, Words, Words),
    ]:
        function = getattr(host, 'host_' + name)
        function.argtypes, function.restype = arguments, result
        setattr(host, name, function)
    return host


@unittest.skipUnless(hasattr(os, 'memfd_create') and shutil.which('cc') and shutil.which('ld'),
                     'Linux host C toolchain unavailable')
class CopyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.host = load_host()

    def setUp(self):
        self.activate()

    def activate(self):
        self.host.reset()
        self.host.switch(1)

    def capture(self, path=SOURCE, report=REPORT, count=1, mode=7, handle=HANDLE, opened=0, closed=0,
                closing=HANDLE, owner=OWNER, written=WRITTEN, flushing=OWNER, flushed=FLUSHED):
        self.host.begin(count)
        self.host.opened(opened, path, None if handle is None else Word(handle), mode)
        self.host.closed(closed, closing)
        self.host.recorded(written[2] if written else 0, 0)
        self.host.written(owner, written, report)
        self.host.flushed(flushing, flushed)

    def take(self, path=SOURCE, report=REPORT):
        self.capture(path, report)
        self.assertEqual(self.host.take(), path)

    def test_single_shot_waits_for_matching_close_write_and_final_flush(self):
        self.host.begin(1)
        self.host.opened(0, SOURCE, Word(HANDLE), 7)
        self.host.closed(0, HANDLE + 1)
        self.assertIsNone(self.host.take())
        self.host.closed(0, HANDLE)
        self.assertIsNone(self.host.take())
        self.host.recorded(0, 0)
        self.host.written(OWNER, WRITTEN, REPORT)
        self.assertIsNone(self.host.take())
        self.host.flushed(OWNER, (Word * 5)(0, 0, 0, 0, 1))
        self.assertIsNone(self.host.take())
        self.host.flushed(OWNER, FLUSHED)
        self.assertEqual(self.host.take(), SOURCE)
        self.host.flushed(OWNER, FLUSHED)
        self.assertIsNone(self.host.take())

    def test_bad_status_handles_owners_and_responses_cannot_be_revived(self):
        cases = [dict(count=0), dict(count=2), dict(mode=1), dict(mode=6), dict(handle=0), dict(handle=None),
                 dict(opened=-1), dict(closing=HANDLE + 1), dict(closed=-1), dict(owner=0), dict(written=None),
                 dict(flushing=OWNER + 1), dict(flushed=None)]
        for index, value in ((0, 1), (1, 1), (3, 1), (4, 1), (7, 1), (17, 0), (17, 2)):
            response = (Word * 18)(*WRITTEN)
            response[index] = value
            cases.append(dict(written=response))
        for index, value in ((0, 1), (1, 2), (4, 0), (4, 2)):
            response = (Word * 5)(*FLUSHED)
            response[index] = value
            cases.append(dict(flushed=response))
        for options in cases:
            with self.subTest(options=options):
                self.capture(**options)
                self.host.flushed(OWNER, FLUSHED)
                self.assertIsNone(self.host.take())
        self.take()

    def test_duplicate_open_and_write_before_close(self):
        for duplicate in (True, False):
            self.host.begin(1)
            self.host.opened(0, SOURCE, Word(HANDLE), 7)
            if duplicate:
                self.host.opened(0, SOURCE, Word(HANDLE), 7)
            else:
                self.host.written(OWNER, WRITTEN, REPORT)
            self.host.closed(0, HANDLE)
            self.host.written(OWNER, WRITTEN, REPORT)
            self.host.flushed(OWNER, FLUSHED)
            self.assertIsNone(self.host.take())

    def test_recorder_id_and_category_must_match_even_when_the_path_matches(self):
        for records in ([], [(421, 1)], [(314, 0)], [(421, 0), (421, 0)], [(421, 0)]):
            with self.subTest(records=records):
                self.activate()
                self.host.begin(1)
                self.host.opened(0, SOURCE, Word(HANDLE), 7)
                self.host.closed(0, HANDLE)
                for record in records:
                    self.host.recorded(*record)
                response = (Word * 18)(*WRITTEN)
                response[2] = 421
                self.host.written(OWNER, response, REPORT)
                self.host.flushed(OWNER, FLUSHED)
                self.assertEqual(self.host.take(), SOURCE if records == [(421, 0)] else None)

    def test_overlapping_native_writes_cannot_consume_the_previous_flush(self):
        for phase in ('open', 'closed', 'recorded', 'waiting'):
            with self.subTest(phase=phase):
                self.host.begin(1)
                self.host.opened(0, SOURCE, Word(HANDLE), 7)
                if phase != 'open':
                    self.host.closed(0, HANDLE)
                if phase in ('recorded', 'waiting'):
                    self.host.recorded(0, 0)
                if phase == 'waiting':
                    self.host.written(OWNER, WRITTEN, REPORT)
                self.capture()
                self.host.flushed(OWNER, FLUSHED)
                self.assertIsNone(self.host.take())
                self.take()

    def test_reject_bad_drive_dcf_and_mismatched_report(self):
        self.capture(SOURCE[:-3] + b'ARW', RAW_REPORT)
        self.assertIsNone(self.host.take())
        for path in (None, b'', b'C' + SOURCE[1:], SOURCE.replace(b'DCIM', b'TEMP'), SOURCE[:-1],
                     SOURCE + b'X', SOURCE[:-3] + b'ARW', SOURCE.replace(b'\\', b'/')):
            with self.subTest(path=path):
                self.capture(path=path)
                self.assertIsNone(self.host.take())
        for field, invalid in ((b'100MSDCF', (b'099MSDCF', b'1A0MSDCF', b'100msdcf', b'100MSDC', b'100MS.CF')),
                               (b'DSC00001', (b'dsc00001', b'DSC0A001', b'DSC-0001', b'DSC0001', b'DSC000011'))):
            for value in invalid:
                with self.subTest(value=value):
                    self.capture(SOURCE.replace(field, value), REPORT.replace(field, value))
                    self.assertIsNone(self.host.take())
        for report in (None, b'', REPORT[:-1], REPORT + b'X', REPORT.replace(b'100', b'101'),
                       RAW_REPORT.replace(b'0001', b'0002'), REPORT[:-3] + b'jpg', REPORT.replace(b'/', b'\\')):
            with self.subTest(report=report):
                self.capture(report=report)
                self.assertIsNone(self.host.take())

    def test_off_unmount_and_new_capture_invalidate_pending_jobs(self):
        self.host.switch(0)
        self.capture()
        self.assertIsNone(self.host.take())
        self.host.switch(1)
        self.assertIsNone(self.host.take())
        for interrupt in (self.host.unmount, lambda: self.host.switch(0), lambda: self.host.begin(2)):
            self.capture()
            interrupt()
            self.assertIsNone(self.host.take())
            self.host.switch(1)
        self.capture()
        self.take(SOURCE.replace(b'0001', b'0002'), REPORT.replace(b'0001', b'0002'))

    def copy(self, card, success=False, capacity=BLOCK, allow_rename=False, rival=None):
        before = card.files.copy()
        written, crc = Word(), Word()
        status = self.host.copy(card.callbacks(), capacity, written, crc)
        if card.errors:
            raise card.errors[0]
        self.assertFalse(card.pending, 'fault not reached')
        self.assertFalse(card.handles, 'unclosed file')
        for path, data in before.items():
            self.assertEqual(card.files.get(path), data, path)
        self.assertEqual(status == 0, success, (status, card.events))
        if not success:
            if not allow_rename:
                self.assertNotIn('rename', [operation for operation, path in card.events])
                if rival is not None:
                    self.assertEqual(card.files.get(card.target), rival)
                    before[card.target] = rival
                self.assertLessEqual(card.files.keys() - before.keys(), set(card.slots))
            return
        self.assertEqual(card.files.keys() - before.keys(), {card.target})
        self.assertEqual(card.files[card.target], PAYLOAD)
        self.assertEqual(card.directories, {card.root, card.folder})
        self.assertEqual(written.value, len(PAYLOAD))
        self.assertEqual(crc.value, zlib.crc32(PAYLOAD))
        self.assertEqual(card.read_bytes[card.source], len(JPEG))
        temporary, = [path for operation, path in card.events if operation == 'rename']
        self.assertEqual(card.read_bytes[temporary], len(PAYLOAD))
        operations = (operation for operation, path in card.events if path == temporary and operation != 'stat')
        self.assertEqual([operation for operation, run in groupby(operations)],
                         ['create', 'write', 'flush', 'close', 'open', 'read', 'close', 'rename'])

    def test_jpeg_multiblock_crc_readback_and_dcf_names(self):
        for source, report, target in (
                (SOURCE, REPORT, TARGET),
                (b'B:\\DCIM\\999AB_09\\AB_C9999.JPG', b'ms:/DCIM/999AB_09/AB_C9999.JPG',
                 b'B:\\SCOPE239\\999AB_09\\AB_C9999.JPG'),
                (b'A:\\DCIM\\10161213\\_DSC0123.JPG', b'ms:/DCIM/10161213/_DSC0123.JPG',
                 b'A:\\SCOPE239\\10161213\\_DSC0123.JPG')):
            with self.subTest(source=source):
                self.take(source, report)
                card = Card(source, target)
                self.copy(card, success=True)
                self.assertIn(('create', card.slots[0]), card.events)
                self.assertFalse(any(path == card.raw for operation, path in card.events))

    def test_raw_pair_requires_valid_header_and_preserves_both_originals(self):
        self.take(report=RAW_REPORT)
        card = Card(paired=True)
        card.limit = 997
        self.copy(card, success=True)
        self.assertEqual(card.read_bytes[card.raw], len(RAW_HEADER))
        for data in (None, b'', b'MM' + RAW_HEADER[2:], RAW_HEADER[:-1]):
            with self.subTest(length=None if data is None else len(data)):
                card = Card()
                if data is not None:
                    card.files[card.raw] = data
                    card.sizes[card.raw] = RAW_SIZE if data else 0
                self.copy(card)
                self.assertFalse(card.directories)
                self.assertNotIn(('open', SOURCE), card.events)
        for operation in ('stat', 'open', 'read', 'close'):
            with self.subTest(operation=operation):
                card = Card(paired=True)
                card.inject(operation, card.raw, -1)
                self.copy(card)
                self.assertFalse(card.directories)

    def test_bad_source_workspace_and_space_checks_precede_writes(self):
        self.take()
        card = Card()
        self.copy(card, capacity=BLOCK - 1)
        self.assertFalse(card.events)
        for size in (0, (64 << 20) + 1, (1 << 32) + len(JPEG)):
            card = Card()
            card.sizes[SOURCE] = size
            self.copy(card)
            self.assertFalse(card.directories)
        minimum = ((64 << 20) + len(JPEG) + 4095) // 4096
        for index, value in ((0, 0), (1, 0), (1, minimum - 1), (1, 1 << 21), (3, 4096), (4, 0), (4, 3)):
            with self.subTest(index=index, value=value):
                card = Card()
                card.space[index] = value
                self.copy(card)
                self.assertFalse(card.directories)
        card = Card()
        card.space[1] = minimum
        self.copy(card, success=True)

    def test_directory_collisions_existing_target_and_isolated_fragments(self):
        self.take()
        card = Card()
        for occupied in (card.root, card.folder, TARGET):
            with self.subTest(occupied=occupied):
                card = Card()
                card.files[occupied] = b'existing'
                self.copy(card)
                self.assertNotIn(('open', SOURCE), card.events)
        for occupied in (1, 7, 8):
            with self.subTest(occupied=occupied):
                card = Card()
                card.directories.update((card.root, card.folder))
                for path in card.slots[:occupied]:
                    card.files[path] = b'fragment'
                self.copy(card, success=occupied < 8)
                if occupied < 8:
                    self.assertIn(('create', card.slots[occupied]), card.events)
                else:
                    self.assertNotIn(('open', SOURCE), card.events)

    def test_stat_mkdir_open_flush_close_and_rename_errors(self):
        self.take()
        layout = Card()
        temporary = layout.slots[0]
        for operation, path, occurrence in (
                ('stat', SOURCE, 1), ('free', b'A', 1), ('stat', layout.root, 1), ('mkdir', layout.root, 1),
                ('stat', layout.folder, 1), ('mkdir', layout.folder, 1), ('stat', TARGET, 1),
                ('stat', temporary, 1), ('open', SOURCE, 1), ('create', temporary, 1), ('flush', temporary, 1),
                ('close', temporary, 1), ('close', SOURCE, 1), ('stat', temporary, 2), ('open', temporary, 1),
                ('close', temporary, 2), ('stat', SOURCE, 2), ('stat', TARGET, 2), ('rename', temporary, 1)):
            with self.subTest(operation=operation, path=path, occurrence=occurrence):
                card = Card()
                card.inject(operation, path, occurrence=occurrence)
                self.copy(card, allow_rename=operation == 'rename')
                self.assertNotIn(TARGET, card.files)

    def test_eof_io_errors_overcounts_and_short_writes(self):
        self.take()
        temporary = Card().slots[0]
        for operation, path in (('read', SOURCE), ('write', temporary), ('read', temporary)):
            for reply in (-1, 0, BLOCK + 1, 23) if operation == 'write' else (-1, 0, BLOCK + 1):
                with self.subTest(operation=operation, path=path, reply=reply):
                    card = Card()
                    card.inject(operation, path, reply, occurrence=2)
                    self.copy(card)
                    if operation == 'write' and reply == 23:
                        self.assertEqual(card.files[temporary], PAYLOAD[:BLOCK - len(PREFIX) + reply])

    def test_same_size_corruption_and_truncation_before_readback(self):
        self.take()
        for replacement in (PAYLOAD[:-1] + b'\x00', PAYLOAD[:-1]):
            with self.subTest(length=len(replacement)):
                card = Card()
                temporary = card.slots[0]
                card.inject('flush', temporary, lambda: card.files.update({temporary: replacement}))
                self.copy(card)
                if len(replacement) == len(PAYLOAD):
                    self.assertEqual(card.read_bytes[temporary], len(PAYLOAD))

    def test_recheck_original_pair_and_target_before_rename(self):
        self.take(report=RAW_REPORT)
        for path in (SOURCE, Card().raw, TARGET):
            with self.subTest(path=path):
                card = Card(paired=True)
                if path == TARGET:
                    card.inject('read', card.slots[0], lambda: card.files.update({TARGET: b'other'}))
                    self.copy(card, rival=b'other')
                else:
                    card.inject('read', card.slots[0], lambda: card.sizes.update({path: 1}))
                    self.copy(card)

    def test_reject_same_length_replacements_with_different_stamps(self):
        self.take(report=RAW_REPORT)
        for path in (SOURCE, Card().raw, Card().slots[0]):
            with self.subTest(path=path):
                card = Card(paired=True)
                card.inject('read', card.slots[0], lambda: card.stamps.update({path: 123}))
                self.copy(card)
                self.assertNotIn(TARGET, card.files)

    def test_card_change_off_recording_and_next_shot_during_io(self):
        temporary = Card().slots[0]
        for reason, interrupt in (('unmount', self.host.unmount), ('off', lambda: self.host.switch(0)),
                                  ('record', self.host.record), ('next', lambda: self.host.begin(1))):
            for operation, path in (('read', SOURCE), ('write', temporary), ('flush', temporary),
                                    ('read', temporary), ('stat', TARGET)):
                with self.subTest(reason=reason, operation=operation, path=path):
                    self.activate()
                    self.take()
                    card = Card()
                    card.inject(operation, path, interrupt, occurrence=2 if path == TARGET else 1)
                    self.copy(card)
                    after = card.events[card.injected_at:]
                    self.assertLessEqual(set(after), {('close', SOURCE), ('close', temporary)})
                    self.host.switch(1)
                    replacement = Card()
                    self.copy(replacement)
                    self.assertFalse(replacement.events)

    def test_unmount_during_source_recheck_prevents_publication(self):
        for report in (REPORT, RAW_REPORT):
            with self.subTest(report=report):
                self.take(report=report)
                card = Card(paired=report == RAW_REPORT)
                card.inject('stat', SOURCE, self.host.unmount, occurrence=2)
                self.copy(card)
                self.assertFalse(card.events[card.injected_at:])
                self.assertEqual(card.files[card.slots[0]], PAYLOAD)
                self.assertNotIn(TARGET, card.files)

    def test_mode_six_can_reopen_a_racing_file_without_overwriting_its_data(self):
        self.take()
        for operation, path in [('open', SOURCE), ('create', Card().slots[0])]:
            with self.subTest(operation=operation):
                card = Card()
                temporary = card.slots[0]
                card.inject(operation, path, lambda: card.files.update({temporary: b'other'}))
                self.copy(card)
                self.assertEqual(card.files[temporary], b'other')
                self.assertNotIn(('write', temporary), card.events)

    def test_next_shot_during_write_survives_and_leaves_old_fragment_alone(self):
        self.take()
        first = Card()
        second = Card(SOURCE.replace(b'0001', b'0002'), TARGET.replace(b'0001', b'0002'))
        first.inject('write', first.slots[0], lambda: self.capture(second.source, REPORT.replace(b'0001', b'0002')))
        self.copy(first)
        self.assertTrue(first.files[first.slots[0]])
        self.assertEqual(self.host.take(), second.source)
        second.directories.update(first.directories)
        second.files.update(first.files)
        self.copy(second, success=True)
        self.assertNotIn(TARGET, second.files)
        self.assertIsNone(self.host.take())

    def test_post_rename_failure_does_not_claim_success_or_undo_publication(self):
        for reason in ('stat', 'unmount'):
            with self.subTest(reason=reason):
                self.take()
                card = Card()
                if reason == 'stat':
                    card.inject('stat', TARGET, occurrence=3)
                else:
                    card.inject('rename', card.slots[0], self.host.unmount)
                self.copy(card, allow_rename=True)
                self.assertEqual(card.files[TARGET], PAYLOAD)


if __name__ == '__main__':
    unittest.main()
