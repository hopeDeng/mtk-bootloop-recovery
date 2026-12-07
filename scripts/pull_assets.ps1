<#
.SYNOPSIS
  Pull the recovery rebuild assets from a booted Android device.

.DESCRIPTION
  Needs only adb (no root): /system/recovery-from-boot.p and
  /system/etc/recovery-resource.dat are world-readable on these builds.
  Also saves build fingerprints and tries to grab install-recovery.sh
  (which may be blocked without root).

.EXAMPLE
  .\pull_assets.ps1 -OutDir .\pd1718_assets
#>
param(
    [string]$OutDir = ".\device_assets",
    [string]$Adb = "adb",
    [string]$Serial = ""
)

$ErrorActionPreference = "Stop"

$adbPrefix = @()
if ($Serial) { $adbPrefix = @("-s", $Serial) }

function Invoke-Adb {
    param([string[]]$Arguments)
    & $Adb @adbPrefix @Arguments
}

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$OutDir = (Resolve-Path $OutDir).Path

& $Adb start-server 2>&1 | Out-Null

$devices = (Invoke-Adb @("devices")) -join "`n"
Write-Host $devices
if ($devices -notmatch "\sdevice\s*$") {
    throw "No adb device in 'device' state. Unlock the phone and accept the RSA prompt."
}

$props = @(
    "ro.build.fingerprint",
    "ro.build.version.release",
    "ro.build.version.incremental",
    "ro.product.device",
    "ro.product.model",
    "ro.boot.mode",
    "ro.boot.verifiedbootstate",
    "ro.boot.flash.locked",
    "ro.recovery_id",
    "ro.expect.recovery_id"
)
$propFile = Join-Path $OutDir "buildinfo.txt"
$lines = foreach ($p in $props) {
    $v = (Invoke-Adb @("shell", "getprop $p")) -join ""
    "$p=$v"
}
$lines | Set-Content -Encoding UTF8 $propFile
Write-Host "saved $propFile"

$assets = @(
    @{ Remote = "/system/recovery-from-boot.p"; Local = "recovery-from-boot.p" },
    @{ Remote = "/system/etc/recovery-resource.dat"; Local = "recovery-resource.dat" },
    @{ Remote = "/system/bin/install-recovery.sh"; Local = "install-recovery.sh" }
)

foreach ($asset in $assets) {
    $dest = Join-Path $OutDir $asset.Local
    Write-Host "pulling $($asset.Remote) ..."
    Invoke-Adb @("pull", $asset.Remote, $dest) 2>&1 | ForEach-Object { Write-Host "  $_" }
}

Write-Host "`nSHA256:"
Get-ChildItem $OutDir -File | ForEach-Object {
    $hash = (Get-FileHash -Algorithm SHA256 $_.FullName).Hash
    "{0}  {1}  {2}" -f $hash, $_.Length, $_.Name
}
Write-Host "`nIf install-recovery.sh is missing (permission denied), extract it from the OTA's"
Write-Host "system image instead: sdat2img.py + 7z, or scan the image with expected_sha1.py."
