"""AI Agent Manager: every AI provider God's Eye can use, its state, its settings, and one way to run it.

Providers:
- ollama: local Demon (chat, Code tab, vision; per-task model routing in routing.py)
- claude / codex / gemini / kimi / opencode: each vendor's own CLI, signed in with its own login (agents.py; God's Eye never reads
  their credentials, it only checks that a credentials file exists)
- openai: OpenAI API with your key (encrypted with Windows DPAPI, see secretstore.py)
- custom_*: any OpenAI-compatible server you add (LM Studio, vLLM, llama.cpp server, OpenRouter, ...)

Switching providers changes nothing in God's Eye's database or folders: chats, project memory, pictures, meshes, approvals, the
queue and settings stay where they are. Local-only mode refuses every cloud provider before anything is sent.
"""
import asyncio
import json
import re
import time
from pathlib import Path
from urllib.parse import urlparse

import httpx

from .. import agents, config as C, services
from . import secretstore

CLI = ("claude", "codex", "gemini", "kimi", "opencode")
HOME = Path.home()
# a credentials file the CLI writes when you sign in (only its existence is checked, never its content)
CRED_FILES = {"claude": [HOME / ".claude" / ".credentials.json"], "codex": [HOME / ".codex" / "auth.json"],
              "gemini": [HOME / ".gemini" / "oauth_creds.json"], "opencode": [HOME / ".local" / "share" / "opencode" / "auth.json"], "kimi": []}
CLAUDE_ALIASES = ["opus", "sonnet", "haiku"]          # the model aliases Claude Code's --model accepts (a full model id works too)
DEFAULT_CFG = {"model": "", "endpoint": "", "context": None, "max_tokens": 4096, "temperature": None, "timeout": 420, "retries": 1,
               "permissions": "per_request"}   # per_request: the Code page's own Edit switch decides (as before); read_only: never edits
USAGE_FILE = C.DATA_ROOT / "logs" / "agent_usage.json"
CODING = ("claude", "codex", "gemini", "opencode", "kimi")   # order automatic routing tries for code and reasoning tasks (see TASK_RULES)


class ProviderError(RuntimeError):
    pass


# ------------------------------------------------------------------ settings
def settings() -> dict:
    s = C.get_settings().get("ai_manager") or {}
    return {"active": s.get("active") or "ollama", "default": s.get("default") or "ollama", "local_only": bool(s.get("local_only")),
            "auto_routing": bool(s.get("auto_routing")), "fallback": bool(s.get("fallback")), "routing": dict(s.get("routing") or {}),
            "providers": dict(s.get("providers") or {}), "custom": list(s.get("custom") or [])}


def save(patch: dict) -> dict:
    cur = settings()
    cur.update({k: v for k, v in patch.items() if k in cur})
    C.save_settings({"ai_manager": cur})
    return cur


def config_of(pid: str) -> dict:
    cfg = {**DEFAULT_CFG, **(settings()["providers"].get(pid) or {})}
    if pid == "pool" and not cfg.get("model"):   # llama-server serves exactly one model: the one running on the GPU pool
        from .. import clusterpool
        cfg["model"] = clusterpool.ready_model() or ""
    return cfg


def _is_local_url(url: str) -> bool:
    host = (urlparse(url or "").hostname or "").lower()
    return host in ("localhost", "127.0.0.1", "::1") or host.endswith(".localhost") or host.startswith("192.168.") or host.startswith("10.")


def catalog() -> dict:
    """id -> static description of every provider (built-in + your custom ones)."""
    out = {"ollama": {"name": "Local Demon (Ollama)", "vendor": "Ollama on this PC", "type": "ollama", "cloud": False}}
    for a in CLI:
        out[a] = {"name": agents.AGENTS[a]["name"], "vendor": agents.AGENTS[a]["provider"], "type": "cli",
                  "cloud": None if a == "opencode" else True, "cloud_note": "uses whatever provider OpenCode is configured with (local Ollama or a cloud API)" if a == "opencode" else None}
    out["openai"] = {"name": "OpenAI API", "vendor": "OpenAI", "type": "openai", "cloud": True, "endpoint": "https://api.openai.com/v1", "needs_key": True}
    for c in settings()["custom"]:
        out[c["id"]] = {"name": c["name"], "vendor": "custom (OpenAI-compatible)", "type": "openai", "cloud": not _is_local_url(c.get("endpoint", "")),
                        "endpoint": c.get("endpoint", ""), "needs_key": bool(c.get("needs_key")), "custom": True}
    from .. import clusterpool
    pm = clusterpool.ready_model()
    if pm:   # only while a model runs across the GPU pool (llama-server on 127.0.0.1, workers on your private network)
        out["pool"] = {"name": f"GPU pool · {pm}", "vendor": "llama.cpp across your PCs", "type": "openai", "cloud": False,
                       "endpoint": f"http://127.0.0.1:{clusterpool.POOL_PORT}/v1", "needs_key": False, "pool": True}
    return out


