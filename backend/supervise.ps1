# God's Eye supervisor: keeps the backend running. Every 15 s it asks http://127.0.0.1:8700/api/capabilities.
# - Not listening at all: starts the backend (same command as restart.ps1).
# - Listening but not answering for 3 minutes: restarts it, but only if the process on port 8700 is God's Eye's own uvicorn
#   (its command line contains app.main:app). Agent tasks resume from their checkpoints after a restart; GPU jobs are marked
#   interrupted and can be recovered from the Task Manager.
# Never touches Ollama, ComfyUI or Blender. Log: E:\AI\GodsEye\logs\supervisor.log
# Run it by hand, or start it at login instead of GodsEye-hidden.vbs (your choice; nothing is registered automatically).
param([int]$IntervalSec = 15, [int]$HungSec = 180, [switch]$Remote)
$root = Split-Path $PSScriptRoot -Parent
$log = Join-Path $root 'logs\supervisor.log'
function Write-Log($m) { "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  $m" | Add-Content -Path $log -Encoding utf8 }
function Test-Up { try { Invoke-RestMethod http://127.0.0.1:8700/api/capabilities -TimeoutSec 8 | Out-Null; return $true } catch { return $false } }
function Start-Backend {
  $bind = if ($Remote) { '0.0.0.0' } else { '127.0.0.1' }
  Start-Process -FilePath "$PSScriptRoot\.venv\Scripts\python.exe" -ArgumentList '-m','uvicorn','app.main:app','--host',$bind,'--port','8700' `
    -WorkingDirectory $PSScriptRoot -WindowStyle Hidden `
    -RedirectStandardOutput "$root\logs\backend.out.log" -RedirectStandardError "$root\logs\backend.err.log"
  Write-Log "started the backend ($($bind):8700)"
}
Write-Log "supervisor started (pid $PID)"
$downSince = $null
while ($true) {
  if (Test-Up) { $downSince = $null }
  else {
    $c = Get-NetTCPConnection -LocalPort 8700 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $c) { Write-Log "backend not listening"; Start-Backend; Start-Sleep 20; continue }
    if (-not $downSince) { $downSince = Get-Date; Write-Log "backend listening but not answering (pid $($c.OwningProcess))" }
    elseif (((Get-Date) - $downSince).TotalSeconds -ge $HungSec) {
      $cmd = (Get-CimInstance Win32_Process -Filter "ProcessId=$($c.OwningProcess)").CommandLine
      if ($cmd -match 'app\.main:app') {
        Write-Log "no answer for $HungSec s: restarting God's Eye's backend (pid $($c.OwningProcess))"
        Stop-Process -Id $c.OwningProcess -Force; Start-Sleep 2; Start-Backend; $downSince = $null; Start-Sleep 20; continue
      } else { Write-Log "port 8700 is held by another program ($cmd): not touching it" ; $downSince = Get-Date }
    }
  }
  Start-Sleep $IntervalSec
}
