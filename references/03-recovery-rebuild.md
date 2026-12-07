# 03 · 从 OTA 重建原厂 recovery.img

## 为什么 OTA 里没有 recovery.img

Android 5.0 之后，recovery 不再随 OTA 一起发布完整镜像，而是：

1. 出厂时 `recovery` 分区 == 当时的 `boot.img` 的 ramdisk 替换版；
2. OTA 包里只放 **`/system/recovery-from-boot.p`**（相对 `boot.img` 的差分）；
3. 首次启动时 `/system/bin/install-recovery.sh` 用 `applypatch` 把
   `boot.img` 打补丁成 `recovery.img`，写回分区；
4. `install-recovery.sh` 里同时写着目标分区的 **长度和 SHA1**，作为“是否
   已经装好”的判据。

所以官方完整包里找不到 `recovery.img` 是**正常的**，不是下载不全。

## IMGDIFF2 格式

```
"IMGDIFF2"
u32 num_chunks
每个 chunk:
  u32 type            0=NORMAL 1=GZIP(IMGDIFF1) 2=DEFLATE 3=RAW
  NORMAL : u64 src_start, u64 src_len, u64 patch_off
  DEFLATE: u64 src_start, u64 src_len, u64 patch_off,
           u64 source_uncompressed_len, u64 target_len,
           u32 level, u32 method, u32 window_bits,
           u32 mem_level, u32 strategy
  RAW    : u32 len, u8 data[len]
之后按顺序拼接每个非 RAW chunk 的 BSDIFF40 流
```

要点：

- `src_start/src_len` 指向 **source 镜像（boot.img）里已压缩的字节**；
- DEFLATE chunk 先 inflate 这段压缩流，得到
  `source_uncompressed_len` 长的数据（不够就用 `recovery-resource.dat`
  补 **bonus**）；
- 对解压后的数据应用 BSDIFF40；
- 结果长度必须等于 `target_len`（**未压缩**长度，不是压缩后长度）；
- 再用记录里的 `level/method/window_bits/mem_level/strategy` 重新压缩。

```
boot.img ──[src_start, src_len]──> 压缩块
                                    │ inflate(window_bits)
                                    ▼
                         解压数据 + bonus(recovery-resource.dat)
                                    │ bsdiff patch
                                    ▼
                            patched 未压缩数据 (len == target_len)
                                    │ zlib compress(level, method, ...)
                                    ▼
                              recovery.img 的一部分
```

`target_len` 是**未压缩**长度。这一点极易误判：`target_len` 和
`expanded_len` 看起来很接近（本机 29,016,320 vs 10,269,967），但拿它去和
“重新压缩后的字节数”比较必然不等。

## 完整操作（Windows / PowerShell）

### 1. 展开 system.new.dat

```powershell
python scripts\sdat2img.py system.transfer_list system.new.dat system.img
```

实测：`new_blocks 970707` → `system.img` 4,294,967,296 字节。

### 2. 取出补丁与 bonus

7-Zip 能直接读 ext4 镜像：

```powershell
7z x system.img recovery-from-boot.p etc\recovery-resource.dat -o.\ota_assets
```

或者用 7-Zip 打开 `system.img` 浏览，路径就是
`recovery-from-boot.p` 和 `etc/recovery-resource.dat`。

### 3. 读出设备期望的 size / SHA1

```powershell
python scripts\expected_sha1.py system.new.dat
```

输出：

```
boot     size=12692368 sha1=928b3bd86fbbac62fc5da75d0113ac8a56f5386b
recovery size=22047632 sha1=a5980ff9d437178c4acf8ce00b8760074bc8ac88
```

这就是 `install-recovery.sh` 里 `applypatch -c EMMC:...:recovery:22047632:...`
那一行。**把它作为验收标准**。

### 4. 重建

```powershell
python scripts\rebuild_recovery.py ^
  --boot boot.img ^
  --patch recovery-from-boot.p ^
  --bonus recovery-resource.dat ^
  --out recovery_stock.img ^
  --profile pd1718
```

`--profile` 会从 `profiles/<id>.json` 自动填入期望 size/SHA1；
也可以显式传 `--expect-size` / `--expect-sha1`（显式值优先）。

如果补丁是相对上一版 recovery.img 的（部分厂商），把旧 recovery 作为源：

```powershell
python scripts\rebuild_recovery.py --boot old_recovery.img --patch recovery-from-boot.p ...
```

`--boot` 只是“源镜像”参数名，接受任意同版本 boot 容器。

成功标志：

```
rebuilt  : recovery_stock.img (22047632 bytes)
sha1     : a5980ff9d437178c4acf8ce00b8760074bc8ac88
gzip     : out=29016320 eof=True crc=OK isize=OK
cpio     : 226 entries
OK: image verified.
```

`boot.img` 必须是**同一 OTA 内**的那份。版本不符时，即使“能跑完”，
SHA1 也不会对得上。

### 5. 检查补丁本身

```powershell
python scripts\inspect_patch.py --patch ota\recovery-from-boot.p
python scripts\inspect_patch.py --patch device\recovery-from-boot.p --compare ota\recovery-from-boot.p
```

本机实测对比（关键证据）：

| 字段 | 设备 `/system` 副本 | OTA `system.img` 副本 |
|---|---|---|
| 大小 | 6,423,095 | 6,423,049 |
| chunk1 `src_len` | 0x32cbb8 | 0x32cbc2 |
| chunk1 `target_len` | 29,016,576 | 29,016,320 |
| chunk2 `src_start` | 0xc193c2 | 0xc193cc |
| chunk2 `new_size` | 5,394 | 5,404 |

设备的副本**短了 10 字节**，用它打补丁会 `source inflation returned 0`。
必须用 OTA 里那份。

## 常见失败模式

| 现象 | 原因 | 处理 |
|---|---|---|
| `deflate stream is truncated by src_len` | 补丁与 boot.img 不配套（本机设备副本即如此） | 换 OTA 内补丁 / 换正确 boot.img |
| `expanded_len != inflated + bonus` | 缺少或多了 bonus 数据 | 检查 `recovery-resource.dat` |
| 重建成功但 SHA1 不对 | boot.img 版本不符，或 zlib 参数差异 | 换 boot.img；不要刷 |
| `gzip CRC mismatch` | 输出被截断/写入错误 | 重新重建，别刷 |
| `target_len` 不等 | 补丁/source 不配套 | 视为失败 |

> `rebuild_recovery.py --tolerate-short-src` 只用于取证分析：
> 它会越过 `src_len` 继续解压，产出一个“结构正常但内容错误”的镜像。
> **永远不要刷这种镜像。**

## 其它机型

- 分区名、BCB 偏移、补丁源镜像：用 `profiles/*.json` 配置，见
  `07-other-models.md`。
- 镜像头 v1/v2（Android 9+）与 ramdisk 的 lzma/xz/lz4/zstd：`bootimg.py`
  自动识别；lz4/zstd 需要额外包或命令行工具。
- page size 与补丁 zlib 参数都从文件里自动读取，无需手填。
