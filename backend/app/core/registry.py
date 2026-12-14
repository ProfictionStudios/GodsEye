"""Model registry: every model of every provider, with real capabilities, size, quantisation, context, memory need, enabled state and
benchmark results. Nothing is assumed installed: the list comes from the providers each time (cached for a few seconds).

Stored choices (settings.json "core"."models"): {key: {"enabled": bool, "caps_add": [...], "caps_remove": [...], "note": str}}.
Capabilities a provider cannot report (OpenAI-compatible servers) can be set here by the user.
Benchmark results: E:\\GodsEye\\benchmarks\\llm\\latest.json (written by core/llmbench.py).
"""
from __future__ import annotations

import asyncio
import json
import time

from .. import config as C, routing
from . import providers as P

BENCH_DIR = C.DATA_ROOT / "benchmarks" / "llm"
LATEST = BENCH_DIR / "latest.json"
CTX_STEPS = (8192, 32768, 65536, 131072, 262144)
_cache = {"t": 0.0, "models": [], "errors": {}}
_lock = asyncio.Lock()


def overrides() -> dict:
    return dict(P.core_settings().get("models") or {})


def benchmarks() -> dict:
    try:
        return json.loads(LATEST.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def effective_caps(m: dict, ov: dict | None = None) -> list[str]:
    ov = ov if ov is not None else overrides().get(m["key"], {})
    caps = (set(m.get("caps") or []) | set(ov.get("caps_add") or [])) - set(ov.get("caps_remove") or [])
    return sorted(caps)


async def refresh(max_age: float = 15.0) -> dict:
    """{"models": [...], "providers": {...}, "errors": {...}}."""
    async with _lock:
        if time.time() - _cache["t"] < max_age and _cache["models"]:
            return {"models": _cache["models"], "providers": _cache["providers"], "errors": _cache["errors"]}
        models, errors, provs = [], {}, {}
        for pid, p in P.all_providers().items():
            h = await p.health()
            provs[pid] = {**p.public(), "health": h}
            if not h.get("ok"):
                if not h.get("skipped"):        # a cloud provider that was deliberately not contacted is not an error
                    errors[pid] = h.get("detail")
                continue
            try:
                models += await p.models()
            except Exception as e:  # noqa: one provider failing never hides the others
                errors[pid] = f"{type(e).__name__}: {e}"
        ov, bench = overrides(), benchmarks()
        budget = 0.0
        try:
            budget = (await routing.vram_budget()).get("budget_gb") or 0.0
        except Exception:  # noqa
            pass
        for m in models:
            o = ov.get(m["key"], {})
            m["enabled"] = o.get("enabled", True)
            m["caps_reported"] = list(m.get("caps") or [])
            m["caps"] = effective_caps(m, o)
            m["note"] = o.get("note") or ""
            m["bench"] = bench.get(m["key"])
            if m["provider"] == "ollama" and m.get("kv_per_token"):
                base = {"size_gb": m["size_gb"], "kv_per_token": m["kv_per_token"], "max_ctx": m.get("max_ctx"), "kv_fixed_gb": m.get("kv_fixed_gb") or 0}
                m["vram_need_gb"] = {str(c): round(routing.need_gb(base, c), 1) for c in CTX_STEPS if c <= int(m.get("max_ctx") or c)}
                m["gpu_ctx_max"] = routing.fit_ctx(base, budget)
            else:
                m["vram_need_gb"], m["gpu_ctx_max"] = None, None
        _cache.update(t=time.time(), models=models, errors=errors, providers=provs)
        return {"models": models, "providers": provs, "errors": errors}


async def get(key: str) -> dict | None:
    pid, mid = P.split_key(key)
    k = f"{pid}/{mid}"
    reg = await refresh()
    return next((m for m in reg["models"] if m["key"] == k), None)


def set_model(key: str, enabled: bool | None = None, caps_add: list[str] | None = None, caps_remove: list[str] | None = None,
              note: str | None = None) -> dict:
    allowed = {"completion", "tools", "vision", "thinking", "embedding"}
    ov = overrides()
    cur = dict(ov.get(key) or {})
    if enabled is not None:
        cur["enabled"] = bool(enabled)
    if caps_add is not None:
        cur["caps_add"] = sorted(set(caps_add) & allowed)
    if caps_remove is not None:
        cur["caps_remove"] = sorted(set(caps_remove) & allowed)
    if note is not None:
        cur["note"] = note[:300]
    ov[key] = cur
    P.save_core({"models": ov})
    _cache["t"] = 0.0
    return cur


def invalidate():
    _cache["t"] = 0.0
