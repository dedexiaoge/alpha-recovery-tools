"""Bounded Sony USB updater transaction for a confirmed M3 recovery task.

MSC writes are never retried. Only an explicit BUSY on a zero-payload final
status request can repeat. A durable claim precedes the first WRITE_FIRM.
"""
from __future__ import annotations

from collections import namedtuple
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import datetime, timezone
import errno
import json
import os
from pathlib import Path
import struct
import sys
import time

from usb.core import USBError
from . import m3_package
from .write_transaction import durable_json, digest

MAX_WINDOW = 16 << 20
MAX_RESPONSE = 65536
MSC_SENSE_OK = (0, 0, 0)


class ProtocolError(RuntimeError):
    pass


class SubmissionBusy(ProtocolError):
    """An explicit MSC DeviceBusy response to a submitted command."""


@dataclass(frozen=True)
class PackageProfile:
    target_version: str
    fdat_offset: int
    fdat_size: int


class _Record:
    def __init__(self, fmt, fields):
        self.wire = struct.Struct("<" + fmt)
        self.size = self.wire.size
        self.fields = namedtuple("Response", fields)

    def pack(self, **values):
        return self.wire.pack(*self.fields(**values))

    def unpack(self, data, offset=0):
        return self.fields(*self.wire.unpack_from(data, offset))


class SonyUpdaterCamera:
    SONY_CMD_Updater = 0
    CMD_INIT, CMD_CHK_GUARD, CMD_QUERY_VERSION = 1, 0x10, 0x20
    CMD_WRITE_FIRM, CMD_COMPLETE, CMD_GET_STATE = 0x40, 0x100, 0x200
    protocolVersion = 0x100
    ERR_OK, STAT_OK, STAT_BUSY, STAT_INVALID_VERSION = 1, 1, 2, 0x142
    PacketHeader = _Record("I4H20x", "bodySize protocolVersion commandId responseId sequenceNumber")
    InitResponse = _Record("5I", "maxCmdPacketSize maxResPacketSize minTimeOut intervalBeforeCommand intervalBeforeResponse")
    GetStateResponse = _Record("H", "currentStateId")
    QueryVersionResponse = _Record("4H", "oldFirmMinorVersion oldFirmMajorVersion newFirmMinorVersion newFirmMajorVersion")
    WriteParam = _Record("II", "dataNumber remainingSize")
    WriteResponse = _Record("II", "windowSize numStatus")
    WriteResponseStatus = _Record("H", "code")


MscCommandStatusWrapper = _Record("4sIIB", "signature tag dataResidue status")


def dat_reader(source):
    return nullcontext(source) if hasattr(source, "read") else Path(source).open("rb")


class Receipt:
    """Keep phase boundaries durable without thousands of blocking fsyncs."""

    def __init__(self, job_dir, progress):
        self.job_dir = Path(job_dir)
        self.journal_hash = digest(self.job_dir / "journal.json")
        self.progress = progress
        self.last_percent = -1
        self.started = False
        self.complete = False

    def emit(self, phase, **fields):
        if phase in ("before_native_transfer", "native_payload_camera_okay", "complete_sent"):
            fields["journal_sha256"] = self.journal_hash
        if phase == "before_native_transfer":
            # Exclusive creation also covers a crash during or after submission.
            path = self.job_dir / "native-write-claim.json"
            with path.open("x", encoding="utf-8") as out:
                json.dump({"status": "WRITE_PENDING_UNKNOWN", **fields}, out)
                out.flush()
                os.fsync(out.fileno())
            self.started = True
        if phase == "transfer_progress":
            percent = 100 * fields["bytes"] // fields["total"]
            if percent == self.last_percent:
                return
            self.last_percent = percent
        elif phase not in {"waiting_for_updater", "usb_selected", "initialized", "state",
                           "versions", "guard_passed", "before_native_transfer",
                           "native_payload_camera_okay", "complete_sent",
                           "kernel_reattach_deferred", "failed", "empty_poll_submission_busy"}:
            return
        if phase == "complete_sent":
            self.complete = True
        event = dict(phase=phase, utc=datetime.now(timezone.utc).isoformat(), **fields)
        with (self.job_dir / "native-events.jsonl").open("a", encoding="utf-8") as out:
            out.write(json.dumps(event, sort_keys=True) + "\n")
            out.flush()
            os.fsync(out.fileno())
        if phase in ("before_native_transfer", "native_payload_camera_okay", "complete_sent"):
            durable_json(self.job_dir / "native-status.json", event)
        if self.progress:
            message = {
                "waiting_for_updater": "Waiting for the Sony USB updater",
                "guard_passed": "Camera accepted the signed firmware and version",
                "before_native_transfer": "Starting firmware transfer. Keep camera power and USB connected.",
                "native_payload_camera_okay": "Camera accepted the full firmware payload",
                "complete_sent": "Update completed. Wait for the camera to restart.",
            }.get(phase)
            if phase == "transfer_progress":
                message = f"Firmware sent: {self.last_percent}%" if self.last_percent < 100 else "Waiting for camera verification"
            if message:
                self.progress(dict(stage="native_update", message=message, **event,
                                   fraction=max(0, self.last_percent) / 100))


