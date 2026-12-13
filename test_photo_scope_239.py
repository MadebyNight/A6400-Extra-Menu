"""Offline photo-scope geometry, ARM ABI and original-firmware contracts."""

import ctypes
from fractions import Fraction
import importlib.util
import io
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parent
GEOMETRY = ROOT / "v5-tab7/mods/photo_scope_239_geometry.c"
JPEG = ROOT / "v5-tab7/mods/photo_scope_239_jpeg.c"
PROBE_PATH = ROOT / "integration/tools/photo_scope_239_probe.py"
SPEC = importlib.util.spec_from_file_location("photo_scope_239_probe", PROBE_PATH)
PROBE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PROBE)
QEMU_SPEC = importlib.util.spec_from_file_location(
    "photo_scope_239_qemu", ROOT / "integration/tools/photo_scope_239_qemu.py")
QEMU = importlib.util.module_from_spec(QEMU_SPEC)
QEMU_SPEC.loader.exec_module(QEMU)


class Alignment(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint32) for name in ("width", "height", "x", "y")]


class Rect(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint32) for name in ("x", "y", "width", "height")]


class JpegPlan(ctypes.Structure):
    _fields_ = [("yc_descriptor", ctypes.c_uint8 * 12),
                ("encode_parameters", ctypes.c_uint8 * 36), ("crop", Rect)]


class YcPlan(ctypes.Structure):
    _fields_ = [("geometry", ctypes.c_uint8 * 24), ("crop", Rect)]


def yc_geometry_inputs(canvas=(6016, 4032), valid=(6000, 4000), offset=(8, 16)):
    return struct.pack("<12H", *valid, *canvas, *offset, *valid, 0, 0, *valid)


def jpeg_inputs(descriptor=(6016, 4000, 6000, 4000, 0, 0)):
    yc = (ctypes.c_uint8 * 12).from_buffer_copy(struct.pack("<6H", *descriptor))
    parameters = bytearray((index * 7 + 11) % 256 for index in range(36))
    struct.pack_into("<4H", parameters, 0x18, *descriptor[2:4], *descriptor[2:4])
    return yc, (ctypes.c_uint8 * 36).from_buffer_copy(parameters)


def rect_values(rect):
    return rect.x, rect.y, rect.width, rect.height


