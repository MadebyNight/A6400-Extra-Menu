"""Lossless MCU-row cropping against libjpeg pixel decoding, including real Sony payloads."""

import ctypes
import io
import json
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


class Plan(ctypes.Structure):
    _fields_ = [('result', Result), ('source_bytes', ctypes.c_uint32),
                ('scan_offset', ctypes.c_uint32), ('sof_offset', ctypes.c_uint32),
                ('operations', ctypes.c_uint32), ('operation', (ctypes.c_uint32 * 8) * 4)]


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
        cls.prepare = cls.library.photo_scope_239_lossless_prepare
        cls.prepare.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
                               ctypes.c_uint32, ctypes.POINTER(Plan)]
        cls.prepare.restype = ctypes.c_int
        cls.prepare_shared = cls.library.photo_scope_239_prepare_with_workspace
        cls.prepare_shared.argtypes = cls.prepare.argtypes + [ctypes.c_void_p]
        cls.prepare_shared.restype = ctypes.c_int
        cls.commit = cls.library.photo_scope_239_lossless_commit
        cls.commit.argtypes = [ctypes.c_void_p, ctypes.POINTER(Plan)]
        cls.commit.restype = None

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

    def test_qemu_synthetic_header_geometry_and_extent_boundaries(self):
        # Compile the added model block itself, so checks exercise the shipped
        # patch rather than a second Python implementation of its conditions.
        patch = (ROOT / 'integration/patches/qemu_tanz_header_geometry.patch').read_text()
        block = '\n'.join(line[1:] for line in patch.splitlines()
                          if line.startswith('+') and not line.startswith('+++'))
        source = Path(self.temporary.name) / 'qemu-header.c'
        library = source.with_suffix('.so')
        source.write_text('''#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <stddef.h>
#define SA_TANZ_SORT_MAX_DIM 16384u
#define MEMTX_OK 0
#define MEMTXATTRS_UNSPECIFIED 0
#define LOG_UNIMP 0
#define g_autofree __attribute__((cleanup(free_buffer)))
#define g_malloc malloc
#define qemu_log_mask(...) ((void)0)
static void free_buffer(void *p) { free(*(void **)p); }
static int address_space_memory;
static const uint8_t *header;
static size_t header_bytes;
static uint32_t ldl_le_p(const uint8_t *p) {
    return (uint32_t)p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24;
}
static int address_space_read(void *space, uint32_t pa, int attrs, void *out, size_t bytes) {
    (void)space; (void)pa; (void)attrs;
    if (bytes > header_bytes) return 1;
    memcpy(out, header, bytes);
    return MEMTX_OK;
}
uint32_t geometry(const uint8_t *input, size_t bytes, uint32_t payload_offset,
                  uint32_t extent, uint32_t height) {
    uint8_t d[0x3c] = {0};
    uint32_t epa = 0x04000000, d10 = epa + payload_offset;
    uint32_t num_ext = 1, t_height = height, out_w = 5920;
    memcpy(d + 0x34, &extent, 4);
    memcpy(d + 0x38, &epa, 4);
    header = input; header_bytes = bytes;
''' + block + '\nreturn out_w;\n}\n')
        subprocess.run(['cc', '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror',
                        '-shared', '-fPIC', str(source), '-o', str(library)], check=True)
        model = ctypes.CDLL(str(library)).geometry
        model.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32,
                          ctypes.c_uint32, ctypes.c_uint32]
        model.restype = ctypes.c_uint32
        header = b'\xff\xd8\xff\xc0\x00\x11\x08' + struct.pack('>HH', 3376, 6000) + bytes(10)
        self.assertEqual(model(header, len(header), len(header), 0x100001, 3376), 6000)
        for label, data, offset, extent, height in (
                ('not-write', header, len(header), 0x100000, 3376),
                ('empty', header, 0, 0x100001, 3376),
                ('extent-end', header, 128, 129, 3376),
                ('over-limit', header, 65537, 0x100001, 3376),
                ('unreadable', header, len(header) + 1, 0x100001, 3376),
                ('truncated', header[:10], 10, 0x100001, 3376),
                ('height', header, len(header), 0x100001, 4000),
                ('odd-width', header[:9] + struct.pack('>H', 6001), 11, 0x100001, 3376),
                ('zero-width', header[:9] + b'\0\0', 11, 0x100001, 3376),
                ('huge-width', header[:9] + struct.pack('>H', 16386), 11, 0x100001, 3376)):
            with self.subTest(label=label):
                self.assertEqual(model(data, len(data), offset, extent, height), 5920)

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

    def test_album_screen_requires_real_copy_content_at_the_expected_position(self):
        sys.path.insert(0, str(ROOT / 'integration/tools'))
        try:
            from photo_scope_239_module_qemu import verify_album_screen
        finally:
            sys.path.pop(0)
        picture = self.Image.new('RGB', (6000, 2512))
        picture.paste((232, 172, 222), (0, 0, 3000, 2512))
        duplicate = Path(self.temporary.name) / 'duplicate.jpg'
        picture.save(duplicate)
        screen = self.Image.new('RGB', (640, 480))
        capture = Path(self.temporary.name) / 'album.png'
        screen.save(capture)
        with self.assertRaises(ValueError):
            verify_album_screen(capture, duplicate)
        screen.paste(picture.resize((336, 188)), (152, 231))
        screen.save(capture)
        self.assertLess(max(verify_album_screen(capture, duplicate)['rgb_mean_absolute_errors']), 2)
        screen.transpose(self.Image.Transpose.FLIP_LEFT_RIGHT).save(capture)
        with self.assertRaises(ValueError):
            verify_album_screen(capture, duplicate)

    def test_mask_receipt_requires_opaque_bands_and_visible_center(self):
        sys.path.insert(0, str(ROOT / 'integration/tools'))
        try:
            from photo_scope_239_module_qemu import (
                inspect_masks, verify_menu_surface, verify_unmasked, verify_center_unchanged, verify_guest_log)
        finally:
            sys.path.pop(0)
        path = Path(self.temporary.name) / 'mask.png'
        other = Path(self.temporary.name) / 'menu.png'
        verify_guest_log(b'boot ready\n')
        with self.assertRaises(RuntimeError):
            verify_guest_log(b'boot\nEntering exception monitor.\nboot ready\n')
        image = self.Image.new('RGB', (640, 480))
        for x in range(640):
            image.paste(((x // 80) * 32,) * 3, (x, 0, x + 1, 480))
        image.save(path)
        image.save(other)
        self.assertFalse(inspect_masks(path)['visible'])
        verify_unmasked(path)
        self.assertEqual(verify_menu_surface(path, other)['changed_fraction'], 0)
        image.paste((0, 0, 0), (0, 0, 640, 89))
        image.paste((0, 0, 0), (0, 391, 640, 480))
        image.save(path)
        self.assertTrue(inspect_masks(path)['visible'])
        verify_center_unchanged(other, path)
        with self.assertRaises(ValueError):
            verify_unmasked(path)
        with self.assertRaises(ValueError):
            verify_menu_surface(other, path)
        # A shifted band, incomplete width, or center obstruction cannot pass
        # merely because the two small opacity samples happen to be black.
        for rectangle in ((0, 89, 640, 110), (500, 60, 530, 100), (0, 370, 640, 391)):
            wrong = image.copy()
            wrong.paste((0, 0, 0) if rectangle[1] != 60 else (255, 255, 255), rectangle)
            wrong.save(path)
            self.assertFalse(inspect_masks(path)['visible'])
        wide = self.Image.open(other).copy()
        wide.paste((32, 32, 32), (0, 0, 80, 480))
        wide.paste((0, 0, 0), (0, 0, 640, 61))
        wide.paste((0, 0, 0), (0, 419, 640, 480))
        wide.paste((255, 255, 255), (375, 47, 426, 61))  # Native HUD above mask.
        wide.save(path)
        self.assertTrue(inspect_masks(path, (61, 419))['visible'])
        with self.assertRaises(ValueError):
            verify_unmasked(path, (61, 419))
        wide.paste((255, 255, 255), (500, 47, 540, 61))  # A hole elsewhere still fails.
        wide.save(path)
        self.assertFalse(inspect_masks(path, (61, 419))['visible'])
        wrong = image.copy()
        wrong.paste((0, 0, 0), (80, 200, 380, 280))
        wrong.save(path)
        with self.assertRaises(ValueError):
            verify_center_unchanged(other, path)
        self.Image.new('RGB', (640, 480)).save(path)
        self.assertFalse(inspect_masks(path)['visible'])
        with self.assertRaises(ValueError):
            verify_unmasked(path)

    def test_capture_receipt_requires_every_file_and_matching_preview_geometry(self):
        sys.path.insert(0, str(ROOT / 'integration/tools'))
        try:
            from photo_scope_239_module_qemu import verify_outputs, verify_raw_names
        finally:
            sys.path.pop(0)
        export = Path(self.temporary.name)
        folder = export / 'DCIM/100MSDCF'
        raw_files = [folder / f'DSC{number:05}.ARW' for number in (1, 2, 3)]
        verify_raw_names(raw_files[:2], export, 2)
        for wrong in (raw_files[:1], raw_files[1:], raw_files):
            with self.assertRaises(ValueError):
                verify_raw_names(wrong, export, 2)
        cropped = {'width': 6000, 'height': 2512, 'exif_size': [6000, 2512],
                   'frame_sizes': [[6000, 2512], [1616, 676]], 'thumbnail_size': [160, 67],
                   'preview_rgb_mae': [[1, 2, 3]]}
        stock = {'width': 6000, 'height': 4000, 'exif_size': [6000, 4000],
                 'frame_sizes': [[6000, 4000], [1616, 1080]], 'thumbnail_size': [160, 120],
                 'preview_rgb_mae': [[1, 2, 3]]}
        verify_outputs({'one': cropped, 'two': stock}, {'one': True, 'two': False})
        wide = {**cropped, 'frame_sizes': [[6000, 2512], [1920, 803]]}
        stock_wide = {**stock, 'height': 3376, 'exif_size': [6000, 3376],
                      'frame_sizes': [[6000, 3376], [1920, 1080]]}
        verify_outputs({'one': wide, 'two': stock_wide}, {'one': True, 'two': False}, native_wide=True)
        verify_outputs({'two': stock}, {'two': False}, native_wide=True, stock_wide=False)
        with self.assertRaises(ValueError):
            verify_outputs({'two': stock}, {'two': False}, native_wide=True)
        with self.assertRaises(ValueError):
            verify_outputs({'one': cropped}, {'one': True}, native_wide=True)
        with self.assertRaises(ValueError):
            verify_outputs({'one': cropped}, {'one': True, 'two': False})
        for change in ({'frame_sizes': [[6000, 2512], [1616, 1080]]},
                       {'thumbnail_size': [160, 120]}, {'exif_size': [6000, 4000]},
                       {'preview_rgb_mae': []}, {'preview_rgb_mae': [[1, 9, 3]]}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                verify_outputs({'one': {**cropped, **change}}, {'one': True})

    def test_recording_receipt_requires_red_rec_in_the_native_hud_region(self):
        sys.path.insert(0, str(ROOT / 'integration/tools'))
        try:
            from photo_scope_239_module_qemu import photo_hud_restored, recording_visible
        finally:
            sys.path.pop(0)
        path = Path(self.temporary.name) / 'recording.png'
        image = self.Image.new('RGB', (640, 480), (235, 235, 235))
        image.paste((255, 0, 0), (240, 180, 320, 260))
        image.save(path)
        self.assertFalse(recording_visible(path))
        image.paste((255, 255, 255), (70, 350, 115, 375))
        image.save(path)
        self.assertFalse(recording_visible(path))
        image.paste((220, 20, 20), (70, 350, 115, 375))
        image.save(path)
        self.assertTrue(recording_visible(path))
        reference = Path(self.temporary.name) / 'still.png'
        image.paste((255, 255, 255), (70, 350, 115, 375))
        image.paste((0, 0, 0), (300, 3, 340, 28))
        image.save(reference)
        self.assertTrue(photo_hud_restored(reference, reference))
        self.assertFalse(photo_hud_restored(reference, path))
        image.paste((235, 235, 235), (0, 0, 640, 480))
        image.save(path)
        self.assertFalse(recording_visible(path))
        self.assertFalse(photo_hud_restored(reference, path))
        self.assertFalse(photo_hud_restored(path, path))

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

    def test_workspace_must_be_separate_and_reusable(self):
        data = self.encode()
        source = ctypes.create_string_buffer(data)
        workspace = ctypes.create_string_buffer(b'\x5a' * 0x7004)
        plan = Plan()
        plan.operations = 99
        for pointer in (None, ctypes.byref(workspace, 1), source, ctypes.byref(plan)):
            self.assertEqual(self.prepare_shared(source, len(data), 0, 8, ctypes.byref(plan), pointer), 0)
            self.assertEqual(plan.operations, 99)
            self.assertEqual(source.raw[:-1], data)
        for sample in (self.encode('L', 0), data, self.encode(subsampling=2)):
            source = ctypes.create_string_buffer(sample)
            self.assertEqual(self.prepare_shared(source, len(sample), 0, 8, ctypes.byref(plan), workspace), 1)
            self.assertEqual(source.raw[:-1], sample)
            self.assertEqual(workspace.raw[0x7000:0x7004], b'\x5a' * 4)
            self.commit(source, ctypes.byref(plan))
            self.assertEqual(source.raw[:plan.result.bytes], self.crop(sample)[1])

    def test_prepared_in_place_crop_matches_disjoint_and_refuses_without_writes(self):
        self.assertEqual(ctypes.sizeof(Plan), 172)
        for mode, sampling in [('L', 0), ('RGB', 0), ('RGB', 1), ('RGB', 2)]:
            for prefix in (0, 164):
                with self.subTest(mode=mode, sampling=sampling, prefix=prefix):
                    data = bytes(prefix) + self.encode(mode, sampling)[2:]
                    status, expected, result = self.crop(data, prefix, 8)
                    self.assertEqual(status, 1)
                    source = ctypes.create_string_buffer(data + b'guard' * 100)
                    plan = Plan()
                    self.assertEqual(self.prepare(source, len(data), prefix, 8, ctypes.byref(plan)), 1)
                    self.assertEqual(source.raw[:len(data)], data)
                    self.assertEqual(bytes(plan.result), bytes(result))
                    self.assertLessEqual(plan.operations, 4)
                    self.commit(source, ctypes.byref(plan))
                    self.assertEqual(source.raw[:result.bytes], expected)
                    self.assertEqual(source.raw[len(data):len(data) + 500], b'guard' * 100)
        data = self.encode()
        for rejected in (data[:-2], data[:-2] + b'\x00\xff\xd9', self.encode(restart=7)):
            source = ctypes.create_string_buffer(rejected)
            plan = Plan()
            ctypes.memset(ctypes.byref(plan), 0xA5, ctypes.sizeof(plan))
            original_plan = bytes(plan)
            self.assertEqual(self.prepare(source, len(rejected), 0, 8, ctypes.byref(plan)), 0)
            self.assertEqual(source.raw[:len(rejected)], rejected)
            self.assertEqual(bytes(plan), original_plan)

    def test_sony_main_without_soi_and_reserved_screennail_prefix(self):
        data = self.encode()
        for prefix in (0, 0xA4):
            with self.subTest(prefix=prefix):
                source = bytes(prefix) + data[2:]
                status, output, result = self.crop(source, prefix, 1)
                self.assertEqual(status, 1)
                self.assertEqual(output[:prefix], bytes(prefix))
                self.assert_pixels(data, b'\xff\xd8' + output[prefix:], result)

    def test_entropy_lookahead_short_tail_stuffing_and_partial_mcu_rows(self):
        import random

        random_bytes = random.Random(239).randbytes
        for mode, sampling, size, restart in (
                ('L', 0, (25, 31), 0), ('RGB', 0, (31, 39), 1),
                ('RGB', 1, (33, 47), 0), ('RGB', 2, (49, 63), 3)):
            for optimize in (False, True):
                with self.subTest(mode=mode, sampling=sampling, size=size,
                                  restart=restart, optimize=optimize):
                    channels = 1 if mode == 'L' else 3
                    image = self.Image.frombytes(mode, size, random_bytes(size[0] * size[1] * channels))
                    stream = io.BytesIO()
                    image.save(stream, format='JPEG', quality=96, subsampling=sampling,
                               optimize=optimize, restart_marker_blocks=restart)
                    data = stream.getvalue()
                    status, output, result = self.crop(data, alignment=1)
                    # An optimized DHT may omit a DC category needed for the
                    # first retained block. Such an input must still refuse
                    # the crop instead of inventing a Huffman code.
                    if mode == 'RGB' and sampling == 1 and optimize:
                        self.assertEqual(status, 0)
                        self.assertEqual(bytes(result), bytes(ctypes.sizeof(Result)))
                        continue
                    self.assertEqual(status, 1)
                    self.assert_pixels(data, output, result)
                    # Filling the lookup window must never consume markers or
                    # accept a truncated EOI or entropy byte as valid padding.
                    for truncated in (data[:-1], data[:-2], data[:-4]):
                        self.assertEqual(self.crop(truncated, alignment=1)[0], 0)
                    for extra in (b'\x00', b'\xff\x00'):
                        self.assertEqual(self.crop(data[:-2] + extra + data[-2:], alignment=1)[0], 0)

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

    def test_menu_navigation_follows_module_names_not_insertion_order(self):
        sys.path.insert(0, str(ROOT / 'integration/tools'))
        try:
            from photo_scope_239_module_qemu import menu_positions
        finally:
            sys.path.pop(0)
        photo, diagnostic, movie, lut = [bytes(12) + name.encode().ljust(32, b'\0') for name in
                                          ('超宽幅', '照片 2.39:1', '視頻寬銀幕', '膠片模擬 LUT')]
        self.assertEqual(menu_positions([photo, movie, lut]), [2, 1, 0])
        self.assertEqual(menu_positions([diagnostic, movie, lut]), [0, 2, 1])
        self.assertEqual(menu_positions([diagnostic, movie]), [0, 1])
        with self.assertRaises(ValueError):
            menu_positions([movie, movie])

    def load_desktop_export(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location('scope_export', ROOT / 'tools/photo_scope_239_export.py')
        export = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(export)
        return export

    def test_desktop_export_does_not_publish_partial_or_overwrite_existing_file(self):
        from unittest.mock import patch

        export = self.load_desktop_export()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with patch.object(export.os, 'fsync', side_effect=OSError('disk full')):
                with self.assertRaisesRegex(OSError, 'disk full'):
                    export.save_verified(root / 'full.jpg', b'jpeg')
            with patch.object(Path, 'read_bytes', return_value=b'truncated'):
                with self.assertRaisesRegex(OSError, '回读'):
                    export.save_verified(root / 'short.jpg', b'jpeg')
            self.assertFalse(list(root.glob('*.jpg')))
            existing = root / 'already.jpg'
            existing.write_bytes(b'original')
            with self.assertRaises(FileExistsError):
                export.save_verified(existing, b'jpeg')
            self.assertEqual(existing.read_bytes(), b'original')

    def test_desktop_export_keeps_sources_and_discards_stale_preview_metadata(self):
        export = self.load_desktop_export()
        codec = ctypes.CDLL(self.library._name).photo_scope_239_lossless
        codec.argtypes = self.api.argtypes[:-1] + [ctypes.POINTER(export.CropResult)]
        codec.restype = ctypes.c_int
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for height in (3376, 4000):
                image = self.Image.linear_gradient('L').resize((6000, height)).convert('RGB')
                exif = self.Image.Exif()
                exif[0x0110] = 'ILCE-6400'
                exif[0x8769] = {0xA002: 6000, 0xA003: height, 0x9003: '2026:12:12 12:34:56'}
                image.save(root / f'照片-{height}.JPG', quality=94, subsampling=1, exif=exif)
            exif[0x0112] = 6
            image.save(root / 'rotated.jpg', subsampling=1, exif=exif)
            (root / 'damaged.JPEG').write_bytes(b'\xff\xd8\xff\xd9')
            (root / 'never-open.ARW').write_bytes(b'raw')
            before = {path: path.read_bytes() for path in root.iterdir()}
            _, failures = export.export_folder(root, codec)
            self.assertEqual(failures, 2)
            output = root / 'Scope239'
            self.assertEqual(len(list(output.glob('*.jpg'))), 2)
            for height in (3376, 4000):
                with self.Image.open(output / f'照片-{height}.JPG.239.jpg') as cropped:
                    self.assertEqual(cropped.size, (6000, 2512))
                    self.assertEqual(cropped.format, 'JPEG')
                    self.assertEqual(cropped.getexif()[0x0110], 'ILCE-6400')
                    self.assertEqual(cropped.getexif().get_ifd(0x8769)[0xA003], 2512)
                    self.assertEqual(cropped.getexif().get_ifd(0x8769)[0x9003], '2026:12:12 12:34:56')
                    self.assertFalse(cropped.getexif().get_ifd(-1))
            with self.assertRaises(FileExistsError):
                export.export_folder(root, codec)
            self.assertEqual(before, {path: path.read_bytes() for path in before})

    def test_diagnostic_builds_and_read_only_transactions(self):
        if not shutil.which('zig') or not shutil.which('bash'):
            self.skipTest('Diagnostic toolchain unavailable')
        from elftools.elf.elffile import ELFFile
        sys.path.insert(0, str(ROOT / 'integration/tools'))
        try:
            from photo_scope_239_module_qemu import verify_diagnostic
        finally:
            sys.path.pop(0)
        script = ROOT / 'v5-tab7/tools/build_tab7.sh'
        with tempfile.TemporaryDirectory() as work:
            for mode in ('guides', 'parse', 'trace', 'copy'):
                output = Path(work) / mode
                command = ['bash', str(script), '--photo-diagnostic', mode]
                environment = dict(os.environ, OUT_DIR=str(output))
                subprocess.run(command, check=True, env=environment, capture_output=True)
                self.assertNotEqual(subprocess.run(command, env=environment, capture_output=True).returncode, 0)
                self.assertFalse((output / 'PhotoScope239.mod').exists())
                module = (output / f'PhotoScope239.{mode}.smod-test').read_bytes()
                self.assertEqual(struct.unpack_from('<I', module, 8)[0], 4)
                self.assertEqual(len(verify_diagnostic(module, mode)), {'guides': 2, 'copy': 10}.get(mode, 3))
                with self.assertRaises(ValueError):
                    verify_diagnostic(module, 'parse' if mode != 'parse' else 'trace')
                with (output / 'photo_scope_239.elf').open('rb') as stream:
                    elf = ELFFile(stream)
                    symbols = {entry.name: entry['st_value'] for entry in elf.get_section_by_name('.symtab').iter_symbols()}
                    code = elf.get_section_by_name('.text').data()
                self.assertIn(code, module)
                self.assertEqual('photo_scope_239_before_header' in symbols, mode in ('parse', 'trace'))
                self.assertEqual('photo_scope_239_prepare_with_workspace' in symbols, mode in ('parse', 'trace'))
                self.assertEqual('photo_scope_239_lossless_commit' in symbols, mode == 'trace')
                self.assertEqual(b'/tmp/photo239-443.once' in module, mode == 'trace')
                if mode == 'copy':
                    self.assertTrue({'scope_start', 'photo_scope_239_picture', 'photo_scope_239_preview',
                                     'scope_menu_close', 'scope_view_poll'}.issubset(symbols))
                    self.assertTrue((output / 'loader/core.bin').is_file())
                    self.assertEqual(symbols['__smod_bss'], len(code))
                    pack = json.loads((output / 'photo_scope_239_pack.json').read_bytes())
                    self.assertEqual(set(pack['reloc_libs']), {'libmpr.so', 'viewUnified2.so', 'libObj.so',
                                                             'libInfraFsys.so', 'libpthread-2.11.2.so'})
                    self.assertTrue(all(word['value'] not in ('0x57b0008', '0x57b057b') for word in pack['reloc_words']))
                if mode == 'parse':
                    self.exercise_transactions(code, symbols, ['parse-valid', 'parse-busy', 'parse-bad', 'parse-low'])
                if mode == 'trace':
                    self.exercise_transactions(code, symbols, ['trace-ok', 'trace-short', 'trace-eintr', 'trace-eio',
                        'trace-locked', 'trace-unarmed', 'trace-mismatch', 'trace-stale', 'trace-truncated',
                        'trace-torn', 'trace-late-error', 'trace-sync-failed', 'trace-low', 'trace-restart'])
            bad = Path(work) / 'bad'
            self.assertNotEqual(subprocess.run(['bash', str(script), '--photo-diagnostic', 'typo'],
                                env=dict(os.environ, OUT_DIR=str(bad)), capture_output=True).returncode, 0)
            self.assertFalse(bad.exists())

    def test_compiled_module_keeps_raw_intact_and_rolls_back_failed_remaps(self):
        if not shutil.which('zig'):
            self.skipTest('ARM compiler unavailable')
        import unicorn
        from unicorn import arm_const as arm
        from elftools.elf.elffile import ELFFile

        root = Path(self.temporary.name)
        objects = []
        for name in ('photo_scope_239.c', 'photo_scope_239_geometry.c', 'photo_scope_239_lossless.c',
                     'photo_scope_239_guides.c', 'photo_scope_239_trampoline.S'):
            output = root / f'module-{name}.o'
            subprocess.run(['zig', 'cc', '-target', 'thumb-linux-gnueabi', '-mcpu=cortex_a5-neon',
                            '-mfloat-abi=softfp', '-mfpu=vfpv3-d16', '-Os', '-ffreestanding',
                            '-fno-builtin', '-nostdlib', '-fno-stack-protector', '-fno-unwind-tables',
                            '-fno-asynchronous-unwind-tables', '-fpie', '-fvisibility=hidden',
                            '-c', str(ROOT / 'v5-tab7/mods' / name), '-o', str(output)], check=True)
            objects.append(str(output))
        output = root / 'module.elf'
        subprocess.run(['zig', 'ld.lld', '--build-id=none', '-T', str(ROOT / 'v5-tab7/mlv2/mod_v2.ld'),
                        *objects, '-o', str(output)], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        with output.open('rb') as stream:
            elf = ELFFile(stream)
            symbols = {s.name: s['st_value'] for s in elf.get_section_by_name('.symtab').iter_symbols()}
            code = elf.get_section_by_name('.text').data()
        self.exercise_transactions(code, symbols)
        self.exercise_native_grid(code, symbols)

    def exercise_transactions(self, code, symbols, diagnostics=None):
        import unicorn
        from unicorn import arm_const as arm
        from integration.tools.photo_scope_239_trace import blank_receipt, decode_trace

        small = io.BytesIO()
        self.Image.open(io.BytesIO(self.encode())).resize((160, 120)).save(small, format='JPEG', quality=90)
        image = small.getvalue()
        main = image[2:]
        thumbnail = small.getvalue()
        preview = bytes(164) + image[2:]
        default_addresses = (0x400000, 0x500000, 0x600000)
        main_pages = (len(main) + 4095) & ~4095
        expected_crop = self.crop(main)[2].crop
        scenarios = [('success', None, None), ('page-vma', None, None), ('default-off', None, None),
                     ('adjacent-preview', None, None), ('same-page-jpeg', None, None),
                     ('padding-raw', None, None),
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
        scenarios += [(name, None, None) for name in
                      ('physical-thumbnail-alias', 'physical-main-alias',
                       'unlisted-thumbnail-alias', 'unlisted-main-alias',
                       'writeonly-main-alias',
                       'physical-two-small-aliases', 'repeated-main-pfn',
                       'pagemap-open-failure', 'pagemap-short-read', 'pagemap-missing-page',
                       'pagemap-partial-eintr', 'pagemap-endless-eintr',
                       'nonresident-other-page', 'unknown-present-pfn', 'low-memory',
                       'missing-memfree', 'invalid-memfree', 'capture-memory', 'memory-drop',
                       'memory-boundary', 'impossible-free', 'empty-rescan', 'missing-preview-map',
                       'workspace-null', 'unverified-high-map', 'movie-poster',
                       'reserved-reuse', 'reserved-drop', 'reserved-critical', 'reserved-small-alias',
                       'reserved-large-alias', 'reserved-large-drop', 'reserved-large-boundary',
                       'raw-exif-partial', 'raw-data-over-exif', 'raw-data-over-length')]
        scenarios += [('physical-thumbnail-alias', 0, None)]
        scenarios += [('physical-two-small-aliases', 1, None)]
        scenarios += [('physical-thumbnail-alias', None, index) for index in range(2)]
        scenarios += [(name, None, None) for name in ('receipt-short-write', 'receipt-eintr',
                                                     'receipt-write-failure', 'receipt-read-failure')]
        if diagnostics:
            scenarios = [(name, None, None) for name in diagnostics]
        for scenario, fail_fixed, fail_allocation in scenarios:
            with self.subTest(scenario=scenario, fail_fixed=fail_fixed, fail_allocation=fail_allocation):
                main = image[2:]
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
                if scenario == 'parse-busy':
                    machine.mem_write(bss + 4, struct.pack('<I', 1))
                reserved = scenario.startswith('reserved-')
                if reserved:
                    machine.mem_map(0x1800000, 0x20000)
                    machine.mem_write(0x1800000, b'\xff' * 0x20000)
                    machine.mem_write(bss + 24, struct.pack('<I', 0x1800000))
                machine.mem_write(0x21D000, b'\xa5' * 256)
                info_address, exif_address = 0x200000, 0x202000
                info = bytearray(0xD48)
                struct.pack_into('<I', info, 0, exif_address)
                # Real PSF2: main JPEG and screennail share a writable VMA;
                # the preview starts at the first page after the main payload.
                adjacent = scenario == 'adjacent-preview'
                source_addresses = (default_addresses[:2] + (default_addresses[0] + main_pages,)
                                    if adjacent else default_addresses)
                for index, data in enumerate((main, thumbnail, preview)):
                    if not adjacent or index != 2:
                        extent = 0x40000 if adjacent and index == 0 else 0x20000
                        machine.mem_map(source_addresses[index], extent)
                        machine.mem_write(source_addresses[index], b'\x5a' * extent)
                    machine.mem_write(source_addresses[index], data)
                    struct.pack_into('<2I', info, 0x90 + index * 16, source_addresses[index], len(data))
                raw = bytes((index * 31) % 256 for index in range(2000))
                machine.mem_write(0x700000, raw)
                struct.pack_into('<I', info, 0xC08, 0x203000)
                struct.pack_into('<2I', info, 0xC08 + 0xB0, 0x700000, len(raw))
                if scenario.startswith('unlisted-') or scenario in ('nonresident-other-page', 'writeonly-main-alias'):
                    # Actual RAW samples can live in other DMM mappings and
                    # be absent from this header's small RAW descriptor.
                    struct.pack_into('<2I', info, 0xC08 + 0xB0, 0, 0)
                machine.mem_write(info_address, bytes(info))
                machine.mem_write(exif_address + 0x5C, struct.pack('<4I', 160, 120, 160, 120))
                if scenario == 'raw-alias':
                    struct.pack_into('<2I', info, 0xC08 + 0xB0, source_addresses[0], len(raw))
                elif scenario == 'jpeg-alias':
                    struct.pack_into('<I', info, 0xB0, source_addresses[0])
                elif scenario == 'same-page-jpeg':
                    # Data may be disjoint while sharing a MAP_FIXED page.
                    self.assertNotEqual(len(main) & 4095, 0)
                    struct.pack_into('<2I', info, 0x80, source_addresses[0] + len(main), 16)
                elif scenario == 'padding-raw':
                    struct.pack_into('<2I', info, 0xC08 + 0xB0, source_addresses[0] + main_pages, len(raw))
                    machine.mem_write(source_addresses[0] + main_pages, raw)
                elif scenario in ('malformed', 'parse-bad') or scenario.startswith('receipt-'):
                    machine.mem_write(source_addresses[2] + 164, b'\xff\xc2')
                elif scenario == 'unmapped-exif':
                    struct.pack_into('<I', info, 0, 0x300000)
                elif scenario == 'unaligned-exif':
                    struct.pack_into('<I', info, 0, exif_address + 1)
                elif scenario == 'exif-dimension-mismatch':
                    machine.mem_write(exif_address + 0x5C, struct.pack('<I', 161))
                elif scenario == 'movie-poster':
                    machine.mem_write(exif_address + 0x5C, struct.pack('<2I', 1280, 720))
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
                elif scenario == 'raw-exif-partial':
                    struct.pack_into('<I', info, 0xC08, exif_address + 4)
                elif scenario == 'raw-data-over-exif':
                    struct.pack_into('<2I', info, 0xC08 + 0xB0, exif_address + 0x60, 4)
                elif scenario == 'raw-data-over-length':
                    struct.pack_into('<2I', info, 0xC08 + 0xB0, info_address + 0x94, 4)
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
                extents = [((len(data) + 4095) & ~4095) if scenario == 'page-vma' else
                           4096 if scenario == 'short-vma' else 0x20000
                           for data in (main, thumbnail, preview)]
                map_ranges = [(address, extent) for address, extent in zip(source_addresses, extents)]
                if adjacent:
                    map_ranges = [(source_addresses[0], 0x40000), (source_addresses[1], 0x20000)]
                other_permissions = '-w-s' if scenario == 'writeonly-main-alias' else 'rw-s'
                maps = (info_maps + ''.join(f'{address:08x}-{address + extent:08x} '
                               f'{permissions} 00000000 00:00 0\n'
                               for address, extent in map_ranges) +
                        f'00700000-00710000 {other_permissions} 00000000 00:00 0\n').encode()
                maps_cursor = 0
                pagemap_cursor = 0
                pagemap_reads = 0
                pagemap_opened = False
                mem_cursor = 0
                receipt_writes = 0
                meminfo = b'MemTotal: 112544 kB\nMemFree: 6820 kB\n'
                memory_reads = 0
                if scenario in ('low-memory', 'trace-low', 'parse-low'):
                    meminfo = b'MemFree: 1916 kB\nCached: 42792 kB\n'
                elif scenario == 'memory-boundary':
                    meminfo = b'MemFree: 1920 kB\n'
                elif scenario in ('reserved-large-drop', 'reserved-large-boundary'):
                    meminfo = b'MemFree: 1056 kB\n'
                elif reserved:
                    meminfo = b'MemFree: 252 kB\n' if scenario == 'reserved-critical' else b'MemFree: 536 kB\n'
                elif scenario == 'impossible-free':
                    meminfo = b'MemFree: 912544 kB\n'
                elif scenario == 'missing-memfree':
                    meminfo = b'Cached: 42792 kB\n'
                elif scenario == 'invalid-memfree':
                    meminfo = b'MemFree: 5212x kB\n'
                elif scenario in ('capture-memory', 'memory-drop'):
                    meminfo = b'MemTotal:         112544 kB\nMemFree:            5212 kB\n'
                allocations = []
                fixed = []
                fixed_extents = []
                allocation_calls = []
                syscalls = []
                failure_receipt = bytearray()
                events = bytearray()
                ticket = b'abc12345'
                trace = bytearray(blank_receipt(ticket))
                if scenario == 'trace-stale':
                    trace[-1] = 1
                elif scenario == 'trace-truncated':
                    trace = trace[:-1]
                trace_initial = bytes(trace)
                trace_offset = trace_writes = syncs = 0
                trace_open = False

                def syscall(vm, _number, _data):
                    nonlocal maps_cursor, mem_cursor, receipt_writes, pagemap_cursor, pagemap_reads
                    nonlocal memory_reads, meminfo, pagemap_opened
                    nonlocal trace_offset, trace_writes, trace_open, syncs
                    number = vm.reg_read(arm.UC_ARM_REG_R7)
                    syscalls.append(number)
                    registers = [vm.reg_read(getattr(arm, f'UC_ARM_REG_R{i}')) for i in range(6)]
                    if number in (163, 192):
                        if number == 163:
                            source, old_size, size, flags, address = registers[:5]
                            self.assertEqual((old_size, flags), (size, 3))
                            index = len(fixed)
                            fixed.append(address)
                            fixed_extents.append((address, size))
                            if index == fail_fixed:
                                vm.reg_write(arm.UC_ARM_REG_R0, 0xFFFFFFF4)
                                return
                            self.assertEqual(vm.mem_read(source, size), vm.mem_read(address, size))
                            vm.mem_write(address, bytes(vm.mem_read(source, size)))
                            vm.mem_unmap(source, size)
                            allocations.remove((source, size))
                        else:
                            address, size = registers[:2]
                            self.assertEqual(address, 0)
                            index = len(allocation_calls)
                            allocation_calls.append(size)
                            if scenario == 'workspace-null':
                                vm.reg_write(arm.UC_ARM_REG_R0, 0)
                                return
                            if index == fail_allocation:
                                vm.reg_write(arm.UC_ARM_REG_R0, 0xFFFFFFF4)
                                return
                            address = 0x1000000 + len(allocations) * 0x200000
                            vm.mem_map(address, size)
                            allocations.append((address, size))
                        vm.reg_write(arm.UC_ARM_REG_R0, address)
                    elif number == 91:
                        allocation = next(item for item in allocations if item[0] == registers[0])
                        self.assertEqual(registers[1], allocation[1])
                        vm.mem_unmap(*allocation)
                        allocations.remove(allocation)
                        vm.reg_write(arm.UC_ARM_REG_R0, 0)
                    elif number == 5:
                        text = bytes(vm.mem_read(registers[0], 64)).split(b'\0')[0]
                        if text == b'/tmp_bt/mods/photo_scope_239.log' and diagnostics:
                            vm.reg_write(arm.UC_ARM_REG_R0, 13)
                        elif text == b'/tmp_bt/mods/photo239-443.arm':
                            self.assertTrue(scenario.startswith('trace-'))
                            self.assertEqual(registers[1:3], [0o104000, 0])
                            vm.reg_write(arm.UC_ARM_REG_R0, 0xfffffffe if scenario == 'trace-unarmed' else 14)
                        elif text == b'/tmp/photo239-443.once':
                            self.assertTrue(scenario.startswith('trace-'))
                            self.assertEqual(registers[1:3], [0o104002, 0])
                            self.assertFalse(trace_open)
                            trace_open = True
                            vm.reg_write(arm.UC_ARM_REG_R0, 15)
                        elif text == b'/proc/self/maps' and scenario != 'maps-open-failure':
                            maps_cursor = 0
                            vm.reg_write(arm.UC_ARM_REG_R0, 9)
                        elif text == b'/tmp_bt/mods/photo_scope_239.failure':
                            self.assertEqual(registers[1:3], [0x241, 0o600])
                            failure_receipt.clear()
                            vm.reg_write(arm.UC_ARM_REG_R0, 10)
                        elif text == b'/proc/meminfo':
                            memory_reads += 1
                            if scenario == 'memory-drop' and memory_reads > 1:
                                meminfo = b'MemFree: 1788 kB\n'
                            if scenario == 'reserved-drop' and memory_reads > 1:
                                meminfo = b'MemFree: 252 kB\n'
                            if scenario in ('reserved-large-drop', 'reserved-large-boundary') and memory_reads > 2:
                                meminfo = b'MemFree: 1020 kB\n' if scenario == 'reserved-large-drop' else b'MemFree: 1024 kB\n'
                            mem_cursor = 0
                            vm.reg_write(arm.UC_ARM_REG_R0, 11)
                        elif text == b'/proc/self/pagemap' and scenario != 'pagemap-open-failure':
                            pagemap_opened = True
                            vm.reg_write(arm.UC_ARM_REG_R0, 12)
                        else:
                            vm.reg_write(arm.UC_ARM_REG_R0, 0xFFFFFFFE)
                    elif number == 3:
                        if registers[0] in (14, 15):
                            if registers[0] == 14:
                                chunk = b'bad12345' if scenario == 'trace-mismatch' else ticket
                            else:
                                chunk = bytes(trace[trace_offset:trace_offset + registers[2]])
                                trace_offset += len(chunk)
                            vm.mem_write(registers[1], chunk)
                            vm.reg_write(arm.UC_ARM_REG_R0, len(chunk))
                            return
                        if registers[0] == 12:
                            pagemap_reads += 1
                            if scenario == 'pagemap-short-read':
                                vm.reg_write(arm.UC_ARM_REG_R0, 0)
                                return
                            if scenario == 'pagemap-endless-eintr' or (
                                    scenario == 'pagemap-partial-eintr' and pagemap_reads % 7 == 1):
                                vm.reg_write(arm.UC_ARM_REG_R0, 0xFFFFFFFC)
                                return
                            entries = bytearray()
                            end = (pagemap_cursor + registers[2] + 7) // 8
                            for page in range(pagemap_cursor // 8, end):
                                pfn = page
                                if scenario in ('physical-thumbnail-alias', 'unlisted-thumbnail-alias',
                                                'physical-two-small-aliases', 'reserved-small-alias') and page == 0x700000 // 4096:
                                    pfn = source_addresses[1] // 4096
                                if scenario.startswith('reserved-large-') and page == 0x700000 // 4096:
                                    pfn = source_addresses[2] // 4096
                                if reserved and page == source_addresses[0] // 4096:
                                    pfn = 0xf0000
                                if scenario in ('physical-main-alias', 'unlisted-main-alias',
                                                'writeonly-main-alias') and page == 0x700000 // 4096:
                                    pfn = source_addresses[0] // 4096
                                if scenario == 'physical-two-small-aliases' and page == 0x701000 // 4096:
                                    pfn = source_addresses[2] // 4096
                                if scenario == 'repeated-main-pfn' and page == source_addresses[0] // 4096 + 1:
                                    pfn -= 1
                                present = 0 if scenario == 'pagemap-missing-page' else 0x80000000
                                if scenario == 'nonresident-other-page' and 0x700000 <= page * 4096 < 0x710000:
                                    present = 0
                                if scenario == 'unknown-present-pfn':
                                    pfn = 0
                                entries += struct.pack('<2I', pfn, present)
                            entries = entries[pagemap_cursor % 8:pagemap_cursor % 8 + registers[2]]
                            if scenario == 'pagemap-partial-eintr':
                                entries = entries[:13]
                            vm.mem_write(registers[1], bytes(entries))
                            pagemap_cursor += len(entries)
                            vm.reg_write(arm.UC_ARM_REG_R0, len(entries))
                            return
                        self.assertIn(registers[0], (9, 11))
                        if scenario == 'maps-read-failure' or (
                                scenario == 'receipt-read-failure' and registers[0] == 11):
                            vm.reg_write(arm.UC_ARM_REG_R0, 0xFFFFFFFB)
                            return
                        # Split lines across reads to exercise the VMA parser.
                        if registers[0] == 11:
                            chunk = meminfo[mem_cursor:mem_cursor + min(29, registers[2])]
                            mem_cursor += len(chunk)
                        else:
                            snapshot = maps
                            if scenario == 'unverified-high-map':
                                snapshot += b'70000000-70001000 rw-p 00000000 00:00 0\n'
                            if pagemap_opened:
                                if scenario == 'empty-rescan':
                                    snapshot = b''
                                if scenario == 'missing-preview-map':
                                    snapshot = b''.join(maps.splitlines(keepends=True)[:3])
                            chunk = snapshot[maps_cursor:maps_cursor + min(29, registers[2])]
                            maps_cursor += len(chunk)
                        vm.mem_write(registers[1], chunk)
                        vm.reg_write(arm.UC_ARM_REG_R0, len(chunk))
                    elif number == 4:
                        if registers[0] == 13:
                            events.extend(vm.mem_read(registers[1], registers[2]))
                            vm.reg_write(arm.UC_ARM_REG_R0, registers[2])
                            return
                        if registers[0] == 15:
                            trace_writes += 1
                            self.assertTrue(trace_open)
                            self.assertGreaterEqual(trace_offset, 512)
                            self.assertLessEqual(trace_offset % 512 + registers[2], 48)
                            if scenario == 'trace-eintr' and trace_writes == 1:
                                vm.reg_write(arm.UC_ARM_REG_R0, 0xfffffffc)
                                return
                            if ((scenario == 'trace-eio' and trace_writes == 3) or
                                    (scenario == 'trace-late-error' and trace_writes == 6) or
                                    (scenario == 'trace-torn' and trace_writes == 4)):
                                vm.reg_write(arm.UC_ARM_REG_R0, 0xfffffffb)
                                return
                            count = registers[2]
                            if scenario == 'trace-short' or scenario == 'trace-torn' and trace_writes == 3:
                                count = min(count, 13)
                            trace[trace_offset:trace_offset + count] = vm.mem_read(registers[1], count)
                            trace_offset += count
                            vm.reg_write(arm.UC_ARM_REG_R0, count)
                            return
                        self.assertEqual(registers[0], 10)
                        receipt_writes += 1
                        if (scenario == 'receipt-eintr' and receipt_writes == 1 or
                                scenario == 'receipt-write-failure' and receipt_writes > 2):
                            vm.reg_write(arm.UC_ARM_REG_R0, 0xFFFFFFFC if receipt_writes == 1 else 0xFFFFFFFB)
                            return
                        count = min(17, registers[2]) if scenario == 'receipt-short-write' else registers[2]
                        failure_receipt.extend(vm.mem_read(registers[1], count))
                        vm.reg_write(arm.UC_ARM_REG_R0, count)
                    elif number == 6:
                        self.assertIn(registers[0], (9, 10, 11, 12, 13, 14, 15))
                        if registers[0] == 15:
                            self.assertTrue(trace_open)
                            trace_open = False
                        vm.reg_write(arm.UC_ARM_REG_R0, 0)
                    elif number == 19:
                        if registers[0] == 15:
                            trace_offset = len(trace) if registers[2] == 2 else registers[1]
                            vm.reg_write(arm.UC_ARM_REG_R0, trace_offset)
                            return
                        self.assertEqual(registers[0], 12)
                        pagemap_cursor = registers[1]
                        vm.reg_write(arm.UC_ARM_REG_R0, pagemap_cursor)
                    elif number == 39:
                        vm.reg_write(arm.UC_ARM_REG_R0, 0)
                    elif number == 143:
                        self.assertEqual(registers[:2], [15, 6])
                        vm.reg_write(arm.UC_ARM_REG_R0, 0xfffffff5 if scenario == 'trace-locked' else 0)
                    elif number == 118:
                        self.assertEqual(registers[0], 15)
                        syncs += 1
                        vm.reg_write(arm.UC_ARM_REG_R0, 0xfffffffb if scenario == 'trace-sync-failed' else 0)
                    elif number == 263:
                        self.assertEqual(registers[0], 1)
                        vm.mem_write(registers[1], struct.pack('<2I', 100, 0))
                        vm.reg_write(arm.UC_ARM_REG_R0, 0)
                    else:
                        raise AssertionError(f'Unexpected syscall {number}')

                machine.hook_add(unicorn.UC_HOOK_INTR, syscall)
                calls = 5 if scenario == 'success' else 3 if scenario == 'trace-restart' else 1
                for call in range(calls):
                    mismatch = scenario == 'success' and call == 2
                    if call == 3:
                        alternate = io.BytesIO()
                        self.Image.new('RGB', (160, 120), (90, 30, 10)).save(alternate, format='JPEG')
                        main = alternate.getvalue()[2:]
                        struct.pack_into('<I', info, 0x94, len(main))
                        for address, segment in zip(source_addresses, (main, thumbnail, preview)):
                            machine.mem_write(address, segment)
                        machine.mem_write(exif_address, original_exif)
                    if call:
                        # The stock writer reconstructs JpgInfo for its second pass.
                        machine.mem_write(info_address, bytes(info))
                        # OFF must finish an already-cropped file's second header pass.
                        machine.mem_write(bss, struct.pack('<I', int(call == 3)))
                        if mismatch:
                            machine.mem_write(info_address + 0x94, struct.pack('<I', len(main) + 1))
                        if scenario == 'trace-restart':
                            machine.mem_write(exif_address, original_exif)
                            for address, data in zip(source_addresses, originals):
                                machine.mem_write(address, data)
                            if call == 2:
                                machine.mem_write(bss, bytes(8192))
                            machine.mem_write(bss, struct.pack('<I', 1))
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
                    if scenario == 'padding-raw':
                        self.assertEqual(bytes(machine.mem_read(source_addresses[0] + main_pages, len(raw))), raw)
                    self.assertEqual(allocations, [])
                    if scenario == 'unsupported-library':
                        self.assertEqual(machine.reg_read(arm.UC_ARM_REG_R0), 0xFFFFFFFF)
                        self.assertEqual(bytes(machine.mem_read(bss, 4)), bytes(4))
                    actual = bytes(machine.mem_read(info_address, len(info)))
                    trace_committed = False
                    if scenario.startswith('parse-'):
                        self.assertFalse(pagemap_opened or fixed or failure_receipt)
                        self.assertNotIn(162, syscalls)
                        self.assertEqual(events.count(b'parse-ok\n'), int(scenario == 'parse-valid'))
                        self.assertEqual(allocation_calls, [] if scenario in ('parse-low', 'parse-busy') else [131072])
                        self.assertEqual(b'crop-failed' in events, scenario in ('parse-low', 'parse-bad'))
                    if scenario.startswith('trace-'):
                        self.assertFalse(trace_open)
                        self.assertLessEqual(syncs, 7)
                        trace_committed = not call and scenario in ('trace-ok', 'trace-short', 'trace-eintr',
                                                                     'trace-late-error', 'trace-restart')
                        if scenario in ('trace-unarmed', 'trace-locked', 'trace-mismatch', 'trace-stale', 'trace-truncated'):
                            self.assertEqual(trace_writes, 0)
                            self.assertEqual(trace, trace_initial)
                            self.assertFalse(allocation_calls)
                        else:
                            decoded = decode_trace(bytes(trace), ticket)
                            expected_trace = {'trace-eio': ('partial', 2), 'trace-torn': ('invalid-tail', 2),
                                              'trace-late-error': ('partial', 5), 'trace-low': ('rejected', 2),
                                              'trace-sync-failed': ('partial', 1)}
                            self.assertEqual((decoded['status'], len(decoded['records'])),
                                             expected_trace.get(scenario, ('committed', 7)))
                            if scenario == 'trace-restart':
                                self.assertEqual(trace_writes, 7)
                                self.assertEqual(events.count(b'jpeg-cropped'), 1)
                            with self.assertRaises(ValueError):
                                decode_trace(bytes(trace), b'deadbeef')
                    if mismatch:
                        self.assertEqual(struct.unpack_from('<I', actual, 0x94)[0], len(main) + 1)
                        continue
                    if failure_receipt:
                        magic, saved_info, saved_exif, saved_raw, segment, stage, raw_bytes = struct.unpack_from(
                            '<7I', failure_receipt)
                        self.assertEqual((magic, saved_info, saved_exif, saved_raw, raw_bytes),
                                         (0x32465350, info_address, exif_address, info_address + 0xC08, 0xC0))
                        self.assertIn(segment, range(3))
                        self.assertIn(stage, range(1, 10))
                        offset = 28
                        self.assertEqual(failure_receipt[offset:offset + 0xC0], info[:0xC0])
                        offset += 0xC0
                        sys.path.insert(0, str(ROOT / 'integration/tools'))
                        try:
                            from photo_scope_239_failure import decode_failure
                        finally:
                            sys.path.pop(0)
                        if scenario == 'receipt-write-failure':
                            with self.assertRaises(ValueError):
                                decode_failure(failure_receipt)
                            continue
                        self.assertEqual(failure_receipt[offset:offset + 0x6C], original_exif)
                        offset += 0x6C
                        self.assertEqual(failure_receipt[offset:offset + 0xC0], info[0xC08:0xCC8])
                        offset += 0xC0
                        receipt = decode_failure(failure_receipt)
                        self.assertEqual(receipt['maps'], '' if scenario == 'maps-read-failure' else maps.decode())
                        self.assertEqual(receipt['meminfo_kb'], {} if scenario == 'receipt-read-failure' else
                                         {'MemTotal': 112544, 'MemFree': 6820})
                        self.assertEqual(receipt['meminfo_status'], 2 if scenario == 'receipt-read-failure' else 1)
                        for invalid in (failure_receipt[:-1], failure_receipt + b'\0',
                                        b'PSF1' + failure_receipt[4:]):
                            with self.assertRaises(ValueError):
                                decode_failure(invalid)
                        expected_stage = {'short-vma': 5, 'readonly-vma': 5, 'executable-vma': 5,
                                          'malformed': 7, 'exif-dimension-mismatch': 8,
                                          'allocation-failure': 6, 'raw-alias': 3,
                                          'jpeg-alias': 4, 'same-page-jpeg': 4, 'metadata-alias': 2,
                                          'raw-exif-alias': 3}
                        if scenario in expected_stage:
                            self.assertEqual(stage, expected_stage[scenario])
                    if scenario in ('low-memory', 'missing-memfree', 'invalid-memfree', 'impossible-free'):
                        self.assertFalse(allocation_calls)
                    if scenario == 'movie-poster':
                        self.assertEqual(memory_reads, 0)
                        self.assertFalse(allocation_calls)
                        self.assertEqual(bytes(machine.mem_read(bss + 8, 8)), bytes(8))
                    if scenario in ('empty-rescan', 'missing-preview-map', 'unverified-high-map'):
                        self.assertTrue(pagemap_opened)
                    if reserved:
                        self.assertEqual(struct.unpack('<I', machine.mem_read(bss + 24, 4))[0], 0x1800000)
                        if scenario == 'reserved-small-alias':
                            self.assertEqual(allocation_calls, [(len(thumbnail) + 4095) & ~4095])
                        elif scenario in ('reserved-large-drop', 'reserved-large-boundary'):
                            self.assertEqual(allocation_calls, [32768])
                            self.assertEqual(memory_reads, 3)
                        else:
                            self.assertFalse(allocation_calls)
                    if trace_committed or scenario in ('success', 'page-vma', 'padding-raw', 'pagemap-partial-eintr', 'capture-memory',
                                    'nonresident-other-page', 'memory-boundary', 'reserved-reuse', 'reserved-small-alias',
                                    'reserved-large-boundary') or (
                            scenario in ('physical-thumbnail-alias', 'unlisted-thumbnail-alias',
                                         'physical-two-small-aliases') and fail_fixed is None and fail_allocation is None) or (
                            adjacent and fail_fixed is None and fail_allocation is None):
                        self.assertEqual(struct.unpack('<I', machine.mem_read(exif_address + 0x60, 4))[0],
                                         expected_crop.height)
                        self.assertLessEqual(sum(allocation_calls), 0x50000)
                        self.assertEqual(bytes(machine.mem_read(0x21D000, 256)), b'\xa5' * 256)
                        for index, data in enumerate((main, thumbnail, preview)):
                            size = struct.unpack_from('<I', actual, 0x94 + index * 16)[0]
                            cropped = bytes(machine.mem_read(source_addresses[index], size))
                            expected = self.crop(data, 164 if index == 2 else 0,
                                                 8 if index == 0 else 1)[1]
                            self.assertEqual(cropped, expected)
                            mapped = (len(data) + 4095) & ~4095
                            if index != 1 and scenario not in ('page-vma', 'padding-raw') and not adjacent:
                                mapped = (len(data) + 0x8000) & ~0x7fff
                            self.assertEqual(bytes(machine.mem_read(source_addresses[index] + size,
                                                                    mapped - size)), bytes(mapped - size))
                            if index == 0:
                                self.assertNotIn(source_addresses[0], fixed)
                            if scenario == 'page-vma':
                                untouched = extents[index]
                                self.assertEqual(bytes(machine.mem_read(source_addresses[index] + untouched,
                                                                        0x20000 - untouched)),
                                                 originals[index][untouched:])
                    else:
                        self.assertEqual(actual, bytes(info))
                        self.assertEqual(bytes(machine.mem_read(exif_address, 0x6C)), original_exif)
                        for address, data in zip(source_addresses, originals):
                            self.assertEqual(bytes(machine.mem_read(address, len(data))), data)
                        if fail_fixed is None:
                            self.assertEqual(fixed, [])
                        if scenario.startswith('default-off'):
                            self.assertEqual(syscalls, [])

    def exercise_native_grid(self, code, symbols):
        import unicorn
        from unicorn import arm_const as arm

        firmware = os.environ.get('A6400_SCOPE_FIRMWARE_ROOT')
        if not firmware:
            self.skipTest('Original firmware unavailable for native photo grid replay')
        view = (Path(firmware) / '0700_part_image/dev/nflasha15_unpacked/lib/viewUnified2.so').read_bytes()
        self.assertEqual(view[0x4EF058:0x4EF066].hex(), '90b599b002af0446002107f12c00')
        machine = unicorn.Uc(unicorn.UC_ARCH_ARM, unicorn.UC_MODE_THUMB)
        for address, size in ((0x10000, 0x10000), (0x200000, 0x20000),
                              (0x300000, 0x30000), (0x400000, 0x10000),
                              (0x800000, 0x10000), (0x631E000, 0x1000),
                              (0x631D000, 0x1000),
                              (0x6133000, 0x1000), (0x15739000, 0x1000),
                              (0x155E6000, 0xB10000)):
            if address == 0x15739000:  # Already covered by viewUnified2.
                continue
            machine.mem_map(address, size)
        machine.mem_write(0x10000, code)
        machine.mem_write(0x155E6000, view)
        machine.reg_write(arm.UC_ARM_REG_C1_C0_2, 0xF00000)
        machine.reg_write(arm.UC_ARM_REG_FPEXC, 0x40000000)
        bss = 0x10000 + symbols['__smod_bss']
        widget, records = 0x300000, 0x400000
        grid, lines = widget + 0x1D8, widget + 0x1D8 + 0x1F0
        native_records = bytes((i * 13 + 7) % 256 for i in range(44 * 4))
        masks, original_calls = [], []
        delete_calls = []
        movie_status = [0]
        replay_original = [False]

        def native(vm, address, _size, _data):
            r = [vm.reg_read(getattr(arm, f'UC_ARM_REG_R{i}')) for i in range(4)]
            if address == (0x10000 + symbols['photo_scope_239_original_grid']) & ~1:
                if replay_original[0]:
                    return
                original_calls.append(r[0])
            elif address == 0x0613336C:
                self.assertEqual(r[0], lines)
                self.assertGreater(r[1], 0, 'Native Sprite allocation rejects zero capacity')
                self.assertLessEqual(r[1], 34)
                vm.mem_write(lines + 0x1E4, struct.pack('<I', records if r[1] else 0))
                vm.mem_write(lines + 0x1EC, bytes([r[1]]))
                vm.mem_write(records, bytes(44 * 34))  # Stock initSprite reallocates.
            elif address == 0x0631DED4:
                self.assertEqual(r[:2], [lines + 0x15C, 0])
            elif address == 0x061331E4:
                self.assertEqual(r[0], lines)
                point = struct.unpack('<2f', struct.pack('<2I', *r[2:]))
                size = struct.unpack('<2f', vm.mem_read(vm.reg_read(arm.UC_ARM_REG_SP), 8))
                masks.append((r[1], *point, *size))
            elif address == 0x0631E054:
                self.assertEqual(r[0], lines + 0x15C)
                self.assertEqual(bytes(vm.mem_read(r[2], 4)), b'\0\0\0\xff')
            elif address == 0x157390B4:
                self.assertEqual(r[0], grid)
                vm.mem_write(grid + 0x15C, bytes([r[1]]))
            elif address == 0x157392D8:
                delete_calls.append(r[0])
                # Model the native call's permitted caller-saved clobbers.
                for index in range(4):
                    vm.reg_write(getattr(arm, f'UC_ARM_REG_R{index}'), 0xCA110000 + index)
                for index in range(8):
                    vm.reg_write(getattr(arm, f'UC_ARM_REG_D{index}'), 0x1234000000000000 + index)
            elif address == 0x1573A2D0:
                vm.reg_write(arm.UC_ARM_REG_R0, movie_status[0])
            elif address in (0x158C92EC, 0x15735254, 0x1573923C, 0x15737520):
                raise AssertionError("Photo masks must not allocate a model request or change camera settings")
            else:
                return
            vm.reg_write(arm.UC_ARM_REG_PC, vm.reg_read(arm.UC_ARM_REG_LR))

        machine.hook_add(unicorn.UC_HOOK_CODE, native)

        def unexpected_syscall(vm, number, _data):
            syscall = vm.reg_read(arm.UC_ARM_REG_R7)
            if syscall in (5, 39):
                vm.reg_write(arm.UC_ARM_REG_R0, 0xFFFFFFFE)
                return
            raise AssertionError(f'Photo UI must not create a worker or map a framebuffer: {number}')

        machine.hook_add(unicorn.UC_HOOK_INTR, unexpected_syscall)

        def call(name, *arguments):
            for index, argument in enumerate(arguments):
                machine.reg_write(getattr(arm, f'UC_ARM_REG_R{index}'), argument)
            for index in range(4, 12):
                machine.reg_write(getattr(arm, f'UC_ARM_REG_R{index}'), 0x70000000 + index)
            machine.reg_write(arm.UC_ARM_REG_SP, 0x21F000)
            machine.reg_write(arm.UC_ARM_REG_LR, 0x800001)
            machine.emu_start(0x10000 + symbols[name], 0x800000, count=100000)
            self.assertEqual(machine.reg_read(arm.UC_ARM_REG_PC), 0x800000)
            self.assertEqual(machine.reg_read(arm.UC_ARM_REG_SP), 0x21F000)
            self.assertEqual([machine.reg_read(getattr(arm, f'UC_ARM_REG_R{i}')) for i in range(4, 12)],
                             [0x70000000 + i for i in range(4, 12)])

        call('photo_scope_239_grid', 0x90000000)  # OFF never dereferences an unknown object.
        for context in (0, 1, 2):
            for count in (0, 4):
                for width, height, x, y in ((540, 480, 50, 0), (640, 428, 0, 26),
                                             (640, 480, 0, 0), (640, 360, 0, 60),
                                             (641, 480, 0, 0), (640, 480, 1, 0)):
                    with self.subTest(context=context, grid_count=count, viewport=(width, height, x, y)):
                        machine.mem_write(widget + 0x808, struct.pack('<I', context))
                        machine.mem_write(grid + 0x1E4, struct.pack('<2f', width, height))
                        machine.mem_write(grid + 0x610, struct.pack('<2f', x, y))
                        machine.mem_write(grid + 0x15C, b'\0')
                        machine.mem_write(lines + 0x1E4, struct.pack('<I', records if count else 0))
                        machine.mem_write(lines + 0x1EC, bytes([count]))
                        machine.mem_write(records, native_records)
                        masks.clear()
                        call('photo_scope_239_guides_enable', 1)
                        for repeat in range(2):
                            call('photo_scope_239_grid', widget)
                            active = context != 1 and width <= 640 and x + width <= 640
                            self.assertEqual(machine.mem_read(lines + 0x1EC, 1)[0], count + 2 if active else count)
                            if active:
                                self.assertEqual(bytes(machine.mem_read(records, count * 44)), native_records[:count * 44])
                                wide = (width, height, x, y) in ((640, 480, 0, 0), (640, 360, 0, 60))
                                fraction = 432 / 3376 if wide else 744 / 4000
                                top = y + height * fraction
                                bottom = y + height * (1 - fraction)
                                for index, expected_y, expected_height in ((0, y, top - y), (1, bottom, y + height - bottom)):
                                    actual = masks[-2 + index]
                                    self.assertEqual(actual[:2], (count + index, x))
                                    self.assertAlmostEqual(actual[2], expected_y, places=4)
                                    self.assertEqual(actual[3], width)
                                    self.assertAlmostEqual(actual[4], expected_height, places=4)
                            else:
                                self.assertEqual(masks, [])
                        call('photo_scope_239_guides_enable', 0)
                        self.assertEqual(machine.mem_read(lines + 0x1EC, 1)[0], count)
                        self.assertEqual(bytes(machine.mem_read(records, count * 44)), native_records[:count * 44])
                        # The next native update owns its visibility; OFF removes
                        # appended geometry without making a native display call.

        # Movie transitions remove photo geometry even if the same widget lives
        # through the transition. Returning to stills recreates only our masks.
        machine.mem_write(widget + 0x808, bytes(4))
        machine.mem_write(grid + 0x1E4, struct.pack('<2f', 540, 480))
        machine.mem_write(grid + 0x610, struct.pack('<2f', 50, 0))
        machine.mem_write(lines + 0x1EC, b'\0')
        call('photo_scope_239_guides_enable', 1)
        call('photo_scope_239_grid', widget)
        movie_status[0] = 1
        masks.clear()
        call('photo_scope_239_grid', widget)
        self.assertEqual(masks, [])
        self.assertEqual(machine.mem_read(lines + 0x1EC, 1)[0], 0)
        movie_status[0] = 0
        call('photo_scope_239_grid', widget)
        self.assertEqual(len(masks), 2)
        # Retired widgets may be unmapped before another view's update or OFF.
        call('photo_scope_239_grid_destroy', widget)
        machine.mem_unmap(0x300000, 0x30000)
        call('photo_scope_239_guides_enable', 0)
        machine.mem_map(0x300000, 0x30000)

        # Actual overwritten prologue: compare the trampoline with original bytes.
        replay_original[0] = True
        states = []
        for start in (0x15AD5059, 0x10000 + symbols['photo_scope_239_original_grid']):
            for index in range(13):
                machine.reg_write(getattr(arm, f'UC_ARM_REG_R{index}'), 0x60000000 + index)
            machine.reg_write(arm.UC_ARM_REG_R0, widget)
            machine.reg_write(arm.UC_ARM_REG_SP, 0x21F000)
            machine.reg_write(arm.UC_ARM_REG_LR, 0x800001)
            machine.emu_start(start, 0x15AD5066, count=100)
            self.assertEqual(machine.reg_read(arm.UC_ARM_REG_PC), 0x15AD5066)
            states.append(([machine.reg_read(getattr(arm, f'UC_ARM_REG_R{i}')) for i in range(15)],
                           bytes(machine.mem_read(0x21EF80, 128))))
        self.assertEqual(states[0], states[1])

        # The destructor hook lives between its prologue and PAS_Grid cleanup.
        # Execute the overwritten native calls and the replacement to the same
        # continuation, including a real C destroy callback in the trampoline.
        self.assertEqual(view[0x4DAF4A:0x4DAF56].hex(), '13f009fa284678f4c2e92046')
        states = []
        for replacement in (False, True):
            delete_calls.clear()
            machine.mem_write(bss + 1028, struct.pack('<I', grid))
            for index in range(13):
                machine.reg_write(getattr(arm, f'UC_ARM_REG_R{index}'), 0x60000000 + index)
            machine.reg_write(arm.UC_ARM_REG_R0, widget)
            machine.reg_write(arm.UC_ARM_REG_R4, grid)
            machine.reg_write(arm.UC_ARM_REG_R5, widget)
            machine.reg_write(arm.UC_ARM_REG_SP, 0x21F000)
            machine.reg_write(arm.UC_ARM_REG_LR, 0x800001)
            machine.reg_write(arm.UC_ARM_REG_FPSCR, 0x01000000)
            for index in range(16):
                machine.reg_write(getattr(arm, f'UC_ARM_REG_D{index}'), 0x5678000000000000 + index)
            start = 0x10000 + symbols['photo_scope_239_grid_delete'] if replacement else 0x15AC0F4B
            machine.emu_start(start, 0x15AC0F56, count=1000)
            self.assertEqual(machine.reg_read(arm.UC_ARM_REG_PC), 0x15AC0F56)
            self.assertEqual(delete_calls, [widget])
            self.assertEqual(struct.unpack('<I', machine.mem_read(bss + 1028, 4))[0],
                             0 if replacement else grid)
            registers = [machine.reg_read(getattr(arm, f'UC_ARM_REG_R{i}')) for i in range(13)]
            states.append((registers[:12], machine.reg_read(arm.UC_ARM_REG_SP),
                           machine.reg_read(arm.UC_ARM_REG_FPSCR),
                           [machine.reg_read(getattr(arm, f'UC_ARM_REG_D{i}')) for i in range(16)]))
        self.assertEqual(states[0], states[1])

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
                           '                       label >= 4 ? "視頻寬銀幕" : "OtherMod";\n'
                           '    for (unsigned i = 0; name[i]; ++i) mod.name[i] = name[i];\n'
                           '    if (label == 5) { toggle_ex(&mod, 1); return mod.enabled; }\n'
                           '    if (label == 6) {\n'
                           '        mod.present = 1; mod.off_called = 1; mod.extra_size = 128;\n'
                           '        mod.flags = SMOD_V2_FLAG_SUBMENU; mod.sub_count = 1;\n'
                           '        mod.sub_items[0].opt_count = 3;\n'
                           '        return !ml_strcmp(state_text_top(&mod, LANG_ZH_CN), "未保存");\n'
                           '    }\n'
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
                                         (2, 0, 3), (3, 0, 3), (4, 0, 12), (4, 1, 3),
                                         (5, 1, 0), (6, 1, 1), (6, 0, 0)):
            with self.subTest(label=label, enabled=enabled):
                machine.mem_write(0x401000, struct.pack('<2I', enabled if label < 4 else
                                                       2 | (enabled << 8 if label == 6 else 0),
                                                       enabled if label >= 4 else 0))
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
