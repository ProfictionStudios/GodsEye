"""Task-based AI routing: which provider answers which kind of request.

Off by default: every chat request goes to the active agent. With automatic routing on, a request is sorted into a task by plain
keyword rules (shown below, nothing hidden) and sent to the first AVAILABLE provider in that task's list. A task you set by hand
always wins. Nothing is ever switched silently: the reply says which provider answered and why, and when a provider fails the
error is shown; another provider is tried only when you turned "automatic fallback" on.
3D, texture, mesh repair, retopology and PBR are not agent tasks: they always run on the local 3D models and Blender.
"""
import re

from .. import config as C
from . import providers as P

AGENT_TASKS = {
    "chat": {"name": "Conversation", "auto": ["@active"], "rule": "the active agent"},
    "coding": {"name": "General coding", "auto": [*P.CODING, "@active"],
               "match": r"```|\bstack ?trace\b|\btraceback\b|\bexception\b|\bcompile (error|fails?)\b|\b(write|fix|debug|refactor) (a |the |this |my )?(code|function|script|bug|class)\b|\b(typescript|javascript|python|c\+\+|rust|golang)\b",
               "rule": "first available coding agent: Claude Code, Codex, Gemini CLI, OpenCode, Kimi Code, then the active agent"},
    "unity_csharp": {"name": "Unity C# coding", "auto": [*P.CODING, "@active"],
                     "match": r"\bunity\b|monobehaviou?r|\bc#|\.cs\b|scriptableobject|\bprefab\b|\burp\b|\bhdrp\b",
                     "rule": "first available coding agent (same order as General coding)"},
    "blender_python": {"name": "Blender Python", "auto": [*P.CODING, "@active"],
                       "match": r"\bbpy\b|blender\s+(python|script|add-?on|operator)|geometry nodes",
                       "rule": "first available coding agent (same order); God's Eye's own Blender tools stay local"},
    "architecture": {"name": "Complex architecture", "auto": ["claude", "codex", "gemini", "@active"],
                     "match": r"\barchitect(ure)?\b|system design|\bscal(e|ing|ability)\b.*\b(system|backend)\b|design (the|a) (system|backend|pipeline)",
                     "rule": "strongest available reasoning agent: Claude Code, Codex, Gemini CLI, then the active agent"},
    "project_analysis": {"name": "Project analysis", "auto": ["claude", "codex", "gemini", "@active"],
                         "match": r"analy[sz]e (the|my|this) (project|code ?base|repo)|code ?base (review|overview)|audit (the|my|this) (project|code)",
                         "rule": "strongest available reasoning agent (same order as Complex architecture)"},
}
ORDER = ["unity_csharp", "blender_python", "project_analysis", "architecture", "coding"]   # first match wins; nothing matched = chat
FIXED_TASKS = {   # not agent work: always local
    "3d_reconstruction": ("3D reconstruction", "the default single-picture model in Settings > 3D Generation Models"),
    "multiview": ("Multi-view generation", "the default multi-view model in Settings > 3D Generation Models; missing views are drawn by MiniMax H3"),
    "texture": ("Texture generation", "the 3D model's own texture stage (TRELLIS.2 / Pixal3D) baked onto the game mesh in 3D Engine (Blender)"),
    "mesh_repair": ("Mesh repair", "3D Engine (Blender): weld, fill holes, remove fragments, non-manifold repair"),
    "retopology": ("Retopology", "3D Engine (Blender): QuadriFlow quads, decimation fallback"),
    "pbr": ("PBR baking", "3D Engine (Blender): base colour, normal, roughness, metallic, AO bakes"),
}


def classify(text: str) -> str:
    t = text or ""
    for k in ORDER:
        if re.search(AGENT_TASKS[k]["match"], t, re.I):
            return k
    return "chat"


def available(pid: str, st: dict | None = None) -> tuple[bool, str]:
    """Usable right now without asking: known, not blocked by local-only mode, installed and enabled (CLI) / keyed (API)."""
    s = P.settings()
    cat = P.catalog()
    d = cat.get(pid)
    if not d:
        return False, "unknown provider"
    if s["local_only"] and d.get("cloud") is not False:
        return False, "local-only mode"
    if d["type"] == "cli":
        from .. import agents
        if not (C.get_settings().get("agents_enabled", {}) or {}).get(pid):
            return False, "not enabled"
        if not agents.AGENTS[pid]["exe"]():
            return False, "not installed"
    if d["type"] == "openai":
        if d.get("needs_key") and not P.secretstore.has(f"provider_{pid}"):
            return False, "no API key"
        if not P.config_of(pid).get("model"):
            return False, "no model chosen"
    return True, ""


def route(text: str) -> dict:
    """-> {task, task_name, provider, how: override | automatic | active, reason}"""
    s = P.settings()
    cat = P.catalog()
    task = classify(text) if s["auto_routing"] or s["routing"] else "chat"
    over = s["routing"].get(task)
    if over and over != "auto":
        ok, why = available(over)
        return {"task": task, "task_name": AGENT_TASKS[task]["name"], "provider": over, "how": "override", "available": ok,
                "reason": f"{AGENT_TASKS[task]['name']} is set to {cat.get(over, {}).get('name', over)}" + ("" if ok else f" ({why})")}
    if s["auto_routing"] and task != "chat":
        tried = []
        for cand in AGENT_TASKS[task]["auto"]:
            pid = s["active"] if cand == "@active" else cand
            ok, why = available(pid)
            if ok:
                return {"task": task, "task_name": AGENT_TASKS[task]["name"], "provider": pid, "how": "automatic", "available": True,
                        "reason": f"automatic routing: {AGENT_TASKS[task]['name']} -> {cat[pid]['name']}" + (f" (skipped: {', '.join(tried)})" if tried else "")}
            tried.append(f"{cat.get(pid, {}).get('name', pid)}: {why}")
    ok, why = available(s["active"])
    return {"task": task, "task_name": AGENT_TASKS[task]["name"], "provider": s["active"], "how": "active", "available": ok or s["active"] == "ollama",
            "reason": f"active agent: {cat.get(s['active'], {}).get('name', s['active'])}" + ("" if ok or s["active"] == "ollama" else f" ({why})")}


def fallbacks(failed: str) -> list[str]:
    """Other providers to try after `failed`, only when automatic fallback is on (in the coding order, then the default)."""
    s = P.settings()
    if not s["fallback"]:
        return []
    order = [s["default"], *P.CODING, *[c["id"] for c in s["custom"]], "openai"]
    out = []
    for pid in order:
        if pid != failed and pid != "ollama" and pid not in out and available(pid)[0]:
            out.append(pid)
    return out


def table() -> dict:
    s = P.settings()
    cat = P.catalog()
    rows = []
    for k, t in AGENT_TASKS.items():
        over = s["routing"].get(k)
        rows.append({"task": k, "name": t["name"], "rule": t["rule"], "match": t.get("match"), "override": over if over and over != "auto" else None,
                     "override_name": cat.get(over, {}).get("name") if over and over != "auto" else None})
    return {"auto_routing": s["auto_routing"], "fallback": s["fallback"], "agent_tasks": rows,
            "fixed_tasks": [{"task": k, "name": n, "backend": b} for k, (n, b) in FIXED_TASKS.items()]}


def set_override(task: str, pid: str | None):
    if task not in AGENT_TASKS:
        raise KeyError(task)
    if pid and pid != "auto" and pid not in P.catalog():
        raise ValueError("unknown provider")
    r = P.settings()["routing"]
    if pid and pid != "auto":
        r[task] = pid
    else:
        r.pop(task, None)
    P.save({"routing": r})
