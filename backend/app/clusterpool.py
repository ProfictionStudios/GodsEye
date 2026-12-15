"""Run one model across every connected GPU: llama.cpp's llama-server on this PC with `--rpc <worker>:50052,...`.

- llama.cpp build b13269 (the same build as the workers; RPC needs identical builds) is installed on this PC on request, in
  <data>/cluster/llama/b13269-<vulkan|cuda-13.5|cuda-12.4>. Vulkan is 29 MB; CUDA is faster on the 3090 but about 640 MB.
- The model file is the Ollama model's own GGUF (the first FROM line of its modelfile), read only, never moved or renamed.
- llama-server listens on 127.0.0.1:8091 only. Its OpenAI-compatible API is offered to the chat ("Who answers" > GPU pool) and to
  the agents as the provider "pool". Its own log says how much of the model each device holds (this PC's GPU and every RPC worker):
  that is what the panel shows, so remote GPU use is measured, not assumed.
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import subprocess
import threading
import time
import zipfile
from pathlib import Path

import httpx
from fastapi import HTTPException
from pydantic import BaseModel

from . import cluster
from . import config as C

POOL_PORT = 8091
RELEASE = f"https://github.com/ggml-org/llama.cpp/releases/download/{cluster.LLAMA_TAG}"
TAG = cluster.LLAMA_TAG
# sizes from the b13269 release page (MB), shown before anything is downloaded
FLAVOURS = {
    "vulkan": {"files": [f"llama-{TAG}-bin-win-vulkan-x64.zip"], "mb": 29, "label": "Vulkan (any GPU)"},
    "cuda-13.5": {"files": [f"llama-{TAG}-bin-win-cuda-13.5-x64.zip", "cudart-llama-bin-win-cuda-13.5-x64.zip"], "mb": 644,
                  "label": "CUDA 13.5 (fastest on NVIDIA)"},
    "cuda-12.4": {"files": [f"llama-{TAG}-bin-win-cuda-12.4-x64.zip", "cudart-llama-bin-win-cuda-12.4-x64.zip"], "mb": 765,
                  "label": "CUDA 12.4 (older NVIDIA drivers)"},
}
NOWIN = 0x08000000
NEW_GROUP = 0x00000200

_install = {"status": "idle", "flavour": None, "done_mb": 0.0, "total_mb": 0.0, "file": "", "error": None}
_proc: dict = {"p": None}
_health = {"t": 0.0, "ok": False}
_lock = threading.Lock()


def tools_dir() -> Path:
    return C.DATA_ROOT / "cluster" / "llama"


def flavour_dir(fl: str) -> Path:
    return tools_dir() / f"{TAG}-{fl}"


def installed() -> list[str]:
    return [fl for fl in FLAVOURS if (flavour_dir(fl) / "llama-server.exe").is_file()]


def cuda_driver() -> tuple[int, int] | None:
    """Highest CUDA version the NVIDIA driver supports ('CUDA Version: 12.4' or, on newer drivers, 'CUDA UMD Version: 13.4')."""
    try:
        out = subprocess.run(["nvidia-smi"], capture_output=True, text=True, timeout=10, creationflags=NOWIN).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"CUDA (?:UMD )?Version:\s*(\d+)\.(\d+)", out)
    return (int(m.group(1)), int(m.group(2))) if m else None


def suggested() -> list[str]:
    """Builds that suit this PC: Vulkan always; the CUDA build its driver can run (minor-version compatible within CUDA 13)."""
    out = ["vulkan"]
    cv = cuda_driver()
    if cv and cv >= (13, 0):
        out.insert(0, "cuda-13.5")
    elif cv and cv >= (12, 4):
        out.insert(0, "cuda-12.4")
    return out


def llama_info() -> dict:
    return {"tag": TAG, "installed": installed(), "suggested": suggested(), "install": dict(_install),
            "options": [{"flavour": k, "label": v["label"], "mb": v["mb"], "installed": k in installed()} for k, v in FLAVOURS.items() if k in suggested()]}


def _safe_extract(zp: Path, dest: Path) -> None:
    with zipfile.ZipFile(zp) as z:
        for n in z.namelist():
            if n.startswith(("/", "\\")) or ".." in Path(n).parts or ":" in n:
                raise ValueError(f"unsafe path in {zp.name}: {n}")
        z.extractall(dest)


def _install_worker(fl: str) -> None:
    files = FLAVOURS[fl]["files"]
    dl = tools_dir() / "downloads"
    dl.mkdir(parents=True, exist_ok=True)
    _install.update(status="downloading", flavour=fl, done_mb=0.0, total_mb=float(FLAVOURS[fl]["mb"]), error=None)
    try:
        done = 0
        for name in files:
            zp = dl / name
            _install["file"] = name
            if not zp.is_file():
                part = zp.with_suffix(".part")
                with httpx.stream("GET", f"{RELEASE}/{name}", follow_redirects=True, timeout=httpx.Timeout(60, read=120)) as r:
                    r.raise_for_status()
                    with open(part, "wb") as f:
                        for chunk in r.iter_bytes(1 << 20):
                            f.write(chunk)
                            done += len(chunk)
                            _install["done_mb"] = round(done / 2**20, 1)
                os.replace(part, zp)
            else:
                done += zp.stat().st_size
                _install["done_mb"] = round(done / 2**20, 1)
        _install["status"] = "extracting"
        tmp = flavour_dir(fl).with_name(flavour_dir(fl).name + ".tmp")
        if tmp.exists():
            import shutil
            shutil.rmtree(tmp)
        tmp.mkdir(parents=True)
        for name in files:
            _safe_extract(dl / name, tmp)
        exe = next(tmp.rglob("llama-server.exe"), None)
        if not exe:
            raise RuntimeError(f"llama-server.exe is not in the {fl} download")
        if exe.parent != tmp:   # a zip with a top folder: put the runtime DLLs next to the programs
            for p in tmp.iterdir():
                if p.is_file():
                    os.replace(p, exe.parent / p.name)
            tmp = exe.parent
        if flavour_dir(fl).exists():
            import shutil
            shutil.rmtree(flavour_dir(fl))
        os.replace(tmp, flavour_dir(fl))
        _install.update(status="done", file="")
    except Exception as e:  # noqa: BLE001 - reported to the user as it is
        _install.update(status="failed", error=f"{type(e).__name__}: {e}"[:400])


def install(fl: str) -> dict:
    if fl not in FLAVOURS:
        raise ValueError(f"unknown build {fl}")
    if fl not in suggested():
        raise ValueError(f"{fl} does not suit this PC (suggested: {', '.join(suggested())})")
    if _install["status"] in ("downloading", "extracting"):
        raise RuntimeError("an installation is already running")
    if fl in installed():
        return llama_info()
    threading.Thread(target=_install_worker, args=(fl,), daemon=True).start()
    return llama_info()


# ---------------------------------------------------------------- the model across the pool
def ollama_gguf(show: dict) -> Path:
    """The model's own GGUF in Ollama's store: the first FROM line of its modelfile (the second, if any, is the vision part)."""
    froms = re.findall(r"^FROM (.+)$", show.get("modelfile") or "", re.M)
    if not froms:
        raise ValueError("Ollama did not say where this model's file is")
    p = Path(froms[0].strip())
    if not p.name.startswith("sha256-") or not p.is_file():
        raise ValueError(f"the model file {p} is not an Ollama blob on this PC")
    return p


def _image_of(pid: int) -> str | None:
    """Full path of a running process's program, or None when it is not running (no signal is sent: read only)."""
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x1000, False, int(pid))   # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        code = ctypes.c_ulong()
        if not k.GetExitCodeProcess(h, ctypes.byref(code)) or code.value != 259:   # STILL_ACTIVE
            return None
        buf = ctypes.create_unicode_buffer(1024)
        n = ctypes.c_ulong(len(buf))
        return buf.value if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) else ""
    finally:
        k.CloseHandle(h)


