"""Which local Demon model does each job, and whether it fits on the GPU.

- catalog():   every installed Ollama model with its real capabilities (vision / tools / thinking), size, quantisation,
               architecture and an exact KV-cache size per token, read from Ollama's own /api/show.
- pick(task):  the model for a task. A model pinned in Settings must be installed and able to do the task, otherwise a
               RoutingError explains what is wrong; nothing is silently swapped for another model.
- fit_ctx():   the longest context that keeps a model fully on the GPU, measured against free VRAM now.
- make_room(): unloads other Demon models before a big one loads, so two large models never share the GPU.
"""
import asyncio, math, os, re, time
from pathlib import Path
import httpx
from . import config as C, services


class RoutingError(RuntimeError):
    """A task cannot get a suitable model; the message says why and how to fix it."""


# needs: capabilities the model must report. auto: how Automatic chooses.
#   quality = best installed model that fits on the GPU; inherit = keep the model already in use (no extra load);
#   like:<task> = same model as that task (so one load serves both steps of a pipeline)
TASKS: dict[str, dict] = {
    "chat":   {"name": "Conversation", "desc": "Default model for new chats (each chat can still pick its own).", "needs": [], "auto": "quality", "ctx": None},
    "code":   {"name": "Programming", "desc": "The Code tab agent when no model is picked there: reads, edits, runs and tests code.", "needs": ["tools"], "auto": "quality", "ctx": 32768},
    "review": {"name": "Code review", "desc": "The agent's self-review of its own changes.", "needs": [], "auto": "inherit", "ctx": 32768},
    "vision": {"name": "Image understanding", "desc": "Reads reference pictures for 3D and picks the best candidate picture.", "needs": ["vision"], "auto": "quality", "ctx": 8192},
    "prompt": {"name": "Prompt writing", "desc": "Writes the image prompt for text-to-3D.", "needs": [], "auto": "like:vision", "ctx": 4096},
    "memory": {"name": "Memory and summaries", "desc": "Saves facts to memory and compacts long Code sessions.", "needs": [], "auto": "inherit", "ctx": 8192},
}
CAP_WORD = {"vision": "image input", "tools": "tool calling", "thinking": "thinking"}

_show: dict[str, dict] = {}          # digest -> /api/show reply (does not change for a digest)
_srv = {"mtime": 0.0, "cfg": {}}


def server_config() -> dict:
    """OLLAMA_* settings the running Ollama server started with, read from the 'server config' line of its log."""
    log = Path(os.environ.get("LOCALAPPDATA", "")) / "Ollama" / "server.log"
    try:
        mt = log.stat().st_mtime
    except OSError:
        return {}
    if mt != _srv["mtime"]:
        cfg = {}
        try:
            with open(log, "r", encoding="utf-8", errors="replace") as f:
                lines = [l for l in f if "server config" in l]
            if lines:
                for k, v in re.findall(r"(OLLAMA_[A-Z_]+):(\S*)", lines[-1]):
                    cfg[k] = v.strip("[]")
        except OSError:
            pass
        _srv.update(mtime=mt, cfg=cfg)
    return _srv["cfg"]


def kv_type() -> str:
    t = (server_config().get("OLLAMA_KV_CACHE_TYPE") or "f16").lower()
    return t if t in ("f16", "q8_0", "q4_0") else "f16"


