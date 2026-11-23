"""The AI agent of each workspace: the model that understands instructions, writes specs and prompts, and reviews results.

It is separate from the generation model (the 3D, image or texture model that makes the output): an agent only prepares and
reviews, it never claims to make geometry or pictures itself.

Agent ids:
  auto          local Qwen picked by God's Eye's routing (the default; never leaves this PC)
  model:<key>   one model from the model registry: Ollama on this PC, another Ollama host, or an OpenAI-compatible endpoint
                (keys stay in the backend)
  cli:<id>      a vendor CLI signed in on this PC (Claude Code, Codex, Gemini CLI, OpenCode, Kimi), read-only in an empty scratch
                folder. These receive text only: pictures are not sent to them, and every answer says so.

Each workspace remembers its own choice (settings "workspace_agents"). An agent that cannot run raises AgentError with the reason;
nothing switches to another agent without the user's choice.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import httpx

from .. import config as C
from .. import routing

WORKSPACES = {
    "model3d": "3D model generation",
    "reference": "Reference images",
    "texture": "Textures",
    "texture_fix": "Texture fixing",
    "rig": "Rigging and animation",
    "motion": "Motion",
    "video": "Video",
    "cad": "CAD",
}
STAGE_WORKSPACE = {"texture": "texture", "rig": "rig", "animation": "rig"}   # every other pipeline stage: model3d
ROUTE = "vision"


class AgentError(RuntimeError):
    pass


def choices() -> dict[str, str]:
    saved = dict(C.get_settings().get("workspace_agents") or {})
    return {w: saved.get(w) or "auto" for w in WORKSPACES}


def choice(workspace: str) -> str:
    return choices().get(workspace, "auto")


def set_choice(workspace: str, agent: str) -> dict[str, str]:
    if workspace not in WORKSPACES:
        raise ValueError(f"unknown workspace {workspace}; use one of {', '.join(WORKSPACES)}")
    if not (agent == "auto" or agent.startswith("model:") or agent.startswith("cli:")):
        raise ValueError("agent must be auto, model:<key> or cli:<id>")
    saved = dict(C.get_settings().get("workspace_agents") or {})
    saved[workspace] = agent
    C.save_settings({"workspace_agents": saved})
    return choices()


def workspace_for_stage(stage: str) -> str:
    return STAGE_WORKSPACE.get(stage, "model3d")


async def available() -> list[dict]:
    """Every agent this PC can offer, with its status. Only 'ok' ones can be chosen; the rest say why not."""
    from .. import agents as cli_agents
    from ..core import registry
    out = []
    try:
        auto_model = await routing.pick_name(ROUTE)
        out.append({"id": "auto", "name": "Qwen (local, chosen by routing)", "provider": "Ollama (this PC)", "model": auto_model,
                    "local": True, "vision": True, "context": None, "status": "ok", "reason": ""})
    except Exception as e:  # noqa: a missing local model is a status, not a crash
        out.append({"id": "auto", "name": "Qwen (local, chosen by routing)", "provider": "Ollama (this PC)", "model": None, "local": True,
                    "vision": True, "context": None, "status": "unavailable", "reason": f"{type(e).__name__}: {e}"})
    try:
        reg = await registry.refresh()
        provs = reg.get("providers") or {}
        for m in reg.get("models") or []:
            caps = set(m.get("caps") or [])
            if not m.get("enabled", True) or "embedding" in caps and "completion" not in caps:
                continue
            prov = provs.get(m.get("provider")) or {}
            out.append({"id": f"model:{m['key']}", "name": m.get("name") or m["key"], "provider": prov.get("name") or m.get("provider"),
                        "model": m.get("name") or m["key"], "local": bool(prov.get("local", True)), "vision": "vision" in caps,
                        "context": m.get("max_ctx"), "status": "ok", "reason": ""})
    except Exception as e:  # noqa
        out.append({"id": "model:?", "name": "Model registry", "provider": "", "model": None, "local": True, "vision": False, "context": None,
                    "status": "unavailable", "reason": f"the model list could not be read: {type(e).__name__}: {e}"})
    for a in cli_agents.detect():
        status, reason = "ok", ""
        if not a["installed"]:
            status, reason = "not installed", a.get("install") or "not installed on this PC"
        elif not a["enabled"]:
            status, reason = "not enabled", "enable it in Settings > Other agents (it runs under your own account with that vendor)"
        out.append({"id": f"cli:{a['id']}", "name": a["name"], "provider": a["provider"], "model": None, "local": False,
                    "vision": False, "context": None, "status": status, "reason": reason})
    return out


def _json_from(text: str) -> dict:
    """The JSON object in an answer (CLI agents may wrap it in prose or a code fence)."""
    text = text.strip()
    try:
        v = json.loads(text)
        return v if isinstance(v, dict) else {"value": v}
    except ValueError:
        pass
    m = re.search(r"\{.*\}", text, re.S)
    if m:
        try:
            v = json.loads(m.group(0))
            return v if isinstance(v, dict) else {"value": v}
        except ValueError:
            pass
    return {"raw": text[:2000]}


async def ask_json(agent_id: str, text: str, images: list[str] | None = None, num_ctx: int = 8192) -> dict:
    """One request to the chosen agent, answered as a JSON object.
    images: base64 pictures; sent only to agents that take pictures. Returns {agent, name, model, answer, pictures_sent, note}."""
    images = list(images or [])
    if agent_id == "auto":
        model = await routing.pick_name(ROUTE)
        await routing.make_room(model)
        msg = {"role": "user", "content": text + "\nReply with ONLY a JSON object.", **({"images": images} if images else {})}
        async with httpx.AsyncClient(timeout=300) as c:
            r = await c.post(f"{C.OLLAMA_URL}/api/chat", json={"model": model, "stream": False, "think": False, "format": "json", "keep_alive": "5m",
                                                               "options": {"temperature": 0.2, "num_ctx": await routing.reuse_ctx(model, num_ctx)},
                                                               "messages": [msg]})
        if r.status_code != 200:
            raise AgentError(f"{model}: HTTP {r.status_code} {r.text[:200]}")
        content = (r.json().get("message") or {}).get("content") or "{}"
        return {"agent": "auto", "name": "Qwen (local)", "model": model, "answer": _json_from(content), "pictures_sent": len(images), "note": ""}

    if agent_id.startswith("model:"):
        from ..core import providers as P, registry
        key = agent_id[6:]
        m = await registry.get(key)
        if not m:
            raise AgentError(f"{key} is not in the model list right now (its provider may be offline); choose another agent")
        pid, mid = P.split_key(key)
        prov = P.get(pid)
        vision = "vision" in (m.get("caps") or [])
        send = images if vision else []
        msg = {"role": "user", "content": text + "\nReply with ONLY a JSON object.", **({"images": send} if send else {})}
        out, err = "", None
        async for ev in prov.chat(mid, [msg], options={"temperature": 0.2, "format": "json", "num_ctx": num_ctx, "keep_alive": "5m"}):
            if ev["type"] == "token":
                out += ev["text"]
            elif ev["type"] == "error":
                err = ev["error"]
        if err:
            raise AgentError(f"{prov.name} / {mid}: {err}")
        note = "" if vision or not images else f"{mid} does not take pictures: {len(images)} picture(s) not sent"
        return {"agent": agent_id, "name": mid, "model": f"{prov.name} / {mid}", "answer": _json_from(out), "pictures_sent": len(send), "note": note}

    if agent_id.startswith("cli:"):
        from .. import agents as cli_agents
        aid = agent_id[4:]

        async def nop(_):
            return None
        res = await cli_agents.run(aid, text + "\n\nReply with ONLY a JSON object, no other text.", nop, timeout=420)
        if not res.get("ok"):
            raise AgentError(res.get("error") or f"{aid} did not answer")
        name = (cli_agents.AGENTS.get(aid) or {}).get("name", aid)
        note = f"{name} receives text only: {len(images)} picture(s) not sent" if images else ""
        return {"agent": agent_id, "name": name, "model": name, "answer": _json_from(res["text"]), "pictures_sent": 0, "note": note,
                "seconds": res.get("seconds")}

    raise AgentError(f"unknown agent {agent_id}")


def b64_files(paths: list[Path]) -> list[str]:
    from ..projectmemory.compiler import b64
    return [b64(p)[0] for p in paths]
