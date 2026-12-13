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
    "libmpr.so": (
        "0700_part_image/dev/nflasha15_unpacked/lib/libmpr.so", 12740352,
        "40a86215a4a03d30be0f12a492739898c509a5eb221586e774478c545b09bb12",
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
    "jpeg_dimension_logger": (0x636A3768, "364810b578440c46096871f1bff6"),
    "yc_descriptor_bridge": (0x638E66EC, "2de9f04f95b082468b461f9c1e46"),
    "yc_geometry_window": (0x638E649A, "01238df86431a09bbdf884225a955c93"),
    "capture_cutout_store": (0x638B14CA, "bdf86012bdf8622205f5d64385f80a68"),
    "capture_preview_init": (0x638DFD56, "d4f8003204f5d645626b072bd4f89460"),
    "capture_window_select": (0x638DF4C4, "2de9f04f05468bb00c461e46174602b1"),
    "ccnr_capture_stage": (0x638C410C, "02f4f2032de9f04f9342adf5377df44f"),
    "ccnr_capture_payload": (0x638C435A, "614a002380f8c4300446bdf88a120260"),
    "ccnr_capture_message": (0x638C4576, "2020adf85402ada84ff4017300244ff4"),
    "ccnr_api_receive": (0x63C58CD0, "2de9f04f91b000278b4604468df83f70"),
    "ccnr_payload_copy": (0x63C65718, "0b9a01460a9852f6bcec002008b010bd"),
    "ccnr_primary_window": (0x63C58EE2, "d4f88430f360d4f888303361d4f88c307361"),
    "ccnr_center_window": (0x636B877C, "3369d5f898221b685969d8694f1edc68"),
    "ccnr_retry": (0x636BADBC, "94f8593423b1059b013b05937ff4"),
    "ccnr_wait_error": (0x636B95A4, "10f1320f40f037810ee1b4f8"),
    "ccnr_drain_error": (0x636B9118, "10f1320f24d12046fff73cfd"),
    "ccnr_timeout": (0x636B8B9C, "30b50446964885b000257844"),
    "strip_transfer": (0x63A1A4CC, "8b6a2de9f341044690f8aa00"),
    "strip_transfer_input": (0x63A1B3FC, "022e09d1a3692846e2695a43"),
    "strip_transfer_output": (0x63A1B4C6, "022e09d1a36a2846e26a5a43"),
    "tanz_ready": (0x639FF31C, "2de9f04ff5b0044640220e465da8"),
    "tanz_encode": (0x639FEEB0, "2de9f04ff5b0044640220f465da8"),
    "tanz_input_geometry": (0x639F7FD0, "2de9f0478ab00d46044600211646"),
    "jpeg_compressed_input_check": (0x639F7854, "30b587b0002304460593c3684bb90569"),
    "dmm_dispatch": (0x635DD770, "08b5044b044a7b44"),
    "dmm_dispatch_return": (0x635DD782, "08bd"),
    "dmm_alloc_new": (0x63940284, "2de9f04fa1b005460f46bdf8"),
    "dmm_free": (0x63940720, "2de9f041a0b005460e461746"),
}
USER_DMM_EXPORTS = {
    "_ZN9DmmAccess18DmmAllocateAndOpenEj": 0x20241,
    "_ZN9DmmAccess15DmmCloseAndFreeEt": 0x1FCF5,
    "_ZN9DmmAccess7BufFreeEPh": 0x1F719,
    "_ZN12DmmAccessPLA23GetExtCountFromDmmAllocEPv": 0x213F9,
    "_ZN12DmmAccessPLA22GetExtAdrsFromDmmAllocEPvt": 0x21409,
    "_ZN12DmmAccessPLA22GetExtSizeFromDmmAllocEPvt": 0x21421,
    "_ZN12DmmAccessPLA25GetUnitHandleFromDmmAllocEPv": 0x21439,
}
JPEG_MAPPING_WINDOWS = {
    0xDEA504: "2de9f04f85b002af0e460446",
    0xDEA822: "48460321b66afbf7d0ff",
    0xDEA82C: "f0b103692bb1c268c4f8b430b618c4f8b060",
    0xDEA86C: "07f10c07bd46bde8f08f00bf",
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
    "jpeg_main_yc": (0x638C98EA, 0x638E67A4),
    "yc_descriptor_bridge": (0x638E6816, 0x638E66EC),
    "yc_registration": (0x638E6792, 0x638E645C),
    "capture_cutout_calc": (0x638B14C6, 0x63D3F324),
    "capture_size_init": (0x638B0BD8, 0x638DFC84),
    "capture_preview_descriptor": (0x638DFDCE, 0x638DF7A8),
    "capture_preview_lookup": (0x638DF7C4, 0x638DEF54),
    "ccnr_stage_zero_flags": (0x638C47A6, 0x638C410C),
    "ccnr_stage_window_flags": (0x638C48C4, 0x638C410C),
    "ccnr_stage_adjust_flags": (0x638C4154, 0x638E631C),
    "ccnr_stage_window": (0x638C4164, 0x638DF4C4),
    "ccnr_stage_preview": (0x638C4186, 0x638DF7DC),
    "ccnr_stage_main_yc": (0x638C420A, 0x638E67A4),
    "ccnr_stage_preview_yc": (0x638C4258, 0x638E67A4),
    "ccnr_stage_aspect": (0x638C43C2, 0x638E6180),
    "ccnr_stage_dispatch": (0x638C4602, 0x638C4038),
    "ccnr_stage_send": (0x638C4054, 0x638A9134),
    "ccnr_api_payload": (0x63C58DF0, 0x63C656D6),
    "ccnr_api_dispatch": (0x63C59094, 0x636BAA30),
    "ccnr_encode_request": (0x636BAAC0, 0x636B9F30),
    "ccnr_main_resize": (0x636B711A, 0x636B5400),
    "ccnr_preview_resize": (0x636B7310, 0x636B5400),
    "ccnr_transfer_start": (0x636B8426, 0x636C7A30),
    "ccnr_transfer_next": (0x636B7FF0, 0x636C7A30),
    "ccnr_transfer_request": (0x636C7B40, 0x63C7C2C2),
    "ccnr_transfer_driver": (0x63A19C3E, 0x63A1A4CC),
    "ccnr_transfer_submit": (0x63A1A55C, 0x63D70E30),
    "ccnr_transfer_read": (0x63D70E9A, 0x63A1B3DC),
    "ccnr_transfer_write": (0x63D70E8A, 0x63A1B4A8),
    "strip_port_input": (0x63A1B40E, 0x63D708DC),
    "strip_port_output": (0x63A1B4D8, 0x63D708DC),
    "ccnr_wait": (0x636B9462, 0x635DCF68),
    "ccnr_drain": (0x636B8E7A, 0x635DCF68),
    "ccnr_wait_timeout": (0x636B97CE, 0x636B8B9C),
    "ccnr_drain_timeout": (0x636B9120, 0x636B8B9C),
    "ccnr_ready_request": (0x636B7A0E, 0x636B508C),
    "ccnr_strip_request": (0x636B7BB2, 0x636B50E8),
    "tanz_ready_driver": (0x63D67988, 0x639FF31C),
    "tanz_strip_driver": (0x63D679F8, 0x639FEEB0),
    "tanz_ready_compressed": (0x639FF39C, 0x639F7854),
    "tanz_strip_compressed": (0x639FEF8C, 0x639F7854),
    "tanz_ready_geometry": (0x639FF486, 0x639F7FD0),
    "tanz_strip_geometry": (0x639FF0E6, 0x639F7FD0),
}
MEDIA_DISPATCH = {
    "set_still_size": (0x8A4608, 0x542B48, 0xA0, 0x7A7B3C, 0x768258),
    "set_still_size_margin": (0x8A6090, 0x548D2A, 0x94, 0x7A7BE8, 0x7691D8),
    "set_target_still_size": (0x8A201A, 0x5432CA, 0x12C, 0x7A743C, 0x76873C),
}
MEDIA_CALLS = ((0x769224, 0x8D4E08), (0x7687B6, 0x8D4E24))
SIZE_TABLE = 0x63E6188A
ASPECT_CLASSIFIER = 0x23884
CLASSIFIER_CASES = (
    (6000, 4000, 2), (1920, 1080, 1), (6000, 3376, 0xFFFFFFFF),
    (4000, 4000, 0xFFFFFFFF), (6000, 2512, 0xFFFFFFFF),
    (4240, 1776, 0xFFFFFFFF), (3008, 1256, 0xFFFFFFFF),
)
JPEG_DIMENSION_LABELS = (
    ("jpegImageSizeX", 0x28, 0x636A37D0, 0x636A37D4, 0x636A37D2),
    ("jpegImageSizeY", 0x2A, 0x636A37DA, 0x636A37DE, 0x636A37DC),
    ("primaryImageSizeX", 0x2C, 0x636A37E4, 0x636A37E8, 0x636A37E6),
    ("primaryImageSizeY", 0x2E, 0x636A37EE, 0x636A37F2, 0x636A37F0),
)
YC_GEOMETRY_LABELS = (
    "recordSizeX", "recordSizeY", "canvasSizeX", "canvasSizeY",
    "validOffsetX", "validOffsetY", "validSizeX", "validSizeY",
    "targetOffsetX", "targetOffsetY", "targetSizeX", "targetSizeY",
)
YC_DESCRIPTOR_CASES = (
    (6000, 4000, 6000, 2512, 0, 744),
    (4240, 2832, 4240, 1776, 0, 528),
    (3008, 2000, 3008, 1256, 0, 372),
    (6016, 4032, 6000, 2512, 8, 760),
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


def _geometry_labels(image):
    from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB
    from capstone.arm import ARM_OP_MEM, ARM_OP_REG, ARM_REG_PC

    disassembler = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
    disassembler.detail = True

    def check(label, offset, load_site, add_site, read_site, base_register, value_register):
        def instruction(address):
            decoded = list(disassembler.disasm(
                image[address - ORIL_BASE:address - ORIL_BASE + 4], address, count=1))
            if len(decoded) != 1:
                raise ValueError(f"Missing label instruction at {address:#x}")
            return decoded[0]

        load, add, read = (instruction(address) for address in (load_site, add_site, read_site))
        if (load.mnemonic != "ldr" or len(load.operands) != 2 or
                load.operands[0].type != ARM_OP_REG or
                load.operands[1].type != ARM_OP_MEM or
                load.operands[1].mem.base != ARM_REG_PC or load.operands[1].mem.index != 0):
            raise ValueError(f"Unexpected label literal at {load_site:#x}")
        register = load.reg_name(load.operands[0].reg)
        if add.mnemonic != "add" or add.op_str != f"{register}, pc":
            raise ValueError(f"Unexpected PIC label add at {add_site:#x}")
        if (read.mnemonic, read.op_str) != (
                "ldrh", f"{value_register}, [{base_register}, #{offset:#x}]"):
            raise ValueError(f"Geometry field read mismatch at {read_site:#x}")
        literal = ((load_site + 4) & ~3) + load.operands[1].mem.disp
        relative = struct.unpack_from("<i", image, literal - ORIL_BASE)[0]
        address = add_site + 4 + relative
        if not ORIL_BASE <= address < ORIL_BASE + len(image):
            raise ValueError(f"Label address outside image at {load_site:#x}")
        text = image[address - ORIL_BASE:image.index(0, address - ORIL_BASE)].decode("ascii")
        name = text.removeprefix("[SDF] ").split("=", 1)[0].split(":", 1)[0].strip()
        if name != label:
            raise ValueError(f"Geometry label mismatch at {address:#x}: {text}")
        return {"offset": f"{offset:#x}", "read_site": f"{read_site:#x}",
                "label_address": f"{address:#x}", "text": text}

    return {
        "jpeg_payload": {
            label: check(label, offset, load, add, read, "r4", "r1")
            for label, offset, load, add, read in JPEG_DIMENSION_LABELS
        },
        "yc_attribute": {
            label: check(label, 0x14 + 2 * index, 0x6364D3A8 + 0x22 * index,
                         0x6364D3B0 + 0x22 * index, 0x6364D3B6 + 0x22 * index, "r7", "r3")
            for index, label in enumerate(YC_GEOMETRY_LABELS)
        },
    }


def inspect_firmware(root):
    from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB
    from elftools.elf.elffile import ELFFile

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
    message = 0x636B8BAA + struct.unpack_from("<I", image, 0x636B8DFC - ORIL_BASE)[0]
    if not image.startswith(b"[SDF][CCNR] Timeout! (...going to whole module RETRY)\0", message - ORIL_BASE):
        raise ValueError("CCNR timeout diagnostic mismatch")
    if struct.unpack_from("<I", image, 0x638C9670 - ORIL_BASE)[0] != 0x560013:
        raise ValueError("JPEG dispatcher message mismatch")
    if (not image.startswith(b"Rcv_MblSpcZima_Base\0", 0x63F1B6E6 - ORIL_BASE) or
            struct.unpack_from("<I", image, 0x644E8880 - 4 - ORIL_BASE)[0] != 0x6451F568 or
            struct.unpack_from("<I", image, 0x6451F56C - ORIL_BASE)[0] != 0x63ECCAB6 or
            not image.startswith(b"13ApiCcnrEncode\0", 0x63ECCAB6 - ORIL_BASE) or
            struct.unpack_from("<I", image, 0x644E8880 + 0x4C - ORIL_BASE)[0] != 0x63C58CD1):
        raise ValueError("CCNR capture stage or receiver identity mismatch")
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
    with (root / FIRMWARE_FILES["libmprctrl.so"][0]).open("rb") as stream:
        symbols = {symbol.name: symbol["st_value"] for symbol in
                   ELFFile(stream).get_section_by_name(".dynsym").iter_symbols()
                   if symbol.name in USER_DMM_EXPORTS and symbol["st_shndx"] != "SHN_UNDEF"}
    if symbols != USER_DMM_EXPORTS:
        raise ValueError("User DMM export identity mismatch")
    for address, name in ((0x11484, "_ZN9DmmAccess26DmmAllocateNEWAndOpen_bodyEjttt"),
                          (0x121EC, "_ZN9DmmAccess19DmmCloseORFree_bodyEttt")):
        if _plt_import(segments, imports, address) != name:
            raise ValueError("User DMM wrapper transport mismatch")
    obj_segments, obj_imports = _elf_image(root / FIRMWARE_FILES["libObj.so"][0])
    movie_setup = ((0x8F59DE, 0xFF32C, '_ZN5MprIf15SetMovieRecModeEm'),
                   (0x8F5B82, 0xFF4E0, '_ZN5MprIf15SetRecAudioTypeEPNS_14AudioTypeParamEm'),
                   (0x8F5BEE, 0xFD1F4, '_ZN5MprIf12SetRecAspectEPNS_12VAspectParamEm'),
                   (0x8F5C5A, 0xFD4B8, '_ZN5MprIf16SetRecDefinitionEPNS_16VResolutionParamEm'))
    for site, target, symbol in movie_setup:
        instructions = list(disassembler.disasm(_segment_bytes(obj_segments, site, 4), site))
        if (len(instructions) != 1 or (instructions[0].mnemonic, instructions[0].op_str) != ('blx', f'#{target:#x}') or
                _plt_import(obj_segments, obj_imports, target) != symbol):
            raise ValueError(f'Movie setting call mismatch at {site:#x}')
    for site, target in ((0x905866, 0x8F59B0), (0x9058E6, 0x8F5B5C), (0x9058FC, 0x8F5BC8), (0x905910, 0x8F5C34)):
        instructions = list(disassembler.disasm(_segment_bytes(obj_segments, site, 4), site))
        if len(instructions) != 1 or (instructions[0].mnemonic, instructions[0].op_str) != ('bl', f'#{target:#x}'):
            raise ValueError(f'Movie setup dispatch mismatch at {site:#x}')
    for address, signature in JPEG_MAPPING_WINDOWS.items():
        if _segment_bytes(obj_segments, address, len(bytes.fromhex(signature))).hex() != signature:
            raise ValueError("Native JPEG mapping window identity mismatch")
    mpr_segments, _ = _elf_image(root / FIRMWARE_FILES["libmpr.so"][0])
    if _segment_bytes(mpr_segments, 0x45961E, 12).hex() != "4fea4a463a69760cc6f50046":
        raise ValueError("Native JPEG writer padding window identity mismatch")
    media_calls = list(MEDIA_CALLS)
    for site, dispatch, slot, method, target in MEDIA_DISPATCH.values():
        media_calls.extend(((site, dispatch), (method + 10, target)))
        instructions = list(disassembler.disasm(_segment_bytes(mpr_segments, dispatch, 20), dispatch))
        if (len(instructions) != 9 or instructions[4].mnemonic != "ldr.w" or
                instructions[4].op_str != f"r4, [r0, #{slot:#x}]" or
                (instructions[-1].mnemonic, instructions[-1].op_str) != ("blx", "r4")):
            raise ValueError(f"Media dispatch mismatch at {dispatch:#x}")
    for site, target in media_calls:
        instructions = list(disassembler.disasm(_segment_bytes(mpr_segments, site, 4), site))
        if len(instructions) != 1 or (instructions[0].mnemonic, instructions[0].op_str) != ("bl", f"#{target:#x}"):
            raise ValueError(f"Media call mismatch at {site:#x}")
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
    conversion = list(disassembler.disasm(_segment_bytes(segments, 0x12A0C, 4), 0x12A0C))
    if (len(conversion) != 1 or (conversion[0].mnemonic, conversion[0].op_str) != ('blx', '#0x11a30') or
            _plt_import(segments, imports, 0x11A30) !=
            '_ZN10MprCtrlCnv17Exchg_StillAspectEPN3MPR7SAspectEPN13UtilStillSize13ContentAspectE'):
        raise ValueError('Still-size list aspect conversion mismatch')

    table = [
        [list(struct.unpack_from("<HH", image, SIZE_TABLE - ORIL_BASE + 4 * (row * 6 + column)))
         for column in range(6)] for row in range(11)
    ]
    return {
        "schema_version": 2,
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
        "media_dispatch": {name: {"slot": hex(slot), "observed_object_method": hex(method),
                                   "implementation": hex(target)}
                           for name, (_, _, slot, method, target) in MEDIA_DISPATCH.items()},
        "classifier_offset": f"{ASPECT_CLASSIFIER:#x}",
        "movie_setup_imports": {hex(site): symbol for site, _, symbol in movie_setup},
        "still_list_aspect_conversion": {"site": "0x12a0c", "function": "0x17a72", "capture_path_verified": False},
        "user_dmm_interface": {"library": "libmprctrl.so", "exports": USER_DMM_EXPORTS,
                               "runtime_allocation_verified": False},
        "jpeg_mapping_layout": {"region_base_offset": 0x28, "preview_pointer_offset": 0xB0,
                                "preview_encoded_length_offset": 0xB4, "writer_padding_alignment": 0x8000},
        "jpeg_request_window": {"start": "0x638c9716", "stop": "0x638c9786"},
        "geometry_labels": _geometry_labels(image),
        "jpeg_transport": {"dispatcher": "0x638c95b4", "message": "0x560013",
                           "bytes": 84, "not_followed_to_encoder": True},
        "ccnr_transport": {"stage": "Rcv_MblSpcZima_Base", "dispatcher": "0x638c4038", "message": "0x560013",
                           "command": "0x02042000", "bytes": 32, "unit_type": "0xe0b00", "payload_bytes": 244,
                           "receiver": "ApiCcnrEncode", "vtable": "0x644e8880", "slot": "0x4c",
                           "stage_hit_verified": False, "user_entry_verified": False},
        "unresolved": [
            "JPEG-only YC descriptor ownership, asynchronous lifetime and crop-vs-scale behavior",
            "JPEG encoder dimension and buffer alignment contracts",
            "EXIF, thumbnail and playback size propagation",
            "LCD/EVF preview geometry and focus coordinates",
        ],
        "camera_accessed": False,
        "deployable": False,
    }


def _replay_yc_geometry(machine, descriptor, pixel_format, stack, source):
    from unicorn import arm_const as arm

    fixture = struct.pack("<6H", *descriptor)
    machine.mem_write(source, fixture)
    machine.mem_write(stack, bytes([0xA5]) * 4096)
    entry_sp = stack + 2048
    arguments = [0x11223344, source, 0, pixel_format] + [0] * 12
    machine.mem_write(entry_sp, struct.pack("<16I", *arguments))
    for register, value in ((arm.UC_ARM_REG_R0, 0x100), (arm.UC_ARM_REG_R1, 0x200),
                            (arm.UC_ARM_REG_R2, 7), (arm.UC_ARM_REG_R3, 0x1234),
                            (arm.UC_ARM_REG_SP, entry_sp)):
        machine.reg_write(register, value)
    machine.emu_start(ORIL_FUNCTIONS["yc_descriptor_bridge"][0] | 1, 0x638E6792, count=1000)
    bridge_sp = entry_sp - 0x78
    canvas_width, canvas_height, width, height, offset_x, offset_y = descriptor
    expected_arguments = (width, height, canvas_width, canvas_height,
                          width, height, offset_x, offset_y, width, height, 0, 0)
    if (machine.reg_read(arm.UC_ARM_REG_PC) != 0x638E6792 or
            machine.reg_read(arm.UC_ARM_REG_SP) != bridge_sp or
            struct.unpack("<12H", bytes(machine.mem_read(bridge_sp + 4, 24))) != expected_arguments):
        raise ValueError("Native YC descriptor-bridge replay failed")

    geometry_sp = bridge_sp - 0x280
    machine.reg_write(arm.UC_ARM_REG_SP, geometry_sp)
    machine.reg_write(arm.UC_ARM_REG_R4, 0x1234)
    machine.reg_write(arm.UC_ARM_REG_R5, 7)
    machine.reg_write(arm.UC_ARM_REG_R8, 0)
    machine.emu_start(ORIL_FUNCTIONS["yc_geometry_window"][0] | 1, 0x638E6568, count=150)
    actual = struct.unpack("<12H", bytes(machine.mem_read(geometry_sp + 0x178, 24)))
    expected = (width, height, canvas_width, canvas_height, offset_x, offset_y,
                width, height, 0, 0, width, height)
    actual_format = machine.mem_read(geometry_sp + 0x192, 1)[0]
    if (machine.reg_read(arm.UC_ARM_REG_PC) != 0x638E6568 or
            machine.reg_read(arm.UC_ARM_REG_SP) != geometry_sp or actual != expected or
            actual_format != {0: 2, 1: 0, 2: 1, 3: 3, 5: 6}[pixel_format] or
            bytes(machine.mem_read(source, len(fixture))) != fixture):
        raise ValueError("Native YC attribute-geometry replay failed")
    return {"descriptor": list(descriptor), "input_format": pixel_format,
            "attribute_format": actual_format, "geometry": dict(zip(YC_GEOMETRY_LABELS, actual)),
            "windows": [["0x638e66ec", "0x638e6792"], ["0x638e649a", "0x638e6568"]]}


def _replay_capture_stage(machine, stack, output):
    import unicorn
    from unicorn import arm_const as arm

    context, frame = 0x10004000, stack + 2048
    payload, api, primary = output, output + 0x200, output + 0x600
    request, link = output + 0x700, output + 0x900
    machine.mem_map(context, 0x8000, unicorn.UC_PROT_READ | unicorn.UC_PROT_WRITE)

    def window(start, stop, **registers):
        for name, value in registers.items():
            machine.reg_write(getattr(arm, f"UC_ARM_REG_{name}"), value)
        machine.emu_start(start | 1, stop, count=1500)
        if machine.reg_read(arm.UC_ARM_REG_PC) != stop:
            raise ValueError(f"Capture replay did not reach {stop:#x} from {start:#x}")

    def read(address, layout):
        return struct.unpack(layout, machine.mem_read(address, struct.calcsize(layout)))

    cases = []
    for name, aspect, height, top, flags in (
            ("stock-32", 2, 4000, 0, 0x280000), ("stock-169", 0, 3376, 312, 0x280000),
            ("window-239", 0, 2512, 744, 0x280000), ("window-239-32", 2, 2512, 744, 0x280000),
            ("zero-flags", 0, 3376, 312, 0), ("alternate-preview", 2, 3376, 312, 0x280000),
            ("fractional", 0, 3375, 312, 0x280000)):
        fraction = 2048 if name == "fractional" else 0
        source = struct.pack("<6H", 6000, 4000, 6000, 4000, 0, 0)
        machine.mem_write(context, bytes(0x8000))
        machine.mem_write(output, bytes([0xA5]) * 4096)
        machine.mem_write(stack, bytes(4096))
        machine.mem_write(context + 0x22, struct.pack("<2H", 6000, height))
        machine.mem_write(context + 0x34, struct.pack("<2I", aspect, 1))
        machine.mem_write(context + 0x6AFA, source)
        window(0x638DFD56, 0x638DFE26, R4=context, SP=frame)
        machine.mem_write(frame + 0x260, struct.pack("<8H", 0, top, 6000, height, 0, fraction, 0, 0))
        window(0x638B14CA, 0x638B1502, R5=context, R6=0)
        window(0x638C4888 if flags else 0x638C4770, 0x638C4136, R4=context, SP=frame + 0x300)
        if machine.reg_read(arm.UC_ARM_REG_SP) != frame or read(frame + 0x34, "<I") != (flags,):
            raise ValueError("CCNR caller frame or flags mismatch")
        window(0x638C413C, 0x638C414E)
        selection_flags = 0x2C0000 if flags else 0
        machine.mem_write(frame + 0x34, struct.pack("<I", selection_flags))
        window(0x638C4158, 0x638C418A)
        window(0x638C41E0, 0x638C420A)
        if machine.reg_read(arm.UC_ARM_REG_R3) != context + 0x6AFA or machine.mem_read(context + 0x6AFA, 12) != source:
            raise ValueError("CCNR main YC registration did not retain the full source")
        window(0x638C4236, 0x638C4258, R0=0)
        preview_width, tag = (1616, 1) if aspect == 2 else (1920, 2)
        preview_descriptor = read(machine.reg_read(arm.UC_ARM_REG_R3), "<6H")
        if (machine.reg_read(arm.UC_ARM_REG_R0) != 0x50B0B or
                preview_descriptor != (preview_width, 1080, preview_width, 1080, 0, 0)):
            raise ValueError("CCNR preview YC registration mismatch")
        window(0x638C435A, 0x638C43DC, R0=payload, R9=0x1234)
        window(0x638C43E0, 0x638C4544, R0=0, R10=0x2345)
        machine.mem_write(frame + 0xE0, struct.pack("<H", 0x5678))
        machine.mem_write(frame + 0x2B8, struct.pack("<I", 0x6110))
        window(0x638C4576, 0x638C45CE)
        window(0x638C45EC, 0x638A9170)
        envelope = machine.reg_read(arm.UC_ARM_REG_R2)
        message = envelope + 0x24
        if (machine.reg_read(arm.UC_ARM_REG_R1) != 0x560013 or
                read(frame, "<I") != (0x63F1B6E6,) or read(envelope + 0x18, "<2H") != (1, 0x34) or
                read(message, "<2I") != (0x02042000, 32) or read(message + 0x14, "<IH") != (0xE0B00, 0x5678) or
                machine.mem_read(message, 32) != machine.mem_read(frame + 0x250, 32)):
            raise ValueError("CCNR capture message mismatch")

        window(0x63C58D90, 0x63C58DF0, R4=api, R11=message - 0x1C, SP=frame)
        if (machine.reg_read(arm.UC_ARM_REG_R1) != 0xE0B00 or machine.reg_read(arm.UC_ARM_REG_R2) != 0x5678 or
                machine.reg_read(arm.UC_ARM_REG_R3) != 0 or read(frame, "<2I") != (api + 0x6C, 0xF4)):
            raise ValueError("CCNR capture payload reference mismatch")
        window(0x63C65718, 0x63C65724, R0=payload, SP=frame - 0x28)
        window(0x63C58E2A, 0x63C58F24, R4=api, R5=request, R6=primary, R7=0, R10=link, SP=frame)
        window(0x63C58F58, 0x63C58FD6)
        rows, phase = (height, (top << 12) + fraction) if flags else (4000, 0)
        fields = read(primary + 0xC, "<5I")
        if (read(request + 0x10, "<I") != (link,) or read(link, "<I") != (primary,) or
                read(request + 8, "<H") != (0x1234,) or read(request + 0x40, "<H") != (0x2345,) or
                machine.mem_read(api + 0x6C, 0xF4) != machine.mem_read(payload, 0xF4) or
                read(api + 0x160, "<I") != (0,) or read(request + 0x24, "<2I") != (1, tag) or
                read(request + 0x48, "<I") != (preview_width * 1080 * 2,) or
                fields != (rows << 12, 6000, rows, preview_width, 1080) or read(primary + 0x2C, "<I") != (phase,)):
            raise ValueError(f"CCNR capture geometry mismatch: {name}")
        cases.append({"case": name, "aspect": aspect, "flags": hex(flags), "aspect_tag": read(request + 0x28, "<I")[0],
                      "selection_flags_fixture": hex(selection_flags), "flag_adjustment_executed": False,
                      "source_height_q12": fields[0], "source_top_q12": read(primary + 0x2C, "<I")[0],
                      "main": list(fields[1:3]), "preview_bytes": read(request + 0x48, "<I")[0],
                      "preview": list(fields[3:]), "synthetic_cutout": True, "transport_executed": False,
                      "preview_field_of_view_verified": False})
    return cases


def _replay_ccnr_windows(machine, source, output):
    from unicorn import arm_const as arm

    cases = []
    for name, height, top, target, preview_width, step, preview_step, phase, preview_phase in (
            ("stock-32", 4000, 0, 4000, 1616, 4096, 15170, 0, 5737),
            ("stock-169", 3376, 312, 3376, 1920, 4096, 12803, 1277952, 4781),
            ("height-only", 3376, 312, 2512, 1920, 5504, 9526, 1279680, 3251),
            ("window-239", 2512, 744, 2512, 1920, 4096, 9526, 3047424, 3251)):
        api = bytearray(0x160)
        fields = (height << 12, 6000, target, preview_width, 1080)
        struct.pack_into("<5I", api, 0x84, *fields)
        struct.pack_into("<I", api, 0xA4, top << 12)
        machine.mem_write(source, bytes(api))
        machine.mem_write(output, bytes([0xA5]) * 0xAC)
        machine.reg_write(arm.UC_ARM_REG_R4, source)
        machine.reg_write(arm.UC_ARM_REG_R6, output)
        machine.reg_write(arm.UC_ARM_REG_R7, 0)
        machine.reg_write(arm.UC_ARM_REG_CPSR, machine.reg_read(arm.UC_ARM_REG_CPSR) & ~(1 << 30))
        machine.emu_start(ORIL_FUNCTIONS["ccnr_primary_window"][0] | 1, 0x63C58F24, count=32)
        primary = bytes(machine.mem_read(output, 0xAC))
        if (machine.reg_read(arm.UC_ARM_REG_PC) != 0x63C58F24 or
                struct.unpack_from("<5I", primary, 12) != fields or
                struct.unpack_from("<I", primary, 44)[0] != top << 12):
            raise ValueError(f"CCNR primary geometry transfer failed: {name}")

        request, link, scaler = source + 0x200, source + 0x240, output + 0x200
        machine.mem_write(request + 0x10, struct.pack("<I", link))
        machine.mem_write(link, struct.pack("<I", output))
        machine.mem_write(scaler + 0x298, struct.pack("<5I", step, 0, preview_step, 0, 0))
        machine.reg_write(arm.UC_ARM_REG_R5, scaler)
        machine.reg_write(arm.UC_ARM_REG_R6, request)
        machine.emu_start(ORIL_FUNCTIONS["ccnr_center_window"][0] | 1, 0x636B87C2, count=32)
        result = struct.unpack("<2i", machine.mem_read(scaler + 0x2A4, 8))
        if (machine.reg_read(arm.UC_ARM_REG_PC) != 0x636B87C2 or result != (phase, preview_phase) or
                bytes(machine.mem_read(output, 0xAC)) != primary):
            raise ValueError(f"CCNR main/preview offset calculation failed: {name}")
        cases.append({"case": name, "window_rows": [top, height], "output_height": target,
                      "observed_steps_q12": [step, preview_step], "native_offsets_q12": list(result)})
    return cases


def _replay_strip_windows(machine, source, output, stack, sentinel):
    from unicorn import arm_const as arm

    cases = []
    for height, top, target in ((4000, 0, 4000), (3376, 0, 3376), (2512, 0, 2512),
                                (4000, 0, 2512), (4000, 744, 2512), (3376, 0, 2512), (3376, 432, 2512)):
        for port in (2, 4):
            geometry = struct.pack("<11I", 0x30000000, 48, height, 0, 0, 48, height, 0, top, 48, target)
            machine.mem_write(source, geometry)
            machine.reg_write(arm.UC_ARM_REG_R0, source)
            machine.reg_write(arm.UC_ARM_REG_R1, 15)
            machine.reg_write(arm.UC_ARM_REG_SP, stack + 2048)
            machine.reg_write(arm.UC_ARM_REG_LR, sentinel | 1)
            stop = sentinel if height == target else 0x639F7908
            machine.emu_start(ORIL_FUNCTIONS["jpeg_compressed_input_check"][0] | 1, stop, count=80)
            if (machine.reg_read(arm.UC_ARM_REG_PC) != stop or
                    (stop == sentinel and machine.reg_read(arm.UC_ARM_REG_R0) != 0) or
                    bytes(machine.mem_read(source, len(geometry))) != geometry):
                raise ValueError("Compressed strip height check diverged")

            transfers = []
            for name, end, descriptor, expected in (
                    ("strip_transfer_input", 0x63A1B412,
                     (0, port - 1, 64, height, 0, 0, 64, height, 8, top, 48, target), 64 * height * 2),
                    ("strip_transfer_output", 0x63A1B4DC,
                     (0, port, 48, target, 0, 0, 48, target, 0, 0, 48, target), 48 * target * 2)):
                packed = struct.pack("<12I", *descriptor)
                machine.mem_write(source, packed)
                machine.mem_write(output, bytes(0x20))
                machine.mem_write(stack + 2048, bytes([0xA5]) * 36 + bytes(20) + bytes([0xA5]) * 24)
                machine.reg_write(arm.UC_ARM_REG_R4, source)
                machine.reg_write(arm.UC_ARM_REG_R5, output)
                machine.reg_write(arm.UC_ARM_REG_R6, 2)
                machine.reg_write(arm.UC_ARM_REG_SP, stack + 2048)
                machine.emu_start(ORIL_FUNCTIONS[name][0] | 1, end, count=48)
                data = bytes(machine.mem_read(stack + 2048, 80))
                block = data[0x24:0x38]
                if (machine.reg_read(arm.UC_ARM_REG_PC) != end or
                        machine.reg_read(arm.UC_ARM_REG_SP) != stack + 2048 or
                        bytes(machine.mem_read(source, len(packed))) != packed or
                        data[:0x24] + data[0x38:] != bytes([0xA5]) * 60 or
                        block[4:6] != bytes([descriptor[1], 3]) or struct.unpack_from("<I", block, 12)[0] != expected):
                    raise ValueError(f"Unexpected port transfer for {name}")
                transfers.append(block.hex())
            cases.append({"input_height": height, "target_top": top, "target_height": target,
                          "ports": [port - 1, port], "input_block": transfers[0], "output_block": transfers[1],
                          "compressed_geometry_accepted": stop == sentinel, "pixels_verified": False})
    return cases


def _replay_writer_callbacks(machine, segments, source):
    import unicorn
    from unicorn import arm_const as arm

    machine.mem_map(0x411000, 4096, unicorn.UC_PROT_READ | unicorn.UC_PROT_EXEC)
    machine.mem_write(0x411000, _segment_bytes(segments, 0x411000, 4096))
    recorder = 0x10004000
    machine.mem_map(recorder, 8192, unicorn.UC_PROT_READ | unicorn.UC_PROT_WRITE)
    machine.mem_write(source + 36, struct.pack("<I", source + 64))
    cases = []
    for command, entry, logger, resume, stop, state in (
            ("Write", 0x41150E, 0x411522, 0x411526, 0x41153A, 2),
            ("Stop", 0x41141A, 0x41142E, 0x411432, 0x411440, 0)):
        for status, slot in ((0, 0), (1, 1), (0xFFFFFFFF, 2)):
            target = recorder + 0x19EC + slot * 4
            machine.mem_write(target, b"\xa5" * 4)
            machine.mem_write(source + 64, struct.pack("<I", status))
            for register, value in ((arm.UC_ARM_REG_R2, 0), (arm.UC_ARM_REG_R4, recorder),
                                    (arm.UC_ARM_REG_R5, slot), (arm.UC_ARM_REG_R6, recorder + 0x1A00),
                                    (arm.UC_ARM_REG_R7, source)):
                machine.reg_write(register, value)
            machine.emu_start(entry | 1, logger, count=16)
            diagnostic = machine.reg_read(arm.UC_ARM_REG_R1)
            result = "NG" if status else "OK"
            expected = f"<cb<StillWriter({command}) {result}\0".encode("ascii")
            if (machine.reg_read(arm.UC_ARM_REG_PC) != logger or machine.reg_read(arm.UC_ARM_REG_R3) != status or
                    _segment_bytes(segments, diagnostic, len(expected)) != expected):
                raise ValueError("Unexpected writer callback status branch")
            machine.emu_start(resume | 1, stop, count=16)
            if (machine.reg_read(arm.UC_ARM_REG_PC) != stop or
                    struct.unpack("<I", machine.mem_read(target, 4))[0] != state):
                raise ValueError("Unexpected writer callback state transition")
            cases.append({"command": command, "slot": slot, "status": status, "branch": result,
                          "state": state, "synthetic_callback": True, "commit_verified": False})
    return cases


def _replay_media_selection(machine, segments, source, output, stack, sentinel):
    import unicorn
    from unicorn import arm_const as arm

    machine.mem_map(0x8D4000, 4096, unicorn.UC_PROT_READ | unicorn.UC_PROT_EXEC)
    machine.mem_write(0x8D4000, _segment_bytes(segments, 0x8D4000, 4096))
    machine.mem_map(stack, 4096, unicorn.UC_PROT_READ | unicorn.UC_PROT_WRITE)
    machine.mem_map(sentinel, 4096, unicorn.UC_PROT_READ | unicorn.UC_PROT_EXEC)
    table = struct.pack("<10I", 3, 0, 0, 1, 0, 1, 0, 0, 21, 0)
    machine.mem_write(source, table)
    cases = []
    for kind, index, status in ((1, 8, 0), (1, 20, 0), (1, 21, 1), (1, 2512, 1), (1, 0xFFFF, 0), (2, 8, 1)):
        expected = bytearray([0xA5]) * 0x600
        struct.pack_into("<I", expected, 0x4E0, source)
        struct.pack_into("<I", expected, 0x4E8, 2)
        machine.mem_write(output, bytes(expected))
        machine.reg_write(arm.UC_ARM_REG_R0, output)
        machine.reg_write(arm.UC_ARM_REG_R1, kind)
        machine.reg_write(arm.UC_ARM_REG_R2, index)
        machine.reg_write(arm.UC_ARM_REG_SP, stack + 2048)
        machine.reg_write(arm.UC_ARM_REG_LR, sentinel | 1)
        machine.emu_start(0x8D4E25, sentinel, count=80)
        if not status:
            struct.pack_into("<I", expected, 0x4E4, source + 20)
            struct.pack_into("<I", expected, 0x4D4, index)
        if (machine.reg_read(arm.UC_ARM_REG_PC) != sentinel or machine.reg_read(arm.UC_ARM_REG_R0) != status or
                machine.reg_read(arm.UC_ARM_REG_SP) != stack + 2048 or
                bytes(machine.mem_read(source, len(table))) != table or machine.mem_read(output, len(expected)) != expected):
            raise ValueError("Native media table selection replay diverged")
        cases.append({"record_type": kind, "index": index, "status": status, "synthetic_table": True})
    return cases


def replay_firmware(root, *, yc_descriptors=YC_DESCRIPTOR_CASES, jpeg_parameters=None):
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
    capture_cases = _replay_capture_stage(machine, stack, output)
    ccnr_cases = _replay_ccnr_windows(machine, source, output)
    strip_cases = _replay_strip_windows(machine, source, output, stack, sentinel)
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

    fixtures = []
    for jpeg_size, primary_size in (
            ((6000, 4000), (6000, 2512)), ((4240, 2832), (4240, 1776)),
            ((3008, 2000), (3008, 1256)), ((6000, 4000), (6000, 4000))):
        fixture = bytearray(0x24)
        struct.pack_into("<H", fixture, 0, 0x1234)
        struct.pack_into("<I", fixture, 4, 0x11223344)
        struct.pack_into("<H", fixture, 8, 0x2345)
        struct.pack_into("<III", fixture, 0xC, 0x22334455, 0x33445566, 0x44556677)
        struct.pack_into("<4H", fixture, 0x18, *jpeg_size, *primary_size)
        fixture[0x20:0x23] = bytes((2, 3, 4))
        fixtures.append(bytes(fixture))
    if jpeg_parameters is not None:
        fixtures = [bytes(parameters) for parameters in jpeg_parameters]
    jpeg_parameter_cases = []
    for fixture in fixtures:
        if len(fixture) != 0x24:
            raise ValueError("JPEG parameter fixture must be 36 bytes")
        jpeg_size = struct.unpack_from("<HH", fixture, 0x18)
        primary_size = struct.unpack_from("<HH", fixture, 0x1C)
        stream_valid_length, stream_offset = struct.unpack_from("<II", fixture, 0x10)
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
                struct.unpack_from("<4H", packet, 0x4C) != (*jpeg_size, *primary_size) or
                packet[0x28:0x2A] != fixture[:2] or packet[0x30:0x34] != fixture[4:8] or
                packet[0x34:0x36] != fixture[8:10] or packet[0x38:0x3C] != fixture[12:16] or
                struct.unpack_from("<I", packet, 0x40)[0] != (
                    (stream_valid_length + stream_offset + 0x1000) & 0xFFFFFFFF) or
                packet[0x44:0x48] != fixture[20:24] or packet[0x48:0x4C] != fixture[16:20] or
                packet[0x55:0x58] != fixture[0x20:0x23] or
                bytes(machine.mem_read(source, len(fixture))) != bytes(fixture)):
            raise ValueError("Native JPEG parameter-window replay failed")
        jpeg_parameter_cases.append({
            "jpeg_image_size": list(jpeg_size), "primary_image_size": list(primary_size),
            "request_offsets": ["0x4c", "0x50"],
            "request_pairs": [list(struct.unpack_from("<HH", packet, offset))
                              for offset in (0x4C, 0x50)],
        })

    yc_cases = [_replay_yc_geometry(machine, descriptor, pixel_format, stack, source)
                for descriptor in yc_descriptors for pixel_format in (0, 1, 2, 3, 5)]

    compressed_input_cases = []
    for width, height, canvas_height, offset_y, expected in (
            (1616, 1080, 1080, 0, 0), (1616, 680, 680, 0, 0),
            (1616, 680, 1080, 200, 2), (1616, 680, 1080, 0, 2),
            (640, 272, 272, 0, 0)):
        fixture = bytearray(44)
        struct.pack_into("<11I", fixture, 0, 0x19136800, width, canvas_height,
                         0, offset_y, width, height, 0, 0, width, height)
        machine.mem_write(source, bytes(fixture))
        machine.mem_write(stack, b"\xA5" * 4096)
        machine.reg_write(arm.UC_ARM_REG_R0, source)
        machine.reg_write(arm.UC_ARM_REG_R1, 4)
        machine.reg_write(arm.UC_ARM_REG_SP, stack + 2048)
        machine.reg_write(arm.UC_ARM_REG_LR, sentinel | 1)
        for register, value in zip(saved_registers, preserved):
            machine.reg_write(register, value)
        machine.emu_start(ORIL_FUNCTIONS["jpeg_compressed_input_check"][0] | 1,
                          0x639F7876 if expected else sentinel, count=100)
        expected_pc = 0x639F7876 if expected else sentinel
        if (machine.reg_read(arm.UC_ARM_REG_PC) != expected_pc or
                bytes(machine.mem_read(source, len(fixture))) != bytes(fixture)):
            raise ValueError("Compressed JPEG input check replay diverged")
        if not expected and (
                machine.reg_read(arm.UC_ARM_REG_R0) != 0 or
                machine.reg_read(arm.UC_ARM_REG_SP) != stack + 2048 or
                [machine.reg_read(register) for register in saved_registers] != preserved):
            raise ValueError("Compressed JPEG input acceptance replay failed")
        compressed_input_cases.append({
            "size": [width, height], "canvas_height": canvas_height, "offset_y": offset_y,
            "accepted": expected == 0, "stopped_at_error_branch": expected != 0,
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

    machine.mem_map(source, 4096, unicorn.UC_PROT_READ)
    machine.mem_map(output, 4096, unicorn.UC_PROT_READ | unicorn.UC_PROT_WRITE)
    aspect_cases = []
    for content, expected in ((0, 0), (1, 2), (2, 1), (3, 0), (0xFFFFFFFF, 0), (239, 0)):
        machine.mem_write(source, struct.pack('<I', content))
        machine.mem_write(output, b'\xa5' * 12)
        machine.reg_write(arm.UC_ARM_REG_R0, output + 4)
        machine.reg_write(arm.UC_ARM_REG_R1, source)
        machine.reg_write(arm.UC_ARM_REG_SP, stack + 2048)
        machine.reg_write(arm.UC_ARM_REG_LR, sentinel | 1)
        machine.emu_start(0x17A73, sentinel, count=32)
        if (machine.reg_read(arm.UC_ARM_REG_PC) != sentinel or machine.reg_read(arm.UC_ARM_REG_SP) != stack + 2048 or
                machine.mem_read(output, 12) != struct.pack('<3I', 0xA5A5A5A5, expected, 0xA5A5A5A5)):
            raise ValueError('Still-size list aspect conversion diverged')
        aspect_cases.append({'content': hex(content), 'still': expected})
    allocation = struct.pack("<HhHH6I", 0x8001, 0, 42, 0x55, 2, 0x1B9,
                             0x18000000, 0x120000, 0x19000000, 0x80000)
    machine.mem_write(source, allocation)
    dmm_getter_cases = []
    for function, index, expected in ((0x21438, 0, 42), (0x213F8, 0, 2),
                                      (0x21408, 0, 0x18000000), (0x21420, 0, 0x120000),
                                      (0x21408, 1, 0x19000000), (0x21420, 1, 0x80000)):
        machine.reg_write(arm.UC_ARM_REG_R0, source)
        machine.reg_write(arm.UC_ARM_REG_R1, index)
        machine.reg_write(arm.UC_ARM_REG_SP, stack + 2048)
        machine.reg_write(arm.UC_ARM_REG_LR, sentinel | 1)
        for register, value in zip(saved_registers, preserved):
            machine.reg_write(register, value)
        machine.emu_start(function | 1, sentinel, count=100)
        if (machine.reg_read(arm.UC_ARM_REG_PC) != sentinel or
                machine.reg_read(arm.UC_ARM_REG_R0) != expected or
                machine.reg_read(arm.UC_ARM_REG_SP) != stack + 2048 or
                [machine.reg_read(register) for register in saved_registers] != preserved or
                bytes(machine.mem_read(source, len(allocation))) != allocation):
            raise ValueError("Native DMM allocation-info getter replay diverged")
        dmm_getter_cases.append({"function": hex(function), "extent_index": index, "value": expected})

    obj_segments, _ = _elf_image(root / FIRMWARE_FILES["libObj.so"][0])
    machine = unicorn.Uc(unicorn.UC_ARCH_ARM, unicorn.UC_MODE_THUMB)
    machine.mem_map(0xDEA000, 4096, unicorn.UC_PROT_READ | unicorn.UC_PROT_EXEC)
    machine.mem_write(0xDEA000, _segment_bytes(obj_segments, 0xDEA000, 4096))
    machine.mem_map(source, 4096, unicorn.UC_PROT_READ)
    machine.mem_map(output, 4096, unicorn.UC_PROT_READ | unicorn.UC_PROT_WRITE)
    jpeg_mapping_cases = []
    for mapped_base in (0x2515F000, 0x27100000):
        node, offset, encoded_length = source + 0x100, 0x80000, 76353
        machine.mem_write(source + 0x28, struct.pack("<I", mapped_base))
        machine.reg_write(arm.UC_ARM_REG_R6, source)
        machine.reg_write(arm.UC_ARM_REG_R9, source + 8)
        machine.emu_start(0xDEA823, 0xDEA828, count=10)
        if (machine.reg_read(arm.UC_ARM_REG_PC) != 0xDEA828 or
                machine.reg_read(arm.UC_ARM_REG_R0) != source + 8 or
                machine.reg_read(arm.UC_ARM_REG_R1) != 3 or
                machine.reg_read(arm.UC_ARM_REG_R6) != mapped_base):
            raise ValueError("Native JPEG region-base lookup replay diverged")
        machine.mem_write(node, struct.pack("<5I", 0, 0, 3, offset, encoded_length))
        before = bytes([0xA5]) * 0xC0
        machine.mem_write(output, before)
        machine.reg_write(arm.UC_ARM_REG_R0, node)
        machine.reg_write(arm.UC_ARM_REG_R4, output)
        machine.emu_start(0xDEA82D, 0xDEA83E, count=20)
        expected = bytearray(before)
        struct.pack_into("<2I", expected, 0xB0, mapped_base + offset, encoded_length)
        if (machine.reg_read(arm.UC_ARM_REG_PC) != 0xDEA83E or
                bytes(machine.mem_read(output, 0xC0)) != bytes(expected)):
            raise ValueError("Native JPEG mapped-pointer replay diverged")
        jpeg_mapping_cases.append({"base": mapped_base, "preview": mapped_base + offset,
                                   "encoded_length": encoded_length})

    mpr_segments, _ = _elf_image(root / FIRMWARE_FILES["libmpr.so"][0])
    machine.mem_map(0x459000, 4096, unicorn.UC_PROT_READ | unicorn.UC_PROT_EXEC)
    machine.mem_write(0x459000, _segment_bytes(mpr_segments, 0x459000, 4096))
    jpeg_padding_cases = []
    for end in (0x9C149, 0xA0000, 0x17FF0):
        machine.reg_write(arm.UC_ARM_REG_R7, source)
        machine.reg_write(arm.UC_ARM_REG_R10, end)
        machine.emu_start(0x45961F, 0x45962A, count=10)
        padding = 0x8000 - end % 0x8000
        if (machine.reg_read(arm.UC_ARM_REG_PC) != 0x45962A or
                machine.reg_read(arm.UC_ARM_REG_R6) != padding):
            raise ValueError("Native JPEG writer padding replay diverged")
        jpeg_padding_cases.append({"end": end, "padding": padding, "padded_end": end + padding})

    report.update({
        "verification": "offline-static-and-bounded-unicorn",
        "native_crop_cases": crop_cases,
        "native_capture_stage_cases": capture_cases,
        "native_ccnr_window_cases": ccnr_cases,
        "native_strip_window_cases": strip_cases,
        "native_writer_callback_cases": _replay_writer_callbacks(machine, mpr_segments, source),
        "native_media_selection_cases": _replay_media_selection(machine, mpr_segments, source, output, stack, sentinel),
        "native_jpeg_parameter_cases": jpeg_parameter_cases,
        "native_yc_geometry_cases": yc_cases,
        "native_compressed_input_cases": compressed_input_cases,
        "native_classifier_cases": classifier_cases,
        "native_still_aspect_cases": aspect_cases,
        "native_dmm_getter_cases": dmm_getter_cases,
        "native_jpeg_mapping_cases": jpeg_mapping_cases,
        "native_jpeg_padding_cases": jpeg_padding_cases,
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