def kv_bytes_per_token(info: dict, arch: str, ktype: str = "f16") -> int | None:
    """Exact KV-cache bytes per token. Hybrid models (e.g. qwen35) keep a KV cache only on every Nth full-attention layer;
    the multi-token-prediction layer (nextn) has none. Checked against Ollama's log: qwen3.5:9b at 4096 tokens = 128 MiB."""
    g = lambda k: info.get(f"{arch}.{k}")
    blocks = g("block_count")
    if not blocks:
        return None
    layers = int(blocks) - int(g("nextn_predict_layers") or 0)
    interval = g("full_attention_interval")
    full = layers // int(interval) if interval else layers
    kvh = g("attention.head_count_kv") or g("attention.head_count")
    if isinstance(kvh, list):
        kvh = max(kvh)
    heads = g("attention.head_count")
    heads = max(heads) if isinstance(heads, list) else heads
    kl = g("attention.key_length") or (int(g("embedding_length")) // int(heads) if heads and g("embedding_length") else None)
    if not (kvh and kl):
        return None
    vl = g("attention.value_length") or kl
    bpe = {"f16": 2.0, "q8_0": 34 / 32, "q4_0": 18 / 32}[ktype]
    return int(full * int(kvh) * (int(kl) + int(vl)) * bpe)


def _version(m: dict) -> float:
    s = f"{m.get('basename') or ''} {m['name']}"
    v = re.search(r"(\d+(?:\.\d+)?)", s.split(":")[0])
    try:
        return float(v.group(1)) if v else 0.0
    except ValueError:
        return 0.0


async def catalog() -> list[dict]:
    """Installed models with capabilities, size, architecture, KV size per token and what is loaded now."""
    try:
        async with httpx.AsyncClient(timeout=15) as c:
            tags = (await c.get(f"{C.OLLAMA_URL}/api/tags")).json().get("models", [])
            ps = (await c.get(f"{C.OLLAMA_URL}/api/ps")).json().get("models", [])
            for t in tags:
                if t.get("digest") not in _show:
                    _show[t.get("digest")] = (await c.post(f"{C.OLLAMA_URL}/api/show", json={"model": t["name"]})).json()
    except httpx.HTTPError as e:
        raise RoutingError(f"Demon AI (Ollama) is not reachable: {type(e).__name__}") from e
    loaded = {p["name"]: p for p in ps}
    kt = kv_type()
    out = []
    for t in tags:
        sh = _show.get(t.get("digest"), {})
        info = sh.get("model_info") or {}
        arch = info.get("general.architecture") or (t.get("details") or {}).get("family") or ""
        pc = info.get("general.parameter_count")
        m = {
            "name": t["name"], "size_gb": round(t["size"] / 2**30, 2), "params": (t.get("details") or {}).get("parameter_size"),
            "param_b": round(pc / 1e9, 1) if pc else None, "quant": (t.get("details") or {}).get("quantization_level"), "arch": arch,
            "basename": info.get("general.basename"), "moe": "moe" in arch or bool(info.get(f"{arch}.expert_count")),
            "caps": sh.get("capabilities") or ["completion"], "max_ctx": info.get(f"{arch}.context_length"),
            "kv_per_token": kv_bytes_per_token(info, arch, kt), "kv_type": kt,
        }
        m["version"] = _version(m)
        p = loaded.get(t["name"])
        m["loaded"] = {"vram_gb": round(p.get("size_vram", 0) / 2**30, 2), "size_gb": round(p.get("size", 0) / 2**30, 2),
                       "context": p.get("context_length"), "expires": p.get("expires_at")} if p else None
        out.append(m)
    return out


# ---------------------------------------------------------------- GPU fit
# Calibrated 18 Nov 2026 on the RTX 3090 with nvidia-smi (real VRAM growth after one request), f16 KV cache:
#   qwen3.8:27b  8k: real 17.89 / est 18.01   32k: 19.51 / 19.77   57k: 21.15 / 21.53     qwen3.5:9b 32k: 7.38 / 8.35  (estimate stays on the safe side)
OVERHEAD_GB = 0.9          # CUDA context + compute graph at small contexts
OVERHEAD_PER_32K = 0.35    # compute buffers grow with context


def need_gb(m: dict, ctx: int) -> float:
    kv = (m["kv_per_token"] or 0) * ctx / 2**30
    return m["size_gb"] + kv + OVERHEAD_GB + OVERHEAD_PER_32K * ctx / 32768


async def vram_budget(cat: list[dict] | None = None) -> dict:
    """VRAM God's Eye can give a Demon model now: total minus what other programs hold (desktop, browser, Davency's CUDA context).
    Loaded Demon models count as available (make_room unloads them). Their real use is taken from need_gb(), because Ollama's
    /api/ps 'size' leaves out the KV cache and buffers (measured: it reports 16.3 GB for qwen3.8:27b that really uses 19.5 GB at 32k)."""
    gpu = await asyncio.to_thread(services.gpu_info)
    if not gpu.get("available"):
        return {"available": False, "budget_gb": 0.0}
    held_by_ollama = 0.0
    try:
        cat = cat if cat is not None else await catalog()
        held_by_ollama = sum(need_gb(m, int(m["loaded"].get("context") or 4096)) if m["kv_per_token"] else m["loaded"]["vram_gb"]
                             for m in cat if m.get("loaded") and m["loaded"]["vram_gb"] > 0)
    except RoutingError:
        pass
    comfy_torch = 0.0
    try:
        async with httpx.AsyncClient(timeout=3) as c:
            d = ((await c.get(f"{C.COMFY_URL}/system_stats")).json().get("devices") or [{}])[0]
            comfy_torch = max(0.0, (d.get("torch_vram_total", 0) - d.get("torch_vram_free", 0)) / 2**30)   # freed before a chat (gpu_prepare)
    except httpx.HTTPError:
        pass
    total = gpu["total_mb"] / 1024
    other = max(0.6, gpu["used_mb"] / 1024 - held_by_ollama - comfy_torch)   # never assume less than the desktop's own share
    return {"available": True, "total_gb": round(total, 2), "other_gb": round(other, 2), "budget_gb": round(total - other - 0.5, 2)}


def fit_ctx(m: dict, budget_gb: float) -> int:
    """Longest context (multiple of 1024) that keeps model + KV cache + buffers inside the budget. 0 = the weights alone do not fit."""
    if not m.get("kv_per_token"):
        return 0
    per_tok = m["kv_per_token"] / 2**30 + OVERHEAD_PER_32K / 32768
    room = budget_gb - m["size_gb"] - OVERHEAD_GB
    if room <= 0:
        return 0
    n = int(room / per_tok) // 1024 * 1024
    return min(n, int(m["max_ctx"] or n))


# ---------------------------------------------------------------- routing
def pinned(task: str) -> str:
    s = C.get_settings()
    if task == "chat":
        return s.get("preferred_model") or ""
    return (s.get("routing") or {}).get(task) or ""


def _score(m: dict, fits: bool) -> float:
    # newer generation first, then size; MoE models have far fewer active parameters, so they rank below dense ones of similar size
    q = m["version"] * 10 + min(m["param_b"] or 0, 40) / 4 - (6 if m["moe"] else 0)
    return q + (0 if fits else -100)


def _lacks(m: dict, needs: list[str]) -> list[str]:
    return [c for c in needs if c not in m["caps"]]


async def pick(task: str, current: str | None = None, cat: list[dict] | None = None, budget: float | None = None) -> dict:
    """{'model', 'why', 'auto'} for a task, or RoutingError with a fix-it message."""
    spec = TASKS[task]
    cat = cat if cat is not None else await catalog()
    by = {m["name"]: m for m in cat}
    pin = pinned(task)
    if pin:
        if pin not in by:
            raise RoutingError(f"{spec['name']} is set to {pin}, which is not installed in Demon AI. "
                               "Pick an installed model or Automatic in Settings > Models.")
        miss = _lacks(by[pin], spec["needs"])
        if miss:
            raise RoutingError(f"{pin} cannot do {spec['name'].lower()}: it has no {', '.join(CAP_WORD.get(x, x) for x in miss)}. "
                               "Pick another model or Automatic in Settings > Models.")
        return {"model": pin, "why": "chosen in Settings > Models", "auto": False}
    auto = spec["auto"]
    if auto == "inherit" and current in by and not _lacks(by[current], spec["needs"]):
        return {"model": current, "why": "Automatic: the model already in use, so nothing extra is loaded", "auto": True}
    if auto.startswith("like:"):
        other = await pick(auto[5:], current, cat, budget)
        if not _lacks(by[other["model"]], spec["needs"]):
            return {**other, "why": f"Automatic: same model as {TASKS[auto[5:]]['name'].lower()}, so one load serves both steps"}
    cands = [m for m in cat if not _lacks(m, spec["needs"])]
    if not cands:
        need = ", ".join(CAP_WORD.get(x, x) for x in spec["needs"]) or "text"
        raise RoutingError(f"No installed Demon model can do {spec['name'].lower()}: it needs {need}. Install a model that supports it.")
    if budget is None:
        budget = (await vram_budget(cat)).get("budget_gb") or 0
    want = spec["ctx"] or int(C.get_settings().get("num_ctx") or 16384)
    best = max(cands, key=lambda m: _score(m, need_gb(m, want) <= budget))
    fits = need_gb(best, want) <= budget
    why = f"Automatic: best installed model for this task{'' if fits else ' (does not fully fit on the GPU right now, part runs on the CPU)'}"
    return {"model": best["name"], "why": why, "auto": True}


async def pick_name(task: str, current: str | None = None) -> str:
    return (await pick(task, current))["model"]


async def table() -> dict:
    """Everything the Models page shows: routing per task, the catalogue with GPU fit, server settings."""
    cat = await catalog()
    b = await vram_budget(cat)
    budget = b.get("budget_gb") or 0
    s = C.get_settings()
    per_ctx = s.get("model_ctx") or {}
    for m in cat:
        m["fit_ctx"] = fit_ctx(m, budget)
        m["ctx_setting"] = int(per_ctx.get(m["name"]) or 0)
    rows = []
    for t, spec in TASKS.items():
        row = {"task": t, "name": spec["name"], "desc": spec["desc"], "needs": spec["needs"], "pinned": pinned(t),
               "auto_rule": spec["auto"], "eligible": [m["name"] for m in cat if not _lacks(m, spec["needs"])]}
        if spec["auto"] == "inherit" and not row["pinned"]:
            row.update(model=None, auto=True, why="Automatic: uses the model already running for the chat or Code session, so nothing extra is loaded")
        else:
            try:
                row.update(await pick(t, None, cat, budget))
            except RoutingError as e:
                row["error"] = str(e)
        rows.append(row)
    cfg = server_config()
    return {"routing": rows, "models": cat, "gpu": b, "server": {
        "flash_attention": cfg.get("OLLAMA_FLASH_ATTENTION"), "kv_cache_type": cfg.get("OLLAMA_KV_CACHE_TYPE") or "f16",
        "context_length": cfg.get("OLLAMA_CONTEXT_LENGTH"), "num_parallel": cfg.get("OLLAMA_NUM_PARALLEL"),
        "max_loaded_models": cfg.get("OLLAMA_MAX_LOADED_MODELS"), "keep_alive": cfg.get("OLLAMA_KEEP_ALIVE"), "models_dir": cfg.get("OLLAMA_MODELS")}}


RAM_RESERVE_GB = 6.0   # system RAM always left free for Windows, Davency and Blender when a long memory spills into RAM


def ram_split(m: dict, ctx: int, budget_gb: float, ram_free_gb: float) -> dict:
    """Where a model + its KV cache at `ctx` tokens would live: GPU share, RAM share, and whether RAM can take the overflow."""
    need = need_gb(m, ctx)
    over = max(0.0, need - budget_gb)
    return {"need_gb": round(need, 2), "gpu_gb": round(min(need, budget_gb), 2), "ram_gb": round(over, 2),
            "fits_gpu": over <= 0, "fits_ram": over <= max(0.0, ram_free_gb - RAM_RESERVE_GB)}


def max_ctx_with_ram(m: dict, budget_gb: float, ram_free_gb: float) -> int:
    """Longest context (multiple of 1024, at most the model's own maximum) whose overflow still fits in free RAM."""
    if not m.get("kv_per_token"):
        return 0
    per_tok = m["kv_per_token"] / 2**30 + OVERHEAD_PER_32K / 32768
    room = budget_gb + max(0.0, ram_free_gb - RAM_RESERVE_GB) - m["size_gb"] - OVERHEAD_GB
    n = int(room / per_tok) // 1024 * 1024 if room > 0 else 0
    return min(n, int(m["max_ctx"] or n))


async def num_ctx_for(model: str, requested: int) -> tuple[int, str]:
    """Context to request for a model: the per-model setting (if any) or the request, never above the model's own maximum.
    GPU only (default): capped so model + KV cache stay on the GPU. With "Use RAM when the GPU is full" (ram_context) or Combined mode:
    the full context is kept and Demon AI (Ollama) places the part that does not fit in VRAM in system RAM, as long as free RAM
    (minus a reserve for Windows, Davency and Blender) can take it. Returns (num_ctx, note)."""
    s = C.get_settings()
    want = int((s.get("model_ctx") or {}).get(model) or 0) or int(requested)
    try:
        cat = await catalog()
        m = next((x for x in cat if x["name"] == model), None)
    except Exception:
        return want, ""
    note = ""
    if m and m.get("max_ctx") and want > int(m["max_ctx"]):
        note = f"{model} supports at most {int(m['max_ctx']):,} tokens (asked {want:,})"
        want = int(m["max_ctx"])
    if not m or not m["kv_per_token"]:
        return want, note
    try:
        budget = (await vram_budget(cat)).get("budget_gb") or 0   # already counts VRAM held by Demon models as available
    except Exception:
        return want, note
    if s.get("combined") or s.get("ram_context"):
        from . import sysmon
        r = sysmon.ram()
        ram_free = float(r.get("total_gb", 0)) - float(r.get("used_gb", 0))
        sp = ram_split(m, want, budget, ram_free)
        if sp["fits_gpu"]:
            return want, note
        if sp["fits_ram"]:
            return want, (note + "; " if note else "") + (f"{want:,} tokens: about {sp['ram_gb']:g} GB of {model} runs from system RAM "
                                                         f"({sp['gpu_gb']:g} GB on the GPU), so replies are slower")
        cap = max(4096, max_ctx_with_ram(m, budget, ram_free))
        return cap, (note + "; " if note else "") + (f"context limited to {cap:,} tokens: {want:,} would need {sp['ram_gb']:g} GB of RAM and "
                                                    f"only {max(0.0, ram_free - RAM_RESERVE_GB):.1f} GB is free (keeping {RAM_RESERVE_GB:g} GB for the system)")
    cap = fit_ctx(m, budget)
    if cap and want > cap:
        return max(4096, cap), f"context limited to {max(4096, cap):,} tokens so {model} stays on the GPU (asked {want:,}); turn on " \
                               f"'Use RAM when the GPU is full' to keep the full length"
    return want, note


async def reuse_ctx(model: str, need: int) -> int:
    """Context for a short helper call (memory, prompt, scoring). Ollama reloads a model whenever num_ctx changes, so if the model is
    already loaded with at least `need`, ask for exactly that context and the call runs on the loaded copy."""
    try:
        async with httpx.AsyncClient(timeout=3) as c:
            ps = (await c.get(f"{C.OLLAMA_URL}/api/ps")).json().get("models", [])
        cur = next((int(p.get("context_length") or 0) for p in ps if p["name"] == model), 0)
        return cur if cur >= need else need
    except (httpx.HTTPError, ValueError):
        return need


async def make_room(model: str):
    """Unload every other Demon model (they would share the 24 GB and push part of a model onto the CPU)."""
    try:
        async with httpx.AsyncClient(timeout=30) as c:
            ps = (await c.get(f"{C.OLLAMA_URL}/api/ps")).json().get("models", [])
            for p in ps:
                if p["name"] != model:
                    await c.post(f"{C.OLLAMA_URL}/api/generate", json={"model": p["name"], "keep_alive": 0})
    except httpx.HTTPError:
        pass


async def load(model: str, num_ctx: int, keep_alive: str = "30m") -> dict:
    await make_room(model)
    t0 = time.time()
    async with httpx.AsyncClient(timeout=600) as c:
        r = await c.post(f"{C.OLLAMA_URL}/api/generate", json={"model": model, "prompt": "", "keep_alive": keep_alive, "options": {"num_ctx": int(num_ctx)}})
        if r.status_code != 200:
            raise RoutingError(f"Ollama could not load {model}: HTTP {r.status_code} {r.text[:200]}")
        ps = (await c.get(f"{C.OLLAMA_URL}/api/ps")).json().get("models", [])
    p = next((x for x in ps if x["name"] == model), None)
    if not p:
        raise RoutingError(f"{model} did not stay loaded")
    size, vram = p.get("size", 0) / 2**30, p.get("size_vram", 0) / 2**30
    return {"model": model, "seconds": round(time.time() - t0, 1), "context": p.get("context_length"), "size_gb": round(size, 2), "vram_gb": round(vram, 2),
            "on_gpu": vram >= size - 0.05, "cpu_gb": round(max(0.0, size - vram), 2)}


async def unload(model: str) -> dict:
    async with httpx.AsyncClient(timeout=60) as c:
        await c.post(f"{C.OLLAMA_URL}/api/generate", json={"model": model, "keep_alive": 0})
        for _ in range(20):
            ps = (await c.get(f"{C.OLLAMA_URL}/api/ps")).json().get("models", [])
            if not any(p["name"] == model for p in ps):
                return {"model": model, "unloaded": True}
            await asyncio.sleep(0.5)
    return {"model": model, "unloaded": False}
