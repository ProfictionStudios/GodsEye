"""GodsEye-Setup.exe: installs or checks God's Eye on this PC.

1. Check (changes nothing): every requirement is looked for and shown as found (with where / which version) or missing (with its size).
   Core: Git, Node.js, uv, Python 3.13, the God's Eye code, the backend's packages, the web interface build, the backend itself.
   Then everything in God's Eye's Dependencies catalogue (the same list as Settings > Dependencies): Ollama and its models, ComfyUI and its
   model packs, Blender, FreeCAD, Unity Hub, Mesh2Motion, MediaPipe, OpenCV, MoMask, developer tools, the optional cloud coding CLIs.
2. Install: only what is missing and ticked (missing items are ticked, except the optional cloud CLIs). Official sources only: winget
   packages, GitHub releases, `ollama pull`, the Hugging Face files ComfyUI's workflows name, FreeCAD's release with its SHA-256.
3. Finish: GodsEye.exe (and this setup) copied into the install folder, Desktop and Start-menu shortcuts, optional start at sign-in,
   %LOCALAPPDATA%\\GodsEye\\install.json.
"""
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

REPO = "https://github.com/ProfictionStudios/GodsEye.git"
UV_ZIP = "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip"
URL = "http://127.0.0.1:8700"
LOCAL = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "GodsEye"
TOOLS = LOCAL / "tools"
NO_WINDOW, DETACHED, NEW_GROUP = 0x08000000, 0x00000008, 0x00000200
HERE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
SELF = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve()
PF = [Path(os.environ.get(v, "")) for v in ("ProgramFiles", "ProgramFiles(x86)")]


# ------------------------------------------------------------------ helpers
def which(*names, extra=()):
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    for p in extra:
        if Path(p).is_file():
            return str(p)
    return None


def git_exe():
    return which("git", extra=[d / "Git" / "cmd" / "git.exe" for d in PF])


def npm_exe():
    return which("npm.cmd", "npm", extra=[d / "nodejs" / "npm.cmd" for d in PF])


def node_exe():
    return which("node", extra=[d / "nodejs" / "node.exe" for d in PF])


def uv_exe():
    return which("uv", extra=[Path.home() / ".local" / "bin" / "uv.exe", TOOLS / "uv.exe"])


def out(cmd, cwd=None, timeout=60):
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, creationflags=NO_WINDOW, errors="replace")
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except Exception as e:  # noqa
        return -1, str(e)


