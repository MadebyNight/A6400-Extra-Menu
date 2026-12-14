import ctypes
import hashlib
import io
from pathlib import Path
import random
import shutil
import struct
import subprocess
import tempfile
import unittest

from PIL import Image, ImageChops

from integration.tools.photo_scope_239_queue import ExportQueue
from integration.tools.photo_scope_239_stream import BLOCK, CHUNK, StreamCodec


ROOT = Path(__file__).resolve().parent
KERNEL = ROOT / 'integration/tools/photo_scope_239_stream.c'
FLAGS = ['-std=c11', '-Wall', '-Wextra', '-Werror', '-ffunction-sections', '-fdata-sections']


def marker(code, data):
    return struct.pack('>BBH', 255, code, len(data) + 2) + data


def entry(tag, kind, count, value):
    return struct.pack('<HHII', tag, kind, count, value)


def frame(height, orientation=1, source=None):
    if source is None:
        source = Image.linear_gradient('L').resize((6000, height)).convert('RGB')
    source.paste((31, 240, 117), (53, 613, 5901, 740))
    source.paste((203, 42, 69), (2900, 2000, 5901, 2960))
    encoded = io.BytesIO()
    source.save(encoded, format='JPEG', subsampling=1, quality=93)
    raw = encoded.getvalue()
    segments = {}
    position = 2
    while True:
        code, length = struct.unpack_from('>BH', raw, position + 1)
        segments.setdefault(code, bytearray()).extend(raw[position + 4:position + length + 2])
        position += length + 2
        if code == 0xda:
            break
    exif = (b'Exif\0\0II*\0\x08\0\0\0\x03\0' + entry(0x110, 2, 10, 92) +
            entry(0x112, 3, 1, orientation) + entry(0x8769, 4, 1, 50) + bytes(4) +
            b'\x03\0' + entry(0xa001, 3, 1, 1) + entry(0xa002, 4, 1, 6000) +
            entry(0xa003, 4, 1, height) + bytes(4) + b'ILCE-6400\0' + bytes(31501))
    prefix = b'\xff\xd8' + marker(0xe1, exif) + marker(0xe1, b'http://ns.adobe.com/xap/1.0/\0' + bytes(56247))
    image = b''.join(marker(code, segments[code]) for code in (0xdb, 0xc4, 0xc0, 0xda)) + raw[position:]
    preview = io.BytesIO()
    source.resize((160, 90)).save(preview, format='JPEG')
    mpf = (b'MPF\0II*\0\x08\0\0\0\x03\0' + entry(0xb000, 7, 4, 0x30303130) +
           entry(0xb001, 4, 1, 2) + entry(0xb002, 7, 32, 50) + bytes(4))
    end = len(prefix) + len(mpf) + 36 + len(image)
    gap = 4013
    mpf += struct.pack('<8I', 0xa0030000, end, 0, 2, 0x40010002, len(preview.getvalue()),
                       end + gap - len(prefix) - 8, 0)
    return prefix + marker(0xe2, mpf) + image + bytes(gap) + preview.getvalue() + bytes(307)


