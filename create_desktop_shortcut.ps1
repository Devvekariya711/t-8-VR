$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$desktop = [Environment]::GetFolderPath("Desktop")
if (-not (Test-Path $desktop)) {
    throw "Desktop folder not found: $desktop"
}

$pyw = Join-Path $root ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $pyw)) {
    $pyw = "pythonw.exe"
}
$launcher = Join-Path $root "pc-host\launcher.py"
$shortcutPath = Join-Path $desktop "t-8-VR.lnk"

$wsh = New-Object -ComObject WScript.Shell
$sc = $wsh.CreateShortcut($shortcutPath)
$sc.TargetPath = $pyw
$sc.Arguments = "`"$launcher`""
$sc.WorkingDirectory = $root
$sc.Description = "Start t-8-VR Headset Streaming (JioDive + Galaxy A35)"
$sc.IconLocation = "$env:SystemRoot\System32\imageres.dll,109"
$sc.Save()

Write-Output "Created Desktop shortcut: $shortcutPath"
