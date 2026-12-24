"""Fake transport tests only. Running this file never enumerates USB."""
from array import array
import io
import json
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from recovery_tool import m3_native as n


PROFILE = n.PackageProfile("3.00", 140, 10)

U = n.SonyUpdaterCamera


def response(command, body=b'', error=U.ERR_OK):
    return U.PacketHeader.pack(bodySize=len(body), protocolVersion=U.protocolVersion,
                               commandId=command, responseId=error, sequenceNumber=0) + body


def status(window, value):
    return U.WriteResponse.pack(windowSize=window, numStatus=1) + U.WriteResponseStatus.pack(code=value)


class Log:
    def __init__(self):
        self.rows = []

    def emit(self, phase, **fields):
        self.rows.append(dict(phase=phase, **fields))


class FakeTransport:
    def __init__(self, steps, log):
        self.steps, self.calls, self.log = list(steps), [], log

    def configure_updater(self, limits):
        self.limits = limits

    def sendSonyExtCommand(self, cmd, data, bufferSize):
        header = U.PacketHeader.unpack(data)
        body = data[U.PacketHeader.size:]
        assert self.log.rows[-1]['phase'] == 'before_command'
        assert self.log.rows[-1]['command'] == header.commandId
        self.calls.append((header.commandId, body, bufferSize))
        expected, result = self.steps.pop(0)
        if expected != header.commandId:
            raise AssertionError((expected, header.commandId))
        if isinstance(result, Exception):
            raise result
        return response(header.commandId, result) if bufferSize else b''


