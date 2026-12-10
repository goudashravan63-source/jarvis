<#
 Start Jarvis.
   .\scripts\jarvis.ps1            # the Jarvis window (voice, tools, everything)
   .\scripts\jarvis.ps1 -Text      # router + text chat in this terminal
   .\scripts\jarvis.ps1 -Hermes    # router + full Hermes chat
   .\scripts\jarvis.ps1 -NoChat    # only make sure the router is running
   .\scripts\jarvis.ps1 -Stop      # stop the router
#>
param([switch]$NoChat, [switch]$Stop, [switch]$Hermes, [switch]$Text)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$port = 8765
$envFile = Join-Path $root '.env'
if (Test-Path $envFile) {
    $p = (Select-String -Path $envFile -Pattern '^\s*JARVIS_ROUTER_PORT\s*=\s*(\d+)' | Select-Object -First 1)
    if ($p) { $port = [int]$p.Matches[0].Groups[1].Value }
}
$url = "http://127.0.0.1:$port"

$uv = (Get-Command uv -ErrorAction SilentlyContinue).Source
if (-not $uv) { $uv = Join-Path $env:USERPROFILE '.local\bin\uv.exe' }

function Get-RouterProcessId {
    (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1).OwningProcess
}

if ($Stop) {
    $id = Get-RouterProcessId
    if ($id) { Stop-Process -Id $id -Force; Write-Host "Router stopped." } else { Write-Host "Router was not running." }
    return
}

if (-not ($Text -or $Hermes -or $NoChat)) {
    $ui = Join-Path $root 'ui'
    $electron = Join-Path $ui 'node_modules\electron\dist\electron.exe'
    if (-not (Test-Path $electron)) {
        Write-Host "First run: installing the interface ..."
        Push-Location $ui
        try { npm ci } finally { Pop-Location }
        if (-not (Test-Path $electron)) { throw "Interface install failed. Run 'npm ci' inside ui\ to see why." }
    }
    Start-Process -FilePath $electron -ArgumentList "`"$ui`"" -WorkingDirectory $ui
    return
}

if (-not (Get-RouterProcessId)) {
    if (-not (Test-Path $uv)) { throw "uv not found. Install it from https://docs.astral.sh/uv/ first." }
    Write-Host "Starting router on $url ..."
    Start-Process -FilePath $uv -ArgumentList 'run', 'python', '-m', 'router' -WorkingDirectory $root -WindowStyle Hidden
    $ready = $false
    for ($i = 0; $i -lt 30 -and -not $ready; $i++) {
        Start-Sleep -Milliseconds 500
        try { Invoke-RestMethod "$url/status" -TimeoutSec 2 | Out-Null; $ready = $true } catch { }
    }
    if (-not $ready) { throw "Router did not start. Run 'uv run python -m router' to see the error." }
}

$s = Invoke-RestMethod "$url/status"
$ready = ($s.providers | Where-Object { $_.has_key } | ForEach-Object { $_.name }) -join ' -> '
Write-Host "Router ready ($ready)." -ForegroundColor Green
foreach ($w in $s.warnings) { Write-Host "Warning: $($w.provider) at $($w.percent)% of its daily limit." -ForegroundColor Yellow }

if (-not $NoChat) {
    $hermesBin = Join-Path $env:LOCALAPPDATA 'hermes\bin'
    if ($env:Path -notlike "*$hermesBin*") { $env:Path = "$hermesBin;$env:Path" }
    if ($Hermes) {
        hermes chat
    } else {
        $env:JARVIS_ROUTER_PORT = "$port"
        Push-Location $root
        try { & $uv run python -m brain } finally { Pop-Location }
    }
}
