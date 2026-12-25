"""Offline stock SD MODE5 trigger for a structurally reviewed A7M4 layout.

FAT and MODE5 candidate logic adapted from MIT-licensed a7m4.sd_recovery.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

from .stock_common import StockRecoveryError, require
from .stock_fat import Fat
from .stock_profiles import CATALOG, inspect_environment, inspect_package

SETTINGS_SIZE = 20 * 1024 * 1024
# Exact Sony 6.02 artifacts previously verified on ILCE-7M4. Only digests are
# published; device images and per-camera settings remain outside this module.
STOCK_DAT_SHA256 = "ad6df47a0a93a46336b9920a0d8891d0c766f8c96fa68ebda8685f6c21621188"
STOCK_UPDATER_INITRD_SHA256 = "2aea454ee676c2019ea44026cb15421756ef0631ef45ce5311d168c0f8b318e5"
PROFILE = CATALOG

def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

def decode_version(raw):
    require(len(raw) == 2 and all((b >> 4) <= 9 and (b & 15) <= 9 for b in raw),
            'BCD', 'DAT4 is not a valid two-byte BCD version')
    minor, major = ((b >> 4) * 10 + (b & 15) for b in raw)
    return major * 100 + minor


def encode_version(value):
    require(isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 9999,
            'BCD', 'Version is outside the supported BCD range')
    major, minor = divmod(value, 100)
    return bytes(((minor // 10) * 16 + minor % 10, (major // 10) * 16 + major % 10))


def version_text(value):
    return f'{value // 100}.{value % 100:02d}'


def all_files(fs):
    files = {}
    def walk(first=None, prefix=''):
        for name, (_, cluster, _, attr) in fs.entries(first).items():
            if name in ('.', '..'):
                continue
            path = prefix + name
            if attr & 16:
                walk(cluster, path + '/')
            else:
                files[path] = fs.read(path)
    walk()
    return files


def make_trigger(original, *, expected_size=None):
    """Normalize SD flags within an explicitly selected settings partition size."""
    size = SETTINGS_SIZE if expected_size is None else expected_size
    require(type(size) is int and size >= 512 and size % 512 == 0 and len(original) == size,
            'SETTINGS_SIZE', 'Settings size differs from the selected partition layout')
    fs = Fat(original)
    before_files = all_files(fs)
    dat4_entry, cluster, size, _ = fs.locate('updater/dat4')
    require(size == 2 and cluster >= 2, 'DAT4_SIZE', 'DAT4 has an unexpected length or allocation')
    raw_version = fs.read('updater/dat4')
    try:
        current = version_text(decode_version(raw_version))
    except StockRecoveryError:
        current = None  # This field is overwritten, never used as an admission gate.
    root = fs.entries().get('UPDATER')
    require(root and root[3] & 16, 'UPDATER_DIR', 'The stock UPDATER directory is missing')
    slots = [off for c in fs.chain(root[1])
             for off in range(fs.offset(c), fs.offset(c)+fs.cluster_size, 32)]
    entries = fs.entries(root[1])
    allowed = [(fs.offset(cluster), 2)]
    removed, normalized, created, freed = [], [], [], []
    # LFN rows are not standalone files. When deleting a flag, retire its
    # adjacent LFN rows too, so a reused short-name slot cannot inherit them.
    def discard_lfn(entry):
        at = slots.index(entry)-1
        linked=[]
        while at >= 0:
            off=slots[at]
            if fs.data[off] in (0, 0xe5) or fs.data[off+11] != 0x0f: break
            linked.append(off);at-=1
        checksum=0
        for byte in fs.data[entry:entry+11]:
            checksum=(((checksum & 1)<<7)+(checksum>>1)+byte)&255
        for index,off in enumerate(linked,1):
            row=fs.data[off:off+32]
            require(row[0] == (index|0x40 if index == len(linked) else index) and
                    row[13] == checksum and row[12] == 0 and row[26:28] == b'\0\0',
                    'FLAG_LFN', 'Malformed long-name chain on update flag')
        for off in linked:
            fs.data[off]=0xe5;allowed.append((off,1))
        return bool(linked)
    for name in ('MODE1','MODE2','MODE3','MODE4','MODE6','MODE7','UINCOMP'):
        if name not in entries: continue
        entry = entries[name]
        require(not entry[3] & 16, 'BAD_MODE_FLAG', name+' must be a regular file')
        discard_lfn(entry[0])
        ranges, clusters = fs.delete_regular('updater/'+name)
        allowed.extend(ranges); freed.extend(clusters); removed.append(name)
    for name in ('MODE','MODE5'):
        if name not in entries: continue
        entry = entries[name]
        require(not entry[3] & 16, 'BAD_MODE_FLAG', name+' must be a regular file')
        had_lfn=discard_lfn(entry[0])
        if had_lfn: normalized.append(name)
        if entry[1] or entry[2]:
            ranges, clusters = fs.empty_regular('updater/'+name)
            allowed.extend(ranges); freed.extend(clusters)
            if name not in normalized: normalized.append(name)
    fs.replace('updater/dat4', b'\0\0')
    for name in ('MODE','MODE5'):
        if name in entries: continue
        chosen = None
        for index, off in enumerate(slots):
            if fs.data[off] not in (0,0xe5): continue
            # Do not inherit any unrelated live long-name chain.
            if index and fs.data[slots[index-1]] not in (0,0xe5) and fs.data[slots[index-1]+11] == 0x0f:
                require(fs.data[off] != 0, 'FLAG_LFN', 'Orphan long-name chain before UPDATER end marker')
                continue
            if fs.data[off] == 0:
                require(index+1 < len(slots), 'NO_DIRECTORY_ROOM', 'UPDATER needs an end marker slot')
                next_off=slots[index+1]
                fs.data[next_off]=0
                allowed.append((next_off,1))
            chosen=off
            break
        require(chosen is not None, 'NO_DIRECTORY_ROOM', 'UPDATER has insufficient existing slots')
        row=bytearray(32)
        row[:11]=name.encode('ascii').ljust(11,b' ')
        row[11],row[12]=0x20,8
        row[14:26]=original[dat4_entry+14:dat4_entry+26]
        require(row[20:22] == b'\0\0', 'FAT_HIGH_CLUSTER', 'Unexpected FAT12/16 high-cluster field')
        fs.data[chosen:chosen+32]=row
        allowed.append((chosen,32));created.append(name)
    candidate=fs.bytes()
    after=Fat(candidate)
    require(after.read('updater/mode') == after.read('updater/mode5') == b'', 'FLAG_VERIFY', 'Update flags failed readback')
    for name in ('MODE','MODE5'):
        require(after.locate('updater/'+name)[1:3] == (0,0), 'FLAG_VERIFY', 'Update flag is not clusterless')
    require(after.read('updater/dat4') == b'\0\0', 'GATE', 'Temporary version gate failed readback')
    files_after=all_files(after)
    expected_files={**before_files, 'UPDATER/DAT4':b'\0\0', 'UPDATER/MODE':b'', 'UPDATER/MODE5':b''}
    for name in removed: expected_files.pop('UPDATER/'+name)
    require(files_after == expected_files, 'FILES_CHANGED', 'Unexpected settings file content/set change')
    changes=[i for i,(a,b) in enumerate(zip(original,candidate)) if a != b]
    require(all(any(lo <= i < lo+n for lo,n in allowed) for i in changes),
            'UNEXPECTED_DIFF', 'Candidate changed bytes outside flags, DAT4 and owned FAT entries')
    require(after.read('Backup.bin') == before_files['BACKUP.BIN'], 'CALIBRATION_CHANGED', 'Camera-specific backup data changed')
    fat_unchanged=candidate[fs.fat_start:fs.root_start] == original[fs.fat_start:fs.root_start]
    return candidate, dict(current=current, current_raw=raw_version.hex(), target='slot1:/BODYDATA.DAT',
                          admission_basis='validated FAT settings structure and pinned updater environment',
                          target_version_known_to_host=False, temporary_gate='0.00',
                          created_flags=created, removed_flags=removed, normalized_flags=normalized,
                          freed_flag_clusters=freed, changed_bytes=len(changes), changed_offsets=changes,
                          changed_sectors=sorted({i//512 for i in changes}), allowed_ranges=allowed,
                          calibration_preserved=True, other_files_preserved=True, FAT_unchanged=fat_unchanged)


def inspect_sd_environment(image, config=PROFILE, *, camera_model="ILCE-7M4"):
    return inspect_environment(image, config, camera_model=camera_model)


def file_sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def dry_run(settings_path: Path, updater_path: Path, sd_dat_path: Path) -> dict:
    """Plan from fresh camera reads and the actual card file; never access a device.

    The caller must collect settings and updater via a verified Fastboot session.
    A matching host file does not prove that slot 1 will contain that card later.
    """
    settings_path, updater_path, sd_dat_path = map(Path, (settings_path, updater_path, sd_dat_path))
    package = inspect_package(sd_dat_path)
    dat_hash = package["sha256"]
    updater = inspect_sd_environment(updater_path.read_bytes(), PROFILE)
    original = settings_path.read_bytes()
    candidate, plan = make_trigger(original)
    return {
        "status": "OFFLINE_PLAN_ONLY",
        "product": "ILCE-7M4",
        "source_settings_sha256": digest(original),
        "source_updater_sha256": file_sha256(updater_path),
        "candidate_sha256": digest(candidate),
        "candidate_bytes": len(candidate),
        "stock_dat_sha256": dat_hash,
        "target_package_version": package["version"],
        "updater": updater,
        "plan": plan,
        "camera_write": False,
        "camera_reboot": False,
        "sd_slot_1_presence_verified": False,
        "camera_update_completed": False,
    }


def main(argv=None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Offline official Sony stock SD recovery plan; no device I/O")
    parser.add_argument("settings", type=Path, help="fresh nflasha2/settings read")
    parser.add_argument("updater", type=Path, help="fresh nflasha1/updater read")
    parser.add_argument("sd_dat", type=Path, help="BODYDATA.DAT on the SD card mounted by this host")
    args = parser.parse_args(argv)
    try:
        result = dry_run(args.settings, args.updater, args.sd_dat)
    except (StockRecoveryError, OSError) as exc:
        print(json.dumps({"error": str(exc), "code": getattr(exc, "code", type(exc).__name__)}), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
