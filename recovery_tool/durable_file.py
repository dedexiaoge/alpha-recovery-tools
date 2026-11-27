"""Durable same-volume file replacement for transaction evidence."""
from __future__ import annotations
import os
from pathlib import Path
import shutil
import time

# Installed only by the Windows worker while its serialized action is active.
# The hook also observes local restore work performed by a host worker thread.
windows_io_observer = None
_WINDOWS_RETRY_DELAYS = (0.05, 0.1, 0.2, 0.4, 0.8, 1.0)
_WINDOWS_RETRY_ERRORS = {5, 32, 33}  # Access denied, sharing violation, lock violation.


def _windows_io_event(stage: str, source: str, destination: str, *, code: int,
                      attempt: int) -> dict:
    parent = Path(destination).parent
    try:
        free = shutil.disk_usage(parent).free
    except OSError:
        free = None
    return {"stage": stage, "operation": "MoveFileExW", "source": source,
            "destination": destination, "winerror": code, "attempt": attempt,
            "max_attempts": len(_WINDOWS_RETRY_DELAYS) + 1,
            "free_bytes": free, "volume": Path(destination).anchor,
            "message": (f"MoveFileExW: {source} -> {destination}; winerror={code}; "
                        f"attempt={attempt}/{len(_WINDOWS_RETRY_DELAYS) + 1}; "
                        f"free_bytes={free}")}


def _report_windows_io(event: dict) -> None:
    if windows_io_observer is not None:
        try:
            windows_io_observer(event)
        except Exception:
            pass  # Diagnostics cannot change a device transaction.


def durable_replace(source: Path, destination: Path) -> None:
    """Replace a flushed file; retry only transient Windows metadata failures.

    A retry repeats the local rename only, never a camera command. Exhaustion
    leaves the original native error, paths and disk evidence available.
    """
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        move = ctypes.WinDLL('kernel32', use_last_error=True).MoveFileExW
        move.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
        move.restype = wintypes.BOOL
        source_name = str(Path(source).resolve())
        destination_name = str(Path(destination).resolve())
        for index in range(len(_WINDOWS_RETRY_DELAYS) + 1):
            if move(source_name, destination_name, 0x1 | 0x8):
                if index:
                    _report_windows_io(_windows_io_event(
                        'windows_file_retry_recovered', source_name, destination_name,
                        code=0, attempt=index + 1))
                return
            code = ctypes.get_last_error()  # Capture before any other native call.
            retry = code in _WINDOWS_RETRY_ERRORS and index < len(_WINDOWS_RETRY_DELAYS)
            details = _windows_io_event('windows_file_retry' if retry else 'windows_file_error',
                                        source_name, destination_name, code=code, attempt=index + 1)
            if not retry:
                import traceback
                details['caller_stack'] = ''.join(traceback.format_stack(limit=12))
            _report_windows_io(details)
            if not retry:
                exc = ctypes.WinError(code)
                exc.filename = source_name
                exc.filename2 = destination_name
                exc.operation = 'MoveFileExW'
                exc.io_details = details
                raise exc
            time.sleep(_WINDOWS_RETRY_DELAYS[index])
        return
    os.replace(source, destination)
    directory = os.open(Path(destination).parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
