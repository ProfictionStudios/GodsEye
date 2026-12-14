"""Inference providers behind one interface.

Every provider streams the same events from chat():
    {"type": "token", "text"}            answer text
    {"type": "thinking", "text"}         reasoning text (models that think)
    {"type": "tool_calls", "calls"}      [{"id", "name", "arguments": dict}]
    {"type": "done", "stats"}            {"prompt_tokens", "completion_tokens", "tokens_per_s", "ttft_s", "seconds", "load_s"}
    {"type": "error", "error", "oom"}    oom=True when the server ran out of GPU / system memory

Messages use one internal format (OpenAI-like):
    {"role": "system"|"user"|"assistant"|"tool", "content": str, "images": [base64 png/jpg]?, "tool_calls": [...]?, "tool_call_id"?, "name"?}

Providers:
- OllamaProvider: native /api/chat, /api/embed, /api/tags, /api/show, /api/ps. One per Ollama host (this PC by default; other
  machines on the LAN can be added for distributed inference later).
- OpenAICompatProvider: /v1/chat/completions (streaming, tool calls, images), /v1/models, /v1/embeddings. Covers llama.cpp's
  llama-server, LM Studio, vLLM, and cloud APIs the user adds in Settings > AI Agent Manager (keys stay DPAPI-encrypted).
  Cloud endpoints are refused in local-only mode before anything is sent.
"""
from __future__ import annotations

import json
import re
import time
import uuid
from typing import AsyncIterator
from urllib.parse import urlparse

import httpx

from .. import config as C

OOM = re.compile(r"out of memory|cuda error|cudamalloc|failed to allocate|unable to allocate|insufficient memory|not enough memory|"
                 r"model requires more system memory|ggml_backend_cuda_buffer_type_alloc_buffer", re.I)


class ProviderError(RuntimeError):
    pass


def is_local_url(url: str) -> bool:
    host = (urlparse(url or "").hostname or "").lower()
    return host in ("localhost", "127.0.0.1", "::1") or host.endswith(".localhost") or host.startswith("192.168.") or host.startswith("10.") \
        or bool(re.match(r"^172\.(1[6-9]|2\d|3[01])\.", host))


def _stats(t0: float, first: float | None, prompt_tokens: int, completion_tokens: int, gen_seconds: float | None, load_s: float | None = None) -> dict:
    now = time.time()
    gen = gen_seconds if gen_seconds else (now - first if first else None)
    return {"prompt_tokens": int(prompt_tokens or 0), "completion_tokens": int(completion_tokens or 0),
            "tokens_per_s": round(completion_tokens / gen, 1) if gen and completion_tokens else None,
            "ttft_s": round(first - t0, 2) if first else None, "seconds": round(now - t0, 2), "load_s": round(load_s, 2) if load_s else None}


class Provider:
    id = "base"
    name = "provider"
    kind = "base"
    local = True
    base_url = ""

    def public(self) -> dict:
        return {"id": self.id, "name": self.name, "kind": self.kind, "local": self.local, "url": self.base_url}

    async def health(self) -> dict:
        raise NotImplementedError

    async def models(self) -> list[dict]:
        raise NotImplementedError

    def chat(self, model: str, messages: list[dict], tools: list[dict] | None = None, options: dict | None = None) -> AsyncIterator[dict]:
        raise NotImplementedError

    async def embed(self, model: str, texts: list[str]) -> list[list[float]]:
        raise ProviderError(f"{self.name} has no embeddings")

    async def unload(self, model: str) -> dict:
        return {"ok": False, "error": "not supported"}

    async def loaded(self) -> list[dict]:
        return []


