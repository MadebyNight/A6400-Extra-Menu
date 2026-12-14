"""Audit saved ILCE-6400 2.00 simulator snapshots without issuing import commands."""

import argparse
from collections import Counter
import json
from pathlib import Path
import re

if __package__:
    from . import photo_scope_239_native_playback as native
else:
    import photo_scope_239_native_playback as native


STAGES = ('live', 'folder', 'exit')
OBJECT_HEADER = 'Object Name              | Instance Index\n' + '-' * 72 + '\n'
RELATED = {68: [51, 53], 69: [51], 70: [52], 71: [51, 52, 53]}
EDIT_UNITS = {0x8125b: 6 << 20, 0x3ab: 4096}
STILL_UNITS = {0x81227: 512 << 10, 0x3ab: 4096, 0x81159: 24 << 20}
RESOURCE_ROW = re.compile(r'\[MWF\] (AcsrId|MgrId |-> MgrId) = (\d+), ([0-9A-F]{8})')


def objects(block):
    if not block.startswith(OBJECT_HEADER):
        raise ValueError('Missing object table')
    result = {}
    for line in block[len(OBJECT_HEADER):].splitlines():
        match = re.fullmatch(r'(Obj\w+) +\| +([0-9]+(?: +[0-9]+)*) *', line)
        if not match or match[1] in result:
            raise ValueError('Invalid object row')
        instances = [int(number) for number in match[2].split()]
        if len(instances) != len(set(instances)):
            raise ValueError('Repeated object instance')
        result[match[1]] = instances
    if not {'ObjPlayer', 'ObjCamera', 'ObjStillRecorder', 'ObjMedia'} <= result.keys():
        raise ValueError('Missing stock objects')
    return result


def resource_rows(block, command):
    lines = block.splitlines()
    if lines[:2] != [command, command]:
        raise ValueError('Missing command: ' + command)
    for line in lines[2:]:
        match = RESOURCE_ROW.fullmatch(line)
        if not match:
            raise ValueError('Incomplete resource table')
        yield match[1].strip(), int(match[2]), int(match[3], 16)


def resources(instances, relations):
    accessors = []
    managers = {}
    addresses = set()
    for kind, number, address in resource_rows(instances, 'Rsrc Ins'):
        if not address or address in addresses:
            raise ValueError('Null or duplicate resource instance')
        addresses.add(address)
        if kind == 'AcsrId' and not managers:
            accessors.append((number, address))
        elif kind == 'MgrId' and number not in managers:
            managers[number] = address
        else:
            raise ValueError('Unexpected resource instance')
    connected = {}
    for kind, number, address in resource_rows(relations, 'Rsrc Rel'):
        if kind == 'AcsrId':
            current = (number, address)
            if current in connected:
                raise ValueError('Repeated accessor in relation table')
            connected[current] = []
        elif kind == '-> MgrId' and connected and managers.get(number, 0) == address:
            connected[current].append(number)
        else:
            raise ValueError('Resource relation does not match instance')
    if accessors != list(connected) or not set(RELATED[71]) <= managers.keys():
        raise ValueError('Inconsistent resource tables')
    counts = Counter(number for number, address in accessors)
    if not all(counts[number] for number in (68, 69, 70)):
        raise ValueError('Missing resource controls')
    for (number, address), links in connected.items():
        if number in RELATED and links != RELATED[number]:
            raise ValueError('Unexpected importer resource mapping')
    return {'accessors': len(accessors), 'managers': len(managers),
            'related_accessors': {str(number): counts[number] for number in RELATED}}


def monitor(text):
    marker = 'ObjIf Show List\nObjIf Show List\n'
    if '###OVERFLOW###' in text or text.count(marker) != 2:
        raise ValueError('Missing or overflowed monitor sequence')
    blocks = text.split(marker, 1)[1].split('MWF>')
    if len(blocks) != 6 or blocks[-1].strip() != 'quit' or not blocks[4].startswith(marker):
        raise ValueError('Incomplete monitor sequence')
    before = objects(blocks[0])
    if objects(blocks[4][len(marker):]) != before:
        raise ValueError('Object list changed during sample')
    if blocks[1] != 'IMPORTER info\nIMPORTER info\n ??? IMPORTER\n':
        raise ValueError('Importer response needs separate review')
    result = resources(blocks[2], blocks[3])
    return dict(result, object_types=len(before), importer_instances=before.get('ObjImporter', []),
                inbox_instances=before.get('ObjInbox', []), importer_command='unrecognized')


