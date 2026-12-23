"""God's Eye local API. Binds to 127.0.0.1 only; the browser never talks to Demon AI / Davency / 3D Engine directly."""
import asyncio, base64, io, json, os, re, subprocess, sys, threading, time, zipfile
from contextlib import asynccontextmanager
from pathlib import Path
import httpx
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel

from . import config as C, db, services, comfy, jobs, intent, qwen, web, agents, gpubench, store, learn, workspace, codeagent, mcptools, sysmon, routing
from . import studio, integrations, refstudio, exportstudio, unityverify
from . import components  # noqa: F401  registers the components3d job (whole object first, then components)
from . import projectmemory
from .projectmemory import compiler as _pm_compiler, context as _pm_context, memory as _pm_memory, projectdb as _pm_db, refimages as _pm_ref, versions as _pm_versions, modelconfig as _pm_mc  # noqa: F401
from .allsides import controller as allsides


@asynccontextmanager
async def lifespan(app):
    db.init()
    jobs.interrupt_stale()
    jobs.start_worker()

    async def _release():
        try:
            r = await jobs.orphans(stop=True)
            n = len(r["davency_prompts"]) + len(r["blender_workers"])
            if n:
                print(f"[startup] stopped {n} orphaned GPU task(s) left by the previous run: {r}", flush=True)
        except Exception as e:  # noqa
            print(f"[startup] orphan check failed: {type(e).__name__}: {e}", flush=True)
    asyncio.get_event_loop().create_task(_release())
    # self-healing watchdog: keeps Ollama and ComfyUI up without anyone pressing anything
    asyncio.get_event_loop().create_task(services.watchdog(lambda: sum(1 for j in jobs._jobs.values() if j["status"] in ("queued", "running"))))
    if C.get_settings().get("max_mode"):
        # the GPU power limit resets on every reboot, so re-apply it if Max Power was left on
        asyncio.get_event_loop().create_task(asyncio.to_thread(services.set_gpu_power, True))
    try:   # AI core (docs/AGENT-PLATFORM.md): its tables, then agent tasks cut off by the last restart resume from their checkpoints
        _core_api.startup()
    except Exception as e:  # noqa: the rest of God's Eye starts even if the core cannot
        print(f"[core] startup failed: {type(e).__name__}: {e}", flush=True)

    async def _pipeline_recover():   # 3D Asset Pipeline runs left open by the last stop (docs/pipeline): collected or set to retry
        try:
            n = len(await _pipe_runner.recover())
            if n:
                print(f"[pipeline] settled {n} stage run(s) left open by the previous run", flush=True)
        except Exception as e:  # noqa
            print(f"[pipeline] recovery failed: {type(e).__name__}: {e}", flush=True)
    asyncio.get_event_loop().create_task(_pipeline_recover())
    yield


app = FastAPI(title="God's Eye", lifespan=lifespan)
from .aimanager import router as _aim_router, providers as _aim, taskrouting as _aim_route   # noqa: E402  AI Agent Manager + 3D model manager
app.include_router(_aim_router.router)
from .core import api as _core_api   # noqa: E402  AI core: providers, model registry, agents, orchestrator, memory (/api/core/*)
app.include_router(_core_api.router)
from .cad import api as _cad_api   # noqa: E402  CAD Studio: FreeCAD/OCCT geometry, validation, STEP/STL/FBX (/api/cad/*)
app.include_router(_cad_api.router)
from .anim import api as _anim_api   # noqa: E402  Mesh2Motion Studio + RGB Mocap: shared characters, local Mesh2Motion
app.include_router(_anim_api.router)
from .pipeline import api as _pipe_api, runner as _pipe_runner   # noqa: E402  3D Asset Pipeline: stages, versions, approvals (/api/pipeline/*)
app.include_router(_pipe_api.router)
from . import cluster as _cluster, clusterpool as _clusterpool   # noqa: E402,F401  GPU pool: worker PCs on your Wi-Fi (llama.cpp RPC), their GPUs
# and VRAM, and one model run across all of them (/api/cluster/*). clusterpool adds its routes to cluster.router, so it is imported first.
app.include_router(_cluster.router)
from . import noca as _noca   # noqa: E402  NVIDIA NOCA computer-use agent on a separate Ubuntu VM, through WSL (/api/noca/*)
app.include_router(_noca.router)
app.add_middleware(CORSMiddleware, allow_origins=sorted(C.ALLOWED_ORIGINS), allow_methods=["*"], allow_headers=["*"])


@app.middleware("http")
async def local_only(request: Request, call_next):
    host = request.headers.get("host", "")
    if host not in C.ALLOWED_HOSTS:
        # another machine: only with remote access turned on (off by default) and its token; same-origin only (no cross-site requests)
        from .core import remote as _remote
        open_paths = ("/remote-login", "/api/core/remote/login")
        if not (_remote.allowed(request.headers, request.cookies) or (_remote.enabled() and request.url.path in open_paths)):
            return JSONResponse({"detail": "forbidden host"}, status_code=403)
        origin = request.headers.get("origin")
        if request.method not in ("GET", "HEAD", "OPTIONS") and origin and origin not in (f"http://{host}", f"https://{host}"):
            return JSONResponse({"detail": "forbidden origin"}, status_code=403)
        if request.url.path.startswith("/api/core/remote") and request.url.path != "/api/core/remote/login":
            return JSONResponse({"detail": "remote access is managed on this PC only"}, status_code=403)
        return await call_next(request)
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD", "OPTIONS") and origin and origin not in C.ALLOWED_ORIGINS:
        return JSONResponse({"detail": "forbidden origin"}, status_code=403)
    return await call_next(request)


def sse(o) -> str:
    return f"data: {json.dumps(o)}\n\n"


SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


# ------------------------------------------------------------------ status / settings
@app.get("/api/status")
async def status():
    return await services.all_status()


@app.post("/api/services/{name}/heal")
async def svc_heal(name: str):
    """Refresh icon: verify the service and fix it automatically if it is down."""
    if name not in ("ollama", "comfyui", "blender"):
        raise HTTPException(404, "unknown service")
    return await services.heal(name, sum(1 for j in jobs._jobs.values() if j["status"] in ("queued", "running")))


@app.get("/api/services/comfyui")
async def svc_comfy():
    return await services.comfy_status(deep=True)


@app.post("/api/services/comfyui/start")
async def svc_comfy_start():
    started = await asyncio.to_thread(services.comfy_start)
    return {"started": started}


@app.get("/api/services/blender")
async def svc_blender(force: bool = False):
    return await services.blender_status(force=force)


@app.get("/api/services/ollama")
async def svc_ollama():
    st = await services.ollama_status()
    if st["state"] == "connected":
        try:
            st["default_model"] = await routing.pick_name("chat")
        except routing.RoutingError as e:
            st["default_model"], st["routing_error"] = "", str(e)
    return st


# ------------------------------------------------------------------ model management (Settings > Models)
@app.get("/api/models/routing")
async def models_routing():
    """Routing table, installed models with real capabilities and GPU fit, and the running Ollama server's settings."""
    try:
        return await routing.table()
    except routing.RoutingError as e:
        raise HTTPException(503, str(e))


class ModelLoad(BaseModel):
    model: str
    num_ctx: int | None = None


def _gpu_busy() -> str | None:
    busy = [j for j in jobs._jobs.values() if j["status"] == "running" and j["kind"] in ("image", "video", "model3d", "prompt3d", "retopo3d")]
    return f"a {busy[0]['kind']} job is using the GPU" if busy else None


@app.post("/api/ollama/load")
async def ollama_load(b: ModelLoad):
    """Load a model now (other Demon models are unloaded first) and report whether it really sits fully on the GPU."""
    why = _gpu_busy()
    if why:
        raise HTTPException(409, f"Not loaded: {why}. Try again when it finishes.")
    cat = {m["name"]: m for m in await routing.catalog()}
    if b.model not in cat:
        raise HTTPException(404, f"{b.model} is not installed")
    await jobs.gpu_prepare("llm")   # frees Davency's VRAM (no job is running, checked above)
    ctx, note = await routing.num_ctx_for(b.model, b.num_ctx or int(C.get_settings().get("num_ctx") or 16384))
    try:
        r = await routing.load(b.model, ctx)
    except routing.RoutingError as e:
        raise HTTPException(502, str(e))
    return {**r, "note": note, "estimate_gb": round(routing.need_gb(cat[b.model], ctx), 2)}


@app.post("/api/ollama/unload")
async def ollama_unload(b: ModelLoad):
    return await routing.unload(b.model)


@app.get("/api/gpu")
async def gpu():
    return await asyncio.to_thread(services.gpu_info)


@app.get("/api/settings")
def get_settings():
    return C.get_settings()


class SettingsPatch(BaseModel):
    preferred_model: str | None = None
    system_prompt: str | None = None
    num_ctx: int | None = None
    ram_context: bool | None = None   # "Use RAM when the GPU is full" (long memory spills into system RAM)
    legacy_ladder: bool | None = None  # Thinking slider: even steps from a quarter of King (True) or 4K/8K/16K/32K ... King (False)
    show_thinking: bool | None = None
    temperature: float | None = None
    max_mode: bool | None = None
    internet: bool | None = None
    memory: bool | None = None
    agents_enabled: dict | None = None
    engines: dict | None = None
    routing: dict | None = None
    model_ctx: dict | None = None
    theme: str | None = None
    auto_learn: bool | None = None
    folder_memory_only: bool | None = None
    combined: bool | None = None
    cpu_threads: int | None = None
    gpu_share: int | None = None
    num_batch: int | None = None


@app.get("/api/agents")
async def agents_list():
    out = await asyncio.to_thread(agents.detect)
    pm = await asyncio.to_thread(_clusterpool.ready_model)
    if pm:   # a model running across the GPU pool answers like any OpenAI-compatible provider (local: 127.0.0.1 only)
        out.append({"id": "pool", "name": f"GPU pool · {pm}", "provider": "llama.cpp across your PCs", "installed": True, "enabled": True})
    return {"agents": out, "unsupported": agents.NOT_SUPPORTED}


class AgentEnable(BaseModel):
    enabled: bool


@app.post("/api/agents/{aid}/enable")
def agent_enable(aid: str, b: AgentEnable):
    if aid not in agents.AGENTS:
        raise HTTPException(404, "unknown agent")
    cur = dict(C.get_settings().get("agents_enabled") or {})
    cur[aid] = b.enabled
    C.save_settings({"agents_enabled": cur})
    return {"id": aid, "enabled": b.enabled}


@app.post("/api/agents/{aid}/test")
async def agent_test(aid: str):
    """User-triggered: sends one tiny prompt to the agent under your signed-in account to prove the connection works."""
    async def nop(_):
        return None
    return await agents.run(aid, "Reply with exactly the single word: PONG", nop, timeout=180)


@app.put("/api/settings")
def put_settings(p: SettingsPatch):
    d = {k: v for k, v in p.model_dump().items() if v is not None}
    if "num_ctx" in d:
        d["num_ctx"] = max(2048, min(262144, int(d["num_ctx"])))   # the installed models' own maximum is 262,144 tokens
    return C.save_settings(d)


@app.get("/api/max")
def max_info():
    """What the Max profile does right now, plus the real GPU power state."""
    s = C.get_settings()
    return {"enabled": bool(s["max_mode"]), "effective": qwen.effective(s), "power": services.gpu_power(), "benchmark": gpubench.last(),
            "profiles": {"standard": qwen.effective({**s, "max_mode": False, "combined": False}), "max": qwen.effective({**s, "max_mode": True, "combined": False})},
            "power_limits": {"standard": 350, "max": 400}}


@app.get("/api/speed")
def speed(model: str = ""):
    """Real generation speed from saved replies: last reply, and Max Power on vs off averages (same model only)."""
    rows = db.conn().execute("SELECT meta FROM messages WHERE role='assistant' ORDER BY created DESC, rowid DESC LIMIT 600").fetchall()
    samples = []
    for r in rows:
        try:
            m = json.loads(r["meta"] or "{}")
        except Exception:
            continue
        st = m.get("stats") or {}
        if st.get("tokens_per_s") and (st.get("eval_count") or 0) >= 30:
            samples.append({"tps": float(st["tokens_per_s"]), "tokens": st["eval_count"], "model": m.get("model"), "max": bool(m.get("max_mode"))})

    def avg(mx: bool):
        s = [x["tps"] for x in samples if x["max"] == mx and (not model or x["model"] == model)][:10]
        return {"avg": round(sum(s) / len(s), 1) if s else None, "n": len(s)}

    on, off = avg(True), avg(False)
    # compare only with enough replies on both sides; single replies swing by 20% or more on this GPU
    delta = round((on["avg"] / off["avg"] - 1) * 100, 1) if on["avg"] and off["avg"] and on["n"] >= 3 and off["n"] >= 3 else None
    # image generation time (text-to-image, 1024-class sizes): where a higher power limit would show up
    imgs = {True: [], False: []}
    for a in db.list_assets("image", 300):
        m = a["meta"]
        if m.get("mode") == "t2i" and m.get("seconds") and "max" in m:
            imgs[bool(m["max"])].append(float(m["seconds"]))
    img = {k: {"avg": round(sum(v[:10]) / len(v[:10]), 1) if v else None, "n": len(v[:10])} for k, v in (("on", imgs[True]), ("off", imgs[False]))}
    pw = services.gpu_power()
    return {"last": samples[0] if samples else None, "max_on": on, "max_off": off, "delta_pct": delta, "model": model, "image": img,
            "max_mode": bool(C.get_settings()["max_mode"]),
            "gpu": {"clock_mhz": pw.get("clock_mhz"), "max_clock_mhz": pw.get("max_clock_mhz"), "draw_w": pw.get("draw_w"), "limit_w": pw.get("limit_w")}}


@app.post("/api/max/benchmark")
async def max_benchmark():
    """Measure real BF16/FP16 tensor throughput (about 10 s of GPU load) to tell whether gpu-unlock is active."""
    busy = any(j["status"] in ("queued", "running") for j in jobs._jobs.values())
    try:
        return await gpubench.run(busy)
    except RuntimeError as e:
        raise HTTPException(409, str(e))


class MaxReq(BaseModel):
    enable: bool


@app.post("/api/max")
async def set_max(b: MaxReq):
    """Turn Max on/off. Also tries to move the GPU power limit to the hardware maximum (needs an elevated process)."""
    C.save_settings({"max_mode": b.enable})
    power = await asyncio.to_thread(services.set_gpu_power, b.enable)
    return {"enabled": b.enable, "effective": qwen.effective(C.get_settings()), "power": power}


# ------------------------------------------------------------------ memory + internet
class MemIn(BaseModel):
    text: str
    folder_id: str | None = None


@app.get("/api/memory")
def memory_list(folder_id: str | None = None, scope: str = "global"):
    return db.list_memories(folder_id=folder_id, scope=scope)


@app.post("/api/memory")
def memory_add(b: MemIn):
    m = db.add_memory(b.text, "user", b.folder_id)
    if not m:
        raise HTTPException(400, "memory text too short")
    return m


@app.delete("/api/memory/{mid}")
def memory_delete(mid: str):
    db.delete_memory(mid)
    return {"ok": True}


@app.get("/api/internet/test")
async def internet_test():
    """Real end-to-end check of the web tools (search + public fetch + private-address refusal)."""
    out = {"search": None, "fetch": None, "private_blocked": None}
    try:
        res = await web.search("ollama", 3)
        out["search"] = {"ok": bool(res), "results": res[:3]}
        if res:
            p = await web.fetch(res[0]["url"], 200)
            out["fetch"] = {"ok": not p.get("error"), "title": p.get("title"), "error": p.get("error")}
    except Exception as e:
        out["search"] = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    out["private_blocked"] = "error" in await web.fetch("http://127.0.0.1:8700/")
    return out


@app.get("/api/capabilities")
def capabilities():
    return comfy.capabilities()


@app.get("/api/comfy/workflows")
async def comfy_workflows():
    """Workflow templates God's Eye uses, plus node-level info straight from the running Davency."""
    out = []
    for task, spec in comfy.REQUIRES.items():
        if spec["template"]:
            f = C.WORKFLOWS / spec["template"]
            out.append({"task": task, "title": spec["title"], "file": str(f), "exists": f.exists()})
    loaders = {}
    try:
        async with httpx.AsyncClient(timeout=15) as c:
            oi = (await c.get(f"{C.COMFY_URL}/object_info")).json()
        for k in ("UNETLoader", "CLIPLoader", "VAELoader", "LoraLoaderModelOnly", "CheckpointLoaderSimple"):
            req = oi.get(k, {}).get("input", {}).get("required", {})
            first = next(iter(req.values()), [[]])
            loaders[k] = first[0] if first and isinstance(first[0], list) else []
        loaders["node_count"] = len(oi)
    except Exception as e:
        loaders["error"] = str(e)
    return {"workflows": out, "installed": loaders}


