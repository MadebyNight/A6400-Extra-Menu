import unittest

from integration.tools import photo_scope_239_import_probe as probe


OBJECTS = probe.OBJECT_HEADER + ''.join(name + '  |  0 \n' for name in (
    'ObjPlayer', 'ObjMedia', 'ObjStillRecorder', 'ObjCamera'))
COMMAND = 'ObjIf Show List\nObjIf Show List\n'
MEMORY = '''MemTotal: 112544 kB
MemFree: 1076 kB
Cached: 56000 kB
SwapTotal: 0 kB
dmm is active.
Information on Units.
handle   type      status  alloc  open  rdv  serial  relation   address   size      extent
-----------------------------------------
0417     00000280  0002    01     01    00    01      00000018  202e0000  02000000  0028 < 0008
'''


def monitor(importer=False):
    instances = 'Rsrc Ins\nRsrc Ins\n'
    relations = 'Rsrc Rel\nRsrc Rel\n'
    names = OBJECTS + ('ObjImporter  |  0 \n' if importer else '')
    for number, managers in ((68, [51, 53]), (69, [51]), (70, [52]), (71, [51, 52, 53])):
        if number == 71 and not importer:
            continue
        row = f'[MWF] AcsrId = {number}, {number + 256:08X}\n'
        instances += row
        relations += row
        for manager in managers:
            relations += f'[MWF] -> MgrId = {manager}, {manager:08X}\n'
    for number in (51, 52, 53, 71):
        instances += f'[MWF] MgrId  = {number}, {number:08X}\n'
    return 'MWF>'.join((COMMAND + names, 'IMPORTER info\nIMPORTER info\n ??? IMPORTER\n',
                         instances, relations, COMMAND + names, 'quit\n'))


class ImportProbeTests(unittest.TestCase):
    def test_manager_71_is_not_accessor_71(self):
        result = probe.monitor(monitor())
        self.assertEqual(result['related_accessors'], {'68': 1, '69': 1, '70': 1, '71': 0})
        self.assertEqual(result['importer_instances'], [])
        self.assertEqual(result['managers'], 4)

    def test_unknown_command_does_not_prove_missing_object(self):
        result = probe.monitor(monitor(importer=True))
        self.assertEqual(result['importer_instances'], [0])
        self.assertEqual(result['related_accessors']['71'], 1)
        self.assertEqual(result['importer_command'], 'unrecognized')

    def test_ignore_neither_overflow_nor_partial_responses(self):
        text = monitor()
        for invalid in ('rc=1\nMON>MWF>', text[:-6], '###OVERFLOW###\n' + text,
                        text.replace(' ??? IMPORTER', 'OK'), text.replace('Rsrc Ins', 'Rsrc List'),
                        text.replace('ObjPlayer', 'ObjInbox', 1), text.replace('ObjCamera', 'ObjOther', 1)):
            with self.assertRaises(ValueError):
                probe.monitor(invalid)

    def test_resource_address_and_dependencies_must_match(self):
        text = monitor()
        for invalid in (text.replace('AcsrId = 68, 00000144', 'AcsrId = 68, 00000148', 1),
                        text.replace('-> MgrId = 51, 00000033', '-> MgrId = 51, 00000000'),
                        text.replace('[MWF] -> MgrId = 53, 00000035\n', ''),
                        text.replace('[MWF] MgrId  = 52, 00000034\n', ''),
                        text.replace('AcsrId = 70', 'AcsrId = 75')):
            with self.assertRaises(ValueError):
                probe.monitor(invalid)

    def test_duplicate_rows_cannot_hide_bad_relations(self):
        text = monitor()
        first = '[MWF] AcsrId = 68, 00000144\n'
        prefix = 'Rsrc Rel\nRsrc Rel\n'
        for invalid in (text.replace(prefix, prefix + first + '[MWF] -> MgrId = 52, 00000034\n'),
                        text.replace('00000144', '00000145'), text.replace('  |  0 ', '  |  0  0 ')):
            with self.assertRaises(ValueError):
                probe.monitor(invalid)

    def test_missing_separator_cannot_hide_first_unit(self):
        lines = MEMORY.splitlines()
        for invalid in (lines[:-2] + [lines[-1], lines[-1]], lines[:-3] + ['handle   type size'] + lines[-2:]):
            with self.assertRaises(ValueError):
                probe.memory('\n'.join(invalid))

    def test_cached_and_graphics_are_not_free_linux_memory(self):
        result = probe.memory(MEMORY)
        self.assertEqual(result['linux_kib'], {'MemTotal': 112544, 'MemFree': 1076, 'SwapTotal': 0})
        self.assertEqual(result['mode_units_seen'], [])

    def test_mode_sizes_do_not_use_same_numbered_parent_headers(self):
        for unit, size in [('0008125b', '00600000'), ('00081227', '00080000'), ('000003ab', '00001000'),
                           ('00081159', '01800000')]:
            row = f'0418  {unit}  0001  01  00  00  01  00000019  14200000  {size}  005f < 0005\n'
            self.assertEqual(probe.memory(MEMORY + row)['mode_units_seen'], [hex(int(unit, 16))])
            with self.assertRaises(ValueError):
                probe.memory(MEMORY + row.replace(size, '04800000'))

    def test_reject_duplicate_missing_or_malformed_memory_data(self):
        for text in (MEMORY + MEMORY, MEMORY.replace('1076', '999999'), MEMORY.replace('0417', 'zzzz'),
                     MEMORY.replace('00000280', '000002ba'), MEMORY.replace('02000000', '0200'),
                     MEMORY.replace('dmm is active.', ''), MEMORY + MEMORY.splitlines()[-1]):
            with self.assertRaises(ValueError):
                probe.memory(text)
