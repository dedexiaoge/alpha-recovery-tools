"""Read signed ILCE-7M3 USB packages without launching the desktop installer."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import struct
import subprocess
import sys
import zipfile
import zlib

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, utils
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .stock_common import require

MODEL = "ILCE-7M3"
MAX_DAT = 1 << 30
# Public verification key from the reviewed M3 resident updater.
PUBLIC_KEY = b"""-----BEGIN PUBLIC KEY-----
MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAwGA8EGZ1BtR4sXYKrew+
1sdV649nZ65jFbP23hGVAG2jldI42AOJNlxnapNxWCjJav2rZ1n4M9AvTjfHr/MD
M6BUjzLn9GW09DXbkKs1TYBdM1d5/ZJDkZx5z2nrQFaNs/GYc28KxnWgU6CiW1F8
cCrw3y5u9mh4rzXpVJh4pZIE2C7jf9/gGhKvIv8FJouGUFy8+JNo0rV0+Vl7a01q
I67f+0ocw0XwI1QiRXCML79YQ35yOWvgwYtXyl4R11CIEHW3TXLrgnoxNqBM/Cin
9FSQJyv1VSBccyBYlc2hVdOjuaFGq8et9eqh/rzl9UBNuxiNox9uwbdLHcHyj5f8
5QIDAQAB
-----END PUBLIC KEY-----
"""


def _check(test, message):
    require(test, "M3_PACKAGE", message)


def _header(first, iv):
    # Sony CXD90045 uses ECB for the first 512 bytes and CBC thereafter.
    # Decrypt one 1024-byte block to identify the signed model and version.
    ecb = Cipher(algorithms.AES(hashlib.sha256(b"").digest()[:16]), modes.ECB()).decryptor()
    key = bytes.fromhex("c1aa8f7c46341ffed15589fc8170a6bb5925e85f6282d7f95ba3fdf5d303e06b")
    cbc = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    block = ecb.update(first[:512]) + cbc.update(first[512:])
    words = struct.unpack("<512H", block)
    _check(words[1] == 1020 and (sum(words[1:]) & 0xffff) == words[0],
           "Invalid signed firmware block")
    h = block[4:516]
    _check(h[:8] == b"UDTRFIRM" and h[12:17] == b"0100U" and h[20] == ord("N")
           and zlib.crc32(h[12:]) == struct.unpack_from("<I", h, 8)[0],
           "Unsupported firmware header or mode")
    _check(struct.unpack_from("<I", h, 36)[0] == 0x71030014, "Firmware model is not ILCE-7M3")
    _check(b"U" in h[64::16], "Missing USER firmware filesystem")
    minor, major = h[32:34]
    _check(0 < major < 10 and max(minor >> 4, minor & 15) <= 9, "Invalid firmware version")
    return f"{major}.{minor:02x}"


def inspect_stream(stream):
    """Validate the entire container and signed FDAT before any camera operation."""
    stream.seek(0, 2)
    size = stream.tell()
    _check(1400 <= size <= MAX_DAT, "Invalid Sony DAT size")
    stream.seek(0)
    sha = hashlib.sha256()
    crc = 0

    def take(count, *, checksum=True):
        nonlocal crc
        raw = stream.read(count)
        _check(len(raw) == count, "Truncated Sony DAT")
        sha.update(raw)
        if checksum:
            crc = zlib.crc32(raw, crc)
        return raw

    _check(take(8) == b"\x89UFU\r\n\x1a\n", "Select an original Sony FirmwareData DAT")
    fields = {}
    for name in (b"DATV", b"PROV", b"UDID", b"FDAT"):
        n, tag = struct.unpack(">I4s", take(8))
        _check(tag == name and n > 0 and n <= size - stream.tell(), "Invalid DAT chunk")
        if name != b"FDAT":
            _check(n <= 4096, "Oversized DAT metadata")
            fields[name] = take(n)
    _check(fields[b"DATV"] == b"\x01\x00\x00\x00" and fields[b"PROV"] == b"\x01\x00\x00\x00",
           "Unsupported Sony DAT protocol or lens package")
    udid = fields[b"UDID"]
    _check(len(udid) >= 12 and 4 + int.from_bytes(udid[:4], "big") * 8 == len(udid)
           and (0x03e2, 0x054c, 2) in struct.iter_unpack(">HHB3x", udid[4:]),
           "Package lacks the Sony USB updater descriptor")
    offset = stream.tell()
    _check(n >= 1296 and (n - 272) % 1024 == 0 and offset + n + 12 == size,
           "Invalid FDAT extent")
    first = take(1024)
    signed = hashlib.sha256(first)
    remaining = n - 1296
    while remaining:
        chunk = take(min(remaining, 4 << 20))
        signed.update(chunk)
        remaining -= len(chunk)
    iv = take(16)
    signed.update(iv)
    signature = take(256)
    _check(take(12, checksum=False) == struct.pack(">I4sI", 4, b"DEND", crc), "DAT CRC mismatch")
    try:
        serialization.load_pem_public_key(PUBLIC_KEY).verify(
            signature, signed.digest(), padding.PKCS1v15(), utils.Prehashed(hashes.SHA256()))
    except InvalidSignature as exc:
        raise ValueError("Sony updater signature verification failed") from exc
    return dict(model=MODEL, version=_header(first, iv), bytes=size, sha256=sha.hexdigest(),
                fdat_offset=offset, fdat_size=n, rsa_verified=True)


def _extractor():
    names = ("7zz", "7z", "7z.exe", "7zz.exe")
    roots = [Path(__file__).resolve().parent / "stock_assets/m3-usb"]
    if getattr(sys, "_MEIPASS", None):
        roots.insert(0, Path(sys._MEIPASS))
    roots.extend((Path("/opt/homebrew/bin"), Path("/usr/local/bin"), Path("/usr/bin")))
    if os.name == "nt":
        roots.append(Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "7-Zip")
    for root in roots:
        for name in names:
            tool = root / name
            if tool.is_file():
                return str(tool)
    raise ValueError("7-Zip is required to read this installer. Select its original FirmwareData DAT instead.")


def _copy(source, target):
    while chunk := source.read(2 << 20):
        _check(target.tell() + len(chunk) <= MAX_DAT, "Firmware exceeds the supported size")
        target.write(chunk)


def _extract(path, target):
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            members = [item for item in archive.infolist()
                       if Path(item.filename.replace("\\", "/")).match("FirmwareData_*.dat")]
            _check(len(members) == 1, "Expected one FirmwareData DAT in the installer")
            with archive.open(members[0]) as src:
                _copy(src, target)
        return
    # Stream only file data, never create a path from an archive member name.
    command = [_extractor(), "x", "-so", "-bd", "-y", "-r", str(path), "FirmwareData_*.dat"]
    with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as process:
        try:
            _copy(process.stdout, target)
            _check(process.wait() == 0 and target.tell() > 0,
                   "Could not extract FirmwareData DAT from the installer")
        finally:
            if process.poll() is None:
                process.kill()


def prepare(path, job_dir):
    path = Path(path).resolve()
    _check(path.is_file(), "Original Sony firmware file required")
    if path.suffix.lower() == ".dat":
        with path.open("rb") as stream:
            return path, inspect_stream(stream)
    _check(path.suffix.lower() in (".exe", ".dmg"), "Select an original Sony DAT, EXE or DMG")
    job_dir.mkdir(mode=0o700, parents=True, exist_ok=False)
    dest = job_dir / "FirmwareData_ILCE7M3.dat"
    try:
        with dest.open("xb+") as stream:
            _extract(path, stream)
            stream.flush()
            os.fsync(stream.fileno())
            package = inspect_stream(stream)
        return dest, package
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
