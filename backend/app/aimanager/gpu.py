"""GPU and VRAM view for the 3090: what is loaded where, measured now, and safe unloading.

God's Eye already keeps one model family on the GPU at a time (jobs.gpu_prepare unloads Demon before Davency and the other way
round, routing.make_room unloads other Demon models before a big one loads). This module only shows that state and lets you free
memory by hand. Unloading is refused while a generation is running, so it can never pull a model out from under a job.
"""
import asyncio
import time

import httpx

from .. import config as C, services, sysmon


async def _ollama_loaded() -> list[dict]:
    try:
        async with httpx.AsyncClient(timeout=3) as c:
            ps = (await c.get(f"{C.OLLAMA_URL}/api/ps")).json().get("models", [])
        return [{"name": m["name"], "vram_gb": round(m.get("size_vram", 0) / 2**30, 1), "size_gb": round(m.get("size", 0) / 2**30, 1),
                 "on_gpu_share": round(m.get("size_vram", 0) / m["size"], 2) if m.get("size") else None, "expires": m.get("expires_at")} for m in ps]
    except Exception:  # noqa
        return []


async def _davency() -> dict:
    try:
        async with httpx.AsyncClient(timeout=3) as c:
            st = (await c.get(f"{C.COMFY_URL}/system_stats")).json()
            q = (await c.get(f"{C.COMFY_URL}/queue")).json()
        d = (st.get("devices") or [{}])[0]
        return {"connected": True, "torch_vram_gb": round(max(0, d.get("torch_vram_total", 0) - d.get("torch_vram_free", 0)) / 2**30, 1),
                "running": len(q.get("queue_running") or []), "pending": len(q.get("queue_pending") or [])}
    except Exception:  # noqa
        return {"connected": False}


def _running_job() -> dict | None:
    from .. import jobs
    j = next((x for x in jobs._jobs.values() if x.get("status") == "running"), None)
    if not j:
        return None
    st = j.get("stages") or []
    return {"id": j["id"], "kind": j["kind"], "stage": st[j["stage"]] if 0 <= j.get("stage", 0) < len(st) else None,
            "label": (j.get("params") or {}).get("name") or (j.get("params") or {}).get("prompt", "")[:60]}


async def state() -> dict:
    gpu, ol, dv = await asyncio.gather(asyncio.to_thread(services.gpu_info), _ollama_loaded(), _davency())
    procs = sysmon.gpu_processes()
    total = (gpu or {}).get("total_mb") or 0
    used = (gpu or {}).get("used_mb") or 0
    return {"time": time.time(), "gpu": gpu, "ram": sysmon.ram(), "cpu_percent": sysmon.cpu_percent(), "free_vram_gb": round((total - used) / 1024, 1) if total else None,
            "demon_loaded": ol, "davency": dv, "processes": procs, "running_job": _running_job(),
            "policy": ["One model family on the GPU at a time: Demon is unloaded before Davency generates, and Davency's models are freed before a "
                       "large Demon model loads.",
                       "Two large Demon models never share the GPU (the other one is unloaded first).",
                       "Davency keeps its last models cached in VRAM after a job; that memory is reused by the next job, and Free Davency VRAM below releases it.",
                       "Ultra Precision never lowers settings to fit: if a step does not fit, it fails with the reason."]}


async def unload(target: str) -> dict:
    job = _running_job()
    if job:
        raise ValueError(f"a generation is running ({job['kind']}: {job['label']}); unloading now would break it. Wait for it to finish or cancel it.")
    if target == "demon":
        names = await services.ollama_unload_all()
        return {"ok": True, "unloaded": names, "note": "Demon models are unloaded (not deleted); the next message loads one again."}
    if target == "davency":
        ok = await services.comfy_free()
        return {"ok": ok, "note": "Davency released its cached models and memory." if ok else "Davency did not answer the free request."}
    raise ValueError("target must be demon or davency")


async def check_fit(need_gb: float | None, what: str) -> dict:
    """Before a memory-heavy step: does it fit in free VRAM now? Returns {fits, free_gb, need_gb, warning}."""
    gpu = await asyncio.to_thread(services.gpu_info)
    free = ((gpu or {}).get("total_mb", 0) - (gpu or {}).get("used_mb", 0)) / 1024 if gpu else None
    if not need_gb or free is None:
        return {"fits": None, "free_gb": free, "need_gb": need_gb, "warning": None}
    fits = free >= need_gb
    return {"fits": fits, "free_gb": round(free, 1), "need_gb": need_gb,
            "warning": None if fits else f"{what} needs about {need_gb:g} GB of VRAM but {free:.1f} GB is free; free Demon or Davency memory first"}
