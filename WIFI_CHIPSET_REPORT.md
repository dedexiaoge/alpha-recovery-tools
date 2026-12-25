# Sony ILCE-7M4 Wi-Fi and Bluetooth chipset report

Analysis date: 2026-12-14, America/Chicago. Method: offline static analysis of existing plaintext camera backups, corroborated against public kernel sources and manufacturer documentation.

## Result

The inspected A7M4 production-system material consistently targets **Broadcom BCM4339 Wi-Fi/Bluetooth**, using **SDIO for Wi-Fi** and **UART HCI for Bluetooth**. This conclusion is supported by the wireless firmware's internal identity, matching product-library loading code and NVRAM selection, and an independently identified Bluetooth patch. It is substantially stronger than finding a generic Broadcom kernel driver.

**Exact physical silicon stepping remains unobserved.** The WLAN firmware identifies its target as `4339a0`; that establishes an A0-targeted firmware build, not a register read of the fitted chip. The board/module manufacturer and package part number are also not established.

**Sony's A7CR 2.01 kernel-source release alone does not identify the A7CR's fitted wireless chip, and cannot establish the A7M4's chip by analogy.** The compared product-source releases share their configuration and generic wireless support. The A7M4 identification above instead comes from its own production-system artifacts.

| Requested field | Finding | Confidence and scope |
| --- | --- | --- |
| Wi-Fi manufacturer/model | Broadcom BCM4339 design/family; related public documentation is now under Cypress/Infineon CYW4339 | Very high for this camera firmware's intended target; no physical marking/runtime chip-ID observation |
| Bluetooth manufacturer/model | Broadcom BCM4339 target, consistent with the Wi-Fi/BT combo | Very high static target identification; physical die/module integration is inferred from converging evidence and vendor documentation |
| Silicon revision | WLAN target string `4339a0`; actual silicon stepping unresolved | High for firmware target, insufficient for definitive hardware stepping |
| Wi-Fi host bus | SDIO, with Sony MMC wrapper and out-of-band IRQ support | Very high for configured implementation; negotiated bus speed/width not observed |
| Bluetooth host bus | UART HCI, `/dev/ttyBT` or fallback `/dev/ttyAMA3` | Very high for implemented startup/transport path; selected live device node not observed |
| Linux Wi-Fi driver | `bcmdhd.ko`, Broadcom Dongle Host Driver `1.141.67.31 (r729636)` | Direct embedded driver-banner evidence (`.modinfo` has no `version=` field) |
| Driver ABI | `4.9.337-scel SMP preempt mod_unload aarch64` | Direct `.modinfo` evidence |
| Normal Wi-Fi firmware | `/usr/wlan/bcm/bcm4339.bin`, `6.37.39.137 (r729873 CY)`, FWID `01-f1818b4`, microcode `918.2020` | Direct embedded banner; this is the shipped normal image, not a sampled running banner |
| Manufacturing Wi-Fi firmware | `/usr/wlan/bcm/bcm4339_mfg.bin`, same release/microcode, FWID `01-13ad24fc` | Direct embedded banner; alternate manufacturing target |
| Normal BT patch | `/usr/bin/bt_firm.hcd`, internal identifier `BCM4339 37.4MHz Sony DI 152H-0178` | Direct internal identity plus startup selection and complete HCD parsing |
| Alternate BT patch | `/usr/bin/bt_firm_sar.hcd`, identifier `BCM4339 37.4MHz Sony DI 152H-0100` | Direct internal identity; conditional adjustment path |
| Bluetooth host stack | Broadcom BSA, `BSA0106_01.61.00` | Direct string/symbol evidence; not the Bluetooth controller protocol version |
| Wi-Fi MAC architecture | FullMAC / dongle firmware, not a host `mac80211` SoftMAC implementation | Very high, combining DHD/firmware implementation and source configuration |
| Live SDIO vendor/device ID; HCI manufacturer/revision responses | Not available from this analysis | Unresolved; no live device access was performed |

## 1. Inputs, preservation and firmware inventory

At the initial inspection the hbs SSD was not mounted. Existing local historical A7M4 backup material was sufficient to establish the result. The user subsequently attached hbs for the supplemental cross-check below. Initial inputs came from the existing directory:

