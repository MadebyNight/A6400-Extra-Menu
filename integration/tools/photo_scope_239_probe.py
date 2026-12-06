"""Read-only ILCE-6400 8.2.5.7 photo geometry inspection and bounded replay."""

import argparse
import hashlib
import json
from pathlib import Path
import struct


ORIL_BASE = 0x635C6000
RESEARCH_COMMIT = "1c9711cc38467e21f31cf5de88f871f71d47e852"
FIRMWARE_FILES = {
    "av-cam.bin": (
        "0700_part_image/dev/nflasha3_unpacked/av-cam.bin", 16674456,
        "90d515cfec8b936f1ba9a69dcac462816b880297752a652474d67c4bba39125e",
    ),
    "libObj.so": (
        "0700_part_image/dev/nflasha15_unpacked/lib/libObj.so", 20860436,
        "60ffd2b0f31f4bc139a7c13a4f62c25cdeb6a531ad5ef35df48471e6e36e88b1",
    ),
    "viewUnified2.so": (
        "0700_part_image/dev/nflasha15_unpacked/lib/viewUnified2.so", 11530552,
        "1e2867b6bff2d4fd4d3b93bacf8c7da0b9a86f266b4ba1763230e33badb6e7f2",
    ),
    "libmprctrl.so": (
        "0700_part_image/dev/nflasha15_unpacked/lib/libmprctrl.so", 257980,
        "c2a2512a8c4f59addb2fbd4c8f658fc74b62a3a7eed0e281ce09d03c20e1bdd9",
    ),
}
ORIL_FUNCTIONS = {
    "size_initializer": (0x638DF484, "70b500240c4d7d4412e00c4b04eb4401"),
    "size_selector": (0x638DF3E0, "70b506461546032907d8dfe801f00e04"),
    "crop_descriptor": (0x638DF704, "f7b533f00507044615461e4605d01948"),
    "aspect_height": (0x638DFBB4, "2de9f0431f4633f00a0385b006460d46"),
    "extent_lookup": (0x638DF004, "2de9f74306462e4c0d469946ddf82880"),
    "jpeg_request_builder": (0x638C9688, "2de9f0439fb05b4e05460c4617461ca8"),
    "jpeg_parameter_window": (0x638C9716, "384b8df820506269099323888df85450"),
    "jpeg_main_stage": (0x638C981C, "2de9f041c0b05cf0ccf44ff495710446"),
    "jpeg_dispatch": (0x638C95B4, "2de9f04786b005460e460e9c9a460cb9"),
}
NATIVE_CALLS = {
    "raw_crop": (0x638D4C4A, 0x638DF704),
    "raw_height_1": (0x638D6C0A, 0x638DFBB4),
    "raw_height_2": (0x638D6E8C, 0x638DFBB4),
    "size_consumer_1": (0x638D5D70, 0x638DF3E0),
    "size_consumer_2": (0x638E4816, 0x638DF3E0),
    "size_consumer_3": (0x63D3E010, 0x638DF3E0),
    "jpeg_main_request": (0x638C9948, 0x638C9688),
    "jpeg_secondary_request": (0x638C9A82, 0x638C9688),
}
SIZE_TABLE = 0x63E6188A
ASPECT_CLASSIFIER = 0x23884
CLASSIFIER_CASES = (
    (6000, 4000, 2), (1920, 1080, 1), (6000, 3376, 0xFFFFFFFF),
    (4000, 4000, 0xFFFFFFFF), (6000, 2512, 0xFFFFFFFF),
    (4240, 1776, 0xFFFFFFFF), (3008, 1256, 0xFFFFFFFF),
)


def verify_fingerprint(image, base, address, expected_hex):
    expected = bytes.fromhex(expected_hex)
    offset = address - base
    if offset < 0 or image[offset:offset + len(expected)] != expected:
        raise ValueError(f"Original instruction mismatch at {address:#x}")


def _elf_image(path):
    from elftools.elf.elffile import ELFFile

    with path.open("rb") as stream:
        elf = ELFFile(stream)
        if elf.elfclass != 32 or not elf.little_endian or elf["e_machine"] != "EM_ARM":
            raise ValueError(f"Not an ARM32 little-endian ELF: {path.name}")
        segments = [
            (segment["p_vaddr"], segment["p_memsz"], segment.data())
            for segment in elf.iter_segments() if segment["p_type"] == "PT_LOAD"
        ]
        symbols = list(elf.get_section_by_name(".dynsym").iter_symbols())
        imports = {
            relocation["r_offset"]: symbols[relocation["r_info_sym"]].name
            for relocation in elf.get_section_by_name(".rel.plt").iter_relocations()
        }
    return segments, imports


