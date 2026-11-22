"""ContextWindowManager: context presets checked against the real model and GPU, token budgets, and compaction.

Presets are requests, not promises: each one is checked against the model's own context limit (from Ollama) and against the VRAM
the model + its KV cache would need at that length (routing.need_gb / fit_ctx, calibrated with nvidia-smi on this RTX 3090).
A preset that does not fit is offered as 'not available' with the reason; Combined mode (Settings) may still run it with part
of the model in system RAM, which is slower and labelled as such.

Compaction: when a chat no longer fits its budget, the older messages are summarised by Demon into a structured summary that is
stored in the project database BEFORE the request goes out. Pinned instructions and picture references are never summarised away:
they are sent verbatim with every request.
"""
import json
import re

import httpx

from .. import config as C, db, routing
from . import memory, tokens

PRESETS = {
    "fast": {"label": "FAST", "tokens": 8192, "use": "Short questions, quick answers"},
    "balanced": {"label": "BALANCED", "tokens": 16384, "use": "Normal coding and picture work"},
    "project": {"label": "PROJECT", "tokens": 32768, "use": "Project-wide reasoning, multi-step generation and debugging"},
    "extended": {"label": "EXTENDED", "tokens": 65536, "use": "Large project analysis (only when the model and GPU allow it)"},
    "long": {"label": "LONG", "tokens": 131072, "use": "Very long conversations and whole-project context (part of the model in RAM)"},
    "max": {"label": "MAX (2 lakh)", "tokens": 200000, "use": "The longest memory: 200,000 tokens (part of the model in RAM, slower replies)"},
}
REPLY_RESERVE = 0.25      # share of the window kept free for the answer (and thinking)
COMPACT_AT = 0.85         # compact when the request would use more than this share of its budget
KEEP_RECENT = 6           # newest messages always sent word for word


def preset_for(tokens_: int) -> str:
    return min(PRESETS, key=lambda k: abs(PRESETS[k]["tokens"] - int(tokens_ or 16384)))


async def presets(model: str) -> dict:
    """Every preset with whether this model can run it fully on the GPU right now."""
    s = C.get_settings()
    out = {"model": model, "combined_mode": bool(s.get("combined")), "ram_context": bool(s.get("ram_context")), "presets": []}
    try:
        cat = await routing.catalog()
        m = next((x for x in cat if x["name"] == model), None)
        budget = (await routing.vram_budget(cat)).get("budget_gb") or 0
    except routing.RoutingError as e:
        out["error"] = str(e)
        m, budget = None, 0
    gpu_max = routing.fit_ctx(m, budget) if m else 0
    out.update({"model_max": (m or {}).get("max_ctx"), "gpu_max": gpu_max, "budget_gb": budget,
                "kv_type": (m or {}).get("kv_type"), "model_gb": (m or {}).get("size_gb")})
    for k, p in PRESETS.items():
        n = p["tokens"]
        row = {"key": k, **p, "need_gb": round(routing.need_gb(m, n), 2) if m and m.get("kv_per_token") else None}
        if not m:
            row.update(available=False, reason="model not found in Demon AI")
        elif m.get("max_ctx") and n > int(m["max_ctx"]):
            row.update(available=False, reason=f"{model} supports at most {int(m['max_ctx']):,} tokens")
        elif not m.get("kv_per_token"):
            row.update(available=True, on_gpu=None, reason="VRAM need unknown for this model type")
        elif n <= gpu_max:
            row.update(available=True, on_gpu=True, reason=f"needs about {row['need_gb']} GB of {budget} GB free for Demon")
        elif s.get("combined") or s.get("ram_context"):
            from .. import sysmon
            r = sysmon.ram()
            sp = routing.ram_split(m, n, budget, float(r.get("total_gb", 0)) - float(r.get("used_gb", 0)))
            row.update(ram_gb=sp["ram_gb"])
            if sp["fits_ram"]:
                row.update(available=True, on_gpu=False, reason=f"needs about {row['need_gb']} GB: {sp['gpu_gb']} GB on the GPU, {sp['ram_gb']} GB in system RAM (slower replies)")
            else:
                row.update(available=False, reason=f"needs about {sp['ram_gb']} GB of system RAM beyond the GPU, more than is free now")
        else:
            row.update(available=False, reason=f"needs about {row['need_gb']} GB of VRAM; {budget} GB is free for Demon (longest that fits: {gpu_max:,} tokens). "
                                               "Turn on 'Use RAM when the GPU is full' to allow it")
        out["presets"].append(row)
    return out


