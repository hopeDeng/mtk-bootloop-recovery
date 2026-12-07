<#
.SYNOPSIS
  One-click MTK bootloop rescue and recovery rebuild pipeline.

.DESCRIPTION
  Strings the individual tools together with safety gates:

    diagnose  - adb/fastboot state, getprop, profile match, GPT hints
    backup    - mtkclient dumps of recovery / para / boot (BROM needed)
    fix-bcb   - inspect para/misc, build a cleared copy, optionally write it
    extract   - unzip OTA, system.new.dat -> system.img, pull patch + bonus
    rebuild   - rebuild recovery.img from boot.img + IMGDIFF2 patch
    verify    - structure + gzip CRC + cpio + expected size/SHA1
    flash     - fastboot flash recovery (requires -ConfirmFlash)

  Nothing is flashed or written unless you pass -ConfirmFlash.  -DryRun prints
  the commands instead of running them.

.EXAMPLE
  .\rescue.ps1 -Step diagnose -Profile auto

.EXAMPLE
  # Full pipeline from an OTA zip; stop before flashing
  .\rescue.ps1 -Step all -OtaZip .\update.zip -Profile auto

.EXAMPLE
  # After verify passes, actually flash
  .\rescue.ps1 -Step flash -Image .\rescue_work\recovery_stock.img -Profile pd1718 -ConfirmFlash
