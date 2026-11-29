# Keep Windows Print Spooler alive.
# Runs as SYSTEM via scheduled tasks (on start + every 10 minutes).
# Some optimizer tools (e.g. Microsoft PC Manager "System Boost") keep switching
# the Spooler service from Automatic to Manual, so it does not start after a reboot.
# This guard restores Autostart and starts the service whenever it is found broken.

$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$logDir = Join-Path $root "data"
if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir -Force | Out-Null }
$log = Join-Path $logDir "spooler_guard.log"

function write_log([string]$s) {
  $line = "[" + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + "] " + $s
  Add-Content -Path $log -Value $line -Encoding utf8
  # keep the file small
  try {
    $lines = Get-Content $log -ErrorAction SilentlyContinue
    if ($lines.Count -gt 400) { $lines | Select-Object -Last 200 | Set-Content $log -Encoding utf8 }
  } catch {}
}

$changed = $false
try {
  $regStart = (Get-ItemProperty "HKLM:\SYSTEM\CurrentControlSet\Services\Spooler").Start
  if ($regStart -ne 2) {
    sc.exe config Spooler start= auto | Out-Null
    write_log ("StartupType was " + $regStart + " (not Automatic) -> restored to Automatic")
    $changed = $true
  }
} catch {
  write_log ("read/repair startup type failed: " + $_.Exception.Message)
}

try {
  $svc = Get-Service Spooler
  if ($svc.Status -ne 'Running') {
    sc.exe start Spooler | Out-Null
    Start-Sleep -Seconds 2
    $svc = Get-Service Spooler
    write_log ("Spooler was stopped -> start requested, now " + $svc.Status)
    $changed = $true
  }
} catch {
  write_log ("start service failed: " + $_.Exception.Message)
}

if (-not $changed) {
  # silent when healthy; uncomment next line for verbose heartbeat
  # write_log "healthy"
}
