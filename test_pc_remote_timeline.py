import os
from pathlib import Path
import tempfile
import unittest

from integration.tools.pc_remote_timeline import Timeline, snapshot


class PCRemoteTimelineTests(unittest.TestCase):
    def test_detects_incomplete_pair_without_assuming_save_completion(self):
        with tempfile.TemporaryDirectory() as path:
            folder = Path(path)
            (folder / 'baseline.JPG').write_bytes(b'old')
            timeline = Timeline(snapshot(folder))
            (folder / 'temp.tmp').touch()
            (folder / 'directory.ARW').mkdir()
            if os.name != 'nt':
                (folder / 'link.JPG').symlink_to(folder / 'baseline.JPG')
            self.assertEqual(timeline.poll(snapshot(folder), 10), [])
            jpeg, raw = folder / 'new.JpG', folder / 'new.arw'
            jpeg.write_bytes(b'begin')
            raw.touch()
            self.assertEqual([event['event'] for event in timeline.poll(snapshot(folder), 100)], ['appeared'] * 2)
            jpeg.write_bytes(b'continues')
            self.assertEqual(timeline.poll(snapshot(folder), 900), [{'event': 'changed', 'name': jpeg.name, 'bytes': 9}])
            self.assertEqual(timeline.poll(snapshot(folder), 1899), [])
            self.assertEqual(timeline.poll(snapshot(folder), 1900), [
                {'event': 'size-and-mtime-stable-1s', 'name': jpeg.name, 'bytes': 9}])
            self.assertEqual(timeline.poll(snapshot(folder), 3000), [])
            self.assertEqual(set(timeline.pending), {raw.name})
            jpeg.write_bytes(b'late write')
            self.assertEqual(timeline.poll(snapshot(folder), 3100)[0]['event'], 'changed')
            self.assertEqual(len(timeline.poll({}, 3200)), 3)
            self.assertFalse(timeline.pending)