def execute_arm(path, data, cancel_at=None):
    import unicorn
    from unicorn import arm_const as arm
    from elftools.elf.elffile import ELFFile

    machine = unicorn.Uc(unicorn.UC_ARCH_ARM, unicorn.UC_MODE_THUMB)
    with path.open('rb') as binary:
        elf = ELFFile(binary)
        symbols = {symbol.name: symbol['st_value'] for symbol in elf.get_section_by_name('.symtab').iter_symbols()}
        for segment in elf.iter_segments():
            if segment['p_type'] != 'PT_LOAD':
                continue
            address = segment['p_vaddr']
            machine.mem_map(address, (segment['p_memsz'] + 4095) & ~4095, unicorn.UC_PROT_READ | unicorn.UC_PROT_EXEC)
            machine.mem_write(address, segment.data())
    workspace, stack, read, write, stop = 0x40000, 0x60000, 0x80000, 0x80004, 0x80100
    machine.mem_map(read, 4096, unicorn.UC_PROT_READ | unicorn.UC_PROT_EXEC)
    machine.mem_write(read, b'\x70\x47\0\0\x70\x47')
    machine.reg_write(arm.UC_ARM_REG_LR, stop | 1)
    machine.emu_start(symbols['photo_scope_239_stream_bytes'], stop, timeout=1000000)
    capacity = machine.reg_read(arm.UC_ARM_REG_R0)
    if not 0 < capacity <= 28 * 1024:
        raise AssertionError('Unexpected ARM workspace size')
    machine.mem_map(workspace, 28 * 1024, unicorn.UC_PROT_READ | unicorn.UC_PROT_WRITE)
    machine.mem_write(workspace, b'\xa5' * (28 * 1024))
    machine.mem_map(stack, 4096, unicorn.UC_PROT_READ | unicorn.UC_PROT_WRITE)
    top = stack + 4096 - 8
    machine.mem_write(stack, b'\xa5' * (top - stack))
    machine.mem_write(top, struct.pack('<II', write | 1, 0))
    for register, value in ((arm.UC_ARM_REG_R0, workspace), (arm.UC_ARM_REG_R1, capacity),
                            (arm.UC_ARM_REG_R2, len(data)), (arm.UC_ARM_REG_R3, read | 1),
                            (arm.UC_ARM_REG_SP, top), (arm.UC_ARM_REG_LR, stop | 1)):
        machine.reg_write(register, value)
    output = bytearray()
    position = 0
    requests = []

    def transfer(cpu, address, size, context):
        nonlocal position
        buffer = cpu.reg_read(arm.UC_ARM_REG_R1)
        length = cpu.reg_read(arm.UC_ARM_REG_R2)
        if not 0 < length <= BLOCK or not workspace <= buffer <= workspace + capacity - length:
            raise AssertionError('Out-of-bounds ARM I/O')
        requests.append(length)
        if len(requests) == cancel_at:
            cpu.reg_write(arm.UC_ARM_REG_R0, 0xffffffff)
            return
        if address == read:
            chunk = data[position:position + length]
            if len(chunk) != length:
                raise AssertionError('ARM overread')
            cpu.mem_write(buffer, chunk)
            position += length
        elif address == write:
            output.extend(cpu.mem_read(buffer, length))
        else:
            raise AssertionError('Unexpected callback')
        cpu.reg_write(arm.UC_ARM_REG_R0, length)

    machine.hook_add(unicorn.UC_HOOK_CODE, transfer, begin=read, end=write)
    machine.emu_start(symbols['photo_scope_239_stream'], stop, timeout=90000000)
    if machine.reg_read(arm.UC_ARM_REG_PC) != stop or machine.reg_read(arm.UC_ARM_REG_SP) != top:
        raise AssertionError('ARM did not return cleanly')
    guard = 28 * 1024 - capacity
    if machine.mem_read(workspace + capacity, guard) != bytes([0xa5]) * guard:
        raise AssertionError('ARM workspace overrun')
    stack_used = len(machine.mem_read(stack, top - stack).lstrip(b'\xa5'))
    return bytes(output), {'workspace': capacity, 'stack_touched': stack_used, 'io_calls': len(requests),
                           'max_chunk': max(requests), 'consumed': position,
                           'result': ctypes.c_int(machine.reg_read(arm.UC_ARM_REG_R0)).value}


