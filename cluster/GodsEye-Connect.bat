@echo off
setlocal
title God's Eye - connect GPU workers
rem ==================================================================================================================
rem  Run this on your main God's Eye PC (the RTX 3090). It starts God's Eye if needed, finds every PC on your private
rem  network that runs GodsEye-Worker.bat, connects them, and lists every GPU with its VRAM and the combined total.
rem  The Connect button in God's Eye (right-hand panel, "GPU pool") does the same.
rem
rem  Usage:   GodsEye-Connect.bat                         find the workers automatically
rem           GodsEye-Connect.bat 192.168.1.17 192.168.1.20   also try these addresses (when your router blocks broadcasts)
rem  The PowerShell part of this file starts at the #PS-BEGIN line.
rem ==================================================================================================================
set "GE_SELF=%~f0"
set "GE_ARGS=%*"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$s=[IO.File]::ReadAllText($env:GE_SELF); iex $s.Substring($s.IndexOf([char]10+'#PS-BEGIN'))"
pause
exit /b
#PS-BEGIN
$ErrorActionPreference = 'Stop'
$API = 'http://127.0.0.1:8700'
$repo = Split-Path (Split-Path $env:GE_SELF)
function Say($t, $c = 'Gray') { Write-Host $t -ForegroundColor $c }

try {
  $up = $false
  try { Invoke-RestMethod "$API/api/capabilities" -TimeoutSec 3 | Out-Null; $up = $true } catch {}
  if (-not $up) {
    Say "God's Eye is not running: starting it ..." Cyan
    & (Join-Path $repo 'start-godseye.ps1') -NoBrowser
  }
  $addrs = @("$env:GE_ARGS" -split '[\s,;]+' | Where-Object { $_ -match '^\d{1,3}(\.\d{1,3}){3}$' })
  $body = ConvertTo-Json -InputObject @{ addresses = [object[]]$addrs } -Compress
  Say "Looking for GPU workers on your network$(if ($addrs) { " and at $($addrs -join ', ')" }) ..." Cyan
  $r = Invoke-RestMethod -Method Post "$API/api/cluster/connect" -ContentType 'application/json' -Body $body -TimeoutSec 90
  Say ""
  foreach ($g in $r.gpus) {
    $state = if ($g.online) { 'connected' } else { 'NOT reachable' }
    $col = if ($g.online) { 'Green' } else { 'Yellow' }
    Say ("  {0,-16} {1,-34} {2,6:N1} GB  ({3:N1} GB free)  {4}" -f $g.pc, $g.name, ($g.total_mb / 1024), ($g.free_mb / 1024), $state) $col
  }
  $t = $r.total
  Say ""
  Say ("  Total: {0} GPU(s) on {1} PC(s), {2:N1} GB of VRAM ({3:N1} GB free). This PC {4:N1} GB + workers {5:N1} GB." -f $t.gpus, $t.pcs, $t.vram_gb, $t.free_gb, $t.this_pc_gb, $t.workers_gb) Cyan
  foreach ($w in $r.workers) {
    if (-not $w.tag_ok) { Say "  $($w.name) runs llama.cpp $($w.tag), not $($r.tag): run GodsEye-Worker.bat /reinstall on it (RPC needs the same build everywhere)." Yellow }
    if (-not $w.online) { Say "  $($w.name) ($($w.ip)) answered, but its RPC port $($w.rpc_port) did not accept a connection: $($w.error)" Yellow }
  }
  foreach ($m in $r.missing) { Say "  $($m.name) ($($m.ip)) was connected before but did not answer now." Yellow }
  if (@($r.workers).Count -eq 0) {
    Say "  No worker answered. Check on each other PC:" Yellow
    Say "   - GodsEye-Worker.bat is running there (its window shows 'sharing ...')."
    Say "   - both PCs are on the same Wi-Fi, and that network is set to Private in Windows on the worker."
    Say "   - some routers keep Wi-Fi devices apart (AP or client isolation) or block broadcasts: run this again with the"
    Say "     worker's address, shown in its window, e.g.  GodsEye-Connect.bat 192.168.1.17"
  }
} catch {
  Say "ERROR: $($_.Exception.Message)" Red
  if ($_.ErrorDetails.Message) { Say $_.ErrorDetails.Message Red }
}
