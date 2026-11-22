# Sets the RTX power limit to the card's hardware maximum (or back to the default with -Restore).
# nvidia-smi -pl needs Administrator, so this script re-launches itself elevated and waits for it.
# Depending on your Windows UAC setting you either get a prompt or elevation is silent. It changes nothing else,
# never waits for a keypress, and logs to logs\gpu-max.log. The setting resets on reboot.
param([switch]$Restore)
$log = Join-Path $PSScriptRoot 'logs\gpu-max.log'
New-Item -ItemType Directory -Force (Split-Path $log) | Out-Null
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) {
  $a = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-WindowStyle', 'Hidden', '-File', "`"$PSCommandPath`"")
  if ($Restore) { $a += '-Restore' }
  try { Start-Process powershell.exe -Verb RunAs -WindowStyle Hidden -Wait -ArgumentList $a -ErrorAction Stop }
  catch { "$(Get-Date -Format s) elevation failed or was declined: $($_.Exception.Message)" | Out-File $log -Append; exit 2 }
  exit 0
}
$q = (nvidia-smi --query-gpu=power.default_limit,power.max_limit --format=csv,noheader,nounits).Split(',') | ForEach-Object { [int][double]$_.Trim() }
$target = if ($Restore) { $q[0] } else { $q[1] }
"$(Get-Date -Format s) setting power limit to $target W" | Out-File $log -Append
nvidia-smi -pl $target *>> $log