@unittest.skipUnless(shutil.which('cc'), 'C compiler unavailable')
class StreamTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.root = Path(temporary.name)
        library = cls.root / 'stream.so'
        subprocess.run(['cc', *FLAGS, '-O2', '-fPIC', '-fvisibility=hidden', '-shared', '-Wl,--gc-sections',
                        str(KERNEL), '-o', str(library)], check=True)
        cls.codec = StreamCodec(library)
        cls.frames = {height: frame(height) for height in (3376, 4000)}

    def convert(self, data, output=None, cancel=lambda: False, limit=BLOCK):
        class ShortReader(io.BufferedReader):
            def readinto(self, destination):
                return super().readinto(destination[:limit])

        path = self.root / 'input.JPG'
        path.write_bytes(data)
        if output is None:
            output = io.BytesIO()
        with ShortReader(io.FileIO(path, 'r')) as source:
            self.codec.crop(source, output, cancel)
        output.seek(0)
        self.codec.verify(output)
        return output.getvalue()

    def test_full_decode_both_aspects_and_short_reads(self):
        for height, data in self.frames.items():
            result = self.convert(data)
            self.assertEqual(result, self.convert(data, limit=97))
            with Image.open(io.BytesIO(data)) as original, Image.open(io.BytesIO(result)) as saved:
                self.assertEqual(original.size, (6000, height))
                self.assertEqual((saved.format, saved.size), ('JPEG', (6000, 2512)))
                top = (height - 2512) // 2
                self.assertIsNone(ImageChops.difference(original.crop((0, top, 6000, top + 2512)), saved).getbbox())
                self.assertNotIn('mp', saved.info)
                self.assertNotIn('exif', saved.info)

    def test_bounded_workspace_and_invalid_sizes(self):
        size = self.codec.scratch_bytes
        self.assertLessEqual(size, 28 * 1024)
        scratch = ctypes.create_string_buffer(size + 8)
        transfers = []
        callback = CHUNK(lambda *args: transfers.append(args) or -1)
        for offset, capacity, length in [(0, size - 1, 9999), (1, size, 9999), (0, size, 0), (0, size, 67108865)]:
            result = self.codec._stream(ctypes.byref(scratch, offset), capacity, length, callback, callback, None)
            self.assertEqual(result, -1)
        self.assertFalse(transfers)
        self.assertEqual(scratch.raw, bytes(size + 8))

    def test_textured_scan_preserves_stuffing_and_rejects_early_marker_in_discarded_rows(self):
        pattern = Image.frombytes('RGB', (6000, 384), random.Random(470).randbytes(6000 * 384 * 3))
        source = Image.new('RGB', (6000, 3376), (93, 41, 129))
        for offset in (296, 1496, 2744):
            source.paste(pattern, (0, offset))
        data = frame(3376, source=source)
        result = self.convert(data)
        self.assertEqual(result, self.convert(data, limit=509))
        self.assertGreater(result.count(b'\xff\0'), 1000)
        with Image.open(io.BytesIO(data)) as original, Image.open(io.BytesIO(result)) as saved:
            self.assertIsNone(ImageChops.difference(original.crop((0, 432, 6000, 2944)), saved).getbbox())
        main_end = struct.unpack_from('<I', data, data.index(b'MPF\0') + 58)[0]
        for start in (data.index(b'\xff\xda') + 16, len(data) // 2, main_end - 65536):
            offset = data.index(b'\xff\0', start, main_end)
            with self.subTest(offset=offset), self.assertRaisesRegex(ValueError, 'JPEG stream rejected: -3'):
                self.convert(data[:offset] + b'\xff\xd9' + data[offset + 2:])

    def test_reject_malformed_main_and_incomplete_mpo(self):
        data = self.frames[3376]
        mpf = data.index(b'MPF\0') + 4
        header = data.index(b'\xff\xc0')
        main_end = struct.unpack_from('<I', data, mpf + 54)[0]
        for offset, replacement in [(0, b'\x00'), (data.index(b'ILCE-6400'), b'OTHER'),
                                    (mpf + 42, b'\xff' * 4), (mpf + 54, b'\xff' * 4),
                                    (mpf + 74, b'\xff' * 4), (header, b'\xff\xc2'),
                                    (header + 5, b'\x0f\xa0'), (header + 11, b'\x22'),
                                    (data.index(b'\xff\xdb') + 5, b'\0'), (data.index(b'\xff\xc4') + 4, b'\x12'),
                                    (header + 23492, b'\xff\xd9'), (main_end - 2, bytes(2)), (main_end + 2, b'\x01'),
                                    (len(data) - 309, bytes(2)), (len(data) - 1, b'\x01')]:
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                self.convert(data[:offset] + replacement + data[offset + len(replacement):])
        for bad in (data[:4097], data[:main_end], data[:-310], frame(3376, 6), frame(2512)):
            with self.assertRaises(ValueError):
                self.convert(bad)

    def test_reject_zero_bit_in_main_entropy_padding(self):
        data = bytearray(self.frames[3376])
        main_end = struct.unpack_from('<I', data, data.index(b'MPF\0') + 58)[0]
        self.assertEqual(data[main_end - 3:main_end], b'\x1f\xff\xd9')
        data[main_end - 3] &= 0xfe
        with self.assertRaisesRegex(ValueError, 'JPEG stream rejected: -3'):
            self.convert(data)

    def test_abort_write_and_readback(self):
        class PartialWriter(io.BytesIO):
            def write(self, block):
                return super().write(block[:-1])

        class CorruptWriter(io.BytesIO):
            def write(self, block):
                return super().write(bytes(len(block)))

        data = self.frames[3376]
        with self.assertRaisesRegex(OSError, 'Short JPEG write'):
            self.convert(data, output=PartialWriter())
        with self.assertRaisesRegex(ValueError, 'readback'):
            self.convert(data, output=CorruptWriter())
        output = io.BytesIO()
        with self.assertRaises(InterruptedError):
            self.convert(data, output, lambda: output.tell() > 0)
        self.assertLessEqual(output.tell(), BLOCK)
        self.assertTrue(self.convert(data).endswith(b'\xff\xd9'))

    def test_queue_does_not_publish_on_failure_or_new_capture(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            source, work = folder / 'photos', folder / 'copies'
            source.mkdir()
            work.mkdir()
            photo, raw = source / 'test.JPG', source / 'test.ARW'
            raw.write_bytes(b'untouched')
            photo.write_bytes(self.frames[3376][:-400])
            queue = ExportQueue(work, self.codec.crop, self.codec.verify)
            self.assertTrue(queue.notify_committed(photo, raw))
            queue.set_state(idle=True, space_ok=True, memory_ok=True, card_present=True)
            with self.assertRaises(ValueError):
                queue.run_one()
            self.assertFalse(list(work.iterdir()))
            photo.write_bytes(self.frames[3376])
            before = hashlib.sha256(photo.read_bytes()).digest()
            busy = True

            def crop(source_fp, output, should_cancel):
                def interrupt():
                    if busy and output.tell():
                        queue.set_state(idle=False)
                    return should_cancel()
                self.codec.crop(source_fp, output, interrupt)

            queue = ExportQueue(work, crop, self.codec.verify)
            self.assertTrue(queue.notify_committed(photo, raw))
            queue.set_state(idle=True, space_ok=True, memory_ok=True, card_present=True)
            self.assertIsNone(queue.run_one())
            self.assertFalse(list(work.iterdir()))
            busy = False
            queue.set_state(idle=True, space_ok=True, memory_ok=True, card_present=True)
            result = queue.run_one()
            self.assertEqual(result.read_bytes(), self.convert(self.frames[3376]))
            self.assertEqual(hashlib.sha256(photo.read_bytes()).digest(), before)
            self.assertEqual(raw.read_bytes(), b'untouched')

    @unittest.skipUnless(shutil.which('arm-linux-gnueabihf-gcc') and shutil.which('arm-linux-gnueabihf-ld'),
                         'ARM cross compiler unavailable')
    def test_unicorn_arm_bounded_stream_and_cancellation(self):
        try:
            import unicorn
            import elftools
        except ImportError:
            self.skipTest('ARM execution libraries unavailable')
        binary = self.root / 'a5.elf'
        obj = binary.with_suffix('.o')
        subprocess.run(['arm-linux-gnueabihf-gcc', *FLAGS, '-Os', '-ffreestanding', '-fno-builtin',
                        '-mthumb', '-mcpu=cortex-a5', '-mfpu=vfpv3-d16', '-mfloat-abi=softfp',
                        '-c', str(KERNEL), '-o', str(obj)], check=True)
        subprocess.run(['arm-linux-gnueabihf-ld', '--gc-sections', '-Ttext=0x10000', '-e', 'photo_scope_239_stream',
                        '-u', 'photo_scope_239_stream_bytes', str(obj), '-o', str(binary)], check=True)
        for data in self.frames.values():
            output, metrics = execute_arm(binary, data)
            self.assertEqual(metrics['result'], len(output))
            self.assertEqual(metrics['consumed'], len(data))
            self.assertLessEqual(metrics['stack_touched'], 1024)
            self.assertEqual(output, self.convert(data))
        output, metrics = execute_arm(binary, self.frames[3376], cancel_at=4)
        self.assertLess(metrics['result'], 0)
        self.assertEqual(metrics['io_calls'], 4)
        self.assertFalse(output)
