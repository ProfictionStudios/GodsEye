# Builds GodsEye.exe (desktop app launcher) and GodsEye-Setup.exe (installer / checker) into packaging\dist.
# Needs uv (https://docs.astral.sh/uv/). Uses its own build environment in packaging\.buildenv (PyInstaller + pywebview); nothing is
# installed into the backend's environment.
#   powershell -ExecutionPolicy Bypass -File packaging\build.ps1
$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$root = Split-Path $here -Parent
$uv = (Get-Command uv -ErrorAction SilentlyContinue).Source
if (-not $uv) { $uv = Join-Path $env:USERPROFILE '.local\bin\uv.exe' }
if (-not (Test-Path $uv)) { throw "uv is needed: https://docs.astral.sh/uv/" }
$envDir = Join-Path $here '.buildenv'
$py = Join-Path $envDir 'Scripts\python.exe'
if (-not (Test-Path $py)) { & $uv venv $envDir --python 3.13; if ($LASTEXITCODE) { throw "uv venv failed" } }
& $uv pip install --python $py pyinstaller pywebview
if ($LASTEXITCODE) { throw "installing PyInstaller / pywebview failed" }
$icon = Join-Path $root 'assets\godseye.ico'
$dist = Join-Path $here 'dist'
$work = Join-Path $here 'build'
Push-Location $here
try {
  & $py -m PyInstaller --noconfirm --clean --onefile --windowed --name GodsEye --icon $icon --distpath $dist --workpath $work --specpath $work `
    --collect-all webview (Join-Path $here 'godseye_launcher.py')
  if ($LASTEXITCODE) { throw "building GodsEye.exe failed" }
  & $py -m PyInstaller --noconfirm --clean --onefile --windowed --name GodsEye-Setup --icon $icon --distpath $dist --workpath $work --specpath $work `
    --add-data "$(Join-Path $dist 'GodsEye.exe');." --add-data "$icon;." (Join-Path $here 'godseye_setup.py')
  if ($LASTEXITCODE) { throw "building GodsEye-Setup.exe failed" }
} finally { Pop-Location }
Get-ChildItem $dist -Filter *.exe | ForEach-Object { "{0}  {1:N1} MB" -f $_.Name, ($_.Length / 1MB) }