# ------------------------------------------------------------------ conversations
@app.get("/api/conversations")
def conversations(q: str = ""):
    return db.list_conversations(q)


class NewConv(BaseModel):
    title: str = "New chat"
    folder_id: str | None = None


@app.post("/api/conversations")
def new_conversation(b: NewConv):
    if b.folder_id and not db.get_folder(b.folder_id):
        raise HTTPException(404, "folder not found")
    return db.create_conversation(b.title, folder_id=b.folder_id)


@app.get("/api/conversations/{cid}")
def get_conversation(cid: str):
    c = db.get_conversation(cid)
    if not c:
        raise HTTPException(404, "conversation not found")
    return {**c, "messages": db.list_messages(cid)}


class Rename(BaseModel):
    title: str | None = None
    effort: int | None = None
    folder_id: str | None = None   # move into a folder; "" moves it out
    

@app.patch("/api/conversations/{cid}")
def rename_conversation(cid: str, b: Rename):
    if b.title is not None:
        db.update_conversation(cid, title=b.title[:120])
    if b.effort is not None:
        db.update_conversation(cid, effort=max(0, min(7, b.effort)))
    if b.folder_id is not None:
        if b.folder_id and not db.get_folder(b.folder_id):
            raise HTTPException(404, "folder not found")
        db.update_conversation(cid, folder_id=b.folder_id or None)
    return db.get_conversation(cid)


@app.delete("/api/conversations/{cid}")
def delete_conversation(cid: str):
    db.delete_conversation(cid)
    return {"ok": True}


# ------------------------------------------------------------------ uploads / assets
@app.post("/api/uploads")
async def upload(file: UploadFile = File(...)):
    data = await file.read()
    if len(data) > 25 * 1024 * 1024:
        raise HTTPException(413, "image larger than 25 MB")
    try:
        im = Image.open(io.BytesIO(data))
        im.verify()
        im = Image.open(io.BytesIO(data))
        fmt, (w, h) = (im.format or "PNG").lower(), im.size
    except Exception:
        raise HTTPException(400, "not a valid image file")
    ext = {"jpeg": ".jpg", "png": ".png", "webp": ".webp"}.get(fmt)
    if not ext:  # normalise anything else (gif/bmp/tiff) to PNG
        buf = io.BytesIO()
        im.convert("RGBA").save(buf, "PNG")
        data, ext = buf.getvalue(), ".png"
    path = C.UPLOADS / f"{db.uid()}{ext}"
    path.write_bytes(data)
    a = db.add_asset("upload", path, jobs.mime_of(str(path)), {"name": Path(file.filename or "image").name, "width": w, "height": h})
    return {"id": a["id"], "url": f"/api/assets/{a['id']}/file", "name": a["meta"]["name"], "width": w, "height": h}


@app.get("/api/assets/{aid}/file")
def asset_file(aid: str, download: bool = False, thumb: int = 0):
    a = db.get_asset(aid)
    if not a or not Path(a["path"]).is_file():
        raise HTTPException(404, "asset not found")
    p = Path(a["path"])
    if thumb and (a["mime"] or "").startswith("image/"):   # small JPEG preview, cached next to the other cache files
        size = max(64, min(1024, int(thumb)))
        cached = C.CACHE_DIR / "thumbs" / f"{aid}_{size}.jpg"
        if not cached.is_file() or cached.stat().st_mtime < p.stat().st_mtime:
            cached.parent.mkdir(parents=True, exist_ok=True)
            with Image.open(p) as im:
                im = im.convert("RGB")
                im.thumbnail((size, size))
                im.save(cached, "JPEG", quality=85)
        return FileResponse(cached, media_type="image/jpeg")
    name = (a["meta"].get("name") + ".glb") if a["kind"] == "model3d" else p.name
    return FileResponse(p, media_type=a["mime"], filename=name if download else None,
                        content_disposition_type="attachment" if download else "inline")


@app.get("/api/assets")
def assets(kind: str | None = None):
    return db.list_assets(kind)


# ------------------------------------------------------------------ jobs
class ImageJob(BaseModel):
    mode: str = "t2i"  # t2i | edit
    prompt: str
    aspect: str = "1:1"
    width: int | None = None
    height: int | None = None
    count: int = 1
    seed: int | None = None
    asset_id: str | None = None
    conversation_id: str | None = None
    message_id: str | None = None
    quality: str = "max"    # MiniMax H3: max = 4 MP (its native 2048x2048, default), high = 2.4 MP
    enhance: bool = True    # MiniMax H3: built-in prompt enhancer


class Model3DJob(BaseModel):
    asset_id: str
    prompt: str = ""
    name: str | None = None
    message_id: str | None = None
    smooth: int = jobs.DEFAULT_SMOOTH  # surface smoothing level 0-3
    retopo: bool = True              # rebuild as a clean quad mesh for games (keeps the high poly as highpoly.glb)
    raw_only: bool = False           # Generate only: keep the 3D generator's mesh as it came out (no analysis, smoothing, quad rebuild or bake)
    budget: str = ""                 # "" = the quality mode's (Ultra: 30k) | low 2k | medium 6k | high 15k | ultra 30k quad faces
    tex: int = 0                     # 0 = the quality mode's (Ultra: 4096) | baked texture size
    normal: bool = True              # bake a normal map from the high poly
    colors: str = "auto"             # auto | picture (project the reference image) | generator
    views: str = "auto"              # auto (multi-view when installed) | multi | single
    parts: str = "auto"              # auto: split the game mesh into parts (material + connectivity) | off: one mesh
    view_assets: dict = {}           # optional pictures of the other sides: {"left": asset_id, "back": ..., "right": ..., "front": ...}
    deliver: dict = {}               # after the model: {"unity": "auto"|"urp"|"hdrp", "blender": true, "project": "<Unity project folder>"}


def clean_deliver(d: dict | None) -> dict:
    """Validate the hand-off options of a 3D job (unknown keys are dropped)."""
    d = d or {}
    out = {}
    if d.get("unity"):
        u = str(d["unity"]).lower()
        if u not in ("auto", "urp", "hdrp"):
            raise HTTPException(400, "deliver.unity must be auto, urp or hdrp")
        out["unity"] = u
    if d.get("blender"):
        out["blender"] = True
    if d.get("project"):
        if not out.get("unity"):
            raise HTTPException(400, "deliver.project needs deliver.unity")
        try:
            pr = Path(str(d["project"]))
            if not (pr / "Assets").is_dir() or not (pr / "ProjectSettings").is_dir():
                raise ValueError
        except (ValueError, OSError):
            raise HTTPException(400, f"{d['project']} is not a Unity project")
        out["project"] = str(pr)
    return out


@app.post("/api/jobs/image")
async def job_image(b: ImageJob):
    if b.mode not in ("t2i", "edit"):
        raise HTTPException(400, "mode must be t2i or edit")
    if b.mode == "edit" and not (b.asset_id and db.get_asset(b.asset_id)):
        raise HTTPException(400, "edit needs a reference image")
    if b.aspect not in comfy.ASPECTS:
        raise HTTPException(400, f"aspect must be one of {list(comfy.ASPECTS)}")
    j = jobs.new_job("image", b.model_dump())
    await jobs.enqueue(j)
    return jobs.public(j)


@app.post("/api/jobs/3d")
async def job_3d(b: Model3DJob):
    a = db.get_asset(b.asset_id)
    if not a or a["kind"] not in ("upload", "image"):
        raise HTTPException(400, "asset_id must be an uploaded or generated image")
    j = jobs.new_job("model3d", {**b.model_dump(), "deliver": clean_deliver(b.deliver)})
    await jobs.enqueue(j)
    return jobs.public(j)


class Prompt3DJob(BaseModel):
    prompt: str
    candidates: int = 1
    name: str | None = None
    message_id: str | None = None
    smooth: int = jobs.DEFAULT_SMOOTH
    retopo: bool = True              # rebuild as a clean quad mesh for games (keeps the high poly as highpoly.glb)
    raw_only: bool = False           # Generate only: keep the 3D generator's mesh as it came out (no analysis, smoothing, quad rebuild or bake)
    budget: str = ""                 # "" = the quality mode's (Ultra: 30k) | low 2k | medium 6k | high 15k | ultra 30k quad faces
    tex: int = 0                     # 0 = the quality mode's (Ultra: 4096) | baked texture size
    normal: bool = True              # bake a normal map from the high poly
    colors: str = "auto"             # auto | picture (project the reference image) | generator
    views: str = "auto"              # auto (multi-view when installed) | multi | single
    parts: str = "auto"              # auto: split the game mesh into parts (material + connectivity) | off: one mesh
    deliver: dict = {}               # after the model: Unity package + check, open in Blender, install into a Unity project


class VideoJob(BaseModel):
    prompt: str
    negative: str = ""
    asset_id: str | None = None   # start image => image-to-video
    resolution: str = "480p"      # 480p | 720p
    orientation: str = "landscape"  # landscape | portrait | square
    duration: float = 4
    fps: int = 24
    seed: int | None = None
    message_id: str | None = None
    turbo: bool = True      # MiniMax H3: 8-step turbo LoRA


@app.post("/api/jobs/video")
async def job_video(b: VideoJob):
    if (b.resolution, b.orientation) not in comfy.VIDEO_SIZES:
        raise HTTPException(400, "unsupported resolution/orientation")
    if len(b.prompt.strip()) < 3:
        raise HTTPException(400, "describe the video")
    if b.asset_id and not db.get_asset(b.asset_id):
        raise HTTPException(400, "start image not found")
    j = jobs.new_job("video", b.model_dump())
    await jobs.enqueue(j)
    return jobs.public(j)


@app.post("/api/jobs/prompt3d")
async def job_prompt3d(b: Prompt3DJob):
    """Instruction -> Demon-designed image prompt -> Davency image -> Davency 3D -> 3D Engine -> verified GLB."""
    if len(b.prompt.strip()) < 3:
        raise HTTPException(400, "describe what to build")
    j = jobs.new_job("prompt3d", {**b.model_dump(), "candidates": max(1, min(3, b.candidates)), "deliver": clean_deliver(b.deliver)})
    await jobs.enqueue(j)
    return jobs.public(j)


@app.post("/api/max/elevate")
async def max_elevate():
    """Sets the GPU power limit to the hardware maximum via the self-elevating helper and returns the real result."""
    r = await asyncio.to_thread(services.run_elevated_power, True)
    return {"launched": True, "applied": r.get("applied", False), "limit_w": r.get("limit_w"), "note": r.get("note", "")}

@app.get("/api/jobs")
def list_jobs():
    return db.list_jobs()


ACTIVE_CHATS: dict[str, dict] = {}   # chat answers being generated right now (they are not queued jobs)


def _models_used(x, out=None) -> list[str]:
    """Every model a finished job recorded using (Demon models, Davency engines), from its own result."""
    out = [] if out is None else out
    if isinstance(x, dict):
        for k, v in x.items():
            if k in ("model", "by", "engine", "review_model") and isinstance(v, str) and 2 < len(v) < 60 and v not in out and v != "template" and " " not in v:
                out.append(v)
            elif isinstance(v, (dict, list)):
                _models_used(v, out)
    elif isinstance(x, list):
        for v in x[:40]:
            _models_used(v, out)
    return out


def _outputs(j: dict) -> list[dict]:
    r = j.get("result") or {}
    out = [{"type": m.get("type"), "url": m.get("url"), "name": m.get("name") or Path(m.get("path") or "").name} for m in r.get("media") or [] if m.get("url")]
    mod = r.get("model") if isinstance(r.get("model"), dict) else {}   # a studio comparison stores only the model's name there
    if mod.get("name") and not any(o["type"] == "model3d" for o in out):
        out.append({"type": "model3d", "url": None, "name": mod["name"]})
    for k, v in ((mod.get("delivered") or {}).items()):
        if k == "unity_package" and v.get("file"):
            out.append({"type": "unity", "url": f"/api/3d/{mod.get('name')}/unity/{v['pipeline']}.unitypackage", "name": Path(v["file"]).name})
    return out


def _task_row(j: dict, position: int | None = None) -> dict:
    p = j.get("params") or {}
    conv = db.get_conversation(p["conversation_id"]) if p.get("conversation_id") else None
    if not conv and p.get("message_id"):
        mm = db.get_message(p["message_id"])
        conv = db.get_conversation(mm["conversation_id"]) if mm else None
    return {"id": j["id"], "kind": j["kind"], "status": j["status"], "stage": j["stage"], "stages": j["stages"], "progress": j.get("progress", 0),
            "message": j.get("message", ""), "error": j.get("error"), "created": j["created"], "started": j.get("started"), "finished": j.get("finished"),
            "prompt": (p.get("prompt") or p.get("instruction") or p.get("name") or "")[:160], "conversation_id": conv["id"] if conv else None,
            "chat": conv["title"] if conv else None, "position": position, "models": _models_used(j.get("result")), "outputs": _outputs(j),
            "gpu": ((j.get("events") or [{}])[-1].get("gpu") if j["status"] == "running" else None), "retry_of": p.get("retry_of"),
            "log_tail": jobs.read_log(j["id"])[-3:] if j["status"] == "running" else None,
            "deliver": p.get("deliver") or None, "phase": j.get("phase") or jobs.phase(j), **_model_state(j)}


def _model_state(j: dict) -> dict:
    """For a finished 3D task: the model it made and whether that model is still in the library (19 Nov 2026: the desk fan's tasks
    said done while their models had been deleted)."""
    r = j.get("result") or {}
    mod = r.get("model") if isinstance(r.get("model"), dict) else None
    name = (mod or {}).get("name")
    if j["status"] != "done" or not name:
        return {}
    gone = not (C.MODELS3D / name / "model.glb").is_file()
    return {"model_name": name, "model_deleted": gone, "can_recover": bool(gone and j["kind"] == "model3d" and jobs.find_raw(j))}


@app.get("/api/tasks")
def tasks():
    """Task manager: what is running now, what is waiting (strict first-created-first-run order), live chat answers, and recent results."""
    allj = list(jobs._jobs.values())
    running = [j for j in allj if j["status"] == "running"]
    queued = sorted([j for j in allj if j["status"] == "queued"], key=lambda x: x["created"])
    recent = [j for j in allj if j["status"] in ("done", "error", "cancelled")]
    seen = {j["id"] for j in allj}
    for d in db.list_jobs(40):   # finished before the last restart: kept in the database
        if d["id"] not in seen and d["status"] in ("done", "error", "cancelled"):
            d.setdefault("stage", 0); d.setdefault("stages", list((d.get("params") or {}).get("_stages") or []))
            recent.append(d)
    recent = sorted(recent, key=lambda x: x.get("finished") or 0, reverse=True)[:20]
    chats = []
    for c in ACTIVE_CHATS.values():
        conv = db.get_conversation(c["id"])
        chats.append({**c, "chat": conv["title"] if conv else None, "conversation_id": c["id"]})
    return {"running": [_task_row(j) for j in running], "queued": [_task_row(j, i + 1) for i, j in enumerate(queued)],
            "chats": chats, "recent": [_task_row(j) for j in recent]}


@app.get("/api/jobs/active")
def active_jobs():
    """Queued and running jobs (any chat or page), oldest first - used by the task tray."""
    return sorted([jobs.public(j) for j in jobs._jobs.values() if j["status"] in ("queued", "running")], key=lambda x: x["created"])


@app.get("/api/jobs/{jid}")
def get_job(jid: str):
    j = jobs._jobs.get(jid)
    if not j:
        raise HTTPException(404, "job not found (jobs are kept in memory until the server restarts)")
    return jobs.public(j)


@app.get("/api/jobs/{jid}/events")
async def job_events(jid: str):
    if jid not in jobs._jobs:
        raise HTTPException(404, "job not found")

    async def gen():
        async for ev in jobs.subscribe(jid):
            yield sse(ev)

    return StreamingResponse(gen(), media_type="text/event-stream", headers=SSE_HEADERS)