def add_custom(name: str, endpoint: str, needs_key: bool) -> dict:
    if not re.match(r"^https?://", endpoint or ""):
        raise ValueError("the endpoint must start with http:// or https:// (for example http://127.0.0.1:1234/v1)")
    slug = re.sub(r"[^a-z0-9]+", "_", (name or "provider").lower()).strip("_")[:24] or "provider"
    cid = f"custom_{slug}"
    s = settings()
    s["custom"] = [c for c in s["custom"] if c["id"] != cid] + [{"id": cid, "name": name.strip() or cid, "endpoint": endpoint.rstrip("/"), "needs_key": needs_key}]
    save({"custom": s["custom"]})
    return catalog()[cid]


def remove_custom(cid: str):
    s = settings()
    if not any(c["id"] == cid for c in s["custom"]):
        raise KeyError(cid)
    secretstore.delete(f"provider_{cid}")
    provs = s["providers"]
    provs.pop(cid, None)
    patch = {"custom": [c for c in s["custom"] if c["id"] != cid], "providers": provs}
    if s["active"] == cid:
        patch["active"] = "ollama"
    if s["default"] == cid:
        patch["default"] = "ollama"
    save(patch)


# ------------------------------------------------------------------ usage (what God's Eye itself sent; vendors' billing isn't readable here)
def _usage() -> dict:
    try:
        return json.loads(USAGE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _record(pid: str, ok: bool, seconds: float, error: str | None = None, tokens: dict | None = None, test: bool = False):
    u = _usage()
    r = u.setdefault(pid, {"runs": 0, "ok": 0, "failed": 0, "seconds": 0.0, "tokens_in": 0, "tokens_out": 0})
    if test:
        r["last_test"] = {"time": time.time(), "ok": ok, "error": (error or "")[:300] or None, "seconds": round(seconds, 1)}
    else:
        r["runs"] += 1
        r["ok" if ok else "failed"] += 1
        r["seconds"] = round(r["seconds"] + seconds, 1)
        r["last"] = {"time": time.time(), "ok": ok, "error": (error or "")[:300] or None}
        if tokens:
            r["tokens_in"] += int(tokens.get("prompt_tokens") or 0)
            r["tokens_out"] += int(tokens.get("completion_tokens") or 0)
    USAGE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = USAGE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(u, indent=1), encoding="utf-8")
    tmp.replace(USAGE_FILE)


# ------------------------------------------------------------------ state of every provider
def _codex_config_model() -> str | None:
    try:
        m = re.search(r'^model\s*=\s*"([^"]+)"', (HOME / ".codex" / "config.toml").read_text(encoding="utf-8"), re.M)
        return m.group(1) if m else None
    except OSError:
        return None


