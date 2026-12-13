import hashlib
import io
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from integration.tools import photo_scope_239_native_playback as playback


class NativePlaybackTests(unittest.TestCase):
    def test_layouts_preserve_the_pair_and_copy_bytes(self):
        files = {name: name.encode() for name in playback.FIXTURES}
        hashes = {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}
        with patch.dict(playback.FIXTURES, hashes), patch.object(
                Path, 'read_bytes', autospec=True, side_effect=lambda path: files[path.as_posix()]):
            for layout, target in playback.DESTINATIONS.items():
                result = playback.seed(layout, Path('.'))
                self.assertEqual(result, {playback.ORIGINAL: files[playback.ORIGINAL], playback.RAW: files[playback.RAW],
                                          target: files[playback.COPY]})
                self.assertEqual(len(result), 3)
            with patch.dict(playback.DESTINATIONS, unsafe=playback.ORIGINAL), self.assertRaises(ValueError):
                playback.seed('unsafe', Path('.'))

    def test_refuse_unrecognized_input_before_card_creation(self):
        with patch.object(Path, 'read_bytes', return_value=b'not a fixture'), self.assertRaises(ValueError):
            playback.seed('outside', Path('.'))

    def test_media_integrity_includes_raw_and_ignores_catalog_updates(self):
        initial = dict(playback.FIXTURES, **{'AVF_INFO/AVIN0001.BNP': 'old'})
        next_photo = 'DCIM/100MSDCF/DSC00002.JPG'
        final = {**initial, 'AVF_INFO/AVIN0001.BNP': 'new', next_photo: 'next'}
        self.assertEqual(playback.audit_media(initial, final), [next_photo])
        for name in playback.FIXTURES:
            with self.assertRaises(ValueError):
                playback.audit_media(initial, {**final, name: 'different'})
            with self.assertRaises(ValueError):
                playback.audit_media(initial, {key: value for key, value in final.items() if key != name})

    def test_no_extra_files_or_missing_shot(self):
        playback.verify_next_shot([], False)
        playback.verify_next_shot([playback.ORIGINAL], True)
        for names in ([], [playback.COPY], [playback.RAW], [playback.ORIGINAL, playback.COPY]):
            with self.assertRaises(RuntimeError):
                playback.verify_next_shot(names, True)
        with self.assertRaises(RuntimeError):
            playback.verify_next_shot([playback.ORIGINAL], False)

    def test_stock_still_accepts_mpo_but_not_wrong_size_or_broken_decode(self):
        for kind in ('JPEG', 'MPO'):
            photo = Mock(format=kind, size=(6000, 4000))
            self.assertEqual(playback.stock_size(photo), [6000, 4000])
            photo.load.assert_called_once()
            photo.load.side_effect = OSError('truncated')
            with self.assertRaises(OSError):
                playback.stock_size(photo)
        for kind, size in [('PNG', (6000, 4000)), ('MPO', (6000, 2512))]:
            with self.assertRaises(RuntimeError):
                playback.stock_size(Mock(format=kind, size=size))

    def test_reboot_and_kernel_errors_do_not_count_as_success(self):
        start = b'Machine: ARM-CXD900X0\n'
        playback.check_serial(start)
        for data in (b'', start * 2, start + b'Kernel panic', start + b'Entering exception monitor',
                     start + b'Unhandled fault:', start + b'Out of memory: Kill process'):
            with self.assertRaises(RuntimeError):
                playback.check_serial(data)

    def test_dark_live_frame_or_repair_prompt_stops_controls(self):
        blocked = dict(nonblack=35602, repair_prompt=True)
        dark = dict(nonblack=16420, repair_prompt=False)
        with self.assertRaises(RuntimeError):
            playback.check_screen(blocked)
        with self.assertRaises(RuntimeError):
            playback.check_screen(dark, live=True)
        playback.check_screen(dark)
        playback.check_screen(dict(nonblack=303851, repair_prompt=False), live=True)

    def test_each_catalog_confirmation_requires_its_exact_frame(self):
        labels = ['recover-item', 'check', 'recover-confirm', 'complete']
        self.assertEqual(list(playback.CATALOG_FRAMES), labels)
        self.assertEqual(len(set(playback.CATALOG_FRAMES.values())), len(labels))
        for count, unexpected in enumerate(labels + [None]):
            keys = []

            def screen(label):
                actual = playback.CATALOG_FRAMES.get(label)
                return dict(rgb_sha256='wrong' if unexpected == label else actual, nonblack=301000, repair_prompt=False)

            if unexpected:
                with self.assertRaisesRegex(RuntimeError, unexpected):
                    playback.stock_catalog(keys.append, screen, indexed=False)
                self.assertNotIn('shutter-half', keys)
            else:
                playback.stock_catalog(keys.append, screen, indexed=False)
                self.assertEqual(keys[-1], 'shutter-half')
            self.assertEqual(keys.count('center'), count)

    def test_indexed_confirmation_must_not_match_unindexed_case(self):
        for indexed in (False, True):
            keys = []
            frames = dict(playback.CATALOG_FRAMES)
            if not indexed:
                frames['recover-confirm'] = playback.INDEXED_CONFIRM
            with self.assertRaisesRegex(RuntimeError, 'recover-confirm'):
                playback.stock_catalog(keys.append, lambda label: {'rgb_sha256': frames[label]}, indexed)
            self.assertEqual(keys.count('center'), 2)

    def test_wide_screen_requires_both_borders_and_visible_content(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest('Pillow unavailable')

        def encoded(image):
            stream = io.BytesIO()
            image.save(stream, 'PNG')
            stream.seek(0)
            return stream

        reference = Image.new('RGB', (6000, 2512), 'red')
        reference.paste('green', (3000, 0, 6000, 2512))
        screen = Image.new('RGB', (640, 480))
        screen.paste(reference.resize((640, 358)), (0, 62))
        self.assertTrue(playback.inspect_screen(encoded(screen), encoded(reference))['wide_match'])
        for region in ((0, 0, 640, 62), (0, 420, 640, 480), (0, 62, 640, 420)):
            changed = screen.copy()
            changed.paste('white', region)
            self.assertFalse(playback.inspect_screen(encoded(changed), encoded(reference))['wide_match'])
        self.assertFalse(playback.inspect_screen(encoded(Image.new('RGB', screen.size)),
                                                 encoded(Image.new('RGB', reference.size)))['wide_match'])
