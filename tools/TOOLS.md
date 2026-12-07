# 工具与软件清单

全部为免费/开源工具。Windows 10/11 x64 实测。

## 必需

| 工具 | 用途 | 获取 |
|---|---|---|
| **Python 3.8+** | 跑本技能全部脚本 | https://www.python.org/downloads/ （勾选 Add to PATH） |
| **adb / fastboot**（platform-tools） | 刷 recovery、看设备状态 | https://developer.android.com/tools/releases/platform-tools |
| **7-Zip** | 解 OTA zip、读 ext4 `system.img` | https://www.7-zip.org/ |
| **MTK 驱动** | Windows 识别 BROM/preloader | 联发科 VCOM 驱动，或装 vivo 官方 USB 驱动 |

脚本只用 Python 标准库（`zlib`/`bz2`/`struct`/`mmap`/`hashlib`），
**不需要 pip 安装任何包**。

## 推荐

| 工具 | 用途 | 获取 |
|---|---|---|
| **mtkclient** | BROM 下读写/备份分区，救砖核心 | https://github.com/bkerler/mtkclient |
| **PowerShell 7+** | 更稳的脚本运行环境（可选） | https://github.com/PowerShell/PowerShell |
| **Python `lz4` / `zstandard`** | 仅当 ramdisk 是 lz4/zstd 时需要 | `pip install lz4 zstandard` |

> 也可用命令行工具 `lz4 -d` / `zstd -d` 先解压，再交给流程处理。

```powershell
git clone https://github.com/bkerler/mtkclient
cd mtkclient
pip install -r requirements.txt
python mtk --help
```

Windows 还需要 `UsbDk` 或 libusb 驱动，按 mtkclient 官方说明安装。

## 不要用

| 工具 | 原因 |
|---|---|
| 网盘“一键刷机/AFTool”封装 exe | 来源不明、行为不可控，可能写 preloader |
| 通用 DA 的 SP Flash Tool（未签名 DA） | 解锁机常见 `0x2001 DA_IMAGE_SIG_VERIFY_FAIL` |
| 第三方 TWRP（别的机型） | 分区布局不符，必砖 |
| 电视盒子固件（`update.zip` / `S-010W-A.zip` 之类） | SoC 不同，刷了必砖 |

## 驱动与端口

BROM 进入（关机状态）：

1. 完全关机；
2. 按住 **音量上 + 音量下**（部分机型再加电源键）；
3. 插入 USB，设备管理器出现 `MediaTek USB Port`（VID `0E8D`）。

mtkclient 每次 BROM 会话：

- 先删 `.state` 目录（尤其换过机器/失败过）；
- 每次重新抓 preloader，不要复用旧会话。

## 版本记录（本案例）

| 项 | 值 |
|---|---|
| Python | 3.x（`E:\root\解除bl工具\Python\python.exe`） |
| platform-tools | 最新稳定版 |
| 7-Zip | `C:\Program Files\7-Zip\7z.exe` |
| mtkclient | `E:\root\解除bl工具\Python\Cli\mtkclient` |
| ADB 序列号 | `QOY9BYCAPVZ9P7LN` |

## 快速自检

```powershell
python --version
adb version
fastboot --version
7z | Select-Object -First 3
python -c "import zlib, bz2, mmap; print('stdlib ok')"
```

全部有输出即可开始。
