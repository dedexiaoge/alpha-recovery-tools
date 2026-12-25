"""Identities for the experimental paired ARM32 RAM route.

The ABI, serial framing and USB handoff follow dino2048/zv-e10-toolkit.
See THIRD_PARTY_NOTICES.md. The payload's ZVE10 names identify the code,
not the connected camera. M3 uses the separately verified PP16/R3 pair.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path

from .bridge import LOAD_ADDR as STAGE1_ADDR
from .sd_models import get_sd_model

UPSTREAM = ("https://github.com/dino2048/zv-e10-toolkit/tree/"
            "ea8739294e2691f697e4174a4084414e3dee2bb5/fastboot")
ASSET_DIR = Path(__file__).resolve().parent / "stock_assets"
ARM32_ASSETS = (
    ("arm32-stage1.bin", 7636, "8573b5d1a1e18b0b71269d3f163f9fec56ecbbd9544693a5b73687968bab9f19"),
    ("arm32-stage2-flash.bin", 10228, "902ed1050f49c84e024f83045ccd512592da66d3c2f5b93578db6f38572fff56"),
)
ARM32_PRODUCT = "ZVE10"
ARM32_USB_SERIAL = "ZVE10-fastboot"
ARM32_STAGE2_SERIAL = b"ZVE10-stage2"
ARM32_STAGE2_VERSION = b"stage2-flash-20261026"
# The final .data word changes during enumeration. The callbacks used by
# stage2 are in the immutable prefix pinned by upstream tools/check_abi.py.
STAGE1_IMMUTABLE_SIZE = 0x1DD0
STAGE2_ADDR = 0xFE300000


def uses_pair(camera_model: str) -> bool:
    if camera_model == "ILCE-7RM3":
        return True
    return get_sd_model(camera_model).platform == "arm32"


M3_ASSETS = (
    ("m3-usb/stage1.bin", 6516, "aade8d1fde6ecb6d931971ec3364590b6ddd0b6e9c8bb6247ff1471d70d96d22"),
    ("m3-usb/stage2-raw.bin", 7476, "33714d3201a7521858820f7a8b517516435dc329cacbfef5dd79f419d20465ec"),
)
M3_STAGE2_VERSION = b"m3-stage2-raw-20261216"
R3_ASSETS = (
    ("m3-usb/stage1.bin", 6516, "aade8d1fde6ecb6d931971ec3364590b6ddd0b6e9c8bb6247ff1471d70d96d22"),
    ("a7r3-usb/stage2-flash.bin", 7532, "b0167a9f2876d638726bfa06b21bb62705854f9985a0f5f3aedca99baa395ea9"),
)
R3_STAGE2_VERSION = b"a7r3-stage2-flash-20261127"

def profile(camera_model="ILCE-7M4"):
    if camera_model == "ILCE-7RM3":
        return dict(product="A7R3", stage1_serial="A7R3-fastboot", stage2_serial=b"A7R3-stage2",
                    stage2_version=R3_STAGE2_VERSION, immutable_size=0x1970, assets=R3_ASSETS)
    if camera_model == "ILCE-7M3":
        return dict(product="A7R3", stage1_serial="A7R3-fastboot", stage2_serial=b"A7R3-stage2",
                    stage2_version=M3_STAGE2_VERSION, immutable_size=0x1970, assets=M3_ASSETS)
    return dict(product=ARM32_PRODUCT, stage1_serial=ARM32_USB_SERIAL, stage2_serial=ARM32_STAGE2_SERIAL,
                stage2_version=ARM32_STAGE2_VERSION, immutable_size=STAGE1_IMMUTABLE_SIZE, assets=ARM32_ASSETS)

def pair_metadata(camera_model="ILCE-7M4") -> dict:
    if camera_model == "ILCE-7RM3":
        return {"payload_sha256": R3_ASSETS[0][2], "stage2_sha256": R3_ASSETS[1][2],
                "payload_source": "https://github.com/Kevin2651486613/a7r3-toolkit/tree/bfe803a4072bb41874832a58dac7932f5c7b53e0/fastboot",
                "hardware_tested": True, "rom_token_verified": True, "storage_payload_hardware_tested": True}
    if camera_model == "ILCE-7M3":
        return {"payload_sha256": M3_ASSETS[0][2], "stage2_sha256": M3_ASSETS[1][2],
                "payload_source": "https://github.com/Kevin2651486613/a7r3-toolkit/tree/bfe803a4072bb41874832a58dac7932f5c7b53e0/fastboot",
                "hardware_tested": True, "rom_token_verified": True, "storage_payload_hardware_tested": False}

    return {"payload_sha256": ARM32_ASSETS[0][2], "stage2_sha256": ARM32_ASSETS[1][2],
            "payload_source": UPSTREAM, "hardware_tested": False, "rom_token_verified": False}


@dataclass(frozen=True)
class RamPair:
    stage1: bytes
    stage2: bytes
    camera_model: str = "ILCE-7M4"

    def __post_init__(self):
        for data, (name, size, digest) in zip((self.stage1, self.stage2), profile(self.camera_model)["assets"]):
            if type(data) is not bytes or len(data) != size or hashlib.sha256(data).hexdigest() != digest:
                raise ValueError(f"Pinned ARM32 RAM payload changed: {name}")


def load_pair(camera_model="ILCE-7M4") -> RamPair:
    return RamPair(*((ASSET_DIR / name).read_bytes() for name, _, _ in profile(camera_model)["assets"]), camera_model=camera_model)
