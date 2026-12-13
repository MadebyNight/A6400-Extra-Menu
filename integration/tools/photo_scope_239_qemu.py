"""Offline QEMU-only still capture and private JPEG geometry experiment."""

import argparse
from collections import Counter
import ctypes
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time


ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("photo_scope_239_probe", Path(__file__).with_name(
    "photo_scope_239_probe.py"))
PROBE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PROBE)
BIONZ_COMMIT = "d0c8dd149ac19056814c11117a5ceca3329d9c11"
BREAKPOINTS = (0x638C98EA, 0x638E649A, 0x638C9948, 0x638C994C, 0x638C9986,
               0x636BA2E8, 0x636BA2EC, 0x636B9F30, 0x638C981C,
               0x63C58E2A, 0x636BAE1A, 0x636BA2D0,
               0x63C5DAC2, 0x63C5DB80, 0x63C61758, 0x63C61F34, 0x63C64606,
               0x63C6178A, 0x63C64620, 0x63C613B8, 0x636A90D4,
               0x636BD0C0, 0x63C6B2EC, 0x63C6B406, 0x639FAFF4,
               0x639FAF4A,
               0x636BD0BC, 0x636BD582, 0x63C6B3F4, 0x636BD82A, 0x636B87C2,
               0x636B711A, 0x636B7310)
LIBRARY_BREAKPOINTS = {
    "libObj.so": {0xDECFB4: "make_still_info", 0xDEA504: "make_jpg_info",
                  0xDE9FA4: "make_mpo_info", 0x9A3734: "obj_encode_still",
                  0x9A3BDE: "obj_encode_dispatch", 0xDEA86C: "jpg_info_return"},
    "libmpr.so": {0x539458: "fea_encode_still", 0x539E88: "make_write_still",
                  0x89BE1C: "direct_encode_still", 0x4863A6: "write_jpeg_header"},
}
STRIP_LIBRARY_BREAKPOINTS = {
    0x89BE3A: "region_encode_still", 0x552798: "fea_param_encode_still",
    0x54AE50: "fea_region_encode_still", 0x8A45E0: "set_still_size",
    0x542B5A: "still_size_dispatch", 0x8A52B4: "set_rec_aspect",
    0x8A1FF4: "set_target_still_size", 0x8A6048: "set_still_size_margin",
}
CAPTURE_STAGES = {
    0x638B14CA: "store_cutout",
    0x638C410C: "capture_entry", 0x638C4164: "select_source",
    0x638C420A: "register_main", 0x638C4258: "register_preview",
    0x638C435A: "build_capture", 0x638C4602: "send_capture",
}
WRITER_BREAKPOINTS = {
    0x89BE78: "write_still_simple", 0x89BE9A: "write_still", 0x539518: "fea_write_still",
    0x411518: "writer_write_ok", 0x411520: "writer_write_ng",
    0x411424: "writer_stop_ok", 0x41142C: "writer_stop_ng",
    0x413902: "rec_still_write", 0x413954: "rec_still_capture_id", 0x41396A: "rec_still_category",
    0x414166: "rec_still_stop", 0x413F32: "rec_still_end", 0x8791A4: "monitor_write_still",
}
LIBC_FILE = ("0700_part_image/dev/nflasha7_unpacked/lib/libc-2.11.2.so", 984276,
             "bceb5cfb7769b54bf9c9d178b8a5f4579531c0f60e673cbcae872a8c7a3508fb")
PREVIEW_SIZE = (688, 288)
STOCK_PREVIEW = (1616, 1080)
WIDE_PREVIEW = (1920, 1080)
ENCODER_WIDTHS = [64] + [48] * 123 + [32]
Q12 = 4096
FULL_YC = (6000, 4000, 6000, 4000, 0, 0, 6000, 4000, 0, 0, 6000, 4000)
PREVIEW_FORMATS = (struct.pack("<2I", 3, 3), struct.pack("<2I", 3, 5))
PREVIEW_RESOURCE_UNIT = 0x2FA
RESOURCE_BREAKPOINTS = (0x635DD770, 0x635DD782)
STRIP_BREAKPOINTS = tuple(PROBE.ORIL_FUNCTIONS[name][0] for name in (
    "tanz_ready", "tanz_encode", "strip_transfer", "ccnr_retry", "ccnr_wait_error",
    "ccnr_drain_error", "ccnr_timeout"))


def inspect_still_callback(data):
    if len(data) != 72:
        raise ValueError('Unexpected Cb_WriteStill size')
    error = struct.unpack_from('<I', data)[0]
    count = struct.unpack_from('<I', data, 68)[0]
    if count > 2:
        raise ValueError('Unexpected Cb_WriteStill entry count')
    entries = []
    for index in range(count):
        status, capture, group, category, group_id, content_id, full, path = struct.unpack_from(
            '<6IB3xI', data, 4 + index * 32)
        entries.append({'status': status, 'capture_id': capture, 'group_type': group, 'category': category,
                        'group_id': group_id, 'content_id': content_id, 'full': full, 'path_present': bool(path)})
    return {'status': error, 'entries': entries, 'commit_verified': False}


def audit_still_write(rows, raw_path, jpegs):
    labels = ('write_still', 'fea_write_still', 'rec_still_write', 'rec_still_capture_id',
              'rec_still_category', 'rec_still_stop', 'monitor_write_still')
    events = [row for row in rows if row.get('label') in labels]
    if tuple(row['label'] for row in events) != labels:
        raise ValueError('Missing, repeated or out-of-order still writer events')
    if any(row.get('callback_status') != 0 for row in rows if 'callback_status' in row):
        raise ValueError('Still writer reported an error')
    if events[2].get('callback_status') != 0 or events[5].get('callback_status') != 0:
        raise ValueError('Missing still writer status')
    result = events[-1].get('write_result', {})
    decoded = inspect_still_callback(bytes.fromhex(events[-1].get('write_result_bytes', '')))
    if (any(result.get(key) != value for key, value in decoded.items()) or decoded['status'] or
            len(decoded['entries']) != 1):
        raise ValueError('Unexpected still writer response')
    entry = decoded['entries'][0]
    if (entry['status'] or entry['full'] or not entry['path_present'] or
            entry['capture_id'] != events[3].get('written_info') or entry['category'] != events[4].get('written_info')):
        raise ValueError('Still capture identity or status mismatch')
    if (not re.fullmatch(r'DCIM/\d{3}MSDCF/DSC\d{5}\.ARW', raw_path) or
            result.get('reported_path') != 'ms:/' + raw_path or set(jpegs) != {raw_path[:-4] + '.JPG'}):
        raise ValueError('Writer did not identify the exported synthetic pair')
    return {'reported_path': result['reported_path'], 'capture_id': entry['capture_id'],
            'exported_pair_matches': True, 'commit_verified': False}


def audit_capture_lifecycle(shot, native_wide):
    rows = shot['observations']
    stages = [row for row in rows if row.get('label') in CAPTURE_STAGES.values() and row['label'] != 'store_cutout']
    if [row['label'] for row in stages] != ['capture_entry', 'select_source', 'register_main', 'register_preview',
                                            'build_capture', 'send_capture']:
        raise ValueError('Unexpected capture construction sequence')
    height, top, preview = (3376, 312, WIDE_PREVIEW) if native_wide else (4000, 0, STOCK_PREVIEW)
    window = [6000, height, 0, top, 0, 0, 0, 0]
    message = bytes.fromhex(stages[-1]['capture_message'])
    if (stages[0]['registers'][2] != 0x280000 or stages[1]['registers'][0] != 0x2C0000 or
            stages[2]['registration'] != [6000, 4000, 6000, 4000, 0, 0] or
            stages[3]['registration'] != [*preview, *preview, 0, 0] or stages[4]['source_window'] != window or
            stages[4]['main_descriptor'] != [6000, 4000, 6000, height, 0, 0] or len(message) != 32 or
            struct.unpack_from('<2I', message) != (0x02042000, 32) or struct.unpack_from('<I', message, 20)[0] != 0xE0B00):
        raise ValueError('Unexpected stock capture geometry or envelope')
    requests = [index for index, row in enumerate(rows) if 'ccnr_link_record_0' in row]
    receivers = [index for index, row in enumerate(rows) if 'api_object' in row]
    completed = [index for index, row in enumerate(rows) if 'ccnr_complete' in row]
    writer = audit_still_write(rows, shot['raw']['path'], shot['jpegs'])
    write_start = next(index for index, row in enumerate(rows) if row.get('label') == 'write_still')
    if (not requests or len(receivers) != 1 or len(completed) != 1 or rows[completed[0]]['ccnr_complete'] != 0 or
            not rows.index(stages[-1]) < receivers[0] < requests[0] <= requests[-1] < completed[0] < write_start):
        raise ValueError('Unexpected CCNR or writer order')
    for index in receivers + requests:
        offset, key = (0x78, 'api_object') if index in receivers else (0, 'ccnr_link_record_0')
        record = bytes.fromhex(rows[index][key])
        if (struct.unpack_from('<5I', record, offset + 12) != (height * Q12, 6000, height, *preview) or
                struct.unpack_from('<I', record, offset + 44)[0] != top * Q12):
            raise ValueError('CCNR window did not match the stock capture')
    return {'source_window': window, 'request_count': len(requests), 'writer': writer,
            'scaler': check_native_scaler(rows, native_wide, False), 'clean_strips_verified': False}


def inspect_dmm_message(data):
    if len(data) != 0x78:
        raise ValueError("DMM message must contain the verified 120-byte packet")
    code = struct.unpack_from("<H", data, 4)[0]
    reply = bool(code & 0x8000)
    operation = code & 0x7FFF
    service = struct.unpack_from("<H", data, 0xA if reply else 0x18)[0]
    if service != 0x55:
        raise ValueError("Packet is not the verified DMM service")
    handle = None
    if reply and operation == 1:
        handle = struct.unpack_from("<H", data, 8)[0]
    elif not reply and operation == 4:
        handle = struct.unpack_from("<H", data, 6)[0]
    return {"operation": operation, "reply": reply, "handle": handle,
            "status": struct.unpack_from("<h", data, 6)[0] if reply else None,
            "raw": data.hex()}


def inspect_preview_resource(data):
    if len(data) != 0x70:
        raise ValueError("Native DMM allocation info must contain 112 bytes")
    operation, status, handle, service, count, unit, address, capacity = struct.unpack_from(
        "<HhHH4I", data)
    if (operation, status, service, unit) != (0x8001, 0, 0x55, PREVIEW_RESOURCE_UNIT) or handle == 0xFFFF:
        raise ValueError("Native preview resource allocation did not return the requested unit")
    if count != 1 or address & 31 or not 0x04000000 <= address < address + capacity <= 0x40000000:
        raise ValueError("Native preview resource has an unsupported physical extent")
    if capacity < 0x40000 + PREVIEW_SIZE[0] * PREVIEW_SIZE[1] * 2:
        raise ValueError("Native preview resource cannot hold separate YC and encoder output")
    return {"handle": handle, "unit": unit, "address": address, "capacity": capacity,
            "released": False}


