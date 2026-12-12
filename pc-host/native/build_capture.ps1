$ErrorActionPreference = 'Stop'
$captureRoot = $PSScriptRoot
$captureBuild = Join-Path $captureRoot 'build'
$captureVcvars = 'C:\Program Files (x86)\Microsoft Visual Studio\2019\BuildTools\VC\Auxiliary\Build\vcvars64.bat'
if (-not (Test-Path -LiteralPath $captureVcvars)) { throw 'MSVC Build Tools are required.' }
New-Item -ItemType Directory -Force -Path $captureBuild | Out-Null
$captureSource = Join-Path $captureRoot 'capture.cpp'
$captureDll = Join-Path $captureBuild 't8vr_capture.dll'
$captureObj = Join-Path $captureBuild 'capture.obj'
$captureBat = Join-Path $captureBuild 'compile.cmd'
$captureLines = @(
    ('@call "{0}" >nul' -f $captureVcvars),
    ('@cl /nologo /std:c++17 /EHsc /O2 /MD /LD /DWIN32_LEAN_AND_MEAN /DNOMINMAX "{0}" /Fo:"{1}" /Fe:"{2}" d3d11.lib dxgi.lib d3dcompiler.lib windowsapp.lib /link /INCREMENTAL:NO' -f $captureSource,$captureObj,$captureDll)
)
Set-Content -LiteralPath $captureBat -Value $captureLines -Encoding ASCII
Push-Location $captureBuild
try {
    & cmd.exe /c $captureBat
    if ($LASTEXITCODE -ne 0) { throw 'Windows capture build failed.' }
} finally { Pop-Location }