def _ours(pid: int | None) -> bool:
    """The pool's llama-server is still running (the same program we started, not a reused process id)."""
    if not pid:
        return False
    img = (_image_of(pid) or "").lower()
    return img.endswith("llama-server.exe") and str(tools_dir()).lower() in img


def log_path() -> Path:
    return C.DATA_ROOT / "cluster" / "pool.log"


DEV_RE = {
    "model": re.compile(r"load_tensors:\s+(.+?) model buffer size\s*=\s*([\d.]+) MiB"),
    "kv": re.compile(r"llama_kv_cache\w*:\s+(.+?) KV buffer size\s*=\s*([\d.]+) MiB"),
    "compute": re.compile(r"(?:sched_reserve|llama_context|graph_reserve)\w*:\s+(.+?) compute buffer size\s*=\s*([\d.]+) MiB"),
}


def parse_log(text: str) -> dict:
    """What llama-server's own log says: memory per device (model weights, KV cache, compute) and layers on GPUs."""
    devs: dict[str, dict] = {}
    for kind, rx in DEV_RE.items():
        for name, mib in rx.findall(text):
            name = name.strip()
            d = devs.setdefault(name, {"device": name, "model_mb": 0.0, "kv_mb": 0.0, "compute_mb": 0.0})
            d[f"{kind}_mb"] += float(mib)
    for d in devs.values():
        d["total_mb"] = round(d["model_mb"] + d["kv_mb"] + d["compute_mb"], 1)
        rpc = re.search(r"(\d{1,3}(?:\.\d{1,3}){3}):(\d+)", d["device"])   # an RPC device is named after its worker's address
        host_mem = "CPU" in d["device"].upper() or d["device"].endswith("_Host")
        d["where"] = "worker" if rpc else ("cpu" if host_mem else "this PC")
        d["ip"] = rpc.group(1) if rpc else None
    off = re.findall(r"offloaded (\d+)/(\d+) layers to GPU", text)
    errs = [l.strip() for l in text.splitlines() if re.search(r"\berror\b|failed|exception|unknown model architecture|out of memory", l, re.I)][-6:]
    return {"devices": sorted(devs.values(), key=lambda d: (d["where"] != "this PC", d["device"])),
            "layers": {"on_gpu": int(off[-1][0]), "total": int(off[-1][1])} if off else None, "errors": errs}


