"""HTTP routes of the AI Agent Manager and the 3D Generation Model Manager (mounted under /api/aim by main.py)."""
import asyncio
import shutil
import subprocess

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .. import agents
from . import providers as P, taskrouting as R

router = APIRouter(prefix="/api/aim")


def _err(e: Exception):
    if isinstance(e, KeyError):
        raise HTTPException(404, f"not found: {e}")
    raise HTTPException(400, str(e))


# ------------------------------------------------------------------ agents
@router.get("/agents")
async def agents_status():
    st = await P.status()
    return {**st, "routing": R.table()}


class AimSettings(BaseModel):
    local_only: bool | None = None
    auto_routing: bool | None = None
    fallback: bool | None = None


@router.post("/settings")
async def aim_settings(b: AimSettings):
    patch = {k: v for k, v in b.model_dump().items() if v is not None}
    if patch.get("local_only"):
        s = P.settings()
        cat = P.catalog()
        if cat.get(s["active"], {}).get("cloud") is not False:
            patch["active"] = "ollama"     # local-only: the active agent goes back to local Demon at once
    P.save(patch)
    return await agents_status()


@router.post("/providers/{pid}/config")
def provider_config(pid: str, cfg: dict):
    try:
        return P.set_config(pid, cfg)
    except Exception as e:  # noqa
        _err(e)


class Key(BaseModel):
    key: str


@router.post("/providers/{pid}/key")
def provider_key(pid: str, b: Key):
    try:
        P.set_key(pid, b.key)
    except Exception as e:  # noqa
        _err(e)
    return {"ok": True, "key_set": True}     # the key itself is never sent back


@router.post("/providers/{pid}/test")
async def provider_test(pid: str):
    try:
        return await P.test(pid)
    except Exception as e:  # noqa
        _err(e)


@router.get("/providers/{pid}/models")
async def provider_models(pid: str):
    try:
        return {"models": await P.list_models(pid)}
    except Exception as e:  # noqa
        _err(e)


class Choose(BaseModel):
    default: bool = False


@router.post("/providers/{pid}/active")
async def provider_active(pid: str, b: Choose):
    try:
        P.choose(pid, b.default)
    except Exception as e:  # noqa
        _err(e)
    return await agents_status()


class Enable(BaseModel):
    on: bool


@router.post("/providers/{pid}/enable")
async def provider_enable(pid: str, b: Enable):
    try:
        P.enable_cli(pid, b.on)
    except Exception as e:  # noqa
        _err(e)
    return await agents_status()


@router.post("/providers/{pid}/disconnect")
async def provider_disconnect(pid: str):
    try:
        r = P.disconnect(pid)
    except Exception as e:  # noqa
        _err(e)
    return {**r, **(await agents_status())}


class Custom(BaseModel):
    name: str
    endpoint: str
    needs_key: bool = False


@router.post("/custom")
async def custom_add(b: Custom):
    try:
        P.add_custom(b.name, b.endpoint, b.needs_key)
    except Exception as e:  # noqa
        _err(e)
    return await agents_status()


@router.delete("/custom/{cid}")
async def custom_remove(cid: str):
    try:
        P.remove_custom(cid)
    except Exception as e:  # noqa
        _err(e)
    return await agents_status()


class Install(BaseModel):
    confirm: bool = False


@router.post("/providers/{pid}/install")
async def provider_install(pid: str, b: Install):
    """Install a CLI agent with npm (`npm install -g <package>`), only after you confirmed. Its sign-in then happens in the CLI itself."""
    a = agents.AGENTS.get(pid)
    if not a or not a.get("install"):
        raise HTTPException(400, "this provider has no install command here")
    if a["exe"]():
        raise HTTPException(409, f"{a['name']} is already installed")
    if not b.confirm:
        raise HTTPException(400, f"Confirm first: this runs `{a['install']}` (downloads the CLI from the npm registry)")
    npm = shutil.which("npm.cmd") or shutil.which("npm")
    if not npm:
        raise HTTPException(400, "npm (Node.js) is not installed")
    args = a["install"].split()[1:]
    p = await asyncio.to_thread(subprocess.run, [npm, *args], capture_output=True, text=True, timeout=900, creationflags=0x08000000)
    ok = p.returncode == 0 and bool(a["exe"]())
    return {"ok": ok, "exit": p.returncode, "output": (p.stdout + p.stderr)[-2000:],
            "next": f"Sign in: open a terminal, run `{pid}` once and follow its sign-in, then Test connection here." if ok else None}


# ------------------------------------------------------------------ routing
@router.post("/routing")
def routing_set(b: dict):
    try:
        for task, pid in (b or {}).items():
            R.set_override(task, pid)
    except Exception as e:  # noqa
        _err(e)
    return R.table()


class Preview(BaseModel):
    text: str


@router.post("/routing/preview")
def routing_preview(b: Preview):
    return R.route(b.text)


# ------------------------------------------------------------------ 3D generation models
from . import models3d as M   # noqa: E402


@router.get("/models3d")
def models3d_status():
    return M.status()


@router.get("/models3d/{mid}/plan")
def models3d_plan(mid: str):
    try:
        return M.plan(mid)
    except Exception as e:  # noqa
        _err(e)


class Confirm(BaseModel):
    confirm: bool = False


@router.post("/models3d/{mid}/download")
async def models3d_download(mid: str, b: Confirm):
    try:
        return await M.download(mid, b.confirm)
    except Exception as e:  # noqa
        _err(e)


@router.post("/models3d/{mid}/cancel")
def models3d_cancel(mid: str):
    try:
        return M.cancel_download(mid)
    except Exception as e:  # noqa
        _err(e)


