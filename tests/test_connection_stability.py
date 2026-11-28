"""No device operations: clock, bridge entry and both USB channels are fakes."""
from contextlib import contextmanager
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from recovery_tool.connection_stability import run
from recovery_tool.task_backend import CONNECTION_PAYLOAD_SHA256
from recovery_tool.windows_restore_io import WindowsRestoreBackend


class Clock:
    now = 0
    def monotonic(self):
        return self.now
    def sleep(self, seconds):
        self.now += seconds


class FakeBackend:
    def __init__(self, clock, *, expire=False, data_bad=None, control_bad=None, fail_entry=None):
        self.clock = clock
        self.expire = expire
        self.data_bad = data_bad or (lambda: False)
        self.control_bad = control_bad or (lambda: False)
        self.fail_entry = fail_entry or (lambda count: False)
        self.entries = 0
        self.session_start = None
        self.probes = 0
        self.closed = 0

    def connection_probe(self, **kwargs):
        self.probes += 1
        control = not self.control_bad()
        data = (self.session_start is not None and not self.data_bad() and
                (not self.expire or self.clock.now - self.session_start < 256))
        return {'control': {'status': 'READY' if control else 'MISSING', 'port': 'COM3'},
                'data': {'status': 'READY' if data else 'UNAVAILABLE',
                         'message': '512-byte probe result'}}

    @contextmanager
    def _transport(self, task, progress, *, force_bridge=False):
        assert force_bridge
        assert task['payload_sha256'] == CONNECTION_PAYLOAD_SHA256
        self.entries += 1
        if self.fail_entry(self.entries):
            raise OSError('entry failed')
        self.session_start = self.clock.now
        class Transport:
            def verify_product(self):
                return 'ILCE-7M4'
        try:
            yield Transport()
        finally:
            self.closed += 1


class ConnectionStabilityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.receipt = Path(self.tmp.name) / 'receipt.json'
        self.clock = Clock()
        self.events = []

    def check(self, backend, **kwargs):
        return run(backend, self.receipt, progress=self.events.append,
                   monotonic=self.clock.monotonic, sleep=self.clock.sleep, **kwargs)

    def test_five_minutes_healthy_no_per_poll_reset(self):
        backend = FakeBackend(self.clock)
        result = self.check(backend)
        self.assertEqual(result['status'], 'VERIFIED')
        self.assertEqual(result['elapsed_seconds'], 300)
        self.assertEqual(result['samples_count'], 61)
        self.assertEqual(backend.entries, 1)
        self.assertEqual(backend.closed, 1)
        self.assertEqual(json.loads(self.receipt.read_text())['status'], 'VERIFIED')
        self.assertTrue(result['normal_return_handled'])
        self.assertEqual(result['current_mode'], 'FASTBOOT')
        self.assertEqual(self.events[-1]['phase'], 'finished')

    def test_256_second_expiry_rebuilt_only_after_healthy_control(self):
        backend = FakeBackend(self.clock, expire=True)
        result = self.check(backend)
        self.assertEqual(result['status'], 'VERIFIED')
        self.assertEqual(result['expected_rebuilds'], 1)
        self.assertEqual(result['data_failures'], 0)
        self.assertEqual(backend.entries, 2)
        rebuilt = [row for row in result['samples'] if row['classification'] == 'expected_session_rebuild']
        self.assertEqual(len(rebuilt), 1)
        self.assertEqual(rebuilt[0]['session_age_seconds'], 260)

    def test_early_drop_can_recover_but_does_not_pass(self):
        backend = FakeBackend(self.clock, data_bad=lambda: self.clock.now == 30 and backend.entries == 1)
        result = self.check(backend)
        self.assertEqual(result['status'], 'INCOMPLETE')
        self.assertEqual(result['data_failures'], 1)
        self.assertEqual(result['expected_rebuilds'], 0)
        self.assertEqual(result['unexpected_recovery_attempts'], 1)
        self.assertEqual(result['current_mode'], 'FASTBOOT')

    def test_persistent_data_failure_cannot_reset_every_poll(self):
        backend = FakeBackend(self.clock, data_bad=lambda: self.clock.now >= 30)
        result = self.check(backend)
        self.assertEqual(result['status'], 'INCOMPLETE')
        self.assertEqual(result['unexpected_recovery_attempts'], 2)
        self.assertLessEqual(backend.entries, 4)  # One expected attempt per known-age session.
        self.assertEqual(result['expected_rebuilds'], 0)

    def test_expected_reentry_failure_is_anomaly_and_bounded(self):
        backend = FakeBackend(self.clock, expire=True, fail_entry=lambda count: count > 1)
        result = self.check(backend)
        self.assertEqual(result['status'], 'INCOMPLETE')
        self.assertEqual(result['expected_rebuilds'], 0)
        self.assertGreater(result['data_failures'], 0)
        self.assertEqual(backend.entries, 4)  # Initial, expiry, two unexpected attempts.
        self.assertTrue(any(e.get('traceback') for e in result['errors']))

    def test_usb1_loss_not_hidden_by_healthy_data(self):
        backend = FakeBackend(self.clock, control_bad=lambda: self.clock.now == 30)
        result = self.check(backend)
        self.assertEqual(result['status'], 'INCOMPLETE')
        self.assertEqual(result['usb1_failures'], 1)
        self.assertEqual(result['data_failures'], 0)
        self.assertEqual(backend.entries, 1)

    def test_both_channels_lost_never_reenter_without_usb1(self):
        backend = FakeBackend(self.clock, expire=True,
                              control_bad=lambda: self.clock.now >= 255)
        result = self.check(backend)
        self.assertGreater(result['usb1_failures'], 0)
        self.assertGreater(result['data_failures'], 0)
        self.assertEqual(result['expected_rebuilds'], 0)
        self.assertEqual(backend.entries, 1)

    def test_missing_initial_control_does_not_enter(self):
        backend = FakeBackend(self.clock, control_bad=lambda: True)
        result = self.check(backend)
        self.assertEqual(result['status'], 'INCOMPLETE')
        self.assertEqual(result['usb1_failures'], 1)
        self.assertEqual(backend.entries, 0)

    def test_cancel_stops_at_operation_boundary(self):
        backend = FakeBackend(self.clock)
        result = self.check(backend, stop_requested=lambda: self.clock.now >= 12)
        self.assertEqual(result['status'], 'CANCELLED')
        self.assertEqual(result['elapsed_seconds'], 12)
        self.assertEqual(backend.closed, 1)

    def test_cancel_before_initial_probe_issues_no_commands(self):
        backend = FakeBackend(self.clock)
        result = self.check(backend, stop_requested=lambda: True)
        self.assertEqual(result['status'], 'CANCELLED')
        self.assertEqual(backend.probes, 0)
        self.assertEqual(backend.entries, 0)

    def test_cancel_during_upload_waits_until_handle_closed(self):
        backend = FakeBackend(self.clock)
        original = backend._transport
        @contextmanager
        def uploading(task, progress, **kwargs):
            with original(task, progress, **kwargs) as transport:
                self.clock.sleep(14)
                yield transport
        backend._transport = uploading
        result = self.check(backend, stop_requested=lambda: self.clock.now >= 7)
        self.assertEqual(result['status'], 'CANCELLED')
        self.assertEqual(result['elapsed_seconds'], 14)
        self.assertEqual(backend.closed, 1)
        self.assertEqual(backend.probes, 1)  # No extra operation after cancellation.
        self.assertEqual(result['current_mode'], 'UNKNOWN')

    def test_progress_callback_failure_does_not_interrupt_check(self):
        backend = FakeBackend(self.clock)
        def broken(event):
            raise OSError('UI pipe closed')
        result = run(backend, self.receipt, progress=broken,
                     monotonic=self.clock.monotonic, sleep=self.clock.sleep)
        self.assertEqual(result['status'], 'VERIFIED')
        self.assertEqual(backend.closed, 1)

    def test_slow_probes_use_fixed_cadence_and_reentry_skips_missed_ticks(self):
        backend = FakeBackend(self.clock)
        starts = []
        original_probe = backend.connection_probe
        def slow_probe(**kwargs):
            starts.append(self.clock.now)
            result = original_probe(**kwargs)
            self.clock.sleep(2)
            return result
        backend.connection_probe = slow_probe
        self.check(backend, duration_seconds=32)
        sampling = starts[2:]  # Initial control and entry probe precede sampling.
        self.assertEqual(sampling[:5], [4, 9, 14, 19, 24])
        self.assertEqual(sampling[-1], 32)  # Final deadline is clamped.

        self.clock.now = 0
        starts.clear()
        backend = FakeBackend(self.clock,
                              data_bad=lambda: self.clock.now >= 24 and backend.entries == 1)
        original_probe = backend.connection_probe
        backend.connection_probe = slow_probe
        original_transport = backend._transport
        @contextmanager
        def slow_reentry(task, progress, **kwargs):
            with original_transport(task, progress, **kwargs) as transport:
                if backend.entries > 1:
                    self.clock.sleep(14)
                yield transport
        backend._transport = slow_reentry
        result = self.check(backend, duration_seconds=60)
        # Sample at24s ends26s;14s upload and2s reentry probe end42s.
        # Missed29/34/39 ticks are skipped; next scheduled sample is44s.
        self.assertEqual(starts, [0, 2, 4, 9, 14, 19, 24, 40, 44, 49, 54, 59])
        self.assertEqual(result['unexpected_recovery_attempts'], 1)
        self.assertEqual(result['status'], 'INCOMPLETE')

    def test_windows_method_validates_trusted_id_and_receipt_path(self):
        from recovery_tool import task_worker
        root = Path(self.tmp.name)
        stop = root / 'StabilityChecks' / ('a' * 32 + '.stop')
        backend = WindowsRestoreBackend()
        with patch.object(task_worker, 'APP_ROOT', root), \
             patch('recovery_tool.connection_stability.run', return_value={'status': 'VERIFIED'}) as runner:
            backend.connection_stability(stop, camera_model='ILCE-7RM5')
            self.assertEqual(runner.call_args.args[1], stop.with_suffix('.json'))
            self.assertEqual(runner.call_args.kwargs['camera_model'], 'ILCE-7RM5')
            for bad in (root / 'invalid.stop', stop.with_name('not-a-valid-id.stop')):
                with self.assertRaises(ValueError):
                    backend.connection_stability(bad)
            runner.assert_called_once()

    def test_worker_dispatch_passes_stop_path_without_normal_return(self):
        from recovery_tool import task_worker
        from unittest.mock import Mock
        backend = Mock()
        backend.connection_stability.return_value = {'status': 'VERIFIED', 'normal_return_handled': True}
        with patch.object(task_worker, 'send') as send, patch.object(task_worker, 'return_normal') as normal:
            task_worker.handle({'action': 'connection_stability', 'stop_file': 'trusted.stop',
                                'camera_model': 'ILCE-7RM5'}, backend)
        backend.connection_stability.assert_called_once()
        self.assertEqual(backend.connection_stability.call_args.args[0], 'trusted.stop')
        self.assertEqual(backend.connection_stability.call_args.kwargs['camera_model'], 'ILCE-7RM5')
        normal.assert_not_called()


if __name__ == '__main__':
    unittest.main()
