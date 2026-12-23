# After the Ubuntu install the VM must start from its own disk, not the installer ISO (run as administrator).
$log = "D:\GodsEyeTools\noca\vm_boot.log"
try {
    $disk = Get-VMHardDiskDrive -VMName "noca-target"
    Set-VMFirmware -VMName "noca-target" -FirstBootDevice $disk
    (Get-VMFirmware -VMName "noca-target").BootOrder | ForEach-Object { "$($_.BootType) $($_.Device.Path)" } | Out-File -Encoding utf8 $log
} catch {
    "ERROR: $($_.Exception.Message)" | Out-File -Encoding utf8 $log
}
"DONE" | Out-File -Append -Encoding utf8 $log