@app.get("/api/tasks/{jid}")
def task_detail(jid: str):
    """One task: its stages, the full execution log, errors, models used and output files."""
    j = jobs._jobs.get(jid) or db.get_job(jid)
    if not j:
        raise HTTPException(404, "task not found")
    j = {**j, "stage": j.get("stage", 0), "stages": j.get("stages", [])}
    return {**_task_row(j), "log": jobs.read_log(jid), "params": {k: v for k, v in (j.get("params") or {}).items() if not k.startswith("_")},
            "can_retry": j["status"] in ("error", "cancelled")}


@app.post("/api/jobs/{jid}/retry")
async def retry_job(jid: str):
    """Run a failed or cancelled task again with the same request (a new task; the old one stays in the list)."""
    try:
        j = jobs.retry(jid)
    except KeyError:
        raise HTTPException(404, "task not found")
    except ValueError as e:
        raise HTTPException(409, str(e))
    await jobs.enqueue(j)
    return jobs.public(j)


@app.post("/api/jobs/{jid}/recover")
async def recover_job(jid: str):
    """Rebuild a 3D model whose files were deleted (or whose build failed) from the mesh Davency already generated: same request and
    name, nothing generated again."""
    try:
        j = jobs.recover(jid)
    except KeyError:
        raise HTTPException(404, "task not found")
    except ValueError as e:
        raise HTTPException(409, str(e))
    await jobs.enqueue(j)
    return jobs.public(j)


@app.post("/api/jobs/{jid}/cancel")
async def cancel_job(jid: str):
    j = jobs._jobs.get(jid)
    if not j:
        raise HTTPException(404, "job not found")
    if j["status"] == "queued":
        j["cancel"] = True
        await jobs.finish(j, "cancelled", error="Cancelled")
    elif j["status"] == "running":
        try:
            async with httpx.AsyncClient(timeout=10) as c:
                await c.post(f"{C.COMFY_URL}/interrupt")
        except Exception:
            pass
        j["cancel"] = True
    return jobs.public(j)


# ------------------------------------------------------------------ 3D library
def _model_dir(name: str) -> Path:
    if not re.fullmatch(r"[a-z0-9_]+", name):
        raise HTTPException(400, "bad model name")
    d = C.MODELS3D / name
    if not (d / "model.glb").is_file():
        raise HTTPException(404, "model not found")
    return d


@app.get("/api/3d/models")
def models3d(all: bool = False):
    """The 3D library. Meshes an Asset Pipeline run made (report.json pipeline_run) live in their pipeline project as versions and
    are left out unless all=true (22 Nov 2026: every HD-mesh run also showed up here as a second copy)."""
    out = []
    def born(p):  # when the model was generated (the folder's own time changes whenever a preview is cached)
        f = p / "source" / "comfyui_original.glb"
        return (f if f.is_file() else p).stat().st_mtime
    for d in sorted((p for p in C.MODELS3D.iterdir() if p.is_dir() and not p.name.startswith(".")), key=born, reverse=True):
        if (d / "model.glb").is_file() and (d / "report.json").is_file():
            rep = json.loads((d / "report.json").read_text(encoding="utf-8"))
            if (rep.get("final_check") or {}).get("ok") is False:
                continue   # failed its final check: listed by /api/3d/builds as a failed build, never as a model
            if rep.get("pipeline_run") and not all:
                continue
            a = next((x for x in db.list_assets("model3d", 500) if x["path"] == str(d / "model.glb")), None)
            topo = rep.get("topology") or {}
            out.append({"name": d.name, "dir": str(d), "triangles": rep["verify"]["triangles"], "textures": len(rep.get("textures", [])),
                        "asset_id": a["id"] if a else None, "created": born(d), "updated": (d / "report.json").stat().st_mtime, "game": game_ready(rep)["status"] == "game_ready", "game_status": game_ready(rep)["status"],
                        "faces": topo.get("faces"), "quads": topo.get("quads"), "quad_ratio": topo.get("quad_ratio"),
                        "preview": (d / "preview.png").is_file(), "preview_wire": (d / "preview_wire.png").is_file(),
                        "reference_file": next((x.name for x in d.glob("reference.*")), None), "options": rep.get("options")})
    return out


@app.get("/api/3d/builds")
def model_builds():
    """What is not (yet) a model: 3D builds queued or running (their real stage, phase, progress, heartbeat), and failed builds of
    the last 3 days with their error (from the staging/.failed folders and older failed folders in the library)."""
    now = time.time()
    active = []
    for j in sorted(jobs._jobs.values(), key=lambda x: x["created"]):
        p = j.get("params") or {}
        if j["status"] not in ("queued", "running") or not (j["kind"] in jobs.THREE_D_KINDS or p.get("op") == "assemble"):
            continue
        stages = j.get("stages") or []
        i = j.get("stage") or 0
        active.append({"job": j["id"], "kind": j["kind"], "status": j["status"], "phase": jobs.phase(j), "name": p.get("name") or p.get("prompt", "")[:60],
                       "rebuild_of": p.get("name") if j["kind"] in ("retopo3d", "edit3d", "components3d") else None,
                       "stage": stages[i] if 0 <= i < len(stages) else None, "stage_index": i, "stages": stages,
                       "progress": j.get("progress"), "message": j.get("message"), "created": j["created"], "started": j.get("started"),
                       "heartbeat": j.get("last_event") or j.get("started"),
                       "elapsed": round(now - (j.get("started") or j["created"]), 1), "recover_of": p.get("recover_of")})
    failed, seen = [], set()
    rows = db.list_jobs(300)
    newer = {(x.get("params") or {}).get("retry_of") for x in rows if x["status"] in ("done", "queued", "running")}
    built_later: dict = {}   # model name -> when a later build of the same name finished
    for x in rows:
        if x["status"] == "done" and x["kind"] in ("model3d", "prompt3d"):
            n = (x.get("params") or {}).get("name")
            built_later[n] = max(built_later.get(n, 0), x["created"])
    for d in rows:
        p = d.get("params") or {}
        if d["status"] != "error" or d["kind"] not in ("model3d", "prompt3d") or now - (d.get("finished") or d["created"]) > 3 * 86400:
            continue
        if d["id"] in newer or built_later.get(p.get("name"), 0) > d["created"]:
            continue   # retried, recovered or built again since
        kept = next((str(x) for x in (jobs.failed_root() / d["id"]).glob("*")), None) if (jobs.failed_root() / d["id"]).is_dir() else None
        failed.append({"job": d["id"], "kind": d["kind"], "name": p.get("name") or p.get("prompt", "")[:60], "error": d.get("error"),
                       "finished": d.get("finished"), "kept_in": kept, "can_recover": bool(d["kind"] == "model3d" and jobs.find_raw(d))})
        seen.add(p.get("name"))
    for dd in (x for x in C.MODELS3D.iterdir() if x.is_dir() and not x.name.startswith(".")):
        try:
            rep = json.loads((dd / "report.json").read_text(encoding="utf-8")) if (dd / "report.json").is_file() else {}
        except ValueError:
            rep = {}
        fc = rep.get("final_check") or {}
        if fc.get("ok") is False and dd.name not in seen:
            failed.append({"job": None, "kind": "model3d", "name": dd.name, "error": "failed its final check: " + "; ".join(fc.get("problems") or []),
                           "finished": fc.get("time"), "kept_in": str(dd), "can_recover": False})
    return {"active": active, "failed": failed}


@app.get("/api/3d/{name}/usage")
def model3d_usage(name: str):
    if not re.fullmatch(r"[a-z0-9_]+", name):
        raise HTTPException(400, "bad model name")
    busy = [jobs.public(j) for j in jobs._jobs.values() if j["status"] in ("queued", "running") and (j.get("params") or {}).get("name") == name]
    return {"name": name, "used_by": store.model_usage(name), "busy": busy}


def game_ready(rep: dict) -> dict:
    """GAME READY only when the model passed every check that was run on it; otherwise NEEDS IMPROVEMENT with the failed checks.
    (Until 19 Nov 2026 the label only meant 'a game mesh was built', which a collapsed model also had.)"""
    if not rep.get("retopo"):
        return {"status": "high_poly", "failed": ["no game mesh yet (raw generator mesh)"], "checks": {}}
    fc = rep.get("final_check") or {}
    h = (rep.get("verify") or {}).get("health") or {}
    # the exact check on the authored parts (rebuild / assembly step) wins over the one on the re-imported GLB, which splits
    # vertices at UV seams and rounds positions (on thin parts no weld tolerance gets both right)
    iso = ((rep.get("retopo") or {}).get("isolation") if (rep.get("retopo") or {}).get("isolation", {}).get("parts") else None) or h.get("isolation") or {}
    uv = (rep.get("retopo") or {}).get("uv_texture_checks") or {}
    checks, failed = {}, []

    def chk(name, ok, why):
        checks[name] = ok
        if ok is False:
            failed.append(why)
    chk("final check", fc.get("ok") if fc else None, "final check failed: " + "; ".join(fc.get("problems", [])) if fc else "")
    chk("finite, non-collapsed geometry", (not h.get("nonfinite_vertices") and not h.get("degenerate_objects")) if h else None,
        f"collapsed or non-finite geometry: {h.get('degenerate_objects')}")
    if iso.get("parts"):
        nonman = sum(p.get("non_manifold_edges", 0) for p in iso["parts"])
        chk("no non-manifold edges", nonman == 0, f"{nonman} non-manifold edges")
        if iso.get("total_parts", 0) > 1:
            chk("independent closed parts", iso.get("kind") == "independent closed parts",
                f"parts are {iso.get('kind')} ({iso.get('closed_parts')}/{iso.get('total_parts')} closed): {iso.get('note')}")
    chk("UV and texture checks", uv.get("verdict") != "failed" if uv else None, "UV / texture checks failed: " + "; ".join(uv.get("reasons", [])))
    unknown = [k for k, v in checks.items() if v is None]
    status = "needs_improvement" if failed else ("game_ready" if not unknown else "not_checked")
    return {"status": status, "failed": failed, "checks": checks, "not_checked": unknown}

@app.get("/api/3d/{name}")
def model3d_info(name: str):
    d = _model_dir(name)
    rep = json.loads((d / "report.json").read_text(encoding="utf-8"))
    a = next((x for x in db.list_assets("model3d", 500) if x["path"] == str(d / "model.glb")), None)
    ref = next((p.name for p in d.glob("reference.*")), None)
    files = {k: f for k, f in (("glb", "model.glb"), ("fbx", "model.fbx"), ("obj", "model.obj"), ("highpoly", "highpoly.glb"), ("edges", "edges.bin"),
                                 ("preview", "preview.png"), ("preview_wire", "preview_wire.png"), ("stl", "model.stl"), ("blend", "model.blend"),
                                 ("unity_fbx", "model_unity.fbx"), ("uv_edges", "uv_edges.bin"), ("parts_sheet", "parts_sheet.png"),
                                 ("lod1", "lods/model_LOD1.glb"), ("lod2", "lods/model_LOD2.glb"), ("collision", "collision/model_collision.glb"))
             if (d / f).is_file()}
    hist = sorted(x.name for x in (d / "history").iterdir() if x.is_dir()) if (d / "history").is_dir() else []
    pics = sorted(x.name for x in d.glob("blender_view*.png"))
    if pics:
        files["blender_view"] = pics[-1]
    busy = next((j for j in jobs._jobs.values() if j["status"] in ("queued", "running") and (j.get("params") or {}).get("name") == name
                 and j["kind"] in ("retopo3d", "edit3d", "components3d")), None)
    rep["build_state"] = {"failed_final_check": (rep.get("final_check") or {}).get("ok") is False,
                          "problems": (rep.get("final_check") or {}).get("problems") or [],
                          "busy": {"job": busy["id"], "kind": busy["kind"], "status": busy["status"], "phase": jobs.phase(busy),
                                   "message": busy.get("message"), "progress": busy.get("progress")} if busy else None}
    return {**rep, "game_ready": game_ready(rep), "asset_id": a["id"] if a else None, "reference_file": ref, "glb_exists": True,
            "glb_bytes": (d / "model.glb").stat().st_size, "dir": str(d), "files": files, "history": len(hist),
            "unity_check_running": studio.check_running(name), "blender_session": studio.blender_session(name)}


class Reprocess(BaseModel):
    smooth: int = jobs.DEFAULT_SMOOTH