@router.post("/models3d/{mid}/verify")
async def models3d_verify(mid: str):
    try:
        return await M.verify(mid)
    except Exception as e:  # noqa
        _err(e)


@router.post("/models3d/{mid}/remove")
def models3d_remove(mid: str, b: Confirm):
    try:
        return M.remove(mid, b.confirm)
    except Exception as e:  # noqa
        _err(e)


class Default(BaseModel):
    role: str
    model: str


@router.post("/models3d/default")
def models3d_default(b: Default):
    try:
        return M.set_default(b.role, b.model)
    except Exception as e:  # noqa
        _err(e)


# ------------------------------------------------------------------ GPU and VRAM
@router.get("/gpu")
async def gpu_state():
    from . import gpu
    return await gpu.state()


class Unload(BaseModel):
    target: str          # demon | davency


@router.post("/gpu/unload")
async def gpu_unload(b: Unload):
    from . import gpu
    try:
        return await gpu.unload(b.target)
    except Exception as e:  # noqa
        _err(e)


# ------------------------------------------------------------------ benchmark
from . import benchmark as B   # noqa: E402  (also registers the "bench3d" job kind)
from fastapi.responses import FileResponse   # noqa: E402


@router.get("/benchmark")
def bench_list():
    return {"runs": B.runs(), "view_sets": B.view_sets(), "runnable": {m: B.runnable(m)[1] or "ok" for m in M.MODELS}}


@router.post("/benchmark")
async def bench_start(b: dict):
    try:
        j = await B.start(b or {})
    except Exception as e:  # noqa
        _err(e)
    return {"job": j["id"]}


@router.get("/benchmark/{rid}/file/{rel:path}")
def bench_file(rid: str, rel: str):
    base = (B.DIR / rid).resolve()
    f = (base / rel).resolve()
    if base not in f.parents or not f.is_file():
        raise HTTPException(404, "file not found")
    return FileResponse(f)


# ------------------------------------------------------------------ memory length (context window) of local Demon
CTX_OPTIONS = [4096, 8192, 16384, 32768, 65536, 131072, 200000, 262144]


@router.get("/context-plan")
async def context_plan(model: str | None = None):
    """For each memory length: how much of the model + KV cache sits on the GPU and how much in system RAM, measured against free VRAM
    and RAM now, and the context God's Eye would actually use with the current settings."""
    from .. import config as C, routing, sysmon
    s = C.get_settings()
    cat = await routing.catalog()
    name = model or s.get("preferred_model") or next((m["name"] for m in cat), None)
    m = next((x for x in cat if x["name"] == name), None)
    if not m:
        raise HTTPException(404, f"{name} is not installed in Demon AI")
    budget = (await routing.vram_budget(cat)).get("budget_gb") or 0
    r = sysmon.ram()
    ram_free = float(r.get("total_gb", 0)) - float(r.get("used_gb", 0))
    rows = []
    for n in CTX_OPTIONS:
        if m.get("max_ctx") and n > int(m["max_ctx"]):
            rows.append({"tokens": n, "possible": False, "why": f"{name} supports at most {int(m['max_ctx']):,} tokens"})
            continue
        sp = routing.ram_split(m, n, budget, ram_free) if m.get("kv_per_token") else {}
        rows.append({"tokens": n, "possible": bool(sp.get("fits_gpu") or (sp.get("fits_ram") and (s.get("ram_context") or s.get("combined")))), **sp})
    used, note = await routing.num_ctx_for(name, int(s.get("num_ctx") or 16384))
    return {"model": name, "model_gb": m["size_gb"], "max_ctx": m.get("max_ctx"), "kv_per_token": m.get("kv_per_token"), "kv_type": m.get("kv_type"),
            "gpu_budget_gb": budget, "ram_free_gb": round(ram_free, 1), "ram_reserve_gb": routing.RAM_RESERVE_GB, "ram_context": bool(s.get("ram_context")),
            "combined": bool(s.get("combined")), "setting": int(s.get("num_ctx") or 16384), "would_use": used, "note": note,
            "gpu_only_max": routing.fit_ctx(m, budget), "with_ram_max": routing.max_ctx_with_ram(m, budget, ram_free), "options": rows}


# ------------------------------------------------------------------ project graphs (Graphify) for lean Demon context
class GraphReq(BaseModel):
    root: str


@router.get("/graphs")
def graphs_list():
    from .. import config as C, graphctx
    s = C.get_settings()
    known = {g["root"].lower(): g for g in graphctx.all_graphs()}
    for r in (s.get("code_recent") or [])[:12]:   # projects opened in the Code tab, with or without a graph yet
        if r and r.lower() not in known:
            known[r.lower()] = graphctx.info(__import__("pathlib").Path(r))
    return {"enabled": graphctx.enabled(), "installed": bool(graphctx._exe()), "graphs": list(known.values()),
            "where": str(graphctx.BASE)}


@router.post("/graphs/build")
async def graphs_build(b: GraphReq):
    from pathlib import Path
    from .. import graphctx
    if not Path(b.root).is_dir():
        raise HTTPException(404, "folder not found")
    try:
        return await asyncio.to_thread(graphctx.build, b.root)
    except Exception as e:  # noqa
        _err(e)


@router.post("/graphs/remove")
def graphs_remove(b: GraphReq):
    from .. import graphctx
    return {"removed": graphctx.remove(b.root)}


class GraphOn(BaseModel):
    on: bool


@router.post("/graphs/enabled")
def graphs_enabled(b: GraphOn):
    from .. import config as C
    C.save_settings({"graphify_context": bool(b.on)})
    return graphs_list()
