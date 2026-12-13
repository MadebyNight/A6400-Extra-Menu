import ctypes
import io
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest

from PIL import Image, ImageChops, ImageStat

from integration.tools.photo_scope_239_stream import BLOCK, CHUNK
from test_photo_scope_239_picture import PICTURE, with_thumbnail
from test_photo_scope_239_stream import FLAGS, ROOT, frame, marker


PREVIEW = ROOT / 'integration/tools/photo_scope_239_preview.c'
WIDTH, HEIGHT = 375, 157
LIMIT = 60 * 1024
ROW = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p)
SIGNATURE = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, CHUNK, ROW, ctypes.c_void_p]


def make_picture(codec, data):
    source, output = io.BytesIO(data), io.BytesIO()

    def read(context, address, length):
        chunk = source.read(length)
        ctypes.memmove(address, chunk, len(chunk))
        return len(chunk)

    write = CHUNK(lambda context, address, length: output.write(ctypes.string_at(address, length)))
    capacity = codec.photo_scope_239_picture_bytes()
    scratch = ctypes.create_string_buffer(capacity)
    codec.photo_scope_239_picture.argtypes = [*SIGNATURE[:4], CHUNK, ctypes.c_void_p]
    result = codec.photo_scope_239_picture(scratch, capacity, len(data), CHUNK(read), write, None)
    if result <= 0 or result != output.tell():
        raise AssertionError('Failed to build standalone picture fixture')
    return output.getvalue()


def color_blocks():
    image = Image.new('RGB', (6000, 2512))
    for index, color in enumerate(('red', 'lime', 'blue', 'white', 'black')):
        image.paste(color, (index * 1200, 0, (index + 1) * 1200, 2512))
    for index, level in enumerate((16, 48, 192, 224)):
        left, top = index % 2 * 8, index // 2 * 8
        image.paste((level,) * 3, (left, top, left + 8, top + 8))
    image.paste('yellow', (0, 16, 6000, 24))
    image.paste('blue', (0, 24, 6000, 32))
    image.paste('cyan', (0, 2496, 6000, 2512))
    encoded = io.BytesIO()
    image.save(encoded, format='JPEG', quality=95, subsampling=1)
    return encoded.getvalue()


def rgb_preview(pixels):
    colors = bytes(((word >> shift) & 15) * 17 for word, in struct.iter_unpack('<H', pixels)
                   for shift in (12, 8, 4))
    return Image.frombytes('RGB', (WIDTH, HEIGHT), colors)


