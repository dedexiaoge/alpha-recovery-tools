"""RP2040 uart_boot bridge protocol. No camera action occurs on import/discovery.

Supports two camera generations over the same CDC command/event framing:
  * ILCE-7M4  (CXD90057): David's uart_boot firmware, ``uart_boot 1/2`` ping.
  * ILCE-7RM3 (CXD90045): a7r3-toolkit push-pull firmware, ``zve10_uart_pp 16``
    ping, Multi-port wiring (GP28=TX / GP27=RST / GP29=RX), and the
    SET_UNLOCK/MEM_WRITE/SET_ENTRY BootROM record sequence with a per-camera
    unlock token read from the owner's boot0 backup (never hardcoded).
"""

from __future__ import annotations

import argparse
import struct
import time
import zlib
from pathlib import Path

from .sd_models import CXD90045_STORAGE_IDS

# David's ILCE-7M4 uart_boot firmware pings.
VERSIONS = {b"uart_boot 1", b"uart_boot 2"}
ARM32_SENDER = b"zve10_uart_od 15"
M3_SENDER = b"zve10_uart_pp 16"
# Candidate from the upstream ZV-E10 EXBL header. Unverified on ILCE-7M3.
ARM32_ROM_TOKEN = 0x8CB102DC
# CXD90045 BootROM serial-boot record types (shared by the ARM32 models).
A7R3_VERSIONS = {M3_SENDER, ARM32_SENDER}
A7R3_SET_UNLOCK = 0x0000
A7R3_MEM_WRITE = 0x0001
A7R3_SET_ENTRY = 0xFFFF
A7R3_LOAD_ADDR = 0xFE020000
A7R3_ENTRY = 0xFE020001
A7R3_CHUNK = 4084
LOAD_ADDR = 0xFE020000
MAX_RECORD_PAYLOAD = 512
RECORD_GAP = 0.0144
TRANSMIT_START = 0.5


def extract_a7r3_token_from_boot0(boot0_path: Path) -> int:
    """Read (V, C) from an A7R3 boot0 backup at +0x200 and return the unlock V.

    The BootROM requires ``crc32(V || C) == 0xFFFFFFFF``; V is the low 32-bit
    word. Neither V nor C is printed or written to disk by this function.
    """
    path = Path(boot0_path)
    with path.open("rb") as handle:
        handle.seek(0x200)
        raw = handle.read(8)
    if len(raw) != 8:
        raise ValueError(f"boot0 image too short to contain token at +0x200: {path}")
    if (zlib.crc32(raw) & 0xFFFFFFFF) != 0xFFFFFFFF:
        raise ValueError(f"boot0+0x200 failed BootROM crc32(V || C) == 0xFFFFFFFF check: {path}")
    return struct.unpack_from("<I", raw, 0)[0]


class BridgeError(RuntimeError):
    pass


class RamPayloadNotReady(BridgeError):
    """Bridge load finished, but the expected camera UART marker was absent."""
    pass


def list_ports() -> list[str]:
    """List CDC serial ports; this does not probe or reset a device."""
    try:
        from serial.tools import list_ports as serial_ports
    except ImportError as exc:
        raise BridgeError("pyserial is required: python3 -m pip install pyserial") from exc
    return sorted(port.device for port in serial_ports.comports() if port.vid == 0x2E8A)


def record(kind: int, value: int, payload: bytes = b"") -> bytes:
    body = struct.pack("<IHI", 10 + len(payload), kind, value) + payload
    return body + struct.pack("<I", zlib.crc32(body))


def boot_records(payload: bytes, addr: int = LOAD_ADDR, entry: int | None = None,
                 unlock_code: int | None = None):
    """Yield David's ROM records, including the camera specific unlock bypass."""
    if not payload:
        raise ValueError("empty payload")
    if addr < 0 or addr + len(payload) > 0x100000000:
        raise ValueError("payload address exceeds 32-bit range")
    yield record(0x0123, 0)
    for off in range(0, len(payload), MAX_RECORD_PAYLOAD):
        yield record(1, addr + off, payload[off:off + MAX_RECORD_PAYLOAD])
    if unlock_code is None:
        unlock_code = 0xDEADBEEF
        val = unlock_code.to_bytes(4, "little")
        val += (zlib.crc32(val) ^ 0xFFFFFFFF).to_bytes(4, "little")
        yield record(1, 0xFE02F398, val)
    yield record(0xFFFF, addr if entry is None else entry)
    yield record(0, unlock_code)
    yield record(0x0123, 0)