def inspect_preview_mapping(info, region, length):
    if len(info) != 0xC0 or len(region) != 8 or not 0xA6 < length < 0x40000:
        raise ValueError("Private JPEG mapping input is outside the verified layout")
    base, capacity = struct.unpack("<2I", region)
    preview, encoded = struct.unpack_from("<2I", info, 0xB0)
    if (not base or (base | capacity | preview) & 4095 or not 0 < capacity <= 0x400000 or
            not base <= preview < preview + encoded <= base + capacity < 0x60000000):
        raise ValueError("Private JPEG preview is outside its mapped region")
    # DCFStillWriter always advances to the next 32 KiB boundary, including an aligned input.
    padded_end = ((preview - base + length) // 0x8000 + 1) * 0x8000
    required = padded_end - (preview - base)
    if padded_end > capacity:
        raise ValueError("Private JPEG preview and writer padding exceed the owning mapped region")
    for offset in range(0, 0xB0, 0x10):
        address, size = struct.unpack_from("<2I", info, offset)
        if address and size and address < preview + required and preview < address + size:
            raise ValueError("Private JPEG preview padding overlaps another file segment")
    return {"base": base, "capacity": capacity, "preview_offset": preview - base,
            "private_mapping_bytes": required}


def inspect_user_resource(data):
    if len(data) != 24:
        raise ValueError("User DMM reply must contain its header and one complete extent")
    operation, status, handle, reply_id, count, flags, unit, address, capacity = struct.unpack(
        "<HhHHHHIII", data)
    if operation != 0x8001 or status != 0 or handle == 0xFFFF or count != 1 or unit != PREVIEW_RESOURCE_UNIT:
        raise ValueError("User DMM allocation did not return the requested single resource")
    if (address & 31 or not 0x04000000 <= address < address + capacity <= 0x40000000 or
            capacity < 0x40000 + PREVIEW_SIZE[0] * PREVIEW_SIZE[1] * 2):
        raise ValueError("User DMM allocation has an unsupported physical extent")
    return {"handle": handle, "reply_id": reply_id, "flags": flags, "unit": unit,
            "address": address, "capacity": capacity}


def summarize_codec_log(path):
    summary = {"diagnostic_only": True, "tanz_passes": [], "unattributed_events": 0}
    active = {}
    device = None
    with path.open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            match = re.match(r"cxd90014-sa(\d+):", line)
            if match:
                device = int(match[1])
            if "cxd90014-sa: tanz_ready pa=" in line:
                entry = {"device": device, "strip_count": 0, "strip_width_sum_pixels": 0,
                         "unclassified_strips": 0, "sorts": [], "widths": []}
                ready = re.search(r" w=1 h=(\d+) pitch=32 src_yc=0xff040000 ", line)
                if ready:
                    entry["ready_height"] = int(ready[1])
                summary["tanz_passes"].append(entry)
                active[device] = entry
            elif "cxd90014-sa: jpeg_encode op=0x1900 " in line:
                match = re.search(r" w=(\d+) h=(\d+) pitch=(\d+) src_yc=(0x[0-9a-fA-F]+)", line)
                if device is None or device not in active or not match:
                    summary["unattributed_events"] += 1
                    continue
                entry = active[device]
                width, height, pitch = map(int, match.groups()[:3])
                entry["strip_count"] += 1
                # Only sum the observed SRAM MCU-column layout of the fixed QEMU model.
                if (int(match[4], 16) >= 0xF0000000 and width * 16 == pitch and
                        entry.setdefault("height", height) == height):
                    entry["strip_width_sum_pixels"] += pitch
                    entry["widths"].append(pitch)
                else:
                    entry["unclassified_strips"] += 1
            elif "cxd90014-sa: tanz_sort pa=" in line:
                if device is None or device not in active:
                    summary["unattributed_events"] += 1
                    continue
                entry = active[device]
                count = re.search(r" d00=(0x[0-9a-fA-F]+)\b", line)
                if count:
                    entry["sort_count"] = int(count[1], 16)
                entry["sorts"].append({"strip_width_sum_pixels": (
                    None if entry["unclassified_strips"] else entry["strip_width_sum_pixels"]),
                    "strip_count": entry["strip_count"]})
    return summary


def guest_uptime(text):
    samples = re.findall(r"^\s*(\d+\.\d+)\s+\d+\.\d+\s*$", text, re.MULTILINE)
    if not samples:
        raise ValueError("QEMU shell reply did not contain a complete uptime sample")
    return float(samples[-1])


def wait_guest_clock(read_uptime, seconds, *, clock=time.monotonic, pause=time.sleep):
    """Bound both stalled emulation and slow but progressing guest time."""
    current = start = read_uptime()
    started = progressed = clock()
    total = max(300, seconds * 30)
    while current < start + seconds:
        pause(0.5)
        observed = read_uptime()
        now = clock()
        if observed > current:
            progressed = now
        elif now - progressed >= 120:
            raise TimeoutError('Guest clock stopped for 120 wall seconds')
        if now - started >= total:
            raise TimeoutError(f'Guest clock progressed only {observed - start:.2f}s in {total}s')
        current = observed


def hold_guest_shutter(qmp, wait_guest):
    def event(key, down):
        qmp.command("input-send-event", events=[{
            "type": "key", "data": {"key": {"type": "qcode", "data": key}, "down": down}}])

    try:
        event("s", True)
        wait_guest(1.5)
        event("spc", True)
        wait_guest(1.5)
    finally:
        event("spc", False)
        event("s", False)


def library_base(maps_text, name):
    candidates = set()
    for line in maps_text.splitlines():
        fields = line.split()
        if len(fields) >= 6 and fields[-1].endswith("/" + name) and "x" in fields[1]:
            candidates.add(int(fields[0].split("-")[0], 16) - int(fields[2], 16))
    if len(candidates) != 1:
        raise ValueError(f"Ambiguous QEMU mapping for {name}")
    return candidates.pop()


def library_locations(maps_text, firmware_root, trace_strips=False, trace_capture_lifecycle=False):
    locations = {}
    for name, offsets in LIBRARY_BREAKPOINTS.items():
        if trace_strips and name == "libmpr.so":
            offsets = offsets | STRIP_LIBRARY_BREAKPOINTS
        if trace_capture_lifecycle and name == "libmpr.so":
            offsets = offsets | WRITER_BREAKPOINTS
        base = library_base(maps_text, name)
        data = (firmware_root / PROBE.FIRMWARE_FILES[name][0]).read_bytes()
        for offset, label in offsets.items():
            signature = data[offset:offset + 8]
            if len(signature) != 8:
                raise ValueError(f"QEMU library signature outside {name}")
            locations[base + offset] = {"label": label, "signature": signature.hex()}
    return locations


def preview_allocator(maps_text, firmware_root):
    from elftools.elf.elffile import ELFFile

    relative, size, digest = LIBC_FILE
    path = firmware_root / relative
    data = path.read_bytes()
    if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("QEMU preview allocator libc identity mismatch")
    with path.open("rb") as stream:
        elf = ELFFile(stream)
        symbols = {symbol.name: symbol["st_value"]
                   for symbol in elf.get_section_by_name(".dynsym").iter_symbols()
                   if symbol.name == "mmap"}
    if symbols != {"mmap": 0x9DE70}:
        raise ValueError("QEMU preview allocator is not the verified ARM mmap function")
    base = library_base(maps_text, path.name)
    return {"address": base + symbols["mmap"],
            "signature": data[symbols["mmap"]:symbols["mmap"] + 16].hex(), "libc_sha256": digest}


def user_resource_functions(maps_text, firmware_root):
    relative, size, digest = PROBE.FIRMWARE_FILES["libmprctrl.so"]
    data = (firmware_root / relative).read_bytes()
    if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("User DMM library identity mismatch")
    base = library_base(maps_text, "libmprctrl.so")
    names = {"allocate": "_ZN9DmmAccess18DmmAllocateAndOpenEj",
             "close_free": "_ZN9DmmAccess15DmmCloseAndFreeEt", "free_reply": "_ZN9DmmAccess7BufFreeEPh"}
    return {label: {"address": base + (PROBE.USER_DMM_EXPORTS[name] & ~1),
                    "callable_address": base + PROBE.USER_DMM_EXPORTS[name],
                    "signature": data[PROBE.USER_DMM_EXPORTS[name] & ~1:
                                      (PROBE.USER_DMM_EXPORTS[name] & ~1) + 16].hex()}
            for label, name in names.items()}


def prepare_plan(library, descriptor, parameters, height_alignment=8):
    alignment = (ctypes.c_uint32 * 4)(1, height_alignment, 1, 1)
    yc = ctypes.create_string_buffer(descriptor, 12)
    encode = ctypes.create_string_buffer(parameters, 36)
    output = ctypes.create_string_buffer(64)
    if library.photo_scope_239_prepare_jpeg(yc, encode, alignment, output) != 1:
        raise ValueError("Captured MainYC parameters are outside the implemented contract")
    return output.raw


def prepare_yc_plan(library, geometry, height_alignment=8):
    if len(geometry) != 24:
        raise ValueError("YC geometry must contain twelve u16 fields")
    alignment = (ctypes.c_uint32 * 4)(1, height_alignment, 1, 1)
    source = ctypes.create_string_buffer(geometry, 24)
    output = ctypes.create_string_buffer(40)
    if library.photo_scope_239_prepare_yc_geometry(source, alignment, output) != 1:
        raise ValueError("Captured private YC geometry is outside the implemented contract")
    return output.raw


def native_ccnr_window(record, descriptor, native_wide, height_only=False):
    stock_height = 3376 if native_wide else 4000
    stock_top = (4000 - stock_height) // 2
    stock_preview = WIDE_PREVIEW if native_wide else STOCK_PREVIEW
    if (len(record) != 0xAC or struct.unpack_from("<5I", record, 0xC) != (
            stock_height * Q12, 6000, stock_height, *stock_preview) or
            struct.unpack_from("<I", record, 0x2C)[0] != stock_top * Q12):
        raise ValueError("Unknown CCNR primary window, size or preview")
    width, height, target_width, target_height, left, top = struct.unpack("<6H", descriptor)
    if (width, height, target_width, target_height, left, stock_top + top) != (
            6000, stock_height, 6000, 2512, 0, 744):
        raise ValueError("Crop does not describe the centered full-width L window")
    candidate = bytearray(record)
    struct.pack_into("<I", candidate, 0x14, target_height)
    if not height_only:
        struct.pack_into("<I", candidate, 0xC, target_height * Q12)
        struct.pack_into("<I", candidate, 0x2C, (stock_top + top) * Q12)
    return bytes(candidate)


def check_native_scaler(rows, native_wide, crop, height_only=False):
    samples = [row["ccnr_scaler_q12"] for row in rows if "ccnr_scaler_q12" in row]
    sources = [row["ccnr_yc_geometry"] for row in rows if "ccnr_yc_geometry" in row]
    if not samples or len(samples) != len(sources) or any(tuple(source) != FULL_YC for source in sources):
        raise ValueError("Missing or inconsistent full YC and scaler observations")
    stock_top = 312 if native_wide else 0
    stock_preview = (12800, 12803, 4781) if native_wide else (15207, 15170, 5737)
    expected_main = (Q12, Q12, (744 if crop else stock_top) * Q12)
    if height_only:
        if not native_wide or not crop:
            raise ValueError("Height-only control is calibrated for L 16:9 only")
        expected_main = (Q12, 5504, 1279680)
    expected_preview = (stock_preview[0], 9526, 3251) if crop else stock_preview
    for sample in samples:
        if len(sample) != 6 or (sample[0], sample[1], sample[4]) != expected_main:
            raise ValueError("Unexpected CCNR main scale or origin")
        if (sample[2], sample[3], sample[5]) != expected_preview:
            raise ValueError("Unexpected CCNR preview scale or origin")
    return {"centered_unit_scale": not height_only, "samples_q12": samples,
            "preview_scaler_matches_stock": expected_preview == stock_preview,
            "raw_preview_field_of_view_verified": False,
            "full_yc_unchanged": True, "sensor_pixels_verified": False}


def native_preview_source(rows, geometry, native_wide):
    width, height = WIDE_PREVIEW if native_wide else STOCK_PREVIEW
    expected = (width, height, width, height, 0, 0, width, height, 0, 0, width, height)
    if tuple(geometry) != expected:
        raise ValueError("Unexpected private preview source geometry")
    stages = [row["ccnr_resize"] for row in rows if "ccnr_resize" in row]
    if not any(stage["stage"] == "main" for stage in stages):
        raise ValueError("No CCNR main resize was observed")
    extent = None
    for stage in stages:
        if stage["stage"] == "main":
            if (stage["input"][1] != 4000 or stage["output"][1] != 2512 or
                    stage["scale_phase_q12"][1::2] != [Q12, 744 * Q12] or
                    stage["dimensions"] != [6000, 2512, 6000, 2512]):
                raise ValueError("CCNR main resize does not cover the native window")
        else:
            if (stage["stage"] != "preview" or stage["input"][1] != 2512 or
                    stage["dimensions"] != [6000, 2512, width, height] or
                    stage["scale_phase_q12"][1::2] != [9526, 3251] or
                    stage["output"][:2] != [width, height]):
                raise ValueError("CCNR preview was not derived from the cropped main image")
            if extent is not None and extent != stage["output_extent"]:
                raise ValueError("CCNR preview output changed during the capture")
            extent = stage["output_extent"]
    if not extent or not extent[0] or extent[1] != WIDE_PREVIEW[0] * WIDE_PREVIEW[1] * 2:
        raise ValueError("No matching CCNR preview output extent")
    return extent


def preview_strip_coverage(rows, native_wide):
    width, height = WIDE_PREVIEW if native_wide else STOCK_PREVIEW
    passes = []
    for row in rows:
        if "ccnr_scaler_q12" in row:
            passes.append(set())
        request = row.get("ccnr_resize")
        if not request or request["stage"] != "preview":
            continue
        left, top, columns, lines = request["output"][6:10]
        if not passes or top or lines != height or not 0 <= left < left + columns <= width:
            raise ValueError("Invalid preview strip or missing CCNR request")
        passes[-1].update(range(left, left + columns))
    counts = [len(covered) for covered in passes]
    return {"width": width, "columns_per_pass": counts,
            "last_pass_complete": bool(counts) and counts[-1] == width}


def audit_strip_chain(rows, native_wide, crop):
    height = 2512 if crop else (3376 if native_wide else 4000)
    coverage = preview_strip_coverage(rows, native_wide)
    preview_width = coverage["width"]
    passes = []
    attempt = None
    complete = None
    for index, row in enumerate(rows):
        if "ccnr_scaler_q12" in row:
            if attempt is not None or complete is not None or (passes and not passes[-1]["retry_flag"]):
                raise ValueError("Unexpected CCNR pass boundary")
            attempt = {"encoder_strips": 0, "encoder_columns": 0, "height": height, "ready": False,
                       "main_columns": 0, "preview_columns": 0, "wait_errors": [], "timeouts": []}
            pending_preview = pending_transfer = None
            passes.append(attempt)
        if "ccnr_complete" in row:
            if attempt is not None or not passes or complete is not None or passes[-1]["retry_flag"]:
                raise ValueError("Unfinished or duplicate CCNR completion")
            complete = index
            if row["ccnr_complete"] != 0:
                raise ValueError("CCNR did not complete successfully")
        if not any(key in row for key in ("ccnr_resize", "strip_transfer", "tanz_input", "ccnr_wait_error",
                                          "ccnr_timeout", "ccnr_end")):
            continue
        transfer = row.get("strip_transfer")
        if attempt is None:
            if transfer and transfer["modes"] == [0, 0] and transfer["input"][2:4] == [16, 32]:
                continue
            raise ValueError("Strip outside a CCNR pass")
        resize = row.get("ccnr_resize")
        if resize and resize["stage"] not in ("main", "preview"):
            raise ValueError("Unknown CCNR resize stage")
        if resize and resize["stage"] == "main":
            left, top, columns, lines = resize["input"][6:10]
            if (top or lines != 4000 or not 0 <= left < left + columns <= 6000 or columns > 240 or
                    resize["input"][:6] != [6000, 4000, 0, 0, 6000, 4000] or
                    resize["output"] != [240, height, 0, 0, 240, height, 0, 0, columns, height]):
                raise ValueError("Unexpected main resize strip")
            if left <= attempt["main_columns"]:
                attempt["main_columns"] = max(attempt["main_columns"], left + columns)
        if resize and resize["stage"] == "preview":
            left, _, columns, _ = resize["output"][6:10]
            width = resize["input"][0]
            if (not attempt["ready"] or pending_preview is not None or pending_transfer is not None or
                    left != attempt["preview_columns"] or
                    resize["output"][:6] != [preview_width, 1080, 0, 0, preview_width, 1080] or
                    resize["input"] != [width, height, 0, 0, width, height, 0, 0, width, height]):
                raise ValueError("Unexpected preview source or discontinuous preview strips")
            pending_preview = width
            attempt["preview_columns"] += columns
        if transfer:
            source, output = transfer["input"], transfer["output"]
            ports = [source[1], output[1]]
            width = output[10]
            canvas, left = {32: (40, 8), 48: (64, 8), 64: (72, 0)}.get(width, (None, None))
            if (canvas is None or pending_transfer is not None or transfer["modes"] != [2, 2] or
                    ports not in ([1, 2], [3, 4]) or attempt.setdefault("ports", ports) != ports or
                    (attempt["ready"] and pending_preview != canvas) or
                    source != [0, ports[0], canvas, height, 0, 0, canvas, height, left, 0, width, height] or
                    output != [0, ports[1], width, height, 0, 0, width, height, 0, 0, width, height]):
                raise ValueError("Unexpected transfer mode, port or window")
            pending_transfer = width
        if "tanz_input" in row:
            request = row["tanz_input"]
            ready = request["stage"] == "ready"
            strip = attempt["encoder_strips"]
            if (request["stage"] not in ("ready", "encode") or ready == attempt["ready"] or
                    strip >= len(ENCODER_WIDTHS) or pending_transfer != (32 if ready else ENCODER_WIDTHS[strip]) or
                    request["format"] != [3, attempt["ports"][1]] or
                    request["frame"] != [6000, height]):
                raise ValueError("Unexpected JPEG input stage, format or frame")
            width = pending_transfer
            pending_preview = pending_transfer = None
            window = [16, 0, 16, height] if ready else [0, 0, width, height]
            if request["geometry"] != [0x30000000, width, height, 0, 0, width, height, *window]:
                raise ValueError("Unexpected compressed JPEG input geometry")
            if ready:
                attempt["ready"] = True
            else:
                attempt["encoder_columns"] += width
                attempt["encoder_strips"] += 1
        if "ccnr_wait_error" in row:
            attempt["wait_errors"].append(row["ccnr_wait_error"])
        if "ccnr_timeout" in row:
            attempt["timeouts"].append(row["ccnr_timeout"]["caller"])
        if "ccnr_end" in row:
            end = row["ccnr_end"]
            if (not attempt["encoder_strips"] or pending_preview is not None or pending_transfer is not None or
                    end["retry_flag"] not in (0, 1) or end["remaining"] <= 0 or
                    end["remaining"] != (5 if len(passes) == 1 else passes[-2]["remaining"] - 1)):
                raise ValueError("Incomplete transfer or invalid CCNR retry state")
            attempt["retry_flag"] = end["retry_flag"]
            attempt["remaining"] = end["remaining"]
            attempt["full_width"] = (attempt["encoder_columns"] == 6000 and attempt["main_columns"] == 6000 and
                                     attempt["preview_columns"] == preview_width)
            attempt = None
    if complete is None or [item["preview_columns"] for item in passes] != coverage["columns_per_pass"]:
        raise ValueError("Missing CCNR completion or mismatched preview coverage")
    return {"passes": passes, "last_pass_complete": passes[-1]["full_width"],
            "clean_single_pass": len(passes) == 1 and passes[0]["full_width"] and
            not passes[0]["wait_errors"] and not passes[0]["timeouts"],
            "user_calls_before_completion": [row["label"] for row in rows[:complete] if "label" in row],
            "user_calls_after_completion": [row["label"] for row in rows[complete + 1:] if "label" in row],
            "pixel_coverage_verified": False}


def check_codec_strips(chains, codec):
    attempts = [attempt for chain in chains for attempt in chain["passes"]]
    if codec["unattributed_events"] or len(attempts) != len(codec["tanz_passes"]):
        raise ValueError("Codec log does not match CCNR pass count")
    for entry, attempt in zip(codec["tanz_passes"], attempts):
        expected = {"strip_count": attempt["encoder_strips"], "strip_width_sum_pixels": attempt["encoder_columns"]}
        if (entry["unclassified_strips"] or entry.get("height") != attempt["height"] or
                entry.get("ready_height") != attempt["height"] or
                entry.get("widths") != ENCODER_WIDTHS[:attempt["encoder_strips"]] or
                entry.get("sort_count") != (None if attempt["retry_flag"] else attempt["encoder_strips"]) or
                any(entry[key] != value for key, value in expected.items()) or
                entry["sorts"] != ([] if attempt["retry_flag"] else [expected])):
            raise ValueError("Codec log differs from JPEG driver strip sequence")


def inspect_jpeg(path):
    from PIL import Image, ImageChops, ImageStat

    with Image.open(path) as image:
        image.load()
        exif = image.getexif()
        subifd = exif.get_ifd(0x8769) if 0x8769 in exif else {}
        result = {"width": image.width, "height": image.height, "format": image.format,
                  "exif_size": [subifd.get(0xA002), subifd.get(0xA003)],
                  "frames": getattr(image, "n_frames", 1)}
        thumbnail = exif.get_ifd(-1)
        result["thumbnail_size"] = None
        if 0x0201 in thumbnail and 0x0202 in thumbnail:
            tiff = image.info["exif"][6:]
            offset, length = thumbnail[0x0201], thumbnail[0x0202]
            if offset < 8 or length <= 0 or offset + length > len(tiff):
                raise ValueError("JPEG EXIF thumbnail lies outside its TIFF payload")
            with Image.open(io.BytesIO(tiff[offset:offset + length])) as preview:
                preview.load()
                result["thumbnail_size"] = list(preview.size)
        main = image.convert("RGB")
        frames = []
        result["preview_rgb_mae"] = []
        for index in range(result["frames"]):
            image.seek(index)
            image.load()
            frames.append(list(image.size))
            if index:
                reference = main.resize(image.size, Image.Resampling.BOX)
                difference = ImageChops.difference(reference, image.convert("RGB"))
                result["preview_rgb_mae"].append(ImageStat.Stat(difference).mean)
        result["frame_sizes"] = frames
    result["bytes"] = path.stat().st_size
    result["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def inspect_preview_ecs(data):
    if len(data) <= 0xA6 or len(data) >= 0x40000:
        raise ValueError("Private preview output is outside the tested encoder capacity")
    if any(data[:0xA4]) or data[-2:] != b"\xff\xd9":
        raise ValueError("Private preview is not the stock reserved-header/ECS contract")
    return {"header_reserved_bytes": 0xA4, "ecs_bytes": len(data) - 0xA4,
            "standalone_jpeg": False}


def raw_metadata(data, sub_offset):
    from PIL import TiffImagePlugin

    if not 8 <= sub_offset < len(data) - 2:
        raise ValueError("Invalid RAW SubIFD offset")
    stream = io.BytesIO(data)
    stream.seek(sub_offset)
    sub = TiffImagePlugin.ImageFileDirectory_v2(data[:8])
    sub.load(stream)
    return {"crop_origin": list(sub[0x74C7]), "crop_size": list(sub[0x74C8]),
            "bits_per_sample": list(sub[0x102]), "white_level": sub[0xC61D]}


def inspect_raw_pair(root, raw, jpegs, baseline=None):
    from PIL import Image

    path = Path(raw["path"])
    if set(jpegs) != {path.with_suffix(".JPG").as_posix()}:
        raise ValueError("Expected exactly one matching JPEG and RAW pair")
    data = (root / path).read_bytes()
    exif = Image.Exif()
    exif.load(data)
    raw.update(raw_metadata(data, exif[0x14A]))
    if baseline is not None and any(raw[key] != baseline.get(key) for key in ("crop_origin", "crop_size")):
        raise ValueError("RAW crop metadata differs from the stock capture")
    thumbnail = exif.get_ifd(-1)
    for name, offset, length in (("raw_strip", raw["strip_offset"], raw["strip_bytes"]),
                                 ("raw_preview", exif[0x201], exif[0x202]),
                                 ("raw_thumbnail", thumbnail[0x201], thumbnail[0x202])):
        if not (8 <= offset < offset + length <= len(data)):
            raise ValueError(f"Invalid {name} extent")
        key = name + "_sha256"
        raw[key] = hashlib.sha256(data[offset:offset + length]).hexdigest()
        if baseline is not None and raw[key] != baseline.get(key):
            raise ValueError(f"Synthetic {name} differs from the stock capture")
        if name == "raw_thumbnail":
            with Image.open(io.BytesIO(data[offset:offset + length]), formats=("JPEG",)) as image:
                image.load()
                raw["thumbnail_size"] = list(image.size)
                if image.size != (160, 120):
                    raise ValueError("Unexpected RAW thumbnail size")
    raw["synthetic_payloads_match_stock"] = True if baseline is not None else None


def check_prior_media(before, exported):
    for path in before.rglob("*"):
        if path.is_file() and path.suffix.upper() in (".ARW", ".JPG"):
            saved = exported / path.relative_to(before)
            if not saved.is_file() or saved.read_bytes() != path.read_bytes():
                raise ValueError(f"Earlier capture changed on the virtual card: {path.name}")


def capture_checks(jpegs, raw, observations, crop, crop_preview=False, synthetic_preview=False,
                   native_wide=False):
    checks = {"main_size_matches_plan": None, "exif_matches_main": None,
              "preview_frame_sizes": [], "raw_dimensions_unchanged": None,
              "raw_preview_size": raw.get("preview_size") if raw else None,
              "preview_size_matches_plan": None, "raw_preview_size_unchanged": None,
              "synthetic_preview_matches_main": None, "synthetic_preview_rgb_mae": [],
              "pixel_crop_verified": False, "raw_samples_verified": False,
              "preview_pixels_verified": False}
    if not jpegs:
        raise ValueError("QEMU did not write a JPEG")
    stock_preview = list(WIDE_PREVIEW if native_wide else STOCK_PREVIEW)
    stock_size = [6000, 3376 if native_wide else 4000]
    if not crop and any(image["frame_sizes"] != [stock_size, stock_preview] or
                        image["exif_size"] != stock_size for image in jpegs.values()):
        raise ValueError("Stock JPEG, EXIF or preview differs from the selected aspect")
    if crop:
        if any(row["candidate_ccnr_crop"][:2] != stock_size for row in observations
               if "candidate_ccnr_crop" in row):
            raise ValueError("CCNR input differs from the selected aspect")
        plans = [row["candidate_ccnr_crop"][2:4] for row in observations
                 if "candidate_ccnr_crop" in row]
        plans += [row["candidate_size_pairs"][:2] for row in observations
                  if "candidate_size_pairs" in row]
        if not plans or any(plan != [6000, 2512] for plan in plans):
            raise ValueError("Captured shot did not reach a verified JPEG crop path")
        expected = plans[-1]
        checks["main_size_matches_plan"] = all(
            [image["width"], image["height"]] == expected for image in jpegs.values())
        checks["exif_matches_main"] = all(
            image["exif_size"] == [image["width"], image["height"]] for image in jpegs.values())
        if not checks["main_size_matches_plan"] or not checks["exif_matches_main"]:
            raise ValueError("Decoded JPEG or EXIF dimensions differ from the crop plan")
    checks["preview_frame_sizes"] = [size for image in jpegs.values()
                                       for size in image["frame_sizes"][1:]]
    preview_plans = [row["jpeg_private_preview"]["candidate_size"] for row in observations
                     if "jpeg_private_preview" in row]
    if crop_preview and not preview_plans:
        raise ValueError("Requested private JPEG preview was not staged")
    if not preview_plans and any(image["frame_sizes"][1:] != [stock_preview] for image in jpegs.values()):
        raise ValueError("Unmodified JPEG preview differs from the selected aspect")
    if preview_plans:
        checks["preview_size_matches_plan"] = all(
            image["frame_sizes"][1:] == [preview_plans[-1]] for image in jpegs.values())
        if not checks["preview_size_matches_plan"]:
            raise ValueError("Decoded JPEG preview dimensions differ from the private preview plan")
    if synthetic_preview:
        checks["synthetic_preview_rgb_mae"] = [metric for image in jpegs.values()
                                                for metric in image.get("preview_rgb_mae", [])]
        checks["synthetic_preview_matches_main"] = all(
            len(image.get("preview_rgb_mae", [])) == len(image["frame_sizes"]) - 1 > 0 and
            all(len(metric) == 3 and all(0 <= channel <= 8 for channel in metric)
                for metric in image["preview_rgb_mae"]) for image in jpegs.values())
        if not checks["synthetic_preview_matches_main"]:
            raise ValueError("Decoded synthetic JPEG preview does not match the main image pattern")
    if raw:
        checks["raw_dimensions_unchanged"] = (raw["width"], raw["height"]) == (6048, 4024)
        if not checks["raw_dimensions_unchanged"]:
            raise ValueError("QEMU RAW sample dimensions changed")
        checks["raw_preview_size_unchanged"] = raw.get("preview_size") == stock_preview
        if not checks["raw_preview_size_unchanged"]:
            raise ValueError("QEMU RAW preview dimensions changed")
        if "crop_size" in raw and (raw["crop_size"] != stock_size or
                                   raw.get("crop_origin") != [12, 324 if native_wide else 12]):
            raise ValueError("RAW crop metadata differs from the selected aspect")
    return checks


class GeometryObserver:
    def __init__(self, remote, library, crop, out_dir, library_breakpoints, crop_preview=False,
                 physical_read=None, physical_mapping=None, allocator=None, trace_resources=False,
                 native_preview_memory=False, user_allocator=None, user_preview_memory=False,
                 user_resource=None, native_wide=False, native_window=False, height_only=False,
                 trace_strips=False, trace_capture_lifecycle=False):
        self.remote = remote
        self.library = library
        self.crop = crop
        self.crop_preview = crop_preview
        self.native_wide = native_wide
        self.native_window = native_window
        self.height_only = height_only
        self.out_dir = out_dir
        self.library_breakpoints = library_breakpoints
        self.breakpoints = BREAKPOINTS + (RESOURCE_BREAKPOINTS if trace_resources else ())
        if trace_strips:
            self.breakpoints += STRIP_BREAKPOINTS
        if trace_capture_lifecycle:
            self.breakpoints += tuple(CAPTURE_STAGES)
        self.trace_resources = trace_resources
        self.dmm_calls = []
        self.pending_dmm = {}
        self.unmatched_dmm_returns = 0
        self.native_preview_memory = native_preview_memory
        self.preview_resource = user_resource
        self.user_allocator = user_allocator
        self.user_preview_memory = user_preview_memory
        self.user_resource = user_resource
        self.user_resource_transferred = user_resource is not None
        self.pending_user_resource = None
        self.pending_resource = None
        self.rows = []
        self.errors = []
        self.pending = None
        self.ccnr_crop = None
        self.preview_resize = None
        self.preview_source_format = None
        self.preview_call = None
        self.preview_encoded = None
        self.preview_error = None
        self.preview_initial_object = None
        self.preview_bytes = None
        self.physical_read = physical_read
        self.physical_mapping = physical_mapping
        self.allocator = allocator
        self.preview_storage = None
        self.preview_staged = False
        self.pending_allocation = None
        self.jpg_inputs = {}
        self.preview_regions = {}
        self.stop_requested = threading.Event()
        self.finished = threading.Event()
        self.running = False
        self.ready = threading.Event()
        self.thread = threading.Thread(target=self.observe, daemon=True)

    def resume(self):
        self.remote.send_packet("vCont;c")
        self.running = True

    def memory(self, address, size):
        result = bytearray()
        for offset in range(0, size, 4096):
            length = min(4096, size - offset)
            data = self.remote.read_mem(address + offset, length)
            if data is None or len(data) != length:
                raise RuntimeError(f"QEMU memory read failed: {address + offset:#x} ({length} bytes)")
            result.extend(data)
        return bytes(result)

    def write(self, address, before, after):
        if self.memory(address, len(before)) != before:
            raise RuntimeError(f"Private QEMU fixture changed before write: {address:#x}")
        for offset in range(0, len(after), 1024):
            data = after[offset:offset + 1024]
            response = self.remote.command(f"M{address + offset:x},{len(data):x}:{data.hex()}")
            if response != "OK":
                raise RuntimeError(f"QEMU private geometry write failed: {address + offset:#x}")
        if self.memory(address, len(after)) != after:
            raise RuntimeError(f"QEMU private geometry write failed: {address:#x}")

    def record_dmm_message(self, pc, registers, stack, caller):
        if pc == RESOURCE_BREAKPOINTS[0]:
            pointer = registers[0]
            header = self.memory(pointer, 0x20)
            if struct.unpack_from("<H", header, 0x18)[0] != 0x55:
                return
            request = inspect_dmm_message(self.memory(pointer, 0x78))
            if request["reply"]:
                raise RuntimeError("DMM dispatch entry received a reply packet")
            self.pending_dmm[stack] = {"pointer": pointer, "request": request, "caller": caller}
        else:
            pending = self.pending_dmm.pop(stack + 8, None)
            if pending is None:
                self.unmatched_dmm_returns += 1
                return
            reply = inspect_dmm_message(self.memory(pending["pointer"], 0x78))
            if not reply["reply"] or reply["operation"] != pending["request"]["operation"]:
                raise RuntimeError("DMM reply does not match its request")
            self.dmm_calls.append({**pending, "reply": reply, "return_value": registers[0]})

    def repeat_preview(self, pc, stack):
        width, height = PREVIEW_SIZE
        request = bytearray(self.memory(self.remote.read_reg(4) + 0xF4, 0x234))
        output = request[0x84:0xC8]
        count, address, capacity = struct.unpack_from("<3I", output)
        if count != 1:
            raise RuntimeError("Preview output has an unsupported extent count")
        if self.native_preview_memory:
            if not self.preview_resource or self.preview_resource["released"]:
                raise RuntimeError("Private preview does not own a live native DMM resource")
            output_address = self.preview_resource["address"]
            source_address = output_address + 0x40000
        elif capacity >= 0xF0000 + width * height * 2:
            output_address = address + 0x20000
            source_address = address + 0xF0000
        else:
            raise RuntimeError("Preview output buffer has no space for the private QEMU fixture")
        struct.pack_into("<II", request, 0x88, output_address, 0x40000)
        struct.pack_into("<6I", request, 0xC8, output_address, 0x40000, 0xA4,
                         0x40000 - 0xA4, width | height << 16, 0)
        if stack & 0x1FFF < 0x1400:
            raise RuntimeError("QEMU preview worker has insufficient kernel stack for this experiment")
        new_stack = stack - 0x400
        request_pointer = stack - 0x300
        result_pointer = stack - 0x310
        self.write(request_pointer, self.memory(request_pointer, len(request)), bytes(request))
        self.write(result_pointer, self.memory(result_pointer, 8), bytes(8))
        saved = self.remote.command("g")
        if not saved or saved.startswith("E"):
            raise RuntimeError("Could not save QEMU register context for private preview encoding")
        self.preview_call = {"registers": saved, "stack": new_stack, "result": result_pointer,
                             "output_address": output_address, "source_address": source_address,
                             "header_reserved_bytes": struct.unpack_from("<I", request, 0xD0)[0]}
        object_pointer = self.remote.read_reg(5)
        object_before = self.memory(object_pointer, 0xB8)
        self.preview_call.update({"object_pointer": object_pointer, "object_before": object_before})
        self.write(object_pointer, object_before, self.preview_initial_object)
        for index, value in ((0, self.remote.read_reg(5)), (1, request_pointer), (2, result_pointer),
                             (13, new_stack), (14, pc | 1), (15, 0x636BD7D0)):
            if self.remote.command(f"P{index:x}={struct.pack('<I', value).hex()}") != "OK":
                raise RuntimeError("Could not enter QEMU private preview encoding call")
        self.resume()

    def restore_preview_caller(self, stack):
        call = self.preview_call
        if not call or stack != call["stack"]:
            raise RuntimeError("Concurrent caller reached the private preview return point")
        self.write(call["object_pointer"], self.memory(call["object_pointer"], 0xB8), call["object_before"])
        if self.remote.command("G" + call["registers"]) != "OK":
            raise RuntimeError("Could not restore QEMU context after preview encoding")
        self.preview_call = None
        self.rows[-1]["private_preview_caller_restored"] = True

    def initialize_native_preview_header(self):
        resource = self.preview_resource
        if not resource or resource["released"] or not self.physical_read:
            raise RuntimeError("Native preview header does not have a live owned physical buffer")
        physical = resource["address"]
        alias = physical + 0x60000000
        original = self.memory(alias, 0xA4)
        if original != self.physical_read(physical, 0xA4):
            raise RuntimeError("Native DMM buffer does not match its kernel linear alias")
        self.write(alias, original, bytes(0xA4))
        if any(self.physical_read(physical, 0xA4)):
            raise RuntimeError("Native preview header initialization did not reach the owned physical buffer")
        self.rows[-1]["native_preview_header_initialized"] = {"handle": resource["handle"],
                                                               "bytes": 0xA4, "alias": alias}

    def call_preview_resource(self, pc, stack, allocate):
        if self.user_preview_memory:
            raise RuntimeError("User-owned preview resources require their user-mode close/free API")
        if stack & 0x1FFF < 0x1400:
            raise RuntimeError("QEMU preview worker has insufficient stack for native DMM call")
        function = "dmm_alloc_new" if allocate else "dmm_free"
        address, signature = PROBE.ORIL_FUNCTIONS[function]
        if self.memory(address, len(bytes.fromhex(signature))).hex() != signature:
            raise RuntimeError("Native DMM instruction signature mismatch")
        saved = self.remote.command("g")
        if not saved or saved.startswith("E"):
            raise RuntimeError("Could not save QEMU context for native DMM call")
        call_stack = stack - 0x400
        original = self.memory(call_stack, 0x180)
        output = stack - 0x300
        self.write(call_stack, original, struct.pack("<I", 5) + bytes(0x17C))
        self.pending_resource = {"allocate": allocate, "registers": saved, "stack": call_stack,
                                 "original_stack": original, "output": output, "return_pc": pc}
        arguments = (PREVIEW_RESOURCE_UNIT, 0x11, 0, output) if allocate else (
            self.preview_resource["handle"], 2, 5, 0)
        # Free mode 2 closes the reference opened by AllocNew before releasing its extent.
        if RESOURCE_BREAKPOINTS[0] not in self.breakpoints:
            for breakpoint in RESOURCE_BREAKPOINTS:
                if not self.remote.insert_breakpoint(breakpoint, kind=2):
                    raise RuntimeError("Could not observe the private native DMM resource call")
            self.breakpoints += RESOURCE_BREAKPOINTS
        for index, value in (*enumerate(arguments), (13, call_stack), (14, pc | 1), (15, address)):
            if self.remote.command(f"P{index:x}={struct.pack('<I', value).hex()}") != "OK":
                raise RuntimeError("Could not enter the native QEMU DMM call")
        self.rows[-1]["native_preview_resource_call"] = function
        self.resume()

    def stage_jpeg_preview(self, still_info):
        data = self.preview_bytes
        if not data:
            raise RuntimeError("Private QEMU preview bytes were not captured before buffer release")
        contract = inspect_preview_ecs(data)
        preview_location = still_info + 8 + 0xB0
        original = self.memory(preview_location, 8)
        if not self.preview_storage:
            raise RuntimeError("Private QEMU preview has no independently allocated storage")
        address, capacity = self.preview_storage
        if not address or len(data) > capacity:
            raise RuntimeError("JPEG-only preview buffer cannot hold the private QEMU output")
        jpeg_exif = struct.unpack("<I", self.memory(still_info + 8, 4))[0]
        raw_exif = struct.unpack("<I", self.memory(still_info + 0xC10, 4))[0]
        if not jpeg_exif or jpeg_exif == raw_exif:
            raise RuntimeError("JPEG preview has no isolated EXIF source")
        main_size = struct.unpack("<2I", self.memory(jpeg_exif + 0x5C, 8))
        if self.ccnr_crop and main_size != struct.unpack_from("<2H", self.ccnr_crop["plan"], 4):
            raise RuntimeError("Private preview does not belong to the cropped JPEG main image")
        source_size = self.memory(jpeg_exif + 0x64, 8)
        stock = WIDE_PREVIEW if self.native_wide else STOCK_PREVIEW
        allowed_sizes = (stock, PREVIEW_SIZE) if self.preview_staged else (stock,)
        if struct.unpack("<2I", source_size) not in allowed_sizes:
            raise RuntimeError("JPEG preview source size is outside the tested contract")
        raw_preview = None
        if raw_exif:
            raw_address, raw_length = struct.unpack("<2I", self.memory(still_info + 0xD10, 8))
            if not raw_address or not raw_length or raw_length > 0x40000:
                raise RuntimeError("RAW preview buffer is outside the tested contract")
            if address < raw_address + raw_length and raw_address < address + capacity:
                raise RuntimeError("JPEG and RAW preview buffers overlap")
            if self.physical_mapping:
                jpeg_pages = self.physical_mapping(address, len(data))
                raw_pages = self.physical_mapping(raw_address, raw_length)
                if self.rows:
                    self.rows[-1]["preview_buffer_mapping"] = {"jpeg": jpeg_pages, "raw": raw_pages}
                if any(jpeg["physical"] < raw["physical"] + raw["length"] and
                       raw["physical"] < jpeg["physical"] + jpeg["length"]
                       for jpeg in jpeg_pages for raw in raw_pages):
                    raise RuntimeError("JPEG and RAW preview buffers physically overlap")
            raw_preview = (raw_address, self.memory(raw_address, raw_length))
        current = self.memory(address, len(data))
        if self.preview_staged:
            if current[0xA4:] != data[0xA4:]:
                raise RuntimeError("Private JPEG preview payload changed after its first header build")
        else:
            self.write(address, current, data)
            self.preview_staged = True
        self.write(preview_location, original, struct.pack("<2I", address, len(data)))
        self.write(jpeg_exif + 0x64, source_size, struct.pack("<2I", *PREVIEW_SIZE))
        if raw_preview:
            raw_after = self.memory(raw_preview[0], len(raw_preview[1]))
            if raw_after != raw_preview[1]:
                changes = [index for index, (before, after) in enumerate(zip(raw_preview[1], raw_after))
                           if before != after]
                if self.rows:
                    self.rows[-1]["raw_preview_changed"] = {"count": len(changes), "first_offsets": changes[:16]}
                raise RuntimeError("RAW preview bytes changed while staging the JPEG-only output")
        return {"user_address": address, "length": len(data), "candidate_size": list(PREVIEW_SIZE),
                "raw_buffer_unchanged": True if raw_preview else None, **contract}

    def allocate_preview(self, pc, stack, still_info):
        if not self.allocator or self.memory(self.allocator["address"], 16).hex() != self.allocator["signature"]:
            raise RuntimeError("QEMU preview allocator instruction mismatch")
        saved = self.remote.command("g")
        cpsr = self.remote.read_reg(25)
        if not saved or saved.startswith("E") or cpsr is None or not cpsr & 0x20:
            raise RuntimeError("QEMU preview allocator requires a saved Thumb caller")
        size = (len(self.preview_bytes) + 4095) & ~4095
        address, length = struct.unpack("<2I", self.memory(still_info + 0xB8, 8))
        capacity = length
        if self.native_preview_memory:
            regions = [region for region in self.preview_regions.values()
                       if address == region["base"] + region["preview_offset"]]
            if len(regions) != 1:
                raise RuntimeError("Private JPEG preview has no verified owning mapping")
            capacity = regions[0]["base"] + regions[0]["capacity"] - address
            size = regions[0]["private_mapping_bytes"]
        if (not address or address & 4095 or not 0 < length < 0x40000 or
                max(len(self.preview_bytes), size) > capacity):
            raise RuntimeError("JPEG preview mapping cannot hold the private QEMU output")
        raw_preview = None
        if struct.unpack("<I", self.memory(still_info + 0xC10, 4))[0]:
            raw_address, raw_length = struct.unpack("<2I", self.memory(still_info + 0xD10, 8))
            if not raw_address or not 0 < raw_length < 0x40000:
                raise RuntimeError("RAW preview mapping is outside the tested contract")
            if address < raw_address + raw_length and raw_address < address + size:
                raise RuntimeError("Private JPEG remapping would replace RAW virtual pages")
            raw_preview = (raw_address, self.memory(raw_address, raw_length))
        call_stack = stack - 16
        original_stack = self.memory(call_stack, 8)
        self.write(call_stack, original_stack, struct.pack("<2I", 0xFFFFFFFF, 0))
        self.pending_allocation = {"registers": saved, "stack": call_stack,
                                   "original_stack": original_stack, "return_pc": pc, "size": size,
                                   "address": address, "raw_preview": raw_preview}
        # Keep the native writer's virtual address while replacing only JPEG's aliased pages.
        # MAP_PRIVATE | MAP_FIXED | MAP_ANONYMOUS | MAP_POPULATE; QEMU-only fixture.
        for index, value in ((0, address), (1, size), (2, 3), (3, 0x8032), (13, call_stack),
                             (14, pc | 1), (15, self.allocator["address"]), (25, cpsr & ~0x20)):
            if self.remote.command(f"P{index:x}={struct.pack('<I', value).hex()}") != "OK":
                raise RuntimeError("Could not enter the stock QEMU mmap allocator")
        self.resume()

    def call_user_resource(self, pc, stack, phase):
        function = self.user_allocator[phase]
        if self.memory(function["address"], 16).hex() != function["signature"]:
            raise RuntimeError("User DMM runtime instruction mismatch")
        if self.pending_user_resource is None:
            saved = self.remote.command("g")
            cpsr = self.remote.read_reg(25)
            if not saved or saved.startswith("E") or cpsr is None or cpsr & 0x3F != 0x30:
                raise RuntimeError("User DMM probe requires a saved user-mode Thumb caller")
            self.pending_user_resource = {"registers": saved, "cpsr": cpsr,
                                          "stack": (stack - 16) & ~7, "return_pc": pc}
            if phase == "allocate":
                if self.user_resource is not None:
                    raise RuntimeError("User DMM resource already exists")
                self.user_resource = {"allocated": False, "released": False, "reply_freed": False,
                                      "caller_cpsr": cpsr, "events": [], "error": None}
            elif not self.user_resource or not self.user_resource["allocated"]:
                raise RuntimeError("User DMM cleanup has no allocated lease")
        pending = self.pending_user_resource
        pending["phase"] = phase
        argument = (PREVIEW_RESOURCE_UNIT if phase == "allocate" else self.user_resource["handle"]
                    if phase == "close_free" else self.user_resource["reply_pointer"])
        for index, value in ((0, argument), (1, 0), (2, 0), (3, 0), (13, pending["stack"]),
                             (14, pc | 1), (15, function["address"]), (25, pending["cpsr"])):
            if self.remote.command(f"P{index:x}={struct.pack('<I', value).hex()}") != "OK":
                raise RuntimeError("Could not enter the native user DMM export")
        self.rows[-1]["user_dmm_call"] = phase
        self.resume()

    def observe(self):
        from tools.research.gdb_rsp import parse_tid

        try:
            self.resume()
            self.ready.set()
            while not self.stop_requested.is_set():
                stop = self.remote.read_packet(1)
                if stop is None:
                    continue
                if not stop.startswith(("T", "S")):
                    raise RuntimeError(f"Unexpected QEMU stop: {stop}")
                self.running = False
                if self.stop_requested.is_set():
                    break
                tid = parse_tid(stop)
                if tid:
                    self.remote.select(tid)
                pc = self.remote.read_reg(15)
                registers = [self.remote.read_reg(index) for index in range(4)]
                stack = self.remote.read_reg(13)
                if self.pending_user_resource and pc == self.pending_user_resource["return_pc"]:
                    pending = self.pending_user_resource
                    if stack != pending["stack"]:
                        raise RuntimeError("Concurrent caller reached the user DMM probe return point")
                    phase, value = pending["phase"], registers[0]
                    self.user_resource["events"].append({"phase": phase, "return_value": value})
                    next_phase = None
                    if phase == "allocate":
                        if not value or value >= 0x60000000:
                            self.user_resource["error"] = f"User DMM allocation returned {value:#x}"
                        else:
                            data = self.memory(value, 24)
                            handle = struct.unpack_from("<H", data, 4)[0]
                            self.user_resource.update({"allocated": True, "reply_pointer": value,
                                                       "handle": handle, "reply_header": data.hex()})
                            try:
                                self.user_resource.update(inspect_user_resource(data))
                            except ValueError as error:
                                self.user_resource["error"] = str(error)
                            if self.user_preview_memory and not self.user_resource["error"]:
                                self.user_resource["owner"] = "user_dmm"
                                self.preview_resource = self.user_resource
                            else:
                                next_phase = "close_free" if handle != 0xFFFF else "free_reply"
                    elif phase == "close_free":
                        self.user_resource["released"] = value == 1
                        if value != 1:
                            self.user_resource["error"] = f"User DMM close/free returned {value:#x}"
                        next_phase = "free_reply"
                    else:
                        self.user_resource["reply_freed"] = True
                    if next_phase:
                        self.call_user_resource(pc, stack, next_phase)
                        continue
                    if self.remote.command("G" + pending["registers"]) != "OK":
                        raise RuntimeError("Could not restore caller after the user DMM probe")
                    self.pending_user_resource = None
                    if self.user_resource["error"]:
                        raise RuntimeError(self.user_resource["error"])
                    if self.user_preview_memory and self.preview_error:
                        raise RuntimeError(self.preview_error)
                    registers = [self.remote.read_reg(index) for index in range(4)]
                    stack = self.remote.read_reg(13)
                resource_result = None
                if self.pending_resource and pc == self.pending_resource["return_pc"]:
                    call = self.pending_resource
                    try:
                        if registers[0] != 0:
                            raise RuntimeError(f"Native preview DMM call failed: {registers[0]:#x}")
                        if call["allocate"]:
                            allocation_info = self.memory(call["output"], 0x70)
                            # AllocNew already checked its successful reply and handle. Keep the lease
                            # so an unsupported extent can be closed before reporting the rejection.
                            self.preview_resource = {"handle": struct.unpack_from("<H", allocation_info, 4)[0],
                                                     "unit": PREVIEW_RESOURCE_UNIT, "released": False}
                            try:
                                self.preview_resource = inspect_preview_resource(allocation_info)
                            except ValueError as error:
                                self.preview_error = f"{type(error).__name__}: {error}"
                        else:
                            self.preview_resource["released"] = True
                        resource_result = dict(self.preview_resource)
                    finally:
                        self.write(call["stack"], self.memory(call["stack"], len(call["original_stack"])),
                                   call["original_stack"])
                        if self.remote.command("G" + call["registers"]) != "OK":
                            raise RuntimeError("Could not restore QEMU context after native DMM call")
                        self.pending_resource = None
                    if not call["allocate"] and not self.trace_resources:
                        for breakpoint in RESOURCE_BREAKPOINTS:
                            if not self.remote.remove_breakpoint(breakpoint, kind=2):
                                raise RuntimeError("Could not finish private DMM resource observation")
                        self.breakpoints = tuple(address for address in self.breakpoints
                                                 if address not in RESOURCE_BREAKPOINTS)
                    registers = [self.remote.read_reg(index) for index in range(4)]
                    stack = self.remote.read_reg(13)
                allocation = None
                if self.pending_allocation and pc == self.pending_allocation["return_pc"]:
                    allocation = self.pending_allocation
                    address = registers[0]
                    if address != allocation["address"]:
                        raise RuntimeError(f"Stock QEMU mmap did not allocate preview storage: {address}")
                    if self.remote.command("G" + allocation["registers"]) != "OK":
                        raise RuntimeError("Could not restore QEMU context after preview allocation")
                    self.write(allocation["stack"], self.memory(allocation["stack"], 8),
                               allocation["original_stack"])
                    self.preview_storage = (address, allocation["size"])
                    raw_preview = allocation["raw_preview"]
                    if raw_preview and self.memory(raw_preview[0], len(raw_preview[1])) != raw_preview[1]:
                        raise RuntimeError("RAW preview bytes changed while privately remapping JPEG pages")
                    self.pending_allocation = None
                    registers = [self.remote.read_reg(index) for index in range(4)]
                    stack = self.remote.read_reg(13)
                self.rows.append({"pc": hex(pc) if pc is not None else None, "thread": tid,
                                  "registers": registers, "sp": stack,
                                  "saved_registers": [self.remote.read_reg(index) for index in range(4, 12)],
                                  "lr": self.remote.read_reg(14)})
                if pc in RESOURCE_BREAKPOINTS:
                    self.record_dmm_message(pc, registers, stack, self.rows[-1]["lr"])
                if pc in CAPTURE_STAGES:
                    row = self.rows[-1]
                    row["label"] = CAPTURE_STAGES[pc]
                    if pc in (0x638C420A, 0x638C4258):
                        row["registration"] = list(struct.unpack("<6H", self.memory(registers[3], 12)))
                    if pc == 0x638B14CA:
                        row["stored_cutout"] = list(struct.unpack("<8H", self.memory(stack + 0x260, 16)))
                    if pc == 0x638C435A:
                        row["source_window"] = list(struct.unpack("<8H", self.memory(stack + 0x280, 16)))
                        row["main_descriptor"] = list(struct.unpack("<6H", self.memory(stack + 0x2A8, 12)))
                    if pc == 0x638C4602:
                        if registers[2] != stack + 0x250:
                            raise RuntimeError("Unexpected capture message location")
                        row["capture_message"] = self.memory(registers[2], 32).hex()
                if resource_result:
                    self.rows[-1]["native_preview_resource_result"] = resource_result
                    if not resource_result["released"]:
                        if not self.preview_error:
                            try:
                                self.initialize_native_preview_header()
                            except (RuntimeError, OSError) as error:
                                self.preview_error = f"{type(error).__name__}: {error}"
                        if self.preview_error:
                            self.call_preview_resource(pc, stack, False)
                            continue
                    elif self.preview_error:
                        raise RuntimeError(self.preview_error)
                if allocation:
                    self.rows[-1]["preview_allocation"] = {"address": self.preview_storage[0],
                        "size": self.preview_storage[1], "owner": "qemu_fixture_until_shutdown",
                        "private_fixed_remap": True}
                entry = self.library_breakpoints.get(pc)
                label = entry["label"] if entry else None
                if label and self.remote.read_mem(pc, 8) is None:
                    self.rows[-1]["deferred_library_page"] = label
                    label = None
                if label:
                    if self.memory(pc, 8).hex() != entry["signature"]:
                        raise RuntimeError(f"QEMU library instruction mismatch at {pc:#x}")
                    self.rows[-1]["label"] = label
                    if label.startswith("writer_"):
                        self.rows[-1]["writer_slot"] = self.remote.read_reg(5)
                        self.rows[-1]["callback_status"] = registers[3]
                    if label in ("rec_still_write", "rec_still_stop", "rec_still_end"):
                        self.rows[-1]["callback_status"] = self.remote.read_reg(8 if label == "rec_still_stop" else 6)
                    if label in ("rec_still_capture_id", "rec_still_category"):
                        self.rows[-1]["written_info"] = registers[1]
                    if label == "monitor_write_still":
                        data = self.memory(registers[1], 72)
                        callback = inspect_still_callback(data)
                        self.rows[-1]["write_result"] = callback
                        self.rows[-1]["write_result_bytes"] = data.hex()
                        pointer = struct.unpack_from("<I", data, 32)[0]
                        if len(callback["entries"]) == 1 and 0 < pointer < 0x60000000:
                            path = self.remote.read_mem(pointer, min(128, 4096 - (pointer & 4095)))
                            if path and b"\0" in path:
                                callback["reported_path"] = path.split(b"\0", 1)[0].decode("ascii", "replace")
                    if label in PROBE.MEDIA_DISPATCH:
                        media = registers[1]
                        if media and not media & 3 and media < 0x60000000:
                            table = struct.unpack("<I", self.memory(media, 4))[0]
                            if table and not table & 3 and table < 0x60000000:
                                self.rows[-1]["media_methods"] = {
                                    hex(offset): hex(struct.unpack("<I", self.memory(table + offset, 4))[0])
                                    for _, _, offset, _, _ in PROBE.MEDIA_DISPATCH.values()}
                    if label in ("make_still_info", "make_jpg_info", "make_mpo_info"):
                        self.rows[-1]["info_input"] = self.memory(registers[1], 0x50).hex()
                    if label == "make_jpg_info" and self.native_preview_memory:
                        self.jpg_inputs[stack] = registers[1]
                    if label == "fea_encode_still":
                        self.rows[-1]["encode_region"] = self.memory(registers[1], 0x28).hex()
                        self.rows[-1]["encode_stack"] = self.memory(stack, 32).hex()
                        for index, pointer in enumerate(struct.unpack("<2I", self.memory(stack + 8, 8))):
                            if pointer:
                                self.rows[-1][f"encode_meta_{index}"] = self.memory(pointer, 0xB0).hex()
                    if label == "make_write_still":
                        if self.user_allocator and self.user_resource is None:
                            self.call_user_resource(pc, stack, "allocate")
                            continue
                        if self.user_preview_memory and self.user_resource_transferred:
                            if not self.user_resource:
                                raise RuntimeError("Private preview has no primed user DMM lease")
                            if not self.user_resource["released"]:
                                self.call_user_resource(pc, stack, "close_free")
                                continue
                        if self.crop_preview and self.preview_bytes and not self.preview_storage:
                            self.allocate_preview(pc, stack, registers[2])
                            continue
                        self.rows[-1]["write_parameters"] = self.memory(registers[1], 0x100).hex()
                        info = self.memory(registers[2], 0xD48)
                        self.rows[-1]["write_still_info"] = info.hex()
                        jpeg_exif = struct.unpack_from("<I", info, 8)[0]
                        raw_exif = struct.unpack_from("<I", info, 0xC10)[0]
                        if not jpeg_exif:
                            raise RuntimeError("Captured still has no JPEG EXIF source data")
                        self.rows[-1]["jpeg_exif_source"] = self.memory(jpeg_exif, 0xBC).hex()
                        if raw_exif:
                            self.rows[-1]["raw_exif_source"] = self.memory(raw_exif, 0xBC).hex()
                        if self.crop and self.ccnr_crop:
                            if jpeg_exif == raw_exif:
                                raise RuntimeError("JPEG and RAW unexpectedly share EXIF source data")
                            source = self.memory(jpeg_exif + 0x5C, 8)
                            expected = struct.unpack_from("<HH", self.ccnr_crop["plan"])
                            if struct.unpack("<II", source) != expected:
                                raise RuntimeError("JPEG EXIF source dimensions do not match the crop canvas")
                            self.write(jpeg_exif + 0x5C, source, struct.pack("<II", *struct.unpack_from(
                                "<HH", self.ccnr_crop["plan"], 4)))
                            self.rows[-1]["candidate_exif_size"] = list(struct.unpack("<II", self.memory(
                                jpeg_exif + 0x5C, 8)))
                    if label == "write_jpeg_header":
                        info_pointer = self.remote.read_reg(5)
                        if registers[1] != info_pointer + 8 or registers[3] != info_pointer + 0xB8:
                            raise RuntimeError("JPEG header caller does not match the verified StillInfo layout")
                        self.rows[-1]["header_preview_input"] = self.memory(registers[3], 8).hex()
                        if self.crop_preview and self.preview_encoded:
                            self.rows[-1]["jpeg_private_preview"] = self.stage_jpeg_preview(info_pointer)
                    if label == "jpg_info_return":
                        pointer = self.remote.read_reg(4)
                        info = self.memory(pointer, 0xC0)
                        if self.native_preview_memory:
                            input_pointer = self.jpg_inputs.pop(stack + 0x38, None)
                            if input_pointer is None:
                                raise RuntimeError("JPEG mapped-region return has no matched caller")
                            record = input_pointer + 0x28
                            if not self.preview_error:
                                self.preview_regions[record] = inspect_preview_mapping(
                                    info, self.memory(record, 8), len(self.preview_bytes))
                                self.rows[-1]["preview_owning_mapping"] = self.preview_regions[record]
                        self.rows[-1]["jpg_info"] = info.hex()
                        for offset in range(0, 0xC0, 0x10):
                            address, length = struct.unpack_from("<2I", info, offset)
                            if address and length:
                                size = min(length, 0x10000)
                                data = self.memory(address, size)
                                self.rows[-1][f"jpg_area_{offset:x}"] = data[:128].hex()
                                if offset < 0x80:
                                    (self.out_dir / f"jpg-area-{len(self.rows)}-{offset:x}.bin").write_bytes(data)
                    if label == "direct_encode_still":
                        self.rows[-1]["direct_encode"] = self.memory(registers[1], 0x24).hex()
                    if label == "obj_encode_dispatch":
                        self.rows[-1]["obj_jpeg_input"] = self.memory(registers[1], 0x20).hex()
                        self.rows[-1]["obj_jpeg_parameters"] = self.memory(
                            struct.unpack_from("<I", self.memory(registers[1], 4))[0], 0x40).hex()
                if sum(row["pc"] == self.rows[-1]["pc"] for row in self.rows) <= 3:
                    print(f"QEMU breakpoint {pc:#x}", flush=True)
                if pc == 0x638E649A:
                    self.rows[-1]["yc_arguments"] = list(struct.unpack("<12H", self.memory(
                        stack + 0x284, 24)))
                if pc == 0x636BA2E8:
                    self.rows[-1]["ccnr_parameters"] = self.memory(registers[1], 0x240).hex()
                    self.rows[-1]["ccnr_prepared_object"] = self.memory(registers[0], 0x510).hex()
                if pc == 0x636BA2EC:
                    self.rows[-1]["ccnr_prepare_return"] = registers[0]
                if pc == 0x636B9F30:
                    self.rows[-1]["ccnr_input"] = self.memory(registers[1], 0x240).hex()
                    self.rows[-1]["ccnr_object"] = self.memory(registers[0], 0x500).hex()
                    link = struct.unpack("<I", self.memory(registers[1] + 0x10, 4))[0]
                    link_data = self.memory(link, 28)
                    self.rows[-1]["ccnr_link"] = link_data.hex()
                    for index, pointer in enumerate(struct.unpack_from("<3I", link_data)):
                        self.rows[-1][f"ccnr_link_record_{index}"] = self.memory(pointer, 0xAC).hex()
                    if self.crop:
                        primary = struct.unpack_from("<I", link_data)[0]
                        dimensions = self.memory(primary + 0x10, 8)
                        width, height = struct.unpack("<II", dimensions)
                        if self.ccnr_crop and self.ccnr_crop["object"] == registers[0]:
                            plan = self.ccnr_crop["plan"]
                            if (primary != self.ccnr_crop["primary"] or (width, height) not in (
                                    struct.unpack_from("<2H", plan), struct.unpack_from("<2H", plan, 4))):
                                raise RuntimeError("Repeated CCNR request changed its primary record or dimensions")
                        else:
                            if (width, height) != (6000, 3376 if self.native_wide else 4000):
                                raise RuntimeError("CCNR primary does not match the selected stock aspect")
                            descriptor = struct.pack("<6H", width, height, width, height, 0, 0)
                            parameters = bytearray(36)
                            struct.pack_into("<4H", parameters, 24, width, height, width, height)
                            plan = prepare_plan(self.library, descriptor, bytes(parameters))
                            self.ccnr_crop = {"plan": plan, "object": registers[0], "primary": primary}
                        if self.native_window:
                            original = bytes.fromhex(self.rows[-1]["ccnr_link_record_0"])
                            if "primary_input" not in self.ccnr_crop:
                                self.ccnr_crop["primary_input"] = original
                            source = self.ccnr_crop["primary_input"]
                            candidate = native_ccnr_window(source, plan[:12], self.native_wide, self.height_only)
                            if (original[0xC:0x20], original[0x2C:0x30]) not in (
                                    (record[0xC:0x20], record[0x2C:0x30]) for record in (source, candidate)):
                                raise RuntimeError("CCNR retry changed the primary window")
                            for offset in (0xC, 0x14, 0x2C):
                                field = slice(offset, offset + 4)
                                if original[field] != candidate[field]:
                                    self.write(primary + offset, original[field], candidate[field])
                            self.rows[-1]["candidate_primary_record"] = self.memory(primary, 0xAC).hex()
                        else:
                            self.write(primary + 0x10, dimensions, struct.pack("<II", *struct.unpack_from(
                                "<HH", plan, 4)))
                        self.rows[-1]["candidate_ccnr_crop"] = list(struct.unpack("<6H", plan[:12]))
                if pc == 0x636BA2D0:
                    current = self.remote.read_reg(5)
                    geometry = self.memory(current + 0x90, 24)
                    self.rows[-1]["ccnr_yc_geometry"] = list(struct.unpack("<12H", geometry))
                    if self.native_window:
                        if (not self.ccnr_crop or current != self.ccnr_crop["object"] or
                                struct.unpack("<12H", geometry) != FULL_YC):
                            raise RuntimeError("Native window requires the verified unmodified full YC canvas")
                    elif (self.crop and self.ccnr_crop and current == self.ccnr_crop["object"] and
                            geometry != self.ccnr_crop.get("yc_geometry")):
                        plan = prepare_yc_plan(self.library, geometry)
                        if struct.unpack_from("<4I", plan, 24) != struct.unpack_from(
                                "<4I", self.ccnr_crop["plan"], 48):
                            raise RuntimeError("CCNR private YC crop differs from the JPEG size plan")
                        self.write(current + 0x90, geometry, plan[:24])
                        self.rows[-1]["candidate_ccnr_yc_geometry"] = list(struct.unpack("<12H", plan[:24]))
                        self.ccnr_crop["yc_geometry"] = plan[:24]
                if pc == 0x636B87C2:
                    current = self.remote.read_reg(5)
                    self.rows[-1]["ccnr_scaler_q12"] = list(struct.unpack("<6i", self.memory(current + 0x294, 24)))
                if pc in (0x639FF31C, 0x639FEEB0):
                    ready = pc == 0x639FF31C
                    request = self.memory(registers[0], 0x74 if ready else 0x150)
                    self.rows[-1]["tanz_input"] = {
                        "stage": "ready" if ready else "encode",
                        "geometry": list(struct.unpack_from("<11I", request)),
                        "format": list(struct.unpack_from("<2I", request, 0x44 if ready else 0x10C)),
                        "frame": list(struct.unpack_from("<2I", request, 0x3C if ready else 0xA0))}
                if pc == 0x63A1A4CC and self.rows[-1]["lr"] == 0x63A19C43:
                    request = self.memory(registers[1], 0x68)
                    self.rows[-1]["strip_transfer"] = {
                        "input": list(struct.unpack_from("<12I", request)),
                        "output": list(struct.unpack_from("<12I", request, 0x30)),
                        "modes": list(struct.unpack_from("<2I", request, 0x60))}
                if pc in (0x636B95A4, 0x636B9118):
                    self.rows[-1]["ccnr_wait_error"] = struct.unpack("<i", struct.pack("<I", registers[0]))[0]
                if pc == 0x636B8B9C:
                    self.rows[-1]["ccnr_timeout"] = {
                        "caller": hex(self.rows[-1]["lr"]),
                        "state": list(struct.unpack("<24I", self.memory(registers[0] + 0x490, 96)))}
                if pc == 0x636BADBC:
                    current = self.rows[-1]["saved_registers"][0]
                    self.rows[-1]["ccnr_end"] = {
                        "retry_flag": self.memory(current + 0x459, 1)[0],
                        "remaining": struct.unpack("<I", self.memory(stack + 0x14, 4))[0],
                        "counters": list(struct.unpack("<8I", self.memory(current + 0x46C, 32)))}
                if pc in (0x636B711A, 0x636B7310):
                    if registers[1] != stack + 0x10:
                        raise RuntimeError("Unexpected CCNR resize request location")
                    request = self.memory(registers[1], 0x124)
                    self.rows[-1]["ccnr_resize"] = {
                        "stage": "main" if pc == 0x636B711A else "preview",
                        "input": list(struct.unpack_from("<10H", request, 0x4C)),
                        "output": list(struct.unpack_from("<10H", request, 0xB8)),
                        "output_extent": list(struct.unpack_from("<2I", request, 0x74)),
                        "scale_phase_q12": list(struct.unpack_from("<4i", request, 0xDC)),
                        "dimensions": list(struct.unpack_from("<4H", request, 0x110))}
                if pc == 0x63C58E2A:
                    self.rows[-1]["api_object"] = self.memory(self.remote.read_reg(4), 0x380).hex()
                if pc in (0x63C5DAC2, 0x63C5DB80):
                    self.rows[-1]["api_jpeg_object"] = self.memory(registers[0], 0x140).hex()
                if pc in (0x63C61758, 0x63C61F34, 0x63C64606):
                    pointer = self.remote.read_reg(4)
                    self.rows[-1]["preview_api_object"] = self.memory(pointer, 0x100).hex()
                    if pc == 0x63C64606:
                        self.rows[-1]["preview_thm_input"] = self.memory(stack + 0xC, 0x60).hex()
                if pc in (0x63C6178A, 0x63C64620):
                    pointer = self.remote.read_reg(4)
                    offset = 0x338 if pc == 0x63C6178A else 0x3C
                    attribute = self.memory(pointer + offset, 0x38)
                    self.rows[-1]["preview_attribute"] = attribute.hex()
                    if self.crop_preview and self.ccnr_crop and pc == 0x63C6178A:
                        geometry = struct.unpack_from("<12H", attribute, 0x14)
                        self.rows[-1]["producer_preview_geometry"] = list(geometry)
                        if self.native_window:
                            self.ccnr_crop["preview_extent"] = native_preview_source(
                                self.rows, geometry, self.native_wide)
                            plan = attribute[0x14:0x2C]
                        else:
                            plan = prepare_yc_plan(self.library, attribute[0x14:0x2C])
                        self.rows[-1]["candidate_preview_geometry"] = list(struct.unpack("<12H", plan[:24]))
                        self.ccnr_crop["preview_plan"] = plan
                if pc == 0x636BD82A:
                    self.rows[-1]["preview_open_object"] = self.memory(registers[0], 0xB8).hex()
                    self.rows[-1]["preview_open_request"] = self.memory(registers[1], 0x234).hex()
                    if not self.preview_initial_object:
                        self.preview_initial_object = self.memory(registers[0], 0xB8)
                    if self.preview_call:
                        self.preview_resize = {"source_address": self.preview_call["source_address"]}
                if pc == 0x636BD0BC:
                    self.rows[-1]["preview_before_resize"] = self.memory(registers[1], 0x110).hex()
                    if self.preview_call:
                        if self.preview_source_format not in PREVIEW_FORMATS:
                            raise RuntimeError("Private preview has no verified native packed YC format")
                        width, height = PREVIEW_SIZE
                        pointer = registers[1]
                        source = self.memory(pointer + 0x4C, 20)
                        plan = self.ccnr_crop["preview_plan"]
                        if self.native_window:
                            extent = list(struct.unpack("<2I", self.memory(pointer + 8, 8)))
                            if source != plan[4:24] or extent != self.ccnr_crop["preview_extent"]:
                                raise RuntimeError("Private resize source is not the observed CCNR output")
                            self.rows[-1]["full_preview_resampled"] = True
                        else:
                            self.write(pointer + 0x4C, source, plan[4:24])
                        target = self.memory(pointer + 0xC4, 20)
                        packed = struct.pack("<10H", width, height, 0, 0, width, height, 0, 0, width, height)
                        self.write(pointer + 0xC4, target, packed)
                        current = self.remote.read_reg(6)
                        self.write(current + 0x40, self.memory(current + 0x40, 2), struct.pack("<H", height))
                        source_address = self.preview_resize["source_address"]
                        extents = struct.pack("<3I", 1, source_address, width * height * 2) + bytes(56)
                        geometry = struct.pack("<I10H", source_address, width, height, 0, 0,
                                               width, height, 0, 0, width, height)
                        pixel_format = self.preview_source_format
                        for offset, data in ((0x7C, extents), (0xC0, geometry), (0xD8, pixel_format)):
                            self.write(pointer + offset, self.memory(pointer + offset, len(data)), bytes(data))
                        self.preview_resize.update({"extents": bytes(extents), "geometry": geometry,
                                                    "format": pixel_format})
                if pc == 0x636BD582:
                    pointer = self.remote.read_reg(4)
                    self.rows[-1]["preview_before_pipeline_object"] = self.memory(pointer, 0xB8).hex()
                if pc == 0x63C6B3F4:
                    self.rows[-1]["preview_before_encoder"] = self.memory(registers[2], 0xF0).hex()
                    if not self.preview_call:
                        self.preview_source_format = self.memory(registers[2] + 0x5C, 8)
                    if self.preview_call and self.preview_resize:
                        pointer = registers[2]
                        for offset, key in ((0, "extents"), (0x44, "geometry"), (0x5C, "format")):
                            data = self.preview_resize[key]
                            self.write(pointer + offset, self.memory(pointer + offset, len(data)), data)
                        self.rows[-1]["candidate_preview_encoder"] = self.memory(pointer, 0xF0).hex()
                        if self.physical_read:
                            source = self.preview_resize["source_address"]
                            pixels = self.physical_read(source, PREVIEW_SIZE[0] * PREVIEW_SIZE[1] * 2)
                            (self.out_dir / "private-preview-yc.bin").write_bytes(pixels)
                            self.rows[-1]["private_preview_yc"] = {"address": source, "bytes": len(pixels),
                                                                   "sha256": hashlib.sha256(pixels).hexdigest()}
                if pc in (0x63C613B8, 0x636A90D4):
                    status = self.remote.read_reg(6) if pc == 0x63C613B8 else registers[0]
                    self.rows[-1]["preview_return"] = status
                    if status != 0 and not (pc == 0x636A90D4 and self.preview_call and
                                            self.native_preview_memory):
                        raise RuntimeError(f"QEMU preview preparation/encoding returned {status:#x}")
                    if pc == 0x636A90D4 and self.crop_preview:
                        if self.preview_call:
                            call = self.preview_call
                            self.restore_preview_caller(stack)
                            try:
                                if status != 0:
                                    raise RuntimeError(f"Private QEMU preview encoder failed: {status:#x}")
                                length, quality = struct.unpack("<2I", self.memory(call["result"], 8))
                                address = call["output_address"]
                                reserved = call["header_reserved_bytes"]
                                total_length = length + reserved
                                self.preview_encoded = {"address": address, "length": total_length,
                                                        "encoder_bytes": length, "header_reserved_bytes": reserved}
                                self.rows[-1]["private_preview_result"] = [length, quality]
                                if reserved != 0xA4 or not 0 < length < total_length < 0x40000:
                                    raise RuntimeError("Private QEMU preview encoder returned unexpected output")
                                if not self.physical_read:
                                    raise RuntimeError("Physical QEMU output reader is unavailable")
                                self.preview_bytes = self.physical_read(address, total_length)
                                (self.out_dir / "private-preview-ecs.bin").write_bytes(self.preview_bytes)
                                self.rows[-1]["private_preview_contract"] = inspect_preview_ecs(self.preview_bytes)
                            except Exception as error:
                                self.preview_error = f"{type(error).__name__}: {error}"
                            self.rows[-1]["private_preview_encoded"] = self.preview_encoded
                            if self.native_preview_memory and not self.user_preview_memory:
                                self.call_preview_resource(pc, self.remote.read_reg(13), False)
                                continue
                            if self.preview_error and not self.user_preview_memory:
                                raise RuntimeError(self.preview_error)
                        elif not self.preview_encoded:
                            if self.user_preview_memory:
                                if not self.preview_resource or self.preview_resource["released"]:
                                    raise RuntimeError("Private preview has no live user DMM lease")
                                try:
                                    if self.preview_source_format not in PREVIEW_FORMATS:
                                        raise RuntimeError("Private preview has no verified native packed YC format")
                                    self.initialize_native_preview_header()
                                except (RuntimeError, OSError) as error:
                                    self.preview_error = f"{type(error).__name__}: {error}"
                            elif self.native_preview_memory and not self.preview_resource:
                                if self.preview_source_format not in PREVIEW_FORMATS:
                                    raise RuntimeError("Private preview has no verified native packed YC format")
                                self.call_preview_resource(pc, stack, True)
                                continue
                            if not self.preview_error:
                                self.repeat_preview(pc, stack)
                                continue
                if pc in (0x636BD0C0, 0x63C6B2EC, 0x63C6B406):
                    status = self.remote.read_reg(4) if pc == 0x63C6B406 else registers[0]
                    self.rows[-1]["preview_stage_return"] = status
                    if pc == 0x636BD0C0:
                        self.rows[-1]["preview_resize_parameters"] = self.memory(stack + 0x14, 0x110).hex()
                    if pc == 0x63C6B2EC:
                        self.rows[-1]["preview_pipeline_parameters"] = self.memory(stack + 0x10, 0xF4).hex()
                    if pc == 0x63C6B406:
                        self.rows[-1]["preview_encoder_parameters"] = self.memory(stack + 0xC, 0xF0).hex()
                    if status != 0:
                        raise RuntimeError(f"QEMU preview stage {pc:#x} returned {status:#x}")
                if pc == 0x639FAFF4:
                    pointer = self.remote.read_reg(4)
                    self.rows[-1]["encoder_driver_parameters"] = self.memory(pointer, 0x150).hex()
                    self.rows[-1]["encoder_driver_status"] = struct.unpack("<I", self.memory(
                        stack + 0x1D4, 4))[0]
                if pc == 0x639FAF4A:
                    self.rows[-1]["encoder_validation_return"] = registers[0]
                if pc == 0x636BAE1A:
                    self.rows[-1]["ccnr_complete"] = registers[0]
                if pc == 0x638C98EA:
                    descriptor = self.memory(registers[3], 12)
                    self.pending = {"thread": tid, "descriptor": descriptor}
                    self.rows[-1]["descriptor"] = list(struct.unpack("<6H", descriptor))
                elif pc == 0x638E649A and self.pending and tid == self.pending["thread"]:
                    raw = self.memory(stack + 0x284, 24)
                    self.rows[-1]["yc_arguments"] = list(struct.unpack("<12H", raw))
                    descriptor = self.pending["descriptor"]
                    parameters = bytearray(36)
                    struct.pack_into("<4H", parameters, 24, *struct.unpack_from("<HH", descriptor, 4),
                                     *struct.unpack_from("<HH", descriptor, 4))
                    plan = prepare_plan(self.library, descriptor, bytes(parameters))
                    canvas_width, canvas_height, width, height, offset_x, offset_y = struct.unpack(
                        "<6H", plan[:12])
                    arguments = struct.pack("<12H", width, height, canvas_width, canvas_height,
                                            width, height, offset_x, offset_y, width, height, 0, 0)
                    self.pending["plan"] = plan
                    if self.crop:
                        self.write(stack + 0x284, raw, arguments)
                    self.rows[-1]["candidate_yc_arguments"] = list(struct.unpack("<12H", arguments))
                    self.pending["registered"] = True
                elif pc == 0x638C9948 and self.pending and tid == self.pending["thread"]:
                    parameters = self.memory(registers[1], 36)
                    self.rows[-1]["jpeg_size_pairs"] = list(struct.unpack_from("<4H", parameters, 24))
                    plan = prepare_plan(self.library, self.pending["descriptor"], parameters)
                    if not self.pending.get("registered") or plan[:12] != self.pending["plan"][:12]:
                        raise RuntimeError("JPEG parameters do not match the observed private YC request")
                    if self.crop:
                        self.write(registers[1], parameters, plan[12:48])
                    self.rows[-1]["candidate_size_pairs"] = list(struct.unpack_from("<4H", plan, 36))
                elif pc == 0x638C994C:
                    self.rows[-1]["jpeg_worker_return"] = registers[0]
                elif pc == 0x638C9986:
                    self.rows[-1]["released_yc_handle"] = registers[1]
                    self.pending = None
                if pc not in self.breakpoints and not entry:
                    raise RuntimeError(f"Unexpected QEMU breakpoint: {pc}")
                with (self.out_dir / "observations.jsonl").open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(self.rows[-1]) + "\n")
                if not self.remote.remove_breakpoint(pc, kind=2):
                    raise RuntimeError("Could not remove QEMU breakpoint")
                self.running = True
                step = self.remote.step_over(tid)
                if step and step.startswith(("T", "S")):
                    self.running = False
                if step is None or (parse_tid(step) is not None and parse_tid(step) != tid):
                    raise RuntimeError(f"Unexpected QEMU single-step stop: {step}")
                if not self.remote.insert_breakpoint(pc, kind=2):
                    raise RuntimeError("Could not restore QEMU breakpoint")
                self.resume()
        except Exception as error:
            self.errors.append(f"{type(error).__name__}: {error}")
        finally:
            try:
                if self.running:
                    stop = self.remote.interrupt()
                    if stop is None or not stop.startswith(("T", "S")):
                        raise RuntimeError(f"Could not pause QEMU observation for cleanup: {stop}")
                    self.running = False
                for address in (*self.breakpoints, *self.library_breakpoints):
                    self.remote.remove_breakpoint(address, kind=2)
                # An unfinished injected call still owns its altered register context.
                # Keep the disposable guest stopped rather than resume into an invalid caller.
                if not any((self.pending_user_resource, self.pending_resource,
                            self.pending_allocation, self.preview_call)):
                    self.resume()
            except (OSError, RuntimeError, EOFError) as error:
                self.errors.append(f"QEMU observation cleanup failed: {error}")
            self.finished.set()


def run(args):
    PROBE.inspect_firmware(args.firmware_root)
    image = args.data_dir / "av-cam.bin"
    if hashlib.sha256(image.read_bytes()).hexdigest() != PROBE.FIRMWARE_FILES["av-cam.bin"][2]:
        raise ValueError("QEMU input is not the verified stock av-cam image")
    commit = subprocess.check_output(["git", "-C", str(args.bionz_root), "rev-parse", "HEAD"],
                                     text=True).strip()
    if commit != BIONZ_COMMIT:
        raise ValueError(f"Unexpected QEMU runner source: {commit}")
    sys.path.insert(0, str(args.bionz_root))
    from tools.research import qemu_packaged_runner as packaged
    from tools.research.gdb_rsp import Rsp
    from tools.research.qemu_media import verify_arw

    if args.out_dir.exists():
        raise ValueError("Choose a new report directory")
    args.out_dir.mkdir(parents=True)
    breakpoints = BREAKPOINTS + (RESOURCE_BREAKPOINTS if args.trace_resources else ())
    if args.trace_strips:
        breakpoints += STRIP_BREAKPOINTS
    if args.trace_capture_lifecycle:
        breakpoints += tuple(CAPTURE_STAGES)
    report = {"mode": "qemu-private-crop-experiment" if args.crop else "qemu-stock-observation",
              "camera_accessed": False, "deployable": False, "sensor_pixels": False,
              "native_wide": args.native_wide, "crop_preview": args.crop_preview,
              "native_window": args.native_window, "height_only_control": args.height_only,
              "repeat_crop": args.repeat_crop,
              "native_preview_memory": args.native_preview_memory,
              "user_resource_probe_requested": args.probe_user_resources,
              "user_preview_memory": args.user_preview_memory,
              "priming_capture_requested": args.prime_capture or args.user_preview_memory,
              "codec_trace_requested": args.trace_codec,
              "strip_trace_requested": args.trace_strips,
              "capture_lifecycle_requested": args.trace_capture_lifecycle,
              "keep_priming_card": args.keep_priming_card,
              "bionz_commit": commit, "breakpoints": [hex(address) for address in breakpoints]}
    packaged.DEFAULT_ULOGIO = args.data_dir / "ulogio.bin"
    try:
        qemu_root = Path(os.environ.get("A6400_QEMU_DIR", packaged.DEFAULT_QEMU_DIR))
        for name, path in (("qemu_binary", qemu_root / "build/qemu-system-arm"),
                           ("qemu_sa_model", qemu_root / "hw/misc/cxd90014_sa.c"),
                           ("fixture", Path(__file__))):
            report[name + "_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        with tempfile.TemporaryDirectory(prefix="photo-scope-qemu-") as temporary:
            scratch = Path(temporary)
            library_path = scratch / "photo_scope.so"
            subprocess.run(["cc", "-std=c11", "-shared", "-fPIC", "-O2", "-Wall", "-Wextra", "-Werror",
                            str(ROOT / "v5-tab7/mods/photo_scope_239_geometry.c"),
                            str(ROOT / "v5-tab7/mods/photo_scope_239_jpeg.c"), "-o", str(library_path)], check=True)
            library = ctypes.CDLL(str(library_path))
            library.photo_scope_239_prepare_jpeg.argtypes = [ctypes.c_void_p] * 4
            library.photo_scope_239_prepare_jpeg.restype = ctypes.c_int
            library.photo_scope_239_prepare_yc_geometry.argtypes = [ctypes.c_void_p] * 3
            library.photo_scope_239_prepare_yc_geometry.restype = ctypes.c_int
            sd = scratch / "sd.img"
            packaged.create_sdhc_fat32_image(sd, size_gib=4)
            exported = scratch / "exported"
            before = scratch / "before"
            middle = scratch / "middle"
            remote = None
            observer = None
            codec_log = scratch / "codec.log"
            try:
                with packaged.PackagedSession(scratch / "run", args.data_dir, sd_image=sd,
                                               timeout_s=120) as session:
                    def sample_uptime():
                        if observer and observer.errors:
                            raise RuntimeError(observer.errors[0])
                        for attempt in range(3):
                            text = session.sh("cat /proc/uptime")
                            try:
                                return guest_uptime(text)
                            except ValueError:
                                if attempt == 2:
                                    raise
                                time.sleep(0.5)

                    def wait_guest(seconds):
                        wait_guest_clock(sample_uptime, seconds)

                    report["boot"] = session.wait_liveview(120)
                    print("QEMU liveview ready", flush=True)
                    if not session.insert_sd():
                        raise RuntimeError("QEMU virtual SD did not mount")
                    report["guest_console_loglevel"] = session.sh("dmesg -n 1; cat /proc/sys/kernel/printk")
                    wait_guest(12)
                    def snapshot(tag):
                        from PIL import Image

                        path, nonblack = session.screendump(tag)
                        Image.open(path).save(args.out_dir / f"{tag}.png")
                        return {"nonblack": nonblack}

                    if args.raw_jpeg:
                        menu_steps = []
                        try:
                            rear_panel, _ = packaged.load_frontends()
                            for name, settle in (("menu", 2.5), ("center", 2), ("disp", 1.2),
                                                 ("center", 2), ("menu", 5)):
                                session.qmp.command("send-key", keys=[{
                                    "type": "qcode", "data": rear_panel.KEYS[name]}], **{"hold-time": 120})
                                wait_guest(settle + 0.5)
                                menu_steps.append({"key": name, **snapshot(f"menu-{len(menu_steps)}-{name}")})
                            if args.native_wide:
                                for index, name in enumerate(("menu", "exposure", "exposure", "exposure",
                                                              "center", "exposure", "center", "menu")):
                                    session.qmp.command("send-key", keys=[{
                                        "type": "qcode", "data": rear_panel.KEYS[name]}], **{"hold-time": 120})
                                    wait_guest(3)
                                    menu_steps.append({"key": name, **snapshot(f"native-wide-{index}-{name}")})
                        finally:
                            report["menu_steps"] = menu_steps

                    # Upstream records an approximately 19-22 s initial capture window.
                    # Avoid the observed 15 s early triggers; this is not a readiness proof.
                    uptime = sample_uptime()
                    if uptime < 19:
                        wait_guest(19 - uptime)
                    report["minimum_initial_shutter_uptime"] = 19
                    report["before_shutter"] = snapshot("before_shutter")
                    report["sequencer_before"] = session.read_sequencer()
                    report["uptime_before"] = session.sh("cat /proc/uptime")
                    maps = session.read_maps()
                    if not maps.get("pid"):
                        raise RuntimeError("Could not identify the QEMU av-cam library mappings")
                    maps_text = session.sh(f"cat /proc/{maps['pid']}/maps")
                    report["library_maps"] = maps_text
                    socket_path = session.sock_dir / "gdb.sock"
                    report["gdbserver"] = session.qmp.command("human-monitor-command", **{
                        "command-line": f"gdbserver unix:{socket_path},server=on,wait=off"})
                    session.qmp.command("stop")
                    connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    connection.connect(str(socket_path))
                    remote = Rsp(connection)
                    report["gdb_stop"] = remote.command("?")
                    if not report["gdb_stop"] or not report["gdb_stop"].startswith(("S", "T")):
                        raise RuntimeError("QEMU did not stop before installing observation breakpoints")
                    report["gdb_threads"] = remote.threads()
                    library_breakpoints = library_locations(maps_text, args.firmware_root, args.trace_strips,
                                                             args.trace_capture_lifecycle)
                    report["library_breakpoints"] = {hex(address): entry for address, entry
                                                     in library_breakpoints.items()}
                    allocator = preview_allocator(maps_text, args.firmware_root) if args.crop_preview else None
                    report["preview_allocator"] = allocator
                    user_allocator = user_resource_functions(maps_text, args.firmware_root) if (
                        args.probe_user_resources or args.user_preview_memory) else None
                    report["user_dmm_functions"] = user_allocator
                    for address in (*breakpoints, *library_breakpoints):
                        if not remote.insert_breakpoint(address, kind=2):
                            raise RuntimeError(f"Could not set QEMU breakpoint: {address:#x}")
                    def physical_read(address, length):
                        path = scratch / "private-preview.bin"
                        session.qmp.command("pmemsave", val=address, size=length, filename=str(path))
                        data = path.read_bytes()
                        if len(data) != length:
                            raise RuntimeError("QEMU physical output dump is incomplete")
                        return data

                    def physical_mapping(address, length):
                        pages = []
                        end = address + length
                        cpu = int(observer.rows[-1]["thread"], 16) - 1
                        while address < end:
                            size = min(4096 - (address & 4095), end - address)
                            reply = session.qmp.command("human-monitor-command", **{
                                "command-line": f"gva2gpa {address:#x}", "cpu-index": cpu})
                            match = re.fullmatch(r"\s*gpa: (0x[0-9a-fA-F]+)\s*", reply)
                            if not match:
                                raise RuntimeError(f"QEMU preview address is not mapped: {address:#x}: {reply}")
                            pages.append({"virtual": address, "physical": int(match[1], 16), "length": size})
                            address += size
                        return pages

                    def capture_once(prefix=""):
                        observer.thread.start()
                        if not observer.ready.wait(10):
                            raise RuntimeError("QEMU observation worker did not resume the guest")
                        hold_guest_shutter(session.qmp, wait_guest)
                        print(f"QEMU {prefix}shutter sent", flush=True)
                        deadline = time.monotonic() + args.timeout
                        while time.monotonic() < deadline:
                            if observer.errors:
                                raise RuntimeError(observer.errors[0])
                            if any("released_yc_handle" in row or "ccnr_complete" in row for row in observer.rows):
                                wait_guest(8)
                                break
                            if b"Entering exception monitor" in (scratch / "run/serial.log").read_bytes():
                                raise RuntimeError("QEMU guest entered exception monitor")
                            time.sleep(2)
                        else:
                            report["after_shutter"] = snapshot(prefix + "after_timeout")
                            report["sequencer_after"] = session.read_sequencer()
                            report["main_yc_timeout"] = True
                            report["timeout_diagnostics"] = {}
                            try:
                                report["timeout_diagnostics"]["uptime"] = session.sh("cat /proc/uptime")
                                report["timeout_diagnostics"]["tasks"] = session.sh(
                                    f"for task in /proc/{maps['pid']}/task/*; do echo $task; "
                                    "cat $task/comm $task/wchan 2>/dev/null; echo; done", 30)
                                report["timeout_diagnostics"]["cpu_registers"] = [
                                    session.qmp.command("human-monitor-command", **{
                                        "command-line": "info registers", "cpu-index": cpu})
                                    for cpu in range(len(report["gdb_threads"]))]
                            except Exception as error:
                                report["timeout_diagnostics"]["error"] = f"{type(error).__name__}: {error}"
                        report["after_shutter"] = snapshot(prefix + "after_shutter")
                        observer.stop_requested.set()
                        observer.thread.join(timeout=35)
                        if observer.thread.is_alive():
                            raise RuntimeError("QEMU observation worker did not stop before virtual SD eject")
                        if observer.errors:
                            raise RuntimeError(observer.errors[0])

                    def observe_next_shot():
                        stop = remote.interrupt()
                        if not stop or not stop.startswith(("S", "T")):
                            raise RuntimeError("Could not pause the guest before observing the next shot")
                        for address in (*breakpoints, *library_breakpoints):
                            if not remote.insert_breakpoint(address, kind=2):
                                raise RuntimeError("Could not observe the next shot")

                    def check_shot(shot, previous, root):
                        check_prior_media(previous, root)
                        shot["jpegs"] = {str(path.relative_to(root)): inspect_jpeg(path)
                                         for path in root.rglob("*.JPG")
                                         if not (previous / path.relative_to(root)).is_file()}
                        if args.raw_jpeg:
                            shot["raw"] = verify_arw(previous, root)
                            inspect_raw_pair(root, shot["raw"], shot["jpegs"],
                                             report.get("priming_capture", {}).get("raw"))
                        shot["checks"] = capture_checks(shot["jpegs"], shot.get("raw"), shot["observations"],
                                                       args.crop, args.crop_preview, synthetic_preview=True,
                                                       native_wide=args.native_wide)
                        if args.trace_capture_lifecycle:
                            shot["capture_lifecycle"] = audit_capture_lifecycle(shot, args.native_wide)
                        if args.trace_strips:
                            shot["strip_chain"] = audit_strip_chain(shot["observations"], args.native_wide, args.crop)
                        if args.native_window or args.trace_strips:
                            shot["scaler"] = check_native_scaler(shot["observations"], args.native_wide,
                                                                 args.crop, args.height_only)
                            shot["preview_strips"] = preview_strip_coverage(shot["observations"], args.native_wide)
                            if args.crop_preview and not any(row.get("full_preview_resampled")
                                                             for row in shot["observations"]):
                                raise ValueError("Private preview did not use the full CCNR output")

                    user_resource = None
                    if args.prime_capture or args.user_preview_memory:
                        # Obtain a proven user-mode caller with a stock priming capture. Keep its
                        # lease across the next shot; this is a fixture, not a module startup hook.
                        priming_dir = args.out_dir / "priming"
                        priming_dir.mkdir()
                        observer = GeometryObserver(remote, library, False, priming_dir,
                                                    library_breakpoints, trace_resources=args.trace_resources,
                                                    user_allocator=user_allocator if args.user_preview_memory else None,
                                                    user_preview_memory=args.user_preview_memory,
                                                    trace_strips=args.trace_strips,
                                                    trace_capture_lifecycle=args.trace_capture_lifecycle)
                        capture_once("priming-")
                        user_resource = observer.user_resource
                        report["priming_capture"] = {"observations": observer.rows,
                                                     "resource_at_end": {key: value for key, value in
                                                                         (user_resource or {}).items()
                                                                         if key != "events"}}
                        if report.get("main_yc_timeout"):
                            raise RuntimeError("Stock priming capture did not complete")
                        if args.user_preview_memory and (not user_resource or
                                not user_resource["allocated"] or user_resource["released"]):
                            raise RuntimeError("Stock priming capture did not retain its user DMM lease")
                        if not args.keep_priming_card:
                            session.eject_sd()
                        report["priming_capture"]["files"] = packaged.export_sd_tree(sd, before)
                        report["priming_capture"]["jpegs"] = {
                            str(path.relative_to(before)): inspect_jpeg(path) for path in before.rglob("*.JPG")}
                        priming = report["priming_capture"]
                        if args.raw_jpeg:
                            empty = scratch / "empty"
                            empty.mkdir()
                            priming["raw"] = verify_arw(empty, before)
                            inspect_raw_pair(before, priming["raw"], priming["jpegs"])
                        priming["checks"] = capture_checks(priming["jpegs"], priming.get("raw"), observer.rows,
                                                          False, synthetic_preview=True, native_wide=args.native_wide)
                        if args.trace_capture_lifecycle:
                            priming["capture_lifecycle"] = audit_capture_lifecycle(priming, args.native_wide)
                        if args.trace_strips:
                            priming["strip_chain"] = audit_strip_chain(observer.rows, args.native_wide, False)
                        if args.native_window or args.trace_strips:
                            priming["scaler"] = check_native_scaler(observer.rows, args.native_wide, False)
                            priming["preview_strips"] = preview_strip_coverage(observer.rows, args.native_wide)
                        for path in before.rglob("*"):
                            if path.is_file() and path.suffix.upper() in (".JPG", ".ARW"):
                                destination = args.out_dir / "priming" / path.relative_to(before)
                                destination.parent.mkdir(parents=True, exist_ok=True)
                                shutil.copyfile(path, destination)
                        if not args.keep_priming_card and not session.insert_sd():
                            raise RuntimeError("QEMU virtual SD did not remount after priming")
                        wait_guest(12)
                        report["before_shutter"] = snapshot("before_test_shutter")
                        report["sequencer_before"] = session.read_sequencer()
                        report["uptime_before"] = session.sh("cat /proc/uptime")
                        observe_next_shot()
                    else:
                        before.mkdir()
                    if args.trace_codec:
                        session.qmp.command("human-monitor-command", **{
                            "command-line": f"logfile {codec_log}"})
                        session.qmp.command("human-monitor-command", **{"command-line": "log unimp"})
                    def test_observer(directory):
                        return GeometryObserver(remote, library, args.crop, directory, library_breakpoints,
                                                args.crop_preview, physical_read, physical_mapping, allocator,
                                                args.trace_resources, args.native_preview_memory, user_allocator,
                                                args.user_preview_memory, user_resource, args.native_wide,
                                                args.native_window, args.height_only, args.trace_strips,
                                                args.trace_capture_lifecycle)

                    if args.repeat_crop:
                        first_dir = args.out_dir / "first-crop"
                        first_dir.mkdir()
                        observer = test_observer(first_dir)
                        capture_once("first-crop-")
                        report["first_crop"] = {"observations": observer.rows,
                                                "native_preview_resource": observer.preview_resource}
                        if report.get("main_yc_timeout") or not any(
                                "header_preview_input" in row for row in observer.rows):
                            raise RuntimeError("First crop did not reach the JPEG writer")
                        if args.native_preview_memory and not (observer.preview_resource and
                                                               observer.preview_resource["released"]):
                            raise RuntimeError("First crop did not release the native preview resource")
                        wait_guest(4)
                        report["between_crops"] = snapshot("between_crops")
                        report["first_crop"]["files"] = packaged.export_sd_tree(sd, middle)
                        check_shot(report["first_crop"], before, middle)
                        observe_next_shot()
                    observer = test_observer(args.out_dir)
                    capture_once()
                    session.eject_sd()
            finally:
                if observer:
                    observer.stop_requested.set()
                    observer.thread.join(timeout=35)
                    report["observations"] = observer.rows
                    report["observer_errors"] = observer.errors
                    report["native_preview_resource"] = observer.preview_resource
                    report["user_dmm_resource"] = observer.user_resource
                    report["private_preview_error"] = observer.preview_error
                    if args.trace_resources or args.native_preview_memory:
                        report["dmm_calls"] = observer.dmm_calls
                        report["dmm_summary"] = {
                            "scope": "capture-window" if args.trace_resources else (
                                "user-api-events-only" if args.user_preview_memory else "private-preview-call-window"),
                            "completed": len(observer.dmm_calls), "pending": len(observer.pending_dmm),
                            "unmatched_returns": observer.unmatched_dmm_returns,
                            "operations": dict(Counter(call["request"]["operation"]
                                                       for call in observer.dmm_calls)),
                            "backing_memory_ownership_verified": False}
                if remote:
                    remote.close()
                for name in ("serial.log", "driver.log"):
                    path = scratch / "run" / name
                    if path.is_file():
                        (args.out_dir / name).write_bytes(path.read_bytes())
                if codec_log.is_file():
                    shutil.copyfile(codec_log, args.out_dir / "codec.log")
                    report["codec_summary"] = summarize_codec_log(codec_log)
            report["files"] = packaged.export_sd_tree(sd, exported)
            for path in exported.rglob("*"):
                if (path.is_file() and path.suffix.upper() in (".JPG", ".ARW") and
                        not (before / path.relative_to(exported)).is_file()):
                    destination = args.out_dir / "capture" / path.relative_to(exported)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(path, destination)
            if report.get("main_yc_timeout"):
                raise TimeoutError(f"QEMU capture did not complete within {args.timeout}s; "
                                   f"{len(observer.rows)} encoding observations")

            check_shot(report, middle if args.repeat_crop else before, exported)
            if args.trace_strips:
                shots = [report["first_crop"], report] if args.repeat_crop else [report]
                chains = [shot["strip_chain"] for shot in shots]
                if args.trace_codec:
                    check_codec_strips(chains, report["codec_summary"])
                report["all_strips_clean"] = all(chain["clean_single_pass"] for chain in (
                    report["priming_capture"]["strip_chain"], *chains))
            if args.native_preview_memory and not (observer.preview_resource and
                                                    observer.preview_resource["released"]):
                raise RuntimeError("Private preview did not finish its native DMM resource lifecycle")
            if (args.probe_user_resources or args.user_preview_memory) and not (observer.user_resource and all(
                    observer.user_resource.get(key) for key in ("allocated", "released", "reply_freed"))):
                raise RuntimeError("User DMM probe did not complete allocation, close/free and reply release")
            report["result"] = "captured" if report.get("all_strips_clean", True) else "incomplete-strips"
    except Exception as error:
        report["result"] = "error"
        report["error"] = f"{type(error).__name__}: {error}"
        if report.get("observer_errors"):
            report["error"] = report["observer_errors"][0]
    finally:
        (args.out_dir / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items()
                      if key not in ("observations", "library_maps", "dmm_calls")}, indent=2))
    return 0 if report["result"] == "captured" else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--firmware-root", type=Path, required=True)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--bionz-root", type=Path, default=Path("/opt/bionz"))
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--crop", action="store_true")
    parser.add_argument("--crop-preview", action="store_true")
    parser.add_argument("--raw-jpeg", action="store_true")
    parser.add_argument("--native-wide", action="store_true",
                        help="Select stock L 16:9 in the guest menu and verify a stock RAW+JPEG pair first")
    parser.add_argument("--native-window", action="store_true",
                        help="Change the CCNR primary Q12 window, leaving full YC attributes untouched")
    parser.add_argument("--height-only", action="store_true",
                        help="Negative control: change output height without changing the CCNR input window")
    parser.add_argument("--repeat-crop", action="store_true",
                        help="Observe two individual crops without a virtual card remount between them")
    parser.add_argument("--trace-resources", action="store_true")
    parser.add_argument("--trace-capture-lifecycle", action="store_true",
                        help="Observe CCNR construction and writer callbacks without changing stock geometry")
    parser.add_argument("--trace-strips", action="store_true",
                        help="Observe stock JPEG strip driver inputs and CCNR retry boundaries")
    parser.add_argument("--keep-priming-card", action="store_true",
                        help="Keep the same virtual card mounted after the stock priming shot")
    parser.add_argument("--trace-codec", action="store_true",
                        help="Keep QEMU codec diagnostics for the test shot; temporary logs use /tmp")
    parser.add_argument("--native-preview-memory", action="store_true")
    parser.add_argument("--probe-user-resources", action="store_true")
    parser.add_argument("--user-preview-memory", action="store_true")
    parser.add_argument("--prime-capture", action="store_true")
    parser.add_argument("--timeout", type=float, default=600)
    args = parser.parse_args()
    if sys.platform != "linux":
        parser.error("Run inside the existing Linux analysis container; no camera transport is supported")
    if args.crop_preview and not args.crop:
        parser.error("--crop-preview requires --crop and is an incomplete offline experiment")
    if args.trace_capture_lifecycle and (args.crop or not args.raw_jpeg):
        parser.error("--trace-capture-lifecycle requires stock RAW+JPEG")
    if args.native_wide and not (args.raw_jpeg and args.prime_capture):
        parser.error("--native-wide requires --raw-jpeg --prime-capture")
    if args.trace_strips and not (args.raw_jpeg and args.prime_capture and (not args.crop or args.native_window)):
        parser.error("--trace-strips requires primed RAW+JPEG with stock or native-window geometry")
    if args.keep_priming_card and not args.trace_strips:
        parser.error("--keep-priming-card requires --trace-strips")
    if args.native_window and not (args.crop and args.raw_jpeg and args.prime_capture):
        parser.error("--native-window requires --crop --raw-jpeg --prime-capture")
    if args.height_only and (not args.native_window or not args.native_wide or args.crop_preview):
        parser.error("--height-only requires --native-window --native-wide without --crop-preview")
    if args.repeat_crop and (not args.native_window or args.height_only or args.user_preview_memory or
                             args.probe_user_resources or (args.crop_preview and not args.native_preview_memory)):
        parser.error("--repeat-crop requires --native-window and excludes diagnostic/borrowed preview resources")
    if args.native_preview_memory and not args.crop_preview:
        parser.error("--native-preview-memory requires --crop-preview")
    if args.probe_user_resources and not args.native_preview_memory:
        parser.error("--probe-user-resources requires --native-preview-memory")
    if args.user_preview_memory and (not args.native_preview_memory or args.probe_user_resources):
        parser.error("--user-preview-memory requires --native-preview-memory and excludes --probe-user-resources")
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    raise SystemExit(run(args))


if __name__ == "__main__":
    main()
