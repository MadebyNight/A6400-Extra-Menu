"""Offline photo-scope geometry, ARM ABI and original-firmware contracts."""

import ctypes
from fractions import Fraction
import importlib.util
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
        self.assertEqual(len(report["native_jpeg_parameter_cases"]), 4)
        self.assertEqual(len(report["native_yc_geometry_cases"]), 20)
        self.assertEqual(len(report["native_classifier_cases"]), 7)
        self.assertFalse(report["deployable"])
        self.assertFalse(report["camera_accessed"])
        self.assertFalse(report["jpeg_encoding_executed"])
        self.assertEqual(report["substituted_dependencies"], ["__aeabi_uidiv", "__aeabi_uidivmod"])
        self.assertEqual(report["stock_size_table"][0][0], [1920, 1080])
        self.assertEqual(report["stock_size_table"][8][0], [888, 500])
        self.assertEqual(report["geometry_labels"]["jpeg_payload"]["jpegImageSizeY"]["offset"], "0x2a")
        self.assertEqual(report["geometry_labels"]["yc_attribute"]["validOffsetY"]["offset"], "0x1e")


class PhotoScopeQemuToolTests(unittest.TestCase):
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
                    for offset in offsets:
                        stream.seek(offset)
                        stream.write(bytes([index + 1]) * 8)
                base = 0x1000000 * (index + 1)
                lines.append(f"{base + 4096:08x}-{base + 8192:08x} r-xp 00001000 00:00 1 /usr/lib/{name}")
                expected.update({base + offset: {"label": label, "signature": (bytes([index + 1]) * 8).hex()}
                                 for offset, label in offsets.items()})
            self.assertEqual(QEMU.library_locations("\n".join(lines), root), expected)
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