def reference_crop(width, height, alignment):
    width_step, height_step, x_step, y_step = alignment
    fitted_width = min(width, height * 239 // 100)
    cropped_width = fitted_width // width_step * width_step
    if not cropped_width:
        return None
    lower = cropped_width * 100 // 239 // height_step * height_step
    heights = [candidate for candidate in (lower, lower + height_step) if 0 < candidate <= height]
    if not heights:
        return None
    cropped_height = min(heights, key=lambda candidate: (
        abs(Fraction(cropped_width, candidate) - Fraction(239, 100)), -candidate))

    def offset(remaining, step):
        below = remaining // 2 // step * step
        choices = [candidate for candidate in (below, below + step) if candidate <= remaining]
        return min(choices, key=lambda candidate: (abs(remaining - 2 * candidate), candidate))

    return (offset(width - cropped_width, x_step), offset(height - cropped_height, y_step),
            cropped_width, cropped_height)


class PhotoScopeGeometryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        compiler = shutil.which("cc")
        if not compiler:
            raise unittest.SkipTest("Host C compiler unavailable; run in the existing Docker image")
        cls.temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temporary.cleanup)
        library = Path(cls.temporary.name) / "photo_scope.so"
        subprocess.run([compiler, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                        "-shared", "-fPIC", str(GEOMETRY), str(JPEG), "-o", str(library)], check=True)
        cls.library = ctypes.CDLL(str(library))
        cls.api = cls.library.photo_scope_239_crop
        cls.api.argtypes = [ctypes.c_uint32, ctypes.c_uint32,
                           ctypes.POINTER(Alignment), ctypes.POINTER(Rect)]
        cls.api.restype = ctypes.c_int
        cls.jpeg_api = cls.library.photo_scope_239_prepare_jpeg
        cls.jpeg_api.argtypes = [ctypes.POINTER(ctypes.c_uint8), ctypes.POINTER(ctypes.c_uint8),
                                ctypes.POINTER(Alignment), ctypes.POINTER(JpegPlan)]
        cls.jpeg_api.restype = ctypes.c_int
        cls.yc_api = cls.library.photo_scope_239_prepare_yc_geometry
        cls.yc_api.argtypes = [ctypes.c_void_p, ctypes.POINTER(Alignment), ctypes.POINTER(YcPlan)]
        cls.yc_api.restype = ctypes.c_int

    def crop(self, width, height, alignment=(1, 1, 1, 1)):
        result = Rect(999, 999, 999, 999)
        succeeded = self.api(width, height, ctypes.byref(Alignment(*alignment)), ctypes.byref(result))
        return succeeded, rect_values(result)

    def test_large_photo_candidate_and_stride_independence(self):
        self.assertEqual(self.crop(6000, 4000, (1, 8, 1, 1)), (1, (0, 744, 6000, 2512)))
        self.assertEqual(self.crop(6000, 4000), (1, (0, 745, 6000, 2510)))
        self.assertEqual(self.crop(4240, 2832, (1, 8, 1, 1)), (1, (0, 528, 4240, 1776)))
        self.assertEqual(self.crop(3008, 2000, (1, 8, 1, 1)), (1, (0, 372, 3008, 1256)))

    def test_matches_independent_rational_model(self):
        dimensions = ((6000, 4000), (6000, 3376), (4240, 2832), (3008, 2000),
                      (4000, 4000), (4000, 6000), (4096, 1024), (65535, 65535),
                      (1, 1), (239, 100), (1921, 1081))
        dimensions += tuple((width, height) for width in range(1, 67, 3)
                            for height in range(1, 67, 5))
        alignments = ((1, 1, 1, 1), (2, 2, 2, 2), (16, 8, 2, 2), (64, 16, 8, 8),
                      (32768, 32768, 32768, 32768))
        for dimensions_case in dimensions:
            for alignment in alignments:
                with self.subTest(dimensions=dimensions_case, alignment=alignment):
                    expected = reference_crop(*dimensions_case, alignment)
                    succeeded, actual = self.crop(*dimensions_case, alignment)
                    if expected is None:
                        self.assertEqual((succeeded, actual), (0, (0, 0, 0, 0)))
                    else:
                        self.assertEqual((succeeded, actual), (1, expected))
                        offset_x, offset_y, width, height = actual
                        self.assertLessEqual(offset_x + width, dimensions_case[0])
                        self.assertLessEqual(offset_y + height, dimensions_case[1])
                        self.assertEqual((width % alignment[0], height % alignment[1],
                                          offset_x % alignment[2], offset_y % alignment[3]), (0, 0, 0, 0))

    def test_invalid_dimensions_and_alignment_clear_output(self):
        for width, height in ((0, 4000), (6000, 0), (65536, 4000), (6000, 65536),
                              (0xFFFFFFFF, 4000)):
            self.assertEqual(self.crop(width, height), (0, (0, 0, 0, 0)))
        for index in range(4):
            for invalid in (0, 3, 6, 65536, 0xFFFFFFFF):
                alignment = [1] * 4
                alignment[index] = invalid
                self.assertEqual(self.crop(6000, 4000, alignment), (0, (0, 0, 0, 0)))
        result = Rect(999, 999, 999, 999)
        self.assertEqual(self.api(6000, 4000, None, ctypes.byref(result)), 0)
        self.assertEqual(rect_values(result), (0, 0, 0, 0))
        self.assertEqual(self.api(6000, 4000, ctypes.byref(Alignment(1, 1, 1, 1)), None), 0)

    def test_jpeg_plan_crops_private_descriptor_and_preserves_transport(self):
        for descriptor in ((6000, 4000, 6000, 4000, 0, 0),
                           (6016, 4000, 6000, 4000, 0, 0),
                           (4288, 2832, 4240, 2832, 0, 0),
                           (3008, 2000, 3008, 2000, 0, 0),
                           (6016, 4032, 6000, 4000, 8, 16),
                           (4096, 1024, 4096, 1024, 0, 0),
                           (65535, 65535, 65535, 65535, 0, 0)):
            for alignment in ((1, 1, 1, 1), (16, 8, 2, 2)):
                with self.subTest(descriptor=descriptor, alignment=alignment):
                    yc, parameters = jpeg_inputs(descriptor)
                    original_yc, original_parameters = bytes(yc), bytes(parameters)
                    plan = JpegPlan()
                    self.assertEqual(self.jpeg_api(yc, parameters, ctypes.byref(Alignment(*alignment)),
                                                   ctypes.byref(plan)), 1)
                    crop = reference_crop(*descriptor[2:4], alignment)
                    self.assertEqual(rect_values(plan.crop), crop)
                    offset_x, offset_y, width, height = crop
                    self.assertEqual(struct.unpack("<6H", bytes(plan.yc_descriptor)),
                                     (*descriptor[:2], width, height,
                                      descriptor[4] + offset_x, descriptor[5] + offset_y))
                    self.assertEqual(bytes(plan.encode_parameters)[:24], original_parameters[:24])
                    self.assertEqual(bytes(plan.encode_parameters)[32:], original_parameters[32:])
                    self.assertEqual(struct.unpack_from("<4H", plan.encode_parameters, 24),
                                     (width, height, width, height))
                    self.assertEqual((bytes(yc), bytes(parameters)), (original_yc, original_parameters))

    def test_jpeg_plan_rejects_invalid_or_scaled_inputs_without_partial_output(self):
        cases = [(*jpeg_inputs(descriptor), (1, 8, 1, 1)) for descriptor in
                 ((5999, 4000, 6000, 4000, 0, 0), (6000, 3999, 6000, 4000, 0, 0),
                  (6000, 4000, 6000, 4000, 1, 0), (6000, 4000, 6000, 4000, 0, 1),
                  (6000, 4000, 0, 4000, 0, 0), (6000, 4000, 6000, 0, 0, 0))]
        for offset in (24, 26, 28, 30):
            yc, parameters = jpeg_inputs()
            parameters[offset] ^= 1
            cases.append((yc, parameters, (1, 8, 1, 1)))
        for alignment in ((0, 8, 1, 1), (1, 3, 1, 1), (1, 8, 0, 1), (1, 8, 1, 65536)):
            cases.append((*jpeg_inputs(), alignment))
        cases.append((*jpeg_inputs((6016, 4032, 6000, 4000, 1, 1)), (2, 2, 2, 2)))
        for yc, parameters, alignment in cases:
            plan = JpegPlan.from_buffer_copy(bytes([0xA5]) * ctypes.sizeof(JpegPlan))
            before = bytes(plan), bytes(yc), bytes(parameters)
            self.assertEqual(self.jpeg_api(yc, parameters, ctypes.byref(Alignment(*alignment)),
                                           ctypes.byref(plan)), 0)
            self.assertEqual((bytes(plan), bytes(yc), bytes(parameters)), before)

    def test_jpeg_plan_rejects_null_and_overlapping_outputs(self):
        yc, parameters = jpeg_inputs()
        alignment = Alignment(1, 8, 1, 1)
        plan = JpegPlan.from_buffer_copy(bytes([0xA5]) * ctypes.sizeof(JpegPlan))
        args = [yc, parameters, ctypes.byref(alignment), ctypes.byref(plan)]
        for index in range(4):
            arguments = list(args)
            arguments[index] = None
            self.assertEqual(self.jpeg_api(*arguments), 0)
            self.assertEqual(bytes(plan), bytes([0xA5]) * ctypes.sizeof(JpegPlan))
        for index, fixture, pointer_type in (
                (0, bytes(yc), ctypes.POINTER(ctypes.c_uint8)),
                (1, bytes(parameters), ctypes.POINTER(ctypes.c_uint8)),
                (2, bytes(alignment), ctypes.POINTER(Alignment))):
            for offset in (-60, -4, 0, len(fixture) - 4, -64, len(fixture)):
                storage = (ctypes.c_uint8 * 256)(*([0xA5] * 256))
                ctypes.memmove(ctypes.byref(storage, 64), fixture, len(fixture))
                arguments = list(args)
                arguments[index] = ctypes.cast(ctypes.byref(storage, 64), pointer_type)
                arguments[3] = ctypes.cast(ctypes.byref(storage, 64 + offset), ctypes.POINTER(JpegPlan))
                before = bytes(storage)
                adjacent = offset in (-64, len(fixture))
                self.assertEqual(self.jpeg_api(*arguments), int(adjacent))
                if adjacent:
                    self.assertEqual(bytes(storage)[64:64 + len(fixture)], fixture)
                else:
                    self.assertEqual(bytes(storage), before)

    def test_jpeg_plan_supports_unaligned_input_bytes(self):
        yc, parameters = jpeg_inputs()
        storage = (ctypes.c_uint8 * 64)()
        ctypes.memmove(ctypes.byref(storage, 1), yc, 12)
        ctypes.memmove(ctypes.byref(storage, 15), parameters, 36)
        plan = JpegPlan()
        self.assertEqual(self.jpeg_api(
            ctypes.cast(ctypes.byref(storage, 1), ctypes.POINTER(ctypes.c_uint8)),
            ctypes.cast(ctypes.byref(storage, 15), ctypes.POINTER(ctypes.c_uint8)),
            ctypes.byref(Alignment(1, 8, 1, 1)), ctypes.byref(plan)), 1)
        self.assertEqual(rect_values(plan.crop), (0, 744, 6000, 2512))

    def test_yc_geometry_preserves_canvas_and_agrees_with_jpeg_plan(self):
        for canvas, valid, offset in (((6016, 4032), (6000, 4000), (8, 16)),
                                      ((6000, 4000), (6000, 3376), (0, 312)),
                                      ((6000, 4000), (6000, 4000), (0, 0)),
                                      ((4288, 2832), (4240, 2832), (0, 0)),
                                      ((1616, 1080), (1616, 1080), (0, 0))):
            for height_step in (1, 2, 8):
                alignment = Alignment(1, height_step, 1, 1)
                raw = yc_geometry_inputs(canvas, valid, offset)
                source = ctypes.create_string_buffer(raw, 24)
                plan = YcPlan()
                self.assertEqual(self.yc_api(source, ctypes.byref(alignment), ctypes.byref(plan)), 1)
                geometry = struct.unpack("<12H", bytes(plan.geometry))
                yc, parameters = jpeg_inputs((*canvas, *valid, *offset))
                jpeg_plan = JpegPlan()
                self.assertEqual(self.jpeg_api(yc, parameters, ctypes.byref(alignment),
                                               ctypes.byref(jpeg_plan)), 1)
                self.assertEqual(bytes(plan.crop), bytes(jpeg_plan.crop))
                canvas_width, canvas_height, width, height, offset_x, offset_y = struct.unpack(
                    "<6H", bytes(jpeg_plan.yc_descriptor))
                self.assertEqual(geometry, (width, height, canvas_width, canvas_height,
                    offset_x, offset_y, width, height, 0, 0, width, height))
                self.assertEqual(source.raw, raw)

    def test_yc_geometry_rejects_scaling_invalid_and_overlapping_inputs(self):
        raw = yc_geometry_inputs()
        alignment = Alignment(1, 8, 1, 1)
        for index in (0, 1, 4, 5, 6, 7, 8, 9, 10, 11):
            values = list(struct.unpack("<12H", raw))
            values[index] = values[index] + 50000 if index in (4, 5) else values[index] ^ 1
            source = ctypes.create_string_buffer(struct.pack("<12H", *values), 24)
            plan = YcPlan.from_buffer_copy(b"\xA5" * 40)
            self.assertEqual(self.yc_api(source, ctypes.byref(alignment), ctypes.byref(plan)), 0)
            self.assertEqual(bytes(plan), b"\xA5" * 40)
        source = ctypes.create_string_buffer(raw, 24)
        for invalid in (Alignment(1, 3, 1, 1), Alignment(1, 8, 0, 1), None):
            plan = YcPlan.from_buffer_copy(b"\xA5" * 40)
            self.assertEqual(self.yc_api(source, ctypes.byref(invalid) if invalid else None,
                                         ctypes.byref(plan)), 0)
            self.assertEqual(bytes(plan), b"\xA5" * 40)
        self.assertEqual(self.yc_api(None, ctypes.byref(alignment), ctypes.byref(YcPlan())), 0)
        self.assertEqual(self.yc_api(source, ctypes.byref(alignment), None), 0)
        for offset in (-39, -4, 0, 20, -40, 24):
            storage = (ctypes.c_uint8 * 192)(*([0xA5] * 192))
            ctypes.memmove(ctypes.byref(storage, 64), raw, 24)
            before = bytes(storage)
            self.assertEqual(self.yc_api(ctypes.byref(storage, 64), ctypes.byref(alignment),
                ctypes.cast(ctypes.byref(storage, 64 + offset), ctypes.POINTER(YcPlan))),
                int(offset in (-40, 24)))
            if offset not in (-40, 24):
                self.assertEqual(bytes(storage), before)

    def test_jpeg_plan_outputs_match_original_firmware_geometry(self):
        root = os.environ.get("A6400_SCOPE_FIRMWARE_ROOT")
        if not root:
            self.skipTest("Set A6400_SCOPE_FIRMWARE_ROOT to existing unpacked FW 2.00")
        descriptors, parameters, expected_crops = [], [], []
        for descriptor in ((6016, 4000, 6000, 4000, 0, 0),
                           (4288, 2832, 4240, 2832, 0, 0),
                           (3008, 2000, 3008, 2000, 0, 0),
                           (6016, 4032, 6000, 4000, 8, 16)):
            yc, encode = jpeg_inputs(descriptor)
            plan = JpegPlan()
            self.assertEqual(self.jpeg_api(yc, encode, ctypes.byref(Alignment(16, 8, 2, 2)),
                                           ctypes.byref(plan)), 1)
            descriptors.append(struct.unpack("<6H", plan.yc_descriptor))
            parameters.append(bytes(plan.encode_parameters))
            expected_crops.append(reference_crop(*descriptor[2:4], (16, 8, 2, 2)))
        report = PROBE.replay_firmware(Path(root), yc_descriptors=descriptors, jpeg_parameters=parameters)
        self.assertEqual(len(report["native_jpeg_parameter_cases"]), 4)
        self.assertEqual(len(report["native_yc_geometry_cases"]), 20)
        self.assertEqual(len(report["native_compressed_input_cases"]), 5)
        self.assertEqual([case["accepted"] for case in report["native_compressed_input_cases"]],
                         [True, True, False, False, True])
        for case, crop in zip(report["native_jpeg_parameter_cases"], expected_crops):
            self.assertEqual(case["request_pairs"], [list(crop[2:]), list(crop[2:])])
        for index, descriptor in enumerate(descriptors):
            for case in report["native_yc_geometry_cases"][index * 5:index * 5 + 5]:
                geometry = case["geometry"]
                self.assertEqual((geometry["canvasSizeX"], geometry["canvasSizeY"]), descriptor[:2])
                self.assertEqual((geometry["recordSizeX"], geometry["recordSizeY"]), descriptor[2:4])
                self.assertEqual((geometry["validOffsetX"], geometry["validOffsetY"]), descriptor[4:])
                self.assertEqual((geometry["validSizeX"], geometry["validSizeY"]), descriptor[2:4])
                self.assertEqual((geometry["targetOffsetX"], geometry["targetOffsetY"]), (0, 0))
                self.assertEqual((geometry["targetSizeX"], geometry["targetSizeY"]), descriptor[2:4])
        self.assertFalse(report["jpeg_encoding_executed"])

    def test_arm_cross_build_and_unicorn_match_host(self):
        if not shutil.which("zig"):
            self.skipTest("Zig unavailable; run in the existing Docker image")
        try:
            import unicorn
            from unicorn import arm_const as arm
            from elftools.elf.elffile import ELFFile
        except ImportError:
            self.skipTest("Unicorn/pyelftools unavailable; run in the existing Docker image")
        output = Path(self.temporary.name) / "geometry.elf"
        object_file = Path(self.temporary.name) / "geometry.o"
        linker_script = Path(self.temporary.name) / "geometry.ld"
        linker_script.write_text(
            "ENTRY(photo_scope_239_crop)\nSECTIONS { . = 0x10000; "
            ".text : { *(.text*) *(.rodata*) } "
            "/DISCARD/ : { *(.ARM.exidx*) *(.ARM.extab*) *(.comment*) *(.note*) } }\n",
            encoding="utf-8")
        compile_command = [
            "zig", "cc", "-target", "thumb-linux-gnueabi", "-mcpu=cortex_a5-neon",
            "-mfloat-abi=softfp", "-mfpu=vfpv3-d16", "-Os", "-ffreestanding", "-fno-builtin", "-nostdlib",
            "-fno-stack-protector", "-fno-unwind-tables", "-fno-asynchronous-unwind-tables",
            "-fpie", "-Xclang", "-target-feature", "-Xclang", "+no-movt",
            "-Wall", "-Wextra", "-Werror", "-c",
        ]
        jpeg_object = Path(self.temporary.name) / "jpeg.o"
        for source, compiled in ((GEOMETRY, object_file), (JPEG, jpeg_object)):
            subprocess.run(compile_command + [str(source), "-o", str(compiled)], check=True)
        subprocess.run(["zig", "ld.lld", "--build-id=none", "-T", str(linker_script),
                        str(object_file), str(jpeg_object), "-o", str(output)], check=True)
        machine = unicorn.Uc(unicorn.UC_ARCH_ARM, unicorn.UC_MODE_THUMB)
        with output.open("rb") as stream:
            elf = ELFFile(stream)
            self.assertEqual((elf.elfclass, elf["e_machine"]), (32, "EM_ARM"))
            symbols = list(elf.get_section_by_name(".symtab").iter_symbols())
            undefined = [symbol.name for symbol in symbols
                         if symbol.name and symbol["st_shndx"] == "SHN_UNDEF"]
            self.assertEqual(undefined, [])
            function = next(symbol["st_value"] for symbol in symbols
                            if symbol.name == "photo_scope_239_crop")
            jpeg_function = next(symbol["st_value"] for symbol in symbols
                                 if symbol.name == "photo_scope_239_prepare_jpeg")
            yc_function = next(symbol["st_value"] for symbol in symbols
                               if symbol.name == "photo_scope_239_prepare_yc_geometry")
            for section in elf.iter_sections():
                if section["sh_type"] in ("SHT_REL", "SHT_RELA"):
                    self.assertEqual(section["sh_size"], 0)
            sections = [section for section in elf.iter_sections()
                        if section["sh_flags"] & 2 and section["sh_size"]]
            pages = set()
            for section in sections:
                for page in range(section["sh_addr"] & ~4095,
                                  (section["sh_addr"] + section["sh_size"] + 4095) & ~4095, 4096):
                    if page not in pages:
                        machine.mem_map(page, 4096)
                        pages.add(page)
                if section["sh_type"] != "SHT_NOBITS":
                    machine.mem_write(section["sh_addr"], section.data())
        stack, data_address, sentinel = 0x200000, 0x210000, 0x220000
        machine.mem_map(stack, 4096)
        machine.mem_map(data_address, 4096)
        machine.mem_map(sentinel, 4096)
        saved_registers = tuple(getattr(arm, f"UC_ARM_REG_R{index}") for index in range(4, 12))
        preserved = [0x71001000 + index for index in range(8)]
        cases = ((6000, 4000, (1, 8, 1, 1)), (4240, 2832, (16, 8, 2, 2)),
                 (65535, 65535, (1, 1, 1, 1)), (4096, 1024, (16, 8, 2, 2)),
                 (1, 1, (64, 8, 1, 1)), (0, 4000, (1, 1, 1, 1)),
                 (6000, 4000, (3, 1, 1, 1)))
        registers = tuple(getattr(arm, f"UC_ARM_REG_R{index}") for index in range(4))
        for width, height, alignment in cases:
            machine.mem_write(data_address, struct.pack("<4I", *alignment))
            machine.mem_write(data_address + 32, bytes([0xA5]) * 16)
            for register, value in zip(registers, (width, height, data_address, data_address + 32)):
                machine.reg_write(register, value)
            for register, value in zip(saved_registers, preserved):
                machine.reg_write(register, value)
            machine.reg_write(arm.UC_ARM_REG_SP, stack + 2048)
            machine.reg_write(arm.UC_ARM_REG_LR, sentinel | 1)
            machine.emu_start(function | 1, sentinel, count=1500)
            self.assertEqual(machine.reg_read(arm.UC_ARM_REG_PC), sentinel)
            self.assertEqual(machine.reg_read(arm.UC_ARM_REG_SP), stack + 2048)
            self.assertEqual([machine.reg_read(register) for register in saved_registers], preserved)
            actual = struct.unpack("<4I", bytes(machine.mem_read(data_address + 32, 16)))
            self.assertEqual((machine.reg_read(arm.UC_ARM_REG_R0), actual),
                             self.crop(width, height, alignment))
        for descriptor, alignment, invalid_size in (
                ((6016, 4000, 6000, 4000, 0, 0), (1, 8, 1, 1), False),
                ((4288, 2832, 4240, 2832, 0, 0), (16, 8, 2, 2), False),
                ((6016, 4032, 6000, 4000, 8, 16), (16, 8, 2, 2), False),
                ((4096, 1024, 4096, 1024, 0, 0), (2, 2, 2, 2), False),
                ((65535, 65535, 65535, 65535, 0, 0), (1, 1, 1, 1), False),
                ((6000, 4000, 6000, 4000, 1, 0), (1, 8, 1, 1), False),
                ((6016, 4000, 6000, 4000, 0, 0), (1, 3, 1, 1), False),
                ((6016, 4000, 6000, 4000, 0, 0), (1, 8, 1, 1), True)):
            yc, parameters = jpeg_inputs(descriptor)
            if invalid_size:
                parameters[28] ^= 1
            host_plan = JpegPlan.from_buffer_copy(bytes([0xA5]) * ctypes.sizeof(JpegPlan))
            expected_status = self.jpeg_api(yc, parameters, ctypes.byref(Alignment(*alignment)),
                                            ctypes.byref(host_plan))
            machine.mem_write(data_address, bytes(yc))
            machine.mem_write(data_address + 32, bytes(parameters))
            machine.mem_write(data_address + 80, struct.pack("<4I", *alignment))
            machine.mem_write(data_address + 128, bytes([0xA5]) * 72)
            for register, value in zip(registers, (data_address, data_address + 32,
                                                   data_address + 80, data_address + 132)):
                machine.reg_write(register, value)
            for register, value in zip(saved_registers, preserved):
                machine.reg_write(register, value)
            machine.reg_write(arm.UC_ARM_REG_SP, stack + 2048)
            machine.reg_write(arm.UC_ARM_REG_LR, sentinel | 1)
            machine.emu_start(jpeg_function | 1, sentinel, count=5000)
            self.assertEqual(machine.reg_read(arm.UC_ARM_REG_PC), sentinel)
            self.assertEqual(machine.reg_read(arm.UC_ARM_REG_SP), stack + 2048)
            self.assertEqual([machine.reg_read(register) for register in saved_registers], preserved)
            self.assertEqual(machine.reg_read(arm.UC_ARM_REG_R0), expected_status)
            self.assertEqual(bytes(machine.mem_read(data_address + 132, 64)), bytes(host_plan))
            self.assertEqual(bytes(machine.mem_read(data_address + 128, 4)), b"\xA5" * 4)
            self.assertEqual(bytes(machine.mem_read(data_address + 196, 4)), b"\xA5" * 4)
            self.assertEqual(bytes(machine.mem_read(data_address, 12)), bytes(yc))
            self.assertEqual(bytes(machine.mem_read(data_address + 32, 36)), bytes(parameters))
        for canvas, valid, offset, alignment_values in (
                ((6016, 4032), (6000, 4000), (8, 16), (1, 8, 1, 1)),
                ((1616, 1080), (1616, 1080), (0, 0), (1, 2, 1, 1)),
                ((6000, 4000), (6000, 4000), (1, 0), (1, 8, 1, 1)),
                ((6000, 4000), (6000, 4000), (0, 0), (1, 3, 1, 1))):
            raw = yc_geometry_inputs(canvas, valid, offset)
            source = ctypes.create_string_buffer(raw, 24)
            host_plan = YcPlan.from_buffer_copy(b"\xA5" * 40)
            expected_status = self.yc_api(source, ctypes.byref(Alignment(*alignment_values)),
                                          ctypes.byref(host_plan))
            machine.mem_write(data_address + 1, raw)
            machine.mem_write(data_address + 32, struct.pack("<4I", *alignment_values))
            machine.mem_write(data_address + 60, b"\xA5" * 48)
            for register, value in zip(registers, (data_address + 1, data_address + 32,
                                                   data_address + 64, 0)):
                machine.reg_write(register, value)
            for register, value in zip(saved_registers, preserved):
                machine.reg_write(register, value)
            machine.reg_write(arm.UC_ARM_REG_SP, stack + 2048)
            machine.reg_write(arm.UC_ARM_REG_LR, sentinel | 1)
            machine.emu_start(yc_function | 1, sentinel, count=5000)
            self.assertEqual(machine.reg_read(arm.UC_ARM_REG_PC), sentinel)
            self.assertEqual(machine.reg_read(arm.UC_ARM_REG_SP), stack + 2048)
            self.assertEqual([machine.reg_read(register) for register in saved_registers], preserved)
            self.assertEqual(machine.reg_read(arm.UC_ARM_REG_R0), expected_status)
            self.assertEqual(bytes(machine.mem_read(data_address + 64, 40)), bytes(host_plan))
            self.assertEqual(bytes(machine.mem_read(data_address + 60, 4)), b"\xA5" * 4)
            self.assertEqual(bytes(machine.mem_read(data_address + 104, 4)), b"\xA5" * 4)
            self.assertEqual(bytes(machine.mem_read(data_address + 1, 24)), raw)


