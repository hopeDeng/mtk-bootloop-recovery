---
name: MTK 救砖与 recovery 重建
description: 诊断 MTK/vivo 等手机的开机循环（bootloop），清除 para/misc 中的 boot-recovery 标志，并从官方 OTA 内的 IMGDIFF2 差分包精确重建 recovery.img，校验后安全刷写。适用于 recovery 被刷错、只能进 fastboot/BROM、OTA 包里找不到 recovery.img、想恢复原厂 recovery 的情况。内置机型配置与一键 rescue 流程，可适配其它 MTK/高通机型。
---

# MTK 救砖与 recovery 重建

一套经过实机验证的流程（vivo Y75a / PD1718 / MT6763，Android 7.1.1），
并已做机型通用化：BCB 分区、recovery 分区、补丁源镜像、header 版本、
ramdisk 压缩格式都可以按机型配置。

核心结论：**大多数“完整 OTA”里根本没有 `recovery.img`**，它藏在
`/system/recovery-from-boot.p`（IMGDIFF2 差分）里；用 OTA 内未损坏的那份
补丁 + 同一版本的 `boot.img` 可以逐字节还原原厂 recovery。

## 先判断：是不是这个技能

| 现象 | 适用 |
|---|---|
| 刷了别的机型 recovery 后卡 logo / 反复重启 | ✅ |
| `adb reboot recovery` 黑屏、只能进 fastboot | ✅ |
| OTA 刷机包里解压不出 `recovery.img` | ✅ |
| 想恢复原厂 recovery 再做双清 | ✅ |
| 想适配其它 MTK / 高通机型 | ✅ 见 `references/07-other-models.md` |
| A/B 设备、压根没有 recovery 分区 | ❌ 用 boot/slot 方案 |
| 黑砖、连 BROM 都进不去、需要 EMMC 编程器 | ❌ 先查硬件 |
| 只是忘记锁屏密码 | ❌ 不要用本流程，风险不成比例 |

## 一键流程（推荐）

```powershell
# 只诊断，不写任何东西
.\scripts\rescue.ps1 -Step diagnose -Profile auto

# 从 OTA 一路重建 + 校验，最后只提示刷写命令
.\scripts\rescue.ps1 -Step all -OtaDir D:\ota -Profile auto

# 确认无误后真正刷写
.\scripts\rescue.ps1 -Step flash -Image .\rescue_work\recovery_stock.img `
  -Profile pd1718 -ConfirmFlash
```

`rescue.ps1` 子步骤：

| Step | 作用 |
|---|---|
| `diagnose` | adb/fastboot 状态、getprop、机型配置匹配、GPT 提示 |
| `backup` | mtkclient 备份 recovery / boot / para |
| `fix-bcb` | 检查 BCB，生成清理副本，可选写回 |
| `extract` | 解 OTA、`system.new.dat → system.img`、取补丁与 bonus |
| `rebuild` | 重建 recovery，并带期望值校验 |
| `verify` | 结构 + CRC + cpio + size/SHA1 |
| `flash` | fastboot 刷写（必须 `-ConfirmFlash`） |

**默认不写、不刷。**`-DryRun` 只打印命令。

## 安全红线（违反任何一条都可能变砖）

1. **先读后写**：任何分区刷写前，必须完整读出原分区并保存。
2. **绝不写 `preloader`**，除非你确认有对应版本的完整包和救砖手段。
3. **绝不刷未校验的镜像**：必须通过 `verify_recovery.py`（结构 + CRC + cpio）
   + 期望 SHA1。
4. **不运行来源不明的封装 exe**（网盘里的“一键工具”）。只用 adb/fastboot/mtkclient。
5. **不要用通用 DA 的 SP Flash Tool**：解锁机上常见 `0x2001 DA_IMAGE_SIG_VERIFY_FAIL`。
6. 电量 > 50%，用后置 USB 口/带供电 HUB，不要用前面板或劣质线。
7. 每次只改一个分区，改完立即验证，再动下一个。

## 机型配置（profiles）

```powershell
python scripts\device_profile.py --list
python scripts\device_profile.py --detect          # 匹配当前连接的设备
python scripts\device_profile.py --from-device --out profiles\myphone.json
python scripts\device_profile.py --validate profiles\myphone.json
```

内置：

- `profiles/pd1718.json`：vivo Y75a，已实测，含期望 size/SHA1
- `profiles/generic-mtk.json`：通用 MTK 模板

配置里记录 BCB 分区/偏移、recovery 分区、补丁源镜像、期望哈希。
其它机型适配见 `references/07-other-models.md`。

## 五步流程（手动版）

### 0. 判断设备停在哪个阶段

见 `references/01-triage.md`。看屏幕 + USB VID/PID：

- `0E8D:0003` / MediaTek USB Port → BROM
- `0E8D:2000` → preloader
- fastboot 设备 → LK 正常
- adb `device` → Android 已起来

```powershell
adb shell getprop ro.boot.mode
adb shell getprop ro.boot.bootreason    # wdt_by_pass_pwk = 看门狗复位
```

### 1. 备份（mtkclient）

```powershell
python mtk r recovery recovery.bin
python mtk r boot boot.bin
python mtk r para para.bin
```

### 2. 修 bootloop：清 para/misc 的 BCB

```powershell
python scripts\clear_misc_bcb.py para.bin
python scripts\clear_misc_bcb.py para.bin --profile pd1718 --clear --out para_fixed.bin
python mtk w para para_fixed.bin
```

细节见 `references/02-para-misc.md`。默认只清前 `0x400` 字节，保留 ENV。

### 3. 从 OTA 重建 recovery

```powershell
# 3.1 system.new.dat -> system.img
python scripts\sdat2img.py system.transfer_list system.new.dat system.img

