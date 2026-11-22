# God's Eye regression checks: backend unit tests (pytest) and a full frontend type-check + production build.
# -E2E also runs the end-to-end regression against the running app (real Demon / Davency / 3D Engine / Blender / Unity; changes nothing
# permanently). -UnityProject <folder> adds an install + removal in that project: give it a THROWAWAY Unity project, not one of yours.
# Usage: powershell -ExecutionPolicy Bypass -File run-tests.ps1 [-E2E] [-Model m5test_single] [-UnityProject <folder>] [-NoBlender]
param([switch]$E2E, [string]$Model = "m5test_single", [string]$UnityProject = "", [switch]$NoBlender)
$ErrorActionPreference = 'Continue'
$root = $PSScriptRoot
$py = Join-Path $root 'backend\.venv\Scripts\python.exe'
Write-Host "== backend: pytest" -ForegroundColor Cyan
& $py -m pytest -q (Join-Path $root 'backend\tests')
$back = $LASTEXITCODE
Write-Host "== frontend: tsc + vite build" -ForegroundColor Cyan
Push-Location (Join-Path $root 'frontend'); npm run build; $front = $LASTEXITCODE; Pop-Location
$endToEnd = 0
if ($E2E) {
  Write-Host "== end to end (running app)" -ForegroundColor Cyan
  $a = @((Join-Path $root 'backend\e2e\regression.py'), '--model', $Model)
  if ($UnityProject) { $a += @('--unity-project', $UnityProject) }
  if ($NoBlender) { $a += '--no-blender' }
  & $py @a
  $endToEnd = $LASTEXITCODE
}
if ($back -eq 0 -and $front -eq 0 -and $endToEnd -eq 0) { Write-Host "ALL CHECKS PASSED" -ForegroundColor Green; exit 0 }
Write-Host "FAILED: backend=$back frontend=$front e2e=$endToEnd" -ForegroundColor Red; exit 1
