# 04 · 刷写与验证

## 前置条件

- 已通过 `verify_recovery.py --expect-size ... --expect-sha1 ...`
- 已备份原 `recovery` 分区（mtkclient 或 `fastboot` 读不出就直接 dd/备份工具）
- 电量 > 50%，线材可靠
- 知道怎么回滚

## 用脚本刷写

```powershell
powershell -ExecutionPolicy Bypass -File scripts\flash_recovery.ps1 `
  -Image .\recovery_stock.img `
  -Profile pd1718

# 或显式给期望值
powershell -ExecutionPolicy Bypass -File scripts\flash_recovery.ps1 `
  -Image .\recovery_stock.img `
  -ExpectedSha1 a5980ff9d437178c4acf8ce00b8760074bc8ac88
```

`-Profile` 会从 `profiles\<id>.json` 自动填入期望大小/SHA1 和进入 recovery
的命令（`flash.enter_recovery`）。`rescue.ps1 -Step flash` 是同一套逻辑，
额外要求 `-ConfirmFlash`。

脚本会：

1. 检查文件存在、以 `ANDROID!` 开头、SHA1 匹配 —— 不匹配直接拒绝；
2. `adb reboot bootloader`；
3. 轮询 `fastboot devices` 直到出现；
4. `fastboot flash recovery <img>`；
5. `fastboot oem reboot-recovery`。

`-Restore` 或 `-NoRecoveryBoot` 只刷不自动进 recovery，适合恢复旧备份。

## 手工步骤（等价）

```powershell
adb reboot bootloader
fastboot devices
fastboot flash recovery recovery_stock.img
fastboot oem reboot-recovery
```

## 进入 recovery 的正确方式（实测）

| 方式 | 结果 |
|---|---|
| `fastboot oem reboot-recovery` | ✅ 稳定进入 vivo recovery 菜单 |
| 关机后 音量上 + 电源 | ✅ 通常可用 |
| `adb reboot recovery` | ❌ 实测黑屏约 2 分钟，看门狗复位回 Android |
| `fastboot reboot recovery` | ❌ 该机型常被忽略 |

所以：**不要用 `adb reboot recovery` 判断镜像好坏**。
如果只能用 adb，用 `adb reboot bootloader` 再 `fastboot oem reboot-recovery`。

## 怎么确认真的进了 recovery

```powershell
adb devices                      # vivo recovery 里通常是空的
adb shell getprop ro.boot.mode   # 能连上时应为 recovery
```

vivo 原厂 recovery **默认不开放 adb**，所以 `adb devices` 为空是正常的。
最可靠的确认是**屏幕出现 recovery 菜单**（重启/双清/安装升级包等）。

如果黑屏超过约 2 分钟：

1. 设备会被看门狗复位回 Android（`ro.boot.bootreason=wdt_by_pass_pwk`）；
2. 说明 recovery 镜像或分区有问题；
3. 回滚：

```powershell
# 用 mtkclient（BROM）
python mtk w recovery OLD_recovery.bin

# 或 fastboot
fastboot flash recovery OLD_recovery.bin
```

## 刷完之后的校验

### fastboot 侧

```powershell
fastboot getvar partition-size:recovery
fastboot getvar partition-type:recovery
```

### Android 侧

```powershell
adb shell getprop ro.recovery_id
adb shell getprop ro.expect.recovery_id
```

- `ro.recovery_id` 来自**已刷入**镜像头部的 id 字段；
- `ro.expect.recovery_id` 来自 bootloader 对期望镜像的记录。

本机两者不同（`0x29b47653…` vs `0x72d4dc5c…`），但设备
`verifiedbootstate=orange`、`flash.locked=0`，**不做强制校验**，属正常。

### `install-recovery.sh` 行为

刷入正确镜像后，分区 SHA1 等于脚本里的期望值，脚本会打印
“already installed”并跳过——这正是需要的结果。此时设备上那份损坏的
`/system/recovery-from-boot.p` 也不会再造成影响。

## 安全回滚清单

- [ ] 保留原 `recovery` 分区完整 dump（不是“重建版”）
- [ ] 保留 `recovery_stock.img` 与其 SHA1
- [ ] 知道 BROM 进入方法
- [ ] 知道 `para` 备份位置（BCB 可能残留 `boot-recovery`）
- [ ] 回滚后先用 `clear_misc_bcb.py` 确认 BCB 干净
