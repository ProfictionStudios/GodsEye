' Starts God's Eye with no console window, then opens it in the browser (desktop shortcut).
Set sh = CreateObject("WScript.Shell")
sh.Run "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File ""E:\AI\GodsEye\start-godseye.ps1""", 0, False
