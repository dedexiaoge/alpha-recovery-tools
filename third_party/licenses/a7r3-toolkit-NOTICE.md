# Third-party notices

Original code in this repository is licensed under **GPL-3.0-or-later**
(see [LICENSE](LICENSE)). The components below are bundled or linked and keep
their own licenses. Nothing here is a Sony firmware image or a per-unit device
dump.

## Upstream port: dino2048/zv-e10-toolkit (MIT)

This repository is an **A7R3 (ILCE-7RM3 v3.10) port of
[dino2048/zv-e10-toolkit](https://github.com/dino2048/zv-e10-toolkit)**, which is
MIT licensed, **Copyright (c) 2026 dino2048**. The `linux/` service-mode host
tools and the `fastboot/` two-stage framework (stage1/stage2 sources, host
bootstrap/compare/rescue tools, Pico injector and sender firmware, ABI checks,
sparse tooling, documentation structure) derive from that upstream; the A7R3
hardware adaptation, the push-pull pp16 sender build, the validation records and
the rescue drill are our own work.

The upstream MIT copyright and permission notice is retained verbatim in
[`licenses/MIT-zv-e10-toolkit.txt`](licenses/MIT-zv-e10-toolkit.txt). MIT code may
be combined into a GPLv3 work; the GPLv3 claim here covers our own contributions
and does not remove the upstream notice or rights.

### Inherited bare-metal fastboot code (unclear upstream license)

Through that port chain, parts of stage1/stage2 (DWC3 USB, SDHCI, register and
I/O code) and `serialboot.pio` originate from
[DavidBuchanan314/ILCE-7M4-RE](https://github.com/DavidBuchanan314/ILCE-7M4-RE)
(`payloads/fastboot`, `tools/uart_boot`). That repository's top-level LICENSE says
"Various. See subdirectories for their own LICENSE files", and
`payloads/fastboot/LICENSE` is an informal note rather than a grant: the author
leans MIT but flags possible GPL-2.0 taint from Linux drivers/headers used as
reference. The note is reproduced verbatim in
[`licenses/ILCE-7M4-RE-payloads-fastboot-LICENSE.txt`](licenses/ILCE-7M4-RE-payloads-fastboot-LICENSE.txt).

We therefore do not claim exclusive rights over that inherited code, and anyone
redistributing it should review the upstream terms themselves. Related reference
projects: [cokeenet/zve10-qemu](https://github.com/cokeenet/zve10-qemu) (MIT, UART
boot protocol / partition map / hardware reference) and
[nolan2628/Sony-ZVE-10-Camtool](https://github.com/nolan2628/Sony-ZVE-10-Camtool) /
[nolan2628/ZVE10-Astra-Public](https://github.com/nolan2628/ZVE10-Astra-Public)
(ZV-E10 service-mode and injection ecosystem).

## Bundled in this repository

| Path | Component | License | License text |
|---|---|---|---|
| `linux/vendor/pmca/` | Minimal subset of [Sony-PMCA-RE](https://github.com/ma1co/Sony-PMCA-RE), Copyright (c) 2015 ma1co | MIT | `linux/vendor/pmca/LICENSE-MIT.txt` |
| `linux/win_driver/wdi-simple.exe` | [libwdi](https://github.com/pbatard/libwdi) `v1.5.1` (`examples/wdi-simple.c`), statically built (MSYS2 MinGW64) | LGPL-3.0 | `linux/win_driver/LICENSE-LGPL-3.0.txt` |
| `fastboot/pico/firmware/zve10_pico_pp_reset.uf2` | Our own RP2040 sender firmware, compiled from `fastboot/pico/firmware/zve10_pico_pp_reset/` | GPL-3.0-or-later (sketch); linked core/SDK below | [LICENSE](LICENSE) |
| `fastboot/prebuilt/stage1.bin`, `stage2-flash.bin` | Our own bare-metal ARMv7-A payloads, compiled from `fastboot/stage1/`, `fastboot/stage2/` | GPL-3.0-or-later | [LICENSE](LICENSE) |

### libwdi / libusb-win32 (LGPL)

`wdi-simple.exe` embeds the [libusb-win32](https://github.com/mcuee/libusb-win32)
`v1.4.0.0` driver package (`libusb0.sys` / `libusb0.dll`), which contains
GPL-3.0 / LGPL-3.0 components. It is invoked as a separate command-line process
by our Python tools; no libwdi code is linked into them.

Corresponding source: the complete upstream sources for the exact versions used
are available from the two repositories above (`libwdi` tag `v1.5.1`,
`libusb-win32` release `v1.4.0.0`). The build recipe used for this binary is
documented in [`linux/win_driver/README.md`](linux/win_driver/README.md).

- Size: 1,560,339 bytes
- SHA-256: `53d32227ae79b757476f628e0703583df1c720ecb0216e7dd295a7ea496f91e8`

### RP2040 firmware build chain

The published `.uf2` is built from our own sketch with `arduino-cli` and the
[Arduino-Pico](https://github.com/earlephilhower/arduino-pico) core `6.3.0`
(LGPL-2.1), which bundles the [Raspberry Pi Pico SDK](https://github.com/raspberrypi/pico-sdk)
(BSD-3-Clause). Neither the core nor the SDK is redistributed here. The sketch,
its `serialboot.pio.h` and the exact build command are published in
[`fastboot/pico/README.en.md`](fastboot/pico/README.en.md) so the binary can be rebuilt
and relinked against any compatible core version.

- Size: 153,088 bytes
- SHA-256: `38927ef1e02b73bd7e5e4df048f87624b8c837c762bb4b85bafdbcb5599944f6`

### ARM payload hashes

See [`fastboot/prebuilt/SHA256SUMS`](fastboot/prebuilt/SHA256SUMS) and
[`fastboot/prebuilt/manifest.json`](fastboot/prebuilt/manifest.json)
(toolchain: `arm-none-eabi-gcc 10.2.1`, GNU Arm Embedded Toolchain 10-2020-q4-major).

## Installed by the user, not redistributed

- `pyusb` (BSD-3-Clause), `pycryptodomex` (BSD-2-Clause / public domain),
  `pyserial` (BSD-3-Clause) — see `requirements.txt` and `fastboot/requirements.txt`.
- `libusb-package` (bundles libusb 1.0 binaries, LGPL-2.1) — Windows/macOS pyusb backend.
- Android platform-tools `fastboot` (Apache-2.0) — used as an external CLI.
- `arduino-cli` (AGPL-3.0) and the Arduino-Pico core — only needed to rebuild the Pico firmware.
- ARM GNU toolchain / binutils — only needed to rebuild stage1/stage2.

## Referenced but excluded from publication

- Sony `ILCE-7RM3` GPL kernel source release (GPL-2.0): used offline to verify
  hardware parameters. Kept locally under `ref/`, not redistributed here; obtain
  it from Sony's open-source release page for your model.
- Sony firmware binaries, partition dumps, BootROM dumps, and per-unit backups
  (`linux/session/`, `linux/backups/`): private to each camera owner, gitignored.

"Sony", "ILCE" and "Raspberry Pi Pico" are trademarks of their respective owners.
This project is not affiliated with or endorsed by Sony.