```text
/Users/bmomark/Documents/Codes/a74-mbpm1/tasks/
  camera-recovery-tool-evidence/baseline-602-20261113/decrypted/
```

These were **already plaintext** before this investigation. No encrypted package was decoded and no encryption/access control was bypassed. Each relevant image was copied into `.local/wifi-chipset-20261214/inputs/`, hashed, and inspected only through the copy. Original and copy hashes were rechecked after analysis.

The historical capture is labelled **6.02** by its existing provenance. The inspected normal-system build identifier is `30181_18.2026041801`; this run did not independently map that internal identifier to a public firmware-version field. Treat 6.02 as historical provenance rather than a newly decoded firmware-version result. Sony's separately downloaded public source release is labelled 6.00.

| Image | Bytes | Format/role | SHA-256 |
| --- | ---: | --- | --- |
| `nflasha03.decrypted.bin` | 78,643,200 | FAT filesystem; normal-system kernel, normal-system `initrd.img`, CP/support binaries and a BT patch | `81dccaf2743cdc6b723e365aae83384c633513e0ad0b1f4ef25aafcead0d7e39` |
| `nflasha07.decrypted.bin` | 16,777,216 | ext2 root filesystem; mount table and core libraries | `3bcae9fb45dfd64e104cbff379433a9eec7f0bb0458580f1c4b7d660eeda1ab3` |
| `nflasha15.decrypted.bin` | 681,574,400 | ext2 application filesystem, mounted at `/usr`; wireless modules, libraries, firmware and configuration | `5a89acf17905434d1c89dc69658f28a72cceebff270d799c5edf10a1457997ce` |

The existing capture directory also contains plaintext partitions 1, 2, 4, 5, 6, 8, 10, 11, 12, 13, 18 and 23. They were not needed for this wireless result and were not exhaustively extracted. This is an inventory of accessible material, not a fresh complete-camera acquisition. P1's update-environment initrd is distinct from the **normal-system P3 initrd** used here.

The P7 mount table at `p7-root/sbin/initrc/fstab:8` explicitly maps `/dev/nflasha15` to `/usr` as read-only ext2. That establishes the runtime prefix used for the P15 paths below. P3's `initrd.img` is itself ext2. Its raw `vmlinux.bin` has the ARM64 Linux Image header; inspected modules/libraries are ELF64 little-endian AArch64 (`e_machine=183`).

The normal kernel embeds Linux **4.9.337-scel**, SMP/PREEMPT, GCC 6.4.0 / Sony CE Linux 14.0.1.0, built on 2026-04-18. There was no `IKCFG_ST` embedded-config marker in this copied kernel. No standalone `.dtb` was found in the three extracted partition trees; this does not exclude a tree passed by another boot component.

Machine-readable inventories and all input hashes are in [input-manifest.json](.local/wifi-chipset-20261214/input-manifest.json), [module-inventory.json](.local/wifi-chipset-20261214/module-inventory.json), and [preservation-verification.json](.local/wifi-chipset-20261214/preservation-verification.json). An ext2 extraction warning noted unused trailing partition space; extraction completed successfully and this was not treated as another filesystem or an encryption failure.

## 2. Driver and configured Wi-Fi path

There are 129 `.ko` files across the three extracted trees, including 121 in P15. The inventory records hashes, ELF architecture, dependencies, aliases and available metadata. Candidate searches included Broadcom/Cypress, Qualcomm, Marvell/NXP, MediaTek and Realtek names; the product wireless stack found was `bcmdhd`, with `mmc_core`, `mmc_drv`, `mmcioWrapper`, `wlanIrq` and `wlanMemoryAllocator`. No separate `cfg80211.ko` or `mac80211.ko` was found in these extracted trees.

From `/usr/kmod/bcmdhd.ko`:

```text
Dongle Host Driver, version 1.141.67.31 (r729636)
depends=mmc_core
vermagic=4.9.337-scel SMP preempt mod_unload aarch64
alias=sdio:c00v*d*
alias=sdio:c*v02D0dA8E7*
alias=sdio:c*v02D0d4324*
alias=sdio:c*v02D0d4334*
```