def linux_memory(text):
    fields = {}
    for name in ('MemTotal', 'MemFree', 'SwapTotal'):
        rows = [line for line in text.splitlines() if line.startswith(name + ':')]
        if len(rows) != 1 or not re.fullmatch(rf'{name}: +[0-9]+ kB', rows[0]):
            raise ValueError('Missing, invalid or duplicate memory field: ' + name)
        fields[name] = int(rows[0].split()[1])
    if not fields['MemTotal'] or fields['MemFree'] > fields['MemTotal']:
        raise ValueError('Invalid memory snapshot')
    return fields


def memory(text):
    fields = linux_memory(text)
    if 'dmm is active.' not in text:
        raise ValueError('Invalid memory snapshot')
    sections = text.split('Information on Units.\n')
    if len(sections) != 2:
        raise ValueError('Expected one DMM unit table')
    rows = sections[1].splitlines()
    if (len(rows) < 3 or rows[0].split() != 'handle type status alloc open rdv serial relation address size extent'.split()
            or not re.fullmatch('-+', rows[1])):
        raise ValueError('Invalid unit table header')
    handles = {}
    for line in rows[2:]:
        parts = line.split()
        widths = (4, 8, 4, 2, 2, 2, 2, 8, 8, 8)
        if (tuple(map(len, parts[:10])) != widths or not re.fullmatch(r'[0-9a-fA-F]+', ''.join(parts[:10])) or
                not re.fullmatch(r'[0-9a-fA-F]{4}( < [0-9a-fA-F]{4})*', ' '.join(parts[10:]))):
            raise ValueError('Invalid unit row')
        handle, unit, size = (int(parts[index], 16) for index in (0, 1, 9))
        if handle in handles or size != (EDIT_UNITS | STILL_UNITS).get(unit, size):
            raise ValueError('Duplicate handle or unexpected unit size')
        handles[handle] = (unit, size)
    if (0x280, 32 << 20) not in handles.values():
        raise ValueError('Missing graphics control unit')
    return {'linux_kib': fields, 'handles': len(handles),
            'mode_units_seen': sorted(hex(unit) for unit, size in handles.values() if unit in EDIT_UNITS | STILL_UNITS)}


def audit(directory):
    report = json.loads((directory / 'report.json').read_text(encoding='utf-8'))
    if (report.get('result') != 'observed' or report.get('seed') != native.FIXTURES or
            any(report.get(flag) is not False for flag in ('module_loaded', 'camera_accessed', 'hardware_verified'))):
        raise ValueError('Not a completed stock simulator observation')
    native.check_serial((directory / 'serial.log').read_bytes())
    names = native.audit_media(native.FIXTURES, report['export'])
    if names != [native.DESTINATIONS['sibling']] or report['next'] != {'name': names[0], 'size': [6000, 4000]}:
        raise ValueError('Unexpected shot after playback')
    for tag in (*STAGES, 'shot'):
        metrics = report['screens'][tag]
        native.check_screen(metrics, live=True)
        if native.digest(directory / (tag + '.png')) != metrics['sha256']:
            raise ValueError('Screen digest mismatch: ' + tag)
    snapshots = {}
    for tag in STAGES:
        output = (directory / (tag + '-mwf.log')).read_text(encoding='utf-8')
        if len(output) != report['monitor'][tag + '-mwf']['length']:
            raise ValueError('Monitor length mismatch')
        snapshots[tag] = dict(monitor(output), **memory((directory / (tag + '-memory.log')).read_text(encoding='utf-8')))
    return {'snapshots': snapshots, 'next': report['next'], 'automatic_import_verified': False,
            'hardware_verified': False}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path, help='Saved stock simulator report, not a card image')
    print(json.dumps(audit(parser.parse_args().directory), indent=2))