def error_fields(error):
    """Keep controlled protocol messages and numeric USB codes only."""
    fields = {'error_type': type(error).__name__[:80]}
    if type(error) is ProtocolError:
        fields['reason'] = str(error)[:512]
    for _ in range(4):
        if hasattr(error, 'backend_error_code'):
            for attr, key in (('errno', 'usb_errno'), ('backend_error_code', 'usb_backend_code')):
                value = getattr(error, attr, None)
                fields[key] = value if isinstance(value, int) else None
            break
        error = error.__cause__ or error.__context__
        if error is None:
            break
    return fields


class Region:
    def __init__(self, file, offset, size):
        self.file, self.size, self.position = file, size, 0
        file.seek(offset)

    def read(self, n):
        if n < 0 or n > self.size - self.position:
            raise ProtocolError('Read outside FDAT region')
        data = self.file.read(n)
        if len(data) != n:
            raise ProtocolError('Truncated FDAT')
        self.position += n
        return data


class BoundedMscDevice:
    MSC_SENSE_DeviceBusy = (9, 0x81, 0x81)

    @staticmethod
    def _checkResponse(sense):
        if sense != MSC_SENSE_OK:
            raise ProtocolError("Sony MSC error %02x/%02x/%02x" % sense)

    def __init__(self, driver, receipt, clock=time.monotonic, sleep=time.sleep):
        self.driver, self.receipt, self.clock, self.sleep = driver, receipt, clock, sleep
        self.write_may_have_occurred = False
        # This body's normal-mode INIT advertised 70 ms. Use that only until
        # this session's INIT response supplies its own interval.
        self.response_delay = .070

    def configure_updater(self, limits):
        backend = self.driver.backend
        backend.timeout_ms = max(backend.timeout_ms, limits.minTimeOut)
        self.response_delay = limits.intervalBeforeResponse / 1000

    def reset(self):
        raise ProtocolError('Reset forbidden')

    def sendSonyExtCommand(self, cmd, data, bufferSize):
        command = b'\x7a' + struct.pack('<I', cmd) + bytes(7)
        deadline = self.clock() + 30
        # This layer never retries. Only stream() can identify a final, empty poll.
        self.receipt.emit('before_msc_write', command=cmd, request_bytes=len(data))
        sense = self.driver.sendWriteCommand(command, data)
        self.receipt.emit('msc_write_status', command=cmd, sense=list(sense))
        if sense == self.MSC_SENSE_DeviceBusy:
            raise SubmissionBusy('Sony MSC submission busy')
        self._checkResponse(sense)
        if not bufferSize:
            return b''
        if cmd == SonyUpdaterCamera.SONY_CMD_Updater and self.response_delay:
            self.sleep(self.response_delay)
        for poll in range(100):
            if self.clock() >= deadline:
                raise TimeoutError('MSC response busy deadline exceeded')
            self.receipt.emit('before_msc_read', command=cmd, poll=poll, max_bytes=bufferSize)
            sense, response = self.driver.sendReadCommand(command, bufferSize)
            self.receipt.emit('msc_read_status', command=cmd, sense=list(sense), poll=poll)
            if sense == self.MSC_SENSE_DeviceBusy:
                self.sleep(.1)
                continue
            self._checkResponse(sense)
            return response
        raise TimeoutError('MSC response busy poll limit exceeded')


