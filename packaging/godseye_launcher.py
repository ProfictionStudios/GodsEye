"""GodsEye.exe: opens God's Eye as a desktop app.

- Starts the local backend if it is not answering (hidden, logs in <install>\\logs), with a small "starting" window while it comes up.
- Opens the app in its own window (Microsoft Edge WebView2, through pywebview). If WebView2 is not available: an Edge / Chrome app window,
  else the default browser. The web address http://127.0.0.1:8700 keeps working in any browser at the same time.
- Closing the window leaves the backend running (long jobs continue); "GodsEye.exe --stop" stops it.

Finds the installation: the folder this exe is in (or its parent) when it holds backend\\app\\main.py, else %LOCALAPPDATA%\\GodsEye\\install.json
(written by GodsEye-Setup.exe).

  GodsEye.exe            app window          GodsEye.exe --web     in the default browser
  GodsEye.exe --remote   backend also listens on the network (remote access still needs its token)
  GodsEye.exe --no-window   only start the backend        GodsEye.exe --stop   stop the backend
"""
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

URL = "http://127.0.0.1:8700"
LOCAL = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "GodsEye"
NO_WINDOW, DETACHED, NEW_GROUP = 0x08000000, 0x00000008, 0x00000200


def find_root() -> Path | None:
    here = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
    for c in (here, here.parent):
        if (c / "backend" / "app" / "main.py").is_file():
            return c
    try:
        r = Path(json.loads((LOCAL / "install.json").read_text(encoding="utf-8"))["root"])
        if (r / "backend" / "app" / "main.py").is_file():
            return r
    except (OSError, ValueError, KeyError):
        pass
    return None


