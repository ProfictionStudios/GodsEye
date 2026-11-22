' Starts God's Eye with no window at all (used at login).
Set sh = CreateObject("WScript.Shell")
sh.Run "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File ""E:\AI\GodsEye\start-godseye.ps1"" -NoBrowser", 0, False
