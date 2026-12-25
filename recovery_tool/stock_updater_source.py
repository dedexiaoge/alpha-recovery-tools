"""Restore model-specific stock initrd content while retaining the live kernel.

Model-specific stock initrds are bundled in the local app; checksum files
are rebuilt from the retained kernel and selected initrd. The output retains every live byte outside the verified
initrd allocation, P1CHKSUM content, and initrd directory size. UFU decoding
for asset preparation follows the MIT-licensed a7m4.firmware host
implementation in the sibling source tree; its license is packaged with the
app. Runtime reconstruction does not decrypt the DAT again.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
import struct

from .stock_common import require
from .stock_fat import Fat
from .stock_common import StockRecoveryError
from .stock_profiles import inspect_environment, inspect_package, is_official_initrd, R5_STOCK_INITRD_SHA256
from .sd_models import SUPPORTED_GUIDED_MODELS, get_sd_model


DAT_SHA256 = "ad6df47a0a93a46336b9920a0d8891d0c766f8c96fa68ebda8685f6c21621188"
PLAIN_SHA256 = "4fd810b8d20ea239e0df01aded90687baef1ca2c8df208a7f58c4989f85799c3"
DAT_UPDATER_SHA256 = "696992b67a8a962b9d5f1a5cf17108b1a5fb4e77d1389a359e7e73ac88c6a103"
STOCK_INITRD_SHA256 = "2aea454ee676c2019ea44026cb15421756ef0631ef45ce5311d168c0f8b318e5"
ASSET_DIR = Path(__file__).resolve().parent / "stock_assets"
STOCK_FILES = {
    "boot/initrd.img": ("sony-602-initrd.img", 9_097_216, STOCK_INITRD_SHA256),
    "r5/boot/initrd.img": ("sony-r5-400-initrd.img", 9_097_216, R5_STOCK_INITRD_SHA256),
}


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _file_sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(4 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


INITRD_ASSETS = {model: get_sd_model(model).initrd_asset for model in SUPPORTED_GUIDED_MODELS}


def reconstruct(live_updater: bytes, sony_dat: Path | None = None, *,
                camera_model: str = "ILCE-7M4") -> tuple[bytes, dict]:
    """Repair only initrd/checksums in existing allocations, retaining the live kernel."""
    model = get_sd_model(camera_model)
    require(model.recovery_transport == "sd", "UPDATER_PROFILE", "This camera requires a USB updater")
    require(len(live_updater) == model.updater_size, "UPDATER_PROFILE",
            f"Unexpected live updater size for {camera_model}: "
            f"expected={model.updater_size}, actual={len(live_updater)}")
    require(camera_model in INITRD_ASSETS, "UPDATER_PROFILE", "Unsupported SD recovery model")
    package = inspect_package(sony_dat, camera_model=camera_model) if sony_dat is not None else None
    live = Fat(live_updater)
    kernel = live.read("boot/vmlinux.bin")
    require(bool(kernel), "UPDATER_KERNEL", "Live updater kernel is empty")
    old_initrd = live.read("boot/initrd.img")
    old_hash = _sha(old_initrd)
    inspection_failure = None
    try:
        environment = inspect_environment(live_updater, camera_model=camera_model)
    except StockRecoveryError as exc:
        environment = None
        inspection_failure = str(exc)
    if is_official_initrd(old_initrd, camera_model=camera_model):
        target_initrd = old_initrd
    else:
        name, size, expected = INITRD_ASSETS[camera_model]
        asset = ASSET_DIR / name
        require(asset.is_file(), "STOCK_ASSET", f"Missing bundled stock initrd for {camera_model}: {name}")
        target_initrd = asset.read_bytes()
        require(len(target_initrd) == size and _sha(target_initrd) == expected,
                "STOCK_ASSET", f"Bundled stock initrd differs from reviewed extraction for {camera_model}")
    checksums = b"".join(hashlib.md5(content).hexdigest().encode() + b"  ./" + path.encode() + b"\n"
                         for path, content in (("boot/vmlinux.bin", kernel),
                                               ("boot/initrd.img", target_initrd)))
    target_hash = _sha(target_initrd)
    initrd_changed = target_initrd != old_initrd
    checksum_changed = checksums != live.read("p1chksum")
    if initrd_changed:
        entry, first, _, attr = live.locate("boot/initrd.img")
        require(not attr & 16, "FAT_FILE", "Initrd must be a regular file")
        chain = live.chain(first)
        capacity = len(chain) * live.cluster_size
        require(len(target_initrd) <= capacity, "FAT_CAPACITY", "Stock initrd exceeds existing allocation")
        # Clear stale contents in this file's allocation, without changing FAT ownership.
        padded = target_initrd.ljust(capacity, b"\0")
        for index, cluster in enumerate(chain):
            offset = live.offset(cluster)
            live.data[offset:offset + live.cluster_size] = padded[index * live.cluster_size:(index + 1) * live.cluster_size]
        struct.pack_into("<I", live.data, entry + 28, len(target_initrd))
    if checksum_changed:
        require(not live.locate("p1chksum")[3] & 16, "FAT_FILE", "Checksum must be a regular file")
        live.replace("p1chksum", checksums)
    candidate = live.bytes() if initrd_changed or checksum_changed else live_updater
    verified = inspect_environment(candidate, camera_model=camera_model)
    check = Fat(candidate)
    changed = [index for index in range(0, len(candidate), 512)
               if candidate[index:index + 512] != live_updater[index:index + 512]]
    allowed = set()
    for path in ("boot/initrd.img", "p1chksum"):
        entry = check.locate(path)
        allowed.add(entry[0] // 512)
        for cluster in check.chain(entry[1]):
            offset = check.offset(cluster)
            allowed.update(range(offset // 512, (offset + check.cluster_size) // 512))
    require(all(offset // 512 in allowed for offset in changed),
            "UPDATER_PROFILE", "Candidate changed bytes outside initrd/checksum allocations")
    # The sector allowlist alone is too coarse for directory rows sharing a sector.
    expected = bytearray(live_updater)
    for path in ("boot/initrd.img", "p1chksum"):
        entry, first, _, _ = check.locate(path)
        expected[entry + 28:entry + 32] = candidate[entry + 28:entry + 32]
        for cluster in check.chain(first):
            offset = check.offset(cluster)
            expected[offset:offset + check.cluster_size] = candidate[offset:offset + check.cluster_size]
    require(bytes(expected) == candidate, "UPDATER_PROFILE", "Candidate changed bytes outside scoped file content/size")
    return candidate, {"source": "model_stock_initrd_repair" if changed else "verified_live_sony_stock_updater",
                       "camera_model": camera_model,
                       "dat_sha256": package["sha256"] if package else None,
                       "live_sha256": _sha(live_updater), "candidate_sha256": _sha(candidate),
                       "old_initrd_sha256": old_hash, "target_initrd_sha256": target_hash,
                       "initrd_replaced": initrd_changed, "checksum_repaired": checksum_changed,
                       "initial_inspection_failure": inspection_failure,
                       "environment": verified, "changed_sectors": [offset // 512 for offset in changed],
                       "camera_io": False}
