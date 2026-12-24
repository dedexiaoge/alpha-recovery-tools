"""ILCE-7M3 resident USB updater admission, repair and USER startup plan."""
from __future__ import annotations

import hashlib
from pathlib import Path

from .m3_package import MODEL
from .stock_common import require
from .stock_fat import Fat
from .stock_sd import all_files, decode_version, version_text

ASSETS = Path(__file__).resolve().parent / "stock_assets/m3-usb"
# Five logical files shared by the reviewed 3.01 and 2.10 captures. Never
# substitute an entire partition from a different body.
FILES = {
    "BOOT/INITRD.IMG": "f2fb4bfd8645feda88fc0ef54ad2032fd3e55ae54f0349359c93725aa7938f8d",
    "BOOT/VMLINUX.BIN": "355db69ccfe3f1e5d6ee0c695e9ecf315834e4d542bfa6a78f8048fd3d43869e",
    "BOOT/KEMCO.TXT": "abcd32dcda49121ffc4e92312125b043f62ed374cfd09ee6af6789ba5e634210",
    "BOOT/LOADADDR.TXT": "a55bb7c1ef670cad21301679f75412bf2f81bfe713c3a83acd4b2b457523200d",
    "P1CHKSUM": "70c838c02c8778f7a079f47c2cd6acdcee798ddcd8422f7e51cf70d74ce46ba2",
}
P1_SIZE, P2_SIZE = 0x7f0000, 0x1400000


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _read_updater(raw):
    require(len(raw) == P1_SIZE, "UPDATER_PROFILE", "Unexpected M3 updater partition size")
    fs = Fat(raw)
    fs.validate_ownership()
    require(fs.read("DAT2") == bytes.fromhex("14000371") and len(fs.read("DAT3")) == 4,
            "UPDATER_MODEL", "M3 model identifier or region record mismatch")
    return fs


def inspect_environment(raw, *_args, **_kwargs):
    fs = _read_updater(raw)
    files = {name: fs.read(name) for name in FILES}
    require(all(_sha(data) == FILES[name] for name, data in files.items()),
            "UPDATER_PROFILE", "Resident M3 boot files differ from the trusted USB updater")
    manifest = b"".join(hashlib.md5(files[name]).hexdigest().encode() + b"  ./" +
                        name.lower().encode() + b"\n"
                        for name in ("BOOT/VMLINUX.BIN", "BOOT/INITRD.IMG"))
    require(manifest == files["P1CHKSUM"], "UPDATER_CHECKSUM", "M3 updater MD5 manifest mismatch")
    return dict(profile_id="m3-resident-usb-v1", camera_model=MODEL,
                initrd_sha256=FILES["BOOT/INITRD.IMG"], updater_environment_known=True,
                recovery_transport="usb", boot_files={k: {"sha256": FILES[k], "size": len(v)}
                                                      for k, v in files.items()})


def reconstruct(raw, package):
    """Use the current FAT allocation, preserving DAT2, DAT3 and every unrelated byte."""
    fs = _read_updater(raw)
    old = all_files(fs)
    expected = old.copy()
    replaced = []
    for name, digest in FILES.items():
        current = fs.read(name)
        if _sha(current) == digest:
            continue
        asset = ASSETS / Path(name).name.lower()
        data = asset.read_bytes()
        require(_sha(data) == digest, "STOCK_ASSET", f"Trusted M3 resource changed: {asset.name}")
        fs.replace(name, data)
        expected[name] = data
        replaced.append(name)
    candidate = fs.bytes()
    require(all_files(Fat(candidate)) == expected, "UPDATER_PROFILE", "Unrelated M3 files changed")
    environment = inspect_environment(candidate)
    return candidate, dict(camera_model=MODEL, dat_sha256=package["sha256"], environment=environment,
                           replaced_files=replaced, old_initrd_sha256=_sha(old["BOOT/INITRD.IMG"]),
                           target_initrd_sha256=FILES["BOOT/INITRD.IMG"],
                           initrd_replaced="BOOT/INITRD.IMG" in replaced,
                           checksum_repaired="P1CHKSUM" in replaced,
                           source="reviewed_m3_logical_files", candidate_sha256=_sha(candidate))


# Canonical long and short FAT entries for updater/mode observed on the camera.
_MODE_LFN = bytes.fromhex("416d006f006400650000000f0088ffffffffffffffffffffffff0000ffffffff")
_MODE_SFN = b"MODE       "


