# 07 · 适配其它机型

本技能最初针对 vivo Y75a（PD1718 / MT6763 / Android 7.1.1），但核心逻辑与
机型无关。需要按机型改的只有四类东西：

| 会变的 | 在哪 | 怎么确定 |
|---|---|---|
| BCB 分区名与偏移 | `profile.bcb` | `partition_scan.py` + 分区 dump |
| recovery 分区名 / 是否存在 | `profile.recovery` | GPT |
| 补丁的源镜像 | `profile.recovery.patch_source` | 补丁 chunk 表 + 版本 |
| ramdisk 压缩格式 | 自动识别 | `bootimg.py` |
| page size | 自动识别（镜像头） | — |
| 补丁 zlib 参数 | 自动读取（补丁内） | — |

## 1. 生成机型配置

```powershell
python scripts\device_profile.py --from-device --out profiles\myphone.json
python scripts\device_profile.py --validate profiles\myphone.json
```

生成的是骨架：`match` 已经填好，`bcb`/`recovery` 需要你确认。

也可以直接看当前设备匹配到哪个配置：

```powershell
python scripts\device_profile.py --detect
```

## 2. 确认真实分区名

```powershell
python mtk r gpt gpt_main.bin
python scripts\partition_scan.py gpt_main.bin --filter boot,recovery,para,misc,userdata
```

输出会直接给出：

- 有没有 `recovery` 分区；
- BCB 候选是 `para` 还是 `misc`；
- 分区的起止扇区与字节数。

把结果写进 profile：

```json
"bcb":     { "partition": "misc", "offset": 0, "clear_size": 1024, "size": 524288 },
"recovery":{ "partition": "recovery", "patch_source": "boot" }
```

> 若 GPT 里**没有** `recovery`：这是 A/B 或 “recovery-in-boot” 设备，
> 本流程不适用（recovery 是 `boot` ramdisk 的一部分）。见文末。

## 3. 确认 BCB 偏移

先用 mtkclient 读 BCB 分区，再检查：

```powershell
python mtk r para para.bin
python scripts\clear_misc_bcb.py para.bin --offset 0
```

如果打印出的 `command` 是乱码或全空，但设备确实卡在 recovery，尝试：

```powershell
python scripts\clear_misc_bcb.py para.bin --offset 0x800
```

常见布局：

| 平台 | 分区 | 偏移 |
|---|---|---|
| MTK | `para`（512 KiB） | `0` |
| 多数高通 | `misc`（512 KiB / 1 MiB） | `0` |
| 少数厂商 | `misc` | `0x800` 或 `0x1000` |

确认后写进 profile 的 `bcb.offset` 与 `bcb.clear_size`（通常 `1024`）。

## 4. 确认补丁的源镜像

看补丁 chunk 表：

```powershell
python scripts\inspect_patch.py --patch recovery-from-boot.p
```

- `src_start`/`src_len` 落在 **boot.img** 范围内 → `patch_source: "boot"`
- 若明显对应上一版 **recovery.img**（部分厂商这样做）→ `patch_source: "recovery"`

后一种情况在重建时把旧 recovery 作为源：

```powershell
python scripts\rebuild_recovery.py --boot old_recovery.img --patch recovery-from-boot.p ...
```

`--boot` 只是个“源镜像”参数名，接受任意同版本容器。

## 5. 镜像头与 ramdisk 压缩

`bootimg.py` 自动识别：

| header | 典型系统 | 额外段 |
|---|---|---|
| v0 | Android ≤ 8 | `dt`（可选） |
| v1 | Android 9 | `recovery_dtbo` |
| v2 | Android 10+ | `recovery_dtbo` + `dtb` |

ramdisk：

- `gzip`：完整校验 CRC32 + ISIZE
- `lzma` / `xz`：Python 标准库解码（无尾部 CRC）
- `lz4`：需要 `pip install lz4`，或先用 `lz4 -d` 解压
- `zstd`：需要 `pip install zstandard`，或先用 `zstd -d`

不支持的格式会**明确报错**，不会“假装通过”。

## 6. 验收标准不变

无论机型，唯一可靠的刷前判据仍是：

```
文件大小 + SHA1 == install-recovery.sh 里的期望值
```

拿不到期望值时，至少要求：

1. `verify_recovery.py` 通过（头、ramdisk 解压、CRC、cpio）；
2. 重建时 `target_len` 全部匹配；
3. 与同版本官方镜像的大小一致。

```powershell
python scripts\expected_sha1.py system.new.dat
```

## 7. 跑通用流程

```powershell
# 自动识别机型 + 配置
.\scripts\rescue.ps1 -Step all -OtaDir D:\ota -Profile auto
```

`rescue.ps1` 会：

1. 用 adb 属性匹配 profile；
2. 找 GPT / OTA / boot / patch；
3. 重建并强制校验；
4. 只有加 `-ConfirmFlash` 才真正刷写。

## 8. 不适用的情况

| 情况 | 原因 | 替代 |
|---|---|---|
| A/B 设备（无 `recovery` 分区） | recovery 在 boot ramdisk | 修 boot / 用 fastboot 切换 slot |
| Samsung Odin 机型 | 分区格式与刷写协议不同 | Odin + 官方 tar |
| 需要签名 DA 的 SP Flash | 未签名 DA 会 `0x2001` | fastboot / mtkclient |
| 全盘加密且 data 损坏 | 本流程只修引导/recovery | 官方售后工具 |

## 9. 提交新机型配置

确认可用后，把 `profiles/<id>.json` 一起放进技能包即可。至少包含：

```json
{
  "id": "myphone",
  "name": "Brand Model",
  "match": { "ro.product.device": "...", "ro.board.platform": "..." },
  "bcb": { "partition": "misc", "offset": 0, "clear_size": 1024 },
  "recovery": {
    "partition": "recovery",
    "patch_source": "boot",
    "expected_size": 12345678,
    "expected_sha1": "…40 hex…"
  },
  "flash": { "enter_recovery": ["fastboot", "oem", "reboot-recovery"] }
}
```