def _segment_bytes(segments, address, count):
    for start, _, data in segments:
        if start <= address and address + count <= start + len(data):
            return data[address - start:address - start + count]
    raise ValueError(f"ELF address not file-backed: {address:#x}")


def _arm_immediate(instruction):
    value = instruction & 255
    rotation = ((instruction >> 8) & 15) * 2
    return ((value >> rotation) | (value << ((32 - rotation) % 32))) & 0xFFFFFFFF


def _plt_import(segments, imports, address):
    first, second, third = struct.unpack("<III", _segment_bytes(segments, address, 12))
    if (first & 0xFFFFF000 != 0xE28FC000 or
            second & 0xFFFFF000 != 0xE28CC000 or third & 0xFFFFF000 != 0xE5BCF000):
        raise ValueError(f"Unexpected ARM PLT stub: {address:#x}")
    slot = address + 8 + _arm_immediate(first) + _arm_immediate(second) + (third & 4095)
    if slot not in imports:
        raise ValueError(f"PLT relocation not found: {address:#x}")
    return imports[slot]


def inspect_firmware(root):
    from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB

    files = {}
    for name, (relative, expected_bytes, expected_sha) in FIRMWARE_FILES.items():
        data = (root / relative).read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if len(data) != expected_bytes or digest != expected_sha:
            raise ValueError(f"Unsupported firmware input: {name}")
        files[name] = {"bytes": len(data), "sha256": digest}

    image = (root / FIRMWARE_FILES["av-cam.bin"][0]).read_bytes()
    for address, expected_hex in ORIL_FUNCTIONS.values():
        verify_fingerprint(image, ORIL_BASE, address, expected_hex)
    if struct.unpack_from("<I", image, 0x638C9670 - ORIL_BASE)[0] != 0x560013:
        raise ValueError("JPEG dispatcher message mismatch")
    disassembler = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
    for site, target in NATIVE_CALLS.values():
        offset = site - ORIL_BASE
        instructions = list(disassembler.disasm(image[offset:offset + 4], site))
        if (len(instructions) != 1 or instructions[0].mnemonic != "bl" or
                instructions[0].op_str != f"#{target:#x}"):
            raise ValueError(f"Native call mismatch at {site:#x}")
    size_instruction = list(disassembler.disasm(
        image[0x638C95CC - ORIL_BASE:0x638C95CE - ORIL_BASE], 0x638C95CC))
    if len(size_instruction) != 1 or (size_instruction[0].mnemonic,
                                    size_instruction[0].op_str) != ("movs", "r2, #0x54"):
        raise ValueError("JPEG dispatcher request-size mismatch")

    segments, imports = _elf_image(root / FIRMWARE_FILES["libmprctrl.so"][0])
    division = {0x119D8: "__aeabi_uidiv", 0x11BE4: "__aeabi_uidivmod"}
    for address, name in division.items():
        if _plt_import(segments, imports, address) != name:
            raise ValueError(f"Arithmetic import mismatch at {address:#x}")
    if _plt_import(segments, imports, 0x1219C) != (
            "_ZN13UtilStillSize16GetContentAspectENS_8RectSizeE"):
        raise ValueError("Still-size classifier import mismatch")
    classifier_call = _segment_bytes(segments, 0x129FC, 4)
    instructions = list(disassembler.disasm(classifier_call, 0x129FC))
    if len(instructions) != 1 or (instructions[0].mnemonic, instructions[0].op_str) != (
            "blx", "#0x1219c"):
        raise ValueError("Still-size list classifier call mismatch")

    table = [
        [list(struct.unpack_from("<HH", image, SIZE_TABLE - ORIL_BASE + 4 * (row * 6 + column)))
         for column in range(6)] for row in range(11)
    ]
    return {
        "schema_version": 1,
        "target": "ILCE-6400 FW 2.00 / 8.2.5.7",
        "research_commit": RESEARCH_COMMIT,
        "verification": "offline-static-only",
        "files": files,
        "oril_functions": {name: f"{value[0]:#x}" for name, value in ORIL_FUNCTIONS.items()},
        "native_calls": {
            name: {"site": f"{site:#x}", "target": f"{target:#x}"}
            for name, (site, target) in NATIVE_CALLS.items()
        },
        "stock_size_table": table,
        "classifier_offset": f"{ASPECT_CLASSIFIER:#x}",
        "jpeg_request_window": {"start": "0x638c9716", "stop": "0x638c9786"},
        "jpeg_transport": {"dispatcher": "0x638c95b4", "message": "0x560013",
                           "bytes": 84, "not_followed_to_encoder": True},
        "unresolved": [
            "JPEG request dimension semantics, crop-vs-scale behavior and RAW isolation",
            "JPEG encoder dimension and buffer alignment contracts",
            "EXIF, thumbnail and playback size propagation",
            "LCD/EVF preview geometry and focus coordinates",
        ],
        "camera_accessed": False,
        "deployable": False,
    }


