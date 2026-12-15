@echo off
setlocal
title God's Eye GPU worker
rem ==================================================================================================================
rem  God's Eye GPU worker. Copy this one file to each extra PC (Flow X13, ROG Ally, ...) and double-click it.
rem
rem  First run: installs llama.cpp build b13269 (its GPU RPC server) in C:\GodsEyeWorker - Vulkan, which drives every GPU
rem  (NVIDIA, AMD, Intel, built-in graphics), plus CUDA when all of the PC's GPUs are NVIDIA - and opens the Windows firewall
rem  for your PRIVATE network only. It asks for administrator rights once for that. Later runs update it when needed.
rem  Every run: shares EVERY GPU of this PC (built-in graphics too, e.g. a Radeon 780M using RAM as VRAM) with God's Eye on
rem  your main PC until you close this window.
rem
rem  Options:   GodsEye-Worker.bat /reinstall      download and set up again
rem             GodsEye-Worker.bat /vulkan         share through Vulkan even on NVIDIA (if CUDA gives trouble)
rem             GodsEye-Worker.bat /dedicated      leave built-in graphics out (less VRAM, but no slow shared-RAM GPU)
rem             GodsEye-Worker.bat /uninstall      remove the worker, its firewall rules and its folder
rem  The PowerShell part of this file starts at the #PS-BEGIN line.
rem ==================================================================================================================
set "GE_SELF=%~f0"
set "GE_ARGS=%*"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$s=[IO.File]::ReadAllText($env:GE_SELF); iex $s.Substring($s.IndexOf([char]10+'#PS-BEGIN'))"
set "GE_RC=%errorlevel%"
if not "%GE_RC%"=="0" pause
exit /b %GE_RC%
#PS-BEGIN
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
if (-not $GE_SELF) { $GE_SELF = $env:GE_SELF }
if (-not $GE_MODE) {
  $GE_MODE = 'run'
  if ("$env:GE_ARGS" -match '/reinstall') { $GE_MODE = 'reinstall' }
  if ("$env:GE_ARGS" -match '/uninstall') { $GE_MODE = 'uninstall' }
}

$TAG = 'b13269'                      # must be the same llama.cpp build on every PC (God's Eye checks it)
$ROOT = 'C:\GodsEyeWorker'
$RPC_PORT = 50052
$DISC_PORT = 50053
$URL = "https://github.com/ggml-org/llama.cpp/releases/download/$TAG"
$CFG = Join-Path $ROOT 'worker.json'
$RULE = "God's Eye GPU worker"

function Say($t, $c = 'Gray') { Write-Host $t -ForegroundColor $c }
function Test-Admin { ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator) }

function Invoke-Elevated($mode) {
  # the same file again, as administrator, for one step; this window waits for it. -EncodedCommand: no quoting problems with paths.
  $self = $GE_SELF.Replace("'", "''")
  $cmd = "`$GE_MODE='$mode'; `$GE_SELF='$self'; `$s=[IO.File]::ReadAllText(`$GE_SELF); iex `$s.Substring(`$s.IndexOf([char]10+'#PS-'+'BEGIN'))"
  $enc = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($cmd))
  $p = Start-Process powershell -Verb RunAs -Wait -PassThru -ArgumentList "-NoProfile -ExecutionPolicy Bypass -EncodedCommand $enc"
  if ($p.ExitCode -ne 0) { throw "The administrator step ($mode) did not finish (exit code $($p.ExitCode))." }
}

