# Creates (or refreshes) the desktop shortcut for the local job board.
# Usage: powershell -ExecutionPolicy Bypass -File .\scripts\create_desktop_shortcut.ps1

param(
    [string]$Name = "Local Job Agent"
)

$ErrorActionPreference = "Stop"

$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Target = Join-Path $ProjectRoot "scripts\start_dashboard.bat"
$Icon = Join-Path $ProjectRoot "dashboard\assets\job-agent.ico"

if (-not (Test-Path $Target)) {
    throw "Launcher not found: $Target"
}

$Desktop = [Environment]::GetFolderPath("Desktop")
$ShortcutPath = Join-Path $Desktop "$Name.lnk"

$Shell = New-Object -ComObject WScript.Shell
$Shortcut = $Shell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = $Target
$Shortcut.WorkingDirectory = $ProjectRoot
$Shortcut.Description = "Open the Local Job Agent job board (localhost)"
$Shortcut.WindowStyle = 1
if (Test-Path $Icon) {
    $Shortcut.IconLocation = "$Icon,0"
}
$Shortcut.Save()

Write-Host "Desktop shortcut created: $ShortcutPath"
Write-Host "It opens the board at http://127.0.0.1:8765/"
