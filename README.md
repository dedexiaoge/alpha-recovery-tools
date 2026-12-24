# A74 Recovery Tools

English | [简体中文](README_zh.md)

CamRecovery15 **v0.2.2** supports backup, restore, and recovery without a backup for the α7 III (A7M3 / ILCE-7M3), α7 IV (A7M4 / ILCE-7M4), and α7R V (ILCE-7RM5). The selected model determines how the app prepares the adapter and installs firmware.

Guided SD recovery is also available for the α1, α7S III, FX3, FX30, and FX6. These five models still await physical testing and do not support backup or restore from a saved state.

New to this? Read [Sony camera bricked? How recovery through the Multi terminal works](https://bluepotato.shop/recover-bricked-sony-camera/). This is a repair tool: it restores the camera's saved state or Sony's stock firmware, and does not install custom firmware.

## Downloads

[GitHub Releases](https://github.com/happyfrog2026/alpha-recovery-tools/releases) provides the Windows x64 installer and the macOS Apple silicon DMG.

## What you need

- A charged camera, an RP2040-based Multi adapter, and two data-capable USB cables.
- **For technical DIY users** — a [DIY Multi service cable](https://github.com/DavidBuchanan314/ILCE-7M4-RE/blob/main/images/multi_breakout.jpg) suits users with soldering experience.
- **For most users** — the ready-made **Multi 15-Pin Breakout Board (M15PB1)** from Blue Potato Engineering provides a stable connection. [Buy it at bluepotato.shop](https://bluepotato.shop/?src=github) (free shipping worldwide).
- Enough free space for a complete backup. For recovery without a backup, obtain the original Sony firmware for your exact model. The α7 III uses USB. Other supported models require a memory card.

## Start here

1. Choose the camera model at the top of the window. Check the label on the camera body if it cannot start. If you change models, check the adapter and connections again.
2. Open **Prepare Multi adapter** and connect **USB 1 (RP2040)** to the computer. If prompted, disconnect USB 1, hold the adapter's **BOOT** button, reconnect USB 1, release BOOT, and click **Check adapter**.
3. With the camera off, connect the Multi plug and both USB cables. Turn the camera on and immediately click **Check connection**. Follow the Windows USB driver prompt when shown.
4. Select an operation.

| Operation | What to do |
| --- | --- |
| **Back up camera** | Choose a destination, wait for verification, and keep the whole backup folder. |
| **Restore saved state** | Select the verified `snapshot` folder or its parent backup folder. The app reads the model from the backup. Check that it matches the connected camera before starting a fresh restore. |
| **Recovery without backup** | Follow the USB or memory card instructions for the selected model below. |

### Recovery without backup

- **α7 III over USB** — Choose the original Sony `.DAT`, `.EXE`, or `.DMG` file. The app extracts and verifies the firmware without running the installer, checks the resident updater, and repairs it if needed. Review the plan and approve administrator access when prompted. The app sends the firmware over USB. No memory card is needed.
- **Other supported models** — Follow the card preparation prompts and insert the card in slot 1, or slot B on the FX6. Follow the update instructions on the camera screen.

Keep the computer awake and power and connections stable until the app and camera finish. After restart, check the body firmware version, menus, live view, and photo capture.

```mermaid
flowchart TD
    A["Choose camera model"] --> B["Prepare Multi adapter and check connection"]
    B --> C["Back up camera"]
    B --> D["Restore saved state"]
    B --> E["Recovery without backup"]
    E --> F["α7 III · USB"]
    E --> G["Other supported models · SD card"]
    C --> H["Check the final result"]
    D --> H
    F --> H
    G --> H
```

## Source development

This source baseline is **0.2.2**. The desktop frontends use a shared Python JSONL worker.

- `native/CameraRecoveryApp.swift` — macOS SwiftUI frontend.
- `windows/app/` — Windows Electron frontend.
- `windows/worker_entry.py` — Windows runtime integration and UTF-8 protocol setup.
- `recovery_tool/` — backup, recovery, USB transport and durable task state.
- `tests/` and `windows/tests/` — offline regression and interface checks.
- `tools/` — preparation of local upstream runtime resources.

Initialize the pinned upstream dependency with `git submodule update --init --recursive`. See [development](docs/development.md), [resource preparation](docs/resources.md), and [upstream versions](UPSTREAMS.json).

## License

The software is provided free of charge for noncommercial use under the [PolyForm Noncommercial License 1.0.0](LICENSE). Third-party components keep their original licenses and notices. See [third-party notices](THIRD_PARTY_NOTICES.md).
