<#
 Put a Jarvis icon on the desktop. Double-click it to start Jarvis, or to show it again.
   .\scripts\make_shortcut.ps1
#>
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$ui = Join-Path $root 'ui'
$electron = Join-Path $ui 'node_modules\electron\dist\electron.exe'
if (-not (Test-Path $electron)) { throw "Start Jarvis once first, so the interface is installed." }
$shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut(
    (Join-Path ([Environment]::GetFolderPath('Desktop')) 'Jarvis.lnk'))
$shortcut.TargetPath = $electron
$shortcut.Arguments = "`"$ui`""
$shortcut.WorkingDirectory = $ui
$shortcut.IconLocation = Join-Path $ui 'jarvis.ico'
$shortcut.Description = 'Jarvis'
$shortcut.Save()
Write-Host "Jarvis is on your desktop." -ForegroundColor Green