function Get-CudaDriver {
  # highest CUDA version the installed NVIDIA driver supports, from nvidia-smi; 0.0 when there is none
  $smi = (Get-Command nvidia-smi -ErrorAction SilentlyContinue).Source
  if (-not $smi) { $smi = "$env:SystemRoot\System32\nvidia-smi.exe"; if (-not (Test-Path $smi)) { return [version]'0.0' } }
  $o = (& cmd /c "`"$smi`" 2>nul") -join "`n"
  # 'CUDA Version: 12.4' (older drivers) or 'CUDA UMD Version: 13.4' (newer ones)
  if ($o -match 'CUDA (?:UMD )?Version:\s*([0-9]+)\.([0-9]+)') { return [version]"$($Matches[1]).$($Matches[2])" }
  [version]'0.0'
}

function Select-Shared($devs) {
  # every GPU llama.cpp can use with at least 1 GB, built-in graphics included; /dedicated leaves the built-in ones out
  $ok = @($devs | Where-Object { $_.total_mb -ge 1024 -and $_.name -notmatch 'llvmpipe|SwiftShader|Microsoft Basic' })
  if ("$env:GE_ARGS" -match '/dedicated') { $d = @($ok | Where-Object { -not $_.integrated }); if ($d.Count -gt 0) { $ok = $d } }
  $ok
}

function Get-CudaWanted {
  # the CUDA build, only when every GPU this PC shares is NVIDIA (CUDA cannot drive AMD or Intel GPUs: then all run on Vulkan)
  if ("$env:GE_ARGS" -match '/vulkan') { return $null }
  if (-not (Test-Path (Join-Path $ROOT "llama\$TAG-vulkan\llama-server.exe"))) { return $null }
  $share = @(Select-Shared @(Get-Devices 'vulkan'))
  if ($share.Count -eq 0 -or @($share | Where-Object { $_.name -notmatch 'NVIDIA' }).Count -gt 0) { return $null }
  $cv = Get-CudaDriver
  # CUDA minor-version compatibility: the 13.5 build runs on any CUDA 13.x driver; 12.4 for 12.4 - 12.x drivers
  if ($cv -ge [version]'13.0') { return 'cuda-13.5' }
  if ($cv -ge [version]'12.4') { return 'cuda-12.4' }
  Say "  NVIDIA driver too old for CUDA 12.4: these GPUs run through Vulkan. Update the NVIDIA driver for CUDA." Yellow
  $null
}

function Get-Download($name, $dest) {
  Say "  downloading $name ..."
  $tmp = "$dest.part"
  & curl.exe --fail --location --silent --show-error --retry 3 -o $tmp "$URL/$name"
  if ($LASTEXITCODE -ne 0) { throw "Download failed: $URL/$name" }
  Move-Item -Force $tmp $dest
}

function Install-Flavour($fl) {
  $dir = Join-Path $ROOT "llama\$TAG-$fl"
  if (Test-Path (Join-Path $dir 'ggml-rpc-server.exe')) { Say "  llama.cpp $TAG ($fl) is already installed"; return }
  New-Item -ItemType Directory -Force (Join-Path $ROOT 'downloads') | Out-Null
  if ($fl -eq 'vulkan') { $zips = @("llama-$TAG-bin-win-vulkan-x64.zip") }
  else { $cv = $fl.Substring(5); $zips = @("llama-$TAG-bin-win-cuda-$cv-x64.zip", "cudart-llama-bin-win-cuda-$cv-x64.zip") }
  $tmp = "$dir.tmp"
  if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp }
  New-Item -ItemType Directory -Force $tmp | Out-Null
  foreach ($z in $zips) {
    $zp = Join-Path $ROOT "downloads\$z"
    if (-not (Test-Path $zp)) { Get-Download $z $zp }
    Expand-Archive -Force $zp $tmp
  }
  $exe = Get-ChildItem -Recurse $tmp -Filter 'ggml-rpc-server.exe' | Select-Object -First 1
  if (-not $exe) { throw "ggml-rpc-server.exe is not in the $fl download." }
  if ($exe.DirectoryName -ne (Resolve-Path $tmp).Path) {   # a zip with a top folder: put the runtime DLLs next to the programs
    Get-ChildItem $tmp -File | Move-Item -Destination $exe.DirectoryName -Force
    $tmp = $exe.DirectoryName
  }
  if (Test-Path $dir) { Remove-Item -Recurse -Force $dir }
  Move-Item $tmp $dir
  Say "  installed llama.cpp $TAG ($fl) in $dir" Green
}