class StrictBbbDriver:
    """Only a stalled data-IN phase may clear its own halt and finish its CSW."""
    DIRECTION_WRITE, DIRECTION_READ = 0, 0x80

    def __init__(self, backend):
        self.backend = backend
        bulk = [e.bEndpointAddress for e in backend.getEndpoints() if e.bmAttributes == 2]
        self.epIn = [ep for ep in bulk if ep & 0x80]
        self.epOut = [ep for ep in bulk if not ep & 0x80]
        if len(self.epIn) != 1 or len(self.epOut) != 1:
            raise ProtocolError("Expected one MSC bulk endpoint in each direction")

    def read(self, size):
        return self.backend.read(self.epIn[0], size)

    def write(self, data):
        self.backend.write(self.epOut[0], data)

    def _writeCommand(self, direction, command, size):
        self.write(struct.pack("<4sIIBBB16s", b"USBC", 0, size, direction, 0, len(command), command))

    def _readResponse(self, failOnError):
        raw = self.read(MscCommandStatusWrapper.size)
        if len(raw) != MscCommandStatusWrapper.size:
            raise ProtocolError("Truncated MSC status")
        csw = MscCommandStatusWrapper.unpack(raw)
        if csw.signature != b"USBS" or csw.tag or csw.status not in (0, 1):
            raise ProtocolError("Invalid MSC status")
        if not csw.status:
            return MSC_SENSE_OK
        if failOnError:
            raise ProtocolError("MSC REQUEST SENSE failed")
        sense = self.requestSense()
        if sense == MSC_SENSE_OK:
            raise ProtocolError("Failed MSC command without error sense")
        return sense

    def requestSense(self):
        _, data = self.sendReadCommand(bytes((3, 0, 0, 0, 18, 0)), 18, failOnError=True)
        if len(data) < 14:
            raise ProtocolError("Truncated MSC sense")
        return data[2] & 15, data[12], data[13]

    def sendWriteCommand(self, command, data, failOnError=False):
        self._writeCommand(self.DIRECTION_WRITE, command, len(data))
        self.write(data)
        return self._readResponse(failOnError)

    def sendReadCommand(self, command, size, failOnError=False):
        self._writeCommand(self.DIRECTION_READ, command, size)
        try:
            data = self.read(size)
        except USBError as exc:
            if exc.errno != errno.EPIPE or exc.backend_error_code != -9 or failOnError:
                raise
            ep = self.epIn[0]
            self.backend.receipt.emit('msc_data_in_stall', endpoint=ep, requested_bytes=size,
                                      **error_fields(exc))
            self.backend.clearHalt(ep)
            # Finish this CBW before issuing any other command. The
            # CBW builder uses tag zero. Never recurse on a failed REQUEST SENSE.
            raw = self.read(MscCommandStatusWrapper.size)
            if len(raw) != MscCommandStatusWrapper.size:
                raise ProtocolError('Truncated CSW after DATA-IN stall') from exc
            csw = MscCommandStatusWrapper.unpack(raw)
            self.backend.receipt.emit('msc_stall_csw', status=csw.status, residue=csw.dataResidue,
                                      tag=csw.tag, signature_ok=csw.signature == b'USBS')
            if csw.signature != b'USBS' or csw.tag != 0 or csw.dataResidue > size or csw.status != 1:
                raise ProtocolError('Expected valid command-failed CSW after DATA-IN stall') from exc
            sense = self.requestSense()
            if sense == MSC_SENSE_OK:
                raise ProtocolError('Missing response data despite successful sense') from exc
            return sense, None
        return self._readResponse(failOnError), data


class Backend:
    def __init__(self, dev, interface, receipt, timeout_ms=10000):
        self.dev, self.interface, self.receipt = dev, interface, receipt
        self.timeout_ms = timeout_ms

    def getId(self):
        return self.dev.idVendor, self.dev.idProduct

    def getEndpoints(self):
        return self.interface

    def reset(self):
        raise ProtocolError('USB reset forbidden')

    def clearHalt(self, ep):
        if not ep & 0x80:
            raise ProtocolError('Cannot clear an OUT endpoint')
        self.dev.clear_halt(ep)
        self.receipt.emit('msc_data_in_halt_cleared', endpoint=ep)

    def read(self, ep, length, timeout=None):
        return self.dev.read(ep, length, timeout=self.timeout_ms).tobytes()

    def write(self, ep, data):
        written = self.dev.write(ep, data, timeout=self.timeout_ms)
        if written != len(data):
            raise ProtocolError('Short USB write; delivery unknown, no retry')

    def classInterfaceRequestOut(self, *args, **kwargs):
        raise ProtocolError('Class control commands forbidden')

    def vendorRequestOut(self, *args, **kwargs):
        raise ProtocolError('Vendor control commands forbidden')


