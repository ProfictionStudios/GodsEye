# NOCA target VM helper, run once as administrator (Hyper-V needs it; the VM window "vmconnect" is out of reach for Claude).
# Acts ONLY on the VM "noca-target". Every 4 s it saves the VM's screen to vmctl\screen.png and its state to vmctl\state.txt.
# It runs commands dropped as text files into vmctl\in\ (one command per file; the answer goes to vmctl\out\<same name>.txt):
#   type <text> | key <virtual-key code> | combo <vk>+<vk>[+<vk>] | click <x> <y> [right] | ctrlaltdel | start | turnoff |
#   iso <file name in noca\iso\*.iso> | boot disk|dvd | ip | quit      (click: x, y in screen.png's 1024x768 pixels)
# Nothing else is accepted: no shell commands, no other VM, no files outside D:\GodsEyeTools\noca\iso. Ends after 12 hours or "quit".
$ErrorActionPreference = "Stop"
$VM = "noca-target"
$Root = "D:\GodsEyeTools\noca\vmctl"
$IsoDir = "D:\GodsEyeTools\noca\iso"
New-Item -ItemType Directory -Force "$Root\in", "$Root\out" | Out-Null
Add-Type -AssemblyName System.Drawing
$ns = "root\virtualization\v2"
$log = "$Root\helper.log"
"started $(Get-Date -Format s)" | Out-File -Encoding utf8 $log

function Get-Cs { Get-CimInstance -Namespace $ns -ClassName Msvm_ComputerSystem -Filter "ElementName='$VM'" }

function Save-Screen {
    $cs = Get-Cs
    if (-not $cs -or $cs.EnabledState -ne 2) { return "vm not running" }
    $vssd = Get-CimAssociatedInstance -InputObject $cs -ResultClassName Msvm_VirtualSystemSettingData |
        Where-Object { $_.VirtualSystemType -eq "Microsoft:Hyper-V:System:Realized" }
    $svc = Get-CimInstance -Namespace $ns -ClassName Msvm_VirtualSystemManagementService
    $w = 1024; $h = 768
    $r = Invoke-CimMethod -InputObject $svc -MethodName GetVirtualSystemThumbnailImage -Arguments @{ TargetSystem = $vssd; WidthPixels = [uint16]$w; HeightPixels = [uint16]$h }
    if (-not $r.ImageData) { return "no image ($($r.ReturnValue))" }
    $bmp = New-Object System.Drawing.Bitmap($w, $h, [System.Drawing.Imaging.PixelFormat]::Format16bppRgb565)
    $rect = New-Object System.Drawing.Rectangle(0, 0, $w, $h)
    $bd = $bmp.LockBits($rect, [System.Drawing.Imaging.ImageLockMode]::WriteOnly, $bmp.PixelFormat)
    [System.Runtime.InteropServices.Marshal]::Copy([byte[]]$r.ImageData, 0, $bd.Scan0, [Math]::Min($r.ImageData.Length, $bd.Stride * $h))
    $bmp.UnlockBits($bd)
    $tmp = "$Root\screen.tmp.png"
    $bmp.Save($tmp, [System.Drawing.Imaging.ImageFormat]::Png); $bmp.Dispose()
    Move-Item -Force $tmp "$Root\screen.png"
    return "ok"
}

function Get-Keyboard { Get-CimAssociatedInstance -InputObject (Get-Cs) -ResultClassName Msvm_Keyboard }
function Get-Mouse { Get-CimAssociatedInstance -InputObject (Get-Cs) -ResultClassName Msvm_SyntheticMouse }
function Get-Res {
    $vh = Get-CimAssociatedInstance -InputObject (Get-Cs) -ResultClassName Msvm_VideoHead | Select-Object -First 1
    if ($vh -and $vh.CurrentHorizontalResolution) { return @([int]$vh.CurrentHorizontalResolution, [int]$vh.CurrentVerticalResolution) }
    return @(1024, 768)
}

