# A74 Recovery Tools

[English](README.md) | 简体中文

使用 Camera Recovery 桌面应用，为 α7 IV（A7M4 / ILCE-7M4）和 α7R III（A7R3 / ILCE-7RM3）备份和恢复。SD 卡引导恢复还支持 α7R V（ILCE-7RM5）。

本工具用于维修：恢复相机自身保存的状态或索尼原厂固件，不安装第三方固件。英文恢复指南：[Sony camera bricked?](https://bluepotato.shop/recover-bricked-sony-camera/)

## 下载

[GitHub Releases](https://github.com/happyfrog2026/alpha-recovery-tools/releases) 提供 Windows x64 安装包和 macOS Apple silicon DMG。

## 使用前准备

- 电量充足的相机、基于 RP2040 的 Multi 转接板，以及两条支持数据传输的 USB 线。
- **有焊接经验的用户** — 可以制作[工程线](https://github.com/DavidBuchanan314/ILCE-7M4-RE/blob/main/images/multi_breakout.jpg)。
- **一般用户** — 可在 **拼多多**或**闲鱼**搜索 **蓝色土豆**（Multi 15-Pin Breakout，M15PB1）。海外用户可在 [bluepotato.shop](https://bluepotato.shop/?src=github) 购买（全球包邮）。现成转接板接线方便，信号稳定。
- 保存完整备份所需的磁盘空间。SD 卡引导恢复还需要存储卡和匹配机型的官方固件包。
- **A7R III 用户另需**：RP2040 推挽固件（`zve10_pico_pp_reset.uf2`，来自 [a7r3-toolkit](https://github.com/Kevin2651486613/a7r3-toolkit)，GPLv3），以及自己机身的一份 `boot0` 备份（`nflashaB0.read1.bin`），用于提取逐机解锁值。本项目不附带任何固件或逐机备份。

## 开始使用

1. 打开**准备 Multi 转接头**，将 **USB 1（RP2040）**接到电脑。如果出现提示，先断开 USB 1，按住 RP2040 的 **BOOT** 键，接回 USB 1，松开 BOOT，再点击**检查转接头**。
2. 相机关机时接好 Multi 插头和两条 USB 线。开机后立即点击**检查连接**。Windows 出现 USB 驱动安装提示时按应用引导操作。
3. 在顶部「机型」下拉框选择对应相机（A7 IV / A7R III / A7R V），再选择需要的功能。

| 功能 | 操作 |
| --- | --- |
| **备份相机** | 选择保存位置，等待验证完成，保留整个备份文件夹。 |
| **恢复已保存状态** | 选择已验证的 `snapshot` 或其上一层备份任务文件夹，新建恢复任务。 |
| **从 SD 卡恢复原厂** | 选择相机型号，按提示准备存储卡并执行引导恢复。 |

操作期间保持供电和连接稳定，等待应用与相机完成。SD 页面包含可展开的使用提示，以及更多下载链接。

```mermaid
flowchart TD
    A["准备 Multi 转接头"] --> B["连接相机并检查连接"]
    B --> C["备份相机"]
    B --> D["恢复已保存状态"]
    B --> E["SD 卡引导恢复"]
    C --> F["核对最终结果"]
    D --> F
    E --> F
```

## A7R III（ILCE-7RM3）说明

- **支持范围**：备份（三区 + 16 个明文分区）与恢复写回（fragment 差分 + 读回验证）已实机验证。A7R III 的 eMMC 分区为明文（SDM2 魔数 `82461.00`，字节单位，分区类型 0/1/2），与 A7 IV 的 AES-XTS 加密分区不同，因此无需密钥派生。
- **解锁值**：逐机唯一，由 tools 从 `boot0` 偏移 `0x200` 的 8 字节 `(V, C)` 校验并提取（满足 `crc32(V || C) == 0xFFFFFFFF`），不硬编码、不落盘。请在连接页与备份页选择自己的 `boot0` 备份文件。
- **注入时序**：注入结束后约 36 秒才会枚举 Fastboot，请耐心等待；检查连接完成后请勿长时间放置，A7R III 电源 MCU 的保活窗口约 4 分钟，超时会回到正常模式。
- **cp-nor**：A7R III 三区模型中没有独立的 `cp-nor` 区域，恢复时跳过该项属预期行为。
- **固件来源**：RP2040 推挽固件与 stage1/stage2 载荷来自 [Kevin2651486613/a7r3-toolkit](https://github.com/Kevin2651486613/a7r3-toolkit)（GPLv3），以子模块方式引用，不随本仓库分发二进制。

## 源码开发

本次源码基线为 **0.1.52**。两端界面共用 Python JSONL 后端。

- `native/CameraRecoveryApp.swift` — Mac SwiftUI 界面。
- `windows/app/` — Windows Electron 界面。
- `windows/worker_entry.py` — Windows 运行环境适配和 UTF-8 通信。
- `recovery_tool/` — 备份、恢复、USB 通信和持久化任务状态。
- `tests/`、`windows/tests/` — 离线回归与界面检查。
- `tools/` — 本地上游运行资源准备。

使用 `git submodule update --init --recursive` 初始化固定版本的上游依赖。详见[开发说明](docs/development.md)、[资源准备](docs/resources.md)和[上游版本](UPSTREAMS.json)。

## 许可

软件免费提供，按 [PolyForm Noncommercial License 1.0.0](LICENSE) 许可用于非商业用途。第三方组件保留原有许可与声明，详见[第三方说明](THIRD_PARTY_NOTICES.md)。
