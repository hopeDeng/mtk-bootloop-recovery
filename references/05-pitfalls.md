# 05 · 坑位清单

按“踩中概率 × 破坏力”排序。每一条都是实机踩过的。

---

## 1. 用了设备上损坏的 `recovery-from-boot.p`

**症状**

```
ERROR: chunk 1: deflate stream is truncated by src_len=3328952.
```

或 `applypatch` 报 `source inflation returned 0`。

**原因**：`/system/recovery-from-boot.p` 与 OTA `system.img` 里的副本
不是同一份。本机设备副本 chunk1 `src_len` 比正确值短 10 字节，
重算的 newdata 长 240 字节，打出来的镜像 gzip CRC 错误。

**判断**

```powershell
python scripts\inspect_patch.py --patch device\recovery-from-boot.p --compare ota\recovery-from-boot.p
```

**处理**：始终用 `system.img`（OTA）里的那份。

---

## 2. 补丁与 `boot.img` 版本不配套

**症状**：能跑完，但 SHA1 不对；或 gzip 解压失败。

**原因**：`recovery-from-boot.p` 是相对**特定 boot.img** 的差分。

**处理**：`boot.img` 必须来自同一 OTA/同一构建号。
校验 `boot.img` SHA1 是否等于 `install-recovery.sh` 里记录的 boot 值
（本机 `928b3bd86fbbac62fc5da75d0113ac8a56f5386b`）。

---

## 3. 把 `target_len` 当成压缩后长度

IMGDIFF2 的 `target_len` 是**打补丁后的未压缩长度**。
把它和“重新压缩后的字节数”比较会永远不等（本机 29,016,320 vs 12,684,906），
进而误判“zlib 不一致”。

**处理**：只比较 `len(patched)` 与 `target_len`；压缩结果通过最终
image 大小 / `sha1` 校验。

---

## 4. 只验证结构，不验证数据

`ANDROID!` magic 对、kernel/ramdisk 大小合理，**不代表镜像可用**。
必须同时验证：

- gzip 能完整解压（`eof=True`）
- gzip 尾部 `CRC32` 与 `ISIZE` 匹配
- cpio 可解析且含 `sbin/recovery` 或 `etc/recovery.fstab`
- 文件整体 SHA1 == `install-recovery.sh` 期望值

---

## 5. 刷了别的机型的 recovery

本机曾误刷小米 armani 的 TWRP（`twrp-pd1718.img` 之类），
以及本地 Nexus 的 `recovery.img`。结果：logo 循环 / 进 recovery 黑屏。

**规则**：只刷**同型号同构建**、校验过的镜像。

---

## 6. 用 `adb reboot recovery` 判断成败

本机实测：该命令黑屏约 2 分钟 → 看门狗复位 → 回 Android，
`ro.boot.bootreason=wdt_by_pass_pwk`。

**正确**：`fastboot oem reboot-recovery`。

---

## 7. 忘记清 BCB，误以为“刷机没成功”

`para` 里 `command=boot-recovery` 会让 LK 每次都启动 recovery。
此时即使 Android 完全正常，也会表现为“开机就进/卡 recovery”。

**处理**：`clear_misc_bcb.py` 清前 `0x400` 字节。

---

## 8. 整块清 `para` / 用 `fastboot erase misc`

`para` 后半有厂商 ENV（本机在 `0x20000`、`0x40000` 附近有非零数据）。
整块清零会丢配置，甚至影响校准/序列号相关数据。

**处理**：只清 `0x400`，或用脚本生成保留其余数据的副本。

---

## 9. 用通用 DA 的 SP Flash Tool

解锁机上常见：

```
0x2001 DA_IMAGE_SIG_VERIFY_FAIL
```

**处理**：不要走这条路径。用 fastboot（刷 recovery/boot）或 mtkclient（读写分区）。

---

## 10. 运行网盘里的“一键工具” exe

`D:\BaiduNetdiskDownload\AFTool_5.1.28\__★AFTool_...exe` 这类封装工具
来源不明、行为不可控。**不要运行**。只用 adb / fastboot / mtkclient。

---

## 11. 误用 Rockchip 固件

同目录下 `update.zip`、`S-010W-A.zip` 是电视盒子的 Rockchip 固件，
**与本机无关，刷了必砖**。

**处理**：刷写前核对 SoC、机型、构建号。

---

## 12. 低电量 / 劣质线导致“莫名其妙”的循环

本机实测：电量低 + 无电池时会出现 logo 循环；换后置 USB 口、
充电到 80% 以上后稳定。

---

## 13. `adb shell` 权限不足被误判为“文件损坏”

`shell` 用户是 uid 2000，读不了 `/data`、`/cache`、块设备、
`/sys/fs/pstore`。`cat` 报 permission denied 不代表文件坏了。

**处理**：需要原始数据时走 mtkclient 或 OTA 镜像，不要依赖 shell 读块设备。