def _tail() -> str:
    try:
        with open(log_path(), "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 400_000))
            return f.read().decode("utf-8", "replace")
    except OSError:
        return ""


def _healthy(timeout: float = 1.0) -> bool:
    try:
        return httpx.get(f"http://127.0.0.1:{POOL_PORT}/health", timeout=timeout).status_code == 200
    except httpx.HTTPError:
        return False


def pool_state() -> dict:
    return cluster.load_state().get("pool") or {}


def _save_pool(p: dict | None) -> None:
    with _lock:
        st = cluster.load_state()
        if p is None:
            st.pop("pool", None)
        else:
            st["pool"] = p
        cluster.save_state(st)


def status() -> dict:
    p = pool_state()
    if not p:
        return {"running": False, "port": POOL_PORT}
    alive = _ours(p.get("pid"))
    text = _tail()
    info = parse_log(text)
    if p.get("status") == "loading" and alive and _healthy():
        p["status"] = "ready"
        p["ready_at"] = time.time()
        _save_pool(p)
    if p.get("status") in ("loading", "ready") and not alive:
        p.update(status="failed", error=p.get("error") or ("llama-server stopped. " + " | ".join(info["errors"][-3:]))[:600])
        _save_pool(p)
    last = [l for l in text.splitlines() if l.strip()][-1:] if p.get("status") == "loading" else []
    names = {w["ip"]: w["name"] for w in cluster.load_state().get("workers") or []}
    for d in info["devices"]:
        if d["ip"]:
            d["pc"] = names.get(d["ip"], d["ip"])
    return {"running": alive, "port": POOL_PORT, **p, **info, "last_line": last[0][:200] if last else "",
            "chat_url": f"http://127.0.0.1:{POOL_PORT}/" if alive else None}


def ready_model() -> str | None:
    """The model name while the pool is answering (cached for a few seconds: the chat and the agents ask often)."""
    p = pool_state()
    if p.get("status") != "ready":
        return None
    if time.time() - _health["t"] > 5:
        _health.update(t=time.time(), ok=_ours(p.get("pid")) and _healthy(0.5))
    return p.get("model") if _health["ok"] else None


def _watch(pid: int) -> None:
    """Mark the pool ready when llama-server answers /health, or failed when it exits first."""
    end = time.time() + 3600   # loading over Wi-Fi can take a long time the first time (each worker receives its share)
    while time.time() < end:
        time.sleep(2)
        p = pool_state()
        if p.get("pid") != pid or p.get("status") != "loading":
            return
        if not _ours(pid):
            info = parse_log(_tail())
            p.update(status="failed", error=("llama-server stopped while loading. " + " | ".join(info["errors"][-3:]))[:600])
            _save_pool(p)
            return
        if _healthy():
            p.update(status="ready", ready_at=time.time())
            _save_pool(p)
            return


def build_command(exe: Path, gguf: Path, model: str, ctx: int, rpc: list[str]) -> list[str]:
    cmd = [str(exe), "-m", str(gguf), "--alias", model, "-c", str(int(ctx)), "-ngl", "999", "-fa", "on", "-ctk", "q8_0", "-ctv", "q8_0",
           "-np", "1", "--host", "127.0.0.1", "--port", str(POOL_PORT), "--jinja",
           "-lv", "4"]   # trace level: llama.cpp then logs the memory each device (this GPU, every RPC worker) receives
    if rpc:
        cmd += ["--rpc", ",".join(rpc)]
    return cmd


def start(model: str, show: dict, ctx: int, use_workers: bool = True) -> dict:
    """Start llama-server with this Ollama model across this PC's GPU and every connected, reachable worker of the same build."""
    if pool_state().get("pid") and _ours(pool_state()["pid"]):
        raise RuntimeError(f"{pool_state().get('model')} is already running on the pool: stop it first")
    fls = [fl for fl in ("cuda-13.5", "cuda-12.4", "vulkan") if fl in installed()]
    if not fls:
        raise RuntimeError(f"llama.cpp {TAG} is not installed on this PC yet: install it in the GPU pool panel first")
    gguf = ollama_gguf(show)
    st = cluster.status()   # re-checks every worker's RPC port now
    workers = [w for w in st["workers"] if w.get("online") and w.get("tag_ok")] if use_workers else []
    rpc = [f"{w['ip']}:{w['rpc_port']}" for w in workers]
    exe = flavour_dir(fls[0]) / "llama-server.exe"
    cmd = build_command(exe, gguf, model, ctx, rpc)
    log_path().parent.mkdir(parents=True, exist_ok=True)
    log = open(log_path(), "wb")
    log.write((" ".join(cmd) + "\n").encode())
    log.flush()
    p = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, cwd=str(exe.parent), creationflags=NOWIN | NEW_GROUP)
    log.close()
    _proc["p"] = p
    rec = {"model": model, "ctx": int(ctx), "pid": p.pid, "flavour": fls[0], "started": time.time(), "status": "loading", "rpc": rpc,
           "workers": [w["name"] for w in workers], "skipped": [w["name"] for w in st["workers"] if w not in workers], "gguf": str(gguf), "error": None}
    _save_pool(rec)
    threading.Thread(target=_watch, args=(p.pid,), daemon=True).start()
    return status()