async def status() -> dict:
    """Every provider with its real state now. Nothing is sent to any cloud service to build this."""
    s = settings()
    cat = catalog()
    usage = _usage()
    det = {d["id"]: d for d in await asyncio.to_thread(agents.detect)}
    enabled = C.get_settings().get("agents_enabled", {}) or {}
    ol = await services.ollama_status()
    out = []
    for pid, d in cat.items():
        cfg = config_of(pid)
        row = {"id": pid, **d, "config": cfg, "active": s["active"] == pid, "default": s["default"] == pid, "usage": usage.get(pid),
               "blocked": bool(s["local_only"] and d.get("cloud") is not False)}
        if d["type"] == "ollama":
            row.update(installed=True, connected=ol.get("state") == "connected", version=ol.get("version"),
                       auth={"state": "not needed", "detail": "local"}, models=[m["name"] for m in ol.get("models", [])],
                       enabled=True, error=ol.get("error"))
        elif d["type"] == "cli":
            a = det.get(pid) or {}
            creds = [f for f in CRED_FILES.get(pid, []) if f.is_file()]
            auth = ({"state": "signed in", "detail": f"its sign-in file exists ({creds[0].name}); Test connection proves it works"} if creds else
                    {"state": "unknown", "detail": "this CLI keeps no sign-in file God's Eye can see; use Test connection"} if not CRED_FILES.get(pid) else
                    {"state": "not signed in", "detail": f"no sign-in file found; run `{pid}` once in a terminal and sign in"})
            if not a.get("installed"):
                auth = {"state": "not installed", "detail": a.get("install") and f"install with: {a['install']}"}
            models = CLAUDE_ALIASES if pid == "claude" else ([m for m in [_codex_config_model()] if m] if pid == "codex" else [])
            row.update(installed=bool(a.get("installed")), connected=bool(a.get("installed")), version=a.get("version"), path=a.get("path"),
                       install=a.get("install"), auth=auth, models=models, enabled=bool(enabled.get(pid)),
                       model_note=None if agents.MODEL_FLAG.get(pid) else "this CLI has no model flag God's Eye can pass; it uses its own default",
                       cli_default_model=_codex_config_model() if pid == "codex" else None)
        else:
            key = secretstore.has(f"provider_{pid}")
            row.update(installed=True, connected=None, key_set=key, enabled=True,
                       auth={"state": "key saved" if key else ("no key" if d.get("needs_key") else "no key needed"),
                             "detail": "encrypted with Windows DPAPI for your account" if key else None},
                       models=(usage.get(pid) or {}).get("models") or [])
        lt = (usage.get(pid) or {}).get("last_test")
        if lt:
            row["last_test"] = lt
        out.append(row)
    return {"settings": {k: v for k, v in s.items() if k not in ("providers",)}, "providers": out, "unsupported": agents.NOT_SUPPORTED}


# ------------------------------------------------------------------ models, connection test
async def list_models(pid: str) -> list[str]:
    d = catalog().get(pid)
    if not d:
        raise KeyError(pid)
    if d["type"] == "ollama":
        ol = await services.ollama_status()
        return [m["name"] for m in ol.get("models", [])]
    if d["type"] == "cli":
        return CLAUDE_ALIASES if pid == "claude" else [m for m in [_codex_config_model()] if m]
    _guard(pid)
    cfg = config_of(pid)
    ep = (cfg.get("endpoint") or d.get("endpoint") or "").rstrip("/")
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.get(f"{ep}/models", headers=_auth(pid))
    if r.status_code != 200:
        raise ProviderError(f"{d['name']} answered {r.status_code}: {r.text[:300]}")
    names = sorted(m.get("id") for m in (r.json().get("data") or []) if m.get("id"))
    u = _usage()
    u.setdefault(pid, {"runs": 0, "ok": 0, "failed": 0, "seconds": 0.0, "tokens_in": 0, "tokens_out": 0})["models"] = names[:400]
    USAGE_FILE.parent.mkdir(parents=True, exist_ok=True)
    USAGE_FILE.write_text(json.dumps(u, indent=1), encoding="utf-8")
    return names


def _auth(pid: str) -> dict:
    key = secretstore.get(f"provider_{pid}")
    return {"Authorization": f"Bearer {key}"} if key else {}


def _guard(pid: str):
    """Refuse a cloud provider in local-only mode, before anything leaves the PC."""
    d = catalog().get(pid)
    if not d:
        raise ProviderError(f"unknown provider {pid}")
    if settings()["local_only"] and d.get("cloud") is not False:
        raise ProviderError(f"Local-only mode is on: {d['name']} " + ("is a cloud service" if d.get("cloud") else "may use a cloud service")
                            + ". Nothing was sent. Turn local-only mode off in Settings > AI Agent Manager to use it.")


