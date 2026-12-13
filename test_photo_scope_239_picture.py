import ctypes
import io
from pathlib import Path
import random
import shutil
import struct
import subprocess
import tempfile
import unittest

from PIL import Image, ImageChops, ImageStat

from integration.tools.photo_scope_239_stream import BLOCK, CHUNK
from test_photo_scope_239_stream import FLAGS, ROOT, entry, frame


PICTURE = ROOT / 'integration/tools/photo_scope_239_picture.c'
LIMIT = 60 * 1024
TIFF = 12
DATE = b'2026:12:13 09:35:01\0'
LENS = b'E 35mm F1.8 OSS\0'


def directory(items, following=0):
    return struct.pack('<H', len(items)) + b''.join(items) + struct.pack('<I', following)


def with_thumbnail(source, height, rows=120, jpeg=None):
    if jpeg is None:
        with Image.open(io.BytesIO(source)) as original:
            active = 90 if height == 3376 else 107
            small = Image.new('RGB', (160, rows))
            small.paste(original.resize((160, active), Image.Resampling.BOX), (0, (rows - active) // 2))
        encoded = io.BytesIO()
        small.save(encoded, format='JPEG', subsampling=1, quality=92)
        jpeg = encoded.getvalue()
    limit = 4 + struct.unpack_from('>H', source, 4)[0]
    data = bytearray(source)
    tiff = memoryview(data)[TIFF:limit]
    tiff[8:] = bytes(len(tiff) - 8)
    start = (len(tiff) - len(jpeg)) & ~1
    thumb = start - 96
    root = directory([
        entry(0x010f, 2, 5, 800), entry(0x0110, 2, 10, 810), entry(0x0112, 3, 1, 1),
        entry(0x011a, 5, 1, 820), entry(0x011b, 5, 1, 820), entry(0x0128, 3, 1, 2),
        entry(0x0132, 2, 20, 840), entry(0x0213, 3, 1, 2), entry(0x8769, 4, 1, 256),
        entry(0x8825, 4, 1, 1776)], thumb)
    details = directory([
        entry(0x829a, 5, 1, 860), entry(0x829d, 5, 1, 868), entry(0x8827, 3, 1, 640),
        entry(0x9003, 2, 20, 840), entry(0x9004, 2, 20, 840), entry(0x9011, 2, 7, 900),
        entry(0x9204, 10, 1, 876), entry(0x920a, 5, 1, 884), entry(0x927c, 7, 14000, 1200),
        entry(0xa001, 3, 1, 1), entry(0xa002, 4, 1, 6000), entry(0xa003, 4, 1, height),
        entry(0xa434, 2, len(LENS), thumb - 64)])
    preview = directory([entry(0x0103, 3, 1, 6), entry(0x0112, 3, 1, 1),
                         entry(0x0201, 4, 1, start), entry(0x0202, 4, 1, len(jpeg))])
    for offset, payload in [(8, root), (256, details), (800, b'SONY\0'), (810, b'ILCE-6400\0'),
                            (820, struct.pack('<II', 350, 1)), (840, DATE), (900, b'+08:00\0'),
                            (860, struct.pack('<8i', 1, 250, 18, 10, -1, 3, 35, 1)),
                            (1200, b'private-maker-note'), (thumb - 64, LENS), (thumb, preview), (start, jpeg)]:
        tiff[offset:offset + len(payload)] = payload
    return bytes(data)


def thumbnail_bytes(image):
    info = image.getexif().get_ifd(-1)
    start, length = info[0x0201], info[0x0202]
    tiff = image.info['exif'][6:]
    if start < 8 or start + length > len(tiff):
        raise AssertionError('Invalid thumbnail span')
    return tiff[start:start + length]


def execute_picture_arm(binary, data):
    import unicorn
    from unicorn import arm_const as arm
    from elftools.elf.elffile import ELFFile

    machine = unicorn.Uc(unicorn.UC_ARCH_ARM, unicorn.UC_MODE_THUMB)
    with binary.open('rb') as handle:
        elf = ELFFile(handle)
        symbols = {symbol.name: symbol['st_value'] for symbol in elf.get_section_by_name('.symtab').iter_symbols()}
        for segment in elf.iter_segments():
            if segment['p_type'] == 'PT_LOAD':
                base = segment['p_vaddr']
                machine.mem_map(base, (segment['p_memsz'] + 4095) & ~4095, unicorn.UC_PROT_READ | unicorn.UC_PROT_EXEC)
                machine.mem_write(base, segment.data())
    workspace, stack, read, write, stop = 0x40000, 0x60000, 0x80000, 0x80004, 0x80100
    machine.mem_map(read, 4096, unicorn.UC_PROT_READ | unicorn.UC_PROT_EXEC)
    machine.mem_write(read, b'\x70\x47\0\0\x70\x47')
    machine.reg_write(arm.UC_ARM_REG_LR, stop | 1)
    machine.emu_start(symbols['photo_scope_239_picture_bytes'], stop, timeout=1000000)
    capacity = machine.reg_read(arm.UC_ARM_REG_R0)
    if not 0 < capacity <= LIMIT:
        raise AssertionError('Unexpected picture workspace size')
    machine.mem_map(workspace, LIMIT, unicorn.UC_PROT_READ | unicorn.UC_PROT_WRITE)
    machine.mem_write(workspace, b'\xa5' * LIMIT)
    machine.mem_map(stack, 4096, unicorn.UC_PROT_READ | unicorn.UC_PROT_WRITE)
    top = stack + 4096 - 8
    machine.mem_write(stack, b'\xa5' * (top - stack))
    machine.mem_write(top, struct.pack('<II', write | 1, 123))
    for register, value in ((arm.UC_ARM_REG_R0, workspace), (arm.UC_ARM_REG_R1, capacity),
                            (arm.UC_ARM_REG_R2, len(data)), (arm.UC_ARM_REG_R3, read | 1),
                            (arm.UC_ARM_REG_SP, top), (arm.UC_ARM_REG_LR, stop | 1)):
        machine.reg_write(register, value)
    source, output = io.BytesIO(data), io.BytesIO()

    def transfer(cpu, address, size, context):
        buffer = cpu.reg_read(arm.UC_ARM_REG_R1)
        length = cpu.reg_read(arm.UC_ARM_REG_R2)
        if cpu.reg_read(arm.UC_ARM_REG_R0) != 123 or not 0 < length <= BLOCK or not (
                workspace <= buffer <= workspace + capacity - length):
            raise AssertionError('Invalid ARM callback')
        if address == read:
            chunk = source.read(length)
            if len(chunk) != length:
                raise AssertionError('ARM overread')
            cpu.mem_write(buffer, chunk)
        elif address == write:
            output.write(cpu.mem_read(buffer, length))
        else:
            raise AssertionError('Unexpected callback')
        cpu.reg_write(arm.UC_ARM_REG_R0, length)

    machine.hook_add(unicorn.UC_HOOK_CODE, transfer, begin=read, end=write)
    machine.emu_start(symbols['photo_scope_239_picture'], stop, timeout=90000000)
    if machine.reg_read(arm.UC_ARM_REG_PC) != stop or machine.reg_read(arm.UC_ARM_REG_SP) != top:
        raise AssertionError('ARM did not return cleanly')
    if machine.mem_read(workspace + capacity, LIMIT - capacity) != b'\xa5' * (LIMIT - capacity):
        raise AssertionError('ARM workspace overrun')
    if source.tell() != len(data) or machine.reg_read(arm.UC_ARM_REG_R0) != output.tell() or not output.tell():
        raise AssertionError('Incomplete ARM transfer')
    stack_used = len(machine.mem_read(stack, top - stack).lstrip(b'\xa5'))
    return output.getvalue(), capacity, stack_used


@unittest.skipUnless(shutil.which('cc'), 'C compiler unavailable')
class PictureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.root = Path(temporary.name)
        library = cls.root / 'picture.so'
        subprocess.run(['cc', *FLAGS, '-O2', '-fPIC', '-fvisibility=hidden', '-shared', '-Wl,--gc-sections',
                        '-Wl,-z,defs', str(PICTURE), '-o', str(library)], check=True)
        cls.codec = ctypes.CDLL(str(library))
        for function in (cls.codec.photo_scope_239_picture, cls.codec.photo_scope_239_stream):
            function.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, CHUNK, CHUNK, ctypes.c_void_p]
            function.restype = ctypes.c_int
        cls.capacity = cls.codec.photo_scope_239_picture_bytes()
        cls.workspace = ctypes.create_string_buffer(cls.capacity + 16)
        ctypes.memset(cls.workspace, 0xa5, len(cls.workspace))
        cls.bare = {height: frame(height) for height in (3376, 4000)}
        cls.frames = {height: with_thumbnail(data, height) for height, data in cls.bare.items()}

    def run_codec(self, data, stream=False, limit=BLOCK, fail=None):
        source, output = io.BytesIO(data), io.BytesIO()
        calls = {'read': 0, 'write': 0}
        errors = []
        base = ctypes.addressof(self.workspace)

        def transfer(context, buffer, length, mode):
            calls[mode] += 1
            if context != 123 or not 0 < length <= BLOCK or not base <= buffer <= base + self.capacity - length:
                errors.append((context, buffer, length))
                return -1
            if fail and (mode, calls[mode]) == fail[:2]:
                return length + fail[2] if fail[2] else 0
            if mode == 'write':
                return output.write(ctypes.string_at(buffer, length))
            chunk = source.read(min(length, limit))
            ctypes.memmove(buffer, chunk, len(chunk))
            return len(chunk)

        read = CHUNK(lambda *args: transfer(*args, 'read'))
        write = CHUNK(lambda *args: transfer(*args, 'write'))
        function = self.codec.photo_scope_239_stream if stream else self.codec.photo_scope_239_picture
        result = function(self.workspace, self.capacity, len(data), read, write, 123)
        self.assertFalse(errors)
        self.assertEqual(self.workspace.raw[self.capacity:], b'\xa5' * 16)
        if fail:
            self.assertEqual(calls[fail[0]], fail[1])
        if result > 0:
            self.assertEqual((source.tell(), output.tell()), (len(data), result))
            self.assertLessEqual(result, len(data))
        return result, output.getvalue()

    def convert(self, data, **options):
        result, output = self.run_codec(data, **options)
        self.assertGreater(result, 0)
        return output

    def test_main_and_thumbnail_decode_both_aspects(self):
        for height, data in self.frames.items():
            with self.subTest(height=height):
                saved = self.convert(data)
                self.assertEqual(self.convert(data, limit=71), saved)
                end = 4 + struct.unpack_from('>H', saved, 4)[0]
                self.assertEqual(saved[:4], b'\xff\xd8\xff\xe1')
                self.assertEqual(saved[:2] + saved[end:], self.convert(data, stream=True))
                with Image.open(io.BytesIO(data)) as original, Image.open(io.BytesIO(saved)) as image:
                    self.assertEqual((image.format, image.size), ('JPEG', (6000, 2512)))
                    top = (height - 2512) // 2
                    center = original.crop((0, top, 6000, top + 2512))
                    self.assertIsNone(ImageChops.difference(center, image).getbbox())
                    self.assertNotIn('mp', image.info)
                    self.assertNotIn('xmp', image.info)
                    thumb = image.getexif().get_ifd(-1)
                    self.assertEqual((thumb[0x100], thumb[0x101], thumb[0x103], thumb[0x112]), (160, 67, 6, 1))
                    self.assertEqual(thumb[513] + thumb[514], len(image.info['exif']) - 6)
                    with Image.open(io.BytesIO(thumbnail_bytes(original))) as full, \
                            Image.open(io.BytesIO(thumbnail_bytes(image))) as small:
                        self.assertEqual(small.size, (160, 67))
                        centered = full.crop((0, 26, 160, 93))
                        error = ImageStat.Stat(ImageChops.difference(centered, small)).mean
                        self.assertLess(max(error), 2, error)
                        reference = image.resize(small.size, Image.Resampling.BOX)
                        error = ImageStat.Stat(ImageChops.difference(reference, small)).mean
                        self.assertLess(max(error), 6, error)

    def test_unpadded_thumbnails(self):
        for height, rows in [(3376, 90), (4000, 107)]:
            with self.subTest(height=height):
                saved = self.convert(with_thumbnail(self.bare[height], height, rows))
                with Image.open(io.BytesIO(saved)) as image, Image.open(io.BytesIO(thumbnail_bytes(image))) as small:
                    self.assertEqual(small.size, (160, 67))
                    reference = image.resize(small.size, Image.Resampling.BOX)
                    error = ImageStat.Stat(ImageChops.difference(reference, small)).mean
                    self.assertLess(max(error), 6, error)

    def test_multiblock_thumbnail_and_bounded_fallback(self):
        noise = Image.frombytes('RGB', (160, 120), random.Random(460).randbytes(160 * 120 * 3))
        encoded = io.BytesIO()
        noise.save(encoded, format='JPEG', subsampling=1, quality=90)
        jpeg = encoded.getvalue()
        data = with_thumbnail(self.bare[3376], 3376, jpeg=jpeg)
        saved = self.convert(data, limit=31)
        with Image.open(io.BytesIO(saved)) as image:
            small = thumbnail_bytes(image)
            self.assertGreater(len(small), BLOCK)
            with Image.open(io.BytesIO(small)) as decoded:
                decoded.load()
                self.assertEqual(decoded.size, (160, 67))
        self.assertLess(self.run_codec(data, fail=('write', 3, -1))[0], 0)
        for unsupported in (jpeg + bytes(BLOCK // 2), jpeg.replace(b'\xff\xc0', b'\xff\xc2', 1)):
            data = with_thumbnail(self.bare[3376], 3376, jpeg=unsupported)
            with Image.open(io.BytesIO(self.convert(data))) as image:
                self.assertFalse(image.getexif().get_ifd(-1))
                self.assertEqual(image.getexif().get_ifd(0x8769)[0xa003], 2512)

    def test_selective_exif_relocated_and_private_tags_omitted(self):
        data = self.frames[4000]
        saved = self.convert(data)
        with Image.open(io.BytesIO(data)) as original, Image.open(io.BytesIO(saved)) as image:
            source, exif = original.getexif(), image.getexif()
            for tag in (0x10f, 0x110, 0x112, 0x11a, 0x11b, 0x128, 0x132, 0x213):
                self.assertEqual(exif[tag], source[tag])
            details = exif.get_ifd(0x8769)
            for tag in (0x829a, 0x829d, 0x8827, 0x9003, 0x9004, 0x9011, 0x9204, 0x920a, 0xa434):
                self.assertEqual(details[tag], source.get_ifd(0x8769)[tag])
            self.assertEqual((exif[0x100], exif[0x101], exif[0x112]), (6000, 2512, 1))
            self.assertEqual((details[0xa002], details[0xa003], details[0xa001]), (6000, 2512, 1))
            self.assertEqual((details[0x9000], details[0x9101], details[0xa000]),
                             (b'0231', b'\x01\x02\x03\x00', b'0100'))
            self.assertNotIn(0x8825, exif)
            self.assertNotIn(0x927c, details)
            self.assertNotIn(b'private-maker-note', saved)

    def test_optional_fields_and_missing_or_broken_preview(self):
        self.convert(self.frames[3376])
        data = self.frames[4000]
        thumb = struct.unpack_from('<I', data, TIFF + 8 + 2 + 10 * 12)[0]
        start = struct.unpack_from('<I', data, TIFF + thumb + 34)[0]
        for offset, replacement in [(thumb + 22, 6), (thumb + 34, 0xffffffff), (thumb + 46, 0xffffffff),
                                    (start, 0), (start + 700, 0xd9ff), (thumb, 0xffff)]:
            with self.subTest(offset=offset):
                broken = bytearray(data)
                struct.pack_into('<I', broken, TIFF + offset, replacement)
                saved = self.convert(bytes(broken))
                with Image.open(io.BytesIO(saved)) as image:
                    self.assertFalse(image.getexif().get_ifd(-1))
                    self.assertEqual(image.getexif().get_ifd(0x8769)[0xa003], 2512)
                    self.assertNotIn(b'\xff\xd8', image.info['exif'])
        with Image.open(io.BytesIO(self.convert(self.bare[3376]))) as image:
            self.assertFalse(image.getexif().get_ifd(-1))
            self.assertEqual(image.getexif()[0x110], 'ILCE-6400')
        broken = bytearray(data)
        struct.pack_into('<I', broken, TIFF + 864, 0)
        struct.pack_into('<I', broken, TIFF + 256 + 10 + 12 * 12, 0xfffffff8)
        with Image.open(io.BytesIO(self.convert(bytes(broken)))) as image:
            details = image.getexif().get_ifd(0x8769)
            self.assertNotIn(0x829a, details)
            self.assertNotIn(0xa434, details)
            self.assertEqual(details[0x8827], 640)

    def test_io_validation_and_reuse_after_failure(self):
        self.assertLessEqual(self.capacity, LIMIT)
        calls = []
        callback = CHUNK(lambda *args: calls.append(args) or -1)
        for offset, size, length in [(0, self.capacity - 1, 100), (1, self.capacity, 100),
                                     (0, self.capacity, 3), (0, self.capacity, 67108865)]:
            self.assertEqual(self.codec.photo_scope_239_picture(ctypes.byref(self.workspace, offset), size, length,
                                                               callback, callback, None), -1)
        self.assertFalse(calls)
        data = self.frames[3376]
        expected = self.convert(data)
        for failure in [('read', 1, 0), ('read', 4, 1), ('read', 20, 0),
                        ('write', 1, -1), ('write', 2, -1), ('write', 3, 1)]:
            with self.subTest(failure=failure):
                self.assertLess(self.run_codec(data, fail=failure)[0], 0)
        for bad in (data[:-400], data[:-1] + b'\x01', data[:TIFF + 42] + b'\x06' + data[TIFF + 43:]):
            self.assertLess(self.run_codec(bad)[0], 0)
        self.assertEqual(self.convert(data), expected)

    @unittest.skipUnless(shutil.which('arm-linux-gnueabihf-gcc') and shutil.which('arm-linux-gnueabihf-ld'),
                         'ARM cross compiler unavailable')
    def test_freestanding_arm_matches_host(self):
        try:
            import unicorn
            import elftools
        except ImportError:
            self.skipTest('ARM execution libraries unavailable')
        binary = self.root / 'picture.elf'
        obj = binary.with_suffix('.o')
        subprocess.run(['arm-linux-gnueabihf-gcc', *FLAGS, '-Os', '-ffreestanding', '-fno-builtin',
                        '-mthumb', '-mcpu=cortex-a5', '-mfpu=vfpv3-d16', '-mfloat-abi=softfp',
                        '-c', str(PICTURE), '-o', str(obj)], check=True)
        subprocess.run(['arm-linux-gnueabihf-ld', '--gc-sections', '-Ttext=0x10000', '-e', 'photo_scope_239_picture',
                        '-u', 'photo_scope_239_picture_bytes', str(obj), '-o', str(binary)], check=True)
        for data in self.frames.values():
            output, capacity, stack = execute_picture_arm(binary, data)
            self.assertLessEqual(capacity, LIMIT)
            self.assertLessEqual(stack, 1024)
            self.assertEqual(output, self.convert(data))
