# One-time admin step (asked for by the user on 24 Dec 2026: "God's Eye starts it"):
#  1. the user's account joins the local group "Hyper-V Administrators" (SID S-1-5-32-578), so God's Eye can start and stop the
#     NOCA VM without admin prompts (takes effect at the next sign-in)
#  2. the VM's network card keeps its MAC address for good (static), so God's Eye finds the VM's IP from it after every restart
#     (Hyper-V's Default Switch picks a new address range at every Windows start)
#  3. the VM starts now
param([string]$User)
$log = "D:\GodsEyeTools\noca\vm_on_demand.log"
$VMName = "noca-target"
"start $(Get-Date -Format s) user=$User" | Out-File -Encoding utf8 $log
try {
    $grp = Get-LocalGroup -SID "S-1-5-32-578"
    if (-not (Get-LocalGroupMember -Group $grp | Where-Object { $_.Name -ieq $User })) { Add-LocalGroupMember -Group $grp -Member $User }
    "group: $($grp.Name) members: $((Get-LocalGroupMember -Group $grp).Name -join ', ')" | Out-File -Append -Encoding utf8 $log
} catch { "group ERROR: $($_.Exception.Message)" | Out-File -Append -Encoding utf8 $log }
try {
    $nic = Get-VMNetworkAdapter -VMName $VMName
    if ($nic.DynamicMacAddressEnabled) {
        if ((Get-VM -Name $VMName).State -ne "Off") { Stop-VM -Name $VMName -Force }
        Set-VMNetworkAdapter -VMName $VMName -StaticMacAddress $nic.MacAddress
    }
    "mac: $((Get-VMNetworkAdapter -VMName $VMName).MacAddress) static=$(-not (Get-VMNetworkAdapter -VMName $VMName).DynamicMacAddressEnabled)" | Out-File -Append -Encoding utf8 $log
} catch { "mac ERROR: $($_.Exception.Message)" | Out-File -Append -Encoding utf8 $log }
try {
    if ((Get-VM -Name $VMName).State -ne "Running") { Start-VM -Name $VMName }
    "vm: $((Get-VM -Name $VMName).State)" | Out-File -Append -Encoding utf8 $log
} catch { "start ERROR: $($_.Exception.Message)" | Out-File -Append -Encoding utf8 $log }
"DONE" | Out-File -Append -Encoding utf8 $log