async def test(pid: str) -> dict:
    """A real round trip. Ollama: a one-word reply from the chosen model. CLI: one tiny prompt through the CLI (it goes to that vendor).
    OpenAI-compatible: the model list (no tokens spent) and, if a model is chosen, a one-word reply."""
    d = catalog().get(pid)
    if not d:
        raise KeyError(pid)
    t0 = time.time()
    res: dict
    try:
        _guard(pid)
        cfg = config_of(pid)
        if d["type"] == "ollama":
            ol = await services.ollama_status()
            if ol.get("state") != "connected":
                raise ProviderError(ol.get("error") or "Ollama is not connected")
            model = cfg.get("model") or C.get_settings().get("preferred_model") or (ol.get("models") or [{}])[0].get("name")
            async with httpx.AsyncClient(timeout=300) as c:
                r = await c.post(f"{C.OLLAMA_URL}/api/generate", json={"model": model, "prompt": "Reply with exactly the single word: PONG",
                                                                        "stream": False, "think": False, "options": {"num_predict": 8}})
            r.raise_for_status()
            res = {"ok": True, "reply": r.json().get("response", "").strip()[:60], "model": model}
        elif d["type"] == "cli":
            async def nop(_):
                return None
            r = await agents.run(pid, "Reply with exactly the single word: PONG", nop, timeout=int(cfg.get("timeout") or 180), model=cfg.get("model") or None)
            if not r.get("ok"):
                raise ProviderError(r.get("error") or "no reply")
            res = {"ok": True, "reply": r["text"][:60], "model": cfg.get("model") or "the CLI's default"}
        else:
            names = await list_models(pid)
            res = {"ok": True, "models": len(names), "model": cfg.get("model") or None}
            if cfg.get("model"):
                txt = await _openai_once(pid, cfg, "Reply with exactly the single word: PONG", max_tokens=8)
                res["reply"] = txt[:60]
        _record(pid, True, time.time() - t0, test=True)
        return {**res, "seconds": round(time.time() - t0, 1)}
    except Exception as e:  # noqa
        msg = str(e) or type(e).__name__
        _record(pid, False, time.time() - t0, msg, test=True)
        return {"ok": False, "error": msg, "seconds": round(time.time() - t0, 1)}


# ------------------------------------------------------------------ running a request
async def _openai_once(pid: str, cfg: dict, prompt: str, max_tokens: int | None = None) -> str:
    out = []

    async def grab(t):
        out.append(t)
    r = await _openai_stream(pid, cfg, prompt, grab, max_tokens=max_tokens)
    if not r["ok"]:
        raise ProviderError(r.get("error"))
    return "".join(out).strip()


async def _openai_stream(pid: str, cfg: dict, prompt: str, on_chunk, max_tokens: int | None = None) -> dict:
    d = catalog()[pid]
    ep = (cfg.get("endpoint") or d.get("endpoint") or "").rstrip("/")
    if not cfg.get("model"):
        return {"ok": False, "text": "", "error": f"choose a model for {d['name']} first (Refresh models)"}
    body = {"model": cfg["model"], "messages": [{"role": "user", "content": prompt}], "stream": True}
    mt = max_tokens or cfg.get("max_tokens")
    if mt:
        body["max_completion_tokens" if pid == "openai" else "max_tokens"] = int(mt)
    if cfg.get("temperature") is not None:
        body["temperature"] = float(cfg["temperature"])
    if pid == "openai":
        body["stream_options"] = {"include_usage": True}
    text, usage = "", None
    async with httpx.AsyncClient(timeout=httpx.Timeout(float(cfg.get("timeout") or 420), connect=20)) as c:
        async with c.stream("POST", f"{ep}/chat/completions", json=body, headers=_auth(pid)) as r:
            if r.status_code != 200:
                err = (await r.aread()).decode("utf-8", "replace")[:500]
                return {"ok": False, "text": "", "error": f"{d['name']} answered {r.status_code}: {err}", "status": r.status_code}
            async for line in r.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    ev = json.loads(data)
                except ValueError:
                    continue
                if ev.get("usage"):
                    usage = ev["usage"]
                for ch in ev.get("choices") or []:
                    piece = (ch.get("delta") or {}).get("content") or ""
                    if piece:
                        text += piece
                        await on_chunk(piece)
    return {"ok": bool(text.strip()), "text": text.strip(), "usage": usage, "error": None if text.strip() else "empty reply"}


async def run(pid: str, prompt: str, on_chunk, cwd: str | None = None, edit: bool = False, timeout: int | None = None) -> dict:
    """Run one request on a provider, with its timeout and retries. Returns {ok, text, seconds, error?, provider, model}.
    A sign-in or key error is never retried; a timeout, a 429 or a 5xx is, after a short wait."""
    d = catalog().get(pid)
    if not d:
        return {"ok": False, "text": "", "error": f"unknown provider {pid}", "seconds": 0}
    cfg = config_of(pid)
    t0 = time.time()
    try:
        _guard(pid)
    except ProviderError as e:
        return {"ok": False, "text": "", "error": str(e), "seconds": 0, "provider": pid, "blocked": True}
    if d["type"] == "ollama":
        return {"ok": False, "text": "", "error": "local Demon answers through the normal chat path", "seconds": 0}
    if edit and cfg.get("permissions") == "read_only":
        edit = False   # the provider's tool permission (Settings) can only restrict what a request asks for; shell commands are never allowed
    tries = 1 + max(0, min(3, int(cfg.get("retries") or 0)))
    res: dict = {}
    for k in range(tries):
        if d["type"] == "cli":
            res = await agents.run(pid, prompt, on_chunk, timeout=max(int(cfg.get("timeout") or 420), int(timeout or 0)), cwd=cwd, edit=edit,
                                   model=cfg.get("model") or None)
        else:
            try:
                res = await _openai_stream(pid, cfg, prompt, on_chunk)
            except httpx.HTTPError as e:
                res = {"ok": False, "text": "", "error": f"{type(e).__name__}: {e}"}
        err = res.get("error") or ""
        if res.get("ok") or k == tries - 1 or re.search(r"sign in|authenticat|401|403|invalid.*key|not enabled|not installed|Local-only", err, re.I) \
                or res.get("text"):
            break
        if not (re.search(r"did not finish|timed? ?out|429|rate|5\d\d|overloaded|temporar", err, re.I) or res.get("status", 0) >= 429):
            break
        await asyncio.sleep(3 * (k + 1))
    res["seconds"] = round(time.time() - t0, 1)
    res["provider"], res["model"] = pid, cfg.get("model") or None
    _record(pid, bool(res.get("ok")), res["seconds"], res.get("error"), res.get("usage"))
    return res