# ---------------------------------------------------------------------------------------------------------------- Ollama
class OllamaProvider(Provider):
    kind = "ollama"

    def __init__(self, pid: str = "ollama", name: str = "Ollama (this PC)", url: str = C.OLLAMA_URL):
        self.id, self.name, self.base_url = pid, name, url.rstrip("/")
        self.local = is_local_url(self.base_url)
        self._show: dict[str, dict] = {}

    async def health(self) -> dict:
        try:
            async with httpx.AsyncClient(timeout=5) as c:
                v = (await c.get(f"{self.base_url}/api/version")).json().get("version")
            return {"ok": True, "detail": f"Ollama {v}", "version": v}
        except httpx.HTTPError as e:
            return {"ok": False, "detail": f"not reachable: {type(e).__name__}"}

    async def _show_of(self, c: httpx.AsyncClient, tag: dict) -> dict:
        key = tag.get("digest") or tag["name"]
        if key not in self._show:
            self._show[key] = (await c.post(f"{self.base_url}/api/show", json={"model": tag["name"]})).json()
        return self._show[key]

    async def models(self) -> list[dict]:
        from .. import routing   # the KV-cache maths (exact bytes per token) lives there and is tested
        async with httpx.AsyncClient(timeout=20) as c:
            tags = (await c.get(f"{self.base_url}/api/tags")).json().get("models", [])
            ps = {p["name"]: p for p in (await c.get(f"{self.base_url}/api/ps")).json().get("models", [])}
            out = []
            for t in tags:
                sh = await self._show_of(c, t)
                info = sh.get("model_info") or {}
                det = t.get("details") or {}
                arch = info.get("general.architecture") or det.get("family") or ""
                pc = info.get("general.parameter_count")
                caps = sh.get("capabilities") or ["completion"]
                p = ps.get(t["name"])
                out.append({
                    "id": t["name"], "provider": self.id, "key": f"{self.id}/{t['name']}", "size_gb": round(t["size"] / 2**30, 2),
                    "params": det.get("parameter_size"), "param_b": round(pc / 1e9, 1) if pc else None, "quant": det.get("quantization_level"),
                    "family": arch, "moe": "moe" in arch or bool(info.get(f"{arch}.expert_count")),
                    "experts": [info.get(f"{arch}.expert_used_count"), info.get(f"{arch}.expert_count")] if info.get(f"{arch}.expert_count") else None,
                    "layers": info.get(f"{arch}.block_count"), "max_ctx": info.get(f"{arch}.context_length"),
                    "caps": sorted(set(caps)), "embedding": "embedding" in caps,
                    "kv_per_token": routing.kv_bytes_per_token(info, arch, routing.kv_type()) if self.id == "ollama" else routing.kv_bytes_per_token(info, arch),
                    "kv_fixed_gb": round(routing.kv_fixed_bytes(info, arch, routing.kv_type() if self.id == "ollama" else "f16") / 2**30, 3),
                    "loaded": {"size_gb": round(p.get("size", 0) / 2**30, 2), "vram_gb": round(p.get("size_vram", 0) / 2**30, 2),
                               "context": p.get("context_length"), "expires": p.get("expires_at"),
                               "gpu_share": round(100 * p.get("size_vram", 0) / max(1, p.get("size", 1)))} if p else None,
                    "modified": t.get("modified_at"), "digest": (t.get("digest") or "")[:12],
                })
        return out

    async def loaded(self) -> list[dict]:
        async with httpx.AsyncClient(timeout=10) as c:
            ps = (await c.get(f"{self.base_url}/api/ps")).json().get("models", [])
        return [{"id": p["name"], "size_gb": round(p.get("size", 0) / 2**30, 2), "vram_gb": round(p.get("size_vram", 0) / 2**30, 2),
                 "context": p.get("context_length"), "gpu_share": round(100 * p.get("size_vram", 0) / max(1, p.get("size", 1))),
                 "expires": p.get("expires_at")} for p in ps]

    @staticmethod
    def to_wire(messages: list[dict]) -> list[dict]:
        out = []
        for m in messages:
            w = {"role": m["role"], "content": m.get("content") or ""}
            if m.get("images"):
                w["images"] = list(m["images"])
            if m.get("tool_calls"):
                w["tool_calls"] = [{"function": {"name": tc["name"], "arguments": tc.get("arguments") or {}}} for tc in m["tool_calls"]]
            if m["role"] == "tool":
                w["tool_name"] = m.get("name") or ""
            out.append(w)
        return out

    async def chat(self, model, messages, tools=None, options=None):
        o = dict(options or {})
        payload = {"model": model, "stream": True, "messages": self.to_wire(messages), "think": bool(o.pop("think", False)),
                   "keep_alive": o.pop("keep_alive", "20m")}
        mt = o.pop("max_tokens", None)
        if mt:
            o["num_predict"] = int(mt)
        fmt = o.pop("format", None)
        if fmt:
            payload["format"] = fmt
        payload["options"] = {k: v for k, v in o.items() if v is not None}
        if tools:
            payload["tools"] = tools
        t0, first = time.time(), None
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(None, connect=10)) as c:
                async with c.stream("POST", f"{self.base_url}/api/chat", json=payload) as r:
                    if r.status_code != 200:
                        err = (await r.aread()).decode("utf-8", "replace")[:600]
                        yield {"type": "error", "error": f"{self.name} answered {r.status_code}: {err}", "oom": bool(OOM.search(err))}
                        return
                    async for line in r.aiter_lines():
                        if not line:
                            continue
                        d = json.loads(line)
                        if d.get("error"):
                            yield {"type": "error", "error": str(d["error"]), "oom": bool(OOM.search(str(d["error"])))}
                            return
                        m = d.get("message") or {}
                        if m.get("thinking"):
                            first = first or time.time()
                            yield {"type": "thinking", "text": m["thinking"]}
                        if m.get("content"):
                            first = first or time.time()
                            yield {"type": "token", "text": m["content"]}
                        if m.get("tool_calls"):
                            first = first or time.time()
                            calls = []
                            for tc in m["tool_calls"]:
                                fn = tc.get("function") or {}
                                args = fn.get("arguments") or {}
                                if isinstance(args, str):
                                    try:
                                        args = json.loads(args)
                                    except ValueError:
                                        args = {"_raw": args}
                                calls.append({"id": tc.get("id") or "call_" + uuid.uuid4().hex[:10], "name": fn.get("name") or "", "arguments": args})
                            yield {"type": "tool_calls", "calls": calls}
                        if d.get("done"):
                            ed = d.get("eval_duration")
                            yield {"type": "done", "stats": _stats(t0, first, d.get("prompt_eval_count", 0), d.get("eval_count", 0),
                                                                   ed / 1e9 if ed else None, (d.get("load_duration") or 0) / 1e9),
                                   "done_reason": d.get("done_reason")}
        except httpx.HTTPError as e:
            yield {"type": "error", "error": f"{self.name}: {type(e).__name__}: {e}", "oom": False}

    async def embed(self, model, texts):
        async with httpx.AsyncClient(timeout=httpx.Timeout(300, connect=10)) as c:
            # 8k context: inputs are cut to about 6,000 characters; Ollama's 262k server default made the 0.6B model take 4.3 GB of VRAM
            r = await c.post(f"{self.base_url}/api/embed", json={"model": model, "input": texts, "options": {"num_ctx": 8192}, "keep_alive": "5m",
                                                                  "truncate": True})
        if r.status_code != 200:
            raise ProviderError(f"{self.name} embeddings: {r.status_code} {r.text[:300]}")
        return r.json().get("embeddings") or []

    async def unload(self, model):
        async with httpx.AsyncClient(timeout=60) as c:
            r = await c.post(f"{self.base_url}/api/generate", json={"model": model, "keep_alive": 0})
        return {"ok": r.status_code == 200, "model": model}

    async def load(self, model: str, num_ctx: int | None = None, keep_alive: str = "20m") -> dict:
        t0 = time.time()
        body = {"model": model, "keep_alive": keep_alive, "prompt": ""}
        if num_ctx:
            body["options"] = {"num_ctx": int(num_ctx)}
        async with httpx.AsyncClient(timeout=httpx.Timeout(600, connect=10)) as c:
            r = await c.post(f"{self.base_url}/api/generate", json=body)
        txt = r.text[:400]
        return {"ok": r.status_code == 200, "seconds": round(time.time() - t0, 1), "error": None if r.status_code == 200 else txt, "oom": bool(OOM.search(txt))}


