"""One-purpose privileged USB helper for the packaged app.

No input path, arbitrary command, raw USB request, or destination file path is
accepted by the helper. The unprivileged worker owns the plan and all receipts.
"""
from __future__ import annotations

import ctypes
import hmac
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time

from . import m3_package

FLAG = "--m3-signed-usb-update"
EVENTS = {"usb_selected", "initialized", "state", "versions", "guard_passed",
          "before_native_transfer", "transfer_progress", "native_payload_camera_okay",
          "complete_sent", "kernel_reattach_deferred", "empty_poll_submission_busy"}


def needed():
    if sys.platform == "darwin":
        return os.geteuid() != 0
    if sys.platform == "win32":
        return not ctypes.windll.shell32.IsUserAnAdmin()
    return False


def _launch(port, nonce, digest):
    args = [FLAG, str(port), nonce, digest]
    if not getattr(sys, "frozen", False):
        worker = Path(sys.executable).resolve().with_name("worker_entry.py")
        if (sys.platform != "win32" or Path(sys.argv[0]).resolve() != worker
                or not worker.with_name("python311._pth").is_file()):
            raise PermissionError("Administrator USB access requires the packaged Camera Recovery worker")
        args = ["-I", str(worker), *args]
    if sys.platform == "win32":
        from ctypes import wintypes
        run = ctypes.windll.shell32.ShellExecuteW
        run.argtypes = (wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
                        wintypes.LPCWSTR, ctypes.c_int)
        run.restype = ctypes.c_void_p
        result = run(None, "runas", sys.executable, subprocess.list2cmdline(args), None, 0)
        if not result or result <= 32:
            raise PermissionError("Windows administrator approval was denied")
        return None
    script = """on run argv
        set cmd to quoted form of item 1 of argv
        repeat with i from 2 to count argv
            set cmd to cmd & " " & quoted form of item i of argv
        end repeat
        do shell script cmd with administrator privileges
    end run"""
    return subprocess.Popen(["/usr/bin/osascript", "-e", script, "--", sys.executable, *args],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _send(sock, obj):
    sock.sendall(json.dumps(obj, separators=(",", ":")).encode() + b"\n")


def _read(reader):
    raw = reader.readline(8193)
    if not raw or len(raw) > 8192 or not raw.endswith(b"\n"):
        raise RuntimeError("Lost the elevated USB helper connection")
    return json.loads(raw)


def _serve(conn, nonce, stream, package, receipt):
    conn.settimeout(180)
    with conn.makefile("rb") as reader:
        if not hmac.compare_digest(_read(reader).get("nonce", ""), nonce):
            raise PermissionError("USB helper authentication failed")
        _send(conn, {"bytes": package["bytes"]})
        stream.seek(0)
        remaining = package["bytes"]
        while remaining:
            chunk = stream.read(min(remaining, 1 << 20))
            if not chunk:
                raise ValueError("Truncated signed firmware during transfer to helper")
            conn.sendall(chunk)
            remaining -= len(chunk)
        accepted = False
        while True:
            event = _read(reader)
            phase = event.pop("phase")
            if phase == "done" and receipt.complete:
                return
            if phase == "error":
                raise RuntimeError(event["message"][:512])
            if phase not in EVENTS:
                raise ValueError("Unexpected USB helper event")
            if phase == "native_payload_camera_okay":
                accepted = receipt.started and event.get("bytes") == package["fdat_size"]
            if phase == "complete_sent" and not accepted:
                raise ValueError("USB helper reported completion without a full firmware acceptance")
            receipt.emit(phase, **event)
            # Application-side evidence must be durable before WRITE_FIRM.
            _send(conn, {"ack": phase})


def run(stream, package, receipt):
    nonce = secrets.token_hex(32)
    if receipt.progress:
        receipt.progress(dict(stage="native_update", phase="admin_approval", fraction=0,
                              message="Approve administrator access for the Sony USB updater. Keep the camera connected."))
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(.5)
        process = _launch(listener.getsockname()[1], nonce, package["sha256"])
        deadline = time.monotonic() + 150
        try:
            while time.monotonic() < deadline:
                try:
                    conn, _ = listener.accept()
                except socket.timeout:
                    if process is not None and process.poll() is not None:
                        raise PermissionError("USB administrator approval was denied or the helper could not start")
                    continue
                with conn:
                    return _serve(conn, nonce, stream, package, receipt)
            raise TimeoutError("Timed out waiting for USB administrator approval")
        finally:
            if process is not None:
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    # Never kill a USB session in the middle of an uncertain write.
                    pass


class _RemoteReceipt:
    def __init__(self, sock, reader):
        self.sock, self.reader = sock, reader
        self.percent = -1

    def emit(self, phase, **fields):
        if phase not in EVENTS:
            return
        if phase == "transfer_progress":
            pct = fields["bytes"] * 100 // fields["total"]
            if pct == self.percent:
                return
            self.percent = pct
        _send(self.sock, dict(phase=phase, **fields))
        if _read(self.reader) != {"ack": phase}:
            raise RuntimeError("Parent did not acknowledge the updater phase")


def helper(args):
    from .m3_native import run_verified
    if len(args) != 3 or needed():
        raise PermissionError("This USB helper needs administrator access")
    port, nonce, digest = args
    if not 1024 <= int(port) <= 65535 or len(nonce) != 64 or len(digest) != 64:
        raise ValueError("Malformed USB helper arguments")
    with socket.create_connection(("127.0.0.1", int(port)), timeout=180) as sock, sock.makefile("rb") as reader:
        _send(sock, {"nonce": nonce})
        try:
            remaining = _read(reader)["bytes"]
            if type(remaining) is not int or not 1400 <= remaining <= m3_package.MAX_DAT:
                raise ValueError("Invalid USB package length")
            # No Documents, Downloads or removable-volume path is opened as root.
            with tempfile.TemporaryFile() as stream:
                while remaining:
                    chunk = reader.read(min(1 << 20, remaining))
                    if not chunk:
                        raise ValueError("Incomplete signed package")
                    stream.write(chunk)
                    remaining -= len(chunk)
                package = m3_package.inspect_stream(stream)
                if not hmac.compare_digest(package["sha256"], digest):
                    raise ValueError("Firmware changed after approval")
                run_verified(stream, package, _RemoteReceipt(sock, reader))
            _send(sock, {"phase": "done"})
        except Exception as exc:
            _send(sock, {"phase": "error", "message": f"{type(exc).__name__}: {exc}"[:512]})
            return 1
    return 0
