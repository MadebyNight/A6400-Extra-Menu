"""Verify a local copy of a PhotoScope239 one-shot diagnostic receipt."""

import argparse
import json
from pathlib import Path
import re


STAGES = ('jpeg-accepted', 'workspace-ready', 'main-parsed', 'all-parsed',
          'aliases-checked', 'mappings-ready', 'metadata-committed')
TRACE_PATH = '/tmp/photo239-443.once'
ARM_PATH = '/tmp_bt/mods/photo239-443.arm'


def checksum(data):
    value = 0x811c9dc5
    for byte in data:
        value = ((value ^ byte) * 0x01000193) & 0xffffffff
    return f'{value:08x}'.encode()


def blank_receipt(ticket):
    if not re.fullmatch(b'[0-9a-f]{8}', ticket) or ticket == b'00000000':
        raise ValueError('Invalid ticket')
    header = b'P2390001' + ticket + b'0' * 24
    return (header + checksum(header)).ljust(4096, b'\0')


def decode_trace(data, ticket=None):
    if len(data) != 4096:
        raise ValueError('Expected a 4096-byte trace')
    identity = data[8:16]
    if data[:512] != blank_receipt(identity)[:512] or ticket is not None and ticket != identity:
        raise ValueError('Invalid trace header or ticket')
    records = []
    result = {'ticket': identity.decode(), 'records': records, 'status': 'unused'}
    for slot, stage in enumerate(STAGES, 1):
        offset = slot * 512
        if not any(data[offset:]):
            break
        record = data[offset:offset + 48]
        if (result['status'] == 'rejected' or any(data[offset + 48:offset + 512]) or
                record[:16] != data[:16] or not re.fullmatch(b'[0-9a-f]{32}', record[16:]) or
                record[40:] != checksum(record[:40])):
            result.update(status='invalid-tail', invalid_slot=slot)
            break
        sequence, elapsed, free_kib = (int(record[index:index + 8], 16) for index in (16, 24, 32))
        failed = bool(sequence & 0x80000000)
        if ((sequence & 0x7fffffff) != slot or free_kib > 112544 or
                (records and elapsed < records[-1]['elapsed_ms']) or failed and slot in (1, 7)):
            result.update(status='invalid-tail', invalid_slot=slot)
            break
        records.append({'slot': slot, 'stage': 'rejected' if failed else stage,
                        'elapsed_ms': elapsed, 'last_free_kib': free_kib})
        result['status'] = 'rejected' if failed else 'partial'
    if len(records) == len(STAGES):
        result['status'] = 'committed'
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('receipt', type=Path)
    parser.add_argument('--ticket')
    args = parser.parse_args()
    try:
        with args.receipt.open('rb') as stream:
            result = decode_trace(stream.read(4097), args.ticket.encode() if args.ticket else None)
    except (OSError, ValueError) as error:
        parser.exit(1, f'Trace rejected: {error}\n')
    print(json.dumps(result, indent=2))
    return int(result['status'] != 'committed')


if __name__ == '__main__':
    raise SystemExit(main())