function Set-PrivateNetwork {
  foreach ($p in @(Get-NetConnectionProfile | Where-Object NetworkCategory -eq 'Public')) {
    $a = Read-Host "  Your network '$($p.Name)' ($($p.InterfaceAlias)) is set to Public, where Windows blocks sharing. Make it Private (only do this for your own home Wi-Fi)? [Y/n]"
    if ($a -notmatch '^[nN]') { Set-NetConnectionProfile -InterfaceIndex $p.InterfaceIndex -NetworkCategory Private; Say "  '$($p.Name)' is now Private." Green }
    else { Say "  Left as Public: God's Eye cannot reach this PC on '$($p.Name)'." Yellow }
  }
}

function Set-Firewall($master, $flavours) {
  $remote = if ($master) { $master } else { 'LocalSubnet' }
  Get-NetFirewallRule -DisplayName "$RULE*" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
  # port rules, plus the same rules per program so Windows never asks (a "Cancel" there would add a block rule that wins)
  New-NetFirewallRule -DisplayName "$RULE (RPC, TCP $RPC_PORT)" -Direction Inbound -Action Allow -Protocol TCP -LocalPort $RPC_PORT -Profile Private, Domain -RemoteAddress $remote | Out-Null
  New-NetFirewallRule -DisplayName "$RULE (discovery, UDP $DISC_PORT)" -Direction Inbound -Action Allow -Protocol UDP -LocalPort $DISC_PORT -Profile Private, Domain -RemoteAddress $remote | Out-Null
  foreach ($fl in $flavours) {
    $exe = Join-Path $ROOT "llama\$TAG-$fl\ggml-rpc-server.exe"
    New-NetFirewallRule -DisplayName "$RULE (RPC server $fl)" -Direction Inbound -Action Allow -Program $exe -Protocol TCP -LocalPort $RPC_PORT -Profile Private, Domain -RemoteAddress $remote | Out-Null
  }
  $psexe = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
  New-NetFirewallRule -DisplayName "$RULE (discovery answer)" -Direction Inbound -Action Allow -Program $psexe -Protocol UDP -LocalPort $DISC_PORT -Profile Private, Domain -RemoteAddress $remote | Out-Null
  Say "  firewall: TCP $RPC_PORT and UDP $DISC_PORT open for $(if ($master) { "$master only" } else { 'PCs on your private network' })" Green
}

