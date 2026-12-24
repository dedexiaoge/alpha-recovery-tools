# A7R3 支持补丁（Camera Recovery）

把「Camera Recovery」（原 ILCE-7M4 专用恢复工具 0.1.59）改造成**同时支持 A7R3（ILCE-7RM3）**的备份与恢复补丁包。

- 基线软件：Camera Recovery 0.1.59（Electron 前端 + Python worker）
- 目标机型：Sony A7R3 / ILCE-7RM3（CXD90045，带 Multi 口）
- 参考项目：[Kevin2651486613/a7r3-toolkit](https://github.com/Kevin2651486613/a7r3-toolkit)

---

## 能力

| 能力 | 状态 |
|---|---|
| 备份（三区 + 16 明文分区） | ✅ 已验证 |
| 解密（明文切分，无需 AES-XTS） | ✅ 已验证 |
| 恢复写回（fragment 差分 + 读回验证） | ✅ 已验证（80/80 fragment） |

> A7R3 的 eMMC 分区是**明文**（magic `82461.00`，字节单位，分区类型 0/1/2），与 A7M4（magic `82462.00`，扇区单位，AES-XTS 加密，类型 4/5/6）完全不同，因此本补丁新增了 A7R3 分支，**不改动 A7M4 原有逻辑**。

---

## 目录结构

```
A7R3-build/
├── deploy-a7r3.ps1          # 管理员部署脚本（备份 + 覆盖 + 固件 + asar）
├── app.asar                 # 重新打包的前端（含全局机型下拉）
└── resources/
    └── worker/
        ├── ILCE-7RM3-RE/    # A7R3 固件三件套
        │   ├── pico/zve10_pico_pp_reset.uf2   # RP2040 推挽固件
        │   └── payloads/
        │       ├── stage1/stage1.bin          # 一级载荷（6516 B）
        │       └── stage2/stage2-flash.bin    # 二级载荷（7532 B）
        └── recovery_tool/   # 改动的 Python 文件（11 个核心 + 依赖）
```

改动的核心 worker 文件：

| 文件 | 改动要点 |
|---|---|
| `bridge.py` | A7R3 注入协议（SET_UNLOCK/MEM_WRITE/SET_ENTRY）+ 逐机解锁值提取 |
| `transport.py` | A7R3 product/serial、`fetch:` 命令、stage2 二级加载 |
| `board_install.py` | A7R3 固件 SHA256 + ping 标识 + 机型分支 |
| `task_backend.py` | A7R3 注入/捕获/写回全链路机型分支 |
| `task_worker.py` | A7R3 跳过 return_normal（保持 Fastboot 会话）|
| `snapshot.py` | A7R3 三区模型（无 cp-nor）|
| `decrypt_snapshot.py` | SDM2 字节单位 + 明文切分（magic 自动识别）|
| `snapshot_compare.py` | SDM2 字节/扇区单位自动识别 |
| `scoped_restore_plan.py` | A7R3 分区类型白名单（0/1/2）|
| `write_transaction.py` | A7R3 flash 只回 OKAY + product 校验 |
| `updater_restore.py` | A7R3 flash 只回 OKAY |

---

## 部署

### 前置条件

1. 已安装 Camera Recovery 0.1.59（默认 `D:\Program Files\Camera Recovery\`）
2. RP2040 Pico 已烧 A7R3 推挽固件（`zve10_pico_pp_reset.uf2`）
3. 接线：GP28→Multi TX、GP27→Multi RST、GP29→Multi RX

### 部署步骤

用**管理员 PowerShell** 运行：

```powershell
powershell -ExecutionPolicy Bypass -File "D:\Users\yegdg\WorkBuddy\2026-12-23-19-14-16\A7R3-build\deploy-a7r3.ps1"
```

脚本自动完成：
1. 备份原文件到 `.a7r3-backup-<时间戳>/`
2. 覆盖 11 个 worker 文件
3. 部署 A7R3 固件三件套到 `ILCE-7RM3-RE/`
4. 覆盖 `app.asar`

> 注意：脚本必须在管理员权限下运行，否则 Program Files 写入会被拒绝。

---

## 使用

### 一次性准备

1. Pico 进 BOOTSEL（按住 BOOT 键插 USB）→ 拖 `zve10_pico_pp_reset.uf2` 到 `RPI-RP2` 盘
2. 准备 boot0 备份（`nflashaB0.read1.bin`，用于提取逐机解锁值 V）

### 备份

1. 重启软件，header 顶部选 **A7R III（ILCE-7RM3）**
2. 连接页选 boot0 备份
3. 点「检查连接」→ 注入 stage1 → stage2 → Fastboot 就绪（约 1 分钟）
4. 备份页 → 选保存位置 → 开始备份（约 5 分钟）

### 恢复

1. 同上进入 Fastboot
2. 恢复页选 target 快照（一份与当前状态不同的旧备份）
3. 开始恢复 → 捕获当前 → 比较 → 生成 fragment → 写回 + 读回验证

---

## 关键说明

- **解锁值 V**：逐机唯一，来自 boot0 偏移 0x200 的 8 字节 `(V,C)`，满足 `crc32(V||C)==0xFFFFFFFF`，不硬编码。
- **注入时序**：注入重放 6 秒，成功后约 36 秒才枚举 Fastboot，等待窗口 ≥60 秒。
- **A7R3 电源 MCU 保活**：stage2 有约 4 分钟保活窗口，检查连接后放置过久会掉线回正常模式（硬件特性）。
- **cp-nor 跳过**：A7R3 无独立 cp-nor 区域，恢复时跳过属预期行为。

---

## 详细文档

完整的技术细节、14 个 bug 修复清单、关键文件路径见：

`A7R3恢复工具改造-完整存档.md`（同工作目录）

---

## 免责声明

仅在**你自己拥有或获机主授权维修的相机**上使用。本项目与 Sony 无隶属关系，不含任何 Sony 固件或逐机备份。恢复写回是有变砖风险的操作，请确保已有完整备份后再进行。