@app.post("/api/3d/{name}/reprocess")
async def model3d_reprocess(name: str, b: Reprocess):
    """Re-run the 3D Engine stage on the untouched Davency mesh (source/comfyui_original.glb) with a different smoothing strength."""
    from . import blender as bl
    d = _model_dir(name)
    src = d / "source" / "comfyui_original.glb"
    if not src.is_file():
        raise HTTPException(404, "the original Davency mesh is missing, cannot reprocess")
    smooth = max(0, min(3, b.smooth))  # level 0-3
    if json.loads((d / "report.json").read_text(encoding="utf-8")).get("retopo"):
        raise HTTPException(409, "this is a game-ready model; use Rebuild (POST /api/3d/{name}/rebuild) instead")
    rep = await bl.process(str(src), str(d), smooth)
    ver = await bl.verify(str(d / "model.glb"))
    if ver["vertices"] <= 0:
        raise HTTPException(500, "reprocessed GLB has no geometry")
    meta = json.loads((d / "report.json").read_text(encoding="utf-8"))
    meta.update({"report": rep, "verify": ver, "textures": [t for t in rep.get("textures", []) if (d / t["file"]).is_file()]})
    (d / "report.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return model3d_info(name)


@app.get("/api/3d/{name}/glb")
def model3d_glb(name: str, download: bool = False):
    d = _model_dir(name)
    return FileResponse(d / "model.glb", media_type="model/gltf-binary", filename="model.glb" if download else None)


@app.get("/api/3d/{name}/file/{rel:path}")
def model3d_file(name: str, rel: str):
    d = _model_dir(name).resolve()
    p = (d / rel).resolve()
    if d not in p.parents or not p.is_file():
        raise HTTPException(404, "file not found")
    return FileResponse(p)


class Rebuild(BaseModel):
    budget: str = "medium"
    tex: int = 2048
    smooth: int = jobs.DEFAULT_SMOOTH
    normal: bool = True
    colors: str = "auto"
    parts: str = "auto"
    faces: int | None = None   # an exact face budget (adaptive density of assembled parts) instead of a named budget


@app.post("/api/3d/{name}/rebuild")
async def model3d_rebuild(name: str, b: Rebuild):
    """Rebuild an existing model as a game-ready quad mesh with new options (runs as a queued job)."""
    d = _model_dir(name)
    if not (d / "source" / "comfyui_original.glb").is_file():
        raise HTTPException(404, "the original mesh is missing, so this model cannot be rebuilt")
    from . import blender as bl
    if b.budget not in bl.POLY_BUDGETS:
        raise HTTPException(400, "budget must be one of " + ", ".join(bl.POLY_BUDGETS))
    j = jobs.new_job("retopo3d", {"name": d.name, "budget": b.budget, "tex": max(512, min(8192, b.tex)), "smooth": max(0, min(3, b.smooth)),
                                  "normal": b.normal, "colors": b.colors if b.colors in ("auto", "picture", "generator") else "auto",
                                  "parts": "off" if b.parts == "off" else "auto", **({"faces": max(300, min(200000, int(b.faces)))} if b.faces else {})})
    await jobs.enqueue(j)
    return jobs.public(j)


@app.get("/api/3d/{name}/preview")
async def model3d_preview(name: str, style: str = "textured"):
    """Picture of the model for the library grid (rendered once by the 3D Engine, then cached)."""
    from . import blender as bl
    d = _model_dir(name)
    f = d / ("preview_wire.png" if style == "wire" else "preview.png")
    if not f.is_file():
        try:
            src = d / "model.obj" if style == "wire" and (d / "model.obj").is_file() else d / "model.glb"
            await bl.wire(str(src), str(f), 512, "wire" if style == "wire" else "textured")
        except Exception as e:
            raise HTTPException(500, f"preview failed: {e}")
    return FileResponse(f, media_type="image/png", headers={"Cache-Control": "no-cache"})


@app.get("/api/3d/{name}/package.zip")
def model3d_package(name: str):
    """Everything a game engine needs: FBX and OBJ (quads), GLB, baked textures and the reference picture."""
    d = _model_dir(name)
    picks = ([d / f for f in ("model.fbx", "model.obj", "model.mtl", "model.glb", "model.stl", "model.blend")] + sorted((d / "textures").glob("*.png"))
             + sorted((d / "lods").glob("*.*")) + sorted((d / "collision").glob("*.*")) + sorted(d.glob("reference.*")))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in picks:
            if f.is_file():
                z.write(f, str(f.relative_to(d)).replace("\\", "/"))
    return Response(content=buf.getvalue(), media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}_game.zip"'})


class Edit3D(BaseModel):
    rename: dict[str, str] = {}
    transforms: dict[str, dict] = {}   # part -> {position: [x,y,z], quaternion: [x,y,z,w], scale: [x,y,z]} in glTF axes, relative to the root
    pivots: dict[str, list[float]] = {}  # part -> new pivot point [x,y,z] (glTF axes, model frame)
    height_m: float | None = None       # scale the whole model to this real height
    root_pivot: str | None = None       # "bottom" | "center": where the model's origin sits


class Components3D(BaseModel):
    names: list[str] | None = None     # component names; empty = the All Sides project's component list
    object: str | None = None


@app.post("/api/3d/{name}/components")
async def model3d_components(name: str, b: Components3D):
    """Cut a whole model (built from approved views) into its named components: every component keeps the scale, orientation and attachment
    it has in the whole object (queued job, undoable like an edit)."""
    from . import components
    from .projectmemory import memory as _pm
    d = _model_dir(name)
    names, obj = list(b.names or []), b.object or ""
    if not names:
        meta = json.loads((d / "report.json").read_text(encoding="utf-8")) if (d / "report.json").is_file() else {}
        pid = (meta.get("options") or {}).get("allsides_project") or meta.get("allsides_project")
        if not pid:   # the model's build job records the All Sides project
            jb = next((x for x in db.list_jobs(3000) if x["kind"] == "model3d" and (x.get("result") or {}).get("model", {}).get("name") == d.name), None)
            pid = ((jb or {}).get("params") or {}).get("allsides_project")
        st = (_pm.get(pid) or {}).get("state") or {} if pid else {}
        names = [c.get("name") for c in st.get("components") or [] if c.get("name")]
        obj = obj or st.get("prompt") or st.get("object") or ""
    try:
        j = await components.start(d.name, names, obj or d.name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"job": j}


@app.post("/api/3d/{name}/edit")
async def model3d_edit(name: str, b: Edit3D):
    """Apply part edits from the 3D page to the editable scene and export every format again (queued job, no re-bake)."""
    d = _model_dir(name)
    if not (d / "model.blend").is_file():
        raise HTTPException(409, "this model has no editable scene yet; rebuild it once (Modify > Rebuild)")
    if b.height_m is not None and not (0.005 <= b.height_m <= 500):
        raise HTTPException(400, "height_m must be between 0.005 and 500")
    if b.root_pivot not in (None, "bottom", "center"):
        raise HTTPException(400, "root_pivot must be bottom or center")
    for t in b.transforms.values():
        for k, n in (("position", 3), ("quaternion", 4), ("scale", 3)):
            v = t.get(k)
            if v is not None and (not isinstance(v, list) or len(v) != n or not all(isinstance(x, (int, float)) for x in v)):
                raise HTTPException(400, f"{k} must be a list of {n} numbers")
    edits = {k: v for k, v in b.model_dump().items() if v not in (None, {}, [])}
    if not edits:
        raise HTTPException(400, "nothing to apply")
    j = jobs.new_job("edit3d", {"name": d.name, "edits": edits})
    await jobs.enqueue(j)
    return jobs.public(j)


@app.post("/api/3d/{name}/undo")
async def model3d_undo(name: str):
    """Go back to the version before the last applied edit (history/ keeps the last 10)."""
    d = _model_dir(name)
    if not (d / "history").is_dir() or not any(x.is_dir() for x in (d / "history").iterdir()):
        raise HTTPException(409, "there is no earlier version to go back to")
    j = jobs.new_job("edit3d", {"name": d.name, "undo": True})
    await jobs.enqueue(j)
    return jobs.public(j)


@app.get("/api/3d/{name}/unity/{pipeline}.unitypackage")
def model3d_unity(name: str, pipeline: str):
    """Unity package for URP or HDRP: the Unity FBX (parts as LOD0, LOD1, LOD2, convex colliders), Lit material, packed maps, import script."""
    from . import unitypkg
    d = _model_dir(name)
    if pipeline not in unitypkg.PIPELINES:
        raise HTTPException(400, "pipeline must be urp or hdrp")
    try:
        data, _summary = unitypkg.build(d, pipeline)
    except FileNotFoundError as e:
        raise HTTPException(409, str(e))
    return Response(content=data, media_type="application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="{name}_{pipeline.upper()}.unitypackage"'})


class UnityCheck(BaseModel):
    pipeline: str = "urp"


@app.post("/api/3d/{name}/unity-check")
async def model3d_unity_check(name: str, b: UnityCheck):
    """Import this model's Unity package into a throwaway Unity project (headless, never one of your projects) and record what Unity
    made of it in report.json -> unity_checks. Runs in the background; poll GET /api/3d/{name}."""
    from . import unitypkg, unityverify
    d = _model_dir(name)
    if b.pipeline not in unitypkg.PIPELINES:
        raise HTTPException(400, "pipeline must be urp or hdrp")
    if b.pipeline not in unityverify.combos():
        raise HTTPException(409, f"no installed Unity editor with {unityverify.PKG[b.pipeline]} was found in your Unity projects")
    if not (d / "model_unity.fbx").is_file():
        raise HTTPException(409, "this model has no Unity FBX yet; rebuild it once (Modify > Rebuild)")
    return {"state": studio.start_unity_check(name, b.pipeline)}


@app.get("/api/unity/projects")
def unity_projects():
    """Your Unity projects (Unity Hub's list): editor, render pipeline, whether Unity has it open, whether MCP for Unity is in it."""
    return studio.unity_projects()


class UnityInstall(BaseModel):
    project: str
    pipeline: str | None = None


def _plan_or_400(name: str, b: UnityInstall) -> dict:
    _model_dir(name)
    try:
        return studio.plan_install(name, b.project, b.pipeline)
    except (ValueError, FileNotFoundError) as e:
        raise HTTPException(400, str(e))


@app.post("/api/3d/{name}/unity/plan")
def model3d_unity_plan(name: str, b: UnityInstall):
    """What Install would write into the project and which existing files it would replace (they are backed up first)."""
    plan = _plan_or_400(name, b)
    return {k: v for k, v in plan.items() if not k.startswith("_")}


@app.post("/api/3d/{name}/unity/install")
async def model3d_unity_install(name: str, b: UnityInstall):
    """Write the model's Unity package into a project you chose (you pressed Install), then check it (files, C# compile, Unity via MCP)."""
    _plan_or_400(name, b)
    return await studio.install_unity(name, b.project, b.pipeline)


@app.post("/api/3d/{name}/unity/uninstall")
def model3d_unity_uninstall(name: str, b: UnityInstall):
    """Remove what Install wrote and put back the files it replaced."""
    _model_dir(name)
    try:
        return studio.uninstall_unity(name, b.project)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))


@app.post("/api/3d/{name}/blender/open")
async def model3d_blender_open(name: str):
    """Open the model's editable scene in Blender (your window) and check it through the Blender MCP server."""
    d = _model_dir(name)
    if not (d / "model.blend").is_file():
        raise HTTPException(409, "this model has no editable scene yet; rebuild it once (Modify > Rebuild)")
    try:
        return await studio.open_in_blender(name)
    except (RuntimeError, FileNotFoundError) as e:
        raise HTTPException(409, str(e))


@app.post("/api/3d/{name}/blender/reexport")
async def model3d_blender_reexport(name: str):
    """Export every format again from model.blend as you saved it in Blender (a queued 3D Engine job)."""
    d = _model_dir(name)
    if not (d / "model.blend").is_file():
        raise HTTPException(409, "this model has no editable scene")
    j = jobs.new_job("edit3d", {"name": d.name, "reexport": True})
    await jobs.enqueue(j)
    return jobs.public(j)


# ------------------------------------------------------------------ integrations (every tool God's Eye can use, and every MCP server)
@app.get("/api/integrations")
async def integrations_status():
    return await integrations.all_status()


@app.post("/api/integrations/mcp/{sid}/tools")
async def integrations_tools(sid: str):
    """Connect to one MCP server and list its tools live (it is stopped again unless something else had started it)."""
    if not any(s["id"] == sid for s in mcptools.discover()):
        raise HTTPException(404, "MCP server not configured")
    return await asyncio.to_thread(integrations.list_tools, sid)


class OwnMcp(BaseModel):
    name: str
    command: str | None = None
    args: list[str] = []
    url: str | None = None
    env: dict = {}


@app.post("/api/integrations/mcp")
def integrations_add(b: OwnMcp):
    """Add an MCP server to God's Eye's own list (config/mcp.json). Other apps' configuration files are never changed."""
    if not re.fullmatch(r"[A-Za-z0-9_. -]{1,40}", b.name):
        raise HTTPException(400, "name: letters, digits, space, dot, dash, underscore (max 40)")
    if bool(b.command) == bool(b.url):
        raise HTTPException(400, "give either a command (stdio server) or a url (HTTP server)")
    if b.url and not re.match(r"https?://(127\.0\.0\.1|localhost)(:\d+)?/", b.url):
        raise HTTPException(400, "only local HTTP servers (127.0.0.1 / localhost) can be added")
    mcptools.save_own(b.name, {"url": b.url} if b.url else {"command": b.command, "args": b.args, "env": {str(k): str(v) for k, v in b.env.items()}})
    return integrations.servers()


@app.delete("/api/integrations/mcp/{name}")
def integrations_remove(name: str):
    if name not in mcptools.own_servers():
        raise HTTPException(404, "only servers added in God's Eye can be removed here")
    sid = next((s["id"] for s in mcptools.discover() if s["name"] == name and s["source"] == "God's Eye"), None)
    if sid:
        mcptools.stop(sid)
    mcptools.save_own(name, None)
    return integrations.servers()


# ------------------------------------------------------------------ 3D Reference Studio (reference -> six views -> parts -> 3D)
class RsFields(BaseModel):
    name: str | None = None
    prompt: str | None = None
    category: str | None = None
    style: str | None = None
    materials: str | None = None
    details: str | None = None
    angle: str | None = None
    refs: list[str] | None = None


class RsStep(BaseModel):
    op: str                                 # main | views | parts | part | part_edit
    views: list[str] | None = None
    only_missing: bool = False
    part: str | None = None
    use_upload: bool = False
    draw: bool = True
    request: str | None = None              # part_edit: what to change in the part picture


class RsChoice(BaseModel):
    slot: str                               # main | view | part
    key: str | None = None
    version: int | None = None
    approved: bool | None = None


class RsModel(BaseModel):
    source: str                             # views | reference | part:<id>
    budget: str = "medium"
    tex: int = 2048
    parts: str = "auto"
    deliver: dict = {}


def _rs(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except KeyError as e:
        raise HTTPException(404, str(e).strip("'"))
    except (ValueError, StopIteration) as e:
        raise HTTPException(400, str(e) or "not found")


@app.get("/api/refstudio/projects")
def rs_projects():
    return refstudio.projects()


@app.post("/api/refstudio/projects")
def rs_create(f: RsFields):
    return refstudio.public(refstudio.create(f.model_dump(exclude_none=True)))


@app.get("/api/refstudio/projects/{pid}")
def rs_get(pid: str):
    return refstudio.public(_rs(refstudio.load, pid))


@app.patch("/api/refstudio/projects/{pid}")
def rs_update(pid: str, f: RsFields):
    return refstudio.public(_rs(refstudio.set_fields, pid, f.model_dump(exclude_none=True)))


@app.post("/api/refstudio/projects/{pid}/run")
async def rs_run(pid: str, s: RsStep):
    if s.op not in refstudio.STAGES or s.op in ("compare", "assemble"):
        raise HTTPException(400, "unknown step")
    if s.views and any(v not in refstudio.VIEWS6 for v in s.views):
        raise HTTPException(400, "unknown view")
    try:
        kw = {k: v for k, v in s.model_dump().items() if k != "op" and v not in (None, False)}
        if s.op == "parts":
            kw["draw"] = s.draw
        j = await refstudio.start(pid, s.op, **kw)
    except KeyError as e:
        raise HTTPException(404, str(e).strip("'"))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except store.StorageFull as e:
        raise HTTPException(507, str(e))
    return {"job": jobs.public(j), "project": refstudio.public(refstudio.load(pid))}


@app.post("/api/refstudio/projects/{pid}/choose")
def rs_choose(pid: str, c: RsChoice):
    if c.slot not in ("main", "view", "part"):
        raise HTTPException(400, "unknown slot")
    return refstudio.public(_rs(refstudio.choose, pid, c.slot, c.key, c.version, c.approved))


@app.post("/api/refstudio/projects/{pid}/parts")
def rs_add_part(pid: str, body: dict):
    return refstudio.public(_rs(refstudio.add_part, pid, str(body.get("name") or "")))


@app.patch("/api/refstudio/projects/{pid}/parts/{part}")
def rs_rename_part(pid: str, part: str, body: dict):
    return refstudio.public(_rs(refstudio.rename_part, pid, part, str(body.get("name") or "")))


@app.delete("/api/refstudio/projects/{pid}/parts/{part}")
def rs_remove_part(pid: str, part: str):
    return refstudio.public(_rs(refstudio.remove_part, pid, part))


@app.post("/api/refstudio/projects/{pid}/model")
async def rs_model(pid: str, m: RsModel):
    try:
        j = await refstudio.start_model(pid, m.source, m.model_dump())
    except KeyError as e:
        raise HTTPException(404, str(e).strip("'"))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except store.StorageFull as e:
        raise HTTPException(507, str(e))
    return {"job": jobs.public(j), "project": refstudio.public(refstudio.load(pid))}


@app.post("/api/refstudio/projects/{pid}/part-meshes")
async def rs_part_meshes(pid: str, body: dict):
    try:
        js = await refstudio.start_part_meshes(pid, {"budget": body.get("budget", "medium"), "tex": int(body.get("tex", 2048))})
    except KeyError as e:
        raise HTTPException(404, str(e).strip("'"))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"jobs": [jobs.public(j) for j in js], "project": refstudio.public(refstudio.load(pid))}


@app.post("/api/refstudio/projects/{pid}/assemble")
async def rs_assemble(pid: str, body: dict):
    try:
        j = await refstudio.start_assemble(pid, body)
    except KeyError as e:
        raise HTTPException(404, str(e).strip("'"))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"job": jobs.public(j), "project": refstudio.public(refstudio.load(pid))}


@app.post("/api/refstudio/projects/{pid}/compare")
async def rs_compare(pid: str, body: dict):
    try:
        j = await refstudio.start_compare(pid, str(body.get("model") or ""))
    except KeyError as e:
        raise HTTPException(404, str(e).strip("'"))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"job": jobs.public(j), "project": refstudio.public(refstudio.load(pid))}


# ------------------------------------------------------------------ Export Studio (Unity URP / HDRP, Unreal Engine 5, FBX/GLB/glTF/OBJ/USD)
@app.get("/api/3d/{name}/export-studio")
def es_runs(name: str):
    _model_dir(name)
    ue = exportstudio.unreal_editor()
    return {"targets": exportstudio.TARGETS, "formats": exportstudio.FORMATS, "tex_sizes": exportstudio.TEX_SIZES,
            "unreal": str(ue) if ue else None, "unity": sorted(unityverify.combos()),
            "runs": exportstudio.runs(name),
            "running": [jobs.public(j) for j in jobs._jobs.values() if j["kind"] == "export" and j["params"].get("model") == name and j["status"] in ("queued", "running")]}


@app.post("/api/3d/{name}/export-studio")
async def es_start(name: str, body: dict):
    _model_dir(name)
    try:
        j = await exportstudio.start(name, body)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except store.StorageFull as e:
        raise HTTPException(507, str(e))
    return jobs.public(j)


@app.get("/api/3d/{name}/export-studio/{run}/zip")
def es_zip(name: str, run: str):
    _model_dir(name)
    if not re.fullmatch(r"[0-9]{8}-[0-9]{6}_[a-z0-9_]+", run):
        raise HTTPException(400, "bad export name")
    d = exportstudio.ROOT / name / run
    z = next(d.glob("*.zip"), None) if d.is_dir() else None
    if not z:
        raise HTTPException(404, "export not found")
    return FileResponse(z, media_type="application/zip", filename=z.name)


@app.get("/api/queue")
def queue_state():
    return {"paused": jobs.PAUSED["v"], "queued": sum(1 for j in jobs._jobs.values() if j["status"] == "queued")}