function Install-Worker {
  Say "Setting up the God's Eye GPU worker (llama.cpp $TAG) in $ROOT" Cyan
  New-Item -ItemType Directory -Force $ROOT | Out-Null
  $old = $null
  if (Test-Path $CFG) { $old = Get-Content $CFG -Raw | ConvertFrom-Json }
  Install-Flavour 'vulkan'
  $fl = @('vulkan')
  $cw = Get-CudaWanted   # needs the Vulkan build to see the GPUs
  if ($cw) { Install-Flavour $cw; $fl += $cw }
  $master = ''
  if ($old -and $old.master_ip) { $master = $old.master_ip }
  elseif (-not $old) {
    $a = Read-Host "  IP address of your God's Eye PC, to accept only it (e.g. 192.168.1.12). Press Enter to accept any PC on your private network"
    if ($a -match '^\s*(\d{1,3}(\.\d{1,3}){3})\s*$') { $master = $Matches[1] }
  }
  Set-PrivateNetwork
  Set-Firewall $master $fl
  $copy = Join-Path $ROOT 'GodsEye-Worker.bat'
  if ($GE_SELF -ne $copy) { Copy-Item -Force $GE_SELF $copy }
  $auto = $false
  if ($old) { $auto = [bool]$old.autostart }
  else { $auto = (Read-Host "  Start sharing automatically when you sign in to this PC? [y/N]") -match '^[yY]' }
  Unregister-ScheduledTask -TaskName $RULE -Confirm:$false -ErrorAction SilentlyContinue
  if ($auto) {
    $act = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument "/c `"$copy`""
    Register-ScheduledTask -TaskName $RULE -Trigger (New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME") -Action $act -Description "Shares this PC's GPUs with God's Eye" | Out-Null
    Say "  starts automatically when $env:USERNAME signs in" Green
  }
  [ordered]@{ tag = $TAG; flavours = $fl; master_ip = $master; autostart = $auto; installed = (Get-Date).ToString('s') } | ConvertTo-Json | Set-Content -Encoding UTF8 $CFG
  Say "Set-up done. The worker itself is in $copy" Green
}

function Uninstall-Worker {
  Say "Removing the God's Eye GPU worker" Cyan
  Get-NetFirewallRule -DisplayName "$RULE*" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
  Unregister-ScheduledTask -TaskName $RULE -Confirm:$false -ErrorAction SilentlyContinue
  if (Test-Path $ROOT) {
    $a = Read-Host "  Delete $ROOT (llama.cpp, downloads and the tensor cache)? [y/N]"
    if ($a -match '^[yY]') { Remove-Item -Recurse -Force $ROOT; Say "  deleted $ROOT" Green }
  }
  Say "Removed: firewall rules and automatic start." Green
}

function Test-NeedsInstall {
  if (-not (Test-Path $CFG)) { return $true }
  if ((Get-Content $CFG -Raw | ConvertFrom-Json).tag -ne $TAG) { return $true }
  if (-not (Test-Path (Join-Path $ROOT "llama\$TAG-vulkan\ggml-rpc-server.exe"))) { return $true }
  $cw = Get-CudaWanted   # e.g. an NVIDIA XG Mobile plugged in since the last run
  if ($cw -and -not (Test-Path (Join-Path $ROOT "llama\$TAG-$cw\ggml-rpc-server.exe"))) { return $true }
  if (-not (Get-NetFirewallRule -DisplayName "$RULE*" -ErrorAction SilentlyContinue)) { return $true }
  $false
}

function Get-Devices($fl) {
  # what llama.cpp itself sees: "Vulkan0: AMD Radeon RX 6850M XT (12272 MiB, 11900 MiB free)"; Vulkan also says which GPUs are integrated
  $exe = Join-Path $ROOT "llama\$TAG-$fl\llama-server.exe"
  $out = @(& cmd /c "`"$exe`" --list-devices 2>&1")
  $uma = @{}
  foreach ($l in $out) { if ("$l" -match '^ggml_vulkan:\s*(\d+)\s*=.*\|\s*uma:\s*(\d)') { $uma["Vulkan$($Matches[1])"] = ($Matches[2] -eq '1') } }
  $devs = @()
  foreach ($l in $out) {
    if ("$l" -match '^\s*((?:CUDA|Vulkan)\d+):\s*(.+?)\s*\((\d+) MiB,\s*(\d+) MiB free\)') {
      $devs += [pscustomobject]@{ id = $Matches[1]; name = $Matches[2]; total_mb = [int]$Matches[3]; free_mb = [int]$Matches[4]; integrated = [bool]$uma[$Matches[1]] }
    }
  }
  $devs
}

function Start-Worker {
  $cfg = Get-Content $CFG -Raw | ConvertFrom-Json
  if (Get-NetTCPConnection -LocalPort $RPC_PORT -State Listen -ErrorAction SilentlyContinue) {
    Say "Something already listens on port ${RPC_PORT}: the worker is probably running in another window." Yellow
    return
  }
  # every GPU of this PC (built-in graphics too; /dedicated leaves those out). CUDA when all of them are NVIDIA and installed.
  $share = @(Select-Shared @(Get-Devices 'vulkan'))
  $fl = 'vulkan'
  $cuda = Get-CudaWanted
  if ($cuda -and @($cfg.flavours) -contains $cuda) {
    $cu = @(Get-Devices $cuda | Where-Object { $_.total_mb -ge 1024 })
    if ($cu.Count -gt 0) { $fl = $cuda; $share = $cu }
  }
  if ($share.Count -eq 0) { throw "llama.cpp found no usable GPU on this PC." }
  $info = [ordered]@{
    godseye_worker = 1; name = $env:COMPUTERNAME; tag = $TAG; backend = $fl; rpc_port = $RPC_PORT; started = (Get-Date).ToString('s')
    devices = @($share | ForEach-Object { [ordered]@{ id = $_.id; name = $_.name; total_mb = $_.total_mb; free_mb = $_.free_mb; integrated = $_.integrated } })
  }
  $json = $info | ConvertTo-Json -Depth 4 -Compress
  # answers God's Eye's "who is there?" on UDP $DISC_PORT, for as long as this window is open
  $job = Start-Job -ArgumentList $DISC_PORT, $json, $PID -ScriptBlock {
    param($port, $json, $parent)
    $u = New-Object System.Net.Sockets.UdpClient($port)
    $u.Client.ReceiveTimeout = 1000
    $bytes = [Text.Encoding]::UTF8.GetBytes($json)
    while (Get-Process -Id $parent -ErrorAction SilentlyContinue) {
      try { $ep = New-Object System.Net.IPEndPoint([System.Net.IPAddress]::Any, 0); $d = $u.Receive([ref]$ep) } catch { continue }
      if ([Text.Encoding]::ASCII.GetString($d).StartsWith('GODSEYE-DISCOVER')) { [void]$u.Send($bytes, $bytes.Length, $ep) }
    }
    $u.Close()
  }
  Start-Sleep -Milliseconds 800
  if ($job.State -eq 'Failed') { throw "Could not listen on UDP $DISC_PORT (is another worker running?): $($job.ChildJobs[0].JobStateInfo.Reason.Message)" }
  $ips = @(Get-NetIPAddress -AddressFamily IPv4 -AddressState Preferred -ErrorAction SilentlyContinue | Where-Object { $_.IPAddress -notmatch '^(127|169\.254)\.' } | ForEach-Object { "$($_.IPAddress) ($($_.InterfaceAlias))" })
  Say ""
  Say "God's Eye GPU worker - $env:COMPUTERNAME - llama.cpp $TAG ($fl)" Cyan
  foreach ($d in $share) { Say ("  sharing {0}: {1}  {2:N1} GB ({3:N1} GB free)" -f $d.id, $d.name, ($d.total_mb / 1024), ($d.free_mb / 1024)) Green }
  Say "  address: $($ips -join ', ')   RPC port $RPC_PORT"
  Say "  Now press Connect in God's Eye (or run GodsEye-Connect.bat on the main PC)."
  Say "  Anyone allowed by the firewall on your private network can use these GPUs while this window is open. Close it to stop." Yellow
  Say ""
  $env:LLAMA_CACHE = Join-Path $ROOT 'cache'   # -c: tensors received once are kept here, so the next load of the same model is fast
  New-Item -ItemType Directory -Force $env:LLAMA_CACHE | Out-Null
  Set-Location $ROOT
  $rpc = Join-Path $ROOT "llama\$TAG-$fl\ggml-rpc-server.exe"
  try { & $rpc -H 0.0.0.0 -p $RPC_PORT -c -d (($share | ForEach-Object { $_.id }) -join ',') }
  finally { Stop-Job $job -ErrorAction SilentlyContinue; Remove-Job $job -Force -ErrorAction SilentlyContinue }
}

try {
  switch ($GE_MODE) {
    'install' { Install-Worker; exit 0 }
    'uninstall-admin' { Uninstall-Worker; exit 0 }
    'uninstall' { if (Test-Admin) { Uninstall-Worker } else { Invoke-Elevated 'uninstall-admin' }; exit 0 }
    default {
      if ($GE_MODE -eq 'reinstall' -and (Test-Path $CFG)) { Remove-Item $CFG }
      if (Test-NeedsInstall) {
        if (Test-Admin) { Install-Worker } else { Say "Setting up (a second window asks for administrator rights) ..." Cyan; Invoke-Elevated 'install' }
      }
      Start-Worker
      Read-Host "The worker has stopped. Press Enter to close" | Out-Null
    }
  }
} catch {
  Say "ERROR: $($_.Exception.Message)" Red
  if ($GE_MODE -in 'install', 'uninstall-admin') { Read-Host "Press Enter to close" | Out-Null }
  exit 1
}