@contextmanager
def open_camera(receipt, action="transfer", timeout=90):
    import usb.core
    import usb.util
    import usb.backend.libusb1
    if sys.platform == "win32":
        from .m3_windows import open_updater
        with open_updater(timeout) as driver:
            receipt.emit("usb_selected", vendor="054c", product="03e2", service="USBSTOR")
            yield BoundedMscDevice(driver, receipt), 0x03e2
        return
    library = Path(getattr(sys, "_MEIPASS", "")) / "libusb-1.0.0.dylib"
    if getattr(sys, "frozen", False) and library.is_file():
        backend = usb.backend.libusb1.get_backend(find_library=lambda _: str(library))
    else:
        backend = usb.backend.libusb1.get_backend()
    if backend is None:
        raise ProtocolError("libusb unavailable")
    deadline = time.monotonic() + timeout
    while True:
        devices = [d for d in usb.core.find(find_all=True, idVendor=0x054c, backend=backend)
                   if d.idProduct in (0x0c02, 0x03e2)]
        if len(devices) > 1:
            raise ProtocolError("Multiple Sony cameras connected")
        if devices and devices[0].idProduct == 0x03e2:
            dev = devices[0]
            break
        if time.monotonic() >= deadline:
            raise TimeoutError("Sony USB updater 054c:03e2 did not appear")
        time.sleep(.5)
    interfaces = [i for i in dev.get_active_configuration()
                  if i.bInterfaceClass == 8 and i.bInterfaceProtocol == 0x50]
    if len(interfaces) != 1:
        raise ProtocolError('Require exactly one MSC BBB interface')
    interface = interfaces[0]
    number = interface.bInterfaceNumber
    detached = claimed = False
    device = None
    try:
        active = dev.is_kernel_driver_active(number)
        receipt.emit('usb_selected', vendor='054c', product=f'{dev.idProduct:04x}',
                     interface=number, kernel_active=active)
        if active:
            if os.geteuid() != 0:
                raise PermissionError('Kernel driver active; OS administrator privilege required')
            receipt.emit('before_kernel_detach', interface=number)
            dev.detach_kernel_driver(number)
            detached = True
        receipt.emit('before_interface_claim', interface=number)
        usb.util.claim_interface(dev, number)
        claimed = True
        device = BoundedMscDevice(StrictBbbDriver(Backend(dev, interface, receipt)), receipt)
        yield device, dev.idProduct
    finally:
        original_failure = sys.exc_info()[0] is not None
        cleanup_errors = []
        actions = []
        if claimed:
            actions.append(('interface_release', lambda: usb.util.release_interface(dev, number)))
        if detached:
            # Darwin libusb 1.0.29 explicitly re-enumerates the device on attach.
            # Manual detach keeps release/close independent of that reset.
            if device is not None and device.write_may_have_occurred:
                receipt.emit('kernel_reattach_deferred', interface=number,
                             reason='WRITE_FIRM may have reached camera. Darwin reattachment resets USB.')
            else:
                actions.append(('kernel_reattach', lambda: dev.attach_kernel_driver(number)))
        actions.append(('dispose_resources', lambda: usb.util.dispose_resources(dev)))
        for name, action_fn in actions:
            receipt.emit('before_' + name, interface=number)
            try:
                action_fn()
                receipt.emit(name + '_finished', interface=number)
            except BaseException as e:
                cleanup_errors.append(e)
                receipt.emit(name + '_failed', interface=number, **error_fields(e))
        if cleanup_errors and not original_failure:
            raise cleanup_errors[0]


