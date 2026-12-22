"""Which local Demon model does each job, and whether it fits on the GPU.

- catalog():   every installed Ollama model with its real capabilities (vision / tools / thinking), size, quantisation,
               architecture and an exact KV-cache size per token, read from Ollama's own /api/show.
- pick(task):  the model for a task. A model pinned in Settings must be installed and able to do the task, otherwise a
               RoutingError explains what is wrong; nothing is silently swapped for another model.
- fit_ctx():   the longest context that keeps a model fully on the GPU, measured against free VRAM now.
- make_room(): unloads other Demon models before a big one loads, so two large models never share the GPU.
"""
import asyncio, json, math, os, re, time, weakref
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
    bpe = {"f16": 2.0, "q8_0": 34 / 32, "q4_0": 18 / 32}[ktype]
    rank = g("attention.kv_lora_rank")
    if rank:   # multi-head latent attention (DeepSeek style, e.g. GLM-4.7-Flash): one compressed latent + rope key per layer and token
        return int(layers * (int(rank) + int(g("rope.dimension_count") or 64)) * bpe)
    kvh = g("attention.head_count_kv") or g("attention.head_count")
    heads = g("attention.head_count")
    heads = max(heads) if isinstance(heads, list) else heads
    kl = g("attention.key_length") or (int(g("embedding_length")) // int(heads) if heads and g("embedding_length") else None)
    if not (kvh and kl):
        return None
    vl = g("attention.value_length") or kl
    pattern = g("attention.sliding_window_pattern")   # True = sliding-window layer: its cache has a fixed size, it does not grow
    if isinstance(pattern, list) and g("attention.sliding_window"):
        full = [i for i, swa in enumerate(pattern[:layers]) if not swa]
        return int(sum(int(kvh[i] if isinstance(kvh, list) else kvh) for i in full) * (int(kl) + int(vl)) * bpe)
    if isinstance(kvh, list):
        kvh = max(kvh)
    interval = g("full_attention_interval")
    if interval:
        full = layers // int(interval)
    elif g("attention.sliding_window") and arch == "gpt-oss":   # gpt-oss alternates sliding-window and full layers
        full = layers // 2
    else:
        full = layers
    return int(full * int(kvh) * (int(kl) + int(vl)) * bpe)


def kv_fixed_bytes(info: dict, arch: str, ktype: str = "f16") -> int:
    """Cache of the sliding-window layers: a fixed size (window + one batch), whatever the context length."""
    g = lambda k: info.get(f"{arch}.{k}")
    win = g("attention.sliding_window")
    if not win or not g("block_count"):
        return 0
    layers = int(g("block_count")) - int(g("nextn_predict_layers") or 0)
    bpe = {"f16": 2.0, "q8_0": 34 / 32, "q4_0": 18 / 32}[ktype]
    kvh = g("attention.head_count_kv") or g("attention.head_count") or 0
    kl = g("attention.key_length_swa") or g("attention.key_length") or 0
    vl = g("attention.value_length_swa") or g("attention.value_length") or kl
    pattern = g("attention.sliding_window_pattern")
    swa = [i for i, s in enumerate(pattern[:layers]) if s] if isinstance(pattern, list) else (list(range(layers // 2)) if arch == "gpt-oss" else [])
    return int(sum(int(kvh[i] if isinstance(kvh, list) else kvh) for i in swa) * (int(kl) + int(vl)) * (int(win) + 512) * bpe)


def _version(m: dict) -> float:
    s = f"{m.get('basename') or ''} {m['name']}"
    v = re.search(r"(\d+(?:\.\d+)?)", s.split(":")[0])
    try:
        return float(v.group(1)) if v else 0.0
    except ValueError:
        return 0.0


_clients: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()


def http() -> httpx.AsyncClient:
    """One reused HTTP client per event loop for Ollama and Davency status calls: opening a new one costs ~0.2 s each time."""
    loop = asyncio.get_running_loop()
    c = _clients.get(loop)
    if c is None or c.is_closed:
        c = httpx.AsyncClient(timeout=httpx.Timeout(30, connect=5))
        _clients[loop] = c
    return c


async def catalog() -> list[dict]:
    """Installed models with capabilities, size, architecture, KV size per token and what is loaded now."""
    try:
        if True:
            c = http()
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
            "kv_fixed_gb": round(kv_fixed_bytes(info, arch, kt) / 2**30, 3),
        }
        m["version"] = _version(m)
        _caps[m["name"]] = list(m["caps"])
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
    """VRAM a model needs at ctx tokens. Models measured on this 3090 (BEST_CTX) are anchored to that real figure and only the
    difference in context is estimated; others use the formula (on the safe side, about 0.5-2 GB high)."""
    per_tok = (m["kv_per_token"] or 0) / 2**30 + OVERHEAD_PER_32K / 32768
    meas = BEST_CTX.get(m.get("name") or "")
    if meas and m.get("kv_per_token"):
        return meas[1] + per_tok * (ctx - meas[0])
    kv = (m["kv_per_token"] or 0) * ctx / 2**30 + (m.get("kv_fixed_gb") or 0)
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
        if True:
            d = ((await http().get(f"{C.COMFY_URL}/system_stats", timeout=3)).json().get("devices") or [{}])[0]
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
    base = need_gb(m, 0)   # weights + fixed caches + buffers (anchored to the measurement when there is one)
    room = budget_gb - base
    if room <= 0:
        return 0
    n = int(room / per_tok) // 1024 * 1024
    return min(n, int(m["max_ctx"] or n))


# ---------------------------------------------------------------- best context per model (the Thinking slider's "King")
# Measured on this RTX 3090 on 15 Dec 2026 (side-chat benchmark, E:\AI\Reports\RTX3090_Model_Report.pdf, section 12; q8_0 KV cache,
# flash attention on): the largest context that stays 100% on the GPU with at least 1 GB of the card free while the desktop uses
# its normal ~2 GB, filled to ~90% and checked (each model found a note planted near the start). Second value: the model's real
# card use at that context (nvidia-smi, desktop excluded). gemma4 160K and qwen3.8 112K also loaded, but only with a smaller
# desktop share; glm 128K loaded but wrote at 4 tok/s.
BEST_CTX = {
    "qwen3.8:27b": (98304, 20.8),
    "gemma4:26b-a4b-it-mtp-q4_K_M": (131072, 20.7),
    "qwen3-coder:30b": (81920, 21.0),
    "glm-4.7-flash:latest": (98304, 20.7),
    "gpt-oss:20b": (131072, 14.2),
    "qwen3.5:4b": (262144, 9.2),
    "llama3.2:latest": (131072, 10.4),
}
# The user's "RTX 3090 Local AI Model Guide" (section 5, starting contexts): used for other tags of the same models, which were not
# measured (a different quantisation needs a different amount of memory).
GUIDE_FAMILY = {"qwen3.5": 32768, "gemma4": 65536, "qwen3.8": 32768, "qwen3-coder": 32768, "gpt-oss": 32768, "glm-4.7-flash": 32768}
# Thinking per model, measured on this 3090 (report section 7b and the side-chat recheck of 15 Dec 2026, God's Eye's reasoning
# puzzles, temperature 0). gemma4 with thinking on: 3 of 6 right, the other 3 thought for all 16,000 tokens and never answered;
# thinking off: 6 of 6. GLM-4.7-Flash: 5 puzzles right within 6,000 thinking tokens, the 6th thought for 16,000 tokens (4.6 min)
# without an answer.
THINK_POLICY = {
    "gemma4": ("off", None, "Thinking is off for gemma4: with it on, gemma4 often never gave an answer (measured on this PC)"),
    "glm-4.7-flash": ("capped", 6000, None),
}
# Every other model that thinks: stopped after this many thinking tokens without an answer. Normal answers stay far below it
# (qwen3.8's longest King answer in the level test: about 5,500 tokens per pass); without it, qwen3.5:4b at King (256K context)
# once thought for 205,000 tokens (30+ minutes) on one puzzle and never answered.
THINK_DEFAULT_CAP = 16000
THINK_CAP_NOTE = "{model} thought for {n:,} tokens without answering: asking it again without thinking"


_caps: dict[str, list] = {}   # model -> capabilities, filled by catalog()


def think_for(model: str, want: bool) -> tuple[bool, int | None, str]:
    """(think, cap on thinking tokens before an answer starts or None, note for the user) for this model and the requested thinking."""
    caps = _caps.get(model)
    if want and caps is not None and "thinking" not in caps:   # Ollama refuses think=true for these ("does not support thinking")
        return False, None, f"{model} has no thinking mode: it answers directly"
    pol = THINK_POLICY.get((model or "").split(":")[0])
    if not want:
        return False, None, ""
    if not pol:
        return True, THINK_DEFAULT_CAP, ""
    mode, cap, note = pol
    if mode == "off":
        return False, None, note or ""
    return True, cap, ""


# Context for each Thinking level: Low ... King rise in even steps from a quarter of the model's best context to all of it (every
# level different, as the user asked; changing level reloads the model in Demon AI, a few seconds). The last level, Max, is the
# model's own full window (each model's maximum differs); the part that does not fit the GPU runs from system RAM.
EFFORT_STEPS = 7               # Low, Medium, High, Extra, Deep, Ultra, King
MAX_LEVEL = EFFORT_STEPS       # index of Max
KING_LEVEL = EFFORT_STEPS - 1
LADDER_FLOOR = 8192


def best_ctx(m: dict | None, name: str, settings: dict | None = None, card_gb: float | None = None) -> tuple[int, str]:
    """(tokens, where the number comes from) for the top Thinking level. Your own per-model setting wins, then the measurement on
    this 3090, then your guide (for other tags of the same models)."""
    s = settings if settings is not None else C.get_settings()
    cap = int((m or {}).get("max_ctx") or 0) or 10**9
    own = int((s.get("model_ctx") or {}).get(name) or 0)
    if own:
        return min(own, cap), "your setting in Settings > Models"
    if name in BEST_CTX:
        return min(BEST_CTX[name][0], cap), f"measured on this 3090 ({BEST_CTX[name][1]:g} GB of the card at that length, all on the GPU)"
    fam = name.split(":")[0]
    if fam in GUIDE_FAMILY:
        return min(GUIDE_FAMILY[fam], cap), "your RTX 3090 guide"
    if m and m.get("kv_per_token") and card_gb:
        for c in (32768, 16384, 8192):
            if c <= cap and need_gb(m, c) <= card_gb:
                return c, "largest of 32K / 16K / 8K that fits this GPU (model not in your guide)"
    return min(8192, cap), "8K default (model not in your guide)"


SMALL_STEPS = [4096, 8192, 16384, 32768]   # Low, Medium, High, Extra in the default slider


def ladder(best: int, floor: int = LADDER_FLOOR, full: int | None = None, legacy: bool | None = None) -> list[int]:
    """Context for each Thinking level, Low ... King (= best), then Max (= the model's full window).
    Default: Low 4K, Medium 8K, High 16K, Extra 32K, then Deep and Ultra in even ratio steps from 32K up to King.
    legacy (the "Legacy slider" setting): even steps from a quarter of King up to King.
    floor >= 32K (the Code tab, which reads files): always even steps from the floor up to King."""
    if legacy is None:
        legacy = bool(C.get_settings().get("legacy_ladder"))
    if legacy or floor >= 32768:
        low = min(best, max(floor, best // 4))
        steps = [(low + (best - low) * i // (EFFORT_STEPS - 1)) // 1024 * 1024 for i in range(EFFORT_STEPS)]
    else:
        steps = [min(c, best) for c in SMALL_STEPS]
        base = min(SMALL_STEPS[-1], best)
        ratio = (best / base) ** (1 / 3)
        steps += [min(best, int(base * ratio ** i) // 1024 * 1024) for i in (1, 2)]
    steps = steps[:EFFORT_STEPS - 1] + [best]
    return steps + [max(best, int(full or best))]


def _level(effort) -> int:
    try:
        return max(0, min(MAX_LEVEL, int(effort)))
    except (TypeError, ValueError):
        return 1


async def effort_ctx(model: str, effort, floor: int = LADDER_FLOOR) -> tuple[int, str]:
    """Context for a chat or Code turn at this Thinking level: a share of the model's best context (King = all of it)."""
    try:
        m = next((x for x in await catalog() if x["name"] == model), None)
    except RoutingError:
        m = None
    best, src = best_ctx(m, model)
    return ladder(best, floor, (m or {}).get("max_ctx"))[_level(effort)], src


def is_full(effort) -> bool:
    """Max: the whole window; it may use system RAM for what does not fit the GPU (whatever the RAM setting)."""
    return _level(effort) == MAX_LEVEL


def _k(n: int) -> str:
    return f"{round(n / 1024)}K"


LEVEL_NAMES = ["Low", "Medium", "High", "Extra", "Deep", "Ultra", "King", "Max"]
LEVEL_RESULTS = Path(__file__).with_name("level_results.json")   # written by E:\AI\Reports\level_test\make_report.py
_lr = {"mtime": None, "data": {}}


def level_results() -> dict:
    """{model: {level: {"right", "n", "avg_s"}}} from the level test (cached; re-read when the file changes)."""
    try:
        mt = LEVEL_RESULTS.stat().st_mtime
    except OSError:
        return {}
    if mt != _lr["mtime"]:
        try:
            raw = json.loads(LEVEL_RESULTS.read_text(encoding="utf-8")).get("models") or {}
            _lr.update(mtime=mt, data={m: {int(k): v for k, v in lv.items()} for m, lv in raw.items()})
        except (OSError, ValueError):
            _lr.update(mtime=mt, data={})
    return _lr["data"]


def best_level(model: str) -> tuple[int, dict] | None:
    """The measured best level for this model: most right answers; a tie goes to the lower, faster level. None = not measured."""
    lv = level_results().get(model)
    if not lv:
        return None
    lvl = max(lv, key=lambda k: (lv[k]["right"] / max(1, lv[k]["n"]), -k))
    return lvl, lv


def recommend_why(m: dict, best: int, full: int, src: str) -> str:
    """Why the slider's dot sits where it does for this model."""
    name = m["name"]
    measured = best_level(name)
    if measured:
        lvl, lv = measured
        scores = ", ".join(f"{LEVEL_NAMES[k]} {v['right']}/{v['n']} in {v['avg_s']:g} s" for k, v in sorted(lv.items()))
        why = [f"Measured on this PC with God's Eye's 6 reasoning and 6 coding questions: {scores} per answer."
               + (" A tie goes to the faster level." if sum(1 for v in lv.values() if v["right"] == lv[lvl]["right"]) > 1 else "")
               + " With 12 questions, one answer is within noise."]
    else:
        why = [f"Not measured yet: King by design. {_k(best)} of context that stays fully on the GPU"
               + (" (measured here)" if src.startswith("measured") else " (from your guide)")
               + ", and the most careful answering: it plans, answers, then reviews its answer twice."]
    think, cap, note = think_for(name, True)
    if "thinking" not in (m.get("caps") or []):
        why.append(f"{name} has no thinking mode, so it answers directly; the reviews still check the answer.")
    elif not think:
        why.append("Thinking stays off for this model: with it on it often never gave an answer (measured here).")
    elif cap:
        why.append(f"Its thinking is capped at {cap:,} tokens, then it answers without thinking.")
    if full > best:
        why.append(f"King is its biggest context fully on the GPU ({_k(best)}); Max reaches its full {_k(full)}, but the rest runs "
                   "from system RAM, which is much slower.")
    else:
        why.append(f"King ({_k(best)}) is already its full window, so Max adds nothing.")
    return " ".join(why)


async def context_table() -> dict:
    """Best context and the per-level ladder for every installed model (the Thinking menu shows it)."""
    cat = await catalog()
    gpu = await asyncio.to_thread(services.gpu_info)
    card = (gpu.get("total_mb", 0) / 1024 - 1.6) if gpu.get("available") else None
    out = {}
    for m in cat:
        best, src = best_ctx(m, m["name"], card_gb=card)
        full = int(m.get("max_ctx") or best)
        over = round(need_gb(m, full) - card, 1) if (m.get("kv_per_token") and card) else None   # GB of the full window beyond the GPU
        out[m["name"]] = {"best": best, "source": src, "ladder": ladder(best, full=full), "code_ladder": ladder(best, 32768, full),
                          "ladders": {"new": ladder(best, full=full, legacy=False), "legacy": ladder(best, full=full, legacy=True)},
                          "max_ctx": m.get("max_ctx"), "need_gb_at_best": round(need_gb(m, best), 2) if m.get("kv_per_token") else None,
                          "full": full, "full_ram_gb": max(0.0, over) if over is not None else None,
                          "recommended": (best_level(m["name"]) or (KING_LEVEL,))[0], "recommended_measured": bool(best_level(m["name"])),
                          "recommended_why": recommend_why(m, best, full, src)}
    return {"levels": ["Low", "Medium", "High", "Extra", "Deep", "Ultra", "King", "Max"], "models": out}


# ---------------------------------------------------------------- routing
def pinned(task: str) -> str:
    s = C.get_settings()
    if task == "chat":
        return s.get("preferred_model") or ""
    return (s.get("routing") or {}).get(task) or ""


# Automatic choice for the models measured on this 3090 (RTX3090_Model_Report.pdf, "Ranking" and "Best model per task", 15 Dec 2026).
# Version numbers cannot be compared across model families (GLM "4.7" is not newer than Qwen "3.8"), so measured models follow the
# report: overall qwen3.8 > gemma4 > qwen3-coder > gpt-oss > qwen3.5:4b > glm > llama3.2; for code qwen3-coder first (6/6 coding).
RANK = {
    "*": ["qwen3.8:27b", "gemma4:26b-a4b-it-mtp-q4_K_M", "qwen3-coder:30b", "gpt-oss:20b", "qwen3.5:4b", "glm-4.7-flash:latest", "llama3.2:latest"],
    "code": ["qwen3-coder:30b", "qwen3.8:27b", "gpt-oss:20b", "gemma4:26b-a4b-it-mtp-q4_K_M", "qwen3.5:4b", "glm-4.7-flash:latest", "llama3.2:latest"],
    # chat: responsive first (user, 22 Dec 2026). gemma4 writes ~160 tok/s against qwen3.8's ~80, at nearly the same quality
    # (report: 2nd overall; level test 12/12 at King, 11/12 at Medium).
    "chat": ["gemma4:26b-a4b-it-mtp-q4_K_M", "qwen3.8:27b", "qwen3-coder:30b", "gpt-oss:20b", "qwen3.5:4b", "glm-4.7-flash:latest", "llama3.2:latest"],
}


def _score(m: dict, fits: bool, task: str = "*") -> float:
    order = RANK.get(task) or RANK["*"]
    if m["name"] in order:   # measured here: above every model that was not measured
        q = 1000 - 10 * order.index(m["name"])
    else:                    # not measured: newer generation first, then size; MoE models rank below dense ones of similar size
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
    best = max(cands, key=lambda m: _score(m, need_gb(m, want) <= budget, task))
    fits = need_gb(best, want) <= budget
    ranked = best["name"] in (RANK.get(task) or RANK["*"])
    why = (f"Automatic: {'best for this task in the benchmark measured on this PC' if ranked else 'best installed model for this task'}"
           f"{'' if fits else ' (does not fully fit on the GPU right now, part runs on the CPU)'}")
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
    card = (b["total_gb"] - 1.6) if b.get("available") else None
    for m in cat:
        m["fit_ctx"] = fit_ctx(m, budget)
        m["ctx_setting"] = int(per_ctx.get(m["name"]) or 0)
        m["best_ctx"], m["best_source"] = best_ctx(m, m["name"], {}, card)   # the guide's value (what Automatic means)
        m["ladder"] = ladder(best_ctx(m, m["name"], s, card)[0], full=m.get("max_ctx"))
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
    room = budget_gb + max(0.0, ram_free_gb - RAM_RESERVE_GB) - m["size_gb"] - OVERHEAD_GB - (m.get("kv_fixed_gb") or 0)
    n = int(room / per_tok) // 1024 * 1024 if room > 0 else 0
    return min(n, int(m["max_ctx"] or n))


async def num_ctx_for(model: str, requested: int, own: bool = True, allow_ram: bool = False, gpu_only: bool = False) -> tuple[int, str]:
    """Context to request for a model: the per-model setting (if any, and own=True) or the request, never above the model's own
    maximum. own=False: the request already comes from the Thinking ladder (which starts from the per-model setting).
    allow_ram=True (the Max level): keep the window even when it does not fit the GPU, as with "Use RAM when the GPU is full".
    gpu_only=True (levels up to King): always stay on the GPU, whatever the RAM setting (RAM makes replies much slower).
    GPU only (default): capped so model + KV cache stay on the GPU. With "Use RAM when the GPU is full" (ram_context) or Combined mode:
    the full context is kept and Demon AI (Ollama) places the part that does not fit in VRAM in system RAM, as long as free RAM
    (minus a reserve for Windows, Davency and Blender) can take it. Returns (num_ctx, note)."""
    s = C.get_settings()
    want = (int((s.get("model_ctx") or {}).get(model) or 0) if own else 0) or int(requested)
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
    if (s.get("combined") or s.get("ram_context") or allow_ram) and not gpu_only:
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
        c = http()
        ps = (await c.get(f"{C.OLLAMA_URL}/api/ps")).json().get("models", [])
        for p in ps:
            if p["name"] != model:
                await c.post(f"{C.OLLAMA_URL}/api/generate", json={"model": p["name"], "keep_alive": 0})
    except httpx.HTTPError:
        pass


async def loaded_info(model: str) -> dict | None:
    """{context, on_gpu} of this model if Ollama has it loaded now, else None."""
    try:
        ps = (await http().get(f"{C.OLLAMA_URL}/api/ps")).json().get("models", [])
    except (httpx.HTTPError, ValueError):
        return None
    p = next((x for x in ps if x["name"] == model), None)
    if not p:
        return None
    return {"context": int(p.get("context_length") or 0), "on_gpu": p.get("size_vram", 0) >= p.get("size", 0) - 2**26}


async def chat_ctx(model: str, effort, floor: int = LADDER_FLOOR) -> tuple[int, str]:
    """The context a chat or Code turn at this Thinking level uses, and a note for the user.
    - Already loaded with at least that context, fully on the GPU: reuse it (Ollama reloads a model whenever num_ctx changes;
      the context is only a ceiling, so a bigger one costs nothing).
    - Otherwise the level's context, kept on the GPU (trimmed when other programs hold VRAM) for every level up to King;
      Max is the one level that may put part of the model in system RAM."""
    want, _ = await effort_ctx(model, effort, floor)
    full = is_full(effort)
    cur = await loaded_info(model)
    if cur and cur["context"] >= want and (cur["on_gpu"] or full):
        return cur["context"], ""
    if cur and cur["on_gpu"]:
        # Growing means a reload anyway. The room estimate has to guess what the loaded copy holds, and a guess that is a little
        # low made Ollama hang for 5 minutes loading 94K where 88K was the real limit. So: keep a context that is nearly there,
        # otherwise unload first and measure the free VRAM with nothing of this model loaded.
        guess, _ = await num_ctx_for(model, want, own=False, allow_ram=full, gpu_only=not full)
        if cur["context"] >= int(guess * 0.85):
            return cur["context"], ""
        await unload(model)
    return await num_ctx_for(model, want, own=False, allow_ram=full, gpu_only=not full)


ACTIVE = {"n": 0}   # chat / Code answers being generated now: a warm-up never unloads a model in use


_warming: dict = {"key": None}


async def warm(model: str, effort, floor: int = LADDER_FLOOR) -> dict:
    """Load the model now at the context its next message will use, so that message starts at once."""
    if ACTIVE["n"]:
        return {"warmed": False, "why": "an answer is being generated"}
    from . import jobs
    if any(j["status"] == "running" and j["kind"] in ("image", "video", "model3d", "prompt3d", "retopo3d") for j in jobs._jobs.values()):
        return {"warmed": False, "why": "a generation job is using the GPU"}
    await make_room(model)
    ctx, note = await chat_ctx(model, effort, floor)
    cur = await loaded_info(model)
    if cur and cur["context"] == ctx:
        return {"warmed": True, "already": True, "ctx": ctx}
    key = (model, ctx)
    if _warming["key"] == key:
        return {"warmed": True, "loading": True, "ctx": ctx}
    _warming["key"] = key
    await jobs.gpu_prepare("llm")

    async def go():
        try:
            # one real token, not just a load: the first generation after a load also prepares the GPU kernels for this context
            # (measured: 9.5 s for the first King answer after a load-only warm-up, 0.4 s once one token had been generated)
            await http().post(f"{C.OLLAMA_URL}/api/generate", json={"model": model, "prompt": "Hi", "stream": False, "think": False,
                                                                     "keep_alive": "10m", "options": {"num_ctx": int(ctx), "num_predict": 1}},
                              timeout=600)
        except httpx.HTTPError:
            pass
        finally:
            _warming["key"] = None
    asyncio.create_task(go())
    return {"warmed": True, "loading": True, "ctx": ctx, "note": note}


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
    if True:
        c = http()
        await c.post(f"{C.OLLAMA_URL}/api/generate", json={"model": model, "keep_alive": 0})
        for _ in range(20):
            ps = (await c.get(f"{C.OLLAMA_URL}/api/ps")).json().get("models", [])
            if not any(p["name"] == model for p in ps):
                return {"model": model, "unloaded": True}
            await asyncio.sleep(0.5)
    return {"model": model, "unloaded": False}