# ---------------------------------------------------------------------------------------------------------------- OpenAI-compatible
class OpenAICompatProvider(Provider):
    """llama.cpp llama-server, LM Studio, vLLM, or a cloud API. `aim_id` ties it to Settings > AI Agent Manager (key, model, local-only)."""
    kind = "openai"

    def __init__(self, pid: str, name: str, url: str, aim_id: str | None = None, cloud: bool | None = None):
        self.id, self.name, self.base_url, self.aim_id = pid, name, url.rstrip("/"), aim_id
        self.local = (not cloud) if cloud is not None else is_local_url(self.base_url)

    def _headers(self) -> dict:
        if not self.aim_id:
            return {}
        from ..aimanager import secretstore
        key = secretstore.get(f"provider_{self.aim_id}")
        return {"Authorization": f"Bearer {key}"} if key else {}

    def _guard(self):
        if self.local:
            return
        from ..aimanager import providers as aim
        if aim.settings()["local_only"]:
            raise ProviderError(f"Local-only mode is on: {self.name} is a cloud service. Nothing was sent.")

    def ready_to_contact(self) -> tuple[bool, str]:
        """A cloud provider is contacted only when the user set it up (a saved key) and local-only mode is off. Listing models or
        refreshing the registry never pings a cloud service the user has not configured."""
        if self.local:
            return True, ""
        from ..aimanager import providers as aim, secretstore
        if aim.settings()["local_only"]:
            return False, "local-only mode is on (cloud providers are not contacted)"
        if self.aim_id and not secretstore.has(f"provider_{self.aim_id}"):
            return False, "cloud provider without a key: not contacted (add a key in AI Agent Manager to use it)"
        return True, ""

    async def health(self) -> dict:
        ok, why = self.ready_to_contact()
        if not ok:
            return {"ok": False, "detail": why, "skipped": True}
        try:
            self._guard()
            async with httpx.AsyncClient(timeout=6) as c:
                r = await c.get(f"{self.base_url}/models", headers=self._headers())
            return {"ok": r.status_code == 200, "detail": "reachable" if r.status_code == 200 else f"answered {r.status_code}"}
        except (httpx.HTTPError, ProviderError) as e:
            return {"ok": False, "detail": str(e) or type(e).__name__}

    async def models(self) -> list[dict]:
        self._guard()
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.get(f"{self.base_url}/models", headers=self._headers())
            if r.status_code != 200:
                raise ProviderError(f"{self.name} answered {r.status_code}: {r.text[:200]}")
            data = r.json().get("data") or []
            n_ctx = None
            if self.local:   # llama-server reports its context in /props (one model per server)
                try:
                    root = self.base_url[:-3] if self.base_url.endswith("/v1") else self.base_url
                    pr = await c.get(f"{root}/props", timeout=4)
                    if pr.status_code == 200:
                        n_ctx = (pr.json().get("default_generation_settings") or {}).get("n_ctx")
                except httpx.HTTPError:
                    pass
        out = []
        for m in data:
            mid = m.get("id")
            if not mid:
                continue
            emb = bool(re.search(r"embed", mid, re.I))
            out.append({"id": mid, "provider": self.id, "key": f"{self.id}/{mid}", "size_gb": None, "params": None, "param_b": None, "quant": None,
                        "family": m.get("owned_by"), "moe": None, "max_ctx": n_ctx or m.get("context_length") or m.get("max_model_len"),
                        "caps": ["completion"] if not emb else ["embedding"], "caps_known": False, "embedding": emb, "kv_per_token": None, "loaded": None})
        return out

    @staticmethod
    def to_wire(messages: list[dict]) -> list[dict]:
        out = []
        for m in messages:
            if m["role"] == "tool":
                out.append({"role": "tool", "tool_call_id": m.get("tool_call_id") or "", "content": m.get("content") or ""})
                continue
            if m.get("images"):
                parts = [{"type": "text", "text": m.get("content") or ""}] + [
                    {"type": "image_url", "image_url": {"url": im if im.startswith("data:") else f"data:image/png;base64,{im}"}} for im in m["images"]]
                w = {"role": m["role"], "content": parts}
            else:
                w = {"role": m["role"], "content": m.get("content") or ""}
            if m.get("tool_calls"):
                w["tool_calls"] = [{"id": tc["id"], "type": "function", "function": {"name": tc["name"], "arguments": json.dumps(tc.get("arguments") or {})}}
                                   for tc in m["tool_calls"]]
            out.append(w)
        return out

    async def chat(self, model, messages, tools=None, options=None):
        try:
            self._guard()
        except ProviderError as e:
            yield {"type": "error", "error": str(e), "oom": False}
            return
        o = dict(options or {})
        body = {"model": model, "messages": self.to_wire(messages), "stream": True, "stream_options": {"include_usage": True}}
        if o.get("temperature") is not None:
            body["temperature"] = float(o["temperature"])
        if o.get("max_tokens"):
            body["max_tokens"] = int(o["max_tokens"])
        if o.get("format") == "json":
            body["response_format"] = {"type": "json_object"}
        if tools:
            body["tools"] = tools
        t0, first, usage, calls = time.time(), None, {}, {}
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(float(o.get("timeout") or 900), connect=15)) as c:
                async with c.stream("POST", f"{self.base_url}/chat/completions", json=body, headers=self._headers()) as r:
                    if r.status_code != 200:
                        err = (await r.aread()).decode("utf-8", "replace")[:600]
                        yield {"type": "error", "error": f"{self.name} answered {r.status_code}: {err}", "oom": bool(OOM.search(err))}
                        return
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
                        if ev.get("error"):
                            msg = str(ev["error"].get("message") if isinstance(ev["error"], dict) else ev["error"])
                            yield {"type": "error", "error": msg, "oom": bool(OOM.search(msg))}
                            return
                        if ev.get("usage"):
                            usage = ev["usage"]
                        for ch in ev.get("choices") or []:
                            dl = ch.get("delta") or {}
                            rc = dl.get("reasoning_content") or dl.get("reasoning")
                            if rc:
                                first = first or time.time()
                                yield {"type": "thinking", "text": rc}
                            if dl.get("content"):
                                first = first or time.time()
                                yield {"type": "token", "text": dl["content"]}
                            for tc in dl.get("tool_calls") or []:
                                first = first or time.time()
                                slot = calls.setdefault(tc.get("index", 0), {"id": tc.get("id"), "name": "", "args": ""})
                                slot["id"] = slot["id"] or tc.get("id")
                                fn = tc.get("function") or {}
                                slot["name"] += fn.get("name") or ""
                                slot["args"] += fn.get("arguments") or ""
            if calls:
                out = []
                for _, s in sorted(calls.items()):
                    try:
                        args = json.loads(s["args"]) if s["args"].strip() else {}
                    except ValueError:
                        args = {"_raw": s["args"]}
                    out.append({"id": s["id"] or "call_" + uuid.uuid4().hex[:10], "name": s["name"], "arguments": args})
                yield {"type": "tool_calls", "calls": out}
            yield {"type": "done", "stats": _stats(t0, first, usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0), None)}
        except httpx.HTTPError as e:
            yield {"type": "error", "error": f"{self.name}: {type(e).__name__}: {e}", "oom": False}

    async def embed(self, model, texts):
        self._guard()
        async with httpx.AsyncClient(timeout=httpx.Timeout(300, connect=10)) as c:
            r = await c.post(f"{self.base_url}/embeddings", json={"model": model, "input": texts}, headers=self._headers())
        if r.status_code != 200:
            raise ProviderError(f"{self.name} embeddings: {r.status_code} {r.text[:300]}")
        return [d["embedding"] for d in sorted(r.json().get("data") or [], key=lambda d: d.get("index", 0))]