class PhotoScopeProbeTests(unittest.TestCase):
    def test_instruction_check_rejects_mismatch_and_out_of_range(self):
        PROBE.verify_fingerprint(b"\x70\xb5\x00\x24", 0x1000, 0x1000, "70b5")
        for address, expected in ((0x1000, "00b5"), (0x0FFF, "70b5"), (0x1004, "70b5")):
            with self.assertRaises(ValueError):
                PROBE.verify_fingerprint(b"\x70\xb5\x00\x24", 0x1000, address, expected)

    def test_firmware_file_identity_is_explicit(self):
        self.assertEqual(len(PROBE.FIRMWARE_FILES), 5)
        for relative, expected_size, digest in PROBE.FIRMWARE_FILES.values():
            self.assertFalse(Path(relative).is_absolute())
            self.assertNotIn("..", Path(relative).parts)
            self.assertGreater(expected_size, 0)
            self.assertEqual(len(bytes.fromhex(digest)), 32)

    def test_real_firmware_static_checks_and_native_replay(self):
        root = os.environ.get("A6400_SCOPE_FIRMWARE_ROOT")
        if not root:
            self.skipTest("Set A6400_SCOPE_FIRMWARE_ROOT to existing unpacked FW 2.00")
        report = PROBE.replay_firmware(Path(root))
        self.assertEqual(len(report["native_dmm_getter_cases"]), 6)
        self.assertEqual(len(report["native_jpeg_mapping_cases"]), 2)
        self.assertEqual(len(report["native_jpeg_padding_cases"]), 3)
        self.assertFalse(report["user_dmm_interface"]["runtime_allocation_verified"])
        self.assertEqual(len(report["native_crop_cases"]), 12)
        self.assertEqual([case["native_offsets_q12"] for case in report["native_ccnr_window_cases"]],
                         [[0, 5737], [312 << 12, 4781], [1279680, 3251], [744 << 12, 3251]])
        transport = report["ccnr_transport"]
        self.assertEqual(transport["message"], report["jpeg_transport"]["message"])
        self.assertEqual((transport["command"], transport["bytes"], transport["unit_type"], transport["payload_bytes"]),
                         ("0x02042000", 32, "0xe0b00", 244))
        self.assertEqual(report["jpeg_transport"]["bytes"], 84)
        self.assertFalse(transport["stage_hit_verified"] or transport["user_entry_verified"])
        stages = report["native_capture_stage_cases"]
        self.assertEqual([(case["case"], case["aspect"], case["flags"], case["aspect_tag"], case["main"],
                           case["preview"], case["source_top_q12"]) for case in stages], [
            ("stock-32", 2, "0x280000", 1, [6000, 4000], [1616, 1080], 0),
            ("stock-169", 0, "0x280000", 2, [6000, 3376], [1920, 1080], 312 << 12),
            ("window-239", 0, "0x280000", 2, [6000, 2512], [1920, 1080], 744 << 12),
            ("window-239-32", 2, "0x280000", 1, [6000, 2512], [1616, 1080], 744 << 12),
            ("zero-flags", 0, "0x0", 2, [6000, 4000], [1920, 1080], 0),
            ("alternate-preview", 2, "0x280000", 1, [6000, 3376], [1616, 1080], 312 << 12),
            ("fractional", 0, "0x280000", 2, [6000, 3375], [1920, 1080], (312 << 12) + 2048),
        ])
        for case in stages:
            self.assertTrue(case["synthetic_cutout"])
            self.assertEqual(case["selection_flags_fixture"], "0x0" if case["flags"] == "0x0" else "0x2c0000")
            self.assertFalse(case["flag_adjustment_executed"])
            self.assertFalse(case["transport_executed"] or case["preview_field_of_view_verified"])
            self.assertEqual(case["source_height_q12"], case["main"][1] << 12)
            self.assertEqual(case["preview_bytes"], case["preview"][0] * 1080 * 2)
            if case["case"].startswith("window-239"):
                scaler = report["native_ccnr_window_cases"][-1]
                self.assertEqual(case["source_top_q12"], scaler["native_offsets_q12"][0])
                self.assertEqual(case["source_height_q12"], scaler["window_rows"][1] << 12)
        callbacks = report["native_writer_callback_cases"]
        self.assertEqual([(case["command"], case["status"], case["branch"], case["state"]) for case in callbacks],
                         [(command, status, branch, state) for command, state in (("Write", 2), ("Stop", 0))
                          for status, branch in ((0, "OK"), (1, "NG"), (0xFFFFFFFF, "NG"))])
        self.assertTrue(all(case["synthetic_callback"] and not case["commit_verified"] for case in callbacks))
        strips = report["native_strip_window_cases"]
        self.assertEqual(len(strips), 14)
        self.assertEqual(sum(case["compressed_geometry_accepted"] for case in strips), 6)
        for ports in ([1, 2], [3, 4]):
            cases = {(case["input_height"], case["target_height"], case["target_top"]): case
                     for case in strips if case["ports"] == ports}
            for height in (4000, 3376, 2512):
                self.assertTrue(cases[height, height, 0]["compressed_geometry_accepted"])
            for height, top in ((4000, 744), (3376, 432)):
                centered = cases[height, 2512, top]
                aligned = cases[height, 2512, 0]
                self.assertFalse(centered["compressed_geometry_accepted"] or aligned["compressed_geometry_accepted"])
                self.assertFalse(centered["pixels_verified"])
                for key, length in (("input_block", 64 * height * 2), ("output_block", 48 * 2512 * 2)):
                    self.assertEqual(centered[key], aligned[key])
                    self.assertEqual(struct.unpack_from("<I", bytes.fromhex(centered[key]), 12)[0], length)
        self.assertEqual(report["media_dispatch"]["set_target_still_size"]["slot"], "0x12c")
        self.assertEqual([(case["record_type"], case["index"], case["status"])
                          for case in report["native_media_selection_cases"] if case["synthetic_table"]],
                         [(1, 8, 0), (1, 20, 0), (1, 21, 1), (1, 2512, 1), (1, 65535, 0), (2, 8, 1)])
        self.assertEqual(len(report["native_jpeg_parameter_cases"]), 4)
        self.assertEqual(len(report["native_yc_geometry_cases"]), 20)
        self.assertEqual(len(report["native_classifier_cases"]), 7)
        self.assertIn('SetRecAspect', report['movie_setup_imports']['0x8f5bee'])
        self.assertFalse(report['still_list_aspect_conversion']['capture_path_verified'])
        mapped = {case['content']: case['still'] for case in report['native_still_aspect_cases']}
        self.assertEqual(mapped, {'0x0': 0, '0x1': 2, '0x2': 1, '0x3': 0, '0xffffffff': 0, '0xef': 0})
        self.assertEqual([mapped[case['result']] for case in report['native_classifier_cases'][:5]], [1, 2, 0, 0, 0])
        self.assertFalse(report["deployable"])
        self.assertFalse(report["camera_accessed"])
        self.assertFalse(report["jpeg_encoding_executed"])
        self.assertEqual(report["substituted_dependencies"], ["__aeabi_uidiv", "__aeabi_uidivmod"])
        self.assertEqual(report["stock_size_table"][0][0], [1920, 1080])
        self.assertEqual(report["stock_size_table"][8][0], [888, 500])
        self.assertEqual(report["geometry_labels"]["jpeg_payload"]["jpegImageSizeY"]["offset"], "0x2a")
        self.assertEqual(report["geometry_labels"]["yc_attribute"]["validOffsetY"]["offset"], "0x1e")