def execute_preview_arm(binary, data):
    import unicorn
    from unicorn import arm_const as arm
    from elftools.elf.elffile import ELFFile

    machine = unicorn.Uc(unicorn.UC_ARCH_ARM, unicorn.UC_MODE_THUMB)
    with binary.open('rb') as handle:
        elf = ELFFile(handle)
        symbols = {symbol.name: symbol['st_value'] for symbol in elf.get_section_by_name('.symtab').iter_symbols()}
        for segment in elf.iter_segments():
            if segment['p_type'] != 'PT_LOAD':
                continue
            base = segment['p_vaddr']
            machine.mem_map(base, (segment['p_memsz'] + 4095) & ~4095, unicorn.UC_PROT_READ | unicorn.UC_PROT_EXEC)
            machine.mem_write(base, segment.data())
    workspace, stack, read, row, stop = 0x40000, 0x60000, 0x80000, 0x80004, 0x80100
    machine.mem_map(read, 4096, unicorn.UC_PROT_READ | unicorn.UC_PROT_EXEC)
    machine.mem_write(read, b'\x70\x47\0\0\x70\x47')
    machine.reg_write(arm.UC_ARM_REG_LR, stop | 1)
    machine.emu_start(symbols['photo_scope_239_preview_bytes'], stop, timeout=1000000)
    capacity = machine.reg_read(arm.UC_ARM_REG_R0)
    if not 0 < capacity <= LIMIT:
        raise AssertionError('Invalid ARM scratch size')
    machine.mem_map(workspace, LIMIT, unicorn.UC_PROT_READ | unicorn.UC_PROT_WRITE)
    machine.mem_write(workspace, b'\xa5' * LIMIT)
    machine.mem_map(stack, 4096, unicorn.UC_PROT_READ | unicorn.UC_PROT_WRITE)
    top = stack + 4096 - 8
    machine.mem_write(stack, b'\xa5' * (top - stack))
    machine.mem_write(top, struct.pack('<II', row | 1, 460))
    for register, value in ((arm.UC_ARM_REG_R0, workspace), (arm.UC_ARM_REG_R1, capacity),
                            (arm.UC_ARM_REG_R2, len(data)), (arm.UC_ARM_REG_R3, read | 1),
                            (arm.UC_ARM_REG_SP, top), (arm.UC_ARM_REG_LR, stop | 1)):
        machine.reg_write(register, value)
    source, output = io.BytesIO(data), bytearray()

    def transfer(cpu, address, size, context):
        first = cpu.reg_read(arm.UC_ARM_REG_R1)
        second = cpu.reg_read(arm.UC_ARM_REG_R2)
        if cpu.reg_read(arm.UC_ARM_REG_R0) != 460:
            raise AssertionError('Incorrect ARM context')
        if address == read and 0 < second <= BLOCK and workspace <= first <= workspace + capacity - second:
            chunk = source.read(second)
            if len(chunk) != second:
                raise AssertionError('ARM overread')
            cpu.mem_write(first, chunk)
            cpu.reg_write(arm.UC_ARM_REG_R0, second)
        elif address == row and workspace <= second <= workspace + capacity - 2 * WIDTH and not second % 2:
            if first >= HEIGHT or first * 2 * WIDTH != len(output):
                raise AssertionError('Invalid ARM row index')
            output.extend(cpu.mem_read(second, 2 * WIDTH))
            cpu.reg_write(arm.UC_ARM_REG_R0, 1)
        else:
            raise AssertionError('Invalid ARM callback or buffer')

    machine.hook_add(unicorn.UC_HOOK_CODE, transfer, begin=read, end=row)
    machine.emu_start(symbols['photo_scope_239_preview'], stop, timeout=90000000)
    if machine.reg_read(arm.UC_ARM_REG_PC) != stop or machine.reg_read(arm.UC_ARM_REG_SP) != top:
        raise AssertionError('ARM did not return cleanly')
    if machine.mem_read(workspace + capacity, LIMIT - capacity) != b'\xa5' * (LIMIT - capacity):
        raise AssertionError('ARM scratch overrun')
    if machine.reg_read(arm.UC_ARM_REG_R0) != 1 or source.tell() != len(data) or len(output) != WIDTH * HEIGHT * 2:
        raise AssertionError('Incomplete ARM preview')
    return bytes(output), capacity, len(machine.mem_read(stack, top - stack).lstrip(b'\xa5'))