class NativeClientTests(unittest.TestCase):
    @staticmethod
    def csw(status=0, residue=0, tag=0, signature=b'USBS'):
        return struct.pack('<4sIIB', signature, tag, residue, status)

    @staticmethod
    def stall():
        return n.USBError('pipe', error_code=-9, errno=32)

    def scripted_bbb(self, reads, fail_write=None):
        events, log = [], Log()
        def write(ep, data, timeout):
            events.append(('cbw', data[12], data[15]) if data.startswith(b'USBC') else ('out', len(data)))
            if fail_write:
                raise fail_write
            return len(data)
        def read(ep, size, timeout):
            events.append(('in', size))
            data = reads.pop(0)
            if isinstance(data, Exception):
                raise data
            return array('B', data)
        raw = SimpleNamespace(write=write, read=read, clear_halt=lambda ep: events.append(('clear', ep)))
        interface = [SimpleNamespace(bmAttributes=2, bEndpointAddress=ep) for ep in (2, 0x81)]
        driver = n.StrictBbbDriver(n.Backend(raw, interface, log))
        device = n.BoundedMscDevice(driver, log, sleep=lambda delay: events.append(('sleep', delay)))
        return device, events, log

    def test_stalled_data_in_consumes_csw_then_busy_sense_before_read_poll(self):
        busy = bytearray(18)
        busy[2], busy[12], busy[13] = n.BoundedMscDevice.MSC_SENSE_DeviceBusy
        reads = [self.csw(), self.stall(), self.csw(1, 512), busy, self.csw(), b'answer', self.csw()]
        dev, events, log = self.scripted_bbb(reads)
        self.assertEqual(dev.sendSonyExtCommand(0, bytes(32), 512), b'answer')
        self.assertEqual(events, [
            ('cbw', 0, 0x7a), ('out', 32), ('in', 13), ('sleep', .07),
            ('cbw', 128, 0x7a), ('in', 512), ('clear', 0x81), ('in', 13),
            ('cbw', 128, 3), ('in', 18), ('in', 13), ('sleep', .1),
            ('cbw', 128, 0x7a), ('in', 512), ('in', 13)])
        self.assertFalse(reads)
        self.assertIn('msc_stall_csw', [r['phase'] for r in log.rows])

    def test_bad_or_success_csw_after_data_stall_never_repolls(self):
        for csw in (self.csw(), self.csw(2), self.csw(1, tag=1), self.csw(1, 513),
                    self.csw(1, signature=b'bad!'), b'short'):
            with self.subTest(csw=csw):
                dev, events, _ = self.scripted_bbb([self.csw(), self.stall(), csw])
                with self.assertRaises(n.ProtocolError):
                    dev.sendSonyExtCommand(0, bytes(32), 512)
                self.assertEqual(events[-2:], [('clear', 0x81), ('in', 13)])

    def test_stall_then_sense_ok_or_sense_stall_aborts(self):
        for sense, failure in ((bytes(18), n.ProtocolError), (self.stall(), n.USBError)):
            dev, events, _ = self.scripted_bbb([self.csw(), self.stall(), self.csw(1), sense, self.csw()])
            with self.assertRaises(failure):
                dev.sendSonyExtCommand(0, bytes(32), 512)
            self.assertEqual(events.count(('clear', 0x81)), 1)
            self.assertEqual(events.count(('cbw', 128, 3)), 1)
            self.assertEqual(events.count(('cbw', 128, 0x7a)), 1)

    def test_csw_stall_other_errors_and_out_stall_never_clear_halt(self):
        for reads, write_error in (
            ([self.csw(), b'data', self.stall()], None),
            ([self.csw(), n.USBError('timeout', error_code=-7, errno=60)], None),
            ([self.csw(), n.USBError('only errno', error_code=-1, errno=32)], None),
            ([self.csw(), n.USBError('only backend', error_code=-9, errno=13)], None),
            ([], self.stall())):
            dev, events, _ = self.scripted_bbb(reads, write_error)
            with self.assertRaises(n.USBError):
                dev.sendSonyExtCommand(0, bytes(32), 512)
            self.assertNotIn(('clear', 0x81), events)
            self.assertEqual(events.count(('cbw', 0, 0x7a)), 1)

    def test_init_overrides_fallback_response_delay(self):
        dev, events, _ = self.scripted_bbb([self.csw(), b'data', self.csw()])
        dev.configure_updater(U.InitResponse.unpack(struct.pack('<5I', 65536, 512, 10000, 30, 125)))
        dev.sendSonyExtCommand(0, bytes(32), 512)
        self.assertEqual([e for e in events if e[0] == 'sleep'], [('sleep', .125)])

    def client(self, steps):
        log = Log()
        device = FakeTransport(steps, log)
        return n.Client(device, log, profile=PROFILE, sleep=lambda _: None), device, log

    def path(self, directory, data):
        path = Path(directory) / 'test.dat'
        path.write_bytes(bytes(PROFILE.fdat_offset) + data)
        return path

    def test_guard_early_ok_then_query(self):
        c, d, log = self.client([(U.CMD_CHK_GUARD, status(3, U.STAT_BUSY)),
                                 (U.CMD_CHK_GUARD, status(99, U.STAT_OK)),
                                 (U.CMD_QUERY_VERSION, struct.pack('<4H', 0, 0, 0, 3))])
        with tempfile.TemporaryDirectory() as directory:
            c.guard(self.path(directory, b'0123456789'), size=10)
        self.assertTrue(c.guard_passed)
        self.assertEqual(c.versions, ('0.00', '3.00'))
        self.assertEqual(len(d.calls), 3)
        self.assertEqual(d.calls[1][1][8:], b'012')
        self.assertEqual(struct.unpack('<2I', d.calls[1][1][:8]), (2, 7))

    def test_padded_guard_and_init_frame_limits(self):
        for window in (65496, 65536, 30000):
            with self.subTest(window=window):
                c, d, log = self.client([
                    (U.CMD_INIT, struct.pack('<5I', 65536, 512, 10000, 30, 70)),
                    (U.CMD_CHK_GUARD, status(window, U.STAT_BUSY) + bytes(2)),
                    (U.CMD_CHK_GUARD, status(0, U.STAT_OK) + bytes(2))])
                delays = []
                c.sleep = delays.append
                c.init()
                region = n.Region(io.BytesIO(bytes(70000)), 0, 70000)
                count = c.stream(U.CMD_CHK_GUARD, region, 70000, guard=True)
                self.assertEqual(count, min(65496, window))
                self.assertEqual(len(d.calls[-1][1]) + U.PacketHeader.size, count + 40)
                self.assertEqual(delays, [.03, .1, .03])
                rows = [r for r in log.rows if r['phase'] == 'write_response_layout']
                self.assertEqual(len(rows), 2)
                self.assertEqual((rows[0]['window'], rows[0]['num_status'], rows[0]['body_bytes'],
                                  rows[0]['trailing_bytes'], rows[0]['trailing_zero']),
                                 (window, 1, 12, 2, True))
                with self.assertRaisesRegex(n.ProtocolError, 'INIT packet limit'):
                    c.command(U.CMD_WRITE_FIRM, bytes(65505))
                self.assertEqual(len(d.calls), 3)

    def test_nonzero_alignment_padding_preserves_native_version_rejection(self):
        body = status(0, U.STAT_INVALID_VERSION) + b'\xa5\x5a'
        c, d, log = self.client([(U.CMD_CHK_GUARD, body)])
        with self.assertRaisesRegex(n.ProtocolError, '0x142'):
            c.stream(U.CMD_CHK_GUARD, n.Region(io.BytesIO(b'1'), 0, 1), 1, guard=True)
        self.assertEqual(log.rows[-1]['phase'], 'guard_progress')
        self.assertEqual(log.rows[-1]['status'], [U.STAT_INVALID_VERSION])
        self.assertEqual(len(d.calls), 1)

    def test_bad_padding_or_count_logs_layout_before_stop(self):
        packed = status(100, U.STAT_BUSY)
        for body in (packed[:-1], packed + b'\0', packed + bytes(4),
                     struct.pack('<II', 100, 0) + bytes(4), struct.pack('<II', 100, 65),
                     struct.pack('<IIHH', 100, 2, 2, 0) + bytes(2)):
            with self.subTest(length=len(body)):
                c, d, log = self.client([(U.CMD_CHK_GUARD, body)])
                with self.assertRaisesRegex(n.ProtocolError, 'Invalid write status'):
                    c.stream(U.CMD_CHK_GUARD, n.Region(io.BytesIO(b'1'), 0, 1), 1, guard=True)
                self.assertEqual(log.rows[-1]['phase'], 'write_response_layout')
                self.assertEqual(log.rows[-1]['body_bytes'], len(body))
                self.assertEqual(len(d.calls), 1)

    def test_init_timing_applied_to_msc_response_and_timeout(self):
        events = []
        backend = n.Backend(None, None, Log())
        driver = SimpleNamespace(backend=backend,
            sendWriteCommand=lambda *args: events.append('write') or n.MSC_SENSE_OK,
            sendReadCommand=lambda *args: events.append('read') or (n.MSC_SENSE_OK, b'answer'))
        device = n.BoundedMscDevice(driver, Log(), sleep=events.append)
        self.assertEqual(backend.timeout_ms, 10000)
        device.configure_updater(U.InitResponse.unpack(struct.pack('<5I', 65536, 512, 12000, 30, 70)))
        self.assertEqual(backend.timeout_ms, 12000)
        self.assertEqual(device.sendSonyExtCommand(0, b'packet', 512), b'answer')
        self.assertEqual(events, ['write', .07, 'read'])
        events.clear()
        device.sendSonyExtCommand(0, b'packet', 0)
        self.assertEqual(events, ['write'])

    def test_init_response_limit_and_rejected_timing(self):
        c, d, _ = self.client([(U.CMD_INIT, struct.pack('<5I', 65536, 128, 10000, 30, 70)),
                               (U.CMD_GET_STATE, struct.pack('<H', 256))])
        c.init()
        self.assertEqual(c.state(), 256)
        self.assertEqual(d.calls[-1][-1], 128)
        for limits in [(40, 512, 10000, 30, 70), (65536, 512, 0xffffffff, 30, 70)]:
            c, d, _ = self.client([(U.CMD_INIT, struct.pack('<5I', *limits))])
            with self.assertRaisesRegex(n.ProtocolError, 'INIT'):
                c.init()

    def test_variable_windows_busy_after_last_chunk_then_complete(self):
        c, d, log = self.client([(U.CMD_WRITE_FIRM, status(2, U.STAT_BUSY)),
                                 (U.CMD_WRITE_FIRM, status(3, U.STAT_BUSY)),
                                 (U.CMD_WRITE_FIRM, status(100, U.STAT_BUSY)),
                                 (U.CMD_WRITE_FIRM, status(100, U.STAT_BUSY)),
                                 (U.CMD_WRITE_FIRM, status(100, U.STAT_BUSY)),
                                 (U.CMD_WRITE_FIRM, status(0, U.STAT_OK)),
                                 (U.CMD_COMPLETE, b'')])
        c.guard_passed, c.versions = True, ('0.00', '3.00')
        with tempfile.TemporaryDirectory() as directory:
            c.transfer(self.path(directory, b'abcdefghij'), 0x03e2, size=10)
        writes = [body for command, body, _ in d.calls if command == U.CMD_WRITE_FIRM]
        self.assertEqual([body[8:] for body in writes], [b'', b'ab', b'cde', b'fghij', b'', b''])
        self.assertEqual([struct.unpack('<2I', body[:8]) for body in writes],
                         [(1, 10), (2, 8), (3, 5), (4, 0), (5, 0), (6, 0)])
        self.assertEqual(d.calls[-1], (U.CMD_COMPLETE, b'', 0))
        phases = [row['phase'] for row in log.rows]
        self.assertLess(phases.index('native_payload_camera_okay'), phases.index('complete_sent'))

    def test_premature_ok_transfer_never_complete(self):
        c, d, _ = self.client([(U.CMD_WRITE_FIRM, status(10, U.STAT_OK))])
        c.guard_passed, c.versions = True, ('0.00', '3.00')
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(n.ProtocolError, 'Premature'):
                c.transfer(self.path(directory, b'123'), 0x03e2, size=3)
        self.assertEqual([x[0] for x in d.calls], [U.CMD_WRITE_FIRM])

    def test_disconnect_no_retry_no_complete(self):
        c, d, _ = self.client([(U.CMD_WRITE_FIRM, status(10, U.STAT_BUSY)),
                               (U.CMD_WRITE_FIRM, OSError('disconnect'))])
        c.guard_passed, c.versions = True, ('0.00', '3.00')
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(OSError):
                c.transfer(self.path(directory, b'123'), 0x03e2, size=3)
        self.assertEqual([x[0] for x in d.calls], [U.CMD_WRITE_FIRM, U.CMD_WRITE_FIRM])

    def test_bad_guard_status_never_sets_permission(self):
        c, d, _ = self.client([(U.CMD_CHK_GUARD, status(0, U.STAT_INVALID_VERSION))])
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(n.ProtocolError):
                c.guard(self.path(directory, b'123'), size=3)
        self.assertFalse(c.guard_passed)
        self.assertEqual(len(d.calls), 1)

    def test_failed_recheck_cannot_reuse_old_guard_or_version(self):
        c, d, _ = self.client([(U.CMD_CHK_GUARD, status(0, U.STAT_OK)),
                               (U.CMD_QUERY_VERSION, OSError('disconnect'))])
        c.guard_passed, c.versions = True, ('0.00', '3.00')
        with tempfile.TemporaryDirectory() as directory:
            path = self.path(directory, b'123')
            with self.assertRaises(OSError):
                c.guard(path, size=3)
            self.assertFalse(c.guard_passed)
            self.assertIsNone(c.versions)
            with self.assertRaises(n.ProtocolError):
                c.transfer(path, 0x03e2, size=3)
        self.assertEqual(len(d.calls), 2)

    def test_zero_progress_is_bounded(self):
        c, d, _ = self.client([(U.CMD_WRITE_FIRM, status(0, U.STAT_BUSY))] * 101)
        with self.assertRaisesRegex(n.ProtocolError, 'No negotiated'):
            c.stream(U.CMD_WRITE_FIRM, n.Region(io.BytesIO(b'123'), 0, 3), 3)
        self.assertEqual(len(d.calls), 100)

    def test_window_cap_and_truncated_status(self):
        for body in [status(n.MAX_WINDOW+1, U.STAT_BUSY), b'123',
                     U.WriteResponse.pack(windowSize=1, numStatus=5)]:
            with self.subTest(body_length=len(body)):
                c, d, _ = self.client([(U.CMD_WRITE_FIRM, body)])
                with self.assertRaises(n.ProtocolError):
                    c.stream(U.CMD_WRITE_FIRM, n.Region(io.BytesIO(b'123'), 0, 3), 3)

    def test_transfer_gates_before_any_usb(self):
        for product, guard, versions in [(0x0c02, True, ('0.00', '3.00')),
                                          (0x03e2, False, ('0.00', '3.00')),
                                          (0x03e2, True, ('3.01', '3.00')),
                                          (0x03e2, True, ('0.00', '3.10'))]:
            c, d, _ = self.client([])
            c.guard_passed, c.versions = guard, versions
            with self.assertRaises(n.ProtocolError):
                c.transfer('does-not-exist', product)
            self.assertEqual(d.calls, [])

    def test_short_region_prevents_second_write(self):
        c, d, _ = self.client([(U.CMD_WRITE_FIRM, status(10, U.STAT_BUSY))])
        with self.assertRaisesRegex(n.ProtocolError, 'Truncated'):
            c.stream(U.CMD_WRITE_FIRM, n.Region(io.BytesIO(b'12'), 0, 3), 3)
        self.assertEqual(len(d.calls), 1)

    def test_deadline_stops_busy_after_payload(self):
        c, d, _ = self.client([(U.CMD_WRITE_FIRM, status(1, U.STAT_BUSY))] * 10)
        now = [0]
        c.clock = lambda: now[0]
        c.sleep = lambda _: now.__setitem__(0, now[0] + 1)
        with self.assertRaises(TimeoutError):
            c.stream(U.CMD_WRITE_FIRM, n.Region(io.BytesIO(b'1'), 0, 1), 1, deadline_seconds=2)
        self.assertNotIn(U.CMD_COMPLETE, [x[0] for x in d.calls])

    def test_msc_busy_write_not_retried(self):
        class Driver:
            count = 0
            def sendWriteCommand(self, command, data):
                self.count += 1
                return n.BoundedMscDevice.MSC_SENSE_DeviceBusy
        driver = Driver()
        dev = n.BoundedMscDevice(driver, Log())
        with self.assertRaises(Exception):
            dev.sendSonyExtCommand(0, b'123', 512)
        self.assertEqual(driver.count, 1)

    def test_final_poll_retries_same_40_bytes_only_then_advances_and_completes_once(self):
        log, driver = Log(), Mock()
        ok, busy = n.MSC_SENSE_OK, n.BoundedMscDevice.MSC_SENSE_DeviceBusy
        driver.sendWriteCommand.side_effect = [ok, ok, busy, busy, ok, ok, ok]
        driver.sendReadCommand.side_effect = [
            (ok, response(U.CMD_WRITE_FIRM, status(3, code)))
            for code in (U.STAT_BUSY, U.STAT_BUSY, U.STAT_BUSY, U.STAT_OK)]
        delays = []
        dev = n.BoundedMscDevice(driver, log, sleep=lambda _: None)
        client = n.Client(dev, log, profile=PROFILE, sleep=delays.append)
        client.guard_passed, client.versions = True, ('0.00', '3.00')
        with tempfile.TemporaryDirectory() as directory:
            client.transfer(self.path(directory, b'abc'), 0x03e2, size=3)
        packets = [call.args[1] for call in driver.sendWriteCommand.call_args_list]
        self.assertEqual([len(packet) for packet in packets], [40, 43, 40, 40, 40, 40, 32])
        self.assertEqual(packets[2:5], [packets[2]] * 3)
        self.assertEqual(packets[2][32:], struct.pack('<II', 3, 0))
        self.assertEqual(packets[5][32:], struct.pack('<II', 4, 0))
        self.assertEqual([U.PacketHeader.unpack(p).commandId for p in packets], [64]*6 + [256])
        self.assertEqual(driver.sendReadCommand.call_count, 4)
        self.assertEqual(delays.count(.25), 2)
        self.assertEqual([(r['sequence'], r['attempt']) for r in log.rows
                          if r['phase'] == 'empty_poll_submission_busy'], [(3, 1), (3, 2)])

    def test_submission_busy_never_replays_guard_initial_or_payload_including_last(self):
        for command, first, guard in [(U.CMD_WRITE_FIRM, True, False),
                                     (U.CMD_WRITE_FIRM, False, False),
                                     (U.CMD_CHK_GUARD, False, True)]:
            steps = [] if first else [(command, status(3, U.STAT_BUSY))]
            if guard:
                steps.append((command, status(3, U.STAT_BUSY)))
            steps.append((command, n.SubmissionBusy()))
            c, d, log = self.client(steps)
            with self.assertRaises(n.SubmissionBusy):
                c.stream(command, n.Region(io.BytesIO(b'abc'), 0, 3), 3, guard=guard)
            self.assertEqual(len(d.calls), len(steps))
            self.assertFalse(any(r['phase'] == 'empty_poll_submission_busy' for r in log.rows))

    def test_empty_poll_uncertain_delivery_or_complete_busy_never_repeated(self):
        for failure in (OSError(), n.USBError('pipe', error_code=-9, errno=32), n.ProtocolError("MSC error")):
            c, d, _ = self.client([(64, status(3, 2)), (64, status(3, 2)), (64, failure)])
            with self.assertRaises(type(failure)):
                c.stream(64, n.Region(io.BytesIO(b'abc'), 0, 3), 3)
            self.assertEqual(len(d.calls), 3)
        c, d, _ = self.client([(64, status(3, 2)), (64, status(0, 1)), (256, n.SubmissionBusy())])
        c.guard_passed, c.versions = True, ('0.00', '3.00')
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(n.SubmissionBusy):
                c.transfer(self.path(directory, b'abc'), 0x03e2, size=3)
        self.assertEqual([call[0] for call in d.calls], [64, 64, 256])

    def test_empty_poll_submission_busy_bound_and_deadline(self):
        for advancing, expected in [(True, 2), (False, 1200)]:
            c, d, log = self.client([(64, status(3, 2)), (64, status(3, 2))] +
                                    [(64, n.SubmissionBusy()) for _ in range(expected)])
            now = [0.]
            c.clock = lambda: now[0]
            if advancing:
                c.sleep = lambda seconds: now.__setitem__(0, now[0] + seconds)
            with self.assertRaisesRegex(TimeoutError, 'BUSY limit'):
                c.stream(64, n.Region(io.BytesIO(b'abc'), 0, 3), 3, deadline_seconds=.65)
            self.assertEqual(len(d.calls), expected + 2)
            self.assertEqual(log.rows[-1]['attempt'], expected)