@app.post("/api/queue/{action}")
def queue_pause(action: str):
    if action not in ("pause", "resume"):
        raise HTTPException(400, "pause or resume")
    jobs.PAUSED["v"] = action == "pause"
    return queue_state()


# ------------------------------------------------------------------ All Sides (3D Generate menu)
class AsCreate(BaseModel):
    asset_id: str
    prompt: str = ""
    name: str = ""
    original_view: str = "auto"
    use_original: bool = True
    settings: dict = {}


class AsFields(BaseModel):
    name: str | None = None
    prompt: str | None = None
    original_view: str | None = None
    use_original: bool | None = None
    settings: dict | None = None
    components: list | None = None


class AsRun(BaseModel):
    settings: dict = {}
    only_missing: bool = False
    views: list[str] | None = None


class AsCorrect(BaseModel):
    request: str
    settings: dict = {}
    mode: str = "fix"


class AsView(BaseModel):
    image_id: str | None = None
    asset_id: str | None = None
    note: str = ""


async def _ras(co):
    try:
        return await co
    except KeyError as e:
        raise HTTPException(404, str(e).strip("'"))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/quality-modes")
def quality_modes_get():
    from . import quality_modes
    return quality_modes.describe()


class QualityIn(BaseModel):
    mode: str


@app.post("/api/quality-modes")
def quality_modes_set(b: QualityIn):
    from . import quality_modes
    if b.mode not in quality_modes.MODES:
        raise HTTPException(400, "mode must be fast, high or ultra")
    C.save_settings({**C.get_settings(), "quality_mode": b.mode}) if hasattr(C, "save_settings") else None
    return quality_modes.describe()


@app.get("/api/allsides/settings")
def as_settings():
    eng = projectmemory.modelconfig.default_engine()
    return {**projectmemory.modelconfig.SPECS[eng], "key": eng, "engines": projectmemory.modelconfig.engines()}


@app.get("/api/allsides/projects")
def as_projects():
    return allsides.projects()


@app.post("/api/allsides/projects")
def as_create(b: AsCreate):
    return _rs(allsides.create, b.asset_id, b.prompt, b.name, b.original_view, b.use_original, b.settings)


@app.get("/api/allsides/projects/{pid}")
def as_get(pid: str):
    return _rs(allsides.view, pid)


@app.patch("/api/allsides/projects/{pid}")
def as_fields(pid: str, b: AsFields):
    return _rs(allsides.set_fields, pid, **b.model_dump(exclude_none=True))


@app.post("/api/allsides/projects/{pid}/generate")
async def as_generate(pid: str, b: AsRun):
    return await _ras(allsides.generate(pid, b.settings, b.only_missing, b.views))


@app.post("/api/allsides/projects/{pid}/parts-list")
async def as_parts(pid: str):
    return await _ras(allsides.refresh_parts(pid))


@app.post("/api/allsides/projects/{pid}/views/{view}/correct")
async def as_correct(pid: str, view: str, b: AsCorrect):
    return await _ras(allsides.correct(pid, view, b.request, b.settings, b.mode))


@app.post("/api/allsides/projects/{pid}/views/{view}/{action}")
def as_view_action(pid: str, view: str, action: str, b: AsView):
    from .allsides import approval
    if action == "approve":
        _rs(approval.approve, pid, view, b.image_id)
    elif action == "unapprove":
        _rs(approval.unapprove, pid, view)
    elif action == "needs-correction":
        _rs(approval.needs_correction, pid, view, b.note)
    elif action == "restore":
        return _rs(allsides.restore, pid, view, b.image_id or "")
    elif action == "replace":
        return _rs(allsides.replace, pid, view, b.asset_id or "", b.note)
    else:
        raise HTTPException(400, "unknown action")
    return _rs(allsides.view, pid)


@app.post("/api/allsides/projects/{pid}/approve-all")
def as_approve_all(pid: str):
    from .allsides import approval
    _rs(approval.approve_all, pid)
    return _rs(allsides.view, pid)


@app.post("/api/allsides/projects/{pid}/model")
async def as_model(pid: str, b: dict):
    from .allsides import reconstruction
    return await _ras(reconstruction.start(pid, b or {}))


@app.post("/api/allsides/projects/{pid}/parts-route")
def as_parts_route(pid: str, main_view: str | None = None):
    from .allsides import partsroute
    d = _rs(partsroute.link, pid, main_view)
    return {"refstudio": d["id"], "name": d.get("name")}


@app.post("/api/allsides/projects/{pid}/compare")
async def as_compare(pid: str, b: dict):
    return await _ras(allsides.compare(pid, str((b or {}).get("model") or "")))


# ------------------------------------------------------------------ project memory (chats and All Sides)
@app.get("/api/projects")
def pm_projects(kind: str | None = None):
    return projectmemory.memory.projects(kind)


@app.get("/api/projects/by-conversation/{cid}")
def pm_for_conversation(cid: str):
    if not db.get_conversation(cid):
        raise HTTPException(404, "conversation not found")
    p = projectmemory.compiler.sync_conversation(cid)
    return pm_panel(p["id"])


@app.get("/api/projects/{pid}")
def pm_panel(pid: str):
    mem = projectmemory.memory
    p = mem.get(pid)
    if not p:
        raise HTTPException(404, "project not found")
    ctrl = allsides

    def brief(i):
        return ctrl._img(i, True) if i else None
    sl = mem.slots(pid)
    return {"project": {k: p[k] for k in ("id", "name", "kind", "conversation_id", "created", "updated")}, "state": p["state"],
            "settings": p["settings"], "originals": [brief(i) for i in mem.originals(pid)],
            "latest": [brief(i) for i in reversed(mem.images(pid)[-8:]) if i["role"] != "original"],
            "approved": [brief(i) | {"slot": i["slot"]} for i in mem.approved(pid) if i["role"] != "original"],
            "slots": {k: {"status": v["status"], "current_id": v["current_id"], "approved_id": v["approved_id"]} for k, v in sl.items()},
            "instructions": mem.instructions(pid), "summary": mem.latest_summary(pid),
            "history": mem.events(pid, 200), "images_total": len(mem.images(pid)),
            "storage": str(projectmemory.projectdb.project_dir(pid)), "database": str(projectmemory.projectdb.db_path())}


class PmInstruction(BaseModel):
    text: str


@app.post("/api/projects/{pid}/instructions")
def pm_add_instruction(pid: str, b: PmInstruction):
    r = projectmemory.memory.add_instruction(pid, b.text, "user")
    if not r:
        raise HTTPException(400, "empty or already pinned")
    return r


@app.delete("/api/projects/{pid}/instructions/{iid}")
def pm_del_instruction(pid: str, iid: str):
    return {"removed": projectmemory.memory.remove_instruction(pid, iid)}


@app.post("/api/projects/{pid}/images/{iid}/accept")
def pm_accept(pid: str, iid: str):
    img = projectmemory.refimages.get(iid)
    if not img or img["project_id"] != pid:
        raise HTTPException(404, "picture not found")
    projectmemory.versions.set_slot(pid, img["slot"], current_id=iid, approved_id=iid, status="approved")
    projectmemory.memory.event(pid, "approve", f"accepted {Path(img['path']).name} (version {img['version']})", {"image": iid})
    return pm_panel(pid)


@app.get("/api/projects/{pid}/images/{iid}/lineage")
def pm_lineage(pid: str, iid: str):
    chain = projectmemory.versions.lineage(iid)
    if not chain or chain[0]["project_id"] != pid:
        raise HTTPException(404, "picture not found")
    return [allsides._img(i, True) | {"sources": i["sources"]} for i in chain]


@app.post("/api/projects/{pid}/save")
def pm_save(pid: str):
    return _rs(projectmemory.memory.save, pid)


@app.get("/api/projects/{pid}/export")
def pm_export(pid: str):
    z = _rs(projectmemory.memory.export, pid)
    return FileResponse(z, media_type="application/zip", filename=z.name)


@app.delete("/api/projects/{pid}")
def pm_delete(pid: str, delete_conversation: bool = False):
    return _rs(projectmemory.memory.delete, pid, delete_conversation)


@app.get("/api/context/presets")
async def ctx_presets(model: str, conversation_id: str | None = None):
    r = await projectmemory.context.presets(model)
    r["chosen"] = projectmemory.context.chosen(conversation_id) if conversation_id else None
    r["default_tokens"] = int(C.get_settings().get("num_ctx") or 16384)
    return r


class CtxPreset(BaseModel):
    preset: str
    model: str


@app.post("/api/conversations/{cid}/context")
async def ctx_set(cid: str, b: CtxPreset):
    if not db.get_conversation(cid):
        raise HTTPException(404, "conversation not found")
    return await _ras(projectmemory.context.set_preset(cid, b.preset, b.model))


@app.get("/api/3d/{name}/textures.zip")
def model3d_textures(name: str):
    d = _model_dir(name)
    tex = d / "textures"
    files = sorted(tex.glob("*.png")) if tex.is_dir() else []
    if not files:
        raise HTTPException(404, "this model has no separate texture files")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for f in files:
            z.write(f, f.name)
    return Response(content=buf.getvalue(), media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}_textures.zip"'})


# ------------------------------------------------------------------ chat
class ChatReq(BaseModel):
    conversation_id: str | None = None
    folder_id: str | None = None   # folder to create a new conversation in
    effort: int | None = None      # thinking effort 0-7 (Low .. King, Max = full window); remembered per chat
    message: str = ""
    model: str | None = None
    mode: str = "auto"  # auto | chat | image | video | 3d
    attachments: list[str] = []
    options: dict = {}  # aspect / count / seed for image modes
    edit_message_id: str | None = None  # user message to replace (everything after it is dropped)
    regenerate: bool = False  # re-answer the last user message
    agents: list[str] = []  # explicit cloud-agent targets (claude/codex/kimi); empty = local Demon / ComfyUI as usual
    agent_context: bool = False  # also send the last few chat messages to the agent


def _media_note(meta: dict) -> str:
    notes = []
    for m in meta.get("media", []):
        notes.append({"image": "[an image was generated and shown to the user]", "model3d": "[a 3D model was generated and shown to the user]",
                      "video": "[a video was generated]"}.get(m["type"], ""))
    return " ".join(notes)


def _b64_image(path: str) -> str:
    with Image.open(path) as im:
        im = im.convert("RGB")
        im.thumbnail((1024, 1024))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=88)
    return base64.b64encode(buf.getvalue()).decode()


def build_ollama_messages(cid: str, system: str) -> list[dict]:
    msgs = [{"role": "system", "content": system}]
    hist = [m for m in db.list_messages(cid) if m["role"] in ("user", "assistant")]
    last_user = max((i for i, m in enumerate(hist) if m["role"] == "user"), default=-1)
    for i, m in enumerate(hist):
        content = (m["content"] or "").strip()
        note = _media_note(m["meta"])
        if note:
            content = (content + " " + note).strip()
        if not content and m["role"] == "assistant":
            continue
        d = {"role": m["role"], "content": content or "(image)"}
        if m["role"] == "user" and i == last_user:
            imgs = []
            for aid in m["meta"].get("attachments", []):
                a = db.get_asset(aid)
                if a and Path(a["path"]).is_file():
                    try:
                        imgs.append(_b64_image(a["path"]))
                    except Exception:
                        pass
            if imgs:
                d["images"] = imgs
        msgs.append(d)
    return msgs


def parse_image_options(text: str, opts: dict) -> dict:
    o = {"aspect": opts.get("aspect") or None, "count": int(opts.get("count") or 0) or None, "seed": opts.get("seed")}
    t = text.lower()
    if not o["aspect"]:
        m = re.search(r"\b(21:9|16:9|9:16|4:3|3:4|3:2|2:3|1:1)\b", t)
        if m:
            o["aspect"] = m.group(1)
        elif re.search(r"\b(portrait|vertical|phone wallpaper)\b", t):
            o["aspect"] = "2:3"
        elif re.search(r"\b(landscape|widescreen|cinematic|banner|wide)\b", t):
            o["aspect"] = "16:9"
        elif re.search(r"\bsquare\b", t):
            o["aspect"] = "1:1"
    if not o["count"]:
        words = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6}
        m = re.search(r"\b(\d)\s+(variations?|versions?|images?|options|different)\b", t) or re.search(r"\b(two|three|four|five|six)\s+(variations?|versions?|images?|options|different)\b", t)
        if m:
            v = m.group(1)
            o["count"] = int(v) if v.isdigit() else words[v]
    o["aspect"] = o["aspect"] or "1:1"
    o["count"] = max(1, min(8, o["count"] or 1))
    return o


FOLLOWUP_3D = re.compile(r"^\s*(an?\s+)?(alternate|alternative|another|again|different|variation|variant|retry|redo|one more|try again|new version|other one)\b", re.I)


def followup_3d_prompt(cid: str, text: str) -> str:
    """A short follow-up such as 'alternate' or 'another one' right after a 3D request means: the same object again, a different take.
    Returns the earlier request plus that instruction; any other text is returned unchanged."""
    if len(text.split()) > 4 or not FOLLOWUP_3D.match(text):
        return text
    msgs = db.list_messages(cid)
    for i in range(len(msgs) - 1, -1, -1):
        m = msgs[i]
        if m["role"] == "assistant" and (m["meta"] or {}).get("intent") in ("3d", "model3d", "prompt3d"):
            prev = next((x["content"] for x in reversed(msgs[:i]) if x["role"] == "user" and x["content"].strip() and not FOLLOWUP_3D.match(x["content"])), None)
            if prev:
                return f"{prev.strip()} (a different variation of it: {text.strip()})"
    return text


def parse_video_options(text: str, opts: dict) -> dict:
    t = text.lower()
    o = {"resolution": opts.get("resolution") or ("720p" if re.search(r"\b(720p|hd|high quality)\b", t) else "480p"),
         "orientation": opts.get("orientation") or ("portrait" if re.search(r"\b(portrait|vertical|9:16|tiktok|reel)\b", t) else "square" if re.search(r"\bsquare\b", t) else "landscape"),
         "fps": int(opts.get("fps") or 24), "seed": opts.get("seed")}
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:s|sec|secs|second|seconds)\b", t)
    o["duration"] = float(opts.get("duration") or (m.group(1) if m else 4))
    o["duration"] = max(1.0, min(10.0 if comfy.pick("video") == "video_h3" else 8.0, o["duration"]))
    return o

def last_media(cid: str):
    """Latest generated media in this conversation: (kind, asset_id)."""
    for m in reversed(db.list_messages(cid)):
        for it in reversed(m["meta"].get("media", [])):
            if it.get("type") in ("image", "model3d"):
                return it["type"], it.get("asset_id")
        for a in reversed(m["meta"].get("attachments") or []):   # an image you attached counts as the picture being worked on
            if db.get_asset(a):
                return "image", a
    return None, None


def last_attachment(cid: str):
    """The image you most recently attached in this conversation (asset id) or None."""
    for m in reversed(db.list_messages(cid)):
        for a in reversed(m["meta"].get("attachments") or []):
            if db.get_asset(a):
                return a
    return None


