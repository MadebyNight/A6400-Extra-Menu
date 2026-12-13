import errno
import os
from pathlib import Path
import tempfile
from threading import Thread
import time
import unittest
from unittest.mock import patch

from integration.tools.photo_scope_239_queue import ExportQueue


class ExportQueueTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.inputs = self.root / '原片'
        self.work = self.root / '工作 副本'
        self.inputs.mkdir()
        self.work.mkdir()
        self.jpeg, self.arw = self.pair('DSC001')
        self.target = self.work / 'DSC001.JPG.239.jpg'
        self.calls = []
        self.queue = ExportQueue(self.work, self.crop, self.verify)

    def pair(self, stem):
        jpeg = self.inputs / (stem + '.JPG')
        arw = self.inputs / (stem + '.ARW')
        jpeg.write_bytes(b'original')
        arw.write_bytes(b'raw')
        return jpeg, arw

    def crop(self, source_fp, output_fp, should_cancel):
        self.assertFalse(source_fp.writable())
        self.assertFalse(should_cancel())
        self.calls.append(Path(source_fp.name))
        output_fp.write(b'copy:' + source_fp.read())

    def verify(self, output_fp):
        self.assertFalse(output_fp.writable())
        self.assertEqual(output_fp.tell(), 0)
        self.assertEqual(output_fp.read(), b'copy:original')

    def ready(self, queue):
        self.assertTrue(queue.notify_committed(self.jpeg, self.arw))
        queue.set_state(idle=True, memory_ok=True, space_ok=True)

    def assert_originals(self):
        self.assertEqual(self.jpeg.read_bytes(), b'original')
        self.assertEqual(self.arw.read_bytes(), b'raw')

    def test_explicit_commit_idle_and_duplicate_events(self):
        self.pair('not-submitted')
        self.queue.set_state(idle=True, memory_ok=True, space_ok=True)
        self.assertIsNone(self.queue.run_one())
        self.assertTrue(self.queue.notify_committed(self.jpeg, self.arw))
        self.assertFalse(self.queue.notify_committed(self.jpeg, self.arw))
        self.assertIsNone(self.queue.run_one())
        self.assertEqual(self.calls, [])
        self.queue.set_state(idle=True)
        self.assertIsNone(self.queue.run_one())
        self.queue.set_state(memory_ok=True)
        self.assertIsNone(self.queue.run_one())
        self.queue.set_state(space_ok=True)
        self.assertEqual(self.queue.run_one(), self.target)
        self.assertFalse(self.queue.notify_committed(self.jpeg, self.arw))
        self.assertIsNone(self.queue.run_one())
        self.assertEqual(self.calls, [self.jpeg])
        self.assertEqual(list(self.work.iterdir()), [self.target])
        self.assertEqual(self.target.read_bytes(), b'copy:original')
        self.assert_originals()

    def test_unknown_resources_or_reinserted_card_require_fresh_checks(self):
        for field in ('idle', 'card_present', 'memory_ok', 'space_ok'):
            with self.assertRaises(TypeError):
                self.queue.set_state(**{field: 'no'})
        for attempt in range(2):
            if attempt:
                self.queue.set_state(card_present=False)
                self.queue.set_state(card_present=True)
            self.assertTrue(self.queue.notify_committed(self.jpeg, self.arw))
            self.queue.set_state(idle=True)
            self.assertIsNone(self.queue.run_one())
            self.queue.set_state(space_ok=True)
            self.assertIsNone(self.queue.run_one())
            self.queue.set_state(memory_ok=True)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.queue.run_one(), self.target)
        self.assert_originals()

    def test_success_notification_before_raw_visibility_cannot_arm_delayed_copy(self):
        jpeg = self.inputs / 'DSC00001.JPG'
        raw = jpeg.with_suffix('.ARW')
        jpeg.write_bytes(b'original')
        with self.assertRaises(FileNotFoundError):
            self.queue.notify_committed(jpeg, raw)
        raw.write_bytes(b'raw')
        self.queue.set_state(idle=True, memory_ok=True, space_ok=True)
        self.assertIsNone(self.queue.run_one())
        self.assertEqual(self.calls, [])
        self.assertTrue(self.queue.notify_committed(jpeg, raw))
        self.assertIsNone(self.queue.run_one())
        self.queue.set_state(idle=True, memory_ok=True, space_ok=True)
        self.assertEqual(self.queue.run_one(), self.work / 'DSC00001.JPG.239.jpg')
        self.assertEqual(self.calls, [jpeg])
        self.assertEqual(raw.read_bytes(), b'raw')
        self.assertEqual(jpeg.read_bytes(), b'original')

    def test_fifo_burst_full_including_active_and_latched_cancel(self):
        second = self.pair('DSC002')
        third = self.pair('DSC003')

        def burst(source, output, should_cancel):
            self.crop(source, output, should_cancel)
            if len(self.calls) == 1:
                self.assertIsNone(queue.run_one())
                self.assertFalse(queue.notify_committed(self.jpeg, self.arw))
                self.assertFalse(should_cancel())
                self.assertTrue(queue.notify_committed(*second))
                self.assertFalse(queue.notify_committed(*third))
                queue.set_state(idle=True, memory_ok=True, space_ok=True)
                self.assertTrue(should_cancel())

        queue = ExportQueue(self.work, burst, self.verify, capacity=2)
        self.ready(queue)
        self.assertIsNone(queue.run_one())
        self.assertEqual(list(self.work.iterdir()), [])
        self.assertEqual(queue.run_one(), self.target)
        self.assertIsNone(queue.run_one())
        queue.set_state(space_ok=True)
        self.assertEqual(queue.run_one(), self.work / 'DSC002.JPG.239.jpg')
        self.assertIsNone(queue.run_one())
        self.assertEqual(self.calls, [self.jpeg, self.jpeg, second[0]])
        self.assert_originals()

    def test_busy_during_verification_and_recovery(self):
        def verify(output):
            self.verify(output)
            if len(self.calls) == 1:
                queue.set_state(idle=False)

        queue = ExportQueue(self.work, self.crop, verify)
        self.ready(queue)
        self.assertIsNone(queue.run_one())
        self.assertIsNone(queue.run_one())
        self.assertEqual(list(self.work.iterdir()), [])
        queue.set_state(idle=True)
        self.assertEqual(queue.run_one(), self.target)

    def test_busy_pulse_from_another_thread_cannot_resume_old_attempt(self):
        def pulse():
            queue.set_state(idle=False)
            queue.set_state(idle=True)

        def interrupted(source, output, should_cancel):
            self.crop(source, output, should_cancel)
            worker = Thread(target=pulse, daemon=True)
            worker.start()
            worker.join(timeout=2)
            self.assertFalse(worker.is_alive())
            self.assertTrue(should_cancel())

        queue = ExportQueue(self.work, interrupted, self.verify)
        self.ready(queue)
        self.assertIsNone(queue.run_one())
        self.assertEqual(list(self.work.iterdir()), [])
        self.assert_originals()

    def test_card_loss_cancels_active_and_discards_old_events(self):
        def remove_card(source, output, should_cancel):
            self.crop(source, output, should_cancel)
            queue.set_state(card_present=False)
            self.assertTrue(should_cancel())
            raise InterruptedError('cancelled')

        queue = ExportQueue(self.work, remove_card, self.verify)
        self.ready(queue)
        self.assertTrue(queue.notify_committed(*self.pair('DSC002')))
        queue.set_state(idle=True, memory_ok=True, space_ok=True)
        self.assertIsNone(queue.run_one())
        self.assertFalse(queue.notify_committed('missing.JPG', 'missing.ARW'))
        queue.set_state(card_present=True, idle=True)
        self.assertIsNone(queue.run_one())
        self.assertEqual(self.calls, [self.jpeg])
        self.assertEqual(list(self.work.iterdir()), [])
        self.assert_originals()

    def test_resource_gates_block_before_crop_and_during_crop(self):
        def low_resources(source, output, should_cancel):
            self.crop(source, output, should_cancel)
            if len(self.calls) == 1:
                queue.set_state(memory_ok=False)
            if len(self.calls) == 2:
                queue.set_state(space_ok=False)

        queue = ExportQueue(self.work, low_resources, self.verify)
        self.ready(queue)
        queue.set_state(memory_ok=False, space_ok=False)
        self.assertIsNone(queue.run_one())
        queue.set_state(memory_ok=True)
        self.assertIsNone(queue.run_one())
        self.assertEqual(self.calls, [])
        for gate in ('space_ok', 'memory_ok'):
            queue.set_state(**{gate: True})
            self.assertIsNone(queue.run_one())
            self.assertEqual(list(self.work.iterdir()), [])
        queue.set_state(space_ok=True)
        self.assertEqual(queue.run_one(), self.target)
        self.assert_originals()

    def test_interruption_memory_and_flush_errors_never_publish(self):
        for error in (KeyboardInterrupt(), MemoryError(), OSError(errno.ENOSPC, 'full')):
            with self.subTest(error=error):
                def interrupted(source, output, should_cancel):
                    output.write(b'incomplete')
                    raise error

                queue = ExportQueue(self.work, interrupted, self.verify)
                self.ready(queue)
                with self.assertRaises(type(error)):
                    queue.run_one()
                self.assertEqual(list(self.work.iterdir()), [])
                self.assertIsNone(queue.run_one())
                self.assert_originals()
        self.ready(self.queue)
        with patch('os.fsync', side_effect=OSError(errno.ENOSPC, 'full')), self.assertRaises(OSError):
            self.queue.run_one()
        self.assertEqual(list(self.work.iterdir()), [])
        self.ready(self.queue)
        self.assertEqual(self.queue.run_one(), self.target)

    def test_failed_verification_and_abandoned_partial(self):
        stale = self.work / 'previous.partial'
        stale.write_bytes(b'untrusted')

        def invalid(output):
            raise ValueError('invalid copy')

        queue = ExportQueue(self.work, self.crop, invalid)
        self.ready(queue)
        with self.assertRaises(ValueError):
            queue.run_one()
        self.assertEqual(list(self.work.iterdir()), [stale])
        self.ready(self.queue)
        self.assertEqual(self.queue.run_one(), self.target)
        self.assertEqual(stale.read_bytes(), b'untrusted')
        self.assert_originals()

    def test_existing_target_and_racing_creator_never_overwritten(self):
        def competing_writer(output):
            self.verify(output)
            self.target.write_bytes(b'other')

        queue = ExportQueue(self.work, self.crop, competing_writer)
        self.ready(queue)
        with self.assertRaises(FileExistsError):
            queue.run_one()
        self.assertFalse(self.queue.notify_committed(self.jpeg, self.arw))
        self.assertEqual(self.target.read_bytes(), b'other')
        self.assertEqual(list(self.work.iterdir()), [self.target])
        self.assert_originals()

    def test_input_changes_in_queue_and_during_verification(self):
        for path in (self.jpeg, self.arw):
            with self.subTest(path=path):
                self.ready(self.queue)
                path.write_bytes(b'updated before crop')
                with self.assertRaises(ValueError):
                    self.queue.run_one()
                self.pair('DSC001')

                def changed(output):
                    self.verify(output)
                    path.write_bytes(b'updated after crop')

                queue = ExportQueue(self.work, self.crop, changed)
                self.ready(queue)
                with self.assertRaises(ValueError):
                    queue.run_one()
                self.assertEqual(path.read_bytes(), b'updated after crop')
                self.assertEqual(list(self.work.iterdir()), [])
                self.pair('DSC001')
        self.assertEqual(self.calls, [self.jpeg, self.jpeg])

    def test_same_size_rewrite_with_restored_mtime(self):
        def rewrite(source, output, should_cancel):
            self.crop(source, output, should_cancel)
            original = self.arw.stat()
            time.sleep(0.01)
            self.arw.write_bytes(b'new')
            os.utime(self.arw, ns=(original.st_atime_ns, original.st_mtime_ns))

        queue = ExportQueue(self.work, rewrite, self.verify)
        self.ready(queue)
        with self.assertRaises(ValueError):
            queue.run_one()
        self.assertEqual(self.arw.read_bytes(), b'new')
        self.assertEqual(list(self.work.iterdir()), [])

    def test_reject_missing_empty_mismatched_and_aliased_inputs(self):
        with self.assertRaises(ValueError):
            ExportQueue(self.work, self.crop, self.verify, capacity=0)
        with self.assertRaises(FileNotFoundError):
            self.queue.notify_committed(self.inputs / 'absent.jpg', self.inputs / 'absent.arw')
        with self.assertRaises(ValueError):
            self.queue.notify_committed(self.jpeg, self.inputs / 'other.ARW')
        with self.assertRaises(ValueError):
            ExportQueue(self.inputs, self.crop, self.verify).notify_committed(self.jpeg, self.arw)
        alias = self.inputs / 'DSC001.jpeg'
        os.link(self.arw, alias)
        with self.assertRaises(ValueError):
            self.queue.notify_committed(alias, self.arw)
        self.arw.write_bytes(b'')
        with self.assertRaises(ValueError):
            self.queue.notify_committed(self.jpeg, self.arw)
        self.assertEqual(list(self.work.iterdir()), [])

    @unittest.skipIf(os.name == 'nt', 'Windows 创建符号链接需要额外权限')
    def test_reject_links_and_dangling_target(self):
        linked = self.root / 'linked'
        linked.symlink_to(self.inputs, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.queue.notify_committed(linked / self.jpeg.name, linked / self.arw.name)
        alias = self.inputs / 'DSC001.jpeg'
        alias.symlink_to(self.jpeg)
        with self.assertRaises(ValueError):
            self.queue.notify_committed(alias, self.arw)
        self.target.symlink_to(self.root / 'missing')
        self.assertFalse(self.queue.notify_committed(self.jpeg, self.arw))
        self.assertTrue(self.target.is_symlink())
        self.assert_originals()
