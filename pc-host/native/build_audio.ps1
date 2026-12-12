$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$src = Join-Path $scriptDir "audio_capture.cpp"
$outDll = Join-Path $scriptDir "t8vr_audio.dll"
$vcvars = "C:\Program Files (x86)\Microsoft Visual Studio\2019\BuildTools\VC\Auxiliary\Build\vcvars64.bat"

if (-not (Test-Path $vcvars)) {
    throw "Visual Studio 2019 Build Tools vcvars64.bat not found at $vcvars"
}

$objDir = Join-Path $scriptDir "build"
New-Item -ItemType Directory -Force -Path $objDir | Out-Null

$cmd = "`"$vcvars`" >nul && cl.exe /nologo /O2 /EHsc /std:c++17 /LD `"$src`" /Fo`"$objDir\\`" /Fe`"$outDll`" ole32.lib mmdevapi.lib propsys.lib uuid.lib /link /IMPLIB:`"$objDir\\t8vr_audio.lib`" /PDB:`"$objDir\\t8vr_audio.pdb`""
Write-Host "Building t8vr_audio.dll..."
cmd /c $cmd
if ($LASTEXITCODE -ne 0) {
    throw "cl.exe failed with exit code $LASTEXITCODE"
}
Write-Host "Built $outDll cleanly."
