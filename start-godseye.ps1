# God's Eye launcher: starts the local backend (if needed) and opens the app in your default browser.
# Everything binds to 127.0.0.1 only. Ollama / ComfyUI / Blender are never restarted or killed.
param([switch]$NoBrowser, [switch]$StartComfy, [switch]$Remote)
# -Remote: also listen on the network (0.0.0.0). Other machines still need remote access turned on in God's Eye (token) and a
# Windows Firewall rule for port 8700; without -Remote everything stays on 127.0.0.1.
$bind = if ($Remote) { '0.0.0.0' } else { '127.0.0.1' }
$root = $PSScriptRoot
$py = Join-Path $root 'backend\.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { Write-Host "Backend venv missing. Run: uv venv backend\.venv; uv pip install --python backend\.venv\Scripts\python.exe -r backend\requirements.txt" -ForegroundColor Red; exit 1 }
if (-not (Test-Path (Join-Path $root 'frontend\dist\index.html'))) { Write-Host "Building the frontend..."; Push-Location (Join-Path $root 'frontend'); npm run build; Pop-Location }

$up = $false
try { Invoke-RestMethod http://127.0.0.1:8700/api/capabilities -TimeoutSec 2 | Out-Null; $up = $true } catch {}
if (-not $up) {
  Write-Host "Starting God's Eye backend on http://127.0.0.1:8700 ..."
  Start-Process -FilePath $py -ArgumentList '-m', 'uvicorn', 'app.main:app', '--host', $bind, '--port', '8700' `
    -WorkingDirectory (Join-Path $root 'backend') -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $root 'logs\backend.out.log') -RedirectStandardError (Join-Path $root 'logs\backend.err.log')
  for ($i = 0; $i -lt 40; $i++) { Start-Sleep -Milliseconds 500; try { Invoke-RestMethod http://127.0.0.1:8700/api/capabilities -TimeoutSec 2 | Out-Null; $up = $true; break } catch {} }
}
if (-not $up) { Write-Host "Backend did not start. See logs\backend.err.log" -ForegroundColor Red; exit 1 }
if ($StartComfy) { Invoke-RestMethod -Method Post http://127.0.0.1:8700/api/services/comfyui/start | Out-Null }
Write-Host "God's Eye is running at http://127.0.0.1:8700" -ForegroundColor Green
if (-not $NoBrowser) { Start-Process 'http://127.0.0.1:8700' }
