import ctypes
import os
from pathlib import Path
import shutil
import struct
import subprocess
import unittest


ROOT = Path(__file__).resolve().parent
BLOCK = 8192
BUDGET = 128 * 1024
STRIP_BYTES = 24_337_152
STRIP = 208896
SIZE = STRIP + STRIP_BYTES
SUB = 128288
PREVIEW = 131234
CHUNK = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32)
WRAPPER = b'''
#include "photo_scope_239_raw.h"
int check(void *context, int (*read_chunk)(void *, uint8_t *, uint32_t),
          uint32_t size, uint8_t *scratch, uint32_t capacity) {
    return scope_raw_valid(context, read_chunk, size, scratch, capacity);
}
'''


def directory(fields, following=0):
    entries = b''.join(struct.pack('<HHII', *field) for field in fields)
    return struct.pack('<H', len(fields)) + entries + struct.pack('<I', following)


def header(sub=SUB, strip=STRIP, preview_bytes=76191, bits=12, model=280):
    root = directory([
        (0xfe, 4, 1, 1), (0x103, 3, 1, 6), (0x10f, 2, 5, model - 6), (0x110, 2, 10, model),
        (0x14a, 4, 1, sub), (0x201, 4, 1, PREVIEW), (0x202, 4, 1, preview_bytes),
    ], 42920)
    samples = directory([
        (0xfe, 4, 1, 0), (0x100, 3, 1, 6048), (0x101, 3, 1, 4024), (0x102, 3, 1, bits),
        (0x103, 3, 1, 32767), (0x106, 3, 1, 32803), (0x115, 3, 1, 1), (0x11c, 3, 1, 1),
        (0x111, 4, 1, strip), (0x116, 3, 1, 4024), (0x117, 4, 1, STRIP_BYTES),
    ])
    data = bytearray(sub)
    data[:8] = b'II*\0\x08\0\0\0'
    data[8:8 + len(root)] = root
    data[model - 6:model + 10] = b'SONY\0\0ILCE-6400\0'
    return data + samples


def changed(data, offset, replacement):
    result = data.copy()
    result[offset:offset + len(replacement)] = replacement
    return result


def field_offset(data, start, tag):
    count, = struct.unpack_from('<H', data, start)
    return next(offset for offset in range(start + 2, start + 2 + count * 12, 12)
                if struct.unpack_from('<H', data, offset)[0] == tag)


@unittest.skipUnless(hasattr(os, 'memfd_create') and shutil.which('cc') and shutil.which('ld'),
                     'Linux host C toolchain unavailable')
class RawLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with os.fdopen(os.memfd_create('raw.o'), 'wb') as obj, os.fdopen(os.memfd_create('raw.so'), 'wb') as lib:
            source, output = (f'/proc/self/fd/{handle.fileno()}' for handle in (obj, lib))
            subprocess.run(['cc', '-pipe', '-std=c11', '-Os', '-Wall', '-Wextra', '-Werror', '-ffreestanding',
                            '-fno-builtin', '-fPIC', '-I', str(ROOT / 'v5-tab7/mods'), '-c', '-x', 'c', '-',
                            '-o', source], input=WRAPPER, pass_fds=(obj.fileno(),), check=True)
            subprocess.run(['ld', '-shared', '-z', 'defs', source, '-o', output],
                           pass_fds=(obj.fileno(), lib.fileno()), check=True)
            cls.check = ctypes.CDLL(output).check
        cls.check.argtypes = [ctypes.c_void_p, CHUNK, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32]
        cls.check.restype = ctypes.c_int

    def validate(self, data, size=SIZE, capacity=BLOCK, limit=BLOCK, fault=None, reply=0, stale=b''):
        scratch = ctypes.create_string_buffer(b'\xa5' * (capacity + 2), capacity + 2)
        base = ctypes.addressof(scratch) + 1
        self.assertLessEqual(len(stale), capacity)
        ctypes.memmove(base, stale, len(stale))
        position = 0
        failed = False
        violations = []

        def read_chunk(context, destination, request):
            nonlocal position, failed
            if (failed or context != 239 or not 0 < request <= BLOCK or position + request > BUDGET or
                    not base <= destination <= base + capacity - request):
                violations.append((position, request, destination, context))
                return -1
            if position == fault or position == len(data):
                failed = True
                return request + 1 if reply == 'over' else reply
            count = min(request, limit, len(data) - position)
            if fault is not None:
                count = min(count, fault - position)
            ctypes.memmove(destination, bytes(data[position:position + count]), count)
            position += count
            return count

        result = self.check(239, CHUNK(read_chunk), size, base, capacity)
        self.assertFalse(violations)
        self.assertEqual((scratch[0], scratch[-1]), (b'\xa5', b'\xa5'))
        if result:
            self.assertFalse(failed)
            self.assertEqual(position, len(data))
        return result

    def test_stock_and_backup_layouts_without_sample_reads(self):
        for sub, strip, preview_bytes, bits, model in ((SUB, STRIP, 76191, 12, 280),
                                                       (SUB, 180224, 46896, 14, 280),
                                                       (129644, 573440, 441606, 14, 304)):
            data = header(sub, strip, preview_bytes, bits, model)
            for limit in (8192, 97):
                with self.subTest(strip=strip, limit=limit):
                    self.assertEqual(self.validate(data, strip + STRIP_BYTES, limit=limit), 1)

    def test_capacity_and_short_reads_at_budget_boundary(self):
        directory_bytes = len(header()) - SUB
        data = header(sub=BUDGET - directory_bytes)
        self.assertEqual(len(data), BUDGET)
        for capacity, limit in ((512, 11), (BLOCK, 1), (BLOCK * 2, BLOCK * 2)):
            self.assertEqual(self.validate(data, capacity=capacity, limit=limit), 1)
        self.assertEqual(self.validate(header(sub=BUDGET - directory_bytes + 2)), 0)
        for capacity in (0, 1, 511):
            self.assertEqual(self.validate(data, capacity=capacity), 0)
        self.assertEqual(self.check(None, CHUNK(), SIZE, ctypes.create_string_buffer(BLOCK), BLOCK), 0)
        self.assertEqual(self.check(None, CHUNK(lambda *args: -1), SIZE, None, BLOCK), 0)

    def test_reject_early_eof_errors_and_dishonest_counts_on_dirty_scratch(self):
        data = header()
        for position in (0, 279, 511, 512, 8193, SUB - 1, SUB, SUB + 1, SUB + 2, len(data) - 1):
            for reply in (0, -1, 'over'):
                with self.subTest(position=position, reply=reply):
                    self.assertEqual(self.validate(data, fault=position, reply=reply, stale=bytes(data[:BLOCK])), 0)
        for fill in (0, 0xa5, 0xff):
            for offset in (0, SUB & ~4095):
                self.assertEqual(self.validate(changed(data, offset, bytes([fill]) * 4096)), 0)

    def test_truncated_directory_cannot_reuse_previous_page(self):
        sub = 512 + 15 * BLOCK
        data = header(sub=sub)
        samples = data[sub:]
        data[sub - BLOCK:sub - BLOCK + len(samples)] = samples
        self.assertEqual(self.validate(data), 1)
        for consumed in (0, 1, 2, len(samples) - 8, len(samples) - 1):
            with self.subTest(consumed=consumed):
                self.assertEqual(self.validate(data[:sub + consumed]), 0)

    def test_bad_tiff_identity_pointers_and_directory_counts(self):
        data = header()
        thumbnail = 10 + 12 * struct.unpack_from('<H', data, 8)[0]
        for offset, replacement in ((0, b'MM'), (2, b'\0'), (4, b'\xff' * 4), (8, b'\xff\xff'),
                                    (thumbnail, struct.pack('<I', SUB)), (thumbnail, b'\xff' * 4),
                                    (274, b'X'), (280, b'ILCE-6500'), (289, b'X'),
                                    (SUB, b'\xff\xff'), (len(data) - 4, b'\x01')):
            with self.subTest(offset=offset):
                self.assertEqual(self.validate(changed(data, offset, replacement)), 0)
        for tag, values in ((0x10f, (0, 510, 0xfffffffe)), (0x110, (8, 504, 0xffffffff)),
                            (0x14a, (0, 8, 280, SUB + 1, BUDGET, STRIP, 0xfffffffe)),
                            (0x201, (SUB, STRIP, 0xfffffffe)), (0x202, (0, 4, STRIP - PREVIEW + 1, 0xffffffff))):
            for value in values:
                with self.subTest(tag=tag, value=value):
                    offset = field_offset(data, 8, tag) + 8
                    self.assertEqual(self.validate(changed(data, offset, struct.pack('<I', value))), 0)

    def test_missing_duplicate_and_mistyped_required_entries(self):
        data = header()
        for start, tags, spare in ((8, (0x10f, 0x110, 0x14a, 0x201, 0x202), 0xfe),
                                   (SUB, (0xfe, 0x100, 0x101, 0x102, 0x103, 0x106, 0x115, 0x116, 0x111, 0x117), 0x11c)):
            for tag in tags:
                entry = field_offset(data, start, tag)
                duplicate = field_offset(data, start, spare)
                for offset, replacement in ((entry, b'\xff\xff'), (entry + 2, b'\x01\0'),
                                            (entry + 4, struct.pack('<I', 2)), (duplicate, data[entry:entry + 12])):
                    with self.subTest(start=start, tag=tag, offset=offset):
                        self.assertEqual(self.validate(changed(data, offset, replacement)), 0)

    def test_native_compressed_strip_must_end_at_reported_size(self):
        data = header()
        for size in (0, STRIP_BYTES, SIZE - 4096, SIZE - 1, SIZE + 1, SIZE + 4096, 0xffffffff):
            self.assertEqual(self.validate(data, size), 0)
        for tag, value in ((0xfe, 1), (0x100, 6000), (0x101, 4000), (0x102, 16), (0x103, 1),
                           (0x106, 2), (0x115, 3), (0x116, 2012), (0x111, SUB), (0x111, STRIP + 4096),
                           (0x111, 0xfffff000), (0x117, STRIP_BYTES - 4096), (0x117, 0xffffffff)):
            with self.subTest(tag=tag, value=value):
                offset = field_offset(data, SUB, tag) + 8
                self.assertEqual(self.validate(changed(data, offset, struct.pack('<I', value))), 0)
        for delta in (-4096, 1, 4096):
            self.assertEqual(self.validate(header(strip=STRIP + delta), SIZE + delta), 0)
            shifted = header(strip=STRIP + delta)
            length = field_offset(shifted, SUB, 0x117) + 8
            struct.pack_into('<I', shifted, length, STRIP_BYTES - delta)
            self.assertEqual(self.validate(shifted), 0)


if __name__ == '__main__':
    unittest.main()
