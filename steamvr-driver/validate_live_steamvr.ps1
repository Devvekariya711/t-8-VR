# Live SteamVR DirectMode pre-flight check & validation runner for t-8-VR.
param(
    [switch]$NoLaunch
)

$ErrorActionPreference = "Stop"
$DriverRoot = $PSScriptRoot
$RepoRoot = Split-Path -Parent $DriverRoot
$PythonExe = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$DriverDll = Join-Path $DriverRoot "t8vr\bin\win64\driver_t8vr.dll"
$HarnessExe = Join-Path $DriverRoot "build\test_driver_harness.exe"

if (-not (Test-Path $DriverDll) -or -not (Test-Path $HarnessExe)) {
    Write-Host "[validate] Building driver_t8vr.dll + DirectMode harness..."
    & (Join-Path $DriverRoot "build_driver.ps1")
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

Write-Host "[validate] Verifying C++ DX11 SwapSet harness..."
Push-Location $DriverRoot
try {
    & $HarnessExe
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
} finally {
    Pop-Location
}

Write-Host "[validate] Checking OpenVR registration and SteamVR runtime..."
$RawOut = & $PythonExe (Join-Path $RepoRoot "pc-host\steamvr_bridge.py") --register
if ($LASTEXITCODE -ne 0) {
    Write-Host $RawOut
    exit $LASTEXITCODE
}

# First line(s) may be the registration note; extract the trailing JSON object.
$Text = ($RawOut -join "`n")
$JsonStart = $Text.IndexOf("{")
$Status = $Text.Substring($JsonStart) | ConvertFrom-Json

Write-Host ("  driver_t8vr.dll   : {0}" -f $Status.dll_exists)
Write-Host ("  openvr registered : {0} ({1})" -f $Status.openvr_registered, $Status.vrpath_file)
Write-Host ("  steamvr installed : {0} ({1})" -f $Status.steamvr_installed, $Status.runtime_path)

if (-not $Status.steamvr_installed) {
    Write-Host ""
    Write-Warning "SteamVR is NOT installed on this PC yet (Steam/SteamVR registry & openvr runtime missing)."
    Write-Host "Next steps to finish live SteamVR validation:"
    Write-Host "  1. Install Steam and install SteamVR (Store AppID 250820)."
    Write-Host "  2. Launch SteamVR once so Steam creates its runtime paths."
    Write-Host "  3. Re-run: powershell -NoProfile -ExecutionPolicy Bypass -File steamvr-driver\validate_live_steamvr.ps1"
    exit 2
}

if ($NoLaunch) {
    Write-Host "[validate] Pre-flight PASSED (NoLaunch mode)."
    exit 0
}

Write-Host "[validate] Starting SteamVR + t-8-VR DirectMode Server..."
if ($Status.vrstartup_path) {
    Start-Process -FilePath $Status.vrstartup_path
    Start-Sleep -Seconds 3
}
& $PythonExe -u (Join-Path $RepoRoot "pc-host\server.py") --mode steamvr
