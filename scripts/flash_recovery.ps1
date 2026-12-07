<#
.SYNOPSIS
  Flash a verified recovery image with fastboot, with guard rails.

.DESCRIPTION
  Refuses to flash unless:
    * the file exists and starts with ANDROID!
    * -ExpectedSha1 matches (when supplied)
    * -ExpectedSize matches (when supplied)
  Expected values can come from a model profile (-Profile pd1718).

  Then: adb reboot bootloader -> fastboot flash recovery -> enter recovery
  (default `fastboot oem reboot-recovery`, which is the reliable entry on
  these MTK/vivo devices; plain `fastboot reboot recovery` is often ignored).

.EXAMPLE
  .\flash_recovery.ps1 -Image .\recovery_stock.img -Profile pd1718

.EXAMPLE
  .\flash_recovery.ps1 -Image .\recovery_stock.img `
      -ExpectedSha1 a5980ff9d437178c4acf8ce00b8760074bc8ac88

.EXAMPLE
  # Restore a previous dump without booting recovery
  .\flash_recovery.ps1 -Image .\OLD_recovery.bin -Restore
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Image,
    [string]$Profile = "",
    [string]$ExpectedSha1 = "",
    [long]$ExpectedSize = 0,
    [string]$Serial = "",
    [string]$Adb = "adb",
    [string]$Fastboot = "fastboot",
    [int]$BootloaderTimeoutSec = 60,
    [string[]]$EnterRecoveryArgs = @("oem", "reboot-recovery"),
    [switch]$Restore,
    [switch]$NoRecoveryBoot
)

$ErrorActionPreference = "Stop"

if ($Profile) {
    $profilePath = if (Test-Path $Profile) { $Profile } else {
        Join-Path (Split-Path -Parent $PSScriptRoot) "profiles\$Profile.json"
    }
    if (-not (Test-Path $profilePath)) { throw "Profile not found: $Profile" }
    $data = Get-Content -Raw -Encoding UTF8 $profilePath | ConvertFrom-Json
    if ($data.recovery) {
        if (-not $ExpectedSha1 -and $data.recovery.expected_sha1) {
            $ExpectedSha1 = $data.recovery.expected_sha1
        }
        if ($ExpectedSize -eq 0 -and $data.recovery.expected_size) {
            $ExpectedSize = [long]$data.recovery.expected_size
        }
    }
    if (-not $PSBoundParameters.ContainsKey("Serial") -and $data.serial) {
        $Serial = $data.serial
    }
    if (-not $PSBoundParameters.ContainsKey("EnterRecoveryArgs") -and
        $data.flash -and $data.flash.enter_recovery) {
        $entry = @($data.flash.enter_recovery)
        # profiles may spell the whole command (fastboot oem reboot-recovery)
        if ($entry.Count -gt 0 -and $entry[0] -match 'fastboot(\.exe)?$') {
            $entry = @($entry | Select-Object -Skip 1)
        }
        if ($entry.Count -gt 0) { $EnterRecoveryArgs = $entry }
    }
    Write-Host ("profile: {0}" -f $data.id)
}

if (-not (Test-Path $Image)) { throw "Image not found: $Image" }
$Image = (Resolve-Path $Image).Path
$info = Get-Item $Image

$magic = [System.IO.File]::ReadAllBytes($Image)[0..7]
$magicText = [System.Text.Encoding]::ASCII.GetString($magic)
if ($magicText -ne "ANDROID!") {
    throw "Not an Android boot/recovery image (magic '$magicText')."
}

$sha1 = (Get-FileHash -Algorithm SHA1 $Image).Hash.ToLower()
Write-Host ("image : {0}" -f $Image)
Write-Host ("size  : {0} bytes" -f $info.Length)
Write-Host ("sha1  : {0}" -f $sha1)

if ($ExpectedSize -gt 0 -and $info.Length -ne $ExpectedSize) {
    throw "Size mismatch: file $($info.Length) != expected $ExpectedSize. Refusing to flash."
}
if ($ExpectedSha1) {
    if ($sha1 -ne $ExpectedSha1.ToLower()) {
        throw "SHA1 mismatch: file $sha1 != expected $ExpectedSha1. Refusing to flash."
    }
    Write-Host "sha1 matches the expected value."
} else {
    Write-Host "WARNING: no expected SHA1 supplied; only the header magic was checked."
    Write-Host "         Run verify_recovery.py first."
}

$adbPrefix = @()
$fbPrefix = @()
if ($Serial) {
    $adbPrefix = @("-s", $Serial)
    $fbPrefix = @("-s", $Serial)
}

& $Adb start-server 2>&1 | Out-Null
$devices = (& $Adb @adbPrefix devices 2>&1) -join "`n"
Write-Host "`n$devices"
if ($devices -notmatch "\sdevice\s*$") {
    throw "No adb device in 'device' state."
}
if ($Serial -and $devices -notmatch [regex]::Escape($Serial)) {
    throw "adb device $Serial is not connected."
}

Write-Host "rebooting to bootloader ..."
& $Adb @adbPrefix reboot bootloader

$ready = $false
for ($i = 0; $i -lt $BootloaderTimeoutSec; $i++) {
    Start-Sleep -Seconds 1
    $fb = (& $Fastboot @fbPrefix devices 2>&1) -join "`n"
    if ($fb -match "\sfastboot\s*$") { $ready = $true; break }
}
if (-not $ready) { throw "fastboot device did not appear within $BootloaderTimeoutSec s." }
Write-Host $fb

Write-Host "flashing recovery ..."
& $Fastboot @fbPrefix flash recovery $Image
if ($LASTEXITCODE -ne 0) { throw "fastboot flash failed with exit code $LASTEXITCODE" }

if ($Restore -or $NoRecoveryBoot) {
    Write-Host "`nFlashed. Run 'fastboot reboot' when ready."
    exit 0
}

Write-Host "booting recovery ..."
& $Fastboot @fbPrefix @EnterRecoveryArgs
Write-Host @"

Expect the stock recovery menu. USB/adb usually stays OFF in vivo recovery.
If the screen is black for more than ~2 minutes, the image or partition is bad:
the watchdog will reboot to Android, and you can restore with:
  .\flash_recovery.ps1 -Image .\OLD_recovery.bin -Restore
"@
