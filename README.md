# A74 Recovery Tools

English | [简体中文](README_zh.md)

Back up and recover an α7 IV (A7M4 / ILCE-7M4) and α7R III (A7R3 / ILCE-7RM3) with the Camera Recovery desktop app. The SD recovery workflow also supports α7R V (ILCE-7RM5). It works through the camera's Multi terminal with a Multi 15-pin flashing cable (Multi terminal service cable), such as the ready-made Multi 15-Pin Breakout Board.

New to this? Read [Sony camera bricked? How recovery through the Multi terminal works](https://bluepotato.shop/recover-bricked-sony-camera/). This is a repair tool: it restores the camera's saved state or Sony's stock firmware, and does not install custom firmware.

## Downloads

[GitHub Releases](https://github.com/happyfrog2026/alpha-recovery-tools/releases) provides the Windows x64 installer and the macOS Apple silicon DMG.

## What you need

- A charged camera, an RP2040-based Multi adapter, and two data-capable USB cables.
- **For technical DIY users** — a [DIY Multi service cable](https://github.com/DavidBuchanan314/ILCE-7M4-RE/blob/main/images/multi_breakout.jpg) suits users with soldering experience.
- **For most users** — the ready-made **Multi 15-Pin Breakout Board (M15PB1)** from Blue Potato Engineering provides a stable connection. [Buy it at bluepotato.shop](https://bluepotato.shop/?src=github) (free shipping worldwide).
- Enough free space for a complete backup. Guided SD recovery also uses an SD card and the matching official firmware package.
- **For A7R III additionally**: RP2040 push-pull firmware (`zve10_pico_pp_reset.uf2`, from [a7r3-toolkit](https://github.com/Kevin2651486613/a7r3-toolkit), GPLv3) and a `boot0` backup of your own camera (`nflashaB0.read1.bin`, 4 MiB) to derive the per-camera unlock value. **On first use you do not have boot0 yet — do the one-time read-only export in "Getting boot0 for the first time" below.** No firmware or per-camera backups are distributed with this project.

## Start here

1. Open **Prepare Multi adapter** and connect **USB 1 (RP2040)** to the computer. If prompted, disconnect USB 1, hold the adapter's **BOOT** button, reconnect USB 1, release BOOT, and click **Check adapter**.
2. With the camera off, connect the Multi plug and both USB cables. Turn the camera on and immediately click **Check connection**. Follow the Windows USB driver prompt when shown.
3. Select the camera model in the header **Model** dropdown (A7 IV / A7R III / A7R V), then select an operation.

| Operation | What to do |
| --- | --- |
| **Back up camera** | Choose a destination, wait for verification, and keep the whole backup folder. |
| **Restore saved state** | Select the verified `snapshot` folder or its parent backup folder and start a fresh restore task. |
| **Restore stock from SD card** | Select the camera model and follow the card preparation and recovery prompts. |

Keep power and connections stable until the app and camera finish. The SD page includes expandable tips for restoring modified firmware and links to additional downloads.

```mermaid
flowchart TD
    A["Prepare Multi adapter"] --> B["Connect camera and check connection"]
    B --> C["Back up camera"]
    B --> D["Restore saved state"]
    B --> E["Guided SD recovery"]
    C --> F["Check the final result"]
    D --> F
    E --> F
```

## A7R III (ILCE-7RM3) notes

- **Supported scope**: backup (3 raw regions + 16 plaintext partitions) and restore write-back (fragment diff + readback verification) are verified on hardware. A7R III eMMC partitions are plaintext (SDM2 magic `82461.00`, byte-unit offsets, partition types 0/1/2), unlike the AES-XTS encrypted A7 IV partitions, so no key derivation is needed.
- **Unlock value**: unique per camera, derived by the tools from the 8-byte `(V, C)` pair at `boot0` offset `0x200` satisfying `crc32(V || C) == 0xFFFFFFFF`. It is never hardcoded or written to disk. Select your own `boot0` backup on the connection and backup pages.

### Getting boot0 for the first time

There is a chicken-and-egg problem: BootROM injection needs the per-camera unlock value `V`, `V` lives in `boot0`, and `boot0` (`nflashaB0`) can only be read once fastboot is up — which requires injection. **The way out is a read-only USB service-mode (Senser) export that needs neither the Pico injector nor the unlock value:**

1. Clone [a7r3-toolkit](https://github.com/Kevin2651486613/a7r3-toolkit) and install its dependencies: `pip install -r requirements.txt` (Python 3.10+).
2. Set the camera USB connection mode to **Mass Storage** (`054C:0BFF`), power off, plug in a data USB cable, then power on.
3. Open PowerShell **as Administrator** in `a7r3-toolkit\linux`:

```powershell
python -B .\host\a7r3_win_driver.py install-msc
python -B .\host\a7r3_terminal_server.py --owner-authorized-exec --session-dir session\boot0 --idle-timeout 3600
```

4. Leave that window running and open a **second PowerShell** in the same directory to export only `nflashaB0` in one pass (4 MiB, `filecontrol` mode performs zero writes on the camera, takes tens of seconds):

```powershell
python -B .\host\a7r3_terminal_client.py --request-json '{"action":"raw-backup","mode":"filecontrol","passes":1,"regions":["nflashaB0"]}'
python -B .\host\a7r3_terminal_client.py --request-json '{"action":"close"}'
```

5. The first command returns a JSON with `backup_dir`; `nflashaB0.read1.bin` inside it is the boot0 image. Select it on the connection and backup pages in Camera Recovery.
6. Power off the camera, wait until the access lamp goes out, unplug USB, remove the battery for about 30 seconds, then restore the native USB driver:

```powershell
python -B .\host\a7r3_win_driver.py restore
```

> If the camera can already reach fastboot, `fastboot fetch nflashaB0 nflashaB0.bin` yields the same file. boot0 is per-camera private data: only export and keep your own camera's backup, and never share or upload it.
- **Injection timing**: Fastboot enumerates roughly 36 seconds after injection; please wait patiently. Do not leave the session idle after check connection — the A7R III power MCU keepalive window is about 4 minutes, after which the camera returns to normal mode.
- **cp-nor**: the A7R III three-region model has no separate `cp-nor` region; skipping it during restore is expected.
- **Firmware source**: the RP2040 push-pull firmware and stage1/stage2 payloads come from [Kevin2651486613/a7r3-toolkit](https://github.com/Kevin2651486613/a7r3-toolkit) (GPLv3) via submodule reference and are not distributed as binaries in this repository.

## Source development

This source baseline is **0.1.52**. The desktop frontends use a shared Python JSONL worker.

- `native/CameraRecoveryApp.swift` — macOS SwiftUI frontend.
- `windows/app/` — Windows Electron frontend.
- `windows/worker_entry.py` — Windows runtime integration and UTF-8 protocol setup.
- `recovery_tool/` — backup, recovery, USB transport and durable task state.
- `tests/` and `windows/tests/` — offline regression and interface checks.
- `tools/` — preparation of local upstream runtime resources.

Initialize the pinned upstream dependency with `git submodule update --init --recursive`. See [development](docs/development.md), [resource preparation](docs/resources.md), and [upstream versions](UPSTREAMS.json).

## License

The software is provided free of charge for noncommercial use under the [PolyForm Noncommercial License 1.0.0](LICENSE). Third-party components keep their original licenses and notices. See [third-party notices](THIRD_PARTY_NOTICES.md).