async def chat_stream(req: ChatReq, request: Request):
    settings = C.get_settings()
    # ---- conversation + user message
    cid = req.conversation_id
    if cid and not db.get_conversation(cid):
        yield sse({"type": "error", "error": "conversation not found"})
        return
    if not cid:
        cid = db.create_conversation(folder_id=req.folder_id if req.folder_id and db.get_folder(req.folder_id) else None)["id"]
    if req.edit_message_id:
        db.delete_messages_from(cid, req.edit_message_id)
    if req.regenerate:
        msgs = db.list_messages(cid)
        lu = next((m for m in reversed(msgs) if m["role"] == "user"), None)
        if not lu:
            yield sse({"type": "error", "error": "nothing to regenerate"})
            return
        after = msgs[msgs.index(lu) + 1:]
        if after:
            db.delete_messages_from(cid, after[0]["id"])
        user_msg = db.get_message(lu["id"])
        text, atts = user_msg["content"], user_msg["meta"].get("attachments", [])
    else:
        text, atts = req.message.strip(), [a for a in req.attachments if db.get_asset(a)]
        if not text and not atts:
            yield sse({"type": "error", "error": "empty message"})
            return
        user_msg = db.add_message(cid, "user", text, {"attachments": atts, "mode": req.mode})
    if req.effort is not None:
        db.update_conversation(cid, effort=max(0, min(7, req.effort)))
    conv = db.get_conversation(cid)
    if conv["title"] == "New chat" and text:
        db.update_conversation(cid, title=re.sub(r"\s+", " ", text)[:48])

    lm_kind, lm_asset = last_media(cid)
    cls = intent.classify(text, req.mode, has_image_attachment=bool(atts), last_media=lm_kind)
    it = cls["intent"]
    # ---- explicit external agents only (never automatic): selector in the UI or an @claude / @codex / @kimi / @all prefix
    _cat = _aim.catalog()
    targets = [a for a in req.agents if a in _cat and a != "ollama"]
    mm = re.match(r"^\s*@(claude|codex|kimi|gemini|opencode|openai|all)\b[:,]?\s*", text, re.I)
    if mm and not targets:
        k = mm.group(1).lower()
        targets = list(agents.AGENTS) if k == "all" else [k]
        text = text[mm.end():].strip() or text
    routed = None
    if targets:
        it, cls = "agent", {"intent": "agent", "reason": "explicit request to " + ", ".join(targets)}
    elif it == "chat" and not atts:
        # Settings > AI Agent Manager: the active agent, or automatic routing / a per-task choice (pictures stay with local Demon, which sees them)
        routed = _aim_route.route(text)
        if routed["provider"] != "ollama":
            targets = [routed["provider"]]
            it, cls = "agent", {"intent": "agent", "reason": routed["reason"]}
    yield sse({"type": "meta", "conversation_id": cid, "user_message": user_msg, "intent": it, "reason": cls["reason"]})
    fid = (db.get_conversation(cid) or {}).get("folder_id")
    if not req.regenerate:
        db.log_activity(it, text, fid, cid)
    if it not in ("chat", "agent"):
        try:
            store.check_space()
        except store.StorageFull as e:
            m = db.add_message(cid, "assistant", "", {"intent": it, "error": str(e)})
            yield sse({"type": "error", "error": str(e), "message": m})
            return

    if it == "agent":
        avail = {a: await asyncio.to_thread(_aim_route.available, a) for a in targets}
        run_ids = [a for a in targets if avail[a][0]]
        skipped = [a for a in targets if a not in run_ids]
        if not run_ids:
            why = "; ".join(f"{_cat.get(a, {}).get('name', a)}: {avail[a][1]}" for a in skipped) + (
                ". Change the active agent or turn this on in Settings > AI Agent Manager." if routed else "")
            m = db.add_message(cid, "assistant", "", {"intent": it, "error": "No agent could be used - " + why})
            yield sse({"type": "error", "error": "No agent could be used - " + why, "message": m})
            return
        prompt = text
        if req.agent_context:
            hist = [x for x in db.list_messages(cid) if x["role"] in ("user", "assistant") and x["id"] != user_msg["id"] and x["content"]][-6:]
            if hist:
                prompt = "Conversation so far:\n" + "\n".join(f"{x['role']}: {x['content'][:1500]}" for x in hist) + "\n\nNew request:\n" + text
        if atts:
            prompt += "\n\n(Note: image attachments are not sent to external agents.)"
        yield sse({"type": "agent_start", "agents": [{"id": a, "name": _cat[a]["name"], "provider": _cat[a]["vendor"], "cloud": _cat[a].get("cloud") is not False,
                                                       "model": _aim.config_of(a).get("model") or None, "routed": routed} for a in run_ids]})
        q: asyncio.Queue = asyncio.Queue()
        results: dict[str, dict] = {}
        partial: dict[str, str] = {a: "" for a in run_ids}

        async def worker(aid):
            async def on_chunk(c):
                partial[aid] += c
                await q.put({"type": "agent_chunk", "agent": aid, "text": c})
            r = await _aim.run(aid, prompt, on_chunk)
            if not r.get("ok") and not partial[aid]:
                for fb in _aim_route.fallbacks(aid):   # only when "automatic fallback" is on in Settings; said in the reply
                    note = f"_{_cat[aid]['name']} failed ({(r.get('error') or '')[:160]}); automatic fallback to {_cat[fb]['name']}._\n\n"
                    await on_chunk(note)
                    r2 = await _aim.run(fb, prompt, on_chunk)
                    if r2.get("ok"):
                        r = {**r2, "text": note + r2["text"], "fallback_from": aid}
                        break
            results[aid] = r
            await q.put({"type": "agent_done", "agent": aid, "ok": results[aid]["ok"], "seconds": results[aid]["seconds"], "error": results[aid].get("error")})

        tasks = [asyncio.create_task(worker(a)) for a in run_ids]
        try:
            done = 0
            while done < len(tasks):
                ev = await q.get()
                if ev["type"] == "agent_done":
                    done += 1
                yield sse(ev)
        except (asyncio.CancelledError, GeneratorExit):
            for t in tasks:
                t.cancel()
            db.add_message(cid, "assistant", "\n\n".join(partial.values()), {"intent": it, "stopped": True})
            raise
        parts, info = [], []
        for a in run_ids:
            r = results[a]
            used = r.get("provider") or a
            body = r["text"] if r["ok"] else f"_{_cat[a]['name']} failed: {r.get('error')}_"
            parts.append(body if len(run_ids) == 1 else f"### {_cat[a]['name']}\n\n{body}")
            info.append({"id": used, "name": _cat.get(used, {}).get("name", used), "provider": _cat.get(used, {}).get("vendor"), "ok": r["ok"], "seconds": r["seconds"],
                         "error": r.get("error"), "model": r.get("model"), "cloud": _cat.get(used, {}).get("cloud") is not False,
                         "fallback_from": r.get("fallback_from"), "routed": routed})
        if skipped:
            parts.append("_Skipped: " + ", ".join(f"{_cat.get(a, {}).get('name', a)} ({avail[a][1]})" for a in skipped) + "._")
        m = db.add_message(cid, "assistant", "\n\n".join(parts), {"intent": it, "agents": info})
        yield sse({"type": "done", "message": m})
        return

    # =============== ordinary chat -> local Demon (never ComfyUI, never an external API)
    if it in ("chat",):
        st = await services.ollama_status()
        if st["state"] != "connected":
            m = db.add_message(cid, "assistant", "", {"error": st.get("error", "Demon AI is not connected"), "intent": it})
            yield sse({"type": "error", "error": st.get("error", "Demon AI is not connected"), "message": m})
            return
        names = [x["name"] for x in st["models"]]
        model = req.model or conv.get("model")
        if not model:
            try:
                model = await routing.pick_name("chat")
            except routing.RoutingError as e:
                m = db.add_message(cid, "assistant", "", {"error": str(e), "intent": it})
                yield sse({"type": "error", "error": str(e), "message": m})
                return
        if model not in names:
            m = db.add_message(cid, "assistant", "", {"error": f"Model {model} is not installed in Demon AI", "intent": it})
            yield sse({"type": "error", "error": f"Model {model} is not installed in Demon AI", "message": m})
            return
        db.update_conversation(cid, model=model)
        raw_mem = learn.memory_command(text)
        if raw_mem and not req.regenerate:
            # explicit "remember ..." / "update your memory": save it for certain instead of hoping the model calls a tool
            fact = await learn.phrase_fact(model, raw_mem)
            saved = db.add_memory(fact, "user", fid)
            where = "this folder's memory" if db.folder_md(fid) else ("this folder" if fid else "overall memory")
            db.log_activity("remember", fact, fid, cid)
            m = db.add_message(cid, "assistant", "Saved.", {"model": model, "intent": "chat", "saved_memory": fact, "where": where})
            yield sse({"type": "token", "text": "Saved."})
            yield sse({"type": "done", "error": None, "message": m})
            return
        ACTIVE_CHATS[cid] = {"id": cid, "kind": "chat", "model": model, "prompt": text[:160], "started": time.time(), "tool": None}
        try:
            async for ev in qwen.run(cid, model, settings, text, it, fid, int(conv.get("effort") if conv.get("effort") is not None else 1)):
                if ev["type"] == "tool_start":
                    ACTIVE_CHATS[cid]["tool"] = ev.get("name")
                if ev["type"] in ("done", "error"):
                    yield sse(ev)
                    return
                yield sse(ev)
        finally:
            ACTIVE_CHATS.pop(cid, None)
        return

    # =============== image / edit -> ComfyUI
    if it in ("image", "edit"):
        opts = parse_image_options(text, req.options)
        task = "t2i" if it == "image" else "edit"
        ref = atts[0] if atts else lm_asset if (lm_kind == "image") else None
        if not atts and re.search("uploaded|attached|original|reference", text, re.I):
            ref = last_attachment(cid) or ref   # "the uploaded image" means the one you gave, not the last result
        if task == "edit" and not ref:
            m = db.add_message(cid, "assistant", "To edit an image I need one - attach an image or generate one first, then describe the change.", {"intent": it})
            yield sse({"type": "done", "message": m})
            return
        miss = comfy.missing(comfy.pick(task))
        if miss:
            lines = "\n".join(f"- `{x['file']}` -> `{x['folder']}` ({x['size_gb']} GB)" for x in miss)
            m = db.add_message(cid, "assistant", f"The Davency model files needed for **{comfy.REQUIRES[comfy.pick(task)]['title']}** are not installed:\n\n{lines}\n\n"
                               "I will not download anything without your approval.", {"intent": it, "missing": miss})
            yield sse({"type": "done", "message": m})
            return
        pkg, ctx_err = None, None
        if task == "edit":
            try:   # prompt compiler: the picture to edit + the original upload + the accepted version, as real pictures
                from .projectmemory import compiler
                pkg = compiler.compile_image_edit(cid, text, ref)
            except Exception as e:
                ctx_err = f"{type(e).__name__}: {e}"[:300]
        am = db.add_message(cid, "assistant", "", {"intent": it, "pending": True, "task": task,
                                                   **({"context": {k: pkg[k] for k in ("prompt", "request", "pictures", "project")}} if pkg else {}),
                                                   **({"context_error": ctx_err} if ctx_err else {})})
        guard = (" Keep everything else exactly as in the original image: the same text, fonts, lettering, logo layout, colour scheme and lighting style. "
                 "Change only what is asked.") if task == "edit" and not cls.get("angles") else ""
        jp = {"mode": task, "prompt": pkg["prompt"] if pkg and not cls.get("angles") else text + guard, "aspect": opts["aspect"],
              "count": opts["count"], "seed": opts["seed"], "asset_id": ref, "conversation_id": cid, "message_id": am["id"],
              "picture_assets": pkg["picture_assets"] if pkg else [ref]}
        if cls.get("angles") and task == "edit":
            views = ["a front view", "a left side view", "a right side view", "a view from behind"]
            jp["prompts"] = [f"Show the same subject from {v}, keep the identical design, outfit, colours and lighting. {text}" for v in views]
        job = jobs.new_job("image", jp)
        await jobs.enqueue(job)
        yield sse({"type": "assistant_message", "message": am})
        async for ev in jobs.subscribe(job["id"]):
            yield sse(ev)
        m = db.get_message(am["id"])
        txt = ""
        if job["status"] == "done":
            n = len(job["result"]["media"])
            sent = [x for x in job["result"].get("pictures_sent") or [] if x.get("picture")]
            txt = (f"Generated {n} image{'s' if n > 1 else ''} with {job['result'].get('engine') or comfy.ENGINE_NAMES.get(comfy.pick(task))} "
                   f"({job['result']['media'][0]['width']}x{job['result']['media'][0]['height']}, seed {job['result']['media'][0]['seed']})"
                   + (f" from {len(sent)} picture{'s' if len(sent) > 1 else ''}: " + ", ".join(f"Picture {x['picture']} {x['file']}" for x in sent) if sent else "") + ".")
            try:   # register the new picture in the chat's project memory (lineage: made from the pictures above)
                from .projectmemory import compiler
                compiler.sync_conversation(cid)
            except Exception:
                pass
        elif job["status"] == "error":
            txt = f"Image generation failed: {job['error']}"
        elif job["status"] == "cancelled":
            txt = "Cancelled."
        db.update_message(am["id"], content=txt)
        yield sse({"type": "done", "message": db.get_message(am["id"])})
        return

    # =============== 3D from chat: image -> 3D, or a plain description -> image -> 3D (the "Prompt -> 3D" button)
    if it == "model3d":
        refers = re.search(r"\b(this|that|it|above|previous|last|the image|the picture|reference)\b", text, re.I)
        ref = atts[0] if atts else lm_asset if (lm_kind == "image" and refers) else None
        explicit = req.mode == "3d"

        async def stream_job(kind, params, intro_ok):
            am = db.add_message(cid, "assistant", "", {"intent": it, "pending": True, "task": kind})
            job = jobs.new_job(kind, {**params, "conversation_id": cid, "message_id": am["id"]})
            await jobs.enqueue(job)
            yield sse({"type": "assistant_message", "message": am})
            async for ev in jobs.subscribe(job["id"]):
                yield sse(ev)
            if job["status"] == "done":
                txt = intro_ok(job)
            elif job["status"] == "error":
                txt = f"3D generation failed: {job['error']}"
            elif job["status"] == "cancelled":
                txt = "Cancelled."
            else:
                txt = ""
            db.update_message(am["id"], content=txt)
            yield sse({"type": "done", "message": db.get_message(am["id"])})

        dl = intent.deliver_from_text(text)
        after = ""
        if dl:
            steps = [x for x in (
                ("writes the Unity " + (dl["unity"].upper() + " package" if dl.get("unity") in ("urp", "hdrp") else "package for the pipeline of your latest Unity project")
                 + " and checks it in a throwaway Unity project (never one of yours)") if dl.get("unity") else "",
                "opens it in Blender, checking the scene through the Blender MCP server" if dl.get("blender") else "") if x]
            after = " When it is done, God's Eye " + "; then it ".join(steps) + "."

        def done_text(jb, head):
            return head + studio.handoff_text(jb["result"]["model"].get("delivered"))
        if ref:
            miss = comfy.missing("3d")
            if miss:
                m = db.add_message(cid, "assistant", "The 3D models needed are not installed: " + ", ".join(x["file"] for x in miss), {"intent": it, "missing": miss})
            elif explicit:
                async for s_ in stream_job("model3d", {"asset_id": ref, "prompt": text, "deliver": dl}, lambda jb: done_text(jb, f"Built **{jb['result']['model']['name']}** from your image: {jb['result']['model']['verify']['triangles']:,} triangles, textured GLB verified in 3D Engine.")):
                    yield s_
                return
            else:
                m = db.add_message(cid, "assistant", "I can turn this image into a textured 3D model: Demon analyses it, TRELLIS.2 + Pixal3D generate the mesh in Davency, "
                                   "and 3D Engine cleans it up and exports a GLB with textures. It takes about 6 minutes on your RTX 3090." + after,
                                   {"intent": it, "offer": {"type": "model3d", "asset_id": ref, "deliver": dl}})
        else:
            miss = comfy.missing(comfy.pick("t2i")) + comfy.missing("3d")
            text3d = followup_3d_prompt(cid, text)   # "alternate" / "another one" after a 3D request = a new take on that request
            if miss:
                m = db.add_message(cid, "assistant", "These model files are needed for prompt -> 3D: " + ", ".join(x["file"] for x in miss), {"intent": it, "missing": miss})
            elif explicit:
                async for s_ in stream_job("prompt3d", {"prompt": text3d, "candidates": int(req.options.get("candidates") or 1), "deliver": dl},
                                           lambda jb: done_text(jb, f"Built **{jb['result']['model']['name']}** from your description: image by Davency, mesh + textures by TRELLIS.2/Pixal3D, cleaned and verified in 3D Engine ({jb['result']['model']['verify']['triangles']:,} triangles).")):
                    yield s_
                return
            else:
                m = db.add_message(cid, "assistant", ("I can build this as a game-ready 3D asset: Demon writes a clean reference-image prompt, Davency draws the image, "
                                   "Demon checks it, TRELLIS.2 + Pixal3D build the mesh, and 3D Engine rebuilds it as clean quads split into named parts, bakes the PBR textures, "
                                   "checks the geometry and UVs, and exports GLB / FBX / OBJ with LODs and collision. About 8 minutes on your RTX 3090." if dl else
                                   "I can build this as a textured 3D model: Demon writes a clean reference-image prompt, Davency draws the image, "
                                   "TRELLIS.2 + Pixal3D build the mesh, and 3D Engine cleans it up and exports a GLB. About 8 minutes on your RTX 3090.") + after,
                                   {"intent": it, "offer": {"type": "prompt3d", "prompt": text3d, "deliver": dl}})
        yield sse({"type": "done", "message": m})
        return
    # =============== video (Wan 2.2) -> ComfyUI
    if it in ("video", "animate"):
        cap = comfy.capabilities()["video"]
        if not cap["available"]:
            lines = "\n".join(f"- `{x['file']}` -> `{x['folder']}` ({x['size_gb']} GB)" for x in cap["missing"])
            m = db.add_message(cid, "assistant", "The video model files are not installed:\n\n" + lines + "\n\nNothing is downloaded without your approval.", {"intent": it, "missing": cap["missing"]})
            yield sse({"type": "done", "message": m})
            return
        vopts = parse_video_options(text, req.options)
        ref = None
        if it == "animate":
            ref = atts[0] if atts else lm_asset if lm_kind == "image" else None
            if not ref:
                m = db.add_message(cid, "assistant", "To animate an image I need one: attach an image (or generate one first) and ask again.", {"intent": it})
                yield sse({"type": "done", "message": m})
                return
        am = db.add_message(cid, "assistant", "", {"intent": it, "pending": True, "task": "video"})
        job = jobs.new_job("video", {"prompt": text, "asset_id": ref, "conversation_id": cid, "message_id": am["id"], **vopts})
        await jobs.enqueue(job)
        yield sse({"type": "assistant_message", "message": am})
        async for ev in jobs.subscribe(job["id"]):
            yield sse(ev)
        txt = ""
        if job["status"] == "done":
            mi = job["result"]["media"][0]
            txt = f"Generated a {mi['duration']} s video ({mi['width']}x{mi['height']}, {mi['fps']} fps) with Wan 2.2 5B{' from your image' if ref else ''}."
        elif job["status"] == "error":
            txt = f"Video generation failed: {job['error']}"
        elif job["status"] == "cancelled":
            txt = "Cancelled."
        db.update_message(am["id"], content=txt)
        yield sse({"type": "done", "message": db.get_message(am["id"])})
        return
    # =============== inspect / export an existing 3D model (data comes from Blender's own reports)
    if it in ("inspect3d", "export3d"):
        models = models3d()
        if not models:
            m = db.add_message(cid, "assistant", "There are no generated 3D models yet. Generate one in the **3D Generator** tab first.", {"intent": it})
        else:
            info = model3d_info(models[0]["name"])
            v, rep = info["verify"], info["report"]
            if it == "inspect3d":
                txt = (f"**{info['name']}** (verified by re-importing in 3D Engine {rep['blender']}): {v['triangles']:,} triangles, {v['vertices']:,} vertices, "
                       f"{v['uv_layers']} UV map, {v['materials']} material, textures: {', '.join(t['file'] for t in info['textures']) or 'none'}. "
                       f"Dimensions {v['dimensions_m']} m. " + ("; ".join(rep.get("warnings", [])) or ""))
            else:
                txt = f"The model is already exported as GLB with embedded textures:\n\n`{info['dir']}\\model.glb` ({info['glb_bytes'] / 2**20:.1f} MB)"
            m = db.add_message(cid, "assistant", txt, {"intent": it, "media": [{"type": "model3d", "name": info["name"], "asset_id": info["asset_id"],
                               "url": f"/api/assets/{info['asset_id']}/file", "dir": info["dir"], "triangles": v["triangles"], "textures": len(info["textures"])}]})
        yield sse({"type": "done", "message": m})


