"""Decode a bounded PSF2 failure-time receipt without accessing a camera."""

import argparse
import json
from pathlib import Path
import re
import struct


STAGES = ('input-range', 'metadata-overlap', 'raw-overlap', 'jpeg-overlap',
          'writable-vma', 'scratch-allocation', 'jpeg-stream', 'exif-size', 'output-capacity')


def decode_failure(data):
    if len(data) < 28 + 0xC0 + 0x6C + 16:
        raise ValueError('Truncated failure receipt')
    magic, info, exif, raw, segment, stage, raw_bytes = struct.unpack_from('<7I', data)
    end, maps_bytes, mem_bytes, status = struct.unpack_from('<4I', data, len(data) - 16)
    fixed = 28 + 0xC0 + 0x6C + raw_bytes
    if (magic != 0x32465350 or end != 0x32444E45 or segment >= 3 or
            stage not in range(1, 10) or raw_bytes != (0xC0 if raw else 0) or
            maps_bytes > 65536 or mem_bytes > 8192 or
            fixed + maps_bytes + mem_bytes + 16 != len(data) or
            status & ~0x707 or status & 7 not in (1, 2, 4) or (status >> 8) not in (1, 2, 4)):
        raise ValueError('Invalid or incomplete PSF2 receipt')
    descriptor = struct.unpack_from('<48I', data, 28)
    dimensions = struct.unpack_from('<4I', data, 28 + 0xC0 + 0x5C)
    maps = data[fixed:fixed + maps_bytes].decode('ascii')
    meminfo = data[fixed + maps_bytes:-16].decode('ascii')
    vmas = []
    for line in maps.splitlines():
        match = re.match(r'^([0-9a-f]+)-([0-9a-f]+) ([r-][w-][x-][ps])\s', line)
        if match:
            vmas.append((int(match[1], 16), int(match[2], 16), match[3]))
    segments = []
    for index in range(3):
        address, size = descriptor[36 + index * 4:38 + index * 4]
        payload_pages = (size + 4095) & ~4095
        padded = payload_pages if index == 1 else (size + 0x8000) & ~0x7FFF
        containing = [(start, end, permissions) for start, end, permissions in vmas
                      if start <= address < end]
        segments.append({
            'index': index, 'address': f'0x{address:08x}', 'bytes': size,
            'payload_pages': payload_pages, 'stock_padded_pages': padded,
            'vmas': [{'start': f'0x{start:08x}', 'end': f'0x{end:08x}', 'permissions': permissions}
                     for start, end, permissions in containing],
            'payload_pages_writable': any(permissions[:3] == 'rw-' and address + payload_pages <= end
                                          for _, end, permissions in containing),
            'stock_padding_writable': any(permissions[:3] == 'rw-' and address + padded <= end
                                          for _, end, permissions in containing),
        })
    return {'format': 'PSF2', 'stage': stage, 'reason': STAGES[stage - 1], 'segment': segment,
            'info_address': f'0x{info:08x}', 'exif_address': f'0x{exif:08x}',
            'raw_descriptor_address': f'0x{raw:08x}', 'exif_sizes': list(dimensions),
            'segments': segments, 'maps_status': status & 7, 'meminfo_status': status >> 8,
            'proc_status_values': {'1': 'complete', '2': 'unavailable-or-read-error', '4': 'size-limit'},
            'meminfo_kb': {name: int(value) for name, value in
                           re.findall(r'^(\w+):\s+(\d+) kB$', meminfo, re.MULTILINE)},
            'maps': maps, 'meminfo': meminfo, 'camera_accessed': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('receipt', type=Path)
    args = parser.parse_args()
    try:
        result = decode_failure(args.receipt.read_bytes())
    except (OSError, ValueError) as error:
        parser.exit(1, f'Failure receipt rejected: {error}\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
