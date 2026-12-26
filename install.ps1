<#
.SYNOPSIS
  Sets up the Sonos bridge to start when you sign in and to restart itself if it ever stops.

.DESCRIPTION
  Registers a Windows scheduled task that launches bridge\sonos_bridge.py at sign-in and then
  checks every minute. If the bridge is already running, the check exits instantly; if it has
  stopped or crashed, the check starts it again.

.EXAMPLE
  .\install.ps1 -Room "Living Room"
  .\install.ps1 -Room "Living Room" -Device "Sonos Desk"
  .\install.ps1 -Uninstall
#>
param(
  [string]$Room,
  [string]$Device,
  [string]$Python,
  [switch]$Uninstall
)
$ErrorActionPreference = 'Stop'
$TaskName = 'Sonos PC Sync bridge'
$bridgeDir = Join-Path $PSScriptRoot 'bridge'
$bridge = Join-Path $bridgeDir 'sonos_bridge.py'
$config = Join-Path $bridgeDir 'config.json'

function Get-BridgeProcess {
  Get-CimInstance Win32_Process -Filter "Name='python.exe' or Name='pythonw.exe'" |
    Where-Object { $_.CommandLine -and $_.CommandLine.Contains($bridge) -and $_.CommandLine -notmatch '--list' }
}

if ($Uninstall) {
  Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
  Get-BridgeProcess | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -Confirm:$false }
  $tray = [regex]::Escape((Join-Path $bridgeDir 'tray.ps1'))
  Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" |
    Where-Object { $_.CommandLine -match "\s-File\s+(?:`"$tray`"|$tray)\s*$" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -Confirm:$false }
  Write-Host 'Removed the scheduled task and stopped the bridge and tray.'
  return
}

# --- Find a Python that has audioop (3.12 or earlier, or 3.13+ with audioop-lts) ---
function Test-Python($exe) {
  if (-not $exe -or -not (Test-Path $exe)) { return $false }
  $cli = Join-Path (Split-Path $exe) 'python.exe'
  if (-not (Test-Path (Join-Path (Split-Path $exe) 'pythonw.exe'))) { return $false }
  & $cli -W ignore -c "import audioop" 2>$null
  return $LASTEXITCODE -eq 0
}
if ($Python) {
  if ((Split-Path $Python -Leaf) -ieq 'python.exe') { $Python = Join-Path (Split-Path $Python) 'pythonw.exe' }
} else {
  $candidates = @()
  if (Get-Command py -ErrorAction SilentlyContinue) {
    foreach ($v in '-3.12', '-3.11', '-3') { $candidates += (& py $v -c "import sys;print(sys.executable)" 2>$null) }
  }
  $candidates += (Get-Command python -All -ErrorAction SilentlyContinue | ForEach-Object Source)
  foreach ($c in $candidates) { if (Test-Python $c) { $Python = Join-Path (Split-Path $c) 'pythonw.exe'; break } }
}
if (-not (Test-Python $Python)) {
  throw 'No suitable Python found. Install Python 3.12 (or run "pip install audioop-lts" on 3.13+), or pass -Python C:\path\to\pythonw.exe'
}

# --- Save settings ---
$cfg = @{}
if (Test-Path $config) { (Get-Content $config -Raw | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $cfg[$_.Name] = $_.Value } }
if ($Room) { $cfg.room = $Room }
if ($Device) { $cfg.device = $Device }
if (-not $cfg.room) {
  throw "Tell me which Sonos room to use: .\install.ps1 -Room ""Room name"". To see your rooms: python ""$bridge"" --list"
}
[IO.File]::WriteAllText($config, ($cfg | ConvertTo-Json), (New-Object Text.UTF8Encoding $false))

# --- Register the watchdog task ---
$user = "$env:USERDOMAIN\$env:USERNAME"
$action = New-ScheduledTaskAction -Execute $Python -Argument "`"$bridge`"" -WorkingDirectory $bridgeDir
$atLogon = New-ScheduledTaskTrigger -AtLogOn -User $user
$everyMinute = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 1)
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
  -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -Hidden
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $atLogon, $everyMinute -Settings $settings `
  -Principal $principal -Description 'Streams a Windows playback device to Sonos. Restarts the bridge within a minute if it stops.' -Force | Out-Null

# --- Start it now ---
Start-ScheduledTask -TaskName $TaskName
$ok = $false
foreach ($i in 1..20) {
  Start-Sleep -Milliseconds 500
  try { Invoke-WebRequest 'http://127.0.0.1:47123/' -UseBasicParsing -TimeoutSec 2 | Out-Null; $ok = $true; break } catch {}
}
if ($ok) {
  Write-Host "Bridge is running for room ""$($cfg.room)"". It starts at sign-in and restarts itself within a minute if it stops."
} else {
  Write-Warning "The task is set up, but the bridge didn't answer yet. Check $env:TEMP\SonosBridge.log"
}