@app.post("/api/chat")
async def chat(req: ChatReq, request: Request):
    return StreamingResponse(chat_stream(req, request), media_type="text/event-stream", headers=SSE_HEADERS)


# ------------------------------------------------------------------ folders (projects)
class FolderIn(BaseModel):
    name: str | None = None
    instructions: str | None = None
    project_memory: bool | None = None


@app.get("/api/folders")
def folders_list():
    return db.list_folders()


@app.post("/api/folders")
def folders_create(b: FolderIn):
    f = db.create_folder(b.name or "New folder", b.instructions or "", bool(b.project_memory))
    db.log_activity("folder", f"created folder {f['name']}", f["id"])
    return f


@app.get("/api/folders/{fid}")
def folders_get(fid: str):
    f = db.get_folder(fid)
    if not f:
        raise HTTPException(404, "folder not found")
    chats = [c for c in db.list_conversations() if c.get("folder_id") == fid]
    return {**f, "chats": chats, "memories": db.list_memories(folder_id=fid, scope="own")}


@app.get("/api/folders/{fid}/md")
def folder_md_get(fid: str):
    p = db.folder_md(fid)
    if not p:
        raise HTTPException(404, "project memory is not enabled for this folder")
    return {"path": p, "text": Path(p).read_text(encoding="utf-8-sig")}


class MdIn(BaseModel):
    text: str


@app.put("/api/folders/{fid}/md")
def folder_md_put(fid: str, b: MdIn):
    p = db.folder_md(fid)
    if not p:
        raise HTTPException(404, "project memory is not enabled for this folder")
    Path(p).write_text(b.text, encoding="utf-8")
    return {"ok": True}


@app.post("/api/folders/{fid}/reveal")
def folder_reveal(fid: str):
    p = db.folder_md(fid)
    if not p:
        raise HTTPException(404, "project memory is not enabled for this folder")
    subprocess.Popen(["explorer.exe", "/select,", str(Path(p))], creationflags=0x08000000)
    return {"ok": True}


@app.patch("/api/folders/{fid}")
def folders_update(fid: str, b: FolderIn):
    if not db.get_folder(fid):
        raise HTTPException(404, "folder not found")
    kw = {}
    if b.name is not None:
        kw["name"] = b.name.strip()[:80] or "Folder"
    if b.instructions is not None:
        kw["instructions"] = b.instructions[:8000]
    if kw:
        db.update_folder(fid, **kw)
    if b.project_memory is not None:
        db.set_project_memory(fid, b.project_memory)
    return db.get_folder(fid)


@app.delete("/api/folders/{fid}")
def folders_delete(fid: str, delete_chats: bool = False):
    if not db.get_folder(fid):
        raise HTTPException(404, "folder not found")
    db.delete_folder(fid, delete_chats)
    return {"ok": True}


# ------------------------------------------------------------------ deleting media / models
@app.delete("/api/assets/{aid}")
def asset_delete(aid: str):
    try:
        return store.delete_asset(aid)
    except KeyError:
        raise HTTPException(404, "asset not found")


@app.delete("/api/3d/{name}")
def model3d_delete(name: str):
    if not re.fullmatch(r"[a-z0-9_]+", name):
        raise HTTPException(400, "bad model name")
    if not (C.MODELS3D / name).is_dir():
        raise HTTPException(404, "model not found")
    return store.delete_model3d(name)


@app.delete("/api/ollama/models/{name:path}")
async def ollama_model_delete(name: str, confirm: str = ""):
    """Removes a language model from Demon AI (frees disk; it must be pulled again to use it). Requires confirm=<exact name>."""
    if confirm != name:
        raise HTTPException(400, "confirmation text does not match the model name")
    async with httpx.AsyncClient(timeout=60) as c:
        r = await c.request("DELETE", f"{C.OLLAMA_URL}/api/delete", json={"model": name})
    if r.status_code != 200:
        raise HTTPException(r.status_code, r.text[:300])
    qwen._layers.pop(name, None)
    return {"ok": True}


# ------------------------------------------------------------------ storage
@app.get("/api/storage")
def storage_info():
    return store.usage()


class StorageIn(BaseModel):
    limit_gb: float | None = None
    data_root: str | None = None


@app.put("/api/storage")
def storage_set(b: StorageIn):
    out = {}
    if b.limit_gb is not None:
        C.save_storage(limit_gb=max(0.0, b.limit_gb))
    if b.data_root:
        try:
            out = store.move_root(b.data_root)
        except ValueError as e:
            raise HTTPException(400, str(e))
        if out.get("moved"):
            def _restart():
                import time as _t
                _t.sleep(1.5)
                subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", C.HOST, "--port", str(C.PORT)],
                                 cwd=str(C.ROOT / "backend"), **services.hidden_kwargs())
                os._exit(0)
            threading.Thread(target=_restart, daemon=True).start()
    return {**store.usage(), **out}


@app.post("/api/storage/pick")
async def storage_pick():
    """Opens the Windows folder picker on this PC (so you can browse to a folder instead of typing the path)."""
    ps = ("Add-Type -AssemblyName System.Windows.Forms; $f=New-Object System.Windows.Forms.FolderBrowserDialog; "
          "$f.Description='Choose where God Eye stores its data'; $f.ShowNewFolderButton=$true; "
          "$t=New-Object System.Windows.Forms.Form; $t.TopMost=$true; if($f.ShowDialog($t) -eq 'OK'){ $f.SelectedPath }")

    def run():
        r = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", ps], capture_output=True, text=True, timeout=300, creationflags=0x08000000)
        return r.stdout.strip()
    path = await asyncio.to_thread(run)
    return {"path": path or None}


@app.post("/api/storage/clean-cache")
def storage_clean(hours: float = 24):
    return store.prune_cache(hours)


@app.get("/api/system")
def system_info():
    import ctypes

    class MS(ctypes.Structure):
        _fields_ = [("l", ctypes.c_ulong), ("load", ctypes.c_ulong), ("tp", ctypes.c_ulonglong), ("ap", ctypes.c_ulonglong),
                    ("tpf", ctypes.c_ulonglong), ("apf", ctypes.c_ulonglong), ("tv", ctypes.c_ulonglong), ("av", ctypes.c_ulonglong), ("x", ctypes.c_ulonglong)]
    m = MS()
    m.l = ctypes.sizeof(MS)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return {"cpu_threads": os.cpu_count(), "ram_total": m.tp, "ram_free": m.ap}


_mcp_cache = {"t": 0.0, "list": []}


@app.get("/api/system/live")
async def system_live():
    """Everything the right-hand context panel shows, measured now: CPU %, RAM, GPU, loaded models, ComfyUI memory, MCP, jobs."""
    async def ollama_ps():
        try:
            async with httpx.AsyncClient(timeout=2) as c:
                ps = (await c.get(f"{C.OLLAMA_URL}/api/ps")).json().get("models", [])
            return {"connected": True, "loaded": [{"name": m["name"], "size_gb": round(m.get("size", 0) / 2**30, 1), "vram_gb": round(m.get("size_vram", 0) / 2**30, 1),
                                                    "params": (m.get("details") or {}).get("parameter_size"), "quant": (m.get("details") or {}).get("quantization_level"),
                                                    "context": m.get("context_length"), "expires": m.get("expires_at")} for m in ps]}
        except Exception:
            return {"connected": False, "loaded": []}

    async def comfy_mem():
        try:
            async with httpx.AsyncClient(timeout=2) as c:
                d = ((await c.get(f"{C.COMFY_URL}/system_stats")).json().get("devices") or [{}])[0]
            used = (d.get("torch_vram_total", 0) - d.get("torch_vram_free", 0)) / 2**30
            return {"connected": True, "torch_vram_gb": round(max(0.0, used), 1)}
        except Exception:
            return {"connected": False}

    gpu, ol, cm = await asyncio.gather(asyncio.to_thread(services.gpu_info), ollama_ps(), comfy_mem())
    if time.time() - _mcp_cache["t"] > 30:   # config files are read at most every 30 s
        try:
            _mcp_cache["list"] = [{"id": p["id"], "name": p["name"], "running": p["running"], "transport": p["transport"]} for p in map(mcptools.public, mcptools.discover())]
        except Exception:
            _mcp_cache["list"] = []
        _mcp_cache["t"] = time.time()
    else:   # running state changes often, so refresh just that
        for s in _mcp_cache["list"]:
            srv = mcptools._servers.get(s["id"])
            s["running"] = bool(srv and srv.alive())
    live = list(jobs._jobs.values())
    return {"time": time.time(), "cpu": {"percent": sysmon.cpu_percent(), "threads": os.cpu_count()}, "ram": sysmon.ram(), "gpu": gpu,
            "ollama": ol, "comfy": cm, "mcp": _mcp_cache["list"], "gpu_processes": sysmon.gpu_processes(),
            "jobs": {"running": sum(j["status"] == "running" for j in live), "queued": sum(j["status"] == "queued" for j in live),
                     "active": [{"id": j["id"], "kind": j["kind"], "stage": (j["stages"][j["stage"]] if j.get("stages") and j.get("stage") is not None and j["stage"] < len(j["stages"]) else None),
                                 "stage_index": j.get("stage"), "stages": j.get("stages") or [], "started": j.get("started"),
                                 "label": (j.get("params") or {}).get("name") or (j.get("params") or {}).get("prompt", "")[:60] or j["kind"],
                                 "message": j.get("message"), "progress": j.get("progress"), "heartbeat": j.get("last_event") or j.get("started"),
                                 "phase": jobs.phase(j)}
                                for j in live if j["status"] == "running"]},
            "orphans": _orphan_view()}


_orphan_cache = {"t": 0.0, "v": None, "busy": False}


def _orphan_view():
    """GPU work no running God's Eye job owns, checked in the background at most every 10 s (never stopped from here)."""
    if time.time() - _orphan_cache["t"] > 10 and not _orphan_cache["busy"]:
        _orphan_cache["busy"] = True

        async def go():
            try:
                _orphan_cache["v"] = await jobs.orphans(stop=False)
            except Exception as e:  # noqa
                _orphan_cache["v"] = {"errors": [f"{type(e).__name__}: {e}"]}
            finally:
                _orphan_cache.update(t=time.time(), busy=False)
        asyncio.get_event_loop().create_task(go())
    return _orphan_cache["v"]


# ------------------------------------------------------------------ learning
class Feedback(BaseModel):
    rating: int  # 1 good, -1 bad, 0 clear


@app.post("/api/messages/{mid}/feedback")
def message_feedback(mid: str, b: Feedback):
    m = db.get_message(mid)
    if not m or m["role"] != "assistant":
        raise HTTPException(404, "message not found")
    meta = m["meta"]
    if b.rating:
        meta["feedback"] = 1 if b.rating > 0 else -1
    else:
        meta.pop("feedback", None)
    db.update_message(mid, meta=meta)
    if b.rating:
        c = db.get_conversation(m["conversation_id"]) or {}
        db.log_activity("liked" if b.rating > 0 else "disliked", m["content"][:200], c.get("folder_id"), m["conversation_id"])
    return {"ok": True, "feedback": meta.get("feedback", 0)}


@app.get("/api/learning")
def learning_info():
    s = C.get_settings()
    return {**learn.summary(), "enabled": bool(s.get("auto_learn", True)), "memory_enabled": bool(s.get("memory"))}


@app.post("/api/learning/export")
def learning_export():
    n, path = learn.export_dataset()
    return {"rows": n, "path": path}


@app.get("/api/memory/all")
def memory_all():
    folders = {f["id"]: f["name"] for f in db.list_folders()}
    return [{**m, "folder": folders.get(m["folder_id"])} for m in db.list_memories(scope="all")]


@app.exception_handler(store.StorageFull)
async def storage_full_handler(request: Request, exc: store.StorageFull):
    return JSONResponse({"detail": str(exc)}, status_code=507)


@app.exception_handler(jobs.DuplicateJob)
async def duplicate_job_handler(request: Request, exc: jobs.DuplicateJob):
    return JSONResponse({"detail": str(exc), "job": jobs.public(exc.job)}, status_code=409)


@app.exception_handler(store.ModelInUse)
async def model_in_use_handler(request: Request, exc: store.ModelInUse):
    return JSONResponse({"detail": str(exc)}, status_code=409)


# ------------------------------------------------------------------ Code tab (project folder, read, document, agents)
def _code_root(root: str):
    try:
        return workspace.check_root(root)
    except PermissionError as e:
        raise HTTPException(403, str(e))


class CodeOpen(BaseModel):
    path: str


@app.get("/api/code/recent")
def code_recent():
    return workspace.recent()


class PrefsIn(BaseModel):
    root: str
    prefs: dict


@app.get("/api/code/prefs")
def code_prefs_get(root: str):
    _code_root(root)
    return (C.get_settings().get("code_prefs") or {}).get(root.lower(), {})


@app.put("/api/code/prefs")
def code_prefs_put(b: PrefsIn):
    _code_root(b.root)
    allowed = {"agent", "model", "effort", "web", "edit", "md_auto", "panel", "mcp", "allow", "cmds", "verify"}
    allp = dict(C.get_settings().get("code_prefs") or {})
    allp[b.root.lower()] = {k: v for k, v in b.prefs.items() if k in allowed}
    C.save_settings({"code_prefs": allp})
    return allp[b.root.lower()]