def stop() -> dict:
    """Stop the pool's llama-server (only the process God's Eye started), and forget it."""
    p = pool_state()
    pid = p.get("pid")
    if _proc["p"] is not None and _proc["p"].pid == pid and _proc["p"].poll() is None:
        _proc["p"].terminate()
        try:
            _proc["p"].wait(15)
        except subprocess.TimeoutExpired:
            pass
    elif pid and _ours(pid):
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, creationflags=NOWIN, timeout=20)
    _proc["p"] = None
    _health.update(t=0.0, ok=False)
    _save_pool(None)
    return status()


# ---------------------------------------------------------------- how much context fits the pool
POOL_STEPS = [16384, 32768, 49152, 65536, 98304, 131072, 163840, 196608, 262144]
DEVICE_MARGIN_GB = 0.8    # each worker GPU keeps room for its own compute buffers and its desktop
PER_DEVICE_GB = 0.5       # extra buffers llama.cpp needs on every additional device


def pool_room(status_now: dict, budget_gb: float) -> dict:
    """Free VRAM the pool can give one model: this PC's budget (Demon AI models count as free: they are unloaded first) plus every
    connected worker GPU's free memory (as it reported) minus a margin."""
    devs = [{"pc": "this PC", "gb": round(max(0.0, budget_gb), 1)}]
    for w in status_now["workers"]:
        if w.get("online") and w.get("tag_ok"):
            for d in w.get("devices", []):
                devs.append({"pc": w["name"], "gpu": d["name"], "gb": round(max(0.0, d["free_mb"] / 1024 - DEVICE_MARGIN_GB), 1)})
    return {"devices": devs, "free_gb": round(sum(d["gb"] for d in devs), 1), "extra_devices": len(devs) - 1}


def plan(m: dict, best: int, room: dict) -> dict:
    """Context sizes for this model on the pool, up to the model's own maximum (it cannot read further than it was trained for),
    each with the VRAM it needs and whether it fits; auto = the largest that fits."""
    full = int(m.get("max_ctx") or best)
    sizes = sorted({c for c in POOL_STEPS if c <= full} | {best, full})
    from . import routing
    opts = []
    for c in sizes:
        need = routing.need_gb(m, c) + PER_DEVICE_GB * room["extra_devices"] if m.get("kv_per_token") else None
        opts.append({"ctx": c, "need_gb": round(need, 1) if need is not None else None, "fits": need is not None and need <= room["free_gb"]})
    fitting = [o["ctx"] for o in opts if o["fits"]]
    return {"model": m["name"], "max_ctx": full, "best": best, "options": opts, "auto": max(fitting) if fitting else min(best, 8192),
            **room}