def api(path, body=None, timeout=10):
    req = urllib.request.Request(URL + path, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"}, method="POST" if body is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def backend_info():
    try:
        return api("/api/core/install-info", timeout=3)
    except Exception:  # noqa
        return None


def size_gb(s) -> float:
    """'about 1.5 GB', '399 MB download, 2.3 GB unpacked', 16.5 -> GB (the first number)."""
    if isinstance(s, (int, float)):
        return float(s)
    m = re.search(r"([\d.]+)\s*(GB|MB|KB)", str(s or ""), re.I)
    if not m:
        return 0.0
    v = float(m.group(1))
    return v if m.group(2).upper() == "GB" else v / 1024 if m.group(2).upper() == "MB" else v / 1024 / 1024


# ------------------------------------------------------------------ items
class Item:
    def __init__(self, iid, group, name, why="", size="", optional=False, check=None, install=None):
        self.id, self.group, self.name, self.why, self.size, self.optional = iid, group, name, why, size, optional
        self.key = f"{group}|{iid}"   # unique row id (the core and the Dependencies catalogue both have git, python...)
        self._check, self._install = check, install
        self.ok, self.detail, self.selected, self.state = None, "", False, "not checked"

    def check(self, ctx):
        try:
            self.ok, self.detail = self._check(ctx)
        except Exception as e:  # noqa
            self.ok, self.detail = False, f"check failed: {e}"
        self.state = "found" if self.ok else "missing"
        self.selected = not self.ok and not self.optional
        return self.ok


class Ctx:
    def __init__(self, ui):
        self.ui = ui
        self.root = Path(ui.root_var.get())

    def log(self, s):
        self.ui.q.put(("log", s))

    def progress(self, item, text):
        self.ui.q.put(("item", item.key, text))

    def run(self, cmd, cwd=None, item=None):
        self.log("> " + " ".join(str(c) for c in cmd))
        p = subprocess.Popen([str(c) for c in cmd], cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             creationflags=NO_WINDOW, text=True, errors="replace", bufsize=1)
        for line in p.stdout:
            line = re.sub(r"[▀-▟█░-▓]{2,}", "", line.rstrip())
            if line.strip():
                self.log("  " + line[:300])
                m = re.search(r"(\d{1,3})\s?%", line)
                if item and m:
                    self.progress(item, f"installing {m.group(1)}%")
        return p.wait()

    def winget(self, pkg, item):
        w = which("winget")
        if not w:
            raise RuntimeError("winget is not available: install 'App Installer' from the Microsoft Store, or install this from its website")
        rc = self.run([w, "install", "--id", pkg, "-e", "--accept-package-agreements", "--accept-source-agreements", "--disable-interactivity"],
                      item=item)
        if rc not in (0, -1978335189):
            raise RuntimeError(f"winget exited with {rc}")


def core_items():
    def c_git(ctx):
        g = git_exe()
        return (True, f"{out([g, '--version'])[1].strip()} · {g}") if g else (False, "Git for Windows (winget Git.Git)")

    def c_node(ctx):
        n = node_exe()
        if not n:
            return False, "Node.js LTS (winget OpenJS.NodeJS.LTS)"
        v = out([n, "--version"])[1].strip()
        major = int(re.sub(r"[^\d.]", "", v).split(".")[0] or 0)
        return (major >= 20, f"Node.js {v} · {n}" + ("" if major >= 20 else " (too old: 20 or newer is needed)"))

    def c_uv(ctx):
        u = uv_exe()
        return (True, f"{out([u, '--version'])[1].strip()} · {u}") if u else (False, "uv, the Python manager (github.com/astral-sh/uv)")

    def c_py(ctx):
        u = uv_exe()
        if not u:
            return False, "needs uv first"
        rc, o = out([u, "python", "find", "3.13"])
        return (rc == 0, f"Python 3.13 · {o.strip().splitlines()[-1]}" if rc == 0 else "Python 3.13 (installed by uv)")

    def c_code(ctx):
        r = ctx.root
        if not (r / "backend" / "app" / "main.py").is_file():
            return False, f"will be downloaded from {REPO} into {r}"
        g = git_exe()
        ver = out([g, "-C", str(r), "rev-parse", "--short", "HEAD"])[1].strip() if g and (r / ".git").exists() else ""
        return True, f"{r}" + (f" · version {ver}" if ver else "")

    def c_env(ctx):
        py = ctx.root / "backend" / ".venv" / "Scripts" / "python.exe"
        if not py.is_file():
            return False, "backend\\.venv will be created and its packages installed"
        u = uv_exe()
        if not u:
            return False, "needs uv to check the packages"
        rc, o = out([u, "pip", "install", "--dry-run", "--python", str(py), "-r", str(ctx.root / "backend" / "requirements.txt")], timeout=180)
        if rc != 0:
            return False, "package check failed: " + o.strip().splitlines()[-1][:120] if o.strip() else "package check failed"
        todo = [l.strip()[2:] for l in o.splitlines() if l.strip().startswith("+ ")]
        return (not todo, f"all packages present · {py}" if not todo else f"{len(todo)} packages to install: {', '.join(todo[:6])}")

    def c_web(ctx):
        f = ctx.root / "frontend" / "dist" / "index.html"
        return (True, f"built · {f.parent}") if f.is_file() else (False, "the web interface will be built (npm)")

    def c_backend(ctx):
        i = backend_info()
        if i:
            same = Path(i["root"]).resolve() == ctx.root.resolve()
            return True, f"running at {URL} · data in {i['data_root']}" + ("" if same else f" (from {i['root']}, not the folder above)")
        return False, "will be started"

    def i_git(ctx, it):
        ctx.winget("Git.Git", it)

    def i_node(ctx, it):
        ctx.winget("OpenJS.NodeJS.LTS", it)

    def i_uv(ctx, it):
        TOOLS.mkdir(parents=True, exist_ok=True)
        z = TOOLS / "uv.zip"
        ctx.log(f"downloading {UV_ZIP}")
        urllib.request.urlretrieve(UV_ZIP, z)
        with zipfile.ZipFile(z) as f:
            for n in f.namelist():
                if n.endswith((".exe",)):
                    (TOOLS / Path(n).name).write_bytes(f.read(n))
        z.unlink()

    def i_py(ctx, it):
        if ctx.run([uv_exe(), "python", "install", "3.13"], item=it):
            raise RuntimeError("uv could not install Python 3.13")

    def i_code(ctx, it):
        r = ctx.root
        if r.exists() and any(r.iterdir()):
            raise RuntimeError(f"{r} is not empty and has no God's Eye in it: choose an empty folder")
        r.parent.mkdir(parents=True, exist_ok=True)
        if ctx.run([git_exe(), "clone", "--depth", "1", REPO, str(r)], item=it):
            raise RuntimeError("git clone failed")

    def i_env(ctx, it):
        u, b = uv_exe(), ctx.root / "backend"
        py = b / ".venv" / "Scripts" / "python.exe"
        if not py.is_file() and ctx.run([u, "venv", "--python", "3.13", str(b / ".venv")], item=it):
            raise RuntimeError("could not create backend\\.venv")
        if ctx.run([u, "pip", "install", "--python", str(py), "-r", str(b / "requirements.txt")], item=it):
            raise RuntimeError("installing the backend's packages failed")

    def i_web(ctx, it):
        fe, npm = ctx.root / "frontend", npm_exe()
        if not npm:
            raise RuntimeError("Node.js is needed to build the web interface")
        if ctx.run([npm, "ci" if (fe / "package-lock.json").is_file() else "install", "--no-audit", "--no-fund"], cwd=str(fe), item=it):
            raise RuntimeError("npm install failed")
        if ctx.run([npm, "run", "build"], cwd=str(fe), item=it):
            raise RuntimeError("building the web interface failed")

    def i_backend(ctx, it):
        b = ctx.root / "backend"
        (ctx.root / "logs").mkdir(exist_ok=True)
        subprocess.Popen([str(b / ".venv" / "Scripts" / "python.exe"), "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8700"],
                         cwd=str(b), stdout=open(ctx.root / "logs" / "backend.out.log", "ab"), stderr=open(ctx.root / "logs" / "backend.err.log", "ab"),
                         stdin=subprocess.DEVNULL, creationflags=NO_WINDOW | DETACHED | NEW_GROUP)
        for _ in range(180):
            if backend_info():
                return
            time.sleep(1)
        raise RuntimeError("the backend did not answer within 3 minutes (see logs\\backend.err.log)")

    G = "God's Eye core"
    return [Item("git", G, "Git", "downloads God's Eye and Mesh2Motion", "about 60 MB", check=c_git, install=i_git),
            Item("node", G, "Node.js", "builds the web interface and Mesh2Motion", "about 30 MB", check=c_node, install=i_node),
            Item("uv", G, "uv (Python manager)", "installs Python and the backend's packages", "about 15 MB", check=c_uv, install=i_uv),
            Item("python", G, "Python 3.13", "runs the backend", "about 30 MB", check=c_py, install=i_py),
            Item("code", G, "God's Eye", "the app itself (GitHub)", "about 5 MB", check=c_code, install=i_code),
            Item("env", G, "Backend packages", "FastAPI, OpenCV, NumPy, FFmpeg, ... (backend\\requirements.txt)", "about 300 MB", check=c_env,
                 install=i_env),
            Item("web", G, "Web interface", "the app's pages (built once)", "about 250 MB of build tools", check=c_web, install=i_web),
            Item("backend", G, "God's Eye backend", "the local server the app and the browser talk to", "", check=c_backend, install=i_backend)]


def feature_items(cat: dict):
    items = []

    def from_job(iid):
        def install(ctx, it):
            api("/api/core/deps/install", {"id": iid, "confirm": True})
            while True:
                time.sleep(2)
                c = api("/api/core/deps", timeout=60)
                j = next((x.get("job") for k in ("tools", "ollama_models", "comfy_models") for x in c[k] if x["id"] == iid), None) or {}
                pr = j.get("progress")
                ctx.progress(it, f"installing {int(pr * 100)}%" if pr else "installing…")
                if j.get("message"):
                    ctx.ui.q.put(("status", j["message"][:140]))
                if j.get("status") not in ("running", None):
                    break
            if j.get("status") != "done":
                raise RuntimeError(j.get("error") or j.get("message") or "failed")
            for l in (j.get("log") or [])[-5:]:
                ctx.log("  " + l)
            inst = next((x for x in c["tools"] if x["id"] == iid and x.get("method") == "installer"), None)
            if inst:
                api("/api/core/deps/run-installer", {"id": iid, "confirm": True})
                ctx.log(f"started {inst['name']}'s own installer: follow its window")
        return install

    def found(det):
        return lambda ctx: (bool(det.get("ok")), det.get("detail", ""))

    for t in cat.get("tools", []):
        if t["id"] in ("git", "nodejs", "python"):   # already checked (and installed if missing) in God's Eye core
            continue
        d = t.get("detected") or {}
        det = {"ok": d.get("installed"), "detail": " · ".join(str(x) for x in (d.get("version"), d.get("path")) if x) or t.get("why", "")}
        items.append(Item(t["id"], t["group"], t["name"], t.get("why", ""), t.get("size", ""), optional="optional" in t["group"].lower(),
                          check=found(det), install=from_job(t["id"])))
    for m in cat.get("ollama_models", []):
        items.append(Item(m["id"], "Ollama models", m["name"], m.get("why", ""), m.get("size", ""),
                          check=found({"ok": m["installed"], "detail": "pulled" if m["installed"] else m.get("why", "")}), install=from_job(m["id"])))
    for m in cat.get("comfy_models", []):
        items.append(Item(m["id"], "ComfyUI model packs", m["name"], "", f"{m['missing_gb']} GB" if not m["installed"] else m.get("size", ""),
                          check=found({"ok": m["installed"], "detail": f"{len(m['files'])} files present" if m["installed"] else
                                       f"missing: {', '.join(m['missing'][:3])}"}), install=from_job(m["id"])))
    return items


# ------------------------------------------------------------------ UI
class Setup:
    def __init__(self):
        self.w = tk.Tk()
        self.w.title("God's Eye setup")
        self.w.geometry("1060x720")
        self.w.minsize(900, 600)
        try:
            self.w.iconbitmap(str(HERE / "godseye.ico"))
        except Exception:  # noqa
            pass
        self.q = queue.Queue()
        self.items: list[Item] = []
        self.busy = False
        s = ttk.Style()
        try:
            s.theme_use("vista")
        except tk.TclError:
            pass
        s.configure("Treeview", rowheight=24)
        top = ttk.Frame(self.w, padding=(14, 12, 14, 6))
        top.pack(fill="x")
        ttk.Label(top, text="God's Eye setup", font=("Segoe UI Semibold", 15)).pack(anchor="w")
        ttk.Label(top, text="Checks everything God's Eye needs on this PC. Found items are left alone; only missing items you tick are downloaded.",
                  foreground="#555").pack(anchor="w")
        row = ttk.Frame(self.w, padding=(14, 4))
        row.pack(fill="x")
        ttk.Label(row, text="Install folder").pack(side="left")
        self.root_var = tk.StringVar(value=str(self.default_root()))
        ttk.Entry(row, textvariable=self.root_var).pack(side="left", fill="x", expand=True, padx=6)
        ttk.Button(row, text="Browse…", command=self.browse).pack(side="left")
        ttk.Button(row, text="Check this PC", command=self.check_all).pack(side="left", padx=(8, 0))

        mid = ttk.PanedWindow(self.w, orient="vertical")
        mid.pack(fill="both", expand=True, padx=14, pady=6)
        tf = ttk.Frame(mid)
        self.tree = ttk.Treeview(tf, columns=("state", "size", "detail"), show="tree headings", selectmode="none")
        for c, t, wd in (("#0", "Component", 300), ("state", "Status", 120), ("size", "Download", 110), ("detail", "Where / what", 480)):
            self.tree.heading(c, text=t, anchor="w")
            self.tree.column(c, width=wd, anchor="w", stretch=c == "detail")
        sb = ttk.Scrollbar(tf, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.tag_configure("found", foreground="#1d7a3a")
        self.tree.tag_configure("missing", foreground="#b05a00")
        self.tree.tag_configure("failed", foreground="#c0392b")
        self.tree.tag_configure("group", font=("Segoe UI Semibold", 9))
        self.tree.bind("<Button-1>", self.toggle)
        mid.add(tf, weight=3)
        lf = ttk.Frame(mid)
        self.logw = tk.Text(lf, height=8, wrap="none", font=("Consolas", 9), background="#f6f6f4")
        self.logw.pack(fill="both", expand=True)
        mid.add(lf, weight=1)

        bot = ttk.Frame(self.w, padding=(14, 4, 14, 12))
        bot.pack(fill="x")
        self.status = ttk.Label(bot, text="")
        self.status.pack(anchor="w")
        self.bar = ttk.Progressbar(bot, mode="determinate")
        self.bar.pack(fill="x", pady=4)
        opts = ttk.Frame(bot)
        opts.pack(fill="x")
        self.v_short = tk.BooleanVar(value=True)
        self.v_login = tk.BooleanVar(value=False)
        ttk.Checkbutton(opts, text="Desktop and Start-menu shortcuts", variable=self.v_short).pack(side="left")
        self.login_cb = ttk.Checkbutton(opts, text="Start God's Eye when I sign in", variable=self.v_login)
        self.login_cb.pack(side="left", padx=12)
        self.open_btn = ttk.Button(opts, text="Open God's Eye", command=self.open_app)
        self.open_btn.pack(side="right")
        self.go_btn = ttk.Button(opts, text="Install selected", command=self.install)
        self.go_btn.pack(side="right", padx=8)
        self.w.after(150, self.pump)
        self.w.after(300, self.check_all)
        self.login_existing = self.startup_link()
        if self.login_existing:
            self.v_login.set(True)
            self.login_cb.configure(text="Start God's Eye when I sign in (already set)", state="disabled")

    # -------------------------------------------------------------- basics
    def default_root(self) -> Path:
        i = backend_info()
        if i:
            return Path(i["root"])
        try:
            r = Path(json.loads((LOCAL / "install.json").read_text(encoding="utf-8"))["root"])
            if (r / "backend").is_dir():
                return r
        except (OSError, ValueError, KeyError):
            pass
        for c in (SELF.parent, SELF.parent.parent):
            if (c / "backend" / "app" / "main.py").is_file():
                return c
        return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Programs" / "GodsEye"

    def browse(self):
        d = filedialog.askdirectory(initialdir=self.root_var.get())
        if d:
            self.root_var.set(str(Path(d)))
            self.check_all()

    @staticmethod
    def startup_link():
        p = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "God's Eye.lnk"
        return p if p.is_file() else None

    def log(self, s):
        self.logw.insert("end", s + "\n")
        self.logw.see("end")

    def pump(self):
        try:
            self._pump()
        except Exception as e:  # noqa  never let one bad message stop the updates
            self.log(f"(display error: {e})")
        self.w.after(150, self.pump)

    def _pump(self):
        try:
            while True:
                m = self.q.get_nowait()
                if m[0] == "log":
                    self.log(m[1])
                elif m[0] == "status":
                    self.status.config(text=m[1])
                elif m[0] == "item":
                    self.tree.set(m[1], "state", m[2])
                elif m[0] == "refresh":
                    self.render()
                elif m[0] == "bar":
                    self.bar.config(value=m[1])
        except queue.Empty:
            pass

    # -------------------------------------------------------------- list
    def render(self):
        self.tree.delete(*self.tree.get_children())
        groups = {}
        for it in self.items:
            if it.group not in groups:
                groups[it.group] = self.tree.insert("", "end", iid="g:" + it.group, text=it.group, open=True, tags=("group",))
            box = "" if it.ok else ("☑ " if it.selected else "☐ ")
            st = {"found": "✓ found", "missing": "✗ missing", "installed": "✓ installed", "failed": "! failed"}.get(it.state, it.state)
            self.tree.insert(groups[it.group], "end", iid=it.key, text=box + it.name, values=(st, "" if it.ok else it.size, it.detail),
                             tags=("found" if it.ok else "failed" if it.state == "failed" else "missing",))
        self.summary()

    def summary(self):
        miss = [i for i in self.items if i.ok is False]
        sel = [i for i in miss if i.selected]
        gb = sum(size_gb(i.size) for i in sel)
        if not self.items:
            t = "Checking…"
        elif not miss:
            t = f"Everything is installed: {len(self.items)} components found. Nothing to download."
        elif all(i.optional for i in miss) and not sel:
            t = (f"Everything God's Eye needs is installed ({len(self.items) - len(miss)} found). Optional, not installed: "
                 f"{', '.join(i.name for i in miss)} (tick it to add it). Nothing to download.")
        else:
            t = f"{len(self.items) - len(miss)} found, {len(miss)} missing" + (f"; {len(sel)} ticked to install (about {gb:.1f} GB)" if sel else "")
        self.status.config(text=t)
        self.go_btn.config(text=f"Install {len(sel)} selected" if sel else "Finish setup")

    def toggle(self, e):
        iid = self.tree.identify_row(e.y)
        it = next((i for i in self.items if i.key == iid), None)
        if it and it.ok is False and not self.busy and self.tree.identify_column(e.x) == "#0":
            it.selected = not it.selected
            self.render()

    # -------------------------------------------------------------- check
    def check_all(self):
        if self.busy:
            return
        self.busy = True
        self.items = []
        self.render()
        threading.Thread(target=self._check, daemon=True).start()

    def _check(self):
        ctx = Ctx(self)
        core = core_items()
        self.items = core
        for i, it in enumerate(core):
            self.q.put(("status", f"Checking {it.name}…"))
            it.check(ctx)
            self.q.put(("bar", (i + 1) / (len(core) + 1) * 100))
            self.q.put(("refresh",))
        if backend_info():
            self.q.put(("status", "Asking God's Eye for its dependency list…"))
            try:
                feats = feature_items(api("/api/core/deps", timeout=120))
                for it in feats:
                    it.check(ctx)
                self.items = core + feats
            except Exception as e:  # noqa
                ctx.log(f"could not read the dependency list: {e}")
        else:
            ctx.log("The rest (Ollama, ComfyUI, Blender, models…) is checked once God's Eye's backend runs: install the core first.")
        self.q.put(("bar", 100))
        self.q.put(("refresh",))
        self.busy = False

    # -------------------------------------------------------------- install
    def install(self):
        if self.busy:
            return
        sel = [i for i in self.items if i.ok is False and i.selected]
        if sel:
            gb = sum(size_gb(i.size) for i in sel)
            if not messagebox.askyesno("God's Eye setup", f"Download and install {len(sel)} items (about {gb:.1f} GB)?\n\n" +
                                       "\n".join(f"• {i.name} ({i.size})" for i in sel[:20])):
                return
        self.busy = True
        threading.Thread(target=self._install, args=(sel,), daemon=True).start()

    def _install(self, sel):
        ctx = Ctx(self)
        failed = []
        for n, it in enumerate(sel):
            self.q.put(("status", f"Installing {it.name} ({n + 1}/{len(sel)})…"))
            self.q.put(("item", it.key, "installing…"))
            ctx.log(f"== {it.name}")
            try:
                it._install(ctx, it)
                it.check(ctx) if it.group == "God's Eye core" else None
                it.ok, it.state = True, "installed"
            except Exception as e:  # noqa
                it.state = "failed"
                it.detail = str(e)[:200]
                failed.append(it.name)
                ctx.log(f"   failed: {e}")
                if it.group == "God's Eye core":
                    ctx.log("   stopping: the steps after this one need it")
                    break
            self.q.put(("bar", (n + 1) / max(1, len(sel)) * 100))
            self.q.put(("refresh",))
        if not failed:
            try:
                self.finish(ctx)
            except Exception as e:  # noqa
                ctx.log(f"finishing failed: {e}")
                failed.append("shortcuts")
        self.busy = False
        self.q.put(("refresh",))
        self.q.put(("status", "Done." if not failed else f"Done with problems: {', '.join(failed)} (see the log)."))
        if not failed and any(i.group == "God's Eye core" for i in sel):
            self.w.after(500, self.check_all)

    def finish(self, ctx):
        root = Path(self.root_var.get())
        if not (root / "backend" / "app" / "main.py").is_file():
            raise RuntimeError("God's Eye is not in the install folder yet")
        exe = root / "GodsEye.exe"
        src = HERE / "GodsEye.exe"
        if src.is_file() and src.resolve() != exe.resolve():
            shutil.copyfile(src, exe)
            ctx.log(f"GodsEye.exe -> {exe}")
        if getattr(sys, "frozen", False) and SELF.resolve() != (root / "GodsEye-Setup.exe").resolve():
            shutil.copyfile(SELF, root / "GodsEye-Setup.exe")
            ctx.log(f"GodsEye-Setup.exe -> {root / 'GodsEye-Setup.exe'}")
        info = backend_info() or {}
        LOCAL.mkdir(parents=True, exist_ok=True)
        (LOCAL / "install.json").write_text(json.dumps({"root": str(root), "data_root": info.get("data_root"), "version": info.get("version"),
                                                        "installed": time.strftime("%Y-%m-%d %H:%M")}, indent=1), encoding="utf-8")
        icon = root / "assets" / "godseye.ico"
        if self.v_short.get() and exe.is_file():
            start = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "God's Eye"
            start.mkdir(parents=True, exist_ok=True)
            desk = Path(os.environ.get("USERPROFILE", Path.home())) / "Desktop"
            for lnk, target, args in ((desk / "God's Eye.lnk", exe, ""), (start / "God's Eye.lnk", exe, ""),
                                      (start / "God's Eye (browser).lnk", exe, "--web"), (start / "Stop God's Eye.lnk", exe, "--stop"),
                                      (start / "God's Eye setup.lnk", root / "GodsEye-Setup.exe", "")):
                if Path(target).is_file():
                    self.shortcut(lnk, target, args, root, icon)
                    ctx.log(f"shortcut {lnk}")
        if self.v_login.get() and not self.login_existing:
            p = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "God's Eye.lnk"
            self.shortcut(p, exe, "--no-window", root, icon)
            ctx.log(f"starts at sign-in: {p}")

    @staticmethod
    def shortcut(lnk, target, args, workdir, icon):
        q = lambda s: str(s).replace("'", "''")
        ps = (f"$s = (New-Object -ComObject WScript.Shell).CreateShortcut('{q(lnk)}'); $s.TargetPath = '{q(target)}'; $s.Arguments = '{q(args)}'; "
              f"$s.WorkingDirectory = '{q(workdir)}'; $s.IconLocation = '{q(icon)},0'; $s.Save()")
        subprocess.run(["powershell.exe", "-NoProfile", "-Command", ps], capture_output=True, creationflags=NO_WINDOW)

    def open_app(self):
        exe = Path(self.root_var.get()) / "GodsEye.exe"
        if exe.is_file():
            subprocess.Popen([str(exe)], creationflags=DETACHED)
        elif backend_info():
            import webbrowser
            webbrowser.open(URL)
        else:
            messagebox.showinfo("God's Eye setup", "Install God's Eye first.")


def headless(argv):
    """GodsEye-Setup.exe --report <file.json> [--finish] [--root <folder>]: checks without a window and writes what it found; --finish also
    copies GodsEye.exe, writes install.json and creates the shortcuts, but only when nothing required is missing. Never downloads."""
    s = Setup()
    s.w.withdraw()
    if "--root" in argv:
        s.root_var.set(argv[argv.index("--root") + 1])
    s._check()
    rep = {"root": s.root_var.get(), "checked": time.strftime("%Y-%m-%d %H:%M:%S"),
           "items": [{"group": i.group, "name": i.name, "found": i.ok, "optional": i.optional, "ticked": i.selected, "detail": i.detail, "size": i.size}
                     for i in s.items]}
    rep["found"], rep["missing"] = sum(bool(i.ok) for i in s.items), [i.name for i in s.items if not i.ok]
    if "--finish" in argv:
        need = [i.name for i in s.items if i.ok is False and not i.optional]
        if need:
            rep["finish"] = f"not done: required items are missing ({', '.join(need)}); run the setup window to install them"
        else:
            ctx = Ctx(s)
            try:
                s.finish(ctx)
                rep["finish"] = "done"
            except Exception as e:  # noqa
                rep["finish"] = f"failed: {e}"
    log = []
    while not s.q.empty():
        m = s.q.get()
        if m[0] == "log":
            log.append(m[1])
    rep["log"] = log
    path = Path(argv[argv.index("--report") + 1]) if "--report" in argv else LOCAL / "setup-report.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rep, indent=1, ensure_ascii=False), encoding="utf-8")
    s.w.destroy()


if __name__ == "__main__":
    if "--report" in sys.argv or "--finish" in sys.argv:
        headless(sys.argv[1:])
    else:
        Setup().w.mainloop()
