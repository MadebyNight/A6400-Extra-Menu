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


ROOT = Path(__file__).resolve().parent
GEOMETRY = ROOT / "v5-tab7/mods/photo_scope_239_geometry.c"
PROBE_PATH = ROOT / "integration/tools/photo_scope_239_probe.py"
SPEC = importlib.util.spec_from_file_location("photo_scope_239_probe", PROBE_PATH)
PROBE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PROBE)


class Alignment(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint32) for name in ("width", "height", "x", "y")]


class Rect(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint32) for name in ("x", "y", "width", "height")]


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
                        "-shared", "-fPIC", str(GEOMETRY), "-o", str(library)], check=True)
        cls.library = ctypes.CDLL(str(library))
        cls.api = cls.library.photo_scope_239_crop
        cls.api.argtypes = [ctypes.c_uint32, ctypes.c_uint32,
                           ctypes.POINTER(Alignment), ctypes.POINTER(Rect)]
        cls.api.restype = ctypes.c_int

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
        subprocess.run([
            "zig", "cc", "-target", "thumb-linux-gnueabi", "-mcpu=cortex_a5-neon",
            "-mfloat-abi=softfp", "-mfpu=vfpv3-d16", "-Os", "-ffreestanding", "-fno-builtin", "-nostdlib",
            "-fno-stack-protector", "-fno-unwind-tables", "-fno-asynchronous-unwind-tables",
            "-fpie", "-Xclang", "-target-feature", "-Xclang", "+no-movt",
            "-Wall", "-Wextra", "-Werror", "-c", str(GEOMETRY),
            "-o", str(object_file),
        ], check=True)
        subprocess.run(["zig", "ld.lld", "--build-id=none", "-T", str(linker_script),
                        str(object_file), "-o", str(output)], check=True)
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


class PhotoScopeProbeTests(unittest.TestCase):
    def test_instruction_check_rejects_mismatch_and_out_of_range(self):
        PROBE.verify_fingerprint(b"\x70\xb5\x00\x24", 0x1000, 0x1000, "70b5")
        for address, expected in ((0x1000, "00b5"), (0x0FFF, "70b5"), (0x1004, "70b5")):
            with self.assertRaises(ValueError):
                PROBE.verify_fingerprint(b"\x70\xb5\x00\x24", 0x1000, address, expected)

    def test_firmware_file_identity_is_explicit(self):
        self.assertEqual(len(PROBE.FIRMWARE_FILES), 4)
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
        self.assertEqual(len(report["native_classifier_cases"]), 7)
        self.assertFalse(report["deployable"])
        self.assertFalse(report["camera_accessed"])
        self.assertFalse(report["jpeg_encoding_executed"])
        self.assertEqual(report["stock_size_table"][0][0], [1920, 1080])
        self.assertEqual(report["stock_size_table"][8][0], [888, 500])


if __name__ == "__main__":
    unittest.main(verbosity=2)