def replay_firmware(root):
    import unicorn
    from unicorn import arm_const as arm

    report = inspect_firmware(root)
    image = (root / FIRMWARE_FILES["av-cam.bin"][0]).read_bytes()
    machine = unicorn.Uc(unicorn.UC_ARCH_ARM, unicorn.UC_MODE_THUMB)
    machine.mem_map(ORIL_BASE, (len(image) + 4095) & ~4095,
                    unicorn.UC_PROT_READ | unicorn.UC_PROT_EXEC)
    machine.mem_write(ORIL_BASE, image)
    stack, source, output, sentinel = 0x10000000, 0x10001000, 0x10002000, 0x10003000
    machine.mem_map(stack, 4096, unicorn.UC_PROT_READ | unicorn.UC_PROT_WRITE)
    machine.mem_map(source, 4096, unicorn.UC_PROT_READ)
    machine.mem_map(output, 4096, unicorn.UC_PROT_READ | unicorn.UC_PROT_WRITE)
    machine.mem_map(sentinel, 4096, unicorn.UC_PROT_READ | unicorn.UC_PROT_EXEC)
    registers = (arm.UC_ARM_REG_R0, arm.UC_ARM_REG_R1, arm.UC_ARM_REG_R2, arm.UC_ARM_REG_R3)
    saved_registers = tuple(getattr(arm, f"UC_ARM_REG_R{index}") for index in range(4, 12))
    preserved = [0x70001000 + index for index in range(8)]
    crop_cases = []
    for source_width, source_height, width, height in (
            (6000, 4000, 6000, 2512), (4240, 2832, 4240, 1776),
            (3008, 2000, 3008, 1256)):
        for mode in (0, 1, 4, 5):
            machine.mem_write(source, struct.pack("<4H", source_width, source_height, width, height))
            machine.mem_write(output, bytes([0xA5]) * 16)
            for register, value in zip(registers, (output, source, source + 4, mode)):
                machine.reg_write(register, value)
            for register, value in zip(saved_registers, preserved):
                machine.reg_write(register, value)
            machine.reg_write(arm.UC_ARM_REG_SP, stack + 2048)
            machine.reg_write(arm.UC_ARM_REG_LR, sentinel | 1)
            machine.emu_start(ORIL_FUNCTIONS["crop_descriptor"][0] | 1, sentinel, count=300)
            expected = (
                (source_width + 63) & ~63 if mode & 4 else source_width,
                source_height, width, height, 0,
                (source_height - height) // 2 if mode & 1 else 0,
            )
            actual = struct.unpack("<6H", bytes(machine.mem_read(output, 12)))
            if (machine.reg_read(arm.UC_ARM_REG_PC) != sentinel or
                    machine.reg_read(arm.UC_ARM_REG_SP) != stack + 2048 or
                    machine.reg_read(arm.UC_ARM_REG_R0) != 1 or actual != expected or
                    list(machine.mem_read(output + 12, 4)) != [0xA5] * 4 or
                    [machine.reg_read(register) for register in saved_registers] != preserved):
                raise ValueError(f"Native crop replay failed: {source_width}, {mode}")
            if bytes(machine.mem_read(source, 8)) != struct.pack(
                    "<4H", source_width, source_height, width, height):
                raise ValueError("Native replay changed read-only input")
            crop_cases.append({"source": [source_width, source_height], "mode": mode,
                               "descriptor": list(actual)})

    jpeg_parameter_cases = []
    for source_size, target_size in (
            ((6000, 4000), (6000, 2512)), ((4240, 2832), (4240, 1776)),
            ((3008, 2000), (3008, 1256)), ((6000, 4000), (6000, 4000))):
        fixture = bytearray(0x24)
        struct.pack_into("<H", fixture, 0, 0x1234)
        struct.pack_into("<I", fixture, 4, 0x11223344)
        struct.pack_into("<H", fixture, 8, 0x2345)
        struct.pack_into("<III", fixture, 0xC, 0x22334455, 0x33445566, 0x44556677)
        struct.pack_into("<4H", fixture, 0x18, *source_size, *target_size)
        fixture[0x20:0x23] = bytes((2, 3, 4))
        machine.mem_write(source, bytes(fixture))
        machine.mem_write(stack, bytes([0xA5]) * 4096)
        for register, value in (
                (arm.UC_ARM_REG_R4, source), (arm.UC_ARM_REG_R5, 0),
                (arm.UC_ARM_REG_R0, 0x3456), (arm.UC_ARM_REG_R9, 7),
                (arm.UC_ARM_REG_SP, stack + 2048)):
            machine.reg_write(register, value)
        machine.emu_start(ORIL_FUNCTIONS["jpeg_parameter_window"][0] | 1,
                          0x638C9786, count=100)
        packet = bytes(machine.mem_read(stack + 2048, 0x70))
        if (machine.reg_read(arm.UC_ARM_REG_PC) != 0x638C9786 or
                machine.reg_read(arm.UC_ARM_REG_SP) != stack + 2048 or
                struct.unpack_from("<4H", packet, 0x4C) != (*source_size, *target_size) or
                struct.unpack_from("<I", packet, 0x30)[0] != 0x11223344 or
                struct.unpack_from("<I", packet, 0x38)[0] != 0x22334455 or
                struct.unpack_from("<I", packet, 0x40)[0] != 0x7799CBDD or
                packet[0x55:0x58] != bytes((2, 3, 4)) or
                bytes(machine.mem_read(source, len(fixture))) != bytes(fixture)):
            raise ValueError("Native JPEG parameter-window replay failed")
        jpeg_parameter_cases.append({
            "input_pairs": [list(source_size), list(target_size)],
            "request_offsets": ["0x4c", "0x50"],
            "request_pairs": [list(struct.unpack_from("<HH", packet, offset))
                              for offset in (0x4C, 0x50)],
        })

    segments, imports = _elf_image(root / FIRMWARE_FILES["libmprctrl.so"][0])
    machine = unicorn.Uc(unicorn.UC_ARCH_ARM, unicorn.UC_MODE_THUMB)
    for address, size, data in segments:
        lower, upper = address & ~4095, (address + size + 4095) & ~4095
        machine.mem_map(lower, upper - lower, unicorn.UC_PROT_READ | unicorn.UC_PROT_EXEC)
        machine.mem_write(address, data)
    machine.mem_map(stack, 4096, unicorn.UC_PROT_READ | unicorn.UC_PROT_WRITE)
    machine.mem_map(sentinel, 4096, unicorn.UC_PROT_READ | unicorn.UC_PROT_EXEC)
    division_imports = {address: _plt_import(segments, imports, address)
                        for address in (0x119D8, 0x11BE4)}

    def arithmetic_dependency(current, address, size, context):
        if address not in division_imports:
            return
        numerator = current.reg_read(arm.UC_ARM_REG_R0)
        denominator = current.reg_read(arm.UC_ARM_REG_R1)
        if denominator == 0:
            raise ValueError("Unexpected division by zero")
        current.reg_write(arm.UC_ARM_REG_R0, numerator // denominator)
        if division_imports[address] == "__aeabi_uidivmod":
            current.reg_write(arm.UC_ARM_REG_R1, numerator % denominator)
        current.reg_write(arm.UC_ARM_REG_PC, current.reg_read(arm.UC_ARM_REG_LR))

    machine.hook_add(unicorn.UC_HOOK_CODE, arithmetic_dependency)
    classifier_cases = []
    for width, height, expected in CLASSIFIER_CASES:
        machine.reg_write(arm.UC_ARM_REG_R0, width | (height << 16))
        machine.reg_write(arm.UC_ARM_REG_SP, stack + 2048)
        machine.reg_write(arm.UC_ARM_REG_LR, sentinel | 1)
        for register, value in zip(saved_registers, preserved):
            machine.reg_write(register, value)
        machine.emu_start(ASPECT_CLASSIFIER | 1, sentinel, count=500)
        actual = machine.reg_read(arm.UC_ARM_REG_R0)
        if (machine.reg_read(arm.UC_ARM_REG_PC) != sentinel or actual != expected or
                machine.reg_read(arm.UC_ARM_REG_SP) != stack + 2048 or
                [machine.reg_read(register) for register in saved_registers] != preserved):
            raise ValueError(f"Native aspect replay failed: {width}x{height}")
        classifier_cases.append({"size": [width, height], "result": f"{actual:#x}"})

    report.update({
        "verification": "offline-static-and-bounded-unicorn",
        "native_crop_cases": crop_cases,
        "native_jpeg_parameter_cases": jpeg_parameter_cases,
        "native_classifier_cases": classifier_cases,
        "substituted_dependencies": list(division_imports.values()),
        "jpeg_encoding_executed": False,
    })
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--firmware-root", required=True, type=Path,
                        help="Existing firmware.tar_unpacked directory; opened read-only")
    parser.add_argument("--replay", action="store_true", help="Run bounded native Unicorn checks")
    args = parser.parse_args()
    try:
        report = replay_firmware(args.firmware_root) if args.replay else inspect_firmware(args.firmware_root)
    except (OSError, ValueError, ImportError) as error:
        parser.exit(1, f"photo-scope probe failed: {error}\n")
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
