"""Offline M3 firmware tests. All USB and eMMC access is simulated."""
import ctypes as c
import hashlib
import io
from pathlib import Path
import socket
import struct
import tempfile
import threading
import unittest
from unittest.mock import patch
import zipfile
import zlib

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from recovery_tool import m3_elevation, m3_native, m3_package, m3_recovery, m3_windows
from recovery_tool import stock_trigger, write_transaction as tx
from recovery_tool.stock_common import StockRecoveryError
from recovery_tool.stock_fat import Fat
from recovery_tool.task_backend import Backend
from recovery_tool.test_stock_sd import settings_fixture
from test_sd_multimodel_backend import MemoryCamera


def _dat(key, model=0x71030014):
    """Generate a signed synthetic container. The production key never trusts it."""
    header = bytearray(512)
    header[:8] = b"UDTRFIRM"
    header[12:17], header[20], header[64] = b"0100U", ord("N"), ord("U")
    struct.pack_into("<H2xI", header, 32, 0x0210, model)
    struct.pack_into("<I", header, 8, zlib.crc32(header[12:]))
    block = bytearray(1024)
    block[4:516] = header
    struct.pack_into("<H", block, 2, 1020)
    struct.pack_into("<H", block, 0, sum(struct.unpack("<512H", block)) & 65535)
    iv = bytes(range(16))
    ecb = Cipher(algorithms.AES(hashlib.sha256(b"").digest()[:16]), modes.ECB()).encryptor()
    aes = bytes.fromhex("c1aa8f7c46341ffed15589fc8170a6bb5925e85f6282d7f95ba3fdf5d303e06b")
    cbc = Cipher(algorithms.AES(aes), modes.CBC(iv)).encryptor()
    data = ecb.update(block[:512]) + cbc.update(block[512:]) + bytes(1024) + iv
    data += key.sign(data, padding.PKCS1v15(), hashes.SHA256())
    raw = b"\x89UFU\r\n\x1a\n"
    for tag, content in ((b"DATV", bytes([1, 0, 0, 0])), (b"PROV", bytes([1, 0, 0, 0])),
                         (b"UDID", struct.pack(">IHHB3x", 1, 0x03e2, 0x054c, 2)), (b"FDAT", data)):
        raw += struct.pack(">I4s", len(content), tag) + content
    return raw + struct.pack(">I4sI", 4, b"DEND", zlib.crc32(raw))


def _entry(raw, pos, name, cluster, size, attr=0x20):
    stem, _, ext = name.partition(".") if name not in (".", "..") else (name, "", "")
    raw[pos:pos+11] = (stem.ljust(8) + ext.ljust(3)).encode()
    raw[pos+11] = attr
    struct.pack_into("<HI", raw, pos+26, cluster, size)