def arm32_records(stage1: bytes, token: int = ARM32_ROM_TOKEN):
    """Thumb entry, aligned chunks and matching opening/closing ROM records."""
    if not stage1 or len(stage1) > 8192:
        raise ValueError("invalid ARM32 first-stage length")
    if not 0 <= token <= 0xFFFFFFFF:
        raise ValueError("token must be uint32")
    yield record(0, token)
    for offset in range(0, len(stage1), A7R3_CHUNK):
        yield record(1, LOAD_ADDR + offset, stage1[offset:offset + A7R3_CHUNK])
    yield record(0xFFFF, LOAD_ADDR | 1)
    yield record(0, token)


def a7r3_boot_records(payload: bytes, token: int) -> list[bytes]:
    """PR-compatible name for the shared CXD90045 BootROM record sequence."""
    return list(arm32_records(payload, token))


class Bridge:
    def __init__(self, port: str, timeout: float = 5.0, serial_factory=None):
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        if serial_factory is None:
            try:
                import serial
            except ImportError as exc:
                raise BridgeError("pyserial is required: python3 -m pip install pyserial") from exc
            serial_factory = serial.Serial
        self.serial = serial_factory(port, 115200, timeout=min(timeout, 0.25))
        self.timeout = timeout

    def close(self):
        self.serial.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def send(self, kind: int, data: bytes = b""):
        if len(data) > 0xFFFF:
            raise ValueError("bridge packet too large")
        packet = bytes((kind,)) + struct.pack("<H", len(data)) + data
        if self.serial.write(packet) != len(packet):
            raise BridgeError("short serial write")

    def _exact(self, count: int, deadline: float) -> bytes:
        out = bytearray()
        while len(out) < count:
            if time.monotonic() >= deadline:
                raise BridgeError("bridge response timed out")
            chunk = self.serial.read(count - len(out))
            if chunk:
                out.extend(chunk)
        return bytes(out)

    def recv(self, deadline: float | None = None) -> tuple[int, bytes]:
        deadline = time.monotonic() + self.timeout if deadline is None else deadline
        header = self._exact(3, deadline)
        length = int.from_bytes(header[1:], "little")
        if length > 4100:
            raise BridgeError(f"invalid bridge response length {length}")
        return header[0], self._exact(length, deadline)

    def ack(self, on_uart=None) -> bytes:
        deadline = time.monotonic() + self.timeout
        while True:
            kind, data = self.recv(deadline)
            if kind == 0x81:
                return data
            if kind == 0x82:
                raise BridgeError("bridge error: " + data.decode("utf-8", "replace"))
            if kind == 0x83:
                if on_uart is not None:
                    on_uart(data)
                continue
            raise BridgeError(f"unexpected bridge event 0x{kind:02x}")

    def ping(self, on_uart=None, *, arm32=False) -> bytes:
        self.send(1)
        version = self.ack(on_uart=on_uart)
        if version not in VERSIONS and not (arm32 and version in (ARM32_SENDER, M3_SENDER)):
            raise BridgeError(f"unexpected bridge firmware version: {version!r}")
        return version

    def ping_a7r3(self, on_uart=None) -> bytes:
        """Ping an A7R3 push-pull bridge; accept only the a7r3-toolkit versions."""
        self.send(1)
        version = self.ack(on_uart=on_uart)
        if version not in A7R3_VERSIONS:
            raise BridgeError(f"unexpected A7R3 bridge firmware version: {version!r}")
        return version

    def reset(self, on_uart=None):
        self.send(2)
        self.ack(on_uart=on_uart)

    def carrier(self, enabled: bool, on_uart=None):
        self.send(3, bytes((bool(enabled),)))
        self.ack(on_uart=on_uart)

    def blob(self, data: bytes, on_uart=None):
        if len(data) > 4100:
            raise ValueError("ROM record exceeds bridge limit")
        self.send(4, data)
        self.ack(on_uart=on_uart)

    def baud(self, rate: int, on_uart=None):
        self.send(5, struct.pack("<I", rate))
        self.ack(on_uart=on_uart)

    def boot_payload(self, payload: bytes, *, addr: int = LOAD_ADDR,
                     entry: int | None = None, unlock_code: int | None = None,
                     sleep=time.sleep, on_stage=None, on_uart=None):
        """Reset camera and send RAM payload; caller must explicitly request this."""
        version = self.ping(on_uart=on_uart)
        if on_stage is not None:
            on_stage("ping_ack", version)
        self.reset(on_uart=on_uart)
        if on_stage is not None:
            on_stage("reset_ack", b"")
        self.carrier(True, on_uart=on_uart)
        if on_stage is not None:
            on_stage("carrier_on_ack", b"")
        try:
            sleep(TRANSMIT_START)
            records = list(boot_records(payload, addr, entry, unlock_code))
            for index, item in enumerate(records):
                self.blob(item, on_uart=on_uart)
                if on_stage is not None:
                    on_stage("record_ack", b"")
                if index + 1 < len(records):
                    sleep(RECORD_GAP)
        finally:
            self.carrier(False, on_uart=on_uart)
            if on_stage is not None:
                on_stage("carrier_off_ack", b"")

    def _check_idle(self, *, push_pull=False):
        self.send(9)
        status = self.ack()
        # v15 reports mode, GPIO function, level, pulls, drive and pending TX.
        if len(status) != 7 or status[:2] != b"\0\x05" or any(status[3:]):
            raise BridgeError("ARM32 bridge is not idle with open-drain output")

    def boot_arm32(self, stage1: bytes, *, camera_model="ILCE-7M4", on_stage=None, sleep=time.sleep,
                   monotonic=time.monotonic, token: int | None = None):
        """One reset and a bounded series of complete groups, then release TX.

        Neither the upstream stage1 nor its open-drain sender supplies the
        ARM64 UART ready line. The host checks the actual running code by USB.
        """
        if token is None:
            token = ARM32_ROM_TOKEN
        records = tuple(arm32_records(stage1, token))
        report = on_stage or (lambda name, data: None)
        version = self.ping(arm32=True)
        if camera_model in CXD90045_STORAGE_IDS and version != M3_SENDER:
            raise BridgeError("CXD90045 RAM entry requires the PP16 Multi adapter firmware")
        report("ping_ack", version)
        if version in (ARM32_SENDER, M3_SENDER):
            self._check_idle()
        try:
            self.carrier(True)
            report("carrier_on_ack", b"")
            self.reset()
            report("reset_ack", b"")
            sleep(0.1)
            deadline = monotonic() + (6 if camera_model in CXD90045_STORAGE_IDS else 15)
            while True:
                for item in records:
                    self.blob(item)
                    report("record_ack", b"")
                    sleep(RECORD_GAP if camera_model in CXD90045_STORAGE_IDS else 0.002)
                if monotonic() >= deadline:
                    break
                sleep(0.05)
        finally:
            self.carrier(False)
            report("carrier_off_ack", b"")
        if version in (ARM32_SENDER, M3_SENDER):
            self._check_idle()

    def wait_uart(self, needle: bytes, timeout: float, on_uart=None) -> bool:
        if not needle or timeout <= 0:
            raise ValueError("needle and timeout must be positive")
        self.baud(115200, on_uart=on_uart)
        deadline = time.monotonic() + timeout
        line = bytearray()
        try:
            while time.monotonic() < deadline:
                try:
                    kind, data = self.recv(min(deadline, time.monotonic() + self.timeout))
                except BridgeError as exc:
                    if "timed out" in str(exc):
                        continue
                    raise
                if kind != 0x83:
                    raise BridgeError(f"unexpected event while reading UART: 0x{kind:02x}")
                if on_uart is not None:
                    on_uart(data)
                line.extend(data)
                end = line.rfind(b"\n")
                if end >= 0:
                    if needle in line[:end]:
                        return True
                    del line[:end + 1]
            return False
        finally:
            self.baud(0, on_uart=on_uart)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Inspect or explicitly boot RP2040 uart_boot bridge")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("ports")
    ping = sub.add_parser("ping")
    ping.add_argument("port")
    boot = sub.add_parser("boot")
    boot.add_argument("port")
    boot.add_argument("payload", type=Path)
    boot.add_argument("--expect", default="fastboot ready")
    boot.add_argument("--expect-timeout", type=float, default=20)
    args = parser.parse_args(argv)
    try:
        if args.action == "ports":
            print("\n".join(list_ports()))
            return 0
        with Bridge(args.port) as bridge:
            if args.action == "ping":
                print(bridge.ping().decode("ascii"))
                return 0
            bridge.boot_payload(args.payload.read_bytes())
            if bridge.wait_uart(args.expect.encode(), args.expect_timeout,
                                on_uart=lambda data: print(data.decode("utf-8", "replace"), end="")):
                return 0
            raise BridgeError(f"UART did not report {args.expect!r}")
    except (BridgeError, OSError, ValueError) as exc:
        parser.exit(1, f"bridge: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
