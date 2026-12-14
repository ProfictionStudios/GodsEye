"""Hardware manager for the AI core: what the machine has now, where a model would be placed, room-making, concurrency and OOM recovery.

VRAM (GPU memory) and system RAM are kept apart everywhere: `vram_*` is the RTX 3090's 24 GB, `ram_*` is the 64 GB of system memory.
The fit maths (exact KV-cache bytes per token, calibrated overheads) is `app.routing`, measured on this card on 18 Nov 2026.
"""
from __future__ import annotations

import asyncio
import subprocess
import time

from .. import config as C, routing, services, sysmon
from . import providers as P

TEMP_WARN = 83     # °C: the 3090 FE throttles from about 83 °C
TEMP_HOT = 90
_locks: dict[str, asyncio.Lock] = {}


def gpu() -> dict:
    """nvidia-smi reading: memory, use, temperature, power, clocks."""
    q = "name,memory.used,memory.total,utilization.gpu,temperature.gpu,power.draw,power.limit,clocks.sm,fan.speed"
    try:
        out = subprocess.run(["nvidia-smi", f"--query-gpu={q}", "--format=csv,noheader,nounits"], capture_output=True, text=True,
                             timeout=8, creationflags=0x08000000).stdout.strip().splitlines()[0]
        v = [x.strip() for x in out.split(",")]
        num = lambda x: float(x) if x not in ("", "[N/A]", "N/A") else None
        return {"available": True, "name": v[0], "vram_used_gb": round(num(v[1]) / 1024, 2), "vram_total_gb": round(num(v[2]) / 1024, 2),
                "util": num(v[3]), "temp_c": num(v[4]), "power_w": num(v[5]), "power_limit_w": num(v[6]), "sm_clock_mhz": num(v[7]),
                "fan_pct": num(v[8])}
    except Exception as e:  # noqa: no NVIDIA GPU or driver
        return {"available": False, "error": f"{type(e).__name__}: {e}"}


async def snapshot() -> dict:
    """Machine state for the context panel and the registry."""
    g, r, cpu = await asyncio.gather(asyncio.to_thread(gpu), asyncio.to_thread(sysmon.ram), asyncio.to_thread(sysmon.cpu_percent))
    loaded = []
    for pid, p in P.all_providers().items():
        if p.kind != "ollama":
            continue
        try:
            for m in await p.loaded():
                loaded.append({**m, "provider": pid, "key": f"{pid}/{m['id']}"})
        except Exception:  # noqa: a host that is down has nothing loaded
            pass
    warn = []
    if g.get("available") and (g.get("temp_c") or 0) >= TEMP_WARN:
        warn.append(f"GPU at {g['temp_c']:.0f} °C: it throttles from about {TEMP_WARN} °C")
    for m in loaded:
        if m["provider"] == "ollama" and m["gpu_share"] < 100:
            warn.append(f"{m['id']}: {100 - m['gpu_share']}% of it runs from system RAM on the CPU (slower)")
    from .. import jobs
    cur = jobs._current.get("job")
    return {"time": time.time(), "gpu": g, "ram": {"total_gb": r.get("total_gb"), "used_gb": r.get("used_gb"), "percent": r.get("percent")},
            "cpu": {"percent": cpu}, "loaded": loaded, "gpu_job": {"id": cur["id"], "kind": cur["kind"]} if cur else None, "warnings": warn}


async def plan(model: dict, ctx: int) -> dict:
    """Where `model` (a registry entry of the local Ollama) would live at `ctx` tokens.
    mode: gpu (all on the GPU), gpu+ram (Ollama puts the overflow in system RAM: slower), too_big (does not fit even with RAM), remote."""
    if model.get("provider") != "ollama" or not model.get("kv_per_token"):
        return {"mode": "remote" if model.get("provider") != "ollama" else "unknown", "ctx": ctx}
    m = {"size_gb": model["size_gb"], "kv_per_token": model["kv_per_token"], "max_ctx": model.get("max_ctx"), "kv_fixed_gb": model.get("kv_fixed_gb") or 0}
    b = await routing.vram_budget()
    budget = b.get("budget_gb") or 0
    r = sysmon.ram()
    ram_free = float(r.get("total_gb", 0)) - float(r.get("used_gb", 0))
    sp = routing.ram_split(m, ctx, budget, ram_free)
    mode = "gpu" if sp["fits_gpu"] else "gpu+ram" if sp["fits_ram"] else "too_big"
    return {"mode": mode, "ctx": ctx, "need_gb": sp["need_gb"], "vram_gb": sp["gpu_gb"], "ram_gb": sp["ram_gb"], "vram_budget_gb": budget,
            "ram_free_gb": round(ram_free, 1), "gpu_ctx_max": routing.fit_ctx(m, budget), "ram_ctx_max": routing.max_ctx_with_ram(m, budget, ram_free)}