def _p1():
    # Real logical boot files in a synthetic FAT16 layout, with sentinel slack.
    raw = bytearray(m3_recovery.P1_SIZE)
    raw[510:512] = b"\x55\xaa"
    struct.pack_into("<HBHBHHBHH", raw, 11, 512, 1, 1, 1, 64, len(raw)//512, 0xf8, 64, 32)
    root, data = 65*512, 69*512
    struct.pack_into("<HHH", raw, 512, 0xfff8, 0xffff, 0xffff)
    _entry(raw, root, "BOOT", 2, 0, 16)
    cursor = 3
    for i, name in enumerate((*m3_recovery.FILES, "DAT2", "DAT3")):
        if name == "DAT2":
            value = bytes.fromhex("14000371")
        elif name == "DAT3":
            value = b"EU00"
        else:
            value = (m3_recovery.ASSETS / Path(name).name.lower()).read_bytes()
        pos = data + i*32 if name.startswith("BOOT/") else root + (i-3)*32
        _entry(raw, pos, Path(name).name, cursor, len(value))
        offset = data + (cursor-2)*512
        raw[offset:offset+len(value)] = value
        stop = cursor + (len(value)+511)//512
        for k in range(cursor, stop):
            struct.pack_into("<H", raw, 512+2*k, k+1 if k+1 < stop else 0xffff)
        cursor = stop
    raw[-32:] = b"!"*32
    return bytes(raw)


def _p2():
    raw = bytearray(settings_fixture(b"\x10\x02"))
    raw[4192:4224] = raw[4096:4128]
    raw[4096:4192] = bytes(96)
    _entry(raw, 4096, ".", 3, 0, 16)
    _entry(raw, 4128, "..", 0, 0, 16)
    _entry(raw, 4160, "COMP", 0, 0)
    return bytes(raw).ljust(m3_recovery.P2_SIZE, b"#")


class RecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.public = cls.key.public_key().public_bytes(serialization.Encoding.PEM,
                                                      serialization.PublicFormat.SubjectPublicKeyInfo)
        cls.raw = _dat(cls.key)

    def test_signature_model_crc_and_installer_extraction(self):
        with self.assertRaisesRegex(ValueError, "signature"):
            m3_package.inspect_stream(io.BytesIO(self.raw))
        with patch.object(m3_package, "PUBLIC_KEY", self.public), tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for extension in ("exe", "dmg"):
                path = root / ("Sony." + extension)
                with zipfile.ZipFile(path, "w") as archive:
                    archive.writestr("../../FirmwareData_test.dat", self.raw)
                dat, package = m3_package.prepare(path, root / extension)
                self.assertEqual(package["version"], "2.10")
                self.assertEqual(package["sha256"], tx.digest(dat))
                self.assertEqual(dat.read_bytes(), self.raw)
            with self.assertRaisesRegex(StockRecoveryError, "model"):
                m3_package.inspect_stream(io.BytesIO(_dat(self.key, 42)))
            bad = bytearray(self.raw)
            bad[-20] ^= 1
            with self.assertRaisesRegex(StockRecoveryError, "CRC"):
                m3_package.inspect_stream(io.BytesIO(bad))
            struct.pack_into(">I", bad, len(bad)-4, zlib.crc32(bad[:-12]))
            with self.assertRaisesRegex(ValueError, "signature"):
                m3_package.inspect_stream(io.BytesIO(bad))

    def test_no_sd_or_unverified_paths(self):
        with tempfile.TemporaryDirectory() as folder:
            for kwargs in (dict(sd_ready=True), dict(recovery_transport="sd"), {}):
                with self.assertRaises(ValueError):
                    Backend().prepare("stock_sd_recovery", dict(camera_model="ILCE-7M3", **kwargs), Path(folder)/"task")
        with self.assertRaisesRegex(stock_trigger.RestoreError, "USB"):
            stock_trigger.build(b"", b"", camera_model="ILCE-7M3")

    def test_reconstruct_rejects_unrecognized_body_and_repairs_only_trusted_files(self):
        pristine = _p1()
        bad = Fat(pristine)
        bad.replace("DAT2", b"FAKE")
        with self.assertRaisesRegex(StockRecoveryError, "model"):
            m3_recovery.reconstruct(bad.bytes(), {"sha256": "a"*64})
        damaged = Fat(pristine)
        for name in m3_recovery.FILES:
            data = damaged.read(name)
            damaged.replace(name, bytes([data[0] ^ 1]) + data[1:])
        rebuilt, info = m3_recovery.reconstruct(damaged.bytes(), {"sha256": "a"*64})
        self.assertEqual(rebuilt, pristine)
        self.assertEqual(set(info["replaced_files"]), set(m3_recovery.FILES))

    def test_confirmed_recovery_repairs_before_user_mode_and_never_replays(self):
        pristine = _p1()
        damaged = Fat(pristine)
        initrd = damaged.read("boot/initrd.img")
        damaged.replace("boot/initrd.img", bytes([initrd[0] ^ 1]) + initrd[1:])
        sec = bytearray(512)
        sec[:4] = b"8246"
        struct.pack_into("<8I", sec, 32, 0x10000, len(pristine), 1, 1,
                         0x800000, m3_recovery.P2_SIZE, 1, 1)
        camera = MemoryCamera(damaged.bytes(), _p2(), bytes(sec))
        backend = Backend(transport_factory=lambda: camera)

        def transfer(job, path, package, progress):
            self.assertEqual(camera.reboots, 1)
            self.assertEqual(camera.images["nflasha1"], pristine)
            settings = Fat(camera.images["nflasha2"])
            self.assertEqual(settings.read("updater/dat4"), bytes(2))
            self.assertEqual(settings.read("updater/mode"), b"")
            self.assertNotIn("MODE5", settings.entries(3))
            self.assertEqual(settings.read("backup.bin"), Fat(_p2()).read("backup.bin"))
            receipt = m3_native.Receipt(job, progress)
            receipt.emit("before_native_transfer", bytes=0, total=package["fdat_size"])
            receipt.emit("native_payload_camera_okay", bytes=package["fdat_size"], total=package["fdat_size"])
            receipt.emit("complete_sent")

        with tempfile.TemporaryDirectory() as folder, patch.object(m3_package, "PUBLIC_KEY", self.public), \
                patch.object(Backend, "_transport", return_value=camera), \
                patch.object(tx, "_write_response", side_effect=camera.flash), \
                patch.object(m3_native, "transfer", side_effect=transfer) as send:
            job, dat = Path(folder)/"task", Path(folder)/"firmware.dat"
            dat.write_bytes(self.raw)
            backend.prepare("stock_sd_recovery", {"camera_model": "ILCE-7M3", "dat": str(dat)}, job)
            ready = backend.stock_plan(job)
            self.assertEqual(ready["status"], "READY", ready)
            self.assertEqual(backend.stock_run(job)["status"], "NO_WRITE")
            self.assertFalse(camera.reboots)
            dat.write_bytes(self.raw[:-1])
            self.assertEqual(backend.stock_run(job, confirmed_plan_digest=ready["plan_digest"])["status"], "NO_WRITE")
            self.assertFalse(any(evt == "write" for evt, _ in camera.events))
            dat.write_bytes(self.raw)
            send.side_effect = PermissionError("Administrator denied")
            waiting = backend.stock_run(job, confirmed_plan_digest=ready["plan_digest"])
            self.assertEqual(waiting["status"], "NEEDS_USER_ACTION", waiting)
            self.assertIn("Administrator denied", waiting["summary"])
            self.assertEqual(backend.stock_run(job)["status"], "NEEDS_USER_ACTION")
            retry = backend.stock_plan(job)
            self.assertEqual(retry["status"], "READY")
            self.assertTrue(retry["requires_confirmation"])
            self.assertFalse(retry["confirmation_recorded"])
            self.assertEqual(camera.reboots, 1)
            send.assert_called_once()
            send.reset_mock()
            send.side_effect = transfer
            result = backend.stock_run(job, confirmed_plan_digest=retry["plan_digest"])
            self.assertEqual(result["status"], "VERIFIED", result)
            self.assertEqual(backend.stock_run(job)["status"], "VERIFIED")
            self.assertEqual(backend.verify(job)["status"], "VERIFIED")
            self.assertEqual(camera.reboots, 1)
            send.assert_called_once()
            (job / "native-status.json").unlink()
            self.assertEqual(backend.stock_run(job, confirmed_plan_digest=ready["plan_digest"])["status"],
                             "UNKNOWN_AFTER_WRITE")
            send.assert_called_once()

    def test_broker_claim_is_durable_and_bound_to_journal(self):
        one, two = socket.socketpair()
        with tempfile.TemporaryDirectory() as folder, one, two:
            root = Path(folder)
            tx.durable_json(root / "journal.json", {"status": "REBOOT_ACKNOWLEDGED"})
            receipt = m3_native.Receipt(root, None)
            package = {"bytes": 4, "fdat_size": 3}
            failures = []

            def fake_helper():
                try:
                    with two.makefile("rb") as reader:
                        m3_elevation._send(two, {"nonce": "ok"})
                        self.assertEqual(m3_elevation._read(reader), {"bytes": 4})
                        self.assertEqual(reader.read(4), b"host")
                        remote = m3_elevation._RemoteReceipt(two, reader)
                        remote.emit("before_native_transfer", bytes=0, total=3)
                        self.assertTrue((root / "native-write-claim.json").exists())
                        remote.emit("native_payload_camera_okay", bytes=3, total=3)
                        remote.emit("complete_sent")
                        m3_elevation._send(two, {"phase": "done"})
                except Exception as exc:
                    failures.append(exc)
                    two.shutdown(socket.SHUT_RDWR)

            worker = threading.Thread(target=fake_helper)
            worker.start()
            m3_elevation._serve(one, "ok", io.BytesIO(b"host"), package, receipt)
            worker.join()
            self.assertFalse(failures)
            self.assertTrue(m3_recovery.transfer_complete(root))
            with self.assertRaises(FileExistsError):
                receipt.emit("before_native_transfer", bytes=0, total=3)
            tx.durable_json(root / "journal.json", {"status": "changed"})
            self.assertFalse(m3_recovery.transfer_complete(root))

    def test_windows_ioctl_fixed_sense_and_short_write(self):
        def fake_ioctl(handle, opcode, pointer, length, out, outlen, count, overlapped):
            request = pointer._obj
            count._obj.value = length
            self.assertEqual(opcode, 0x4d014)
            self.assertEqual(request.io.data % 4096, 0)
            if request.io.read:
                request.io.status = 2
                request.sense[0], request.sense[2] = 0x70, 9
                request.sense[12], request.sense[13] = 129, 129
            else:
                self.assertEqual(c.string_at(request.io.data, request.io.size), b"123")
                request.io.size -= 1
            return 1
        driver = m3_windows._Driver(None, fake_ioctl)
        self.assertEqual(driver.sendReadCommand(m3_windows._CDB, 512), ((9,129,129), b""))
        with self.assertRaisesRegex(OSError, "Incomplete"):
            driver.sendWriteCommand(m3_windows._CDB, b"123")
        with self.assertRaises(ValueError):
            driver.sendWriteCommand(b"wrong", b"123")
