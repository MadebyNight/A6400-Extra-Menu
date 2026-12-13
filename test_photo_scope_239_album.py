import ctypes
import os
from pathlib import Path
import shutil
import struct
import subprocess
import unittest


ROOT = Path(__file__).resolve().parent
PREFIX = b'A:\\SCOPE239\\'
FOLDER = b'100MSDCF'
DATE = b'10490403'
FIRST_JPG = b'DSC00001.JPG'
LAST_JPG = b'CMN00005.JPG'
RECORD = 2088
CAPACITY = 60 * 1024
END = 2
ERROR = 0x80000086
WORD = ctypes.c_uint32
POINTER = ctypes.c_void_p
FIRST = ctypes.CFUNCTYPE(WORD, ctypes.c_char_p, WORD, POINTER)
NEXT = ctypes.CFUNCTYPE(WORD, POINTER)
ALLOWED = ctypes.CFUNCTYPE(ctypes.c_int, WORD)
WRAPPER = b'''
#include <stdint.h>
static uint32_t (*scope_fs_first)(const char *, uint32_t, void *);
static uint32_t (*scope_fs_next)(void *);
static int (*scope_allowed)(uint32_t);
#include "photo_scope_239_album.h"
int select_album(char *target, char drive, const char *before, uint8_t *scratch, uint32_t capacity,
                 uint32_t (*first)(const char *, uint32_t, void *), uint32_t (*next)(void *),
                 int (*allowed)(uint32_t)) {
    scope_fs_first = first;
    scope_fs_next = next;
    scope_allowed = allowed;
    return scope_album_select(target, drive, before, scratch, capacity, 239u);
}
'''


def path(folder, name):
    return PREFIX + folder + b'\\' + name


def folder(name, offset=1186):
    return name, 0x10, 0, offset


def photo(name, offset=1186, size=8192, attr=0x20):
    return name, attr, size, offset


class Album:
    def __init__(self, folders, contents):
        self.rows = {PREFIX + b'*': folders}
        self.rows.update({path(directory, b'*'): items for directory, items in contents.items()})
        self.current = None
        self.calls = 0
        self.checked = False
        self.cancel = None
        self.patterns = []
        self.errors = []

    def allowed(self, generation):
        if generation != 239:
            self.errors.append(('generation', generation))
        self.checked = True
        return self.calls != self.cancel

    def first(self, pattern, mode, record):
        self.patterns.append(pattern)
        if mode != 128 or pattern not in self.rows or self.current is not None:
            self.errors.append(('first', pattern, mode))
            return ERROR
        self.current = iter(self.rows[pattern])
        return self.next(record)

    def next(self, record):
        self.calls += 1
        if (not self.checked or record != self.base or record % 8 or self.current is None or
                self.calls > 32768 or self.calls - 1 == self.cancel):
            self.errors.append(('next', self.calls, record))
            return ERROR
        self.checked = False
        row = next(self.current, END)
        if isinstance(row, int):
            self.current = None
            return row
        name, attr, size, offset = row
        ctypes.memset(record, 0xa5, RECORD)
        ctypes.c_void_p.from_address(record).value = None if offset is None else record + offset
        ctypes.memmove(record + 8, struct.pack('<Q', size), 8)
        ctypes.c_uint8.from_address(record + 38).value = attr
        if offset in (1186, 1199):
            ctypes.memmove(record + offset, name + b'\0', len(name) + 1)
        return 0


@unittest.skipUnless(hasattr(os, 'memfd_create') and shutil.which('cc') and shutil.which('ld'),
                     'Linux host C toolchain unavailable')
class AlbumTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with os.fdopen(os.memfd_create('album.o'), 'wb') as obj, os.fdopen(os.memfd_create('album.so'), 'wb') as lib:
            source, output = (f'/proc/self/fd/{handle.fileno()}' for handle in (obj, lib))
            subprocess.run(['cc', '-pipe', '-std=c11', '-Os', '-Wall', '-Wextra', '-Werror', '-ffreestanding',
                            '-fno-builtin', '-fPIC', '-I', str(ROOT / 'v5-tab7/mods'), '-c', '-x', 'c', '-',
                            '-o', source], input=WRAPPER, pass_fds=(obj.fileno(),), check=True)
            subprocess.run(['ld', '-shared', '-z', 'defs', source, '-o', output],
                           pass_fds=(obj.fileno(), lib.fileno()), check=True)
            cls.select = ctypes.CDLL(f'/proc/{os.getpid()}/fd/{lib.fileno()}').select_album
        cls.select.argtypes = [POINTER, ctypes.c_char, POINTER, POINTER, WORD, FIRST, NEXT, ALLOWED]
        cls.select.restype = ctypes.c_int

    def lookup(self, album, before=None, capacity=CAPACITY, shift=0, in_place=False, drive=b'A'):
        workspace = ctypes.create_string_buffer(b'\xa5' * (capacity + 24))
        album.base = ctypes.addressof(workspace) + 8 + shift
        output = ctypes.create_string_buffer(b'!' * 36)
        target = ctypes.addressof(output) + 1
        prior = None if before is None else ctypes.create_string_buffer(before)
        if in_place:
            self.assertEqual(len(before), 33)
            ctypes.memmove(target, before + b'\0', 34)
            prior = target
        original = output.raw
        result = self.select(target, drive, prior, album.base, capacity, FIRST(album.first), NEXT(album.next),
                             ALLOWED(album.allowed))
        album.result = result
        self.assertFalse(album.errors)
        self.assertEqual(workspace.raw[:8 + shift], b'\xa5' * (8 + shift))
        self.assertEqual(workspace.raw[8 + shift + capacity:], b'\xa5' * (16 - shift) + b'\0')
        self.assertEqual(output.raw[0:1] + output.raw[35:], b'!!\0')
        if result <= 0:
            self.assertIn(result, (-2, -1, 0))
            self.assertEqual(output.raw, original)
            return None
        self.assertEqual(result, 1)
        self.assertEqual(output.raw[34], 0)
        self.assertNotIn(0, output.raw[1:34])
        return output.raw[1:34]

    def sample(self):
        return Album([folder(DATE, 1199), folder(FOLDER), folder(b'10161213')], {
            FOLDER: [photo(b'_DSC0123.JPG'), photo(FIRST_JPG, 1199), photo(b'DSC00999.JPG')],
            DATE: [photo(LAST_JPG, 1199), photo(b'CMN00001.JPG')], b'10161213': [],
        })

    def test_latest_and_cyclic_predecessor_across_unsorted_folders(self):
        expected = [path(DATE, LAST_JPG), path(DATE, b'CMN00001.JPG'), path(FOLDER, b'_DSC0123.JPG'),
                    path(FOLDER, b'DSC00999.JPG'), path(FOLDER, FIRST_JPG)]
        prior = None
        for selected in expected + expected[:1]:
            album = self.sample()
            prior = self.lookup(album, prior, in_place=prior is not None)
            self.assertEqual(prior, selected)
            self.assertEqual(album.patterns[0], PREFIX + b'*')
            self.assertEqual(len(album.patterns), 4)
        self.assertEqual(self.lookup(self.sample()), expected[0])
        self.assertEqual(self.lookup(self.sample(), path(DATE, b'CMN00004.JPG')), expected[1])
        self.assertEqual(self.lookup(self.sample(), path(b'103MSDCF', FIRST_JPG)), expected[2])

    def test_single_image_and_exact_workspace(self):
        only = path(FOLDER, FIRST_JPG)
        album = Album([folder(FOLDER)], {FOLDER: [photo(FIRST_JPG)]})
        self.assertEqual(self.lookup(album, only, RECORD + 8), only)
        self.assertIsNone(self.lookup(self.sample(), capacity=RECORD + 8))
        for capacity, shift in ((0, 0), (RECORD - 1, 0), (RECORD + 7, 0), (CAPACITY, 1), (CAPACITY, 4)):
            album = self.sample()
            self.assertIsNone(self.lookup(album, capacity=capacity, shift=shift))
            self.assertEqual(album.calls, 0)

    def test_only_strict_dcf_folders_and_visible_jpegs(self):
        invalid_folders = [b'', b'.', b'..', b'099MSDCF', b'AAAMSDCF', b'100msdcf', b'100MSDC', b'100MSDCF2',
                           b'100A\\BCD', b'100A/BCD', b'100A:BCD', b'100A*BCD', b'100A\xffBCD']
        folders = [folder(name, 1199) for name in invalid_folders]
        folders += [photo(DATE, attr=attr) for attr in (0, 0x08, 0x12, 0x14, 0x18, 0x20, 0x90)]
        invalid_files = [b'..', b'DSC0001.JPG', b'DSC000012.JPG', b'DSC00002.JPG2', b'DSC00002.jpg',
                         b'DSC00002.ARW', b'DSC00002.TM0', b'DSC00002.JPE', b'DSC0X002.JPG', b'DSC-0002.JPG',
                         b'DSC\\0002.JPG', b'DSC:0002.JPG', b'DSC/0002.JPG', b'DSC\xff0002.JPG', b'DSC00002.JPG ']
        files = [photo(name, 1199) for name in invalid_files]
        files += [photo(b'DSC00003.JPG', attr=attr) for attr in (2, 4, 8, 0x10, 0x18, 0x22, 0x80)]
        files += [photo(b'DSC00004.JPG', size=size) for size in (0, 3, (64 << 20) + 1, (1 << 32) + 4096)]
        for attr in (0, 1, 0x20, 0x21, 0x40):
            album = Album(folders + [folder(FOLDER)], {FOLDER: files + [photo(FIRST_JPG, size=64 << 20, attr=attr)]})
            self.assertEqual(self.lookup(album), path(FOLDER, FIRST_JPG))
            self.assertEqual(album.patterns, [PREFIX + b'*', path(FOLDER, b'*')])
        self.assertIsNone(self.lookup(Album([folder(FOLDER)], {FOLDER: files})))

    def test_invalid_before_rejected_without_io(self):
        good = path(FOLDER, FIRST_JPG)
        for bad in (b'', b'B' + good[1:], good.replace(b'SCOPE239', b'DCIM    '), good[:20] + b'/' + good[21:],
                    good.replace(FOLDER, b'099MSDCF'), good.replace(FIRST_JPG, b'bad00001.JPG'), good[:-1],
                    good + b'0', good[:-3] + b'TM0', good[:15] + b'\0' + good[16:]):
            album = self.sample()
            self.assertIsNone(self.lookup(album, bad))
            self.assertEqual(album.calls, 0)

    def test_previous_is_limited_to_the_committed_drive(self):
        listing = self.sample()
        listing.rows = {b'B' + key[1:]: value for key, value in listing.rows.items()}
        previous = b'B' + path(DATE, LAST_JPG)[1:]
        self.assertEqual(self.lookup(listing, previous, drive=b'B'), b'B' + path(DATE, b'CMN00001.JPG')[1:])
        self.assertTrue(all(pattern.startswith(b'B:\\SCOPE239\\') for pattern in listing.patterns))
        for drive, prior in ((b'A', previous), (b'B', path(DATE, LAST_JPG)), (b'C', None), (b'\0', None)):
            album = self.sample()
            self.assertIsNone(self.lookup(album, prior, drive=drive))
            self.assertEqual((album.result, album.calls), (-1, 0))

    def test_invalid_pointer_and_missing_terminator(self):
        for offset in (None, -1, 0, 1185, 1187, 1198, 1200, RECORD - 1, RECORD, CAPACITY):
            with self.subTest(offset=offset):
                self.assertIsNone(self.lookup(Album([folder(FOLDER, offset)], {})))
                self.assertIsNone(self.lookup(Album([folder(FOLDER)], {FOLDER: [photo(FIRST_JPG, offset)]})))
        for offset in (1186, 1199):
            self.assertIsNone(self.lookup(Album([folder(FOLDER + b'X', offset)], {})))
            self.assertIsNone(self.lookup(Album([folder(FOLDER)], {FOLDER: [photo(FIRST_JPG + b'X', offset)]})))

    def test_missing_drive_empty_album_and_partial_enumeration_errors(self):
        for entries in ([], [ERROR], [0x80000051], [folder(FOLDER), ERROR]):
            album = Album(entries, {})
            self.assertIsNone(self.lookup(album))
            self.assertEqual(album.patterns, [PREFIX + b'*'])
            self.assertEqual(album.result, -1 if entries else 0)
        for entries in ([], [ERROR], [photo(FIRST_JPG), ERROR], [photo(FIRST_JPG), 1]):
            album = Album([folder(FOLDER)], {FOLDER: entries})
            self.assertIsNone(self.lookup(album))
            self.assertEqual(album.result, -1 if entries else 0)
        album = Album([folder(FOLDER), folder(DATE)], {FOLDER: [photo(FIRST_JPG)], DATE: [ERROR]})
        self.assertIsNone(self.lookup(album))

    def test_cancel_before_every_call_and_before_result(self):
        complete = self.sample()
        self.assertEqual(self.lookup(complete), path(DATE, LAST_JPG))
        for cancel in range(complete.calls + 1):
            with self.subTest(cancel=cancel):
                album = self.sample()
                album.cancel = cancel
                self.assertIsNone(self.lookup(album, path(DATE, LAST_JPG), in_place=True))
                self.assertEqual(album.calls, cancel)
                self.assertEqual(album.result, -2)

    def test_bounded_directory_and_entry_counts(self):
        album = Album([folder(FOLDER)] * 1025, {})
        self.assertIsNone(self.lookup(album))
        self.assertEqual(album.calls, 1025)
        album = Album([folder(FOLDER)], {FOLDER: [photo(FIRST_JPG)] * 32768})
        self.assertIsNone(self.lookup(album))
        self.assertEqual(album.calls, 32768)


if __name__ == '__main__':
    unittest.main()