def lock_for(provider_id: str) -> asyncio.Lock:
    """One generation at a time per inference host: agents never make two large models fight over one GPU."""
    if provider_id not in _locks:
        _locks[provider_id] = asyncio.Lock()
    return _locks[provider_id]


async def make_room(provider_id: str, model: dict | None, ctx: int) -> list[str]:
    """Unload other models on that host unless the memory budget holds them all. Returns the models unloaded."""
    p = P.get(provider_id)
    if p.kind != "ollama":
        return []
    loaded = await p.loaded()
    others = [m for m in loaded if not model or m["id"] != model["id"]]
    if not others:
        return []
    if provider_id == "ollama" and model and model.get("kv_per_token"):
        budget = (await routing.vram_budget()).get("budget_gb") or 0
        need = routing.need_gb({"size_gb": model["size_gb"], "kv_per_token": model["kv_per_token"], "kv_fixed_gb": model.get("kv_fixed_gb") or 0}, ctx)
        held = sum(m["vram_gb"] for m in others)
        if need + held <= budget * 0.95:
            return []   # everything fits: keep them (no reload for the next agent that uses them)
    out = []
    for m in others:
        await p.unload(m["id"])
        out.append(m["id"])
    return out


async def prepare(provider_id: str, model: dict, ctx: int) -> dict:
    """Before a call: Davency's idle VRAM freed (never during a GPU job), other models unloaded if needed, context capped to what fits.
    Returns {"ctx", "notes": [...], "unloaded": [...], "plan"}."""
    from .. import jobs
    notes, unloaded = [], []
    if provider_id == "ollama":
        if jobs._current.get("job") is None:
            await jobs.gpu_prepare("llm")
        else:
            notes.append(f"the GPU is running a {jobs._current['job']['kind']} job: the model may load partly into system RAM")
        cap, note = await routing.num_ctx_for(model["id"], ctx)
        if note:
            notes.append(note)
        ctx = cap
    unloaded = await make_room(provider_id, model, ctx)
    if unloaded:
        notes.append("unloaded " + ", ".join(unloaded) + " to make room")
    pl = await plan(model, ctx) if provider_id == "ollama" else {"mode": "remote"}
    return {"ctx": ctx, "notes": notes, "unloaded": unloaded, "plan": pl}


async def recover_oom(provider_id: str, model: dict, ctx: int) -> tuple[int, str]:
    """After an out-of-memory error: unload everything else on that host, free Davency's idle VRAM, halve the context."""
    from .. import jobs
    p = P.get(provider_id)
    if p.kind == "ollama":
        for m in await p.loaded():
            await p.unload(m["id"])
        if provider_id == "ollama" and jobs._current.get("job") is None:
            await services.comfy_free()
    new = max(4096, (ctx // 2) // 1024 * 1024)
    return new, f"out of memory at {ctx:,} tokens: unloaded every model on {p.name} and retried with {new:,} tokens"


async def diagnose(provider_id: str, model_id: str) -> dict:
    """Load diagnostics of a loaded model: GPU share and what it means."""
    p = P.get(provider_id)
    if p.kind != "ollama":
        return {"loaded": None}
    m = next((x for x in await p.loaded() if x["id"] == model_id), None)
    if not m:
        return {"loaded": False}
    msg = "fully on the GPU" if m["gpu_share"] >= 100 else f"{m['gpu_share']}% on the GPU, {100 - m['gpu_share']}% in system RAM (CPU): expect slower tokens"
    return {"loaded": True, **m, "summary": msg}


async def ollama_server() -> dict:
    """The running Ollama server's memory settings and what they cost (flash attention, KV cache type)."""
    cfg = routing.server_config()
    fa = (cfg.get("OLLAMA_FLASH_ATTENTION") or "false").lower() in ("1", "true")
    kv = (cfg.get("OLLAMA_KV_CACHE_TYPE") or "f16").lower()
    tips = []
    if not fa:
        tips.append("Flash attention is off. It is needed for a quantised KV cache and lowers memory use at long contexts.")
    if kv == "f16":
        tips.append("The KV cache is f16. q8_0 stores it in about half the memory, so long contexts stay on the GPU (needs flash attention).")
    return {"flash_attention": fa, "kv_cache_type": kv, "num_parallel": cfg.get("OLLAMA_NUM_PARALLEL"), "max_loaded_models": cfg.get("OLLAMA_MAX_LOADED_MODELS"),
            "keep_alive": cfg.get("OLLAMA_KEEP_ALIVE"), "context_length": cfg.get("OLLAMA_CONTEXT_LENGTH"), "models_dir": cfg.get("OLLAMA_MODELS"), "tips": tips}