Other aliases cover several older Broadcom IDs. **These are supported matching IDs, not a recovered enumeration of this camera.** The wildcard also means a model-specific SDIO ID need not appear explicitly in the module alias list. Driver functions include `dhdsdio_probe`, `dhdsdio_download_code_file` and `dhdsdio_download_nvram`, corroborating the SDIO firmware-download implementation.

More product-specific evidence comes from `/usr/lib/libWlanResource.so`. Its `startWlan(...)` function calls `loadWlanHostDrivers_bcm4339(...)` at virtual address `0x5e14`; that loader calls `get_bcmdhd_insmod_args(...)` at `0x79cc` and `insmod(...)` at `0x7a28`. The executable paths and argument templates select:

```text
/usr/kmod/bcmdhd.ko
/usr/kmod/mmcioWrapper.ko
/usr/kmod/wlanIrq.ko
/usr/wlan/bcm/bcm4339.bin
/usr/share/network/nvram/2_4GHz_high_5GHz_high/bcm4339_H_H_%02d.txt
/usr/share/network/nvram/2_4GHz_low_5GHz_high/bcm4339_L_H_%02d.txt
/usr/share/network/nvram/2_4GHz_low_5GHz_low/bcm4339_L_L_%02d.txt
```

There are normal/manufacturing and `/mnt` override variants. They are implemented branches, not evidence that an override was used. The selected power/regulatory index and actual runtime branch were not observed. This is a configured application path beyond passive driver inclusion, but is still static evidence rather than a live module-load trace.

By contrast, legacy `wifi-scripts/load_firm.sh` refers to `/usr/backport/kmod/brcmfmac.ko` and older firmware locations. Those referenced files are absent from the inspected P15 tree. That stale script is not evidence that the current product loads `brcmfmac`; the present module and product-library path identify `bcmdhd`.

See [selected module metadata and firmware strings](.local/wifi-chipset-20261214/evidence/), [startWlan disassembly](.local/wifi-chipset-20261214/wlan-start-disassembly.txt), and [BCM4339 loader disassembly](.local/wifi-chipset-20261214/wlan-loader-disassembly.txt).

## 3. WLAN firmware, NVRAM and revision evidence

The normal firmware's complete internal banner is:

```text
4339a0-roml/sdio-ag-pool-p2p-pno-pktfilter-keepalive-aoe-sr-mchan-proptxstatus-lpc-autoabn-mfp-txbf-ipa-ecal-txpwr-ltxwat-clm_43xx_sony_DI-sndi-extsae Version: 6.37.39.137 (r729873 CY) CRC: de26e7be Date: Fri 2022-06-24 01:22:05 CDT Ucode Ver: 918.2020 FWID 01-f1818b4
```

The manufacturing image identifies the same `4339a0` target and release, with `mfgtest` features and different build CRC/FWID (`c43714da`, `01-13ad24fc`). Only these two firmware files were found under the product's `wlan/` directory. Filename, internal silicon target and real loader arguments agree.

There are 90 NVRAM text files: three power-mode directories each with 29 numbered BCM4339 files and one `rankA.txt`. A representative selected-format file, `/usr/share/network/nvram/2_4GHz_high_5GHz_high/bcm4339_H_H_01.txt`, contains:

```text
# Sample variables file for BCM94339 WLIPA board...
boardrev=0x1100
boardtype=0x06c5
vendid=0x14e4
devid=0x43ae
manfid=0x2d0
rxchain=1
txchain=1
```

These are **configuration/template values**. `boardrev=0x1100` is not the silicon stepping; `devid=0x43ae` is not a measured PCIe enumeration, and `manfid=0x2d0` is not a fresh SDIO read. The normal firmware's `a0` label similarly identifies its build target rather than providing hardware-register evidence.

Primary Linux sources define Broadcom's internal BCM4339 chip ID as `0x4339`. Linux Wireless documentation lists BCM4339 with an SDIO device ID of `0x4335`, shared with BCM4335. These use different identifier namespaces; neither number was measured from this camera here. [Linux v4.9 chip IDs](https://github.com/torvalds/linux/blob/v4.9/drivers/net/wireless/broadcom/brcm80211/include/brcm_hw_ids.h), [Linux Wireless SDIO support table](https://wireless.docs.kernel.org/en/latest/en/users/drivers/brcm80211.html).

