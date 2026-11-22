' Starts God's Eye's supervisor with no window (used at login since 22 Nov 2026). The supervisor starts the backend and restarts it if it
' stops answering. -Remote: the backend listens on the network too; other machines still need the access token (Settings / remote access).
' The previous login launcher, GodsEye-hidden.vbs, is unchanged and can be used instead.
Set sh = CreateObject("WScript.Shell")
sh.Run "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File ""E:\AI\GodsEye\backend\supervise.ps1"" -Remote", 0, False