# NOCA target, after the restart (Hyper-V on): an Ubuntu 24.04 desktop VM, run as administrator. NOCA reaches it over SSH (BYOVM).
# 4 cores, 6 GB fixed RAM, 64 GB disk on D:, the Default Switch (NAT; reachable from Windows and from WSL), the Ubuntu ISO attached.
$ErrorActionPreference = "Stop"
$name = "noca-target"
$dir = "D:\GodsEyeTools\noca\vm"
$iso = "D:\GodsEyeTools\noca\iso\ubuntu-24.04.5.1-desktop-amd64.iso"
$log = "D:\GodsEyeTools\noca\vm_create.log"
try {
    if (-not (Get-VM -Name $name -ErrorAction SilentlyContinue)) {
        New-Item -ItemType Directory -Force $dir | Out-Null
        New-VM -Name $name -Generation 2 -MemoryStartupBytes 6GB -NewVHDPath "$dir\$name.vhdx" -NewVHDSizeBytes 64GB -SwitchName "Default Switch" -Path $dir | Out-Null
        Set-VMProcessor -VMName $name -Count 4
        Set-VMMemory -VMName $name -DynamicMemoryEnabled $false
        Set-VMFirmware -VMName $name -SecureBootTemplate MicrosoftUEFICertificateAuthority
        Add-VMDvdDrive -VMName $name -Path $iso
        Set-VMFirmware -VMName $name -FirstBootDevice (Get-VMDvdDrive -VMName $name)
        Set-VM -Name $name -AutomaticCheckpointsEnabled $false -AutomaticStartAction Nothing -AutomaticStopAction ShutDown
    }
    Start-VM -Name $name
    Get-VM -Name $name | Format-List Name, State, ProcessorCount, MemoryStartup, Generation | Out-String | Out-File -Encoding utf8 $log
    Start-Process vmconnect.exe -ArgumentList "localhost", $name      # the VM's window, for the user to run the Ubuntu installer
} catch {
    "ERROR: $($_.Exception.Message)" | Out-File -Encoding utf8 $log
}
"DONE" | Out-File -Append -Encoding utf8 $log