#>
[CmdletBinding()]
param(
    [ValidateSet('diagnose', 'backup', 'fix-bcb', 'extract', 'rebuild', 'verify', 'flash', 'all')]
    [string[]]$Step = @('diagnose'),

    [string]$Profile = 'auto',
    [string]$Serial = '',
    [string]$WorkDir = '.\rescue_work',

    [string]$OtaZip = '',
    [string]$OtaDir = '',
    [string]$Boot = '',
    [string]$Patch = '',
    [string]$Bonus = '',
    [string]$Image = '',
    [string]$ParaDump = '',

    [int]$ExpectedSize = 0,
    [string]$ExpectedSha1 = '',

    [string]$Python = '',
    [string]$Adb = 'adb',
    [string]$Fastboot = 'fastboot',
    [string]$SevenZip = '',
    [string]$MtkClientDir = '',

    [switch]$ConfirmFlash,
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'

# ---------------------------------------------------------------- environment
if (-not $Python) {
    $Python = if ($env:PYTHON) { $env:PYTHON } else { 'python' }
}
$Scripts = Join-Path $PSScriptRoot 'scripts'
if (-not (Test-Path $Scripts)) {
    # rescue.ps1 may live in the pack root or in scripts/; support both.
    $Scripts = $PSScriptRoot
}
$PackRoot = Split-Path -Parent $Scripts
$Profiles = Join-Path $PackRoot 'profiles'
if (-not (Test-Path $Scripts)) { throw "scripts directory not found next to rescue.ps1: $Scripts" }

if (-not $Image) { $Image = Join-Path $WorkDir 'recovery_stock.img' }
if (-not $OtaDir -and $WorkDir) { $OtaDir = Join-Path $WorkDir 'ota' }

New-Item -ItemType Directory -Force -Path $WorkDir | Out-Null
$WorkDir = (Resolve-Path $WorkDir).Path

function Write-Header([string]$Text) {
    Write-Host ''
    Write-Host ("=" * 68)
    Write-Host $Text
    Write-Host ("=" * 68)
}

function Invoke-Py {
    param([string[]]$Arguments, [switch]$AllowFail)
    Write-Host ("python " + ($Arguments -join ' '))
    if ($DryRun) { $script:LastPyExit = 0; return }
    & $Python @Arguments
    $script:LastPyExit = $LASTEXITCODE
    if ($script:LastPyExit -ne 0 -and -not $AllowFail) {
        throw "python failed (exit $script:LastPyExit): $($Arguments -join ' ')"
    }
}

function Resolve-SevenZip {
    if ($SevenZip) { return $SevenZip }
    if ($env:SEVENZIP) { return $env:SEVENZIP }
    foreach ($candidate in @('7z', '7za',
            'C:\Program Files\7-Zip\7z.exe',
            'C:\Program Files (x86)\7-Zip\7z.exe')) {
        if (Test-Path $candidate) { return $candidate }
        $cmd = Get-Command $candidate -ErrorAction SilentlyContinue
        if ($cmd) { return $cmd.Source }
    }
    throw "7-Zip not found. Pass -SevenZip <path> or set SEVENZIP."
}

function Find-FirstFile {
    param([string[]]$Roots, [string[]]$Names)
    foreach ($root in $Roots) {
        if (-not $root -or -not (Test-Path $root)) { continue }
        foreach ($name in $Names) {
            $hit = Get-ChildItem -Path $root -Recurse -File -Filter $name -ErrorAction SilentlyContinue |
                Select-Object -First 1
            if ($hit) { return $hit.FullName }
        }
    }
    return $null
}

function Resolve-Profile {
    if ($Profile -and $Profile -ne 'auto') { return $Profile }
    $dpArgs = @((Join-Path $Scripts 'device_profile.py'), '--detect', '--json')
    if ($Adb) { $dpArgs += @('--adb', $Adb) }
    if ($Serial) { $dpArgs += @('--serial', $Serial) }
    $json = & $Python @dpArgs 2>$null
    if ($LASTEXITCODE -eq 0 -and $json) {
        try {
            $obj = ($json -join "`n") | ConvertFrom-Json
            if ($obj.profile -and $obj.profile.id) {
                Write-Host ("profile : {0} ({1})" -f $obj.profile.id, $obj.path)
                return $obj.profile.id
            }
        } catch { }
    }
    Write-Warning 'No profile matched this device; expected size/SHA1 will not be auto-filled.'
    return ''
}

function Ensure-Profile {
    if (-not $Profile -or $Profile -eq 'auto') {
        $script:Profile = Resolve-Profile
    }
}

function Get-Prop([string]$Name) {
    $value = & $Adb @adbPrefix shell getprop $Name 2>$null
    return ($value -join '').Trim()
}

$adbPrefix = @()
if ($Serial) { $adbPrefix = @('-s', $Serial) }

# --------------------------------------------------------------------- steps
function Step-Diagnose {
    Write-Header 'diagnose'

    Write-Host 'adb devices:'
    & $Adb @adbPrefix devices 2>&1 | ForEach-Object { Write-Host "  $_" }

    $props = @(
        'ro.product.device', 'ro.product.model', 'ro.board.platform',
        'ro.build.version.release', 'ro.build.version.sdk',
        'ro.boot.mode', 'ro.boot.bootreason',
        'ro.recovery_id', 'ro.expect.recovery_id'
    )
    $online = $false
    foreach ($prop in $props) {
        $value = Get-Prop $prop
        if ($value) { $online = $true }
        Write-Host ("  {0}={1}" -f $prop, $value)
    }

    if (-not $online) {
        Write-Warning 'No adb properties. Device may be in fastboot/BROM or unauthorized.'
    }

    Write-Host ''
    Write-Host 'fastboot devices:'
    & $Fastboot @adbPrefix devices 2>&1 | ForEach-Object { Write-Host "  $_" }

    $resolved = Resolve-Profile
    if ($resolved) {
        $script:Profile = $resolved
        Invoke-Py @((Join-Path $Scripts 'device_profile.py'), '--show', $resolved) -AllowFail
    }

    $gpt = Find-FirstFile -Roots @($WorkDir, (Get-Location).Path) -Names @('gpt_main.bin', 'gpt.bin')
    if ($gpt) {
        Write-Host ''
        Write-Host "GPT hints from $gpt"
        Invoke-Py @((Join-Path $Scripts 'partition_scan.py'), $gpt, '--filter', 'recovery,para,misc,boot') -AllowFail
    } else {
        Write-Host ''
        Write-Host 'Tip: dump GPT with mtkclient and rerun to confirm partition names:'
        Write-Host '  python mtk r gpt gpt_main.bin'
    }
}

function Step-Backup {
    Write-Header 'backup'
    Ensure-Profile
    if (-not $MtkClientDir) {
        Write-Warning 'No -MtkClientDir given. Run these manually in BROM mode:'
        Write-Host '  python mtk r recovery recovery.bin'
        Write-Host '  python mtk r boot boot.bin'
        Write-Host '  python mtk r para para.bin'
        return
    }
    $mtk = Join-Path $MtkClientDir 'mtk.py'
    if (-not (Test-Path $mtk)) { throw "mtk.py not found in $MtkClientDir" }
    $resolved = Resolve-Profile
    $bcbPart = 'para'
    if ($resolved) {
        $data = Get-Content -Raw -Encoding UTF8 (Join-Path $Profiles "$resolved.json") | ConvertFrom-Json
        if ($data.bcb -and $data.bcb.partition) { $bcbPart = $data.bcb.partition }
    }
    foreach ($part in @('recovery', 'boot', $bcbPart)) {
        $dest = Join-Path $WorkDir "$part.bin"
        Write-Host "reading $part -> $dest"
        if (-not $DryRun) {
            & $Python $mtk r $part $dest
            if ($LASTEXITCODE -ne 0) { Write-Warning "read failed for $part (BROM timing?)" }
        }
    }
}

function Step-FixBcb {
    Write-Header 'fix-bcb'
    Ensure-Profile
    $dump = $ParaDump
    if (-not $dump) {
        $resolved = Resolve-Profile
        $bcbPart = 'para'
        if ($resolved) {
            $data = Get-Content -Raw -Encoding UTF8 (Join-Path $Profiles "$resolved.json") | ConvertFrom-Json
            if ($data.bcb -and $data.bcb.partition) { $bcbPart = $data.bcb.partition }
        }
        $candidate = Join-Path $WorkDir "$bcbPart.bin"
        if (Test-Path $candidate) { $dump = $candidate }
    }
    if (-not $dump -or -not (Test-Path $dump)) {
        throw 'No BCB dump. Run -Step backup first, or pass -ParaDump <file>.'
    }

    $profileArgs = @()
    if ($Profile -and $Profile -ne 'auto') { $profileArgs = @('--profile', $Profile) }
    Invoke-Py (@((Join-Path $Scripts 'clear_misc_bcb.py'), $dump) + $profileArgs) -AllowFail
    if ($script:LastPyExit -eq 0) { Write-Host 'BCB already clean.'; return }

    $fixed = Join-Path $WorkDir 'para_fixed.bin'
    Invoke-Py (@((Join-Path $Scripts 'clear_misc_bcb.py'), $dump, '--clear', '--out', $fixed) + $profileArgs)

    $resolved = Resolve-Profile
    $bcbPart = 'para'
    if ($resolved) {
        $data = Get-Content -Raw -Encoding UTF8 (Join-Path $Profiles "$resolved.json") | ConvertFrom-Json
        if ($data.bcb -and $data.bcb.partition) { $bcbPart = $data.bcb.partition }
    }
    if ($MtkClientDir -and $ConfirmFlash -and -not $DryRun) {
        $mtk = Join-Path $MtkClientDir 'mtk.py'
        Write-Host "writing $fixed -> $bcbPart"
        & $Python $mtk w $bcbPart $fixed
        if ($LASTEXITCODE -ne 0) { throw "mtkclient write failed for $bcbPart" }
    } else {
        Write-Host ''
        Write-Host "Cleared copy ready: $fixed"
        Write-Host 'Write it back with:'
        Write-Host ("  python mtk w {0} {1}" -f $bcbPart, $fixed)
    }
}

function Step-Extract {
    Write-Header 'extract'
    $zip = $OtaZip
    if ($zip) {
        if (-not (Test-Path $zip)) { throw "OTA zip not found: $zip" }
        $seven = Resolve-SevenZip
        Write-Host "unzipping $zip -> $OtaDir"
        if (-not $DryRun) {
            New-Item -ItemType Directory -Force -Path $OtaDir | Out-Null
            & $seven x -y "-o$OtaDir" $zip | Out-Null
            if ($LASTEXITCODE -ne 0) { throw "7-Zip failed to extract $zip" }
        }
    }
    if (-not (Test-Path $OtaDir)) {
        throw "OTA directory not found: $OtaDir (pass -OtaZip or -OtaDir)"
    }

    if (-not $Boot) {
        $script:Boot = Find-FirstFile -Roots @($OtaDir, $WorkDir) -Names @('boot.img')
        if ($Boot) { Write-Host "boot    : $Boot" }
    }
    $newDat = Find-FirstFile -Roots @($OtaDir) -Names @('system.new.dat')
    $transfer = Find-FirstFile -Roots @($OtaDir) -Names @('system.transfer.list')
    $systemImg = Find-FirstFile -Roots @($OtaDir, $WorkDir) -Names @('system.img')

    if (-not $systemImg -and $newDat -and $transfer) {
        $systemImg = Join-Path $WorkDir 'system.img'
        Write-Host "converting $newDat -> $systemImg"
        Invoke-Py @((Join-Path $Scripts 'sdat2img.py'), $transfer, $newDat, $systemImg)
    }
    if (-not $systemImg) {
        throw 'Neither system.img nor system.new.dat + system.transfer.list found in the OTA.'
    }

    $seven = Resolve-SevenZip
    Write-Host "extracting patch + bonus from $systemImg"
    $assetDir = Join-Path $WorkDir 'ota_assets'
    New-Item -ItemType Directory -Force -Path $assetDir | Out-Null
    if (-not $DryRun) {
        & $seven x -y "-o$assetDir" $systemImg 'recovery-from-boot.p' 'etc/recovery-resource.dat' | Out-Null
    }

    if (-not $Patch) {
        $script:Patch = Find-FirstFile -Roots @($assetDir, $OtaDir) -Names @('recovery-from-boot.p')
    }
    if (-not $Bonus) {
        $script:Bonus = Find-FirstFile -Roots @($assetDir, $OtaDir) -Names @('recovery-resource.dat')
    }
    if (-not $Patch) { throw 'recovery-from-boot.p not found in the OTA system image.' }
    Write-Host "patch   : $Patch"
    if ($Bonus) { Write-Host "bonus   : $Bonus" }

    Write-Host ''
    Write-Host 'expected recovery size/SHA1:'
    $scanArgs = @((Join-Path $Scripts 'expected_sha1.py'))
    if ($newDat) { $scanArgs += $newDat }
    if ($systemImg) { $scanArgs += $systemImg }
    Invoke-Py $scanArgs -AllowFail
}

function Step-Rebuild {
    Write-Header 'rebuild'
    Ensure-Profile
    if (-not $Boot) {
        $script:Boot = Find-FirstFile -Roots @($WorkDir, $OtaDir) -Names @('boot.img')
    }
    if (-not $Patch) {
        $script:Patch = Find-FirstFile -Roots @($WorkDir, $OtaDir) -Names @('recovery-from-boot.p')
    }
    if (-not $Bonus) {
        $script:Bonus = Find-FirstFile -Roots @($WorkDir, $OtaDir) -Names @('recovery-resource.dat')
    }
    if (-not $Boot) { throw 'boot.img not found. Pass -Boot <file>.' }
    if (-not $Patch) { throw 'recovery-from-boot.p not found. Pass -Patch <file>.' }

    $arguments = @((Join-Path $Scripts 'rebuild_recovery.py'),
        '--boot', $Boot, '--patch', $Patch, '--out', $Image)
    if ($Bonus) { $arguments += @('--bonus', $Bonus) }
    if ($Profile -and $Profile -ne 'auto') { $arguments += @('--profile', $Profile) }
    if ($ExpectedSize -gt 0) { $arguments += @('--expect-size', $ExpectedSize) }
    if ($ExpectedSha1) { $arguments += @('--expect-sha1', $ExpectedSha1) }
    Invoke-Py $arguments
}

function Step-Verify {
    Write-Header 'verify'
    Ensure-Profile
    if (-not (Test-Path $Image)) { throw "Image not found: $Image" }
    $arguments = @((Join-Path $Scripts 'verify_recovery.py'), $Image)
    if ($Profile -and $Profile -ne 'auto') { $arguments += @('--profile', $Profile) }
    if ($ExpectedSize -gt 0) { $arguments += @('--expect-size', $ExpectedSize) }
    if ($ExpectedSha1) { $arguments += @('--expect-sha1', $ExpectedSha1) }
    Invoke-Py $arguments
}

function Step-Flash {
    Write-Header 'flash'
    Step-Verify
    if (-not $ConfirmFlash) {
        Write-Host ''
        Write-Host 'Verification passed. Nothing was flashed.'
        Write-Host 'Re-run with -ConfirmFlash to actually flash:'
        $line = "  .\rescue.ps1 -Step flash -Image `"$Image`""
        if ($Profile -and $Profile -ne 'auto') { $line += " -Profile $Profile" }
        $line += ' -ConfirmFlash'
        Write-Host $line
        return
    }
    $flashScript = Join-Path $Scripts 'flash_recovery.ps1'
    $arguments = @('-Image', $Image, '-Adb', $Adb, '-Fastboot', $Fastboot)
    if ($Profile -and $Profile -ne 'auto') { $arguments += @('-Profile', $Profile) }
    if ($Serial) { $arguments += @('-Serial', $Serial) }
    if ($ExpectedSha1) { $arguments += @('-ExpectedSha1', $ExpectedSha1) }
    if ($ExpectedSize -gt 0) { $arguments += @('-ExpectedSize', $ExpectedSize) }
    if ($DryRun) { Write-Host ("powershell -File {0} {1}" -f $flashScript, ($arguments -join ' ')); return }
    & $flashScript @arguments
}

# ---------------------------------------------------------------------- main
Write-Host ("rescue  : workdir={0}" -f $WorkDir)
Write-Host ("python  : {0}" -f $Python)
if ($DryRun) { Write-Host 'mode    : DRY RUN (no writes, no flashes)' }

foreach ($name in $Step) {
    switch ($name) {
        'diagnose' { Step-Diagnose }
        'backup' { Step-Backup }
        'fix-bcb' { Step-FixBcb }
        'extract' { Step-Extract }
        'rebuild' { Step-Rebuild }
        'verify' { Step-Verify }
        'flash' { Step-Flash }
        'all' {
            Step-Diagnose
            $dump = $ParaDump
            if (-not $dump) {
                $candidate = Join-Path $WorkDir 'para.bin'
                if (Test-Path $candidate) { $dump = $candidate }
            }
            if ($dump) { Step-FixBcb } else { Write-Host "`n[skip] fix-bcb: no para dump (run -Step backup first)" }
            if ($OtaZip -or $OtaDir -or $Patch) { Step-Extract } else { Write-Host "`n[skip] extract: pass -OtaZip or -OtaDir" }
            if ($Patch -or $Boot) { Step-Rebuild } else { Write-Host "`n[skip] rebuild: no patch/boot found" }
            if (Test-Path $Image) { Step-Flash } else { Write-Host "`n[skip] flash: no image built" }
        }
    }
}

Write-Host ''
Write-Host 'done.'

