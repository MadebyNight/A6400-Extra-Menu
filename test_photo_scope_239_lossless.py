"""Lossless MCU-row cropping against libjpeg pixel decoding, including real Sony payloads."""

import ctypes
import io
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent


class Rect(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint32) for name in ('x', 'y', 'width', 'height')]


class Result(ctypes.Structure):
    _fields_ = [('bytes', ctypes.c_uint32), ('source_width', ctypes.c_uint32),
                ('source_height', ctypes.c_uint32), ('crop', Rect)]


class LosslessCropTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PIL import Image

        cls.Image = Image
        compiler = shutil.which('cc')
        if not compiler:
            raise unittest.SkipTest('Host C compiler unavailable')
        cls.temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temporary.cleanup)
        library = Path(cls.temporary.name) / 'lossless.so'
        subprocess.run([compiler, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror',
                        '-shared', '-fPIC', str(ROOT / 'v5-tab7/mods/photo_scope_239_geometry.c'),
                        str(ROOT / 'v5-tab7/mods/photo_scope_239_lossless.c'), '-o', str(library)], check=True)
        cls.library = ctypes.CDLL(str(library))
        cls.api = cls.library.photo_scope_239_lossless
        cls.api.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
                            ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(Result)]
        cls.api.restype = ctypes.c_int

    def encode(self, mode='RGB', subsampling=1, restart=0):
        image = self.Image.new(mode, (320, 240))
        image.putdata([((x * 31 + y * 7) % 256, (x * 5 + y * 13) % 256,
                        (x * 17 + y * 23) % 256) if mode == 'RGB' else (x * 31 + y * 7) % 256
                       for y in range(240) for x in range(320)])
        encoded = io.BytesIO()
        image.save(encoded, format='JPEG', quality=91, subsampling=subsampling,
                   restart_marker_blocks=restart)
        return encoded.getvalue()

    def crop(self, data, prefix=0, alignment=8, capacity=None):
        source = ctypes.create_string_buffer(data)
        output = ctypes.create_string_buffer(len(data) + 4096)
        result = Result()
        status = self.api(source, len(data), prefix, output,
                          len(output) if capacity is None else capacity, alignment, ctypes.byref(result))
        self.assertEqual(source.raw[:len(data)], data)
        return status, output.raw[:result.bytes], result

    def test_guide_receipt_checks_alpha_blending_on_bright_and_dark_backgrounds(self):
        sys.path.insert(0, str(ROOT / 'integration/tools'))
        try:
            from photo_scope_239_module_qemu import inspect_guides
        finally:
            sys.path.pop(0)
        image = self.Image.new('RGB', (640, 480))
        for x in range(640):
            value = x * 235 // 639
            image.paste((value, value, value), (x, 0, x + 1, 480))
        path = Path(self.temporary.name) / 'guides.png'
        image.save(path)
        self.assertFalse(inspect_guides(path)['visible'])
        for y in (106, 373):
            for x in range(640):
                background = image.getpixel((x, y))[0]
                mixed = (255 * 136 + background * 119) // 255
                image.putpixel((x, y), (mixed, mixed, mixed))
        image.save(path)
        self.assertTrue(inspect_guides(path, (106, 373), (10, 630))['visible'])
        self.assertFalse(inspect_guides(path)['visible'])

    def test_capture_receipt_requires_every_file_and_matching_preview_geometry(self):
        sys.path.insert(0, str(ROOT / 'integration/tools'))
        try:
            from photo_scope_239_module_qemu import verify_outputs
        finally:
            sys.path.pop(0)
        cropped = {'width': 6000, 'height': 2512, 'exif_size': [6000, 2512],
                   'frame_sizes': [[6000, 2512], [1616, 676]], 'thumbnail_size': [160, 67],
                   'preview_rgb_mae': [[1, 2, 3]]}
        stock = {'width': 6000, 'height': 4000, 'exif_size': [6000, 4000],
                 'frame_sizes': [[6000, 4000], [1616, 1080]], 'thumbnail_size': [160, 120],
                 'preview_rgb_mae': [[1, 2, 3]]}
        verify_outputs({'one': cropped, 'two': stock}, {'one': True, 'two': False})
        with self.assertRaises(ValueError):
            verify_outputs({'one': cropped}, {'one': True, 'two': False})
        for change in ({'frame_sizes': [[6000, 2512], [1616, 1080]]},
                       {'thumbnail_size': [160, 120]}, {'exif_size': [6000, 4000]},
                       {'preview_rgb_mae': []}, {'preview_rgb_mae': [[1, 9, 3]]}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                verify_outputs({'one': {**cropped, **change}}, {'one': True})

    def assert_pixels(self, source, output, result):
        from PIL import ImageChops

        original = self.Image.open(io.BytesIO(source))
        original.load()
        actual = self.Image.open(io.BytesIO(output))
        actual.load()
        self.assertEqual(actual.size, (result.crop.width, result.crop.height))
        expected = original.crop((0, result.crop.y, original.width, result.crop.y + actual.height))
        # Chroma upsampling uses adjacent MCU rows at a new boundary. Interior pixels must match exactly.
        region = (0, 2, actual.width, actual.height - 2)
        self.assertIsNone(ImageChops.difference(expected.crop(region), actual.crop(region)).getbbox())

    def test_coefficients_preserve_decoded_pixels_for_sampling_and_restart_boundaries(self):
        for mode, sampling in [('L', 0), ('RGB', 0), ('RGB', 1), ('RGB', 2)]:
            for restart in (0, 7, 40):
                with self.subTest(mode=mode, sampling=sampling, restart=restart):
                    data = self.encode(mode, sampling, restart)
                    status, output, result = self.crop(data)
                    self.assertEqual(status, 1)
                    self.assert_pixels(data, output, result)

    def test_sony_main_without_soi_and_reserved_screennail_prefix(self):
        data = self.encode()
        for prefix in (0, 0xA4):
            with self.subTest(prefix=prefix):
                source = bytes(prefix) + data[2:]
                status, output, result = self.crop(source, prefix, 1)
                self.assertEqual(status, 1)
                self.assertEqual(output[:prefix], bytes(prefix))
                self.assert_pixels(data, b'\xff\xd8' + output[prefix:], result)

    def test_truncated_stream_bad_header_small_output_and_aliases_are_rejected(self):
        data = self.encode()
        for malformed in (data[:200], data[:-10], data[:-2], data.replace(b'\xff\xc0', b'\xff\xc2', 1)):
            self.assertEqual(self.crop(malformed)[0], 0)
        self.assertEqual(self.crop(data, capacity=64)[0], 0)
        self.assertEqual(self.crop(data, prefix=1)[0], 0)
        source = ctypes.create_string_buffer(data)
        result = Result(123, 456, 789, Rect(1, 2, 3, 4))
        before = bytes(result)
        self.assertEqual(self.api(source, len(data), 0, source, len(source), 8, ctypes.byref(result)), 0)
        self.assertEqual(bytes(result), before)

    def test_native_playback_scales_output_before_checking_the_pitch(self):
        firmware = os.environ.get('A6400_SCOPE_FIRMWARE_ROOT')
        if not firmware:
            self.skipTest('Fixed firmware input unavailable')
        import hashlib
        import unicorn
        from unicorn import arm_const as arm

        path = Path(firmware) / '0700_part_image/dev/nflasha3_unpacked/av-cam.bin'
        image = path.read_bytes()
        self.assertEqual(hashlib.sha256(image).hexdigest(),
                         '90d515cfec8b936f1ba9a69dcac462816b880297752a652474d67c4bba39125e')
        base = 0x635C6000
        machine = unicorn.Uc(unicorn.UC_ARCH_ARM, unicorn.UC_MODE_THUMB)
        machine.mem_map(base, (len(image) + 4095) & ~4095)
        machine.mem_write(base, image)
        machine.mem_map(0x200000, 0x10000)
        machine.mem_map(0x300000, 0x10000)
        # Actual dgis_jpeg_decode output-size cases, including its own division
        # helpers. The hardware descriptor retains the unscaled source geometry.
        for scale, start in ((0, 0x639FA5BC), (1, 0x639FA5C0), (2, 0x639FA548), (3, 0x639FA54C)):
            with self.subTest(scale=scale):
                info = bytearray(0x100)
                struct.pack_into('<2H', info, 0x2C, 375, 2512)
                machine.mem_write(0x200000, bytes(info))
                machine.reg_write(arm.UC_ARM_REG_R7, 0x200000)
                machine.reg_write(arm.UC_ARM_REG_SP, 0x30F000)
                machine.emu_start(start | 1, 0x639FA5F6, count=10000)
                self.assertEqual(machine.reg_read(arm.UC_ARM_REG_PC), 0x639FA5F6)
                self.assertEqual(machine.reg_read(arm.UC_ARM_REG_R9), 6000 >> scale)
                self.assertEqual(machine.reg_read(arm.UC_ARM_REG_R0), 2512 >> scale)
                self.assertEqual(machine.reg_read(arm.UC_ARM_REG_SP), 0x30F000)

    def test_arm_abi_matches_host_without_neon_or_runtime_helpers(self):
        if not shutil.which('zig'):
            self.skipTest('ARM compiler unavailable')
        import unicorn
        from unicorn import arm_const as arm
        from elftools.elf.elffile import ELFFile
        from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB

        root = Path(self.temporary.name)
        linker = root / 'crop.ld'
        linker.write_text('ENTRY(photo_scope_239_lossless)\nSECTIONS { . = 0x10000; '
                          '.text : { *(.text*) *(.rodata*) } '
                          '/DISCARD/ : { *(.ARM.exidx*) *(.ARM.extab*) *(.comment*) *(.note*) } }\n')
        objects = []
        for name in ('photo_scope_239_geometry', 'photo_scope_239_lossless'):
            output = root / f'{name}.o'
            subprocess.run(['zig', 'cc', '-target', 'thumb-linux-gnueabi', '-mcpu=cortex_a5-neon',
                            '-mfloat-abi=softfp', '-mfpu=vfpv3-d16', '-Os', '-ffreestanding', '-fno-builtin',
                            '-nostdlib', '-fno-stack-protector', '-fno-unwind-tables',
                            '-fno-asynchronous-unwind-tables', '-c',
                            str(ROOT / f'v5-tab7/mods/{name}.c'), '-o', str(output)], check=True)
            objects.append(str(output))
        output = root / 'crop.elf'
        subprocess.run(['zig', 'ld.lld', '--build-id=none', '-T', str(linker), *objects,
                        '-o', str(output)], check=True)
        machine = unicorn.Uc(unicorn.UC_ARCH_ARM, unicorn.UC_MODE_THUMB)
        machine.mem_map(0x10000, 0x10000)
        with output.open('rb') as stream:
            elf = ELFFile(stream)
            symbols = list(elf.get_section_by_name('.symtab').iter_symbols())
            self.assertEqual([s.name for s in symbols if s.name and s['st_shndx'] == 'SHN_UNDEF'], [])
            function = next(s['st_value'] for s in symbols if s.name == 'photo_scope_239_lossless')
            text = elf.get_section_by_name('.text')
            machine.mem_write(text['sh_addr'], text.data())
            instructions = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
            instructions.skipdata = True
            self.assertFalse(any(i.mnemonic.startswith(('vld1', 'vst1', 'vld2', 'vst2'))
                                 or 'q0' in i.op_str for i in instructions.disasm(text.data(), text['sh_addr'])))
        machine.mem_map(0x200000, 0x100000)
        machine.mem_map(0x300000, 0x10000)
        machine.reg_write(arm.UC_ARM_REG_C1_C0_2, 0xF00000)
        machine.reg_write(arm.UC_ARM_REG_FPEXC, 0x40000000)
        image = self.Image.new('RGB', (64, 48))
        image.putdata([((x * 31 + y * 7) % 256, x * 3 % 256, y * 5 % 256)
                       for y in range(48) for x in range(64)])
        encoded = io.BytesIO()
        image.save(encoded, format='JPEG', quality=90, subsampling=1)
        source = encoded.getvalue()
        status, expected, result = self.crop(source)
        self.assertEqual(status, 1)
        stack, sentinel = 0x2FF000, 0x300000
        for data, expected_status in ((source, 1), (source[:-20], 0)):
            machine.mem_write(0x200000, data)
            machine.mem_write(stack, struct.pack('<3I', 0x10000, 8, 0x240000))
            for index, value in enumerate((0x200000, len(data), 0, 0x220000)):
                machine.reg_write(getattr(arm, f'UC_ARM_REG_R{index}'), value)
            for index in range(4, 12):
                machine.reg_write(getattr(arm, f'UC_ARM_REG_R{index}'), 0x70000000 + index)
            machine.reg_write(arm.UC_ARM_REG_SP, stack)
            machine.reg_write(arm.UC_ARM_REG_LR, sentinel | 1)
            machine.emu_start(function | 1, sentinel, count=4000000)
            self.assertEqual(machine.reg_read(arm.UC_ARM_REG_PC), sentinel)
            self.assertEqual(machine.reg_read(arm.UC_ARM_REG_R0), expected_status)
            self.assertEqual(machine.reg_read(arm.UC_ARM_REG_SP), stack)
            self.assertEqual([machine.reg_read(getattr(arm, f'UC_ARM_REG_R{i}')) for i in range(4, 12)],
                             [0x70000000 + i for i in range(4, 12)])
            if expected_status:
                self.assertEqual(bytes(machine.mem_read(0x240000, ctypes.sizeof(result))), bytes(result))
                self.assertEqual(bytes(machine.mem_read(0x220000, len(expected))), expected)

    def test_compiled_module_keeps_raw_intact_and_rolls_back_failed_remaps(self):
        if not shutil.which('zig'):
            self.skipTest('ARM compiler unavailable')
        import unicorn
        from unicorn import arm_const as arm
        from elftools.elf.elffile import ELFFile

        root = Path(self.temporary.name)
        objects = []
        for name in ('photo_scope_239', 'photo_scope_239_geometry', 'photo_scope_239_lossless',
                     'photo_scope_239_guides'):
            output = root / f'module-{name}.o'
            subprocess.run(['zig', 'cc', '-target', 'thumb-linux-gnueabi', '-mcpu=cortex_a5-neon',
                            '-mfloat-abi=softfp', '-mfpu=vfpv3-d16', '-Os', '-ffreestanding',
                            '-fno-builtin', '-nostdlib', '-fno-stack-protector', '-fno-unwind-tables',
                            '-fno-asynchronous-unwind-tables', '-fpie', '-fvisibility=hidden',
                            '-c', str(ROOT / f'v5-tab7/mods/{name}.c'), '-o', str(output)], check=True)
            objects.append(str(output))
        output = root / 'module.elf'
        subprocess.run(['zig', 'ld.lld', '--build-id=none', '-T', str(ROOT / 'v5-tab7/mlv2/mod_v2.ld'),
                        *objects, '-o', str(output)], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        with output.open('rb') as stream:
            elf = ELFFile(stream)
            symbols = {s.name: s['st_value'] for s in elf.get_section_by_name('.symtab').iter_symbols()}
            code = elf.get_section_by_name('.text').data()
        small = io.BytesIO()
        self.Image.open(io.BytesIO(self.encode())).resize((160, 120)).save(small, format='JPEG', quality=90)
        image = small.getvalue()
        main = image[2:]
        thumbnail = small.getvalue()
        preview = bytes(164) + image[2:]
        source_addresses = (0x400000, 0x500000, 0x600000)
        expected_crop = self.crop(main)[2].crop
        scenarios = [('success', None, None), ('default-off', None, None),
                     ('default-off-invalid-info', None, None),
                     ('raw-alias', None, None), ('jpeg-alias', None, None),
                     ('short-vma', None, None), ('readonly-vma', None, None),
                     ('executable-vma', None, None),
                     ('malformed', None, None), ('null-info', None, None),
                     ('unmapped-info', None, None), ('unaligned-info', None, None),
                     ('short-info', None, None), ('unmapped-exif', None, None),
                     ('unaligned-exif', None, None), ('exif-dimension-mismatch', None, None),
                     ('readonly-exif', None, None), ('unmapped-main', None, None),
                     ('unaligned-main', None, None), ('wrapping-main', None, None),
                     ('zero-main-size', None, None), ('oversized-main', None, None),
                     ('metadata-alias', None, None), ('raw-exif-alias', None, None),
                     ('maps-open-failure', None, None), ('maps-read-failure', None, None),
                     ('unsupported-library', None, None)]
        scenarios += [('mmap-failure', index, None) for index in range(3)]
        scenarios += [('allocation-failure', None, index) for index in range(3)]
        for scenario, fail_fixed, fail_allocation in scenarios:
            with self.subTest(scenario=scenario, fail_fixed=fail_fixed, fail_allocation=fail_allocation):
                machine = unicorn.Uc(unicorn.UC_ARCH_ARM, unicorn.UC_MODE_THUMB)
                machine.mem_map(0x10000, 0x10000)
                machine.mem_write(0x10000, code)
                machine.mem_map(0x200000, 0x20000)
                machine.mem_map(0x700000, 0x10000)
                machine.mem_map(0x800000, 0x10000)
                machine.reg_write(arm.UC_ARM_REG_C1_C0_2, 0xF00000)
                machine.reg_write(arm.UC_ARM_REG_FPEXC, 0x40000000)
                bss = 0x10000 + symbols['__smod_bss']
                machine.mem_write(bss, struct.pack('<I', not scenario.startswith('default-off')))
                info_address, exif_address = 0x200000, 0x202000
                info = bytearray(0xD48)
                struct.pack_into('<I', info, 0, exif_address)
                for index, data in enumerate((main, thumbnail, preview)):
                    machine.mem_map(source_addresses[index], 0x20000)
                    machine.mem_write(source_addresses[index], b'\x5a' * 0x20000)
                    machine.mem_write(source_addresses[index], data)
                    struct.pack_into('<2I', info, 0x90 + index * 16, source_addresses[index], len(data))
                raw = bytes((index * 31) % 256 for index in range(2000))
                machine.mem_write(0x700000, raw)
                struct.pack_into('<I', info, 0xC08, 0x203000)
                struct.pack_into('<2I', info, 0xC08 + 0xB0, 0x700000, len(raw))
                machine.mem_write(info_address, bytes(info))
                machine.mem_write(exif_address + 0x5C, struct.pack('<4I', 160, 120, 160, 120))
                if scenario == 'raw-alias':
                    struct.pack_into('<2I', info, 0xC08 + 0xB0, source_addresses[0], len(raw))
                elif scenario == 'jpeg-alias':
                    struct.pack_into('<I', info, 0xB0, source_addresses[0] + 0x2000)
                elif scenario == 'malformed':
                    machine.mem_write(source_addresses[2] + 164, b'\xff\xc2')
                elif scenario == 'unmapped-exif':
                    struct.pack_into('<I', info, 0, 0x300000)
                elif scenario == 'unaligned-exif':
                    struct.pack_into('<I', info, 0, exif_address + 1)
                elif scenario == 'exif-dimension-mismatch':
                    machine.mem_write(exif_address + 0x5C, struct.pack('<I', 161))
                elif scenario == 'unmapped-main':
                    struct.pack_into('<I', info, 0x90, 0x300000)
                elif scenario == 'unaligned-main':
                    struct.pack_into('<I', info, 0x90, source_addresses[0] + 1)
                elif scenario == 'wrapping-main':
                    struct.pack_into('<I', info, 0x90, 0xFFFFF000)
                elif scenario == 'zero-main-size':
                    struct.pack_into('<I', info, 0x94, 0)
                elif scenario == 'oversized-main':
                    struct.pack_into('<I', info, 0x94, 0x2000001)
                elif scenario == 'metadata-alias':
                    struct.pack_into('<I', info, 0xB0, exif_address)
                elif scenario == 'raw-exif-alias':
                    struct.pack_into('<I', info, 0xC08, source_addresses[2])
                machine.mem_write(info_address, bytes(info))
                originals = [bytes(machine.mem_read(address, 0x20000)) for address in source_addresses]
                original_exif = bytes(machine.mem_read(exif_address, 0x6C))
                info_end = info_address + (0xC00 if scenario == 'short-info' else 0x20000)
                if scenario == 'readonly-exif':
                    info_maps = (f'{info_address:08x}-{exif_address:08x} rw-p 00000000 00:00 0\n'
                                 f'{exif_address:08x}-{info_end:08x} r--p 00000000 00:00 0\n')
                else:
                    info_maps = f'{info_address:08x}-{info_end:08x} rw-p 00000000 00:00 0\n'
                permissions = {'readonly-vma': 'r--p', 'executable-vma': 'rwxp'}.get(scenario, 'rw-s')
                maps = (info_maps + ''.join(f'{address:08x}-{address + (4096 if scenario == "short-vma" else 0x20000):08x} '
                               f'{permissions} 00000000 00:00 0\n'
                               for address in source_addresses)).encode()
                maps_cursor = 0
                allocations = []
                fixed = []
                allocation_calls = []
                syscalls = []

                def syscall(vm, _number, _data):
                    nonlocal maps_cursor
                    number = vm.reg_read(arm.UC_ARM_REG_R7)
                    syscalls.append(number)
                    registers = [vm.reg_read(getattr(arm, f'UC_ARM_REG_R{i}')) for i in range(6)]
                    if number == 192:
                        address, size = registers[:2]
                        if address:
                            index = len(fixed)
                            fixed.append(address)
                            if index == fail_fixed:
                                vm.reg_write(arm.UC_ARM_REG_R0, 0xFFFFFFF4)
                                return
                            vm.mem_write(address, bytes(size))
                        else:
                            index = len(allocation_calls)
                            allocation_calls.append(size)
                            if index == fail_allocation:
                                vm.reg_write(arm.UC_ARM_REG_R0, 0xFFFFFFF4)
                                return
                            address = 0x1000000 + len(allocations) * 0x200000
                            vm.mem_map(address, size)
                            allocations.append((address, size))
                        vm.reg_write(arm.UC_ARM_REG_R0, address)
                    elif number == 91:
                        vm.mem_unmap(registers[0], registers[1])
                        allocations.remove((registers[0], registers[1]))
                        vm.reg_write(arm.UC_ARM_REG_R0, 0)
                    elif number == 5:
                        text = bytes(vm.mem_read(registers[0], 32)).split(b'\0')[0]
                        if text == b'/proc/self/maps' and scenario != 'maps-open-failure':
                            maps_cursor = 0
                            vm.reg_write(arm.UC_ARM_REG_R0, 9)
                        else:
                            vm.reg_write(arm.UC_ARM_REG_R0, 0xFFFFFFFE)
                    elif number == 3:
                        self.assertEqual(registers[0], 9)
                        if scenario == 'maps-read-failure':
                            vm.reg_write(arm.UC_ARM_REG_R0, 0xFFFFFFFB)
                            return
                        # Split lines across reads to exercise the VMA parser.
                        chunk = maps[maps_cursor:maps_cursor + min(29, registers[2])]
                        vm.mem_write(registers[1], chunk)
                        maps_cursor += len(chunk)
                        vm.reg_write(arm.UC_ARM_REG_R0, len(chunk))
                    elif number == 6:
                        self.assertEqual(registers[0], 9)
                        vm.reg_write(arm.UC_ARM_REG_R0, 0)
                    elif number == 39:
                        vm.reg_write(arm.UC_ARM_REG_R0, 0)
                    else:
                        raise AssertionError(f'Unexpected syscall {number}')

                machine.hook_add(unicorn.UC_HOOK_INTR, syscall)
                for call in range(2 if scenario == 'success' else 1):
                    if call:
                        # The stock writer reconstructs JpgInfo for its second pass.
                        machine.mem_write(info_address, bytes(info))
                        # OFF must finish an already-cropped file's second header pass.
                        machine.mem_write(bss, struct.pack('<I', 0))
                    argument = {'null-info': 0, 'default-off-invalid-info': 0,
                                'unmapped-info': 0x300000,
                                'unaligned-info': info_address + 1}.get(scenario, info_address)
                    machine.reg_write(arm.UC_ARM_REG_R0, argument)
                    machine.reg_write(arm.UC_ARM_REG_SP, 0x21F000)
                    machine.reg_write(arm.UC_ARM_REG_LR, 0x800001)
                    entry = 'photo_scope_239_on' if scenario == 'unsupported-library' else 'photo_scope_239_before_header'
                    machine.emu_start(0x10000 + symbols[entry], 0x800000,
                                      count=30000000)
                    self.assertEqual(machine.reg_read(arm.UC_ARM_REG_PC), 0x800000)
                    self.assertEqual(machine.reg_read(arm.UC_ARM_REG_SP), 0x21F000)
                    self.assertEqual(bytes(machine.mem_read(0x700000, len(raw))), raw)
                    self.assertEqual(allocations, [])
                    if scenario == 'unsupported-library':
                        self.assertEqual(machine.reg_read(arm.UC_ARM_REG_R0), 0xFFFFFFFF)
                        self.assertEqual(bytes(machine.mem_read(bss, 4)), bytes(4))
                    actual = bytes(machine.mem_read(info_address, len(info)))
                    if scenario == 'success':
                        self.assertEqual(struct.unpack('<I', machine.mem_read(exif_address + 0x60, 4))[0],
                                         expected_crop.height)
                        for index, data in enumerate((main, thumbnail, preview)):
                            size = struct.unpack_from('<I', actual, 0x94 + index * 16)[0]
                            cropped = bytes(machine.mem_read(source_addresses[index], size))
                            expected = self.crop(data, 164 if index == 2 else 0,
                                                 8 if index == 0 else 1)[1]
                            self.assertEqual(cropped, expected)
                    else:
                        self.assertEqual(actual, bytes(info))
                        self.assertEqual(bytes(machine.mem_read(exif_address, 0x6C)), original_exif)
                        for address, data in zip(source_addresses, originals):
                            self.assertEqual(bytes(machine.mem_read(address, len(data))), data)
                        if scenario != 'mmap-failure':
                            self.assertEqual(fixed, [])
                        if scenario.startswith('default-off'):
                            self.assertEqual(syscalls, [])

        # Run the actual LCD worker against a captured native viewport layout.
        machine = unicorn.Uc(unicorn.UC_ARCH_ARM, unicorn.UC_MODE_THUMB)
        machine.mem_map(0x10000, 0x10000)
        machine.mem_write(0x10000, code)
        machine.mem_map(0x200000, 0x20000)
        machine.mem_map(0x713C000, 0x2000)
        machine.mem_map(0x900000, 0x20000)
        machine.mem_map(0xA00000, 0xA0000)
        machine.mem_map(0xB00000, 0x10000)
        machine.reg_write(arm.UC_ARM_REG_C1_C0_2, 0xF00000)
        machine.reg_write(arm.UC_ARM_REG_FPEXC, 0x40000000)
        machine.mem_write(0x713CEAC, struct.pack('<I', 0xB00000))
        manager = [0] * 32
        manager[0], manager[8], manager[23] = 1, 0xB01000, 165
        machine.mem_write(0xB00000, struct.pack('<32I', *manager))
        machine.mem_write(0xB01000, struct.pack('<4I', 1, 0xB02000, 165, 0))
        machine.mem_write(0xB02000, struct.pack('<I', 0x15EC4D90))
        machine.mem_write(0x900000 + 0x1300, struct.pack('<I', 3))
        machine.mem_write(0x900000 + 0x1320, struct.pack('<4I', 0x23A80000, 1280, 0, 479))
        grid = [0] * 18
        grid[1], grid[2], grid[8], grid[10] = 0, 480, 50, 540
        machine.mem_write(0x910000 + 0xDC8 + 0x48, struct.pack('<18I', *grid))
        original = b'\x34\x12' * (640 * 480)
        machine.mem_write(0xA00000, original)
        bss = 0x10000 + symbols['__smod_bss']
        machine.mem_write(bss + 1024, struct.pack('<2I', 1, 1))
        ticks = []

        def guide_syscall(vm, _number, _data):
            number = vm.reg_read(arm.UC_ARM_REG_R7)
            if number == 5:
                vm.reg_write(arm.UC_ARM_REG_R0, 3)
            elif number == 192:
                physical = vm.reg_read(arm.UC_ARM_REG_R5) << 12
                vm.reg_write(arm.UC_ARM_REG_R0,
                             {0xF3440000: 0x900000, 0x041C2000: 0x910000, 0x23A80000: 0xA00000}[physical])
            elif number == 162:
                ticks.append(vm.reg_read(arm.UC_ARM_REG_PC))
                vm.reg_write(arm.UC_ARM_REG_R0, 0)
                vm.emu_stop()
            else:
                raise AssertionError(f'Unexpected guide syscall {number}')

        machine.hook_add(unicorn.UC_HOOK_INTR, guide_syscall)
        machine.reg_write(arm.UC_ARM_REG_R0, 0)
        machine.reg_write(arm.UC_ARM_REG_SP, 0x21F000)
        machine.emu_start(0x10000 + symbols['guide_worker'], 0x800000, count=1000000)
        self.assertEqual(len(ticks), 1)
        expected = bytearray(original)
        for y in (89, 390):
            expected[(y * 640 + 50) * 2:(y * 640 + 590) * 2] = b'\xf8\xff' * 540
        self.assertEqual(bytes(machine.mem_read(0xA00000, len(original))), bytes(expected))
        # Foreground menu/movie views suppress the guides and restore only owned pixels.
        machine.mem_write(0xB02000, struct.pack('<I', 0x12345678))
        machine.emu_start(ticks[-1] | 1, 0x800000, count=1000000)
        self.assertEqual(len(ticks), 2)
        self.assertEqual(bytes(machine.mem_read(0xA00000, len(original))), original)
        machine.mem_write(0xB02000, struct.pack('<I', 0x15EC4D90))
        grid[1], grid[2], grid[8], grid[10] = 43, 682, 0, 1024
        machine.mem_write(0x910000 + 0xDC8 + 0x48, struct.pack('<18I', *grid))
        machine.emu_start(ticks[-1] | 1, 0x800000, count=1000000)
        self.assertEqual(len(ticks), 3)
        expected = bytearray(original)
        for y in (106, 373):
            expected[y * 640 * 2:(y + 1) * 640 * 2] = b'\xf8\xff' * 640
        self.assertEqual(bytes(machine.mem_read(0xA00000, len(original))), bytes(expected))
        machine.mem_write(bss + 1024, struct.pack('<I', 0))
        machine.emu_start(ticks[-1] | 1, 0x800000, count=1000000)
        self.assertEqual(len(ticks), 4)
        self.assertEqual(bytes(machine.mem_read(0xA00000, len(original))), original)
        machine.mem_write(bss + 1024, struct.pack('<I', 1))
        for x, y, width, height, physical in ((0xFFFFFF00, 43, 1024, 682, 0x23A80000),
                                              (0, 0xFFFFFF00, 1024, 682, 0x23A80000),
                                              (0, 0, 0xFFFFFF00, 480, 0x23A80000),
                                              (0, 0, 640, 0xFFFFFF00, 0x23A80000),
                                              (0, 43, 1024, 682, 0xFFFF0000)):
            with self.subTest(invalid_viewport=(x, y, width, height, physical)):
                grid[1], grid[2], grid[8], grid[10] = y, height, x, width
                machine.mem_write(0x910000 + 0xDC8 + 0x48, struct.pack('<18I', *grid))
                machine.mem_write(0x900000 + 0x1320, struct.pack('<I', physical))
                machine.emu_start(ticks[-1] | 1, 0x800000, count=1000000)
                self.assertEqual(bytes(machine.mem_read(0xA00000, len(original))), original)

    def test_loader_reports_rejected_photo_lifecycle_as_error(self):
        if not shutil.which('zig'):
            self.skipTest('ARM compiler unavailable')
        import unicorn
        from unicorn import arm_const as arm
        from elftools.elf.elffile import ELFFile

        root = Path(self.temporary.name)
        wrapper = root / 'photo-lifecycle.c'
        wrapper.write_text('#include "core_qemu.c"\n'
                           'int check_photo_lifecycle(int label) {\n'
                           '    Mod mod;\n'
                           '    volatile unsigned char *zero = (volatile unsigned char *)&mod;\n'
                           '    for (unsigned i = 0; i < sizeof(mod); ++i) zero[i] = 0;\n'
                           '    mod.kind = label == 3 ? KIND_V1 : KIND_V2; mod.addr = 0x400000;\n'
                           '    if (label == 3) mod.flags = SMOD_V1_FLAG_LIFECYCLE;\n'
                           '    mod.code_size = 0x1000; mod.map_size = 0x2000;\n'
                           '    const char *name = label == 0 ? "超宽幅" :\n'
                           '                       label == 1 ? "照片 2.39:1" :\n'
                           '                       label == 4 ? "視頻寬銀幕" : "OtherMod";\n'
                           '    for (unsigned i = 0; name[i]; ++i) mod.name[i] = name[i];\n'
                           '    int started = start_lifecycle(&mod, 1);\n'
                           '    return started | mod.enabled << 1 | mod.invalid << 2 | mod.off_called << 3;\n'
                           '}\n', encoding='utf-8')
        output = root / 'photo-lifecycle.elf'
        object_file = root / 'photo-lifecycle.o'
        compilation = subprocess.run(['zig', 'cc', '-target', 'thumb-linux-gnueabi', '-mcpu=cortex_a5-neon',
                        '-mfloat-abi=softfp', '-mfpu=vfpv3-d16', '-Os', '-ffreestanding', '-fpie',
                        '-fvisibility=hidden', '-Xclang', '-target-feature', '-Xclang', '+no-movt',
                        '-fno-builtin', '-nostdlib', '-fno-stack-protector', '-fno-unwind-tables',
                        '-fno-asynchronous-unwind-tables', '-I', str(ROOT / 'v5-tab7/mlv2'),
                        '-I', str(ROOT / 'v5-tab7/mods'),
                        '-c', str(wrapper), '-o', str(object_file)],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(compilation.returncode, 0, compilation.stderr.decode())
        subprocess.run(['zig', 'ld.lld', '--build-id=none', '-e', 'check_photo_lifecycle',
                        '-T', str(ROOT / 'v5-tab7/mlv2/core.ld'),
                        str(object_file), '-o', str(output)], check=True)
        with output.open('rb') as stream:
            elf = ELFFile(stream)
            text = elf.get_section_by_name('.text')
            code = text.data()
            entry = next(s['st_value'] for s in elf.get_section_by_name('.symtab').iter_symbols()
                         if s.name == 'check_photo_lifecycle')
        machine = unicorn.Uc(unicorn.UC_ARCH_ARM, unicorn.UC_MODE_THUMB)
        machine.mem_map(0x10000, 0x20000)
        machine.mem_write(0x10000, code)
        machine.mem_map(0x400000, 0x2000)
        machine.mem_map(0x500000, 0x10000)
        machine.mem_map(0x600000, 0x1000)
        machine.reg_write(arm.UC_ARM_REG_C1_C0_2, 0xF00000)
        machine.reg_write(arm.UC_ARM_REG_FPEXC, 0x40000000)

        def syscall(vm, _number, _data):
            self.assertEqual(vm.reg_read(arm.UC_ARM_REG_R7), 5)
            vm.reg_write(arm.UC_ARM_REG_R0, 0xFFFFFFFE)

        machine.hook_add(unicorn.UC_HOOK_INTR, syscall)
        for label, enabled, expected in ((0, 0, 12), (1, 0, 12), (0, 1, 3), (1, 1, 3),
                                         (2, 0, 3), (3, 0, 3), (4, 0, 12), (4, 1, 3)):
            with self.subTest(label=label, enabled=enabled):
                machine.mem_write(0x401000, struct.pack('<2I', enabled if label != 4 else 2,
                                                       enabled if label == 4 else 0))
                machine.reg_write(arm.UC_ARM_REG_R0, label)
                machine.reg_write(arm.UC_ARM_REG_SP, 0x50F000)
                machine.reg_write(arm.UC_ARM_REG_LR, 0x600001)
                machine.emu_start(0x10000 + entry, 0x600000, count=1000000)
                self.assertEqual(machine.reg_read(arm.UC_ARM_REG_PC), 0x600000)
                self.assertEqual(machine.reg_read(arm.UC_ARM_REG_SP), 0x50F000)
                self.assertEqual(machine.reg_read(arm.UC_ARM_REG_R0), expected)

    def test_loader_rejects_overflowing_headers_and_corrupted_code(self):
        if not shutil.which('zig'):
            self.skipTest('ARM compiler unavailable')
        import importlib.util
        import unicorn
        from unicorn import arm_const as arm
        from elftools.elf.elffile import ELFFile

        spec = importlib.util.spec_from_file_location('scope_packer_bad', ROOT / 'v5-tab7/tools/pack_mod_v2.py')
        packer = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(packer)
        root = Path(self.temporary.name)
        wrapper = root / 'bad-module.c'
        wrapper.write_text('#include "core_qemu.c"\n'
                           'int validate_module(int load) { Mod m;\n'
                           'if (!parse_mod("/module", &m)) return 1;\n'
                           'return load ? load_code(&m) : 0; }\n')
        output, object_file = root / 'bad-module.elf', root / 'bad-module.o'
        subprocess.run(['zig', 'cc', '-target', 'thumb-linux-gnueabi', '-mcpu=cortex_a5-neon',
                        '-mfloat-abi=softfp', '-mfpu=vfpv3-d16', '-Os', '-ffreestanding', '-fpie',
                        '-fvisibility=hidden', '-Xclang', '-target-feature', '-Xclang', '+no-movt',
                        '-fno-builtin', '-nostdlib', '-fno-stack-protector', '-fno-unwind-tables',
                        '-fno-asynchronous-unwind-tables', '-I', str(ROOT / 'v5-tab7/mlv2'),
                        '-I', str(ROOT / 'v5-tab7/mods'), '-c', str(wrapper), '-o', str(object_file)], check=True)
        subprocess.run(['zig', 'ld.lld', '--build-id=none', '-e', 'validate_module',
                        '-T', str(ROOT / 'v5-tab7/mlv2/core.ld'), str(object_file), '-o', str(output)], check=True)
        with output.open('rb') as stream:
            elf = ELFFile(stream)
            code = elf.get_section_by_name('.text').data()
            entry = next(s['st_value'] for s in elf.get_section_by_name('.symtab').iter_symbols()
                         if s.name == 'validate_module')
        valid = packer.pack_smod_v2('超宽幅', b'\x00\xbf' * 8, on_off=1, bss_size=8192)
        variants = [('valid', valid, 0)]
        for label, offset, value in (('huge-code', 44, 0xfffffffc), ('huge-bss', 52, 0xfffffff0)):
            data = bytearray(valid)
            struct.pack_into('<I', data, offset, value)
            variants.append((label, bytes(data), 1))
        variants.extend([('short-header', valid[:60], 1), ('short-code', valid[:-4], 5),
                         ('bad-hash', valid[:-1] + bytes((valid[-1] ^ 1,)), 6)])
        hook_module = packer.pack_smod_v2('超宽幅', b'\x00\xbf' * 8, on_off=1, bss_size=8192,
                                         hooks=[(0x100000, bytes(16), bytes(16), 8)])
        for label, offset, fmt, value in (('wrapping-hook', 68, '<I', 0xfffffffc),
                                         ('oversized-fixup', 73, '<B', 14),
                                         ('empty-hook', 72, '<B', 0),
                                         ('outside-entry', 56, '<I', 17)):
            data = bytearray(hook_module)
            struct.pack_into(fmt, data, offset, value)
            variants.append((label, bytes(data), 1))
        variants.append(('short-hook', hook_module[:90], 1))
        for label, payload, expected in variants:
            with self.subTest(label=label):
                machine = unicorn.Uc(unicorn.UC_ARCH_ARM, unicorn.UC_MODE_THUMB)
                machine.mem_map(0x10000, 0x20000)
                machine.mem_write(0x10000, code)
                machine.mem_map(0x400000, 0x10000)
                machine.mem_map(0x500000, 0x10000)
                machine.mem_map(0x600000, 0x1000)
                cursor = 0

                def syscall(vm, _number, _data):
                    nonlocal cursor
                    number = vm.reg_read(arm.UC_ARM_REG_R7)
                    registers = [vm.reg_read(getattr(arm, f'UC_ARM_REG_R{i}')) for i in range(3)]
                    if number == 5:
                        path = bytes(vm.mem_read(registers[0], 32)).split(b'\0')[0]
                        cursor = 0
                        result = 9 if path == b'/module' else 0xfffffffe
                    elif number == 3:
                        chunk = payload[cursor:cursor + registers[2]]
                        if chunk:
                            vm.mem_write(registers[1], chunk)
                        cursor += len(chunk)
                        result = len(chunk)
                    elif number == 19:
                        cursor = registers[1]
                        result = cursor
                    elif number == 192:
                        self.assertLessEqual(registers[1], 1024 * 1024)
                        result = 0x400000
                    elif number in (6, 241, 242, 0xF0002):
                        result = 0
                    else:
                        raise AssertionError(f'Unexpected syscall {number}')
                    vm.reg_write(arm.UC_ARM_REG_R0, result)

                machine.hook_add(unicorn.UC_HOOK_INTR, syscall)
                machine.reg_write(arm.UC_ARM_REG_R0, 1)
                machine.reg_write(arm.UC_ARM_REG_SP, 0x50F000)
                machine.reg_write(arm.UC_ARM_REG_LR, 0x600001)
                machine.emu_start(0x10000 + entry, 0x600000, count=2000000)
                self.assertEqual(machine.reg_read(arm.UC_ARM_REG_PC), 0x600000)
                self.assertEqual(machine.reg_read(arm.UC_ARM_REG_R0), expected)


if __name__ == '__main__':
    unittest.main()
