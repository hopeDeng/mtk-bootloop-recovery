# MTK 救砖与 recovery 重建 · 技能包

一套在真机（vivo Y75a / PD1718 / MT6763 / Android 7.1.1）上验证过的
MTK 手机开机循环（bootloop）救援与**原厂 recovery 重建**流程，已做机型通用化。

## 这个包能解决什么

- 刷错 recovery 后卡 logo / 反复重启 / 只能进 fastboot
- `adb reboot recovery` 黑屏，被看门狗复位
- 官方“完整 OTA”里解压不出 `recovery.img`
- 想恢复原厂 recovery 再双清 / 再升级
- 不确定该用哪个补丁、镜像到底对不对
- 想把这套流程用于其它 MTK / 高通机型

**不能**解决：A/B 设备（无 recovery 分区）、完全黑砖、忘记锁屏密码。

## 核心思路

大多数完整 OTA 里没有 `recovery.img`。恢复它需要三样东西：

1. 同一 OTA 里的 **`boot.img`**
2. OTA `system.img` 里的 **`recovery-from-boot.p`**（IMGDIFF2 差分）
3. **`recovery-resource.dat`**（bonus 数据）

再对照 `install-recovery.sh` 里的 **期望大小 + SHA1** 验收：

```
applypatch -c EMMC:/dev/block/.../recovery:22047632:a5980ff9...
```

重建结果必须逐字节对上这个 SHA1，否则不刷。

## 目录

```
mtk-bootloop-recovery/
├── SKILL.md                    ← 主流程（OpenCode 技能入口）
├── README.md
├── profiles/
│   ├── pd1718.json             vivo Y75a（已实测，含期望哈希）
│   └── generic-mtk.json        通用 MTK 模板
├── references/
│   ├── 01-triage.md            设备停在哪个阶段
│   ├── 02-para-misc.md         BCB / boot-recovery 修复
│   ├── 03-recovery-rebuild.md  IMGDIFF2 原理与重建
│   ├── 04-flash-verify.md      刷写与验证
│   ├── 05-pitfalls.md          13 个实机坑位
│   ├── 06-case-pd1718.md       完整案例与全部哈希
│   └── 07-other-models.md      适配其它机型
├── scripts/
│   ├── rescue.ps1              一键串起全流程（安全闸门）
│   ├── device_profile.py       机型配置：列出/匹配/生成/校验
│   ├── partition_scan.py       GPT 分区解析
│   ├── bootimg.py              boot/recovery 解析（v0/v1/v2 + gzip/lzma/lz4/zstd）
│   ├── imgdiff2.py             IMGDIFF2 + BSDIFF40 应用器
│   ├── rebuild_recovery.py     重建 recovery（带期望值校验）
│   ├── verify_recovery.py      刷前校验
│   ├── inspect_patch.py        补丁 chunk 表 / 两份补丁对比
│   ├── expected_sha1.py        从 system 镜像扫出期望 size/SHA1
│   ├── sdat2img.py             system.new.dat → system.img
│   ├── clear_misc_bcb.py       BCB 检查/清除（支持偏移）
│   ├── expdb_report.py         expdb 死因分析
│   ├── pull_assets.ps1         从开机设备拉补丁资源
│   └── flash_recovery.ps1      带校验的 fastboot 刷写
└── tools/TOOLS.md              所需软件与驱动
```

## 五分钟上手

```powershell
# 0. 自检
python --version
adb version
7z | Select-Object -First 1

# 1. 看设备状态 + 匹配机型配置
.\scripts\rescue.ps1 -Step diagnose -Profile auto

# 2. 先让设备能开机（清 BCB；para.bin 来自 mtkclient 备份）
python scripts\clear_misc_bcb.py para.bin
python scripts\clear_misc_bcb.py para.bin --clear --out para_fixed.bin
python mtk w para para_fixed.bin

# 3. 从 OTA zip 一路重建 + 校验（默认不刷）
.\scripts\rescue.ps1 -Step all -OtaZip .\update.zip -Profile auto

# 4. 确认输出无误后再刷
.\scripts\rescue.ps1 -Step flash -Image .\rescue_work\recovery_stock.img `
  -Profile pd1718 -ConfirmFlash
```

### 手动分步（等价）

```powershell
python scripts\sdat2img.py system.transfer_list system.new.dat system.img
7z x system.img recovery-from-boot.p etc\recovery-resource.dat -o.\ota_assets
python scripts\expected_sha1.py system.new.dat

python scripts\rebuild_recovery.py --profile pd1718 --boot boot.img ^
  --patch ota_assets\recovery-from-boot.p ^
  --bonus ota_assets\etc\recovery-resource.dat --out recovery_stock.img

python scripts\verify_recovery.py recovery_stock.img --profile pd1718
powershell -File scripts\flash_recovery.ps1 -Image recovery_stock.img -Profile pd1718
```

## 适配其它机型

```powershell
python scripts\device_profile.py --from-device --out profiles\myphone.json
python mtk r gpt gpt_main.bin
python scripts\partition_scan.py gpt_main.bin --filter boot,recovery,para,misc
# 编辑 profiles\myphone.json：bcb 分区/偏移、recovery 分区、期望哈希
python scripts\device_profile.py --validate profiles\myphone.json
.\scripts\rescue.ps1 -Step all -OtaDir D:\ota -Profile myphone
```

完整说明见 `references/07-other-models.md`。

## 使用方式

**OpenCode**：把整个 `mtk-bootloop-recovery/` 放进
`.opencode/skills/`（项目级）或 `~/.config/opencode/skills/`（全局），
即可用 ID `mtk-bootloop-recovery` 调用。

**手动**：按 `SKILL.md` / `references/` 的步骤运行 Python 脚本。
脚本只依赖 Python 3 标准库；lz4/zstd ramdisk 需要可选包或对应命令行工具。

## 安全红线

1. 先备份，再写分区；绝不写 `preloader`。
2. 未通过 `verify_recovery.py` + 期望 SHA1 的镜像绝不刷。
3. 只用 adb / fastboot / mtkclient；不运行来源不明的封装 exe。
4. 不用通用未签名 DA 的 SP Flash Tool。
5. 只刷同型号、同构建、校验过的镜像。

详见 `references/05-pitfalls.md`。
