"""Windows USBSTOR adapter for the Sony updater. No drive letter is required."""
from __future__ import annotations

from contextlib import contextmanager
import ctypes as c
import re
import time
from uuid import UUID

_DWORD, _BYTE, _PTR = c.c_uint32, c.c_uint8, c.c_void_p
_DISK = UUID("53f56307-b6bf-11d0-94f2-00a0c91efb8b").bytes_le
_INVALID = _PTR(-1).value
_UPDATER = re.compile(r"^USB\\VID_054C&PID_03E2(?:&[^\\]*)?\\", re.I)
_CDB = b"\x7a" + bytes(11)


class _Info(c.Structure):
    # Both SP_DEVICE_INTERFACE_DATA and SP_DEVINFO_DATA share this layout.
    _fields_ = [("size", _DWORD), ("guid", _BYTE * 16), ("id", _DWORD), ("reserved", _PTR)]


class _PassThrough(c.Structure):
    _fields_ = [("length", c.c_uint16), ("status", _BYTE), ("path", _BYTE),
                ("target", _BYTE), ("lun", _BYTE), ("cdb_len", _BYTE),
                ("sense_len", _BYTE), ("read", _BYTE), ("size", _DWORD),
                ("timeout", _DWORD), ("data", _PTR), ("sense_offset", _DWORD),
                ("cdb", _BYTE * 16)]


class _Request(c.Structure):
    _fields_ = [("io", _PassThrough), ("padding", _DWORD), ("sense", _BYTE * 32)]


def _fn(dll, name, result, *args):
    fn = getattr(dll, name)
    fn.argtypes, fn.restype = args, result
    return fn


def _updater_paths():
    setup = c.WinDLL("setupapi", use_last_error=True)
    cfg = c.WinDLL("cfgmgr32", use_last_error=True)
    devices = _fn(setup, "SetupDiGetClassDevsW", _PTR, _PTR, _PTR, _PTR, _DWORD)
    enum = _fn(setup, "SetupDiEnumDeviceInterfaces", c.c_int, _PTR, _PTR, _PTR, _DWORD, _PTR)
    detail = _fn(setup, "SetupDiGetDeviceInterfaceDetailW", c.c_int, _PTR, _PTR, _PTR, _DWORD, _PTR, _PTR)
    destroy = _fn(setup, "SetupDiDestroyDeviceInfoList", c.c_int, _PTR)
    parent = _fn(cfg, "CM_Get_Parent", _DWORD, _PTR, _DWORD, _DWORD)
    device_id = _fn(cfg, "CM_Get_Device_IDW", _DWORD, _DWORD, _PTR, _DWORD, _DWORD)
    guid = (_BYTE * 16).from_buffer_copy(_DISK)
    listing = devices(guid, None, None, 0x12)  # PRESENT | DEVICEINTERFACE
    if listing == _INVALID:
        raise c.WinError(c.get_last_error())
    paths = []
    try:
        index = 0
        while True:
            interface, info = _Info(c.sizeof(_Info)), _Info(c.sizeof(_Info))
            if not enum(listing, None, guid, index, c.byref(interface)):
                if c.get_last_error() == 259:  # ERROR_NO_MORE_ITEMS
                    return paths
                raise c.WinError(c.get_last_error())
            index += 1
            raw = c.create_string_buffer(8192)
            _DWORD.from_buffer(raw).value = 8 if c.sizeof(_PTR) == 8 else 6
            if not detail(listing, c.byref(interface), raw, len(raw), None, c.byref(info)):
                raise c.WinError(c.get_last_error())
            instance, name = _DWORD(info.id), c.create_unicode_buffer(512)
            for _ in range(8):
                if device_id(instance.value, name, len(name), 0):
                    break
                if _UPDATER.match(name.value):
                    paths.append(c.wstring_at(c.addressof(raw) + 4))
                    break
                if parent(c.byref(instance), instance.value, 0):
                    break
    finally:
        destroy(listing)


class _Driver:
    def __init__(self, handle, ioctl):
        self.handle, self.ioctl = handle, ioctl
        self.backend, self.timeout_ms = self, 10_000

    def _command(self, command, size, data=None):
        if command != _CDB or not 0 < size <= 65536:
            raise ValueError("Unexpected Sony updater request")
        request = _Request()
        io = request.io
        io.length, io.cdb_len, io.read = c.sizeof(_PassThrough), len(command), data is None
        io.sense_offset, io.sense_len = _Request.sense.offset, len(request.sense)
        io.size, io.timeout = size, (self.timeout_ms + 999) // 1000
        io.cdb[:len(command)] = command
        # SCSI_PASS_THROUGH_DIRECT requires an adapter-aligned transfer buffer.
        raw = c.create_string_buffer(size + 4095)
        io.data = (c.addressof(raw) + 4095) & ~4095
        if data is not None:
            c.memmove(io.data, data, size)
        returned = _DWORD()
        length = c.sizeof(request)
        if not self.ioctl(self.handle, 0x4d014, c.byref(request), length, c.byref(request),
                          length, c.byref(returned), None):
            raise c.WinError(c.get_last_error())
        if returned.value < io.length or io.size > size:
            raise OSError("Invalid Windows SCSI transfer count")
        if io.status:
            if (io.status != 2 or io.sense_len < 14 or returned.value < _Request.sense.offset + 14
                    or request.sense[0] & 0x7f not in (0x70, 0x71)):
                raise OSError("Windows SCSI request failed without fixed-format sense data")
            sense = request.sense[2] & 15, request.sense[12], request.sense[13]
            if sense == (0, 0, 0):
                raise OSError("Windows SCSI check condition without an error code")
            return sense, b""
        if data is not None and io.size != size:
            raise OSError("Incomplete Windows SCSI write")
        return (0, 0, 0), c.string_at(io.data, io.size) if data is None else b""

    def sendWriteCommand(self, command, data):
        return self._command(command, len(data), data)[0]

    def sendReadCommand(self, command, size):
        return self._command(command, size)


@contextmanager
def open_updater(timeout):
    kernel = c.WinDLL("kernel32", use_last_error=True)
    create = _fn(kernel, "CreateFileW", _PTR, c.c_wchar_p, _DWORD, _DWORD, _PTR, _DWORD, _DWORD, _PTR)
    ioctl = _fn(kernel, "DeviceIoControl", c.c_int, _PTR, _DWORD, _PTR, _DWORD, _PTR, _DWORD, _PTR, _PTR)
    close = _fn(kernel, "CloseHandle", c.c_int, _PTR)
    deadline = time.monotonic() + timeout
    while True:
        paths = _updater_paths()
        if len(paths) > 1:
            raise ValueError("Disconnect additional Sony USB updater disks")
        if paths:
            break
        if time.monotonic() >= deadline:
            raise TimeoutError("Windows did not enumerate the Sony USB updater disk")
        time.sleep(.5)
    handle = create(paths[0], 0xc0000000, 3, None, 3, 0, None)
    if handle == _INVALID:
        raise c.WinError(c.get_last_error())
    try:
        yield _Driver(handle, ioctl)
    finally:
        close(handle)