Infineon's historical CYW4339 datasheet describes single-stream 802.11ac, on-chip WLAN processing, SDIO and a Bluetooth UART interface, consistent with these software artifacts. This supports the architecture interpretation; it does not establish this camera's exact package, certified protocol version or maximum working radio settings. [Manufacturer datasheet](https://www.infineon.com/assets/row/public/documents/30/49/infineon-cyw4339-single-chip-5g-wifi-ieee-802.11ac-mac-baseband-radio-with-integrated-bluetooth-4.1-datasheet-en.pdf).

## 4. Independent Bluetooth evidence

`/usr/bin/startBTCore.sh` selects `/dev/ttyBT` if it exists, otherwise `/dev/ttyAMA3`. Normal startup passes both that serial device and the external patch to BSA:

```sh
/usr/bin/bsa_server ... -d $BTDEV -p /usr/bin/bt_firm.hcd -all=0 &
```

Product-library calls lead to this script; static UART functions also call `tcgetattr`, `cfmakeraw`, baud-rate configuration and `tcsetattr`. The configured transport is UART HCI, not a USB Bluetooth dongle. Conditional startup guards and a NOTLOAD path exist, so actual live execution is not asserted.

Both Bluetooth patches were structurally parsed end-to-end as HCD command records. The 61,787-byte normal patch contains 312 records and the internal identity `BCM4339 37.4MHz Sony DI 152H-0178` at file offset `0x98`. The 54,028-byte SAR alternate contains 269 records and identifies `BCM4339 37.4MHz Sony DI 152H-0100`. Their record lengths reach exact EOF; both end with opcode `0xfc4e`. The normal BT patch also exists in P3 and is byte-for-byte identical to P15's copy; this independent comparison is recorded in [analysis-summary.json](.local/wifi-chipset-20261214/analysis-summary.json).

`152H-0178` is a Sony patch/build identifier, not an established chip stepping. The host stack's `BSA0106_01.61.00` is not an HCI/LMP or Bluetooth-specification version. No HCI response was captured.

There is a potentially misleading `BCM2049B0_H5_multiAv_400000` string in `bsa_server`. ELF symbols place it in the built-in `brcm_patch_version`, paired with a 194-byte default `brcm_patchram`. The normal startup explicitly supplies the external BCM4339 patch via `-p`, whose own option description forces the selected patch file. The default label is therefore not evidence that the fitted controller is BCM2049B0.

Full hashes, record parsing, guards, call addresses and contradictory-string analysis are in the independently prepared [Bluetooth findings](.local/wifi-chipset-20261214/bt-findings.md).

## 5. What the A7CR and A7M4 public kernel sources establish

The official [A7M4 6.00 page](https://oss.sony.net/Products/Linux/DI/ILCE-7M4_Ver600.html) and [A7CR 2.01 page](https://oss.sony.net/Products/Linux/DI/ILCE-7CR_Ver201.html) both provide `linux-kernel.tar.gz`. They were downloaded from their page-linked Sony distribution URLs and inspected without compilation or execution.

| Release | Archive bytes | SHA-256 |
| --- | ---: | --- |
| A7M4 6.00 | 109,985,000 | `e9f708acebf62bd5659cc578101db0d9aa308a4fc413586502451e8a58c80b0e` |
| A7CR 2.01 | 109,977,662 | `c43ab5ae196071493d03639146bdfc9361395863334707532c0dbe3e22a54976` |

All **1,956 selected files** are byte-identical between these archives: `.config`, Makefile, arm64 configs/DTS, wireless and Bluetooth driver subtrees, and SDIO IDs. This is not a claim that the entire archives are identical. Both use Linux 4.9.337; the packaged config names `4.9.337-scel` and has:

```text
# CONFIG_BT is not set
CONFIG_CFG80211=y
# CONFIG_MAC80211 is not set
CONFIG_WLAN=y
# CONFIG_WLAN_VENDOR_BROADCOM is not set
CONFIG_MMC=m
```

The other standard WLAN vendor options are also disabled. No `bcmdhd`/`dhd_linux` member is present in either complete archive inventory. Generic `brcmfmac` source supports many chips and several buses; its support list cannot select a fitted chip or stepping. The 21 Sony `cxd/` DTS files inspected do not name a wireless device with the searched Wi-Fi/Bluetooth/SDIO/Broadcom terms.

This is consistent with the separate production `bcmdhd.ko`, built-in cfg80211 and modular MMC. Linux Bluetooth being disabled is also compatible with the userspace BSA/UART stack above. These GPL-source settings are distribution evidence, not proof that the archive's `.config` was the exact file used for this physical camera.

Consequently, **A7CR's exact Wi-Fi/BT chip remains unidentified by the material inspected here**. Its own production modules, wireless firmware, board-specific configuration or runtime identification would be required. The downloaded source, exact paths/line numbers, safe-extraction script and comparisons are preserved in [public-source findings](.local/wifi-chipset-20261214/sources/findings.md).

## 6. Comparison with the supplied prior research and AWDL implications

The supplied [Prism BCM4339 research](https://github.com/AlphaPrism-dev/prism-research/blob/main/docs/evidence/0406-bcm4339-wifi-bt-tuning-surface-readonly.md) explicitly analyzes **a6400 and ZV-E10**, not A7M4. It is a useful search guide but was not used as proof of A7M4's hardware. Its older kernel and wireless build versions must not be copied into this report. This A7M4 image has an ARM64 4.9.337-scel host and a different normal Wi-Fi firmware build.

One discrepancy matters: the prior note characterizes BCM4339 as a 2x2 part, while the manufacturer datasheet describes a single-stream device; this camera's NVRAM also sets one RX/TX chain. That prior hardware-generalization is not adopted. The current manufacturer product page and historical datasheet also advertise differing Bluetooth specification levels; neither establishes the Sony controller's actual HCI-reported version. [Current product page](https://www.infineon.com/part/CYW4339).

For AWDL work the useful binding is **BCM4339-targeted firmware, `4339a0`, release 6.37.39.137 / FWID 01-f1818b4, DHD 1.141.67.31, SDIO, FullMAC**. It is not sufficient to select a different BCM4339 device's firmware/patch offsets or conclude AWDL is ready. Host AArch64 code and the radio's own firmware are separate execution targets.

No literal `awdl` was found in the inspected P3/P15 trees by the independent static search. That does not prove the feature is impossible or absent from nontext code. Likewise, `p2p`, `mchan`, monitor/injection-related symbols or any matching chipset alone would not demonstrate AWDL synchronization, channel scheduling or interoperability. Those remain a separate firmware/protocol capability investigation; no radio operation or modification was attempted.

### Existing BCM4339 research versus a Sony port

The [Nexmon upstream support table](https://github.com/seemoo-lab/nexmon#supported-devices) explicitly lists BCM4339 in the Nexus 5 with firmware `6_37_34_43`, including monitor mode, radiotap and injection. This establishes an existing chip-specific research/patching foundation, rather than merely a generic Broadcom driver. The listed target differs from the Sony binary identified here (`6.37.39.137`).

Its [target definitions](https://github.com/seemoo-lab/nexmon/blob/master/firmwares/bcm4339/6_37_34_43/definitions.mk) specify the radio instruction architecture and firmware-specific memory/hook locations. Reuse would therefore mean mapping and validating the corresponding locations in the Sony build, then adapting the host DHD data path. This investigation has not established compatible Sony offsets, a matching ROM image, or an already-working patch for Sony's exact build. No patch was applied or built.

[OWL](https://github.com/seemoo-lab/owl) supplies a separate userspace AWDL implementation. Its requirements include active monitor operation with frame injection and ACK behavior, alongside host networking/channel control. Nexmon's ability to modify BCM4339 firmware is one prerequisite, not proof that the Sony stack already provides that interface. A Sony development path would validate (1) exact radio-firmware porting, (2) host-driver receive/injection/active-monitor integration, and (3) AWDL channel/timing and peer interoperability. These are proposed milestones, not completed capabilities. The upstream OWL repository is archived and describes its implementation as experimental and no longer maintained.

### Firmware loading and hardware ACK interpretation

The Sony image stores a separate `/usr/wlan/bcm/bcm4339.bin`, selected through `bcmdhd`'s `firmware_path` parameter. The driver implements the SDIO code-download path. Combined with the BCM4339 RAM/ROM architecture documented by existing Nexmon target definitions, this supports a host-loaded radio-firmware component: a file on camera eMMC is downloaded over SDIO to the Wi-Fi chip, which runs with its internal ROM. It is not an AArch64 Linux application or a completely self-contained replacement for the chip ROM. Changing this file on an offline copy is possible; successful acceptance, initialization and operation of a modified Sony build have not been tested here. Loader signature/integrity enforcement was not established.

The hardware's existing normal unicast ACK ability and an exposed **active-monitor** interface are separate capabilities. The proposed approach is to retain/configure immediate local MAC ACK behavior while exposing raw received frames and transmission controls to the host; a Linux userspace round trip is not the intended ACK path. Linux explicitly defines [NL80211_MNTR_FLAG_ACTIVE](https://github.com/torvalds/linux/blob/master/include/uapi/linux/nl80211.h) as using the configured MAC address and acknowledging incoming unicast traffic. [OWL's maintainer discussion](https://github.com/seemoo-lab/owl/issues/9) explains why ordinary passive monitoring alone degrades peer communication. These establish the required semantics, not proof that Sony's DHD exports them. The inspected Nexmon BCM4339 capability declaration advertises monitor/radiotap/injection; it does not by itself prove working active-monitor ACK on this Sony target.

### Supplemental A7M4 SSD comparison

After hbs was attached, the user confirmed it contains no A7CR image. No further A7CR disk search or firmware inspection was performed. Existing plaintext A7M4 P15 snapshots labelled 3.00 and 6.02 were copied, hashed and selectively extracted. Original and copied image hashes were checked before and after inspection. Their whole-filesystem hashes differ from the initial baseline; the wireless assets were compared individually rather than inferring radio changes from filesystem differences.

All **11 selected assets from SSD 6.02 match the initial local baseline exactly**. Between SSD 3.00 and 6.02, **seven selected files are identical**: both Wi-Fi binaries, both BT patches and three representative NVRAM files. Four host-side files differ: `bcmdhd.ko`, `libWlanResource.so`, `libInfraBluetoothCore.so` and `startBTCore.sh`. The driver banner remains the same but its code section differs; no claim of a metadata-only change or identical host behavior is made.

Thus these additional captures corroborate the exact radio firmware target/build already identified. They do not eliminate host-driver adaptation work, prove every NVRAM file identical, or independently decode the captures' public firmware-version labels. Full source paths, hashes, before/after checks and selected-file comparisons are in [SSD findings](.local/wifi-chipset-20261214/ssd/bt-validation/findings.md) and [machine-readable results](.local/wifi-chipset-20261214/ssd/bt-validation/findings.json).

## 7. Remaining evidence for definitive hardware identification

The converging artifacts identify the intended production target with very high confidence. They are multiple software evidence paths from one historical capture, not independent physical measurements. Definitive identification would add a same-camera live chip-ID/revision result and SDIO enumeration, plus Bluetooth Read Local Version Information/HCI responses. Physical module markings or an exact board bill of materials could establish package/module vendor and corroborate the revision.

To establish the A7CR separately, obtain its own accessible production-system image or existing identification logs. The public kernel archive by itself leaves model, stepping, production firmware and bus unresolved.

No firmware, camera, installed driver, application code, or existing backup was modified. Original hashes match the working copies after inspection. Firmware executables, shell scripts and modules were read/disassembled only, never run or loaded. Analysis artifacts remain local and were not published.

Recheck the preserved evidence from this workspace with:

```sh
python3 -B .local/wifi-chipset-20261214/verify_evidence.py
aarch64-elf-readelf -p .modinfo .local/wifi-chipset-20261214/p15-root/kmod/bcmdhd.ko
```
