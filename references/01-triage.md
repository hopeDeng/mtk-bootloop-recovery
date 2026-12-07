# 01 · 判断设备停在哪一层

救砖第一步永远是**定位阶段**，而不是先找固件。刷错分区、写错工具会把
可恢复的问题变成不可恢复的问题。

## 1. 看屏幕

| 屏幕表现 | 大概率位置 | 含义 |
|---|---|---|
| 完全黑屏，插 USB 有“叮”声 | BROM / preloader | 引导链最底层，可用 mtkclient |
| 只显示电池充电图标 | preloader/LK | 电池或引导参数问题 |
| 卡在品牌 logo 不动 | boot / system | boot 或 system 损坏 |
| logo 亮一下又重启（循环） | boot / recovery 反复失败 | 常见于 BCB 指向坏 recovery |
| 出现 fastboot 字样 | LK 正常 | 可直接刷 boot/recovery |
| 进入 Android 桌面 | 系统正常 | 可 adb 拉文件、读属性 |
| 出现 recovery 菜单 | recovery 正常 | 目标已达成 |

## 2. 看 USB VID/PID（Windows 设备管理器）

MediaTek 设备在设备管理器里通常显示为 `MediaTek USB Port`、
`MediaTek PreLoader USB VCOM` 或 `Android Composite ADB Interface`。

| VID:PID | 阶段 | 说明 |
|---|---|---|
| `0E8D:0003` | BROM | Boot ROM，最底层，mtkclient 可进 |
| `0E8D:2000` | preloader | 刚上电的 preloader |
| `0E8D:2001` | preloader（变体） | 与上电/按键时序有关 |
| `0E8D:2049` | Android | 实测 PD1718 正常系统 |
| fastboot 枚举 | LK/fastboot | 用 `fastboot devices` 确认 |

> 不同 SoC / 驱动版本 PID 会变。不要只认 PID，结合屏幕和 `adb/fastboot devices`。

### 确认分区名与 BCB 位置

```powershell
python mtk r gpt gpt_main.bin
python scripts\partition_scan.py gpt_main.bin --filter boot,recovery,para,misc
```

输出会告诉你 recovery 分区是否存在、BCB 候选是 `para` 还是 `misc`。
换机型时这一步必做，见 `07-other-models.md`。

PowerShell 快速查看：

```powershell
Get-PnpDevice -PresentOnly |
  Where-Object { $_.InstanceId -match 'VID_0E8D' } |
  Select-Object Status, Class, FriendlyName, InstanceId
```

## 3. 读属性（能进 Android 时）

```powershell
adb shell getprop ro.boot.mode          # normal / recovery / fastboot
adb shell getprop ro.boot.bootreason    # 上一次复位原因
adb shell getprop sys.boot_completed    # 1 = 系统起来了
adb shell getprop ro.boot.verifiedbootstate
adb shell getprop ro.boot.flash.locked
adb shell getprop ro.recovery_id
adb shell getprop ro.expect.recovery_id
```

实测 PD1718 的复位原因：

| 值 | 含义 |
|---|---|
| `power_key` | 电源键正常重启 |
| `wdt_by_pass_pwk` | 看门狗超时（系统/内核挂死），被电源键旁路 |
| `reboot` / `normal` | 正常重启 |

`ro.boot.mode=recovery` 才代表真的进了 recovery。若执行
`adb reboot recovery` 后仍然是 `normal`，说明这次没进 recovery，
不要据此判断 recovery 镜像好坏。

## 4. 读 expdb（有备份时最准）

expdb 保存最近的 boot reason、kernel panic、LK 日志：

```powershell
python scripts\expdb_report.py expdb.bin
```

重点找：

- `boot reason` / `boot mode` / `reboot`
- `watchdog` / `wdt`
- `panic` / `fatal` / `assert`
- `recovery` / `verify` / `signature`

如果 expdb 里反复出现 `watchdog`，而 recovery 又刷了错误镜像，
典型链路就是：`BCB=boot-recovery` → LK 启动坏 recovery → 内核/用户态挂死
→ 看门狗复位 → 再启动 recovery → 无限循环。

## 5. 快速决策树

```
连不上任何 USB
├─ 检查线/口/驱动 → 仍无 → 需要硬件（EMMC/编程器）
└─ 有 0E8D:0003 → mtkclient（BROM）

只有 fastboot
├─ 能读分区 → 备份 → 修复 boot/recovery
└─ 连 fastboot 都进不去 → 试 BROM

能进 Android
├─ ro.boot.mode=normal 且 sys.boot_completed=1
│  ├─ 只是想修 recovery → 走 03/04
│  └─ 反复自动重启 → 看 expdb + 清 BCB（02）
└─ 起来又重启 → 大概率 system/boot 损坏

卡在 logo / 循环
├─ 刚刷过 recovery → 先清 BCB（02），再重建 recovery（03）
├─ 刚刷过 boot → 恢复 boot 备份
└─ 什么都没刷 → 查 expdb、电池、eMMC 健康
```

## 6. 不要做的事

- 不要在没备份的情况下 `fastboot erase` / `format` 任何分区。
- 不要把“进 recovery 黑屏”直接判定为镜像损坏：先确认 BCB 和进入方式
  （见 `04-flash-verify.md`）。
- 不要在低电量下长时间刷写；PD1718 实测电量低 + 无电池会 logo 循环。
