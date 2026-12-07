# 02 · 修 bootloop：清掉 para / misc 里的 boot-recovery

## 原理

Android 用一块叫 **BCB**（Bootloader Control Block）的区域在
bootloader 与 recovery 之间传话。AOSP 结构（小端，共 2048 字节）：

| 偏移 | 大小 | 字段 | 典型内容 |
|---|---|---|---|
| `0x000` | 32 | `command` | `boot-recovery`、`bootonce-bootloader` |
| `0x020` | 32 | `status` | 更新状态 |
| `0x040` | 768 | `recovery` | `--wipe_data`、`--reason=...` |
| `0x340` | 32 | `stage` | 分阶段更新 |
| `0x360` | 1184 | `reserved` | 保留 |

MTK 机型通常把这块放在 **`para`** 分区（512 KiB）的偏移 0；高通机型叫
`misc`。分区后半部分可能有厂商 ENV 数据，**不能整块清零**。

失败链路：

```
刷入错误 recovery / recovery 损坏
        ↓
系统或用户触发“重启到 recovery”
        ↓
BCB.command = "boot-recovery" 写入 para
        ↓
LK 每次开机都去启动坏 recovery → 内核挂死 → 看门狗复位
        ↓
无限循环（表现为卡 logo / 反复重启 / 黑屏 2 分钟后重启）
```

只要清掉 BCB，设备立刻能正常进 Android；recovery 可以之后再修。

## 步骤

### 1. 备份 para

```powershell
python mtk r para para.bin
```

BROM 进入：关机 → 按住音量上+下（或全部硬件键）→ 插 USB。
mtkclient 每次新会话前删除 `.state`，失败就重新抓 preloader。

### 2. 检查

```powershell
python scripts\clear_misc_bcb.py para.bin

# 换机型/非 MTK 时用配置里的分区与偏移（misc、0x800 等）
python scripts\clear_misc_bcb.py misc.bin --profile myphone
# 或直接指定
python scripts\clear_misc_bcb.py misc.bin --offset 0x800
```

实测 PD1718 输出：

```
command : b'boot-recovery'
recovery: b'recovery\n--wipe_data\n--reason=MasterClearConfirm_udisk\n--locale=zh_CN\n\n'
BCB is dirty.
```

这就是“反复进 recovery 双清、但 recovery 已坏”的典型状态。

### 3. 生成干净副本

```powershell
python scripts\clear_misc_bcb.py para.bin --clear --out para_fixed.bin
```

默认只把前 `0x400` 字节清零：

- 覆盖 `command` / `status` / `recovery` / `stage` 的前半
- 保留 `0x400` 之后的厂商数据（实测 ENV 在 `0x20000`、`0x40000` 附近）

脚本**不会修改输入文件**，并会打印被保留的非零区域。

### 4. 写回

```powershell
python mtk w para para_fixed.bin
```

实测日志：

```
Wrote ...\para_fixed.bin to sector 67648 with sector count 1024.
```

即 `67648 × 512 = 34,635,776` 字节偏移，1024 扇区 = 512 KiB。

### 5. 验证

```powershell
python scripts\clear_misc_bcb.py para_fixed.bin
# BCB is empty (clean). Nothing to do.   exit=0
```

重启，设备应回到 Android。

## 注意

- 清 BCB **不会**修复 recovery，只是让设备能正常开机。
- 清 BCB 也不会删除用户数据；但原 `recovery` 字段里可能残留 `--wipe_data`，
  清掉后就不会再自动双清。
- 如果清完仍然循环，问题不在 BCB：查 `boot` 是否损坏、`expdb` 是否有 panic。
- 不要用 `fastboot erase misc` 代替：不同厂商分区名/布局不同，且擦除可能
  连 ENV 一起丢。
- 写 `para` 属于高风险操作，务必先备份、确认文件大小与原分区一致。