def chosen(cid: str) -> str | None:
    p = memory.for_conversation(cid, create_missing=False)
    return (p or {}).get("settings", {}).get("context_preset")


async def set_preset(cid: str, key: str, model: str) -> dict:
    if key not in PRESETS:
        raise ValueError("unknown context preset")
    info = await presets(model)
    row = next(r for r in info["presets"] if r["key"] == key)
    if not row["available"]:
        raise ValueError(f"{row['label']} is not available for {model}: {row['reason']}")
    p = memory.for_conversation(cid)
    memory.update_settings(p["id"], {"context_preset": key})
    memory.event(p["id"], "decision", f"context preset set to {row['label']} ({row['tokens']:,} tokens) for {model}")
    return row


def budget(num_ctx: int) -> int:
    """Tokens a request may use: the window minus what is kept for the answer."""
    return int(num_ctx * (1 - REPLY_RESERVE))


# ------------------------------------------------------------------ constraints that must survive compaction
MAX_RULE_MESSAGE = 800
RULE = re.compile(r"\b(must|never|always|do not|don't|dont|keep|preserve|only|without|make sure|avoid|exactly)\b", re.I)


def extract_constraints(text: str) -> list[str]:
    """Sentences of a user message that state a rule ("keep the cockpit", "never change the colours"). Rule-based, so it is
    predictable: they are pinned word for word, not paraphrased by a model."""
    out = []
    if len(text or "") > MAX_RULE_MESSAGE:   # pasted notes or code are content, not instructions (in testing 9 lines of pasted notes got pinned)
        return out
    for s in re.split(r"(?<=[.!?])\s+|\n+", text or ""):
        s = s.strip(" -*\t")
        if 12 <= len(s) <= 300 and RULE.search(s) and not s.endswith("?"):
            out.append(s)
    return out[:6]


SUMMARY_PROMPT = """Summarise this earlier part of a conversation between a user and an AI assistant, so the assistant can continue
the same work without it. Keep every concrete fact: names, numbers, file names, decisions, what was generated (pictures, models,
code), corrections the user asked for, what the user approved or rejected, and open tasks. Do not add anything that is not in the
text. Reply ONLY with JSON: {"goal": str, "decisions": [str], "constraints": [str], "generated": [str], "corrections": [str],
"open_items": [str], "notes": [str]}

CONVERSATION:
"""


async def summarise(model: str, messages: list[dict], num_ctx: int) -> dict:
    text = "\n".join(f"{m['role'].upper()}: {m['content']}" for m in messages)
    limit = budget(num_ctx) - 1500
    n, _ = tokens.count(text, model)
    if n > limit:   # summarise the newest part that fits; the part before it was already in an earlier summary or is dropped with a note
        text = text[-int(len(text) * limit / n):]
    async with httpx.AsyncClient(timeout=httpx.Timeout(600, connect=10)) as c:
        r = await c.post(f"{C.OLLAMA_URL}/api/chat", json={"model": model, "stream": False, "think": False, "format": "json",
                                                           "keep_alive": "30m", "options": {"num_ctx": num_ctx, "temperature": 0.2},
                                                           "messages": [{"role": "user", "content": SUMMARY_PROMPT + text}]})
        r.raise_for_status()
        raw = r.json()["message"]["content"]
    try:
        d = json.loads(raw)
    except ValueError:
        d = {"notes": [raw.strip()[:4000]]}
    return {k: d.get(k) or [] for k in ("decisions", "constraints", "generated", "corrections", "open_items", "notes")} | {"goal": d.get("goal") or ""}


def summary_text(s: dict) -> str:
    try:
        d = json.loads(s["text"])
    except (TypeError, ValueError):
        return s.get("text") or ""
    lines = [f"Goal: {d.get('goal')}"] if d.get("goal") else []
    for k, title in (("decisions", "Decisions"), ("constraints", "Constraints"), ("generated", "Generated so far"),
                     ("corrections", "Corrections asked for"), ("open_items", "Open items"), ("notes", "Notes")):
        if d.get(k):
            lines.append(title + ":\n" + "\n".join(f"- {x}" for x in d[k]))
    return "\n".join(lines)


def history_after(cid: str, summary: dict | None) -> list[dict]:
    hist = [m for m in db.list_messages(cid) if m["role"] in ("user", "assistant")]
    if summary:
        hist = [m for m in hist if m["created"] > summary["upto_ts"]]
    return hist
