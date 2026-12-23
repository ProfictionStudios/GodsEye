"""Settings > Dependencies: everything God's Eye uses, whether it is installed on this PC, and a download button for each.

Installers come from each vendor's official package (winget: Ollama, Blender, Node.js, Python, Git, 7-Zip, .NET SDK, Unity Hub), Ollama models
through `ollama pull`, ComfyUI model files from their official Hugging Face repositories (the same list the app checks before it generates),
FreeCAD from its official GitHub release with the SHA-256 checked, and the AI coding CLIs through npm. Nothing starts without a click,
every job shows its real progress and log, and nothing is downloaded twice.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import httpx

from . import config as C

JOBS: dict[str, dict] = {}
NO_WINDOW = 0x08000000


def _which(*names) -> str | None:
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return None


def _ver(cmd: list[str]) -> str | None:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=20, creationflags=NO_WINDOW)
        return ((r.stdout or r.stderr).strip().splitlines() or [""])[0][:80] or None
    except Exception:  # noqa
        return None


# ------------------------------------------------------------------ detection
def d_ollama():
    exe = _which("ollama") or (str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Ollama/ollama.exe") if (Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Ollama/ollama.exe").is_file() else None)
    return {"installed": bool(exe), "path": exe, "version": _ver([exe, "--version"]) if exe else None}


def d_comfy():
    p = C.COMFY_DIR
    return {"installed": p.is_dir(), "path": str(p) if p.is_dir() else None}


def d_blender():
    from . import services
    b = services.find_blender()
    return {"installed": bool(b), "path": b["exe"] if b else None, "version": b["version_dir"] if b else None}


def d_freecad():
    from .cad import kernel
    e = kernel.freecad_exe()
    return {"installed": bool(e), "path": str(e) if e else None, "version": "1.1.4" if e and "GodsEyeTools" in str(e) else None}


def d_cmd(*names, ver=("--version",)):
    def f():
        p = _which(*names)
        return {"installed": bool(p), "path": p, "version": _ver([p, *ver]) if p else None}
    return f


def d_7zip():
    p = next((x for x in (r"C:\Program Files\7-Zip\7z.exe", r"C:\Program Files (x86)\7-Zip\7z.exe") if Path(x).is_file()), None) or _which("7z")
    return {"installed": bool(p), "path": p}


def d_unityhub():
    p = r"C:\Program Files\Unity Hub\Unity Hub.exe"
    return {"installed": Path(p).is_file(), "path": p if Path(p).is_file() else None}


def d_m2m():
    dist = C.ROOT / "vendor" / "mesh2motion-app" / "dist" / "create.html"
    return {"installed": dist.is_file(), "path": str(dist.parent) if dist.is_file() else None}


MP_DIR = C.DATA_ROOT / "models" / "mediapipe"
MP_FILES = [(f"https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_{v}/float16/latest/pose_landmarker_{v}.task",
             f"pose_landmarker_{v}.task") for v in ("heavy", "full", "lite")]


def d_mediapipe():
    have = [n for _, n in MP_FILES if (MP_DIR / n).is_file()]
    return {"installed": len(have) == len(MP_FILES), "path": str(MP_DIR) if have else None, "version": ", ".join(h.split("_")[-1][:-5] for h in have) or None}


def d_pip(mod):
    def f():
        import importlib.util
        s = importlib.util.find_spec(mod)
        return {"installed": bool(s), "path": str(Path(s.origin).parent) if s and s.origin else None}
    return f


def d_momask():
    from .anim import momask
    s = momask.status()
    return {"installed": s["installed"], "path": s["dir"] if s["code"] else None, "partial": s["code"] and not s["installed"]}


def d_hy3dpaint():
    from .pipeline import hy3dpaint
    s = hy3dpaint.status()
    return {"installed": s["installed"], "path": s["dir"] if s["have"]["code"] else None, "partial": s["have"]["code"] and not s["installed"]}


def d_npm_global(pkg, agent_id=None):
    def f():
        if agent_id:   # the same detection the agent bridge uses (Codex can also come with its desktop app, not npm)
            from . import agents
            base = agents.AGENTS[agent_id]["exe"]()
            if base:
                return {"installed": True, "path": base[-1]}
        root = Path(os.environ.get("APPDATA", "")) / "npm" / "node_modules" / pkg
        return {"installed": root.is_dir(), "path": str(root) if root.is_dir() else None}
    return f


# ------------------------------------------------------------------ catalogue
TOOLS = [
    {"id": "ollama", "name": "Ollama", "group": "AI runtimes", "why": "Runs the local language models (Demon): chat, agents, code, CAD specs.", "size": "about 1 GB",
     "license": "MIT", "page": "https://ollama.com/download", "method": "winget", "winget": "Ollama.Ollama", "detect": d_ollama},
    {"id": "comfyui", "name": "ComfyUI Desktop", "group": "AI runtimes", "why": "Image, video and 3D generation (Davency). Its installer sets up its own Python and PyTorch.",
     "size": "about 300 MB + 5 GB on first start", "license": "GPL-3.0", "page": "https://www.comfy.org/download", "method": "installer",
     "url": "https://download.comfy.org/windows/nsis/x64", "file": "ComfyUI-Setup.exe", "detect": d_comfy},
    {"id": "blender", "name": "Blender", "group": "3D tools", "why": "3D Engine: repair, retopology, UVs, PBR bakes, rigging and FBX / GLB export.", "size": "about 400 MB",
     "license": "GPL-3.0", "page": "https://www.blender.org/download/", "method": "winget", "winget": "BlenderFoundation.Blender", "detect": d_blender},
    {"id": "freecad", "name": "FreeCAD 1.1.4 (portable)", "group": "3D tools", "why": "CAD Studio's kernel (OCCT): solid CAD, STEP export.", "size": "399 MB download, 2.3 GB unpacked",
     "license": "LGPL-2.0+", "page": "https://github.com/FreeCAD/FreeCAD/releases", "method": "freecad", "detect": d_freecad,
     "url": "https://github.com/FreeCAD/FreeCAD/releases/download/1.1.4/FreeCAD_1.1.4-Windows-x86_64-py311.7z"},
    {"id": "unityhub", "name": "Unity Hub", "group": "3D tools", "why": "Install Unity editors; God's Eye checks Unity exports in throwaway projects.", "size": "about 150 MB",
     "license": "Unity terms", "page": "https://unity.com/download", "method": "winget", "winget": "Unity.UnityHub", "detect": d_unityhub},
    {"id": "mesh2motion", "name": "Mesh2Motion (local build)", "group": "Animation & motion capture",
     "why": "Mesh2Motion Studio: skeleton fitting, skin weights, CC0 animation library, retargeting. Built from its source, served by God's Eye.",
     "size": "about 250 MB (npm packages)", "license": "MIT (code), CC0 (animations)", "page": "https://github.com/Mesh2Motion/mesh2motion-app",
     "method": "mesh2motion", "detect": d_m2m},
    {"id": "mediapipe_pose", "name": "MediaPipe Pose Landmarker models", "group": "Animation & motion capture",
     "why": "RGB Mocap: finds 33 body landmarks per frame (2D and 3D) in videos and the webcam, on the GPU in the browser.",
     "size": "about 45 MB (heavy, full, lite)", "license": "Apache-2.0", "page": "https://ai.google.dev/edge/mediapipe/solutions/vision/pose_landmarker",
     "method": "files", "files": [(u, str(MP_DIR / n)) for u, n in MP_FILES], "detect": d_mediapipe},
    {"id": "opencv", "name": "OpenCV + NumPy (backend)", "group": "Animation & motion capture",
     "why": "RGB Mocap: checkerboard calibration and triangulation for several cameras; converts AVI / MOV videos the browser cannot play (FFmpeg).", "size": "about 90 MB", "license": "Apache-2.0 / BSD",
     "page": "https://pypi.org/project/opencv-python-headless/", "method": "pip", "pip": ["numpy", "opencv-python-headless", "imageio-ffmpeg"], "detect": d_pip("cv2")},
    {"id": "momask", "name": "MoMask text-to-motion", "group": "Animation & motion capture",
     "why": "Prompt to Motion: generates and refines 3D human motion from text, locally on the GPU. Own Python environment on D:.",
     "size": "about 1.5 GB models + 4 GB Python packages", "license": "MIT (code); trained on HumanML3D (research data)",
     "page": "https://github.com/EricGuo5513/momask-codes", "method": "momask", "detect": d_momask},
    {"id": "hy3dpaint", "name": "Hunyuan3D 2.1 Paint (AI texture painter)", "group": "3D tools",
     "why": "Generate textures: paints colour, metallic and roughness onto your approved mesh and UVs from the reference picture, locally on an "
            "NVIDIA GPU (measured on the RTX 3090: 13 GB of video memory, up to 30 GB of RAM). Own Python environment on D:. Building it needs Visual Studio's C++ "
            "tools and a CUDA 12 toolkit.",
     "size": "about 11 GB models + 5 GB Python packages", "license": "Tencent Hunyuan Community Licence (not licensed in the EU, UK or South Korea)",
     "page": "https://github.com/Tencent-Hunyuan/Hunyuan3D-2.1", "method": "hy3dpaint", "detect": d_hy3dpaint},
    {"id": "python", "name": "Python 3.13", "group": "Developer tools", "why": "Runs the God's Eye backend.", "size": "about 30 MB", "license": "PSF",
     "page": "https://www.python.org/downloads/", "method": "winget", "winget": "Python.Python.3.13", "detect": d_cmd("python")},
    {"id": "nodejs", "name": "Node.js LTS", "group": "Developer tools", "why": "Builds the web interface; runs the AI coding CLIs.", "size": "about 30 MB", "license": "MIT",
     "page": "https://nodejs.org/", "method": "winget", "winget": "OpenJS.NodeJS.LTS", "detect": d_cmd("node")},
    {"id": "git", "name": "Git", "group": "Developer tools", "why": "Code tab git tools; updating God's Eye from GitHub.", "size": "about 60 MB", "license": "GPL-2.0",
     "page": "https://git-scm.com/", "method": "winget", "winget": "Git.Git", "detect": d_cmd("git")},
    {"id": "7zip", "name": "7-Zip", "group": "Developer tools", "why": "Unpacks the FreeCAD archive.", "size": "about 2 MB", "license": "LGPL", "page": "https://www.7-zip.org/",
     "method": "winget", "winget": "7zip.7zip", "detect": d_7zip},
    {"id": "dotnet", "name": ".NET SDK 8", "group": "Developer tools", "why": "Compiles Unity C# for the Code tab's compile check.", "size": "about 250 MB", "license": "MIT",
     "page": "https://dotnet.microsoft.com/download", "method": "winget", "winget": "Microsoft.DotNet.SDK.8", "detect": d_cmd("dotnet")},
    {"id": "claude_code", "name": "Claude Code CLI", "group": "AI coding agents (optional, cloud)", "why": "Optional cloud coding agent (your own Anthropic account).",
     "size": "about 50 MB", "license": "Anthropic terms", "page": "https://docs.claude.com/en/docs/claude-code", "method": "npm", "npm": "@anthropic-ai/claude-code",
     "detect": d_npm_global("@anthropic-ai/claude-code", "claude")},
    {"id": "codex", "name": "OpenAI Codex CLI", "group": "AI coding agents (optional, cloud)", "why": "Optional cloud coding agent (your own OpenAI account).", "size": "about 50 MB",
     "license": "Apache-2.0", "page": "https://github.com/openai/codex", "method": "npm", "npm": "@openai/codex", "detect": d_npm_global("@openai/codex", "codex")},
    {"id": "gemini_cli", "name": "Gemini CLI", "group": "AI coding agents (optional, cloud)", "why": "Optional cloud coding agent (your own Google account).", "size": "about 50 MB",
     "license": "Apache-2.0", "page": "https://github.com/google-gemini/gemini-cli", "method": "npm", "npm": "@google/gemini-cli", "detect": d_npm_global("@google/gemini-cli", "gemini")},
]

OLLAMA_MODELS = [   # the model set since 15 Dec 2026, with the overall score each got in God's Eye's own benchmark (Settings > Model Registry)
    ("qwen3.8:27b", 16.5, "Reasoning, quality checks and CAD specs; sees images (benchmark 90.4)."),
    ("gemma4:26b-a4b-it-mtp-q4_K_M", 17.4, "MoE with thinking and vision (benchmark 87.5)."),
    ("gpt-oss:20b", 12.8, "Thinking and tool use (benchmark 85.4)."),
    ("qwen3-coder:30b", 17.3, "Code (benchmark 84.4)."),
    ("glm-4.7-flash:latest", 17.7, "Thinking and tool use (benchmark 76.0)."),
    ("qwen3.5:4b", 3.1, "Small and fast, sees images (benchmark 93.8)."),
    ("llama3.2:latest", 1.9, "Tiny and fastest, for quick drafts (benchmark 67.7)."),
]


def catalog() -> dict:
    from . import comfy
    out = {"tools": [], "ollama_models": [], "comfy_models": []}
    for t in TOOLS:
        d = {k: v for k, v in t.items() if k != "detect"}
        try:
            d["detected"] = t["detect"]()
        except Exception as e:  # noqa
            d["detected"] = {"installed": False, "error": str(e)}
        d["job"] = public_job(t["id"])
        out["tools"].append(d)
    have = set()
    try:
        r = httpx.get(f"{C.OLLAMA_URL}/api/tags", timeout=4).json().get("models", [])
        have = {m["name"] for m in r}
    except Exception:  # noqa
        pass
    for name, gb, why in OLLAMA_MODELS:
        out["ollama_models"].append({"id": f"ollama:{name}", "name": name, "size": f"{gb} GB", "why": why, "installed": name in have, "job": public_job(f"ollama:{name}")})
    for key, spec in comfy.REQUIRES.items():
        miss = comfy.missing(key)
        files = spec["files"]
        out["comfy_models"].append({"id": f"comfy:{key}", "name": spec["title"], "files": [{"folder": f, "file": n, "size_gb": g, "url": u} for f, n, g, u in files],
                                    "size": f"{sum(g for _, _, g, _ in files):.1f} GB", "missing": [m["file"] for m in miss], "installed": not miss,
                                    "missing_gb": round(sum(m["size_gb"] for m in miss), 2), "job": public_job(f"comfy:{key}")})
    out["disk"] = {d: round(shutil.disk_usage(f"{d}:\\").free / 2**30, 1) for d in "CDE" if Path(f"{d}:\\").exists()}
    return out


def public_job(jid: str) -> dict | None:
    j = JOBS.get(jid)
    return {k: j[k] for k in ("status", "progress", "message", "started", "finished", "error")} | {"log": j["log"][-30:]} if j else None


# ------------------------------------------------------------------ install jobs
async def _proc(job: dict, argv: list[str], cwd: str | None = None) -> int:
    p = await asyncio.create_subprocess_exec(*argv, cwd=cwd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, creationflags=NO_WINDOW)
    job["pid"] = p.pid
    async for raw in p.stdout:
        line = raw.decode("utf-8", "replace").strip("\r\n \x08")
        line = re.sub(r"[\u2580-\u259f█▒░-]{3,}", "", line).strip()
        if line:
            job["log"].append(line[:300])
            m = re.search(r"(\d{1,3})\s?%", line)
            if m:
                job["progress"] = min(1.0, int(m.group(1)) / 100)
            job["message"] = line[:160]
    return await p.wait()


async def _download(job: dict, url: str, dest: Path, size_hint: float | None = None):
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    have = part.stat().st_size if part.exists() else 0
    headers = {"Range": f"bytes={have}-"} if have else {}
    async with httpx.AsyncClient(follow_redirects=True, timeout=httpx.Timeout(60, read=120)) as c:
        async with c.stream("GET", url, headers=headers) as r:
            if r.status_code not in (200, 206):
                raise RuntimeError(f"{url} answered {r.status_code}")
            if r.status_code == 200:
                have = 0
            total = have + int(r.headers.get("content-length") or 0) or int((size_hint or 0) * 2**30)
            t0, n0 = time.time(), have
            with open(part, "ab" if have else "wb") as f:
                async for chunk in r.aiter_bytes(1 << 20):
                    if job.get("cancel"):
                        raise asyncio.CancelledError()
                    f.write(chunk)
                    have += len(chunk)
                    sp = (have - n0) / max(0.1, time.time() - t0) / 2**20
                    job["progress"] = have / total if total else None
                    job["message"] = f"{dest.name}: {have / 2**30:.2f} / {total / 2**30:.2f} GB · {sp:.1f} MB/s"
    part.replace(dest)


async def _run(jid: str, coro):
    job = JOBS[jid]
    try:
        await coro
        job["status"], job["progress"] = "done", 1.0
        job["message"] = job.get("done_message") or "Installed"
    except asyncio.CancelledError:
        job["status"], job["message"] = "cancelled", "Cancelled"
    except Exception as e:  # noqa
        job["status"], job["error"] = "failed", f"{type(e).__name__}: {e}"[:600]
        job["message"] = job["error"]
    job["finished"] = time.time()
    job["log"].append(job["message"])


async def _install_tool(job: dict, t: dict):
    m = t["method"]
    if m == "winget":
        if not _which("winget"):
            raise RuntimeError("winget is not available on this PC; use the download page instead")
        rc = await _proc(job, ["winget", "install", "--id", t["winget"], "-e", "--accept-package-agreements", "--accept-source-agreements",
                               "--disable-interactivity", "--silent"])
        if rc not in (0, -1978335189):   # 0x8A15002B: already installed / no newer version
            raise RuntimeError(f"winget exited with {rc}")
    elif m == "npm":
        npm = _which("npm.cmd", "npm")
        if not npm:
            raise RuntimeError("Node.js (npm) is not installed: install Node.js first")
        rc = await _proc(job, [npm, "install", "-g", t["npm"]])
        if rc:
            raise RuntimeError(f"npm exited with {rc}")
    elif m == "installer":
        dest = Path.home() / "Downloads" / t["file"]
        await _download(job, t["url"], dest)
        job["installer"] = str(dest)
        job["done_message"] = f"Downloaded {dest}. Run it to install (it asks you before changing anything)."
    elif m == "freecad":
        base = Path(r"D:\GodsEyeTools") if Path("D:\\").exists() else C.DATA_ROOT / "tools"
        arch = base / "_download" / Path(t["url"]).name
        if not arch.is_file():
            await _download(job, t["url"], arch)
        async with httpx.AsyncClient(follow_redirects=True, timeout=60) as c:
            want = (await c.get(t["url"] + "-SHA256.txt")).text.split()[0].lower()
        h = hashlib.sha256()
        with open(arch, "rb") as f:
            for b in iter(lambda: f.read(1 << 22), b""):
                h.update(b)
        if h.hexdigest() != want:
            arch.unlink()
            raise RuntimeError("SHA-256 mismatch: the download was deleted")
        z = d_7zip().get("path")
        job["message"] = "unpacking…"
        rc = await _proc(job, [z, "x", str(arch), f"-o{base}", "-y"] if z else ["tar", "-xf", str(arch), "-C", str(base)])
        if rc:
            raise RuntimeError(f"unpacking failed ({rc}); install 7-Zip and retry")
        unpacked = next((d for d in base.iterdir() if d.is_dir() and d.name.startswith("FreeCAD_")), None)
        if unpacked and not (base / "FreeCAD").exists():
            unpacked.rename(base / "FreeCAD")
        C.save_settings({"core": {**(C.get_settings().get("core") or {}), "freecad": str(base / "FreeCAD" / "bin" / "FreeCADCmd.exe")}})
    elif m == "files":
        for i, (url, dest) in enumerate(t["files"]):
            if Path(dest).is_file():
                job["log"].append(f"have {Path(dest).name}")
                continue
            job["log"].append(f"({i + 1}/{len(t['files'])}) {url}")
            await _download(job, url, Path(dest))
    elif m == "pip":
        import sys
        uv = _which("uv") or next((str(p) for p in (Path.home() / ".local/bin/uv.exe",) if p.is_file()), None)
        if uv:   # the backend's environment is made with uv (no pip inside)
            rc = await _proc(job, [uv, "pip", "install", "--python", sys.executable, "--upgrade", *t["pip"]])
        else:
            await _proc(job, [sys.executable, "-m", "ensurepip", "--upgrade"])
            rc = await _proc(job, [sys.executable, "-m", "pip", "install", "--upgrade", *t["pip"]])
        if rc:
            raise RuntimeError(f"installing {', '.join(t['pip'])} failed ({rc})")
        job["done_message"] = "Installed into God's Eye's backend environment (restart the backend to use it)."
    elif m == "mesh2motion":
        vend = C.ROOT / "vendor" / "mesh2motion-app"
        git, npm = _which("git"), _which("npm.cmd", "npm")
        if not npm:
            raise RuntimeError("Node.js (npm) is not installed: install Node.js first")
        if not (vend / "package.json").is_file():
            if not git:
                raise RuntimeError("Git is not installed: install Git first")
            rc = await _proc(job, [git, "submodule", "update", "--init", "--depth", "1", "vendor/mesh2motion-app"], cwd=str(C.ROOT))
            if rc or not (vend / "package.json").is_file():
                rc = await _proc(job, [git, "clone", "--depth", "1", "https://github.com/Mesh2Motion/mesh2motion-app.git", str(vend)])
                if rc:
                    raise RuntimeError(f"git exited with {rc}")
        if await _proc(job, [npm, "install", "--no-audit", "--no-fund"], cwd=str(vend)):
            raise RuntimeError("npm install failed")
        if await _proc(job, [_which("npx.cmd", "npx") or "npx", "vite", "build"], cwd=str(vend)):
            raise RuntimeError("the Mesh2Motion build failed")
    elif m == "momask":
        from .anim import momask
        await momask.install(job, _proc, _download)
    elif m == "hy3dpaint":
        from .pipeline import hy3dpaint
        await hy3dpaint.install(job, _proc, _download)
    else:
        raise RuntimeError("this one is installed from its download page")


async def _pull(job: dict, name: str):
    async with httpx.AsyncClient(timeout=httpx.Timeout(None, connect=10)) as c:
        async with c.stream("POST", f"{C.OLLAMA_URL}/api/pull", json={"model": name, "stream": True}) as r:
            if r.status_code != 200:
                raise RuntimeError(f"Ollama answered {r.status_code}: is Ollama installed and running?")
            async for line in r.aiter_lines():
                if not line:
                    continue
                d = json.loads(line)
                if d.get("error"):
                    raise RuntimeError(d["error"])
                if d.get("total"):
                    job["progress"] = d.get("completed", 0) / d["total"]
                    job["message"] = f"{d.get('status')}: {d.get('completed', 0) / 2**30:.2f} / {d['total'] / 2**30:.2f} GB"
                elif d.get("status"):
                    job["message"] = d["status"]
                    job["log"].append(d["status"])


async def _comfy_pack(job: dict, key: str):
    from . import comfy
    root = next((Path(p) for p in C.MODEL_ROOTS if Path(p).is_dir()), None)
    if not root:
        raise RuntimeError("ComfyUI's models folder was not found: install ComfyUI first")
    miss = comfy.missing(key)
    need = sum(m["size_gb"] for m in miss)
    free = shutil.disk_usage(root).free / 2**30
    if need + 5 > free:
        raise RuntimeError(f"needs {need:.1f} GB, only {free:.1f} GB free on {root.drive}")
    for i, m in enumerate(miss):
        job["log"].append(f"({i + 1}/{len(miss)}) {m['folder']}/{m['file']} {m['size_gb']} GB")
        await _download(job, m["url"], root / m["folder"] / m["file"], m["size_gb"])


def start(jid: str, confirm: bool) -> dict:
    if not confirm:
        raise PermissionError("confirm the download first")
    if jid in JOBS and JOBS[jid]["status"] == "running":
        return public_job(jid)
    job = {"status": "running", "progress": None, "message": "starting…", "started": time.time(), "finished": None, "error": None, "log": []}
    JOBS[jid] = job
    if jid.startswith("ollama:"):
        coro = _pull(job, jid.split(":", 1)[1])
    elif jid.startswith("comfy:"):
        coro = _comfy_pack(job, jid.split(":", 1)[1])
    else:
        t = next((x for x in TOOLS if x["id"] == jid), None)
        if not t:
            raise KeyError(jid)
        coro = _install_tool(job, t)
    job["task"] = asyncio.get_running_loop().create_task(_run(jid, coro))
    return public_job(jid)


def cancel(jid: str) -> bool:
    j = JOBS.get(jid)
    if not j or j["status"] != "running":
        return False
    j["cancel"] = True
    if j.get("task"):
        j["task"].cancel()
    if j.get("pid"):
        subprocess.run(["taskkill", "/PID", str(j["pid"]), "/T", "/F"], capture_output=True, creationflags=NO_WINDOW)
    return True
