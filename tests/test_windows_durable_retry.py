"""Windows-only metadata retries never repeat device work or mask full disks."""
import ctypes
from contextlib import ExitStack
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from recovery_tool import durable_file


class WindowsRenameRetryTests(unittest.TestCase):
    def run_rename(self, responses, error=5, observer=None):
        move = Mock(side_effect=responses)
        events = []
        native_error = PermissionError(13, 'Access denied')
        native_error.winerror = error
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            source, target = Path(tmp) / 'journal.json.tmp', Path(tmp) / 'journal.json'
            source.write_text('new'); target.write_text('old')
            stack.enter_context(patch.object(durable_file, 'os', SimpleNamespace(name='nt')))
            stack.enter_context(patch.object(ctypes, 'WinDLL', return_value=SimpleNamespace(MoveFileExW=move), create=True))
            stack.enter_context(patch.object(ctypes, 'get_last_error', return_value=error, create=True))
            winerror = stack.enter_context(patch.object(ctypes, 'WinError', return_value=native_error, create=True))
            sleep = stack.enter_context(patch.object(durable_file.time, 'sleep'))
            stack.enter_context(patch.object(durable_file, 'windows_io_observer', observer or events.append))
            try:
                durable_file.durable_replace(source, target)
                caught = None
            except OSError as exc:
                caught = exc
            self.assertEqual(source.read_text(), 'new')  # Mock never mutates files.
            self.assertEqual(target.read_text(), 'old')
            return move, events, sleep, winerror, caught

    def test_transient_lock_recovers_without_recreating_or_rewriting_source(self):
        for code in (5, 32, 33):
            with self.subTest(code=code):
                move, events, sleep, winerror, caught = self.run_rename([0, 0, 1], code)
                self.assertIsNone(caught)
                self.assertEqual(move.call_count, 3)
                self.assertEqual(sleep.call_count, 2)
                self.assertEqual([e['stage'] for e in events],
                                 ['windows_file_retry', 'windows_file_retry', 'windows_file_retry_recovered'])
                self.assertEqual(events[-1]['attempt'], 3)
                self.assertIsInstance(events[0]['free_bytes'], int)
                winerror.assert_not_called()
                self.assertTrue(all(c == move.call_args_list[0] for c in move.call_args_list))

    def test_persistent_access_denial_stops_with_paths_and_native_code(self):
        move, events, sleep, winerror, exc = self.run_rename([0] * 7)
        self.assertEqual(move.call_count, 7)
        self.assertEqual(sleep.call_count, 6)
        self.assertEqual(exc.winerror, 5)
        self.assertTrue(exc.filename.endswith('journal.json.tmp'))
        self.assertTrue(exc.filename2.endswith('journal.json'))
        self.assertEqual(exc.operation, 'MoveFileExW')
        self.assertEqual(exc.io_details, events[-1])
        self.assertEqual(events[-1]['stage'], 'windows_file_error')

    def test_disk_full_is_not_retried_as_a_lock(self):
        move, events, sleep, _, exc = self.run_rename([0], 112)
        self.assertEqual(move.call_count, 1)
        self.assertEqual(exc.winerror, 112)
        sleep.assert_not_called()
        self.assertEqual(events[0]['winerror'], 112)

    def test_broken_diagnostics_cannot_abort_a_successful_retry(self):
        def broken(event):
            raise RuntimeError('logging failure')
        move, _, _, _, exc = self.run_rename([0, 1], observer=broken)
        self.assertIsNone(exc)
        self.assertEqual(move.call_count, 2)