def backend_up(timeout: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen(URL + "/api/core/install-info", timeout=timeout) as r:
            return r.status == 200
    except Exception:  # noqa
        try:   # an older backend without install-info
            with urllib.request.urlopen(URL + "/api/capabilities", timeout=timeout) as r:
                return r.status == 200
        except Exception:  # noqa
            return False


def start_backend(root: Path, remote: bool = False):
    py = root / "backend" / ".venv" / "Scripts" / "python.exe"
    if not py.is_file():
        raise RuntimeError(f"God's Eye's Python environment is missing ({py}). Run GodsEye-Setup.exe to repair the installation.")
    logs = root / "logs"
    logs.mkdir(exist_ok=True)
    out = open(logs / "backend.out.log", "ab")
    err = open(logs / "backend.err.log", "ab")
    subprocess.Popen([str(py), "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0" if remote else "127.0.0.1", "--port", "8700"],
                     cwd=str(root / "backend"), stdout=out, stderr=err, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW | DETACHED | NEW_GROUP)


def stop_backend() -> str:
    """Stops the process listening on port 8700, only if it is God's Eye's own uvicorn."""
    ps = ("$c = Get-NetTCPConnection -LocalPort 8700 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1; "
          "if (-not $c) { 'not running'; exit } "
          "$cmd = (Get-CimInstance Win32_Process -Filter \"ProcessId=$($c.OwningProcess)\").CommandLine; "
          "if ($cmd -match 'app\\.main:app') { Stop-Process -Id $c.OwningProcess -Force; 'stopped' } else { 'port 8700 belongs to another program' }")
    r = subprocess.run(["powershell.exe", "-NoProfile", "-Command", ps], capture_output=True, text=True, creationflags=NO_WINDOW)
    return (r.stdout or r.stderr).strip()


def log_tail(root: Path | None, n: int = 12) -> str:
    try:
        return "\n".join((root / "logs" / "backend.err.log").read_text(encoding="utf-8", errors="replace").splitlines()[-n:])
    except Exception:  # noqa
        return ""


def splash_until_ready(root: Path | None, remote: bool) -> str | None:
    """Shows a small window while the backend starts. Returns an error text, or None when God's Eye answers."""
    if backend_up(1.0):
        return None
    import tkinter as tk
    from tkinter import ttk
    state = {"err": None, "done": False, "msg": "Starting God's Eye…"}

    def work():
        try:
            if not backend_up():
                if root is None:
                    raise RuntimeError("God's Eye is not installed on this PC (no installation found). Run GodsEye-Setup.exe.")
                start_backend(root, remote)
                t0 = time.time()
                while time.time() - t0 < 120:
                    if backend_up():
                        break
                    state["msg"] = f"Starting the backend… {int(time.time() - t0)} s"
                    time.sleep(0.7)
                else:
                    raise RuntimeError("The backend did not answer within 2 minutes.\n\n" + log_tail(root))
        except Exception as e:  # noqa
            state["err"] = str(e)
        state["done"] = True

    win = tk.Tk()
    win.title("God's Eye")
    win.overrideredirect(True)
    w, h = 360, 120
    win.geometry(f"{w}x{h}+{(win.winfo_screenwidth() - w) // 2}+{(win.winfo_screenheight() - h) // 2}")
    win.configure(bg="#1b1a17")
    tk.Label(win, text="God's Eye", fg="#e8b04a", bg="#1b1a17", font=("Segoe UI Semibold", 16)).pack(pady=(18, 2))
    lab = tk.Label(win, text=state["msg"], fg="#cfc8bb", bg="#1b1a17", font=("Segoe UI", 10))
    lab.pack()
    bar = ttk.Progressbar(win, mode="indeterminate", length=280)
    bar.pack(pady=10)
    bar.start(12)
    threading.Thread(target=work, daemon=True).start()

    def poll():
        lab.config(text=state["msg"])
        if state["done"]:
            win.destroy()
        else:
            win.after(200, poll)
    poll()
    win.mainloop()
    return state["err"]


def browser_app_window() -> bool:
    """An Edge (or Chrome) app window with its own profile: no tabs or address bar."""
    cands = [Path(os.environ.get(v, "")) / "Microsoft" / "Edge" / "Application" / "msedge.exe" for v in ("ProgramFiles(x86)", "ProgramFiles")]
    cands += [Path(os.environ.get(v, "")) / "Google" / "Chrome" / "Application" / "chrome.exe" for v in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")]
    exe = next((str(c) for c in cands if c.is_file()), None) or shutil.which("msedge")
    if not exe:
        return False
    subprocess.Popen([exe, f"--app={URL}", f"--user-data-dir={LOCAL / 'appwindow'}", "--window-size=1500,950", "--no-first-run"],
                     creationflags=DETACHED)
    return True


def app_window():
    try:
        import webview
        try:
            webview.settings["ALLOW_DOWNLOADS"] = True
            webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
        except Exception:  # noqa  older pywebview
            pass
        webview.create_window("God's Eye", URL, width=1500, height=950, min_size=(900, 600), text_select=True)
        LOCAL.mkdir(parents=True, exist_ok=True)
        webview.start(gui="edgechromium", private_mode=False, storage_path=str(LOCAL / "webview"))
        return
    except Exception:  # noqa  no WebView2 runtime / pywebview problem
        pass
    if not browser_app_window():
        webbrowser.open(URL)


def message(title: str, text: str, error: bool = False):
    import tkinter as tk
    from tkinter import messagebox
    r = tk.Tk()
    r.withdraw()
    (messagebox.showerror if error else messagebox.showinfo)(title, text)
    r.destroy()


def main(argv: list[str]):
    if "--stop" in argv:
        message("God's Eye", f"God's Eye backend: {stop_backend()}")
        return
    root = find_root()
    err = splash_until_ready(root, "--remote" in argv)
    if err:
        message("God's Eye could not start", err, error=True)
        return
    if "--no-window" in argv:
        return
    if "--web" in argv:
        webbrowser.open(URL)
        return
    app_window()


if __name__ == "__main__":
    main(sys.argv[1:])