def disconnect(pid: str) -> dict:
    """OpenAI-compatible: forget the key. CLI: stop sending to it (its own sign-in is left alone: sign out in the CLI itself)."""
    d = catalog().get(pid)
    if not d:
        raise KeyError(pid)
    if d["type"] == "cli":
        en = dict(C.get_settings().get("agents_enabled", {}) or {})
        en[pid] = False
        C.save_settings({"agents_enabled": en})
        note = f"{d['name']} is disabled in God's Eye. Its own sign-in is unchanged; to sign out, use `{pid}` itself."
    elif d["type"] == "openai":
        secretstore.delete(f"provider_{pid}")
        note = f"The {d['name']} key was deleted from this PC."
    else:
        note = "Local Demon cannot be disconnected; it is God's Eye's own model."
    s = settings()
    patch = {}
    if s["active"] == pid:
        patch["active"] = "ollama"
    if s["default"] == pid:
        patch["default"] = "ollama"
    if patch:
        save(patch)
    return {"ok": True, "note": note}


def set_config(pid: str, cfg: dict) -> dict:
    d = catalog().get(pid)
    if not d:
        raise KeyError(pid)
    cur = config_of(pid)
    for k, v in (cfg or {}).items():
        if k not in DEFAULT_CFG:
            continue
        if k in ("max_tokens", "timeout", "retries", "context") and v not in (None, ""):
            v = int(v)
        if k == "temperature" and v not in (None, ""):
            v = max(0.0, min(2.0, float(v)))
        if k == "permissions" and v not in ("read_only", "per_request"):
            raise ValueError("permissions must be read_only or per_request (shell commands are never allowed)")
        if k == "endpoint" and v and not re.match(r"^https?://", v):
            raise ValueError("the endpoint must start with http:// or https://")
        cur[k] = v if v != "" else DEFAULT_CFG[k]
    cur["timeout"] = max(30, min(3600, int(cur.get("timeout") or 420)))
    cur["retries"] = max(0, min(3, int(cur.get("retries") or 0)))
    provs = settings()["providers"]
    provs[pid] = cur
    save({"providers": provs})
    return cur


def set_key(pid: str, key: str):
    d = catalog().get(pid)
    if not d or d["type"] != "openai":
        raise ValueError("only API providers take a key (CLI agents use their own sign-in)")
    secretstore.save(f"provider_{pid}", key)


def choose(pid: str, as_default: bool = False) -> dict:
    d = catalog().get(pid)
    if not d:
        raise KeyError(pid)
    if d["type"] == "cli" and not (C.get_settings().get("agents_enabled", {}) or {}).get(pid):
        raise ValueError(f"Enable {d['name']} first (that is your consent to send prompts to {d['vendor']}).")
    if settings()["local_only"] and d.get("cloud") is not False:
        raise ValueError(f"Local-only mode is on, so {d['name']} cannot be the active agent")
    return save({"active": pid, **({"default": pid} if as_default else {})})


def enable_cli(pid: str, on: bool):
    if pid not in CLI:
        raise KeyError(pid)
    en = dict(C.get_settings().get("agents_enabled", {}) or {})
    en[pid] = bool(on)
    C.save_settings({"agents_enabled": en})
    if not on:
        s = settings()
        if s["active"] == pid or s["default"] == pid:
            save({**({"active": "ollama"} if s["active"] == pid else {}), **({"default": "ollama"} if s["default"] == pid else {})})