class Client:
    def __init__(self, device, receipt, *, profile, clock=time.monotonic, sleep=time.sleep):
        self.device, self.receipt, self.clock, self.sleep = device, receipt, clock, sleep
        self.profile = profile
        self.guard_passed = False
        self.versions = None
        self.max_command = MAX_WINDOW + 4096
        self.max_response = MAX_RESPONSE
        self.command_delay = 0

    def command(self, command, data=b'', response_size=512):
        U = SonyUpdaterCamera
        if U.PacketHeader.size + len(data) > self.max_command:
            raise ProtocolError('Command exceeds INIT packet limit')
        response_size = min(response_size, self.max_response)
        if self.command_delay:
            self.sleep(self.command_delay)
        header = U.PacketHeader.pack(bodySize=len(data), protocolVersion=U.protocolVersion,
                                    commandId=command, responseId=0, sequenceNumber=0)
        self.receipt.emit('before_command', command=command, request_bytes=len(data),
                          response_limit=response_size)
        if command == U.CMD_WRITE_FIRM:
            self.device.write_may_have_occurred = True
        response = self.device.sendSonyExtCommand(0, header + data, response_size)
        if response_size == 0:
            self.receipt.emit('command_sent', command=command)
            return b''
        if len(response) < U.PacketHeader.size or len(response) > response_size:
            raise ProtocolError('Invalid updater response size')
        h = U.PacketHeader.unpack(response)
        self.receipt.emit('updater_response_header', command=command,
                          response_command=h.commandId, response_id=h.responseId,
                          protocol=h.protocolVersion, sequence=h.sequenceNumber,
                          body_bytes=h.bodySize)
        if h.protocolVersion != U.protocolVersion or h.bodySize > len(response) - U.PacketHeader.size:
            raise ProtocolError('Invalid updater response header')
        if h.responseId != U.ERR_OK:
            raise ProtocolError(f'Updater response error 0x{h.responseId:x}; no retry')
        body = response[U.PacketHeader.size:U.PacketHeader.size+h.bodySize]
        self.receipt.emit('command_response', command=command, body_bytes=len(body))
        return body

    def init(self):
        U = SonyUpdaterCamera
        body = self.command(U.CMD_INIT)
        if len(body) != U.InitResponse.size:
            raise ProtocolError('Invalid INIT response')
        limits = U.InitResponse.unpack(body)
        if not U.PacketHeader.size + U.WriteParam.size < limits.maxCmdPacketSize <= MAX_WINDOW + 4096 or not U.PacketHeader.size <= limits.maxResPacketSize <= MAX_RESPONSE:
            raise ProtocolError('Invalid INIT packet limits')
        # Treat INIT times as milliseconds, consistent with the observed 10000/30/70
        # and PyUSB timeouts. Keep individual waits within the MSC deadline.
        if max(limits.minTimeOut, limits.intervalBeforeCommand, limits.intervalBeforeResponse) > 30000:
            raise ProtocolError('INIT timing exceeds MSC deadline')
        self.max_command = limits.maxCmdPacketSize
        self.max_response = limits.maxResPacketSize
        self.command_delay = limits.intervalBeforeCommand / 1000
        self.device.configure_updater(limits)
        self.receipt.emit('initialized', max_command_bytes=limits.maxCmdPacketSize,
                          max_response_bytes=limits.maxResPacketSize,
                          timing_units_assumed='ms',
                          min_timeout=limits.minTimeOut,
                          interval_before_command=limits.intervalBeforeCommand,
                          interval_before_response=limits.intervalBeforeResponse)

    def state(self):
        U = SonyUpdaterCamera
        body = self.command(U.CMD_GET_STATE)
        if len(body) != U.GetStateResponse.size:
            raise ProtocolError('Invalid state response')
        state = U.GetStateResponse.unpack(body).currentStateId
        self.receipt.emit('state', state=state)
        return state

    def versions_query(self):
        U = SonyUpdaterCamera
        body = self.command(U.CMD_QUERY_VERSION)
        if len(body) != U.QueryVersionResponse.size:
            raise ProtocolError('Invalid version response')
        v = U.QueryVersionResponse.unpack(body)
        self.versions = (f'{v.oldFirmMajorVersion:x}.{v.oldFirmMinorVersion:02x}',
                         f'{v.newFirmMajorVersion:x}.{v.newFirmMinorVersion:02x}')
        self.receipt.emit('versions', current=self.versions[0], target=self.versions[1])
        return self.versions

    def stream(self, command, region, size, guard=False, deadline_seconds=900):
        U = SonyUpdaterCamera
        deadline = self.clock() + deadline_seconds
        written = window = sequence = idle = 0
        while True:
            if self.clock() >= deadline or sequence >= 100000:
                raise TimeoutError('Updater phase deadline/poll limit exceeded')
            sequence += 1
            count = min(window, size-written, self.max_command - U.PacketHeader.size - U.WriteParam.size)
            if size-written and not count:
                idle += 1
                if idle > 100:
                    raise ProtocolError('No negotiated transfer progress')
            else:
                idle = 0
            data = region.read(count)
            written += len(data)
            param = U.WriteParam.pack(dataNumber=sequence, remainingSize=size-written)
            request = param + data
            # Only the empty post-payload poll is repeatable. Keep dataNumber
            # unchanged until a valid updater response advances the stream.
            final_poll = (not guard and command == U.CMD_WRITE_FIRM and written == size > 0
                          and not data and len(request) == U.WriteParam.size)
            attempts = 0
            while True:
                attempts += 1
                try:
                    body = self.command(command, request)
                    break
                except SubmissionBusy:
                    if not final_poll:
                        raise
                    self.receipt.emit('empty_poll_submission_busy', sequence=sequence,
                                      attempt=attempts, remaining=0, payload_bytes=0)
                    if attempts >= 1200 or self.clock() + .25 >= deadline:
                        raise TimeoutError('Final poll submission BUSY limit reached')
                    self.sleep(.25)
                    if self.clock() >= deadline:
                        raise TimeoutError('Final poll submission deadline reached')
            if len(body) < U.WriteResponse.size:
                raise ProtocolError('Truncated write response')
            r = U.WriteResponse.unpack(body)
            expected = U.WriteResponse.size + r.numStatus * U.WriteResponseStatus.size
            padding = len(body) - expected
            self.receipt.emit('write_response_layout', command=command, sequence=sequence,
                              window=r.windowSize, num_status=r.numStatus, body_bytes=len(body),
                              trailing_bytes=padding, trailing_zero=padding >= 0 and not any(body[expected:]))
            if not 1 <= r.numStatus <= 64:
                raise ProtocolError('Invalid write status count')
            # Native M3 responses carry unused alignment bytes; they are not guaranteed zero.
            if padding not in (0, -expected % 4):
                raise ProtocolError('Invalid write status length or padding')
            status = [U.WriteResponseStatus.unpack(body, U.WriteResponse.size+i*U.WriteResponseStatus.size).code
                      for i in range(r.numStatus)]
            if r.windowSize > MAX_WINDOW:
                raise ProtocolError('Negotiated window exceeds cap')
            self.receipt.emit('guard_progress' if guard else 'transfer_progress',
                              bytes=written, total=size, sequence=sequence,
                              next_window=r.windowSize, status=status)
            if status == [U.STAT_OK]:
                if not guard and written != size:
                    raise ProtocolError('Premature camera OKAY before complete payload')
                return written
            if status != [U.STAT_BUSY]:
                raise ProtocolError('Camera rejected phase with status ' + ','.join(hex(s) for s in status))
            window = r.windowSize
            if not count or written == size:
                self.sleep(.1)

    def guard(self, path, size=None):
        size = self.profile.fdat_size if size is None else size
        self.guard_passed = False
        self.versions = None
        with dat_reader(path) as f:
            self.stream(SonyUpdaterCamera.CMD_CHK_GUARD, Region(f, self.profile.fdat_offset, size),
                        size, guard=True, deadline_seconds=120)
        self.versions_query()
        if self.versions[1] != self.profile.target_version:
            raise ProtocolError('Native guard target differs from verified package')
        self.guard_passed = True
        self.receipt.emit('guard_passed')

    def transfer(self, path, product, size=None):
        size = self.profile.fdat_size if size is None else size
        if product != 0x03e2 or not self.guard_passed or self.versions != ('0.00', self.profile.target_version):
            raise ProtocolError('Transfer requires updater PID03e2, passed guard and 0.00 to verified target')
        self.receipt.emit('before_native_transfer', bytes=0, total=size)
        with dat_reader(path) as f:
            self.stream(SonyUpdaterCamera.CMD_WRITE_FIRM, Region(f, self.profile.fdat_offset, size), size)
        self.receipt.emit('native_payload_camera_okay', bytes=size, total=size)
        # COMPLETE only after native camera OKAY, including post-payload BUSY polling.
        self.command(SonyUpdaterCamera.CMD_COMPLETE, response_size=0)
        self.receipt.emit('complete_sent')


def transfer(job_dir, path, package, progress):
    """Advance only from the acknowledged reboot of this confirmed task."""
    job_dir = Path(job_dir)
    receipt = Receipt(job_dir, progress)
    with Path(path).open("rb") as stream:
        if m3_package.inspect_stream(stream) != package:
            raise ProtocolError("Firmware differs from the authorized package")
        from . import m3_elevation
        receipt.emit("waiting_for_updater", target=package["version"])
        try:
            if m3_elevation.needed():
                m3_elevation.run(stream, package, receipt)
            else:
                run_verified(stream, package, receipt)
        except Exception as exc:
            receipt.emit("failed", write_may_have_occurred=receipt.started, **error_fields(exc))
            raise
    if not receipt.complete:
        raise ProtocolError("Missing updater completion acknowledgement")

def run_verified(stream, package, receipt):
    profile = PackageProfile(package["version"], package["fdat_offset"], package["fdat_size"])
    with open_camera(receipt) as (device, product):
        client = Client(device, receipt, profile=profile)
        client.init()
        client.state()
        client.guard(stream)
        client.transfer(stream, product)