class CompactIn(BaseModel):
    root: str
    history: list[dict]
    previous: str | None = None
    model: str | None = None
    md_auto: bool = True


@app.post("/api/code/compact")
async def code_compact(b: CompactIn):
    """Summarise a long Code chat so it fits the context window again (like Claude Code's /compact)."""
    r = _code_root(b.root)
    try:
        summary = await codeagent.compact(b.history, b.model, b.previous)
    except Exception as e:
        raise HTTPException(500, f"{type(e).__name__}: {e}")
    md = await asyncio.to_thread(workspace.add_summary_to_md, r, summary, True) if (b.md_auto and summary) else None
    return {"summary": summary, "md": md}


class ApproveIn(BaseModel):
    id: str
    decision: str   # once | always | deny


@app.post("/api/code/approve")
def code_approve(b: ApproveIn):
    """Answer a paused approval (edit files, run a command, use an MCP tool)."""
    if not codeagent.approval_decide(b.id, b.decision):
        raise HTTPException(404, "that request is no longer waiting")
    return {"ok": True}


@app.get("/api/code/procs")
def code_procs(root: str):
    return codeagent.procs(_code_root(root))


class ProcIn(BaseModel):
    root: str
    name: str


@app.post("/api/code/procs/stop")
def code_proc_stop(b: ProcIn):
    msg, _ = codeagent.stop_proc(_code_root(b.root), b.name)
    return {"ok": True, "message": msg}


@app.get("/api/code/mcp")
def code_mcp():
    return [mcptools.public(s) for s in mcptools.discover()]


class McpIn(BaseModel):
    id: str


@app.post("/api/code/mcp/test")
async def code_mcp_test(b: McpIn):
    """Start one MCP server and list its tools (you pressed Connect)."""
    try:
        tools = await asyncio.to_thread(lambda: mcptools.server(b.id).list_tools())
    except Exception as e:
        mcptools.stop(b.id)
        raise HTTPException(502, f"{type(e).__name__}: {e}"[:400])
    return {"ok": True, "tools": [{"name": t["name"], "description": (t.get("description") or "")[:160]} for t in tools]}


@app.post("/api/code/mcp/stop")
def code_mcp_stop(b: McpIn):
    mcptools.stop(b.id)
    return {"ok": True}


class ContextIn(BaseModel):
    root: str
    history: list[dict] = []
    summary: str | None = None
    prompt: str = ""
    edit: bool = False
    effort: int | None = 1
    web: bool | None = None
    mcp: list[str] = []
    cmds: bool = True
    model: str | None = None


@app.post("/api/code/context")
async def code_context(b: ContextIn):
    """What fills the context window right now, part by part (like Claude Code's /context)."""
    r = _code_root(b.root)
    net = bool(C.get_settings().get("internet")) if b.web is None else b.web
    mx = None
    if b.model:   # the same length the Code turn will use: the Thinking level's share of this model's best context, capped to the GPU
        mx, _ = await routing.chat_ctx(b.model, b.effort, floor=32768)
    return await asyncio.to_thread(codeagent.breakdown, r, b.history, b.summary, b.prompt, b.edit, b.effort, net, b.mcp, b.cmds, mx)


class WarmIn(BaseModel):
    model: str
    effort: int | None = 1
    code: bool = False


@app.post("/api/models/warm")
async def models_warm(b: WarmIn):
    """Load the model now at the context its next chat (or Code) message will use, so that message starts at once."""
    try:
        return await routing.warm(b.model, b.effort, 32768 if b.code else routing.LADDER_FLOOR)
    except routing.RoutingError as e:
        return {"warmed": False, "why": str(e)}


@app.get("/api/models/context")
async def models_context():
    """Best context per installed model (the Thinking slider's King) and the length each Thinking level uses."""
    try:
        return await routing.context_table()
    except routing.RoutingError as e:
        raise HTTPException(503, str(e))


@app.get("/api/code/last")
def code_last():
    return {"root": workspace.last_root()}


class SessionIn(BaseModel):
    root: str
    id: str | None = None
    messages: list


@app.put("/api/code/session")
def code_session_save(b: SessionIn):
    _code_root(b.root)
    return {"id": db.save_code_session(b.root, b.id, b.messages)}


@app.get("/api/code/session")
def code_session_get(root: str = "", id: str = ""):
    if root:
        _code_root(root)
    s = db.get_code_session(id or None, root or None)
    return s or {"id": None, "messages": []}


@app.get("/api/code/sessions")
def code_sessions(root: str):
    _code_root(root)
    return db.list_code_sessions(root)


@app.delete("/api/code/session/{sid}")
def code_session_delete(sid: str):
    db.delete_code_session(sid)
    return {"ok": True}


@app.delete("/api/code/recent")
def code_forget(path: str):
    """Remove a folder from the recent list (does not touch the folder itself)."""
    C.save_settings({"code_recent": [r for r in workspace.recent() if r.lower() != path.lower()]})
    return {"ok": True}


@app.post("/api/code/open")
def code_open(b: CodeOpen):
    try:
        info = workspace.open_root(b.path)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {**info, "scan": workspace.scan(Path(info["root"]))}


@app.post("/api/code/pick")
async def code_pick():
    """Windows folder picker for the project folder."""
    ps = ("Add-Type -AssemblyName System.Windows.Forms; $f=New-Object System.Windows.Forms.FolderBrowserDialog; "
          "$f.Description='Choose a project folder'; $f.ShowNewFolderButton=$false; "
          "$t=New-Object System.Windows.Forms.Form; $t.TopMost=$true; if($f.ShowDialog($t) -eq 'OK'){ $f.SelectedPath }")

    def run():
        r = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", ps], capture_output=True, text=True, timeout=300, creationflags=0x08000000)
        return r.stdout.strip()
    return {"path": (await asyncio.to_thread(run)) or None}


@app.get("/api/code/tree")
def code_tree(root: str, dir: str = ""):
    r = _code_root(root)
    try:
        return workspace.listdir(r, dir)
    except PermissionError as e:
        raise HTTPException(403, str(e))


@app.get("/api/code/file")
def code_file(root: str, rel: str):
    r = _code_root(root)
    try:
        return workspace.read_file(r, rel)
    except (PermissionError, FileNotFoundError) as e:
        raise HTTPException(404, str(e))


@app.get("/api/code/scan")
def code_scan(root: str):
    return workspace.scan(_code_root(root))


async def _demon_stream(system: str, user: str, ctx: int = 32768, temp: float = 0.2):
    """Yield text pieces from the local Demon model for a one-shot task."""
    st = await services.ollama_status()
    if st["state"] != "connected":
        raise HTTPException(503, st.get("error", "Demon AI is not connected"))
    try:
        model = await routing.pick_name("code")   # Code tab one-shot tasks (DEMON.md, questions) use the Programming route
    except routing.RoutingError as e:
        raise HTTPException(409, str(e))
    await jobs.gpu_prepare("llm")
    await routing.make_room(model)
    ctx, _ = await routing.num_ctx_for(model, ctx)
    payload = {"model": model, "stream": True, "think": False, "keep_alive": "10m",
               "options": {"num_ctx": ctx, "temperature": temp},
               "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    async with httpx.AsyncClient(timeout=httpx.Timeout(None, connect=10)) as client:
        async for kind, val in qwen._round(client, payload):
            if kind == "token":
                yield val
            elif kind == "error":
                raise RuntimeError(val)


DOC_SYSTEM = ("You are a senior engineer documenting a codebase. Write ONLY from the facts in the material you are given. "
              "If something is not shown there, write 'Not found in the files I read' instead of guessing. Output Markdown only, no preface.")


class CodeDoc(BaseModel):
    root: str
    name: str = "DEMON.md"


@app.post("/api/code/generate-md")
async def code_generate_md(b: CodeDoc):
    r = _code_root(b.root)
    if b.name not in workspace.DOC_NAMES:
        raise HTTPException(400, "unsupported file name")
    ctx = await asyncio.to_thread(workspace.doc_context, r)
    user = (f"Write {b.name}: the project notes that Demon (a local AI assistant) will read every time it works on this project. Sections: a title, ## Overview, ## Tech stack, ## Project structure (the key folders and what they hold), "
            f"## How to run, build and test (only commands visible in the config files), ## Conventions and important notes, ## Open questions. "
            f"Keep it under 120 lines and useful to a developer who has never seen the project.\n\n{ctx}")

    async def gen():
        text = ""
        try:
            async for piece in _demon_stream(DOC_SYSTEM, user):
                text += piece
                yield sse({"type": "token", "text": piece})
            yield sse({"type": "done", "text": text})
        except HTTPException as e:
            yield sse({"type": "error", "error": e.detail})
        except Exception as e:
            yield sse({"type": "error", "error": f"{type(e).__name__}: {e}"})
    return StreamingResponse(gen(), media_type="text/event-stream", headers=SSE_HEADERS)


class CodeSave(BaseModel):
    root: str
    name: str
    text: str
    overwrite: bool = False


@app.post("/api/code/save-md")
def code_save_md(b: CodeSave):
    r = _code_root(b.root)
    try:
        return workspace.save_doc(r, b.name, b.text, b.overwrite)
    except FileExistsError as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


class CodeAsk(BaseModel):
    root: str
    question: str


@app.post("/api/code/ask")
async def code_ask(b: CodeAsk):
    r = _code_root(b.root)
    hits = await asyncio.to_thread(workspace.find_relevant, r, b.question)
    tree = await asyncio.to_thread(workspace.tree_text, r, 2, 120)
    dm = r / "DEMON.md"   # Demon's own notes about this project, when they exist
    notes = ("PROJECT NOTES (DEMON.md):\n" + dm.read_text(encoding="utf-8", errors="replace")[:4000] + "\n\n") if dm.is_file() else ""
    material = notes + f"PROJECT FOLDER: {r.name}\n\nFILE TREE (top levels):\n{tree}\n\n" + "\n\n".join(f"--- {h['rel']} ---\n{h['snippet']}" for h in hits)
    user = f"Question about this project:\n{b.question}\n\nMaterial from the project:\n{material}"
    sys_p = ("You answer questions about a software project using only the material provided. Cite the file paths you used. "
             "If the material does not contain the answer, say what is missing and which files to look at, instead of guessing.")

    async def gen():
        yield sse({"type": "files", "files": [h["rel"] for h in hits]})
        try:
            async for piece in _demon_stream(sys_p, user, ctx=24576, temp=0.3):
                yield sse({"type": "token", "text": piece})
            yield sse({"type": "done"})
        except HTTPException as e:
            yield sse({"type": "error", "error": e.detail})
        except Exception as e:
            yield sse({"type": "error", "error": f"{type(e).__name__}: {e}"})
    return StreamingResponse(gen(), media_type="text/event-stream", headers=SSE_HEADERS)


class CodeAgent(BaseModel):
    root: str
    agent: str
    prompt: str
    edit: bool = False
    confirm_edit: bool = False


@app.post("/api/code/agent")
async def code_agent(b: CodeAgent):
    r = _code_root(b.root)
    if b.agent not in agents.AGENTS:
        raise HTTPException(400, "unknown agent")
    if b.edit and not b.confirm_edit:
        raise HTTPException(400, "Editing files needs your explicit confirmation.")
    q: asyncio.Queue = asyncio.Queue()

    async def on_chunk(t):
        await q.put(t)

    async def gen():
        task = asyncio.create_task(_aim.run(b.agent, b.prompt, on_chunk, cwd=str(r), edit=b.edit, timeout=900))
        yield sse({"type": "start", "agent": agents.AGENTS[b.agent]["name"], "edit": b.edit, "folder": str(r)})
        try:
            while not task.done() or not q.empty():
                try:
                    t = await asyncio.wait_for(q.get(), timeout=0.4)
                    yield sse({"type": "chunk", "text": t})
                except asyncio.TimeoutError:
                    pass
            res = task.result()
            yield sse({"type": "done", "ok": res["ok"], "seconds": res["seconds"], "error": res.get("error")})
        finally:
            if not task.done():
                task.cancel()
    return StreamingResponse(gen(), media_type="text/event-stream", headers=SSE_HEADERS)


class CodeChat(BaseModel):
    root: str
    prompt: str
    agent: str = "demon"            # demon (local) | claude | codex | kimi
    edit: bool = False
    confirm_edit: bool = False
    files: list[str] = []           # files the user pointed at
    history: list[dict] = []        # earlier turns [{role, content}]
    model: str | None = None        # local Demon model to use
    effort: int | None = 1          # Thinking level 0-7 (same scale as the chat)
    web: bool | None = None         # Web for this project (None = the global Internet setting)
    summary: str | None = None      # compacted summary of the earlier conversation
    md_auto: bool = True            # keep DEMON.md updated after every change (creates it on the first change)
    mcp: list[str] = []             # MCP servers switched on for this project
    cmds: bool = True               # let Demon ask to run commands
    verify: bool = True             # after changes, run the project's own tests/build (or the Unity compile check) and fix failures


class CodeRestore(BaseModel):
    root: str
    undo: str                       # the turn's undo id (from the done event)


@app.post("/api/code/restore")
def code_restore(b: CodeRestore):
    """Undo one Code-tab turn: replaced files come back from their backups and files it created are removed (current versions are backed up first)."""
    r = _code_root(b.root)
    try:
        return codeagent.restore(r, b.undo)
    except (FileNotFoundError, PermissionError) as e:
        raise HTTPException(400, str(e))


@app.get("/api/code/repomap")
def code_repomap(root: str):
    """The repository map the agent starts from: languages, frameworks, entry points, build/test commands, Unity info, git."""
    r = _code_root(root)
    from . import repomap
    m = repomap.scan(r)
    return {**m, "verify": repomap.verify_command(m), "summary": repomap.summary(m)}


@app.post("/api/code/chat")
async def code_chat(b: CodeChat):
    """One turn of the Code tab. Local Demon uses file tools; the CLI agents run inside the folder."""
    r = _code_root(b.root)
    if b.edit and not b.confirm_edit:
        raise HTTPException(400, "Editing files needs your explicit confirmation.")
    files = []
    for f in b.files[:12]:
        try:
            workspace.safe(r, f)
            files.append(f)
        except PermissionError:
            pass

    async def gen():
        if b.agent == "demon":
            allow = ((C.get_settings().get("code_prefs") or {}).get(str(r).lower()) or {}).get("allow") or {}
            async for ev in codeagent.run(r, b.prompt, b.history, files, b.edit, b.model, b.effort, b.web, b.summary, b.mcp, allow, b.cmds, b.verify):
                if ev["type"] == "done" and not ev.get("need_edit") and b.md_auto:
                    mdp = await asyncio.to_thread(workspace.update_md, r, "Demon", b.prompt, ev.get("changed"), ev.get("final"), b.edit, True)
                    if mdp and ev.get("changed"):
                        ev["md"] = mdp
                yield sse(ev)
            return
        if b.agent not in agents.AGENTS:
            yield sse({"type": "error", "error": "unknown agent"})
            return
        hist = "\n".join(f"{m['role']}: {m['content'][:1500]}" for m in b.history[-6:])
        prompt = (f"Conversation so far:\n{hist}\n\nNew request:\n" if hist else "") + (("Files the user pointed at: " + ", ".join(files) + "\n") if files else "") + b.prompt
        q: asyncio.Queue = asyncio.Queue()

        async def on_chunk(t):
            await q.put(t)
        task = asyncio.create_task(_aim.run(b.agent, prompt, on_chunk, cwd=str(r), edit=b.edit, timeout=900))
        try:
            while not task.done() or not q.empty():
                try:
                    yield sse({"type": "token", "text": await asyncio.wait_for(q.get(), timeout=0.4)})
                except asyncio.TimeoutError:
                    pass
            res = task.result()
            if res["ok"]:
                if b.md_auto:
                    await asyncio.to_thread(workspace.update_md, r, agents.AGENTS[b.agent]["name"], b.prompt, None, res.get("text", ""), b.edit, False)
            yield sse({"type": "done", "ok": res["ok"], "seconds": res["seconds"]} if res["ok"] else {"type": "error", "error": res.get("error", "The agent failed")})
        finally:
            if not task.done():
                task.cancel()
    return StreamingResponse(gen(), media_type="text/event-stream", headers=SSE_HEADERS)


# ------------------------------------------------------------------ frontend
if C.FRONTEND_DIST.exists():
    app.mount("/", StaticFiles(directory=C.FRONTEND_DIST, html=True), name="ui")


import atexit as _atexit
_atexit.register(codeagent.stop_all_procs)
_atexit.register(mcptools.stop_all)