# 3.2 取补丁与 bonus
7z x system.img recovery-from-boot.p etc\recovery-resource.dat -o.\ota_assets

# 3.3 读出期望 size/SHA1
python scripts\expected_sha1.py system.new.dat

# 3.4 重建（用 --profile 自动填期望值）
python scripts\rebuild_recovery.py --profile pd1718 ^
  --boot boot.img ^
  --patch ota_assets\recovery-from-boot.p ^
  --bonus ota_assets\etc\recovery-resource.dat ^
  --out recovery_stock.img
```

原理、格式与失败模式见 `references/03-recovery-rebuild.md`。

> 关键：`--patch` 和 `--boot` 必须来自**同一个 OTA/同一构建**。
> 设备 `/system` 里那份补丁可能对应另一个 `boot.img`，会静默产出错误镜像。

### 4. 校验（不通过绝不刷）

```powershell
python scripts\verify_recovery.py recovery_stock.img --profile pd1718
```

必须同时满足：

- `ANDROID!` 头、kernel/ramdisk 尺寸合理
- ramdisk 能完整解压（gzip CRC/ISIZE；lzma/xz 无尾部 CRC）
- cpio 能解析，含 `sbin/recovery` 或 `etc/recovery.fstab`
- 文件大小、SHA1 与 `install-recovery.sh` 中的期望值一致

### 5. 刷写并验证启动

```powershell
powershell -File scripts\flash_recovery.ps1 -Image recovery_stock.img -Profile pd1718
# 或
.\scripts\rescue.ps1 -Step flash -Image recovery_stock.img -Profile pd1718 -ConfirmFlash
```

**进入 recovery 的正确方式**（PD1718 实测）：

- ✅ `fastboot oem reboot-recovery`
- ✅ 关机后按音量上+电源（机型略有差异）
- ❌ `adb reboot recovery`：本机会黑屏约 2 分钟，然后看门狗复位

看到 recovery 菜单 = 成功。回滚方法见 `references/04-flash-verify.md`。

## 脚本速查

| 脚本 | 用途 |
|---|---|
| `scripts/rescue.ps1` | 一键：diagnose/backup/fix-bcb/extract/rebuild/verify/flash |
| `scripts/device_profile.py` | 机型配置：列出/匹配/生成/校验 |
| `scripts/partition_scan.py` | 解析 GPT，确认 recovery/para/misc 分区名 |
| `scripts/bootimg.py` | 解析 boot/recovery（v0/v1/v2），打印 ramdisk/cpio |
| `scripts/imgdiff2.py` | IMGDIFF2 + BSDIFF40 应用器（库） |
| `scripts/rebuild_recovery.py` | 从补丁重建 recovery（带期望值校验） |
| `scripts/verify_recovery.py` | 刷前校验：头、CRC、cpio、SHA1 |
| `scripts/inspect_patch.py` | 查看 chunk 表；`--compare` 对比两份补丁 |
| `scripts/expected_sha1.py` | 从 system 镜像扫出期望 size/SHA1 |
| `scripts/sdat2img.py` | `system.new.dat` → `system.img` |
| `scripts/clear_misc_bcb.py` | 检查/清除 BCB（支持 `--offset`） |
| `scripts/expdb_report.py` | 解析 expdb：boot reason、panic |
| `scripts/pull_assets.ps1` | 从开机设备拉取补丁资源 |
| `scripts/flash_recovery.ps1` | 带校验的 fastboot 刷写 |

工具与版本清单：`tools/TOOLS.md`。
完整案例（含全部哈希与偏移）：`references/06-case-pd1718.md`。
其它机型适配：`references/07-other-models.md`。

## 最容易踩的坑

1. 用设备上损坏的 `/system/recovery-from-boot.p`，而不是 `system.img` 里的那份。
2. 补丁与 `boot.img` 版本不匹配；宽容模式会产出“看起来正常、其实错误”的镜像。
3. 忘记校验 gzip 尾部 CRC —— 结构对了，数据仍然可能是坏的。
4. 刷进别的机型的 recovery（如小米 armani 的 TWRP）。
5. 用 `adb reboot recovery` 判断刷机失败。
6. 把整块 `/cache` 权限问题误判为补丁损坏。
7. 换机型时没改 BCB 分区名/偏移，清了等于没清。

详见 `references/05-pitfalls.md`。