def _mode_slot(fs, directory, dat_entry):
    offsets = [off for c in fs.chain(directory)
               for off in range(fs.offset(c), fs.offset(c) + fs.cluster_size, 32)]
    raw = fs.data
    end = next((k for k, off in enumerate(offsets) if raw[off] == 0), len(offsets))
    for k in range(2, end - 1):
        a, b = offsets[k:k+2]
        if raw[a:a+32] != b"\xe5" + _MODE_LFN[1:] and raw[b:b+11] != b"\xe5" + _MODE_SFN[1:]:
            continue
        require(raw[a:a+32] == b"\xe5" + _MODE_LFN[1:] and raw[b:b+11] == b"\xe5" + _MODE_SFN[1:]
                and not raw[b+11] & ~0x27 and not any(raw[b+20:b+22]) and not any(raw[b+26:b+32]),
                "MODE", "Malformed deleted M3 MODE pair")
        if a // 512 == b // 512:
            return a, _MODE_LFN + b"M" + bytes(raw[b+1:b+32])
    require(end >= 2 and end + 2 < len(offsets), "MODE", "No space for M3 USER flag")
    a, b, last = offsets[end:end+3]
    require(a // 512 == b // 512 and b == a + 32 and not any(raw[a:b+32]) and raw[last] == 0
            and (raw[offsets[end-1]] == 0xe5 or raw[offsets[end-1]+11] != 0x0f),
            "MODE", "Unsafe M3 USER directory slots")
    short = bytearray(32)
    short[:11] = _MODE_SFN
    short[11] = 0x23
    short[13:20] = raw[dat_entry+13:dat_entry+20]
    short[22:26] = raw[dat_entry+22:dat_entry+26]
    return a, _MODE_LFN + bytes(short)


def trigger(settings, updater, package, expected_updater_sha256):
    require(_sha(updater) == expected_updater_sha256 and len(settings) == P2_SIZE,
            "M3_LAYOUT", "Unexpected M3 updater hash or settings size")
    environment = inspect_environment(updater)
    fs = Fat(settings)
    fs.validate_ownership()
    original = all_files(fs)
    directory = fs.entries().get("UPDATER")
    require(directory and directory[3] & 16, "MODE", "Missing UPDATER directory")
    entries = fs.entries(directory[1])
    require(set(entries) - {"MODE"} == {".", "..", "COMP", "DAT4"} and
            fs.read("UPDATER/COMP") == b"", "MODE", "Unexpected M3 update state or competing flags")
    entry, cluster, n, _ = fs.locate("UPDATER/DAT4")
    require(n == 2 and cluster >= 2 and not any(fs.data[entry+20:entry+22]),
            "DAT4", "Invalid M3 version record")
    current = version_text(decode_version(fs.read("UPDATER/DAT4")))
    expected = bytearray(settings)
    dat = fs.offset(cluster)
    expected[dat:dat+2] = bytes(2)
    if "MODE" in entries:
        _, start, length, attr = entries["MODE"]
        require(not (start or length or attr & ~0x27), "MODE", "Unexpected existing USER flag")
    else:
        off, pair = _mode_slot(fs, directory[1], entry)
        require(len(pair) == 64 and off // 512 != dat // 512, "MODE", "Invalid M3 flag geometry")
        expected[off:off+64] = pair
    candidate = bytes(expected)
    after = Fat(candidate)
    after.validate_ownership()
    require(all_files(after) == {**original, "UPDATER/MODE": b"", "UPDATER/DAT4": bytes(2)},
            "MODE", "M3 trigger affected unrelated files")
    changed = [i for i in range(0, len(settings), 512) if settings[i:i+512] != candidate[i:i+512]]
    offsets = [j for i in changed for j in range(i, i+512) if settings[j] != candidate[j]]
    return candidate, dict(candidate_sha256=_sha(candidate), host_dat_sha256=package["sha256"],
                           target_package_version=package["version"], updater_environment=environment,
                           sparse_sectors=[i // 512 for i in changed], recovery_transport="usb",
                           plan=dict(current=current, target="USER", temporary_gate="0.00",
                                     changed_offsets=offsets, changed_bytes=len(offsets)))


def transfer_complete(job_dir):
    """Only the firmware completion for this exact reboot retires the task."""
    import json
    from .write_transaction import digest
    job_dir = Path(job_dir)
    try:
        status = json.loads((job_dir / "native-status.json").read_text())
        claim = json.loads((job_dir / "native-write-claim.json").read_text())
        return (status.get("phase") == "complete_sent" and
                claim.get("status") == "WRITE_PENDING_UNKNOWN" and
                status.get("journal_sha256") == claim.get("journal_sha256") == digest(job_dir / "journal.json"))
    except (ValueError, OSError, AttributeError):
        return False