# ---------------------------------------------------------------------------------------------------------------- registry of providers
def core_settings() -> dict:
    return dict(C.get_settings().get("core") or {})


def save_core(patch: dict) -> dict:
    cur = core_settings()
    cur.update(patch)
    C.save_settings({"core": cur})
    return cur


_cache: dict[str, Provider] = {}


def all_providers() -> dict[str, Provider]:
    """Ollama on this PC, extra Ollama hosts (other machines), every OpenAI-compatible provider from Settings > AI Agent Manager
    (custom servers and the OpenAI API) and any extra endpoints added here."""
    from ..aimanager import providers as aim
    want: dict[str, tuple] = {"ollama": ("ollama", "Ollama (this PC)", C.OLLAMA_URL, None, None)}
    cs = core_settings()
    for h in cs.get("ollama_hosts") or []:
        want[h["id"]] = ("ollama", h.get("name") or h["id"], h["url"], None, None)
    for pid, d in aim.catalog().items():
        if d.get("type") == "openai":
            ep = (aim.config_of(pid).get("endpoint") or d.get("endpoint") or "").rstrip("/")
            if ep:
                want[pid] = ("openai", d["name"], ep, pid, d.get("cloud"))
    for e in cs.get("endpoints") or []:
        want[e["id"]] = ("openai", e.get("name") or e["id"], e["url"], None, None)
    for pid in list(_cache):
        if pid not in want:
            _cache.pop(pid)
    for pid, (kind, name, url, aim_id, cloud) in want.items():
        p = _cache.get(pid)
        if p is None or p.base_url != url.rstrip("/") or p.name != name:
            _cache[pid] = OllamaProvider(pid, name, url) if kind == "ollama" else OpenAICompatProvider(pid, name, url, aim_id, cloud)
    return {**_cache, **EXTRA}