@unittest.skipUnless(shutil.which('cc'), 'C compiler unavailable')
class PreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.root = Path(temporary.name)
        cls.codecs = []
        for name, options in [('rgba', [str(PICTURE)]), ('argb', ['-DPHOTO_SCOPE_239_PREVIEW_ARGB=1'])]:
            target = cls.root / f'{name}.so'
            subprocess.run(['cc', *FLAGS, '-O2', '-fPIC', '-shared', '-fvisibility=hidden', '-Wl,--gc-sections',
                            '-Wl,-z,defs', str(PREVIEW), *options, '-o', str(target)], check=True)
            module = ctypes.CDLL(str(target))
            module.photo_scope_239_preview.argtypes = SIGNATURE
            module.photo_scope_239_preview.restype = ctypes.c_int
            cls.codecs.append(module)
        cls.capacity = cls.codecs[0].photo_scope_239_preview_bytes()
        cls.workspace = ctypes.create_string_buffer(cls.capacity + 16)
        ctypes.memset(cls.workspace, 0xa5, len(cls.workspace))
        cls.original = with_thumbnail(frame(3376), 3376)
        cls.photo = make_picture(cls.codecs[0], cls.original)
        cls.blocks = color_blocks()

    def decode(self, data, *, argb=False, limit=BLOCK, reject_read=None, reject_row=None, expected=1):
        source, pixels = io.BytesIO(data), bytearray()
        errors, reads, lines = [], [], []
        base = ctypes.addressof(self.workspace)

        def read(context, address, length):
            if context != 460 or not 0 < length <= BLOCK or not base <= address <= base + self.capacity - length:
                errors.append(('read', context, address, length))
                return -1
            reads.append(length)
            if reject_read and len(reads) == reject_read[0]:
                return reject_read[1]
            chunk = source.read(min(length, limit))
            ctypes.memmove(address, chunk, len(chunk))
            return len(chunk)

        def row(context, index, address):
            if context != 460 or index != len(lines) or index >= HEIGHT or address % 2 or not (
                    base <= address <= base + self.capacity - WIDTH * 2):
                errors.append(('row', context, index, address))
                return 0
            lines.append((address, source.tell()))
            if reject_row and index == reject_row[0]:
                return reject_row[1]
            pixels.extend(ctypes.string_at(address, 2 * WIDTH))
            return 1

        function = self.codecs[argb].photo_scope_239_preview
        result = function(self.workspace, self.capacity, len(data), CHUNK(read), ROW(row), 460)
        self.assertFalse(errors)
        self.assertEqual(result, expected)
        self.assertEqual(self.workspace.raw[self.capacity:], b'\xa5' * 16)
        if result:
            self.assertEqual((source.tell(), len(lines), len(pixels)), (len(data), HEIGHT, 2 * WIDTH * HEIGHT))
            self.assertLess(lines[0][1], len(data))
            self.assertEqual(len({address for address, _ in lines}), 1)
        if reject_read:
            self.assertEqual(len(reads), reject_read[0])
        if reject_row:
            self.assertEqual(len(lines), reject_row[0] + 1)
            self.assertEqual(source.tell(), lines[-1][1])
        return bytes(pixels)

    def test_main_matches_full_decode_without_using_exif_thumbnail(self):
        data = self.photo
        output = self.decode(data)
        self.assertEqual(output, self.decode(data, limit=53))
        with Image.open(io.BytesIO(data)) as image:
            thumb = image.getexif().get_ifd(-1)
            start, length = 12 + thumb[513], thumb[514]
            reference = image.resize((WIDTH, HEIGHT), Image.Resampling.BOX)
        damaged = data[:start] + bytes(length) + data[start + length:]
        self.assertEqual(output, self.decode(damaged))
        end = 4 + struct.unpack_from('>H', data, 4)[0]
        self.assertEqual(output, self.decode(data[:2] + data[end:]))
        errors = ImageStat.Stat(ImageChops.difference(reference, rgb_preview(output)))
        self.assertLess(max(errors.mean), 6)
        self.assertLessEqual(max(high for low, high in errors.extrema), 14)

    def test_both_luma_blocks_both_rows_and_packing(self):
        rgba = self.decode(self.blocks)
        argb = self.decode(self.blocks, argb=True)
        words = struct.unpack(f'<{WIDTH * HEIGHT}H', rgba)
        self.assertTrue(all(word & 15 == 15 for word in words))
        self.assertEqual(struct.unpack(f'<{WIDTH * HEIGHT}H', argb), tuple(0xf000 | word >> 4 for word in words))
        self.assertEqual([words[column] for column in (0, 30, 105, 180, 255, 330)],
                         [0x777f, 0xf00f, 0x0f0f, 0x00ff, 0xffff, 0x000f])
        with Image.open(io.BytesIO(self.blocks)) as image:
            reference = image.resize((WIDTH, HEIGHT), Image.Resampling.BOX)
            red, green, blue = ((value + 8) // 17 for value in reference.getpixel((30, 1)))
            self.assertEqual(words[WIDTH + 30], red << 12 | green << 8 | blue << 4 | 15)
            errors = ImageStat.Stat(ImageChops.difference(reference, rgb_preview(rgba)))
            self.assertLessEqual(max(high for low, high in errors.extrema), 9)
        self.assertEqual(words[-1], 0x0fff)

    def test_reject_wrong_formats_and_corrupt_headers(self):
        data = self.photo
        quant = 4 + struct.unpack_from('>H', data, 4)[0]
        tables = data.index(b'\xff\xc4', quant)
        header = data.index(b'\xff\xc0', tables)
        scan = data.index(b'\xff\xda', header)
        orientation = data.index(struct.pack('<HHI', 0x112, 3, 1)) + 8
        for offset, value in [(0, 0), (4, 0xff), (orientation, 6), (quant + 5, 0), (quant + 69, 0),
                              (tables + 4, 2), (tables + 5, 0xff), (header + 1, 0xc2), (header + 5, 0x0f),
                              (header + 7, 0x16), (header + 11, 0x22), (scan + 6, 0x11)]:
            with self.subTest(offset=offset):
                self.assertFalse(self.decode(data[:offset] + bytes([value]) + data[offset + 1:], expected=0))
        self.assertFalse(self.decode(self.original, expected=0))
        payload = data[tables + 4:header]
        split = marker(0xc4, payload[:15]) + marker(0xc4, payload[15:])
        self.assertFalse(self.decode(data[:tables] + split + data[header:], expected=0))

    def test_scan_truncation_invalid_markers_and_exact_end(self):
        data = self.photo
        for broken in (data[:4100], data[:len(data) // 2], data[:-1], data[:-2] + b'\xff\xd8',
                       data + b'\0', data + data, data[:12000] + b'\xff\xd0' + data[12002:]):
            with self.subTest(size=len(broken)):
                self.assertLess(len(self.decode(broken, expected=0)), WIDTH * HEIGHT * 2)

    def test_picture_and_preview_reject_dequantized_dc_overflow(self):
        for offset in (5, 70):
            with self.subTest(quantizer=offset):
                source = bytearray(self.original)
                source[source.index(b'\xff\xdb', source.index(b'MPF\0')) + offset] = 255
                with self.assertRaisesRegex(AssertionError, 'Failed to build standalone picture fixture'):
                    make_picture(self.codecs[0], bytes(source))
                saved = bytearray(self.photo)
                main = 4 + struct.unpack_from('>H', saved, 4)[0]
                saved[main + offset] = 255
                self.decode(bytes(saved), expected=0)

    def test_callback_failures_cancel_immediately_and_allow_reuse(self):
        expected = self.decode(self.photo)
        for failure in [(1, -1), (2, BLOCK + 1), (12, 0)]:
            self.decode(self.photo, reject_read=failure, expected=0)
        for failure in [(0, 0), (30, -1), (HEIGHT - 1, 2)]:
            self.decode(self.photo, reject_row=failure, expected=0)
        self.assertEqual(self.decode(self.photo), expected)

    def test_input_and_scratch_guards(self):
        self.assertTrue(0 < self.capacity <= LIMIT)
        calls = []
        read = CHUNK(lambda *args: calls.append(args) or -1)
        row = ROW(lambda *args: calls.append(args) or 0)
        function = self.codecs[0].photo_scope_239_preview
        before = self.workspace.raw
        for memory, capacity, size in [(None, self.capacity, 80), (self.workspace, self.capacity - 1, 80),
                                       (ctypes.byref(self.workspace, 1), self.capacity, 80),
                                       (self.workspace, self.capacity, 3), (self.workspace, self.capacity, 67108865)]:
            self.assertEqual(function(memory, capacity, size, read, row, None), 0)
        self.assertEqual(function(self.workspace, self.capacity, 80, CHUNK(), row, None), 0)
        self.assertEqual(function(self.workspace, self.capacity, 80, read, ROW(), None), 0)
        self.assertEqual(self.workspace.raw, before)
        self.assertFalse(calls)

    @unittest.skipUnless(shutil.which('arm-linux-gnueabihf-gcc') and shutil.which('arm-linux-gnueabihf-ld'),
                         'ARM cross compiler unavailable')
    def test_freestanding_arm_matches_host(self):
        try:
            import unicorn
            import elftools
        except ImportError:
            self.skipTest('ARM execution libraries unavailable')
        binary = self.root / 'preview.elf'
        obj = binary.with_suffix('.o')
        subprocess.run(['arm-linux-gnueabihf-gcc', *FLAGS, '-Os', '-ffreestanding', '-fno-builtin',
                        '-mthumb', '-mcpu=cortex-a5', '-mfpu=vfpv3-d16', '-mfloat-abi=softfp',
                        '-c', str(PREVIEW), '-o', str(obj)], check=True)
        subprocess.run(['arm-linux-gnueabihf-ld', '--gc-sections', '-Ttext=0x10000', '-e', 'photo_scope_239_preview',
                        '-u', 'photo_scope_239_preview_bytes', str(obj), '-o', str(binary)], check=True)
        output, capacity, stack = execute_preview_arm(binary, self.photo)
        self.assertLessEqual(capacity, LIMIT)
        self.assertLessEqual(stack, 1024)
        self.assertEqual(output, self.decode(self.photo))