function Invoke-Cmd([string]$line) {
    $line = $line.Trim()
    $sp = $line.IndexOf(" ")
    $cmd = if ($sp -lt 0) { $line } else { $line.Substring(0, $sp) }
    $arg = if ($sp -lt 0) { "" } else { $line.Substring($sp + 1) }
    switch ($cmd) {
        "type" { $r = Invoke-CimMethod -InputObject (Get-Keyboard) -MethodName TypeText -Arguments @{ asciiText = $arg }; return "typed ($($r.ReturnValue))" }
        "key" { $r = Invoke-CimMethod -InputObject (Get-Keyboard) -MethodName TypeKey -Arguments @{ keyCode = [int]$arg }; return "key $arg ($($r.ReturnValue))" }
        "combo" {
            $codes = $arg.Split("+") | ForEach-Object { [int]$_ }
            $kb = Get-Keyboard
            foreach ($k in $codes) { $null = Invoke-CimMethod -InputObject $kb -MethodName PressKey -Arguments @{ keyCode = $k } }
            [array]::Reverse($codes)
            foreach ($k in $codes) { $null = Invoke-CimMethod -InputObject $kb -MethodName ReleaseKey -Arguments @{ keyCode = $k } }
            return "combo $arg"
        }
        "click" {
            $p = $arg.Split(" ")
            $res = Get-Res
            $x = [int]([double]$p[0] * $res[0] / 1024); $y = [int]([double]$p[1] * $res[1] / 768)
            $m = Get-Mouse
            $r1 = Invoke-CimMethod -InputObject $m -MethodName SetAbsolutePosition -Arguments @{ horizontalPosition = $x; verticalPosition = $y }
            Start-Sleep -Milliseconds 150
            $btn = if ($p.Count -gt 2 -and $p[2] -eq "right") { 2 } else { 1 }
            $r2 = Invoke-CimMethod -InputObject $m -MethodName ClickButton -Arguments @{ buttonIndex = $btn }
            return "click $x,$y on $($res[0])x$($res[1]) ($($r1.ReturnValue)/$($r2.ReturnValue))"
        }
        "ctrlaltdel" { $r = Invoke-CimMethod -InputObject (Get-Keyboard) -MethodName TypeCtrlAltDel; return "ctrl-alt-del ($($r.ReturnValue))" }
        "start" { Start-VM -Name $VM; return "started" }
        "turnoff" { Stop-VM -Name $VM -TurnOff -Force; return "turned off" }
        "iso" {
            $f = [IO.Path]::GetFileName($arg)
            if ($f -notlike "*.iso" -or -not (Test-Path (Join-Path $IsoDir $f))) { return "refused: not an ISO in $IsoDir" }
            Set-VMDvdDrive -VMName $VM -Path (Join-Path $IsoDir $f); return "dvd = $f"
        }
        "boot" {
            if ($arg -eq "disk") { Set-VMFirmware -VMName $VM -FirstBootDevice (Get-VMHardDiskDrive -VMName $VM) }
            elseif ($arg -eq "dvd") { Set-VMFirmware -VMName $VM -FirstBootDevice (Get-VMDvdDrive -VMName $VM) }
            else { return "refused: boot disk|dvd" }
            return ((Get-VMFirmware -VMName $VM).BootOrder | ForEach-Object { "$($_.BootType) $([IO.Path]::GetFileName($_.Device.Path))" }) -join "; "
        }
        "ip" { return ((Get-VMNetworkAdapter -VMName $VM).IPAddresses -join " ") }
        "quit" { return "quit" }
        default { return "refused: unknown command '$cmd'" }
    }
}

$deadline = (Get-Date).AddHours(12)
while ((Get-Date) -lt $deadline) {
    try {
        $vmObj = Get-VM -Name $VM          # (PowerShell names ignore case: $vm would overwrite $VM)
        "$($vmObj.State) $(Get-Date -Format s) ip=$((Get-VMNetworkAdapter -VMName $VM).IPAddresses -join ',')" | Out-File -Encoding utf8 "$Root\state.txt"
        $null = Save-Screen
    } catch { "screen/state error: $($_.Exception.Message)" | Out-File -Append -Encoding utf8 $log }
    foreach ($f in Get-ChildItem "$Root\in" -Filter *.cmd -ErrorAction SilentlyContinue | Sort-Object Name) {
        $res = try { Invoke-Cmd (Get-Content -Raw $f.FullName) } catch { "error: $($_.Exception.Message)" }
        $res | Out-File -Encoding utf8 (Join-Path "$Root\out" ($f.BaseName + ".txt"))
        "$(Get-Date -Format s) $($f.Name): $res" | Out-File -Append -Encoding utf8 $log
        Remove-Item $f.FullName -Force
        if ($res -eq "quit") { exit 0 }
    }
    Start-Sleep -Seconds 4
}
