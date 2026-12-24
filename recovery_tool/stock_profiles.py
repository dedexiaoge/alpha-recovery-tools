"""Model-specific stock SD initrd admission; no hardware or external disk I/O."""
from __future__ import annotations
import hashlib
from pathlib import Path

from .stock_common import require
from .stock_fat import Fat
from .stock_profile_data import CATALOG
from .sd_models import get_sd_model

BOOT_FILES = ("boot/initrd.img", "boot/vmlinux.bin", "boot/cxd90057.dtb",
              "boot/kemco.txt", "boot/loadaddr.txt", "p1chksum")
REQUIRED_BOOT_FILES = ("boot/initrd.img", "boot/vmlinux.bin", "p1chksum")


def package_for_hash(digest):
    return CATALOG['packages'].get(digest)


def inspect_package(path, *, camera_model="ILCE-7M4"):
    require(get_sd_model(camera_model).recovery_transport == "sd", "DAT_PROFILE", "This camera requires a USB updater")
    path = Path(path)
    with path.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    if camera_model != "ILCE-7M4":
        from .sd_card_prepare import package_metadata
        metadata = package_metadata(digest, path.stat().st_size)
        require(metadata["model"] == camera_model, "DAT_PROFILE",
                f"Selected DAT is not a verified {camera_model} package")
        return {"sha256": digest, "bytes": path.stat().st_size, **metadata}
    package = package_for_hash(digest)
    require(package is not None and path.stat().st_size == package['bytes'],
            'DAT_PROFILE', 'Sony DAT is not one of the verified official packages')
    return {'sha256': digest, **package}


R5_STOCK_INITRD_SHA256 = "d08fd6f7606aef23f31f244fbda3cb335c55172d2b8d7ef84746e77139694528"
R5_STOCK_INITRD_SIZE = 9_097_216


def initrd_profiles(catalogue=None, *, camera_model="ILCE-7M4"):
    """Known stock initrds for the selected model; kernels are retained live."""
    model = get_sd_model(camera_model)
    require(model.recovery_transport == "sd", "UPDATER_PROFILE", "This camera requires a USB updater")
    if camera_model == "ILCE-7RM5":
        return {"known-stock-initrd-ILCE-7RM5": {
            "versions": ["4.00"], "initrd": {"sha256": R5_STOCK_INITRD_SHA256,
                                              "size": R5_STOCK_INITRD_SIZE}}}
    if camera_model != "ILCE-7M4":
        _, size, digest = model.initrd_asset
        return {f"known-stock-initrd-{camera_model}": {
            "versions": [model.source_version], "initrd": {"sha256": digest, "size": size}}}
    catalogue = CATALOG if catalogue is None else catalogue
    return {key: {"versions": value["versions"], "initrd": value["files"]["boot/initrd.img"]}
            for key, value in catalogue["profiles"].items()}


def inspect_environment(image, catalogue=None, *, camera_model="ILCE-7M4"):
    """Admit model-specific stock initrd content with live kernel/initrd checksums."""
    model = get_sd_model(camera_model)
    require(model.recovery_transport == "sd", "UPDATER_PROFILE", "This camera requires a USB updater")
    fs = Fat(image)
    if camera_model in ("ILCE-7M4", "ILCE-7RM5"):
        # Keep the established M4/R5 boot-file admission contract.
        files = {name: fs.read(name) for name in BOOT_FILES}
    else:
        require(len(image) == model.updater_size, "UPDATER_PROFILE",
                f"Unexpected live updater size for {camera_model}: "
                f"expected={model.updater_size}, actual={len(image)}")
        files = {name: fs.read(name) for name in REQUIRED_BOOT_FILES}
        if model.platform == "arm64":
            # Newer stock boot directories can contain additional DTBs or
            # loader metadata. Validate/hash their existing structure without
            # requiring M4 filenames or using their content as a kernel gate.
            boot = fs.entries()["BOOT"]

            def read_optional(first, prefix):
                for name, (_, cluster, _, attr) in fs.entries(first).items():
                    if name in (".", ".."):
                        continue
                    path = prefix + name.lower()
                    if attr & 16:
                        read_optional(cluster, path + "/")
                    else:
                        files[path] = fs.read(path)

            read_optional(boot[1], "boot/")
    require(bool(files["boot/vmlinux.bin"]), "UPDATER_KERNEL", "Live updater kernel is empty")
    hashes = {name: {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
              for name, data in files.items()}
    matches = [(key, value) for key, value in initrd_profiles(catalogue, camera_model=camera_model).items()
               if value["initrd"] == hashes["boot/initrd.img"]]
    require(bool(matches), "UPDATER_PROFILE",
            f"Unknown stock initrd for {camera_model}: sha256={hashes['boot/initrd.img']['sha256']}")
    expected_checksums = b"".join(
        hashlib.md5(files[name]).hexdigest().encode() + b"  ./" + name.encode() + b"\n"
        for name in ("boot/vmlinux.bin", "boot/initrd.img"))
    require(files["p1chksum"] == expected_checksums, "UPDATER_CHECKSUM",
            "Stock MD5 checksum file differs from canonical live kernel/initrd records")
    return {"profile_id": matches[0][0], "camera_model": camera_model,
            "official_versions": sorted({version for _, value in matches for version in value["versions"]}),
            "boot_files": hashes, "initrd_sha256": hashes["boot/initrd.img"]["sha256"],
            "updater_environment_known": True,
            "SD_firmware_validation": "performed by original camera updater",
            "host_read_SD_card": False, "target_update_success_guaranteed": False}


def is_official_initrd(data, *, camera_model="ILCE-7M4"):
    actual = {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
    return any(profile["initrd"] == actual for profile in initrd_profiles(camera_model=camera_model).values())
