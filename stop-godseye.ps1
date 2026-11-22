# Stops ONLY the God's Eye backend (the process listening on 127.0.0.1:8700). Ollama, ComfyUI and Blender are untouched.
$c = Get-NetTCPConnection -LocalPort 8700 -State Listen -ErrorAction SilentlyContinue
if ($c) { Stop-Process -Id $c.OwningProcess -Force; Write-Host "God's Eye backend stopped." } else { Write-Host "God's Eye backend was not running." }
