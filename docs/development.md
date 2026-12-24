# Development / 开发

The current release baseline is 0.1.60. macOS uses SwiftUI; Windows uses Electron; both communicate with the Python backend through UTF-8 JSONL.

当前发布基线为 0.1.60。Mac 使用 SwiftUI，Windows 使用 Electron，两端通过 UTF-8 JSONL 调用 Python 后端。

## Dependencies / 依赖

Use Python 3.11 or 3.12. Initialize the fixed upstream source, create a virtual environment and install the runtime requirements.

使用 Python 3.11 或 3.12，初始化固定上游源码，再准备虚拟环境和运行依赖。

```sh
git submodule update --init --recursive
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-runtime.txt
```

On Windows, use `.venv\Scripts\python.exe` for the Python commands. USB operations use libusb on macOS and the matching WinUSB interface on Windows. Resource preparation is documented in [resources.md](resources.md).

Windows 上将上述 Python 路径替换为 `.venv\Scripts\python.exe`。Mac USB 通信使用 libusb，Windows 使用匹配的 WinUSB 接口。运行资源准备见 [resources.md](resources.md)。

## Offline checks / 离线检查

Run from the project root. Install resource-preparation dependencies as well to run the synthetic firmware-decoder tests.

在项目根目录运行。完整测试还需安装资源准备依赖，以运行合成固件解码测试。

```sh
.venv/bin/python -m pip install -r requirements-resources.txt
PYTHONPATH=tests:. .venv/bin/python -m unittest discover -s tests
.venv/bin/python -m unittest discover -s windows/tests -p 'test_worker_utf8.py'
node windows/tests/test_driver_maintenance.js
```

For PowerShell, set `$env:PYTHONPATH="tests;."` and run the same unittest command using the Windows interpreter path.

PowerShell 中先设置 `$env:PYTHONPATH="tests;."`，再使用 Windows 解释器路径运行相同 unittest 命令。

## macOS source frontend / Mac 源码界面

Install Xcode Command Line Tools and libusb. From the project root:

安装 Xcode Command Line Tools 和 libusb，然后在项目根目录运行：

```sh
mkdir -p .local
swiftc -parse-as-library -swift-version 5 -framework SwiftUI -framework AppKit   native/CameraRecoveryApp.swift -o .local/CameraRecoveryDev
CAMERA_RECOVERY_PYTHON="$PWD/.venv/bin/python" CAMERA_RECOVERY_SOURCE_ROOT="$PWD" .local/CameraRecoveryDev
```

The development frontend loads the local Python worker. Prepare the resource inputs before running camera operations.

开发界面调用本地 Python 后端，使用相机功能前请完成资源准备。

## Windows source frontend / Windows 源码界面

Install Node.js 20 or later. From the project root in PowerShell:

安装 Node.js 20 或更新版本，在项目根目录的 PowerShell 中运行：

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-runtime.txt
$env:CAMERA_RECOVERY_PYTHON = (Resolve-Path .venv\Scripts\python.exe).Path
cd windows
npm ci
npm start
```

The Electron development process launches `windows/worker_entry.py` with the selected interpreter. Its entry point configures UTF-8 streams before reading requests. The regular desktop release includes its own runtime.

Electron 开发进程使用指定的解释器启动 `windows/worker_entry.py`，在读取请求前固定 UTF-8 输入输出。桌面发布版本自带运行环境。

## Architecture / 结构

- `task_worker.py` handles one request and streams progress and final results.
- `task_backend.py` coordinates operation phases and selected model.
- `snapshot.py` and `resumable_region_read.py` manage verified backup reads.
- `scoped_restore_plan.py` and `write_transaction.py` plan differing ranges, persist write progress and reconcile interrupted writes.
- `sd_models.py` defines guided SD model capabilities, geometry, P1 initrd references and card slots for both frontends.
- `stock_*.py` preserve the current kernel, repair the P1 initrd/checksum and prepare the SD recovery trigger.
- `ram_payloads.py` selects the separate paired ARM32 route for M3; other registered models use the existing ARM64 route.
- `nor_rebuild_flow.py` coordinates startup-data rebuilding.

（桌面安装包打包脚本保留在本地。离线测试使用合成数据和模拟后端，真机验收单独进行。）

(Desktop installer packaging is maintained locally. Offline checks use synthetic inputs and simulated backends; physical camera acceptance is performed separately.)

## Guided SD model preparation / SD 引导机型准备

“P1 的 initrd”指相机更新环境的启动镜像，与普通启动环境中的同名文件分开讨论。

“P1 initrd” means the camera update environment’s boot image, distinct from the same-named file in its normal boot environment.

M4 and R5 retain their existing workflows. The shared workflow is also prepared for A1, A7S3, FX3, FX30 and FX6, marked pending physical testing in both frontends. This expands guided SD recovery only; it does not expand full backup/restore model coverage.

M4、R5 保留现有流程，共用流程另已为 A1、A7S3、FX3、FX30、FX6 准备，两端均标注待真机测试。本次扩展仅针对 SD 引导恢复，不扩大全量备份/恢复的机型范围。

Each model follows RAM entry → read P1/P2 → retain the live kernel and other files → install the selected P1 initrd if needed → rebuild the two MD5 entries in p1chksum → normalize MODE/MODE5 and DAT4 → write differences and read back → reboot once into the native updater. FX6 uses slot B.

各机型共用 RAM 引导 → 读取 P1/P2 → 保留当前内核及其他文件 → 必要时修复对应 P1 的 initrd → 重算 p1chksum 的两个 MD5 → 整理 MODE/MODE5、DAT4 → 写入差异并读回 → 单次重启交给原生更新器。FX6 使用 B 卡槽。

Offline model/geometry, real extracted P1 and simulated transaction tests:

```sh
.venv/bin/python -B -m unittest discover -s tests -p 'test_sd_*.py'
.venv/bin/python -B -m unittest discover -s tests -p 'test_paired_ram.py'
```

Real P1 fixtures remain local; tests skip those fixture cases when unavailable. Set SONY_FIRMWARE_RESEARCH_ROOT to their research root. No test result establishes a new model's physical BootROM/USB or native update compatibility.

真实 P1 样本保留在本地，缺少时跳过对应样本用例，可通过 SONY_FIRMWARE_RESEARCH_ROOT 指定研究目录。新机型的 BootROM/USB 和原生更新兼容性仍需真机确认。

## M3 USB recovery in v0.2.0 / M3 USB 恢复

M3 uses a separate ARM32 RAM pair and physical raw eMMC snapshots (user area plus boot0/boot1). Recovery without backup repairs the resident updater from trusted components, prepares the update flags, and transfers a verified original package over USB. It does not use the SD workflow or the M4 CP NOR rebuild. The ordinary worker owns task files; a narrow administrator helper owns the USB updater session.

M3 使用独立 ARM32 RAM 引导和原始 eMMC 备份（用户区、boot0、boot1）。无备份恢复先修复机内更新环境、准备更新标志，再通过 USB 传输已验证的原始固件包；不使用 SD 流程或 M4 的 CP NOR 重建。普通权限后端保存任务文件，独立管理员辅助进程执行 USB 更新会话。