async def plan_for(model: str) -> dict:
    import asyncio
    from . import routing
    m = next((x for x in await routing.catalog() if x["name"] == model), None)
    if not m:
        raise ValueError(f"{model} is not installed in Demon AI (Ollama)")
    st = await asyncio.to_thread(cluster.status)
    budget = (await routing.vram_budget()).get("budget_gb") or 0
    return plan(m, routing.best_ctx(m, model)[0], pool_room(st, budget))


# ---------------------------------------------------------------- API (added to cluster.router)
class InstallIn(BaseModel):
    flavour: str


class StartIn(BaseModel):
    model: str
    ctx: int | None = None
    use_workers: bool = True


@cluster.router.get("/llama")
def api_llama():
    return llama_info()


@cluster.router.post("/llama/install")
def api_install(b: InstallIn):
    try:
        return install(b.flavour)
    except (ValueError, RuntimeError) as e:
        raise HTTPException(400, str(e))


@cluster.router.get("/pool")
async def api_pool():
    import asyncio
    return await asyncio.to_thread(status)


@cluster.router.post("/pool/start")
async def api_pool_start(b: StartIn):
    import asyncio
    from . import jobs, routing, services
    busy = [j for j in jobs._jobs.values() if j["status"] == "running" and j["kind"] in ("image", "video", "model3d", "prompt3d", "retopo3d")]
    if busy:
        raise HTTPException(409, f"a {busy[0]['kind']} job is using the GPU: start the pool model when it finishes")
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(f"{C.OLLAMA_URL}/api/show", json={"model": b.model})
    if r.status_code != 200:
        raise HTTPException(404, f"{b.model} is not installed in Demon AI (Ollama)")
    show = r.json()
    ctx = int(b.ctx or 0)
    m = next((x for x in await routing.catalog() if x["name"] == b.model), None)
    if not ctx:   # Auto: the largest context that fits the free VRAM of this PC + the connected workers, up to the model's maximum
        try:
            ctx = (await plan_for(b.model))["auto"] if b.use_workers else routing.best_ctx(m, b.model)[0]
        except ValueError as e:
            raise HTTPException(404, str(e))
    ctx = max(2048, min(ctx, int((m or {}).get("max_ctx") or 262144)))   # never beyond what the model was trained for
    await jobs.gpu_prepare("llm")           # Davency's cache off the 3090 (no generation job is running, checked above)
    await services.ollama_unload_all()      # and every Demon AI model: llama-server needs the 3090's VRAM
    try:
        return await asyncio.to_thread(start, b.model, show, ctx, b.use_workers)
    except (ValueError, RuntimeError) as e:
        raise HTTPException(400, str(e))


@cluster.router.get("/pool/plan")
async def api_pool_plan(model: str):
    """Context sizes this model can use on the pool now, each with the VRAM it needs and whether it fits; auto = the largest."""
    try:
        return await plan_for(model)
    except ValueError as e:
        raise HTTPException(404, str(e))


@cluster.router.post("/pool/use")
async def api_pool_use(b: StartIn):
    """One click ("Use multi-GPU (Wi-Fi)"): find the worker PCs now, then load the model across this PC and every one of them."""
    import asyncio
    st = await asyncio.to_thread(cluster.connect)
    usable = [w for w in st["workers"] if w.get("online") and w.get("tag_ok")]
    if not usable:
        why = []
        for w in st["workers"]:
            if not w.get("tag_ok"):
                why.append(f"{w['name']} runs llama.cpp {w.get('tag') or '?'}, not {cluster.LLAMA_TAG} (run GodsEye-Worker.bat there again)")
            elif not w.get("online"):
                why.append(f"{w['name']} answered but its RPC port {w['rpc_port']} is closed ({w.get('error') or 'no connection'})")
        raise HTTPException(409, "No worker PC is ready. " + ("; ".join(why) if why else
                            "None answered: start GodsEye-Worker.bat on the other PCs (same Wi-Fi, set to Private), or add a PC's address with +."))
    return await api_pool_start(StartIn(model=b.model, ctx=b.ctx, use_workers=True))


@cluster.router.post("/pool/stop")
async def api_pool_stop():
    import asyncio
    return await asyncio.to_thread(stop)