EXTRA: dict[str, Provider] = {}   # providers registered in code (tests, plugins), kept alongside the configured ones


def get(pid: str) -> Provider:
    p = all_providers().get(pid)
    if not p:
        raise ProviderError(f"unknown provider {pid}")
    return p


def split_key(key: str) -> tuple[str, str]:
    """'ollama/qwen3.8:27b' -> ('ollama', 'qwen3.8:27b'). A bare name means the local Ollama."""
    if "/" in key:
        pid, model = key.split("/", 1)
        if pid in all_providers():
            return pid, model
    return "ollama", key


KNOWN_LOCAL = [("llama.cpp server", "http://127.0.0.1:8080/v1"), ("LM Studio", "http://127.0.0.1:1234/v1"), ("vLLM", "http://127.0.0.1:8000/v1")]


async def detect_local() -> list[dict]:
    """OpenAI-compatible servers running on this PC on their usual ports (not added automatically)."""
    out = []
    async with httpx.AsyncClient(timeout=1.5) as c:
        for name, url in KNOWN_LOCAL:
            try:
                r = await c.get(f"{url}/models")
                out.append({"name": name, "url": url, "running": r.status_code == 200,
                            "models": [m.get("id") for m in (r.json().get("data") or [])][:20] if r.status_code == 200 else []})
            except httpx.HTTPError:
                out.append({"name": name, "url": url, "running": False, "models": []})
    return out
