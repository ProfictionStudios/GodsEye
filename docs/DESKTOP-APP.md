# Desktop app (GodsEye.exe) and setup (GodsEye-Setup.exe)

God's Eye is a local web app: a FastAPI backend on `127.0.0.1:8700` that serves the interface. The two EXEs make it behave like a desktop program. The browser keeps working too: the desktop window and any browser tab are the same app talking to the same backend.

## GodsEye.exe

Source: `packaging/godseye_launcher.py`.

**Finding the installation.** It looks in its own folder (or that folder's parent) for `backend\app\main.py`. If that isn't there, it reads `%LOCALAPPDATA%\GodsEye\install.json`, which the setup writes.

**Starting.** If the backend doesn't answer, the EXE starts it with no console window:

```powershell
backend\.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8700
```

Logs go to `logs\backend.out.log` and `logs\backend.err.log`. A small "Starting God's Eye…" window shows until the backend answers, up to 2 minutes. If it fails, the last lines of the error log are shown.

**The window.** The app opens in its own window through pywebview and Microsoft Edge WebView2, which Windows 11 includes:

- the window is titled "God's Eye" and uses the God's Eye icon;
- downloads (exports) are allowed;
- external links open in the browser;
- browser data (theme, layout) is kept in `%LOCALAPPDATA%\GodsEye\webview`.

If WebView2 isn't available, it falls back to an Edge or Chrome app window, then to the default browser.

**Closing the window leaves the backend running.** Long jobs, such as 3D generation, mocap baking or agents, keep going.

| Command | Does |
|---|---|
| `GodsEye.exe` | app window (starts the backend if needed) |
| `GodsEye.exe --web` | opens http://127.0.0.1:8700 in the default browser |
| `GodsEye.exe --remote` | starts the backend listening on the network too (remote access still needs its token and a firewall rule) |
| `GodsEye.exe --no-window` | only starts the backend |
| `GodsEye.exe --stop` | stops the backend, only if port 8700 belongs to God's Eye's own uvicorn |

## GodsEye-Setup.exe

Source: `packaging/godseye_setup.py`. It is a tkinter window, and `GodsEye.exe` is bundled inside it.

### 1. Check (changes nothing)

**God's Eye core:**

| Item | How it is checked |
|---|---|
| Git | found on PATH or in Program Files |
| Node.js | version 20 or newer |
| uv | found on PATH, in `~/.local/bin`, or in `%LOCALAPPDATA%\GodsEye\tools` |
| Python 3.13 | `uv python find 3.13` |
| The code | `backend\app\main.py` in the install folder, plus the git version |
| Backend packages | `uv pip install --dry-run -r backend\requirements.txt` lists nothing to install |
| Web interface | `frontend\dist\index.html` exists |
| Backend | `GET /api/core/install-info` answers |

**Everything else** comes from the backend's own catalogue (`GET /api/core/deps`, the same list as Settings > Dependencies):

- the tools;
- the Ollama models;
- the ComfyUI model packs;
- the Mesh2Motion build, the MediaPipe models, OpenCV and MoMask.

Every row shows ✓ found (with path and version) or ✗ missing (with its download size). Missing items are ticked for installation, except the optional cloud coding CLIs.

### 2. Install

Only the ticked items are installed, after one confirmation that lists them and the total size:

| Item | Installed with |
|---|---|
| Git, Node.js | winget |
| uv | GitHub release zip |
| Python | `uv python install 3.13` |
| The code | `git clone` from GitHub |
| Backend packages | `uv venv` + `uv pip install` |
| Web interface | `npm ci` + `npm run build` |
| Backend | started directly |
| Everything else | `POST /api/core/deps/install` with `confirm: true`, the same jobs as the Settings buttons, with their progress shown |

If a core item fails, the steps after it stop, because they need it.

### 3. Finish

- Copies `GodsEye.exe` and the setup into the install folder.
- Writes `%LOCALAPPDATA%\GodsEye\install.json`.
- Creates a Desktop shortcut "God's Eye".
- Creates a Start-menu folder "God's Eye": the app, the app in the browser, Stop God's Eye, and the setup.
- Optionally starts God's Eye at sign-in (`GodsEye.exe --no-window`). If a sign-in entry already exists (on the original PC it runs the supervisor), it is kept.

### Without a window

```powershell
GodsEye-Setup.exe --report out.json [--finish] [--root <folder>]
```

This runs the same check and writes the result to JSON. `--finish` also runs step 3, but only when nothing required is missing. It never downloads.

## Building

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build.ps1
```

The script makes `packaging\.buildenv` with uv (Python 3.13, PyInstaller and pywebview; nothing goes into the backend's environment). It then builds:

| File | Size |
|---|---|
| `packaging\dist\GodsEye.exe` | about 16 MB |
| `packaging\dist\GodsEye-Setup.exe` | about 27 MB, with `GodsEye.exe` inside |

The EXEs and the build folders are not in git.

## Verified on the original PC (22 Nov 2026)

- **Setup check:** 35 of 36 components found, each with its path and version. The only one missing is Gemini CLI (optional, not ticked). Finish copied both EXEs and created the Desktop and Start-menu shortcuts; the existing sign-in supervisor entry was kept.
- **GodsEye.exe with the backend already running:** the "God's Eye" window opened in 2 s with the full app.
- **Closing the window:** the backend kept running.
- **`--web`:** opened the default browser (Chrome).

Not yet tested, because a 3D generation job was running at the time:

- starting the backend from a stopped state;
- `--stop`.
