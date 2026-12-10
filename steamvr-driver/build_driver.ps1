$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$vcvars = "C:\Program Files (x86)\Microsoft Visual Studio\2019\BuildTools\VC\Auxiliary\Build\vcvars64.bat"
if (-not (Test-Path $vcvars)) {
    throw "MSVC 2019 vcvars64.bat not found at $vcvars"
}

$outDllDir = Join-Path $root "t8vr\bin\win64"
$buildDir = Join-Path $root "build"
New-Item -ItemType Directory -Force -Path $outDllDir, $buildDir | Out-Null

$incOpenVr = Join-Path $root "third_party\openvr"
$incSrc = Join-Path $root "src"
$driverCpp = Join-Path $root "src\driver_t8vr.cpp"
$driverDll = Join-Path $outDllDir "driver_t8vr.dll"
$harnessCpp = Join-Path $root "test\test_driver_harness.cpp"
$harnessExe = Join-Path $buildDir "test_driver_harness.exe"

$cmd = @"
call "$vcvars" >nul 2>&1
cl /nologo /std:c++17 /O2 /EHsc /MD /LD /I"$incOpenVr" /I"$incSrc" "$driverCpp" /Fe:"$driverDll" /Fo:"$buildDir\driver_t8vr.obj" d3d11.lib dxgi.lib
if errorlevel 1 exit /b %errorlevel%
cl /nologo /std:c++17 /O2 /EHsc /MD /I"$incOpenVr" /I"$incSrc" "$harnessCpp" /Fe:"$harnessExe" /Fo:"$buildDir\test_driver_harness.obj" d3d11.lib dxgi.lib
if errorlevel 1 exit /b %errorlevel%
"@

$tmpBat = Join-Path $buildDir "_compile.bat"
Set-Content -Path $tmpBat -Value $cmd -Encoding ASCII
Push-Location $root
try {
    & cmd.exe /c "`"$tmpBat`""
    if ($LASTEXITCODE -ne 0) {
        throw "Build failed with exit code $LASTEXITCODE"
    }
    Write-Output "Built: $driverDll"
    Write-Output "Running SteamVR driver DX11 harness..."
    & $harnessExe
    if ($LASTEXITCODE -ne 0) {
        throw "Harness failed with exit code $LASTEXITCODE"
    }
} finally {
    Pop-Location
}
