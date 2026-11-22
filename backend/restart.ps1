# Restart the God's Eye backend (only touches the process listening on 127.0.0.1:8700).
$c = Get-NetTCPConnection -LocalPort 8700 -State Listen -ErrorAction SilentlyContinue
if ($c) { Stop-Process -Id $c.OwningProcess -Force; Start-Sleep 1 }
Start-Process -FilePath "$PSScriptRoot\.venv\Scripts\python.exe" `
  -ArgumentList '-m','uvicorn','app.main:app','--host','127.0.0.1','--port','8700' `
  -WorkingDirectory $PSScriptRoot -WindowStyle Hidden `
  -RedirectStandardOutput "$PSScriptRoot\..\logs\backend.out.log" -RedirectStandardError "$PSScriptRoot\..\logs\backend.err.log"
for ($i = 0; $i -lt 30; $i++) { Start-Sleep 1; try { Invoke-RestMethod http://127.0.0.1:8700/api/capabilities | Out-Null; "backend up"; break } catch {} }