class PhotoScopeQemuToolTests(unittest.TestCase):
    def test_writer_report_keeps_individual_errors_and_is_not_a_commit(self):
        data = struct.pack('<I16II', 0, 0, 314, 1, 2, 100, 1, 0, 0x1234, 9, 315, 1, 2, 100, 2, 1, 0, 2)
        callback = QEMU.inspect_still_callback(data)
        self.assertFalse(callback['commit_verified'])
        self.assertEqual(callback['status'], 0)
        self.assertEqual([(entry['capture_id'], entry['status'], entry['content_id'], entry['path_present'])
                          for entry in callback['entries']], [(314, 0, 1, True), (315, 9, 2, False)])
        self.assertEqual(QEMU.inspect_still_callback(struct.pack('<I', 8) + bytes(68)),
                         {'status': 8, 'entries': [], 'commit_verified': False})
        for invalid in (data[:-1], data + bytes(4), data[:-4] + struct.pack('<I', 3)):
            with self.assertRaises(ValueError):
                QEMU.inspect_still_callback(invalid)

    def test_still_lifecycle_requires_the_same_shot_through_every_stage(self):
        from copy import deepcopy

        name = 'DCIM/100MSDCF/DSC00001'
        message = struct.pack('<8I', 0x02042000, 32, 0, 0, 0, 0xE0B00, 1, 0)
        callback = struct.pack('<9I', 0, 0, 314, 0, 0, 1, 1, 0, 0x1234) + bytes(32) + struct.pack('<I', 1)
        result = QEMU.inspect_still_callback(callback) | {'reported_path': 'ms:/' + name + '.ARW'}
        record = bytearray(0xAC)
        struct.pack_into('<5I', record, 12, 3376 << 12, 6000, 3376, 1920, 1080)
        struct.pack_into('<I', record, 44, 312 << 12)
        rows = [
            {'label': 'capture_entry', 'registers': [0, 0, 0x280000]},
            {'label': 'select_source', 'registers': [0x2C0000]},
            {'label': 'register_main', 'registration': [6000, 4000, 6000, 4000, 0, 0]},
            {'label': 'register_preview', 'registration': [1920, 1080, 1920, 1080, 0, 0]},
            {'label': 'build_capture', 'source_window': [6000, 3376, 0, 312, 0, 0, 0, 0],
             'main_descriptor': [6000, 4000, 6000, 3376, 0, 0]},
            {'label': 'send_capture', 'capture_message': message.hex()},
            {'api_object': (bytes(0x78) + record).hex()}, {'ccnr_link_record_0': record.hex()},
            {'ccnr_yc_geometry': QEMU.FULL_YC}, {'ccnr_scaler_q12': [4096, 4096, 12800, 12803, 312 << 12, 4781]},
            {'ccnr_complete': 0}, {'label': 'write_still'}, {'label': 'fea_write_still'},
            {'label': 'rec_still_write', 'callback_status': 0}, {'label': 'rec_still_capture_id', 'written_info': 314},
            {'label': 'rec_still_category', 'written_info': 0}, {'label': 'rec_still_stop', 'callback_status': 0},
            {'label': 'monitor_write_still', 'write_result': result, 'write_result_bytes': callback.hex()},
        ]
        shot = {'observations': rows, 'raw': {'path': name + '.ARW'}, 'jpegs': {name + '.JPG': {}}}
        receipt = QEMU.audit_capture_lifecycle(shot, True)
        self.assertTrue(receipt['writer']['exported_pair_matches'])
        self.assertFalse(receipt['writer']['commit_verified'] or receipt['clean_strips_verified'])
        for index, key, replacement in [(4, 'source_window', [0] * 8), (5, 'capture_message', bytes(84).hex()),
                                        (7, 'ccnr_link_record_0', bytes(0xAC).hex()), (10, 'ccnr_complete', 1),
                                        (13, 'callback_status', 1), (14, 'written_info', 315), (16, 'callback_status', 9),
                                        (17, 'write_result', result | {'reported_path': 'ms:/' + name + '.JPG'}),
                                        (17, 'write_result_bytes', bytes(72).hex())]:
            changed = deepcopy(shot)
            changed['observations'][index][key] = replacement
            with self.subTest(index=index, key=key), self.assertRaises(ValueError):
                QEMU.audit_capture_lifecycle(changed, True)
        for broken in (rows[:-1], rows + rows[-1:], rows[:10] + rows[11:] + rows[10:11]):
            with self.assertRaises(ValueError):
                QEMU.audit_capture_lifecycle(shot | {'observations': broken}, True)
        with self.assertRaises(ValueError):
            QEMU.audit_capture_lifecycle(shot | {'jpegs': {}}, True)

    def test_native_window_matches_stock_fixed_point_units_without_modifying_shared_geometry(self):
        for wide, height, top, preview in ((True, 3376, 312, 1920), (False, 4000, 0, 1616)):
            record = bytearray([0xA5] * 0xAC)
            struct.pack_into("<5I", record, 12, height << 12, 6000, height, preview, 1080)
            struct.pack_into("<I", record, 44, top << 12)
            descriptor = struct.pack("<6H", 6000, height, 6000, 2512, 0, 744 - top)
            original = bytes(record)
            for control in (False, True):
                expected = bytearray(original)
                struct.pack_into("<I", expected, 20, 2512)
                if not control:
                    struct.pack_into("<I", expected, 12, 2512 << 12)
                    struct.pack_into("<I", expected, 44, 744 << 12)
                with self.subTest(wide=wide, control=control):
                    self.assertEqual(QEMU.native_ccnr_window(record, descriptor, wide, control), expected)
                    self.assertEqual(bytes(record), original)
            for offset in (12, 16, 20, 24, 28, 44):
                invalid = bytearray(record)
                invalid[offset] ^= 1
                with self.subTest(offset=offset), self.assertRaises(ValueError):
                    QEMU.native_ccnr_window(invalid, descriptor, wide)
            with self.assertRaises(ValueError):
                QEMU.native_ccnr_window(record, descriptor, not wide)
            with self.assertRaises(ValueError):
                QEMU.native_ccnr_window(record, descriptor[:10] + bytes(2), wide)

    def test_native_wide_refuses_wrong_aspect_and_raw_preview(self):
        image = {"width": 6000, "height": 2512, "exif_size": [6000, 2512],
                 "frame_sizes": [[6000, 2512], [1920, 1080]]}
        raw = {"width": 6048, "height": 4024, "preview_size": [1920, 1080]}
        observations = [{"candidate_ccnr_crop": [6000, 3376, 6000, 2512, 0, 432]}]
        result = QEMU.capture_checks({"test.JPG": image}, raw, observations, True, native_wide=True)
        self.assertTrue(result["raw_preview_size_unchanged"])
        self.assertFalse(result["pixel_crop_verified"])
        with self.assertRaisesRegex(ValueError, "CCNR input"):
            QEMU.capture_checks({"test.JPG": image}, raw, observations, True)
        with self.assertRaisesRegex(ValueError, "RAW preview"):
            QEMU.capture_checks({"test.JPG": image}, dict(raw, preview_size=[1616, 1080]), observations,
                                True, native_wide=True)
        with self.assertRaisesRegex(ValueError, "Stock JPEG"):
            QEMU.capture_checks({"test.JPG": image}, raw, [], False, native_wide=True)

    def test_native_scaler_rejects_resizing_and_mixed_retries_even_at_correct_output_size(self):
        source = {"ccnr_yc_geometry": list(QEMU.FULL_YC)}
        centered = {"ccnr_scaler_q12": [4096, 4096, 12800, 9526, 744 << 12, 3251]}
        scaled = {"ccnr_scaler_q12": [4096, 5504, 12800, 9526, 1279680, 3251]}
        stock = {"ccnr_scaler_q12": [4096, 4096, 12800, 12803, 312 << 12, 4781]}
        self.assertTrue(QEMU.check_native_scaler([source, stock], True, False)["preview_scaler_matches_stock"])
        result = QEMU.check_native_scaler([source, centered] * 2, True, True)
        self.assertTrue(result["centered_unit_scale"])
        self.assertFalse(result["preview_scaler_matches_stock"])
        self.assertFalse(result["raw_preview_field_of_view_verified"])
        self.assertFalse(QEMU.check_native_scaler([source, scaled], True, True, True)["centered_unit_scale"])
        for invalid in ([], [source], [centered], [source, scaled], [source, stock],
                        [source, centered, source, scaled], [{"ccnr_yc_geometry": [6000, 2512]}, centered],
                        [source, {"ccnr_scaler_q12": [4096, 4096, 12800, 12803, 744 << 12, 4781]}]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                QEMU.check_native_scaler(invalid, True, True)

    def test_raw_pair_checks_metadata_payloads_and_all_previous_files(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow unavailable; use the existing analysis image")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            before, after = root / "before", root / "after"
            before.mkdir()
            after.mkdir()
            raw = {"path": "test.ARW", "strip_offset": 196, "strip_bytes": 4}
            images = {"test.JPG": {}}
            buffer = io.BytesIO()
            Image.new("RGB", (160, 120)).save(buffer, format="JPEG")
            thumbnail = buffer.getvalue()
            data = bytearray(200 + len(thumbnail))
            struct.pack_into("<2sHI", data, 0, b"II", 42, 8)
            for offset, entries, next_ifd in (
                    (8, [(330, 4, 1, 88), (513, 4, 1, 192), (514, 4, 1, 4)], 52),
                    (52, [(513, 4, 1, 200), (514, 4, 1, len(thumbnail))], 0),
                    (88, [(258, 3, 1, 14), (0x74C7, 4, 2, 144), (0x74C8, 4, 2, 152),
                          (0xC61D, 4, 1, 16383)], 0)):
                struct.pack_into("<H", data, offset, len(entries))
                for index, entry in enumerate(entries):
                    struct.pack_into("<HHII", data, offset + 2 + 12 * index, *entry)
                struct.pack_into("<I", data, offset + 2 + 12 * len(entries), next_ifd)
            struct.pack_into("<4I", data, 144, 12, 324, 6000, 3376)
            data[192:] = b"jpegdata" + thumbnail
            for folder in (before, after):
                (folder / "test.ARW").write_bytes(data)
                (folder / "test.JPG").write_bytes(b"example")
            QEMU.inspect_raw_pair(before, raw, images)
            self.assertEqual(raw["crop_origin"], [12, 324])
            self.assertEqual(raw["crop_size"], [6000, 3376])
            self.assertEqual(raw["thumbnail_size"], [160, 120])
            QEMU.inspect_raw_pair(after, dict(raw), images, raw)
            QEMU.check_prior_media(before, after)
            with self.assertRaisesRegex(ValueError, "matching JPEG"):
                QEMU.inspect_raw_pair(after, dict(raw), {"other.JPG": {}}, raw)
            for offset, message in ((148, "crop metadata"), (156, "crop metadata"), (196, "raw_strip"),
                                    (192, "raw_preview"), (205, "raw_thumbnail")):
                damaged = bytearray(data)
                damaged[offset] ^= 1
                (after / "test.ARW").write_bytes(damaged)
                with self.assertRaisesRegex(ValueError, message):
                    QEMU.inspect_raw_pair(after, dict(raw), images, raw)
                with self.assertRaisesRegex(ValueError, "Earlier capture"):
                    QEMU.check_prior_media(before, after)

    def test_native_preview_uses_full_extent_from_already_cropped_main(self):
        main = {"stage": "main", "input": [6000, 4000], "output": [240, 2512],
                "scale_phase_q12": [4096, 4096, 0, 744 << 12], "dimensions": [6000, 2512, 6000, 2512]}
        for wide, width in ((True, 1920), (False, 1616)):
            geometry = [width, 1080, width, 1080, 0, 0, width, 1080, 0, 0, width, 1080]
            extent = [420702208, 1920 * 1080 * 2]
            preview = {"stage": "preview", "input": [72, 2512], "output": [width, 1080],
                       "scale_phase_q12": [12800 if wide else 15207, 9526, 4352, 3251],
                       "dimensions": [6000, 2512, width, 1080], "output_extent": extent}
            rows = [{"ccnr_resize": main}, {"ccnr_resize": preview}]
            self.assertEqual(QEMU.native_preview_source(rows, geometry, wide), extent)
            smaller = dict(preview, output_extent=[extent[0], 1616 * 1080 * 2])
            with self.assertRaisesRegex(ValueError, "output extent"):
                QEMU.native_preview_source([rows[0], {"ccnr_resize": smaller}], geometry, wide)
            recropped = list(geometry)
            recropped[5] = 140
            with self.assertRaisesRegex(ValueError, "source geometry"):
                QEMU.native_preview_source(rows, recropped, wide)
            for changed in (dict(preview, input=[72, 3376]), dict(main, output=[240, 3376]),
                            dict(preview, output_extent=[extent[0] + 32, extent[1]]),
                            dict(preview, scale_phase_q12=[12800, 12803, 4352, 4781])):
                with self.subTest(wide=wide, changed=changed), self.assertRaises(ValueError):
                    QEMU.native_preview_source(rows + [{"ccnr_resize": changed}], geometry, wide)

    def test_preview_coverage_keeps_retries_separate_and_counts_each_column_once(self):
        def strip(left, columns):
            return {"ccnr_resize": {"stage": "preview", "output": [1920, 1080, 0, 0, 1920, 1080,
                                                                   left, 0, columns, 1080]}}

        start = {"ccnr_scaler_q12": [4096, 4096, 12800, 9526, 744 << 12, 3251]}
        rows = [start, strip(0, 1920), start, strip(0, 1000), strip(900, 1010)]
        result = QEMU.preview_strip_coverage(rows, True)
        self.assertEqual(result["columns_per_pass"], [1920, 1910])
        self.assertFalse(result["last_pass_complete"])
        self.assertTrue(QEMU.preview_strip_coverage(rows + [strip(1910, 10)], True)["last_pass_complete"])
        for invalid in ([strip(0, 1920)], [start, strip(1910, 11)], [start, strip(0, 0)]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                QEMU.preview_strip_coverage(invalid, True)

    @staticmethod
    def strip_pass(count=125, retry=False, remaining=5):
        rows = [{"ccnr_scaler_q12": [4096, 4096, 15207, 15170, 0, 5737]}]
        for left in range(0, 6000, 240):
            rows.append({"ccnr_resize": {"stage": "main", "input": [6000, 4000, 0, 0, 6000, 4000, left, 0, 240, 4000],
                                         "output": [240, 4000, 0, 0, 240, 4000, 0, 0, 240, 4000]}})
        left = 0
        preview_widths = [18] + [12, 14] * 57 + [12] * 9 + [8]
        for index, width in enumerate(([32, 64] + [48] * 123 + [32])[:count + 1]):
            canvas, offset = {32: (40, 8), 48: (64, 8), 64: (72, 0)}[width]
            if index:
                columns = preview_widths[index - 1]
                rows.append({"ccnr_resize": {"stage": "preview",
                             "input": [canvas, 4000, 0, 0, canvas, 4000, 0, 0, canvas, 4000],
                             "output": [1616, 1080, 0, 0, 1616, 1080, left, 0, columns, 1080]}})
                left += columns
            rows.append({"strip_transfer": {"modes": [2, 2],
                         "input": [0, 1, canvas, 4000, 0, 0, canvas, 4000, offset, 0, width, 4000],
                         "output": [0, 2, width, 4000, 0, 0, width, 4000, 0, 0, width, 4000]}})
            window = [0, 0, width, 4000] if index else [16, 0, 16, 4000]
            rows.append({"tanz_input": {"stage": "encode" if index else "ready", "format": [3, 2],
                         "frame": [6000, 4000], "geometry": [0x30000000, width, 4000, 0, 0, width, 4000, *window]}})
        if retry:
            rows.extend([{"ccnr_wait_error": -50}, {"ccnr_timeout": {"caller": "0x636b97d3"}}])
        rows.append({"ccnr_end": {"retry_flag": int(retry), "remaining": remaining}})
        if not retry:
            rows.append({"ccnr_complete": 0})
        return rows

    def test_strip_chain_separates_ready_retry_and_user_call_order(self):
        rows = self.strip_pass()
        chain = QEMU.audit_strip_chain(rows + [{"label": "make_still_info"}], False, False)
        self.assertTrue(chain["clean_single_pass"])
        self.assertEqual(chain["passes"][0]["encoder_columns"], 6000)
        self.assertEqual(chain["passes"][0]["encoder_strips"], 125)
        self.assertEqual(chain["user_calls_before_completion"], [])
        self.assertEqual(chain["user_calls_after_completion"], ["make_still_info"])
        self.assertFalse(chain["pixel_coverage_verified"])
        first = self.strip_pass(124, retry=True)
        chain = QEMU.audit_strip_chain(first + self.strip_pass(123, remaining=4), False, False)
        self.assertFalse(chain["clean_single_pass"] or chain["last_pass_complete"])
        self.assertEqual([(item["encoder_columns"], item["preview_columns"]) for item in chain["passes"]],
                         [(5968, 1608), (5920, 1596)])
        self.assertEqual(chain["passes"][0]["wait_errors"], [-50])
        self.assertEqual(chain["passes"][0]["timeouts"], ["0x636b97d3"])
        recovered = QEMU.audit_strip_chain(first + self.strip_pass(remaining=4), False, False)
        self.assertTrue(recovered["last_pass_complete"])
        self.assertFalse(recovered["clean_single_pass"])
        self.assertFalse(QEMU.audit_strip_chain(rows[:1] + rows[2:], False, False)["clean_single_pass"])

    def test_strip_chain_rejects_missing_transfers_foreign_geometry_and_false_completion(self):
        rows = self.strip_pass()
        for invalid in (rows[:-1], rows[:-2] + rows[-1:], rows + rows[-1:], rows[:-4] + rows[-3:],
                        rows[:-5] + rows[-4:], self.strip_pass(124, retry=True) + rows,
                        rows[:-2] + [{"ccnr_end": {"retry_flag": 2, "remaining": 5}}] + rows[-1:],
                        rows[:-2] + [{"ccnr_resize": {"stage": "unknown"}}] + rows[-2:]):
            with self.assertRaises(ValueError):
                QEMU.audit_strip_chain(invalid, False, False)
        for event, field, index, value in (("strip_transfer", "input", 8, 0), ("strip_transfer", "output", 1, 4),
                                           ("tanz_input", "geometry", 1, 48), ("tanz_input", "frame", 1, 2512),
                                           ("tanz_input", "format", 0, 1), ("ccnr_resize", "output", 1, 3376)):
            changed = self.strip_pass()
            next(row[event] for row in changed if event in row)[field][index] = value
            with self.subTest(event=event, field=field), self.assertRaises(ValueError):
                QEMU.audit_strip_chain(changed, False, False)

    def test_codec_cross_check_rejects_missing_height_wrong_order_and_wrong_sort_count(self):
        chain = QEMU.audit_strip_chain(self.strip_pass(), False, False)
        ready = ("cxd90014-sa0: wr +0x110 = 0x01001800\n"
                 "cxd90014-sa: tanz_ready pa=0x15ef8000 w=1 h=4000 pitch=32 src_yc=0xff040000 rpt=0\n")
        strips = [f"cxd90014-sa: jpeg_encode op=0x1900 w={width // 16} h=4000 pitch={width} src_yc=0xff040000\n"
                  for width in [64] + [48] * 123 + [32]]
        sort = "cxd90014-sa: tanz_sort pa=0x15ef8980 d00=0x0000007d\n"
        log = ready + "".join(strips) + sort
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "codec.log"
            path.write_text(log, encoding="utf-8")
            QEMU.check_codec_strips([chain], QEMU.summarize_codec_log(path))
            for invalid in (log.replace(" h=4000", "", 1), log.replace("7d", "7b"), ready + "".join(strips),
                            ready + "".join(reversed(strips)) + sort, log.replace("h=4000", "h=2512", 2), log * 2):
                path.write_text(invalid, encoding="utf-8")
                with self.assertRaises(ValueError):
                    QEMU.check_codec_strips([chain], QEMU.summarize_codec_log(path))

    def test_codec_summary_tracks_retries_devices_and_the_width_before_preview_encoding(self):
        first = "cxd90014-sa: jpeg_encode op=0x1900 pa=0x15ef8000 w=4 h=2512 pitch=64 src_yc=0xff040000\n"
        middle = first.replace("w=4", "w=3").replace("pitch=64", "pitch=48")
        ready = "cxd90014-sa: tanz_ready pa=0x15ef8000\n"
        sort = "cxd90014-sa: tanz_sort pa=0x15ef8980\n"
        log = ("cxd90014-sa1: wr +0x110 = 0x01001800\n" + ready + first + middle * 123 +
               "cxd90014-sa0: wr +0x110 = 0x01001800\n" + ready + first +
               "cxd90014-sa1: wr +0x110 = 0x01001800\n" + ready + first + middle * 122 +
               first.replace("op=0x1900", "op=0x1600") + sort +
               "cxd90014-sa: tanz_sort ok ecs_len=364633\n")
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "codec.log"
            path.write_text(log, encoding="utf-8")
            summary = QEMU.summarize_codec_log(path)
        self.assertTrue(summary["diagnostic_only"])
        self.assertEqual(summary["unattributed_events"], 0)
        attempts = summary["tanz_passes"]
        self.assertEqual([entry["device"] for entry in attempts], [1, 0, 1])
        self.assertEqual([entry["strip_width_sum_pixels"] for entry in attempts], [5968, 64, 5920])
        self.assertEqual(attempts[0]["sorts"], [])
        self.assertEqual(attempts[2]["sorts"], [{"strip_width_sum_pixels": 5920, "strip_count": 123}])

    def test_codec_summary_does_not_infer_width_for_unobserved_or_unattributed_layouts(self):
        encode = "cxd90014-sa: jpeg_encode op=0x1900 pa=0x15ef8000 w=3 h=2512 pitch=64 src_yc=0xff040000\n"
        log = (encode + "cxd90014-sa1: wr +0x110 = 0x01001800\n" +
               "cxd90014-sa: tanz_ready pa=0x15ef8000\n" + encode +
               "cxd90014-sa: tanz_sort pa=0x15ef8980\n")
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "codec.log"
            path.write_text(log, encoding="utf-8")
            summary = QEMU.summarize_codec_log(path)
        self.assertEqual(summary["unattributed_events"], 1)
        attempt = summary["tanz_passes"][0]
        self.assertEqual(attempt["unclassified_strips"], 1)
        self.assertEqual(attempt["sorts"], [{"strip_width_sum_pixels": None, "strip_count": 1}])

    def test_private_preview_restores_the_completed_object_and_rejects_a_foreign_return_stack(self):
        observer, memory, _ = self.preview_fixture(False)
        observer.rows.append({})
        memory[0x20000:0x200B8] = b"B" * 0xB8
        original_command = observer.remote.command.side_effect
        observer.remote.command.side_effect = lambda packet: "OK" if packet.startswith("G") else original_command(packet)
        call = {"stack": 0x27000, "object_pointer": 0x20000, "object_before": b"A" * 0xB8,
                "registers": "01234567"}
        observer.preview_call = call
        before = bytes(memory)
        with self.assertRaisesRegex(RuntimeError, "Concurrent caller"):
            observer.restore_preview_caller(0x27800)
        self.assertEqual(bytes(memory), before)
        observer.remote.command.assert_not_called()
        observer.restore_preview_caller(0x27000)
        self.assertEqual(memory[0x20000:0x200B8], b"A" * 0xB8)
        self.assertEqual(bytes(memory[:0x20000]), before[:0x20000])
        self.assertEqual(bytes(memory[0x200B8:]), before[0x200B8:])
        self.assertIsNone(observer.preview_call)
        self.assertTrue(observer.rows[-1]["private_preview_caller_restored"])
        self.assertIn(unittest.mock.call("G01234567"), observer.remote.command.call_args_list)

    def test_repeated_ccnr_preparation_keeps_the_original_crop_and_rejects_changed_dimensions(self):
        for reset_yc, changed in ((False, False), (True, False), (False, True)):
            with self.subTest(reset_yc=reset_yc, changed=changed), tempfile.TemporaryDirectory() as temporary:
                observer, memory, _ = self.preview_fixture(False)
                observer.out_dir = Path(temporary)
                observer.crop = True
                request, link, primary, obj = 0x21000, 0x20000, 0x22000, 0x24000
                struct.pack_into("<I", memory, request + 0x10, link)
                struct.pack_into("<3I", memory, link, primary, primary, primary)
                struct.pack_into("<2I", memory, primary + 0x10, 6000, 4000)
                source_yc = struct.pack("<12H", 6000, 4000, 6000, 4000, 0, 0, 6000, 4000,
                                        0, 0, 6000, 4000)
                cropped_yc = struct.pack("<12H", 6000, 2512, 6000, 4000, 0, 744, 6000, 2512,
                                         0, 0, 6000, 2512)
                memory[obj + 0x90:obj + 0xA8] = source_yc
                crop = struct.pack("<4I", 0, 744, 6000, 2512)
                plan = bytearray(64)
                struct.pack_into("<6H", plan, 0, 6000, 4000, 6000, 2512, 0, 744)
                plan[48:] = crop
                events = [0x636B9F30, 0x636BA2D0] * 2
                position = 0
                observer.remote.read_reg.side_effect = lambda register: {
                    0: obj, 1: request, 5: obj, 13: 0x27800, 15: events[position]}.get(register, 0)
                observer.remote.read_packet.return_value = "T05thread:01;"
                def step(thread):
                    nonlocal position
                    if position == 1:
                        if reset_yc:
                            memory[obj + 0x90:obj + 0xA8] = source_yc
                        if changed:
                            struct.pack_into("<2I", memory, primary + 0x10, 4240, 2832)
                    if position == len(events) - 1:
                        observer.stop_requested.set()
                    else:
                        position += 1
                    return "T05thread:01;"
                observer.remote.step_over.side_effect = step
                with patch.object(QEMU, "prepare_plan", return_value=bytes(plan)) as prepare, \
                        patch.object(QEMU, "prepare_yc_plan", return_value=cropped_yc + crop) as prepare_yc, \
                        patch.dict("sys.modules", {"tools.research.gdb_rsp": Mock(parse_tid=lambda packet: "01")}):
                    observer.observe()
                prepare.assert_called_once()
                if changed:
                    self.assertIn("Repeated CCNR request changed", observer.errors[0])
                    self.assertEqual(struct.unpack_from("<2I", memory, primary + 0x10), (4240, 2832))
                else:
                    self.assertFalse(observer.errors)
                    self.assertEqual(struct.unpack_from("<2I", memory, primary + 0x10), (6000, 2512))
                    self.assertEqual(memory[obj + 0x90:obj + 0xA8], cropped_yc)
                    self.assertEqual(prepare_yc.call_count, 2 if reset_yc else 1)

    def test_user_dmm_reply_uses_dynamic_reply_id_and_verified_extent_layout(self):
        data = struct.pack("<HhHHHHIII", 0x8001, 0, 42, 0x1234, 1, 0,
                           QEMU.PREVIEW_RESOURCE_UNIT, 0x3E980A00, 1024000)
        result = QEMU.inspect_user_resource(data)
        self.assertEqual((result["handle"], result["reply_id"], result["address"], result["capacity"]),
                         (42, 0x1234, 0x3E980A00, 1024000))
        for offset, format_, value in ((0, "H", 1), (2, "h", -3), (4, "H", 0xFFFF),
                                        (8, "H", 2), (12, "I", 0x1B9),
                                        (16, "I", 0x97800000), (20, "I", 4096)):
            invalid = bytearray(data)
            struct.pack_into("<" + format_, invalid, offset, value)
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                QEMU.inspect_user_resource(invalid)
        with self.assertRaises(ValueError):
            QEMU.inspect_user_resource(data[:-1])

    def test_user_dmm_call_requires_user_mode_and_keeps_thumb_state(self):
        for cpsr in (0x30, 0x33):
            with self.subTest(cpsr=cpsr):
                observer, memory, _ = self.preview_fixture(False)
                observer.rows.append({})
                observer.user_allocator = {"allocate": {"address": 0x28000, "signature": bytes(16).hex()}}
                observer.remote.command.side_effect = lambda packet: "01234567" if packet == "g" else "OK"
                observer.remote.read_reg.return_value = cpsr
                before = bytes(memory)
                if cpsr == 0x33:
                    with self.assertRaisesRegex(RuntimeError, "user-mode Thumb"):
                        observer.call_user_resource(0x6000, 0x27800, "allocate")
                else:
                    observer.call_user_resource(0x6000, 0x27800, "allocate")
                    self.assertEqual(observer.pending_user_resource["stack"], 0x277F0)
                    self.assertEqual(observer.pending_user_resource["registers"], "01234567")
                    writes = {int(call.args[0][1:].split("=")[0], 16):
                              int.from_bytes(bytes.fromhex(call.args[0].split("=")[1]), "little")
                              for call in observer.remote.command.call_args_list if call.args[0].startswith("P")}
                    self.assertEqual(writes, {0: QEMU.PREVIEW_RESOURCE_UNIT, 1: 0, 2: 0, 3: 0,
                                              13: 0x277F0, 14: 0x6001, 15: 0x28000, 25: 0x30})
                self.assertEqual(bytes(memory), before)

    def test_user_dmm_probe_rejects_a_foreign_caller_without_restoring_into_it(self):
        observer, _, _ = self.preview_fixture(False)
        observer.rows.append({})
        observer.user_allocator = {"allocate": {"address": 0x28000, "signature": bytes(16).hex()}}
        observer.remote.command.side_effect = lambda packet: "01234567" if packet == "g" else "OK"
        observer.remote.read_reg.return_value = 0x30
        observer.call_user_resource(0x6000, 0x27800, "allocate")
        observer.remote.command.reset_mock()
        observer.remote.send_packet.reset_mock()
        observer.remote.read_reg.side_effect = lambda register: {13: 0x26000, 15: 0x6000}.get(register, 0)
        observer.remote.read_packet.return_value = "T05thread:02;"
        with patch.dict("sys.modules", {"tools.research.gdb_rsp": Mock(parse_tid=lambda packet: "02")}):
            observer.observe()
        self.assertIn("Concurrent caller", observer.errors[0])
        self.assertFalse(observer.user_resource["events"])
        observer.remote.command.assert_not_called()
        observer.remote.send_packet.assert_called_once_with("vCont;c")

    def test_user_dmm_probe_closes_lease_frees_reply_and_restores_original_caller(self):
        self.check_user_resource_cycle(False)

    def test_user_dmm_lease_survives_caller_restore_and_is_closed_from_a_later_user_context(self):
        self.check_user_resource_cycle(True)

    def test_user_dmm_lease_is_closed_before_a_deferred_preview_error_is_reported(self):
        self.check_user_resource_cycle(True, "synthetic encoder failure")

    def check_user_resource_cycle(self, retained, preview_error=None):
        with tempfile.TemporaryDirectory() as temporary:
            observer, memory, still_info = self.preview_fixture(False)
            observer.out_dir = Path(temporary)
            observer.crop = observer.crop_preview = False
            observer.user_preview_memory = retained
            observer.rows.append({"pc": "0x6000"})
            observer.library_breakpoints = {0x6000: {"label": "make_write_still", "signature": bytes(8).hex()}}
            observer.user_allocator = {name: {"address": 0x28000 + index * 0x100, "signature": bytes(16).hex()}
                                       for index, name in enumerate(("allocate", "close_free", "free_reply"))}
            struct.pack_into("<HhHHHHIII", memory, 0x20000, 0x8001, 0, 42, 0x1234, 1, 0,
                             QEMU.PREVIEW_RESOURCE_UNIT, 0x3E980A00, 1024000)
            original = {0: 7, 1: 0x24000, 2: still_info, 13: 0x27800, 15: 0x6000, 25: 0x30}
            registers = dict(original)
            original_command = observer.remote.command.side_effect
            def command(packet):
                if packet == "g":
                    return "01234567"
                if packet.startswith("G"):
                    registers.clear()
                    registers.update(original)
                    observer.stop_requested.set()
                    return "OK"
                if packet.startswith("P"):
                    index, value = packet[1:].split("=")
                    registers[int(index, 16)] = int.from_bytes(bytes.fromhex(value), "little")
                    return "OK"
                return original_command(packet)
            observer.remote.command.side_effect = command
            observer.remote.read_reg.side_effect = lambda register: registers.get(register, 0)
            observer.remote.read_packet.return_value = "T05thread:01;"
            observer.remote.interrupt.return_value = "T02thread:01;"
            observer.remote.step_over.return_value = "T05thread:01;"
            arguments = []
            def resume(packet):
                pending = observer.pending_user_resource
                if pending and registers[15] != pending["return_pc"]:
                    arguments.append((pending["phase"], registers[0]))
                    registers[0] = {"allocate": 0x20000, "close_free": 1, "free_reply": 0}[pending["phase"]]
                    registers[13], registers[15] = pending["stack"], pending["return_pc"]
            observer.remote.send_packet.side_effect = resume
            observer.call_user_resource(0x6000, 0x27800, "allocate")
            # The first resume has already executed the allocation in this synchronous fixture.
            arguments.clear()
            with patch.dict("sys.modules", {"tools.research.gdb_rsp": Mock(parse_tid=lambda packet: "01")}):
                observer.observe()
            self.assertFalse(observer.errors)
            if retained:
                self.assertTrue(observer.user_resource["allocated"])
                self.assertFalse(observer.user_resource["released"])
                self.assertFalse(observer.user_resource["reply_freed"])
                self.assertEqual(observer.user_resource["owner"], "user_dmm")
                self.assertIs(observer.user_resource, observer.preview_resource)
                self.assertEqual(observer.user_resource["address"], 0x3E980A00)
                self.assertEqual(registers, original)
                self.assertEqual([event["phase"] for event in observer.user_resource["events"]], ["allocate"])
                # Cleanup starts from a later caller, not the allocation caller's saved registers.
                original.update({0: 9, 13: 0x26000, 15: 0x6100})
                registers.clear()
                registers.update(original)
                previous = observer
                observer = QEMU.GeometryObserver(previous.remote, previous.library, False, previous.out_dir,
                    {0x6100: previous.library_breakpoints[0x6000]}, user_allocator=previous.user_allocator,
                    user_preview_memory=True, user_resource=previous.user_resource)
                self.assertTrue(observer.user_resource_transferred)
                observer.preview_error = preview_error
                # The next stock writer closes the transferred lease even without crop edits.
                with patch.dict("sys.modules", {"tools.research.gdb_rsp": Mock(parse_tid=lambda packet: "01")}):
                    observer.observe()
                if preview_error:
                    self.assertEqual(observer.errors, ["RuntimeError: " + preview_error])
                else:
                    self.assertFalse(observer.errors)
                self.assertTrue(observer.preview_resource["released"])
            self.assertTrue(all(observer.user_resource[key] for key in ("allocated", "released", "reply_freed")))
            self.assertEqual([event["phase"] for event in observer.user_resource["events"]],
                             ["allocate", "close_free", "free_reply"])
            phases = [("close_free", 42), ("free_reply", 0x20000)]
            self.assertEqual(arguments, phases)
            self.assertIsNone(observer.pending_user_resource)
            self.assertEqual(registers, original)

    def test_user_dmm_lease_cannot_be_freed_through_the_kernel_client_api(self):
        observer, memory, _ = self.preview_fixture(False)
        observer.user_preview_memory = True
        before = bytes(memory)
        with self.assertRaisesRegex(RuntimeError, "user-mode close/free"):
            observer.call_preview_resource(0x636A90D4, 0x6780, False)
        observer.remote.command.assert_not_called()
        self.assertEqual(bytes(memory), before)

    def test_failed_user_preview_skips_mapping_until_the_safe_user_cleanup_boundary(self):
        with tempfile.TemporaryDirectory() as temporary:
            observer, _, _ = self.preview_fixture(False)
            observer.out_dir = Path(temporary)
            observer.native_preview_memory = observer.user_preview_memory = True
            observer.preview_error = "synthetic encoder failure"
            observer.library_breakpoints = {0x6000: {"label": "jpg_info_return", "signature": bytes(8).hex()}}
            observer.jpg_inputs[0x27838] = 0x20000
            observer.remote.read_reg.side_effect = lambda register: {
                4: 0x20000, 13: 0x27800, 15: 0x6000}.get(register, 0)
            observer.remote.read_packet.return_value = "T05thread:01;"
            def finish_step(thread):
                observer.stop_requested.set()
                return "T05thread:01;"
            observer.remote.step_over.side_effect = finish_step
            with patch.dict("sys.modules", {"tools.research.gdb_rsp": Mock(parse_tid=lambda packet: "01")}):
                observer.observe()
            self.assertFalse(observer.errors)
            self.assertFalse(observer.preview_regions)
            self.assertFalse(observer.jpg_inputs)

    def test_rejected_native_allocation_is_closed_before_the_original_error_is_reported(self):
        for address, expected in ((0x97800000, "unsupported physical extent"),
                                  (0x18000000, "alias mismatch")):
            with self.subTest(address=address):
                observer, memory, _ = self.preview_fixture(False)
                observer.native_preview_memory = True
                struct.pack_into("<HhHH4I", memory, 0x20000, 0x8001, 0, 42, 0x55,
                                 1, QEMU.PREVIEW_RESOURCE_UNIT, address, 1024000)
                call = {"allocate": True, "return_pc": 0x636A90D4, "output": 0x20000,
                        "registers": "01234567", "stack": 0x27400, "original_stack": bytes(8)}
                observer.pending_resource = call
                observer.initialize_native_preview_header = Mock(side_effect=RuntimeError("alias mismatch"))
                observer.remote.read_reg.side_effect = lambda register: {
                    0: 0, 13: 0x27800, 15: 0x636A90D4}.get(register, 0)
                observer.remote.read_packet.return_value = "T05thread:01;"
                original_command = observer.remote.command.side_effect
                observer.remote.command.side_effect = lambda packet: (
                    "OK" if packet.startswith("G") else original_command(packet))
                def release(pc, stack, allocate):
                    observer.pending_resource = {**call, "allocate": False}
                observer.call_preview_resource = Mock(side_effect=release)
                with patch.dict("sys.modules", {"tools.research.gdb_rsp": Mock(parse_tid=lambda packet: "01")}):
                    observer.observe()
                observer.call_preview_resource.assert_called_once_with(0x636A90D4, 0x27800, False)
                self.assertTrue(observer.preview_resource["released"])
                self.assertIsNone(observer.pending_resource)
                self.assertIn(expected, observer.errors[0])

    def test_synthetic_preview_comparison_rejects_decodeable_corruption_without_claiming_real_pixels(self):
        image = {"width": 6000, "height": 2512, "exif_size": [6000, 2512],
                 "frame_sizes": [[6000, 2512], [688, 288]], "preview_rgb_mae": [[0.58, 0.31, 1.14]]}
        observations = [{"candidate_ccnr_crop": [6000, 4000, 6000, 2512, 0, 744]},
                        {"jpeg_private_preview": {"candidate_size": [688, 288]}}]
        checks = QEMU.capture_checks({"test.JPG": image}, None, observations, True, True, True)
        self.assertTrue(checks["synthetic_preview_matches_main"])
        self.assertFalse(checks["preview_pixels_verified"])
        self.assertFalse(checks["pixel_crop_verified"])
        for metric in ([], [[120.4, 111.0, 122.6]], [[0, 0, 8.1]]):
            with self.subTest(metric=metric), self.assertRaisesRegex(ValueError, "main image pattern"):
                QEMU.capture_checks({"test.JPG": {**image, "preview_rgb_mae": metric}}, None,
                                    observations, True, True, True)

    def test_crop_only_and_stock_controls_reject_corrupt_main_with_the_original_preview(self):
        for crop in (False, True):
            image = {"width": 6000, "height": 2512 if crop else 4000,
                     "exif_size": [6000, 2512 if crop else 4000],
                     "frame_sizes": [[6000, 2512 if crop else 4000], [1616, 1080]],
                     "preview_rgb_mae": [[0.21, 0.11, 0.42]]}
            observations = [{"candidate_ccnr_crop": [6000, 4000, 6000, 2512, 0, 744]}] if crop else []
            with self.subTest(crop=crop):
                checks = QEMU.capture_checks({"test.JPG": image}, None, observations, crop,
                                             synthetic_preview=True)
                self.assertTrue(checks["synthetic_preview_matches_main"])
                self.assertIsNone(checks["preview_size_matches_plan"])
                image["preview_rgb_mae"] = [[110.42, 108.52, 112.87]]
                with self.assertRaisesRegex(ValueError, "main image pattern"):
                    QEMU.capture_checks({"test.JPG": image}, None, observations, crop,
                                        synthetic_preview=True)

    def test_private_resize_and_encoder_share_output_format_and_reject_unknown_source_before_writing(self):
        for native_format in (None, struct.pack("<2I", 0, 1), *QEMU.PREVIEW_FORMATS):
            with self.subTest(native_format=native_format), tempfile.TemporaryDirectory() as temporary:
                observer, memory, _ = self.preview_fixture(False)
                observer.out_dir = Path(temporary)
                observer.preview_call = {"source_address": 0x1A000}
                observer.preview_resize = {"source_address": 0x1A000}
                observer.preview_source_format = native_format
                observer.ccnr_crop = {"preview_plan": bytes(40)}
                memory[0x18060:0x18068] = struct.pack("<2I", 3, 4)
                program_counters = iter((0x636BD0BC, 0x63C6B3F4))
                def read_register(register):
                    if register == 15:
                        return next(program_counters)
                    return {1: 0x18000, 2: 0x22000, 6: 0x25000, 13: 0x27800}.get(register, 0)
                observer.remote.read_reg.side_effect = read_register
                observer.remote.read_packet.return_value = "T05thread:01;"
                observer.remote.interrupt.return_value = "T02thread:01;"
                before = bytes(memory)
                def finish_step(thread):
                    if len(observer.rows) == 2:
                        observer.stop_requested.set()
                    return "T05thread:01;"
                observer.remote.step_over.side_effect = finish_step
                with patch.dict("sys.modules", {"tools.research.gdb_rsp": Mock(parse_tid=lambda packet: "01")}):
                    observer.observe()
                if native_format not in QEMU.PREVIEW_FORMATS:
                    self.assertIn("native packed YC", observer.errors[0])
                    self.assertEqual(bytes(memory), before)
                else:
                    self.assertFalse(observer.errors)
                    expected_format = native_format
                    self.assertEqual(bytes(memory[0x180D8:0x180E0]), expected_format)
                    self.assertEqual(bytes(memory[0x2205C:0x22064]), expected_format)
                    self.assertEqual(bytes(memory[0x18060:0x18068]), before[0x18060:0x18068])
                    self.assertEqual(observer.preview_source_format, native_format)
                    self.assertEqual(observer.preview_resize["format"], expected_format)

    def test_preview_mapping_uses_owned_capacity_and_rejects_other_file_segments(self):
        info = bytearray(0xC0)
        struct.pack_into("<2I", info, 0x80, 0x10000, 0x1000)
        struct.pack_into("<2I", info, 0x90, 0x11000, 0x1000)
        struct.pack_into("<2I", info, 0xB0, 0x12000, 0x1000)
        region = struct.pack("<2I", 0x10000, 0x8000)
        plan = QEMU.inspect_preview_mapping(info, region, 0x2800)
        self.assertEqual(plan, {"base": 0x10000, "capacity": 0x8000,
                                "preview_offset": 0x2000, "private_mapping_bytes": 0x6000})
        with self.assertRaisesRegex(ValueError, "writer padding exceed"):
            QEMU.inspect_preview_mapping(info, region, 0x6000)
        for invalid_region in (region[:-1], struct.pack("<2I", 0x10001, 0x4000),
                               struct.pack("<2I", 0x10000, 0x2000)):
            with self.assertRaises(ValueError):
                QEMU.inspect_preview_mapping(info, invalid_region, 0x2800)
        struct.pack_into("<2I", info, 0xA0, 0x14000, 0x1000)
        with self.assertRaisesRegex(ValueError, "another file segment"):
            QEMU.inspect_preview_mapping(info, region, 0x2800)

    def test_private_preview_allocation_requires_actual_capacity_when_encoded_length_is_smaller(self):
        observer, memory, still_info = self.preview_fixture(False)
        observer.native_preview_memory = True
        observer.preview_regions = {0x5000: {"base": 0x8000, "capacity": 0x8000,
                                           "preview_offset": 0, "private_mapping_bytes": 0x8000}}
        observer.preview_bytes = bytes(0x1800)
        observer.allocator = {"address": 0x28000, "signature": bytes(16).hex()}
        original_command = observer.remote.command.side_effect
        observer.remote.command.side_effect = lambda packet: (
            "01234567" if packet == "g" else "OK" if packet.startswith("P") else original_command(packet))
        observer.remote.read_reg.return_value = 0x30
        observer.allocate_preview(0x6000, 0x27000, still_info)
        self.assertEqual(observer.pending_allocation["size"], 0x8000)
        observer.preview_regions.clear()
        before = bytes(memory)
        with self.assertRaisesRegex(RuntimeError, "owning mapping"):
            observer.allocate_preview(0x6000, 0x27000, still_info)
        self.assertEqual(bytes(memory), before)

    def test_private_encoder_failure_restores_caller_and_requests_native_release(self):
        for status in (0, 1):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as temporary:
                observer, memory, _ = self.preview_fixture()
                observer.out_dir = Path(temporary)
                observer.native_preview_memory = True
                observer.preview_resource = {"handle": 42, "released": False}
                observer.preview_call = {"result": 0x20000, "output_address": 0x18000000,
                                         "header_reserved_bytes": 0xA4, "registers": "01234567",
                                         "stack": 0x27800, "object_pointer": 0x21000,
                                         "object_before": bytes(0xB8)}
                struct.pack_into("<2I", memory, 0x20000, 100, 0)
                observer.physical_read = Mock(return_value=b"invalid encoded preview")
                observer.remote.read_reg.side_effect = lambda register: {
                    0: status, 13: 0x27800, 15: 0x636A90D4}.get(register, 0)
                observer.remote.read_packet.return_value = "T05thread:01;"
                observer.remote.command.side_effect = lambda packet: "OK"
                observer.call_preview_resource = Mock(side_effect=lambda *args: observer.stop_requested.set())
                with patch.dict("sys.modules", {"tools.research.gdb_rsp": Mock(parse_tid=lambda packet: "01")}):
                    observer.observe()
                observer.call_preview_resource.assert_called_once_with(0x636A90D4, 0x27800, False)
                observer.remote.command.assert_any_call("G01234567")
                self.assertIsNone(observer.preview_call)
                self.assertIsNotNone(observer.preview_error)
                self.assertFalse(observer.errors)

    def test_native_preview_header_initializes_only_verified_owned_physical_memory(self):
        observer, _, _ = self.preview_fixture()
        observer.preview_resource = {"handle": 42, "address": 0x18000000, "released": False}
        observer.rows.append({})
        stale = bytes([0xEB]) * 0xA4
        observer.memory = Mock(return_value=stale)
        observer.write = Mock()
        observer.physical_read = Mock(side_effect=[stale, bytes(0xA4)])
        observer.initialize_native_preview_header()
        observer.write.assert_called_once_with(0x78000000, stale, bytes(0xA4))
        observer.memory.assert_called_once_with(0x78000000, 0xA4)
        observer.write.reset_mock()
        observer.physical_read = Mock(return_value=bytes(0xA4))
        with self.assertRaisesRegex(RuntimeError, "linear alias"):
            observer.initialize_native_preview_header()
        observer.write.assert_not_called()
        observer.preview_resource["released"] = True
        with self.assertRaisesRegex(RuntimeError, "live owned"):
            observer.initialize_native_preview_header()
        observer.write.assert_not_called()

    def test_native_preview_resource_rejects_wrong_unit_invalid_extent_and_small_capacity(self):
        data = bytearray(0x70)
        struct.pack_into("<HhHH4I", data, 0, 0x8001, 0, 42, 0x55, 1, 0x2FA, 0x3E980A00, 1024000)
        result = QEMU.inspect_preview_resource(data)
        self.assertEqual((result["handle"], result["address"], result["capacity"], result["released"]),
                         (42, 0x3E980A00, 1024000, False))
        for offset, format_, value in ((2, "h", -3), (4, "H", 0xFFFF), (6, "H", 0),
                                        (8, "I", 2), (12, "I", 0x299),
                                        (16, "I", 0x18000001), (16, "I", 0x97800000),
                                        (20, "I", 0x40000)):
            invalid = bytearray(data)
            struct.pack_into("<" + format_, invalid, offset, value)
            with self.subTest(offset=offset, value=value), self.assertRaises(ValueError):
                QEMU.inspect_preview_resource(invalid)
        with self.assertRaises(ValueError):
            QEMU.inspect_preview_resource(data[:-1])

    def test_native_dmm_call_uses_unit_and_client_contract_with_saved_caller(self):
        for allocate in (True, False):
            with self.subTest(allocate=allocate):
                observer, memory, _ = self.preview_fixture()
                observer.rows.append({})
                observer.preview_resource = {"handle": 42}
                original_read = observer.memory
                functions = {address: bytes.fromhex(signature) for name, (address, signature)
                             in PROBE.ORIL_FUNCTIONS.items() if name in ("dmm_alloc_new", "dmm_free")}
                observer.memory = lambda address, size: (functions[address][:size] if address in functions
                                                        else original_read(address, size))
                original_command = observer.remote.command.side_effect
                observer.remote.command.side_effect = lambda packet: (
                    "01234567" if packet == "g" else "OK" if packet.startswith("P")
                    else original_command(packet))
                before = bytes(memory[0x27400:0x27580])
                observer.call_preview_resource(0x6000, 0x27800, allocate)
                pending = observer.pending_resource
                self.assertEqual(pending["registers"], "01234567")
                self.assertEqual(pending["original_stack"], before)
                self.assertEqual(struct.unpack_from("<I", memory, 0x27400)[0], 5)
                writes = {int(call.args[0][1:].split("=")[0], 16):
                          int.from_bytes(bytes.fromhex(call.args[0].split("=")[1]), "little")
                          for call in observer.remote.command.call_args_list if call.args[0].startswith("P")}
                arguments = (0x2FA, 0x11, 0, 0x27500) if allocate else (42, 2, 5, 0)
                expected = dict(enumerate(arguments))
                expected.update({13: 0x27400, 14: 0x6001, 15: 0x63940284 if allocate else 0x63940720})
                self.assertEqual(writes, expected)
                observer.remote.send_packet.assert_called_once_with("vCont;c")

    def test_observer_shutdown_pauses_running_guest_before_removing_breakpoints(self):
        for stop in (None, "T05thread:1;"):
            with self.subTest(stop=stop):
                observer, _, _ = self.preview_fixture()
                def request_stop(timeout):
                    observer.stop_requested.set()
                    return stop
                observer.remote.read_packet.side_effect = request_stop
                observer.remote.interrupt.return_value = "T02thread:1;"
                with patch.dict("sys.modules", {"tools.research.gdb_rsp": Mock()}):
                    observer.observe()
                self.assertTrue(observer.finished.is_set())
                self.assertFalse(observer.errors)
                self.assertEqual(observer.remote.send_packet.call_count, 2)
                if stop is None:
                    observer.remote.interrupt.assert_called_once_with()
                    calls = [call[0] for call in observer.remote.mock_calls]
                    self.assertLess(calls.index("interrupt"), calls.index("remove_breakpoint"))
                else:
                    observer.remote.interrupt.assert_not_called()

    def test_dmm_packet_decoder_keeps_request_reply_and_native_failure_distinct(self):
        request = bytearray(0x78)
        struct.pack_into("<HH", request, 4, 4, 0x1234)
        struct.pack_into("<H", request, 0x18, 0x55)
        result = QEMU.inspect_dmm_message(request)
        self.assertEqual((result["operation"], result["reply"], result["handle"], result["status"]),
                         (4, False, 0x1234, None))
        reply = bytearray(0x78)
        struct.pack_into("<HhHH", reply, 4, 0x8001, -3, 0xFFFF, 0x55)
        result = QEMU.inspect_dmm_message(reply)
        self.assertEqual((result["operation"], result["reply"], result["handle"], result["status"]),
                         (1, True, 0xFFFF, -3))
        for invalid in (bytes(0x77), bytes(0x79), bytes(0x78)):
            with self.assertRaises(ValueError):
                QEMU.inspect_dmm_message(invalid)

    def test_dmm_observation_pairs_by_call_stack_without_writing_guest_memory(self):
        observer, memory, _ = self.preview_fixture()
        pointer = 0x20000
        struct.pack_into("<H", memory, pointer + 4, 1)
        struct.pack_into("<H", memory, pointer + 0x18, 0x55)
        observer.record_dmm_message(QEMU.RESOURCE_BREAKPOINTS[0], [pointer, 0, 0, 0], 0x27000, 0x1001)
        struct.pack_into("<HhHH", memory, pointer + 4, 0x8001, 0, 7, 0x55)
        observer.record_dmm_message(QEMU.RESOURCE_BREAKPOINTS[1], [0, 0, 0, 0], 0x26FF8, 0)
        self.assertFalse(observer.pending_dmm)
        self.assertEqual(observer.dmm_calls[0]["reply"]["handle"], 7)
        observer.remote.command.assert_not_called()
        observer.record_dmm_message(QEMU.RESOURCE_BREAKPOINTS[1], [0, 0, 0, 0], 0x26FF8, 0)
        self.assertEqual(observer.unmatched_dmm_returns, 1)

    def test_observer_reads_and_writes_large_buffers_in_bounded_packets(self):
        observer, memory, _ = self.preview_fixture()
        original_read = observer.remote.read_mem.side_effect
        observer.remote.read_mem.side_effect = lambda address, length: (
            original_read(address, length) if length <= 4096 else None)
        data = bytes([0x39]) * 76353
        observer.write(0x12000, observer.memory(0x12000, len(data)), data)
        self.assertEqual(observer.memory(0x12000, len(data)), data)
        self.assertTrue(all(call.args[1] <= 4096 for call in observer.remote.read_mem.call_args_list))
        for call in observer.remote.command.call_args_list:
            self.assertLessEqual(int(call.args[0].split(":")[0].split(",")[1], 16), 1024)
        observer.remote.read_mem.return_value = None
        observer.remote.read_mem.side_effect = None
        with self.assertRaisesRegex(RuntimeError, "QEMU memory read failed"):
            observer.memory(0x12000, 1)

    def test_guest_shutter_releases_keys_on_success_and_interruption(self):
        for interrupted in (False, True):
            qmp = Mock()
            wait = Mock(side_effect=[None, RuntimeError("guest stopped")] if interrupted else None)
            if interrupted:
                with self.assertRaisesRegex(RuntimeError, "guest stopped"):
                    QEMU.hold_guest_shutter(qmp, wait)
            else:
                QEMU.hold_guest_shutter(qmp, wait)
            self.assertEqual([call.args for call in wait.call_args_list], [(1.5,), (1.5,)])
            events = [call.kwargs["events"][0]["data"] for call in qmp.command.call_args_list]
            self.assertEqual([(event["key"]["data"], event["down"]) for event in events],
                             [("s", True), ("spc", True), ("spc", False), ("s", False)])

    def preview_fixture(self, with_raw=True):
        memory = bytearray(0x30000)
        still_info, jpeg_exif, raw_exif = 0x1000, 0x3000, 0x4000 if with_raw else 0
        struct.pack_into("<I", memory, still_info + 8, jpeg_exif)
        struct.pack_into("<I", memory, still_info + 0xC10, raw_exif)
        struct.pack_into("<2I", memory, jpeg_exif + 0x64, 1616, 1080)
        struct.pack_into("<2I", memory, still_info + 8 + 0xB0, 0x8000, 0x1000)
        if with_raw:
            struct.pack_into("<2I", memory, still_info + 0xD10, 0x10000, 0x1000)
            memory[0x10000:0x11000] = bytes([0xA5]) * 0x1000

        def command(packet):
            location, payload = packet[1:].split(":")
            address, length = (int(field, 16) for field in location.split(","))
            data = bytes.fromhex(payload)
            self.assertEqual(len(data), length)
            memory[address:address + length] = data
            return "OK"

        remote = Mock()
        remote.read_mem.side_effect = lambda address, length: bytes(memory[address:address + length])
        remote.command.side_effect = command
        observer = QEMU.GeometryObserver(remote, None, True, ROOT, {}, True)
        observer.preview_bytes = bytes(0xA4) + b"\x42\x43\xff\xd9"
        observer.preview_storage = (0x18000, 0x1000)
        return observer, memory, still_info

    def test_preview_ecs_is_not_mistaken_for_a_standalone_jpeg(self):
        data = bytes(0xA4) + b"\x42\x43\xff\xd9"
        self.assertEqual(QEMU.inspect_preview_ecs(data), {
            "header_reserved_bytes": 0xA4, "ecs_bytes": 4, "standalone_jpeg": False})
        for invalid in (b"", bytes(0xA6), data[:-1], b"\xff\xd8" + data[2:],
                        bytes(0x40000 - 2) + b"\xff\xd9"):
            with self.subTest(length=len(invalid)), self.assertRaises(ValueError):
                QEMU.inspect_preview_ecs(invalid)

    def test_native_wide_preview_staging_requires_selected_aspect_before_first_write(self):
        observer, memory, still_info = self.preview_fixture()
        observer.native_wide = True
        original = bytes(memory)
        with self.assertRaisesRegex(RuntimeError, "source size"):
            observer.stage_jpeg_preview(still_info)
        self.assertEqual(bytes(memory), original)
        struct.pack_into("<2I", memory, 0x3064, 1920, 1080)
        for attempt in range(2):
            result = observer.stage_jpeg_preview(still_info)
            self.assertTrue(result["raw_buffer_unchanged"])
            self.assertEqual(result["candidate_size"], [688, 288])

    def test_preview_staging_preserves_native_layout_and_raw_buffer(self):
        for with_raw in (False, True):
            with self.subTest(with_raw=with_raw):
                observer, memory, still_info = self.preview_fixture(with_raw)
                original = bytes(memory)
                result = observer.stage_jpeg_preview(still_info)
                self.assertEqual(result["candidate_size"], list(QEMU.PREVIEW_SIZE))
                self.assertFalse(result["standalone_jpeg"])
                self.assertEqual(result["raw_buffer_unchanged"], True if with_raw else None)
                self.assertEqual(struct.unpack_from("<2I", memory, still_info + 0xB8),
                                 (0x18000, len(observer.preview_bytes)))
                self.assertEqual(struct.unpack_from("<2I", memory, 0x3064), QEMU.PREVIEW_SIZE)
                self.assertEqual(memory[0x18000:0x18000 + len(observer.preview_bytes)], observer.preview_bytes)
                self.assertEqual(memory[0x8000:0x9000], original[0x8000:0x9000])
                self.assertEqual(memory[0x10000:0x11000], original[0x10000:0x11000])
                for address, length in ((0x3064, 8), (still_info + 0xB8, 8),
                                        (0x18000, len(observer.preview_bytes))):
                    memory[address:address + length] = original[address:address + length]
                self.assertEqual(bytes(memory), original)

    def test_preview_staging_rejects_shared_or_invalid_inputs_before_writing(self):
        for invalid in ("shared_exif", "overlapping_buffers", "too_large", "wrong_source_size", "no_ecs",
                        "no_storage", "wrong_main_size"):
            observer, memory, still_info = self.preview_fixture()
            if invalid == "shared_exif":
                struct.pack_into("<I", memory, still_info + 0xC10, 0x3000)
            elif invalid == "overlapping_buffers":
                struct.pack_into("<2I", memory, still_info + 0xD10, 0x18800, 0x1000)
            elif invalid == "too_large":
                observer.preview_storage = (0x18000, 0xA4)
            elif invalid == "wrong_source_size":
                struct.pack_into("<I", memory, 0x3064, 640)
            elif invalid == "no_storage":
                observer.preview_storage = None
            elif invalid == "wrong_main_size":
                plan = bytearray(64)
                struct.pack_into("<2H", plan, 4, 6000, 2512)
                observer.ccnr_crop = {"plan": bytes(plan)}
            else:
                observer.preview_bytes = None
            original = bytes(memory)
            with self.subTest(invalid=invalid), self.assertRaises(RuntimeError):
                observer.stage_jpeg_preview(still_info)
            self.assertEqual(bytes(memory), original)

    def test_preview_candidate_is_aligned_and_close_to_cropped_main_aspect(self):
        self.assertTrue(all(dimension % 16 == 0 for dimension in QEMU.PREVIEW_SIZE))
        self.assertLess(abs(Fraction(*QEMU.PREVIEW_SIZE) - Fraction(6000, 2512)), Fraction(1, 1000))

    def test_repeated_header_build_preserves_native_header_and_restages_copied_info(self):
        observer, memory, still_info = self.preview_fixture()
        observer.stage_jpeg_preview(still_info)
        native_header = bytes([0x39]) * 0xA4
        memory[0x18000:0x180A4] = native_header
        struct.pack_into("<2I", memory, still_info + 0xB8, 0x8000, 0x1000)
        result = observer.stage_jpeg_preview(still_info)
        self.assertTrue(result["raw_buffer_unchanged"])
        self.assertEqual(memory[0x18000:0x180A4], native_header)
        self.assertEqual(struct.unpack_from("<2I", memory, still_info + 0xB8),
                         (0x18000, len(observer.preview_bytes)))
        memory[0x180A4] ^= 1
        original = bytes(memory)
        with self.assertRaisesRegex(RuntimeError, "payload changed"):
            observer.stage_jpeg_preview(still_info)
        self.assertEqual(bytes(memory), original)

    def test_preview_staging_rejects_physically_aliased_buffers_before_writing(self):
        observer, memory, still_info = self.preview_fixture()
        observer.physical_mapping = lambda address, length: [
            {"virtual": address, "physical": 0x20000, "length": length}]
        original = bytes(memory)
        with self.assertRaisesRegex(RuntimeError, "physically overlap"):
            observer.stage_jpeg_preview(still_info)
        self.assertEqual(bytes(memory), original)
        observer.remote.command.assert_not_called()

    def test_private_preview_allocation_uses_verified_mmap_and_preserves_caller(self):
        observer, memory, still_info = self.preview_fixture()
        observer.allocator = {"address": 0x28000, "signature": bytes(16).hex()}
        original_command = observer.remote.command.side_effect
        observer.remote.command.side_effect = lambda packet: (
            "01234567" if packet == "g" else "OK" if packet.startswith("P") else original_command(packet))
        observer.remote.read_reg.return_value = 0x30
        observer.allocate_preview(0x6000, 0x27000, still_info)
        self.assertEqual(observer.pending_allocation["registers"], "01234567")
        self.assertEqual(observer.pending_allocation["size"], 4096)
        self.assertEqual(struct.unpack_from("<2I", memory, 0x26FF0), (0xFFFFFFFF, 0))
        writes = {int(call.args[0][1:].split("=")[0], 16):
                  int.from_bytes(bytes.fromhex(call.args[0].split("=")[1]), "little")
                  for call in observer.remote.command.call_args_list if call.args[0].startswith("P")}
        self.assertEqual(writes, {0: 0x8000, 1: 4096, 2: 3, 3: 0x8032, 13: 0x26FF0,
                                  14: 0x6001, 15: 0x28000, 25: 0x10})
        observer.remote.send_packet.assert_called_once_with("vCont;c")
        observer, memory, _ = self.preview_fixture()
        original = bytes(memory)
        observer.allocator = {"address": 0x28000, "signature": "ff" * 16}
        with self.assertRaisesRegex(RuntimeError, "instruction mismatch"):
            observer.allocate_preview(0x6000, 0x27000, still_info)
        self.assertEqual(bytes(memory), original)

    def test_private_remapping_rejects_overlapping_raw_virtual_pages(self):
        observer, memory, still_info = self.preview_fixture()
        observer.allocator = {"address": 0x28000, "signature": bytes(16).hex()}
        observer.remote.command.side_effect = lambda packet: "01234567" if packet == "g" else "OK"
        observer.remote.read_reg.return_value = 0x30
        struct.pack_into("<2I", memory, still_info + 0xD10, 0x8000, 0x1000)
        original = bytes(memory)
        with self.assertRaisesRegex(RuntimeError, "replace RAW virtual pages"):
            observer.allocate_preview(0x6000, 0x27000, still_info)
        self.assertEqual(bytes(memory), original)
        observer.remote.send_packet.assert_not_called()

    def test_preview_allocator_requires_verified_firmware_and_unambiguous_mapping(self):
        root = os.environ.get("A6400_SCOPE_FIRMWARE_ROOT")
        if not root:
            self.skipTest("Set A6400_SCOPE_FIRMWARE_ROOT to existing unpacked FW 2.00")
        maps = "04000000-04100000 r-xp 00000000 00:00 1 /lib/libc-2.11.2.so"
        result = QEMU.preview_allocator(maps, Path(root))
        self.assertEqual(result["address"], 0x409DE70)
        self.assertEqual(len(bytes.fromhex(result["signature"])), 16)
        user_maps = "06000000-06100000 r-xp 00000000 00:00 2 /usr/lib/libmprctrl.so"
        functions = QEMU.user_resource_functions(user_maps, Path(root))
        self.assertEqual(functions["allocate"]["address"], 0x6020240)
        self.assertEqual(functions["allocate"]["callable_address"], 0x6020241)
        self.assertEqual(functions["close_free"]["callable_address"], 0x601FCF5)
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            QEMU.user_resource_functions("", Path(root))
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            QEMU.preview_allocator("", Path(root))
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / QEMU.LIBC_FILE[0]
            path.parent.mkdir(parents=True)
            path.write_bytes(b"wrong firmware")
            with self.assertRaisesRegex(ValueError, "identity mismatch"):
                QEMU.preview_allocator(maps, Path(temporary))

    def test_uptime_ignores_shell_echo_and_rejects_incomplete_samples(self):
        self.assertEqual(QEMU.guest_uptime("/ # cat /proc/uptime\n23.06 81.12\n/ # "), 23.06)
        self.assertEqual(QEMU.guest_uptime("1.00 2.00\n3.25 4.50\n3.40"), 3.25)
        for text in ("", "23.06", "echo 23.06 81.12", "23.06 81.", "23 81"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                QEMU.guest_uptime(text)

    def test_guest_clock_distinguishes_slow_progress_from_a_stall(self):
        for rate, duration, error in ((0.1, 30, None), (0, 2, 'stopped'),
                                      (0.001, 30, 'progressed only')):
            with self.subTest(rate=rate):
                wall = [0.0]
                def pause(seconds):
                    wall[0] += seconds
                def wait():
                    QEMU.wait_guest_clock(lambda: wall[0] * rate, duration,
                                          clock=lambda: wall[0], pause=pause)
                if error:
                    with self.assertRaisesRegex(TimeoutError, error):
                        wait()
                else:
                    wait()
                    self.assertGreaterEqual(wall[0], 300)

    def test_library_locations_use_file_offset_and_reject_ambiguity(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            lines = []
            expected = {}
            for index, (name, offsets) in enumerate(QEMU.LIBRARY_BREAKPOINTS.items()):
                path = root / PROBE.FIRMWARE_FILES[name][0]
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("wb") as stream:
                    extra = QEMU.STRIP_LIBRARY_BREAKPOINTS | QEMU.WRITER_BREAKPOINTS if name == "libmpr.so" else {}
                    for offset in offsets.keys() | extra.keys():
                        stream.seek(offset)
                        stream.write(bytes([index + 1]) * 8)
                base = 0x1000000 * (index + 1)
                lines.append(f"{base + 4096:08x}-{base + 8192:08x} r-xp 00001000 00:00 1 /usr/lib/{name}")
                expected.update({base + offset: {"label": label, "signature": (bytes([index + 1]) * 8).hex()}
                                 for offset, label in offsets.items()})
            self.assertEqual(QEMU.library_locations("\n".join(lines), root), expected)
            expected.update({0x2000000 + offset: {"label": label, "signature": "02" * 8}
                             for offset, label in QEMU.STRIP_LIBRARY_BREAKPOINTS.items()})
            self.assertEqual(QEMU.library_locations("\n".join(lines), root, trace_strips=True), expected)
            expected.update({0x2000000 + offset: {"label": label, "signature": "02" * 8}
                             for offset, label in QEMU.WRITER_BREAKPOINTS.items()})
            self.assertEqual(QEMU.library_locations("\n".join(lines), root, trace_strips=True,
                                                    trace_capture_lifecycle=True), expected)
            with self.assertRaises(ValueError):
                QEMU.library_locations("\n".join(lines[:1]), root)
            lines.append("03000000-03001000 r-xp 00000000 00:00 2 /other/libObj.so")
            with self.assertRaises(ValueError):
                QEMU.library_locations("\n".join(lines), root)

    def test_capture_checks_do_not_promote_dimensions_to_pixel_validation(self):
        images = {"test.JPG": {"width": 6000, "height": 2512, "exif_size": [6000, 2512],
                                "frame_sizes": [[6000, 2512], [1616, 1080]]}}
        raw = {"width": 6048, "height": 4024, "preview_size": [1616, 1080]}
        observations = [{"candidate_ccnr_crop": [6000, 4000, 6000, 2512, 0, 744]}]
        checks = QEMU.capture_checks(images, raw, observations, True)
        self.assertTrue(checks["main_size_matches_plan"])
        self.assertTrue(checks["exif_matches_main"])
        self.assertTrue(checks["raw_dimensions_unchanged"])
        self.assertEqual(checks["preview_frame_sizes"], [[1616, 1080]])
        for key in ("pixel_crop_verified", "raw_samples_verified", "preview_pixels_verified"):
            self.assertFalse(checks[key])
        with self.assertRaisesRegex(ValueError, "not staged"):
            QEMU.capture_checks(images, raw, observations, True, True)
        for bad_images, bad_raw, bad_observations in (
                ({}, raw, observations), (images, raw, []),
                ({"test.JPG": dict(images["test.JPG"], height=4000)}, raw, observations),
                ({"test.JPG": dict(images["test.JPG"], exif_size=[6000, 4000])}, raw, observations),
                (images, dict(raw, height=2512), observations)):
            with self.assertRaises(ValueError):
                QEMU.capture_checks(bad_images, bad_raw, bad_observations, True)

    def test_capture_checks_require_decoded_private_preview_and_full_raw_preview(self):
        images = {"test.JPG": {"width": 6000, "height": 2512, "exif_size": [6000, 2512],
                                "frame_sizes": [[6000, 2512], [640, 272]]}}
        raw = {"width": 6048, "height": 4024, "preview_size": [1616, 1080]}
        observations = [{"candidate_ccnr_crop": [6000, 4000, 6000, 2512, 0, 744]},
                        {"jpeg_private_preview": {"candidate_size": [640, 272]}}]
        result = QEMU.capture_checks(images, raw, observations, True)
        self.assertTrue(result["preview_size_matches_plan"])
        self.assertTrue(result["raw_preview_size_unchanged"])
        for sizes, raw_size in (([[6000, 2512]], [1616, 1080]),
                                ([[6000, 2512], [1616, 1080]], [1616, 1080]),
                                ([[6000, 2512], [640, 272]], [640, 272])):
            with self.subTest(sizes=sizes, raw_size=raw_size), self.assertRaises(ValueError):
                QEMU.capture_checks({"test.JPG": dict(images["test.JPG"], frame_sizes=sizes)},
                                    dict(raw, preview_size=raw_size), observations, True)

    def test_jpeg_inspection_decodes_actual_main_and_exif_dimensions(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow unavailable; use the existing analysis image")
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "test.jpg"
            exif = Image.Exif()
            exif[0x8769] = {0xA002: 239, 0xA003: 100}
            Image.new("RGB", (239, 100), (20, 100, 200)).save(path, exif=exif)
            result = QEMU.inspect_jpeg(path)
            self.assertEqual((result["width"], result["height"]), (239, 100))
            self.assertEqual(result["exif_size"], [239, 100])
            self.assertEqual(result["frame_sizes"], [[239, 100]])
            self.assertIsNone(result["thumbnail_size"])
            self.assertEqual(len(bytes.fromhex(result["sha256"])), 32)
            path.write_bytes(b"not a JPEG")
            with self.assertRaises(OSError):
                QEMU.inspect_jpeg(path)


if __name__ == "__main__":
    unittest.main(verbosity=2)
