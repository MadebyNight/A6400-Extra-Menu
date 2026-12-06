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
from unittest.mock import Mock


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
