"""AI core providers: message formats, tool-call streaming from an OpenAI-compatible server, keys, OOM detection."""
import asyncio
import json
import socket
import threading
import time

import pytest


@pytest.fixture
def mem_settings(monkeypatch):
    """Settings in memory: tests never write E:\\AI\\GodsEye\\config\\settings.json."""
    from app import config as C
    store = {"core": {}, "ai_manager": {}}
    monkeypatch.setattr(C, "get_settings", lambda: dict(store))
    monkeypatch.setattr(C, "save_settings", lambda patch: store.update(patch) or dict(store))
    return store


def test_split_key_and_local_urls(mem_settings):
    from app.core import providers as P
    assert P.split_key("ollama/qwen3.8:27b") == ("ollama", "qwen3.8:27b")
    assert P.split_key("qwen3.8:27b") == ("ollama", "qwen3.8:27b")          # a bare Ollama name (its own ':' is not a provider)
    assert P.is_local_url("http://127.0.0.1:8080/v1") and P.is_local_url("http://192.168.1.20:11434")
    assert P.is_local_url("http://172.20.0.5:8000/v1") and not P.is_local_url("http://172.40.0.5/v1")
    assert not P.is_local_url("https://api.openai.com/v1")


def test_oom_messages_are_recognised():
    from app.core import providers as P
    for msg in ("CUDA error: out of memory", "llama runner: cudaMalloc failed", "model requires more system memory (20 GiB) than is available",
                "ggml_backend_cuda_buffer_type_alloc_buffer: allocating 2048 MiB on device 0: cudaMalloc failed"):
        assert P.OOM.search(msg), msg
    assert not P.OOM.search("model 'x' not found")


def test_ollama_wire_format():
    from app.core.providers import OllamaProvider
    w = OllamaProvider.to_wire([
        {"role": "user", "content": "look", "images": ["AAAA"]},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "name": "read_file", "arguments": {"path": "a.py"}}]},
        {"role": "tool", "name": "read_file", "tool_call_id": "c1", "content": "print(1)"}])
    assert w[0]["images"] == ["AAAA"]
    assert w[1]["tool_calls"] == [{"function": {"name": "read_file", "arguments": {"path": "a.py"}}}]
    assert w[2] == {"role": "tool", "content": "print(1)", "tool_name": "read_file"}


def test_openai_wire_format():
    from app.core.providers import OpenAICompatProvider
    w = OpenAICompatProvider.to_wire([
        {"role": "user", "content": "look", "images": ["AAAA"]},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "name": "read_file", "arguments": {"path": "a.py"}}]},
        {"role": "tool", "name": "read_file", "tool_call_id": "c1", "content": "print(1)"}])
    assert w[0]["content"][1] == {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}
    assert w[1]["tool_calls"][0]["function"] == {"name": "read_file", "arguments": json.dumps({"path": "a.py"})}
    assert w[2] == {"role": "tool", "tool_call_id": "c1", "content": "print(1)"}


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@pytest.fixture(scope="module")
def fake_openai():
    """A real HTTP server speaking the OpenAI streaming protocol, with tool-call arguments split over several chunks the way
    llama-server and vLLM send them."""
    import uvicorn
    from fastapi import FastAPI, Request
    from fastapi.responses import StreamingResponse, JSONResponse
    app = FastAPI()
    seen = {}

    @app.get("/v1/models")
    def models(request: Request):
        seen["auth"] = request.headers.get("authorization")
        return {"data": [{"id": "local-coder", "owned_by": "llamacpp"}, {"id": "nomic-embed-text"}]}

    @app.post("/v1/chat/completions")
    async def chat(request: Request):
        body = await request.json()
        seen["body"] = body

        def sse(o):
            return f"data: {json.dumps(o)}\n\n"

        async def gen():
            if body.get("tools"):
                yield sse({"choices": [{"delta": {"reasoning_content": "need the tool"}}]})
                yield sse({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_a", "function": {"name": "read_", "arguments": "{\"pa"}}]}}]})
                yield sse({"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"name": "file", "arguments": "th\": \"a.py\"}"}}]}}]})
                yield sse({"choices": [{"delta": {"tool_calls": [{"index": 1, "id": "call_b", "function": {"name": "search", "arguments": "{}"}}]}}]})
            else:
                for piece in ("Hel", "lo"):
                    yield sse({"choices": [{"delta": {"content": piece}}]})
            yield sse({"choices": [], "usage": {"prompt_tokens": 11, "completion_tokens": 2}})
            yield "data: [DONE]\n\n"
        return StreamingResponse(gen(), media_type="text/event-stream")

    @app.post("/v1/embeddings")
    async def emb(request: Request):
        body = await request.json()
        return JSONResponse({"data": [{"index": i, "embedding": [float(i), 1.0]} for i, _ in enumerate(body["input"])]})

    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}/v1", seen
    server.should_exit = True
    t.join(timeout=5)


def _collect(agen):
    async def go():
        return [ev async for ev in agen]
    return asyncio.run(go())


def test_openai_compat_stream_text_and_tools(fake_openai, mem_settings):
    from app.core.providers import OpenAICompatProvider
    url, seen = fake_openai
    p = OpenAICompatProvider("llamacpp", "llama.cpp", url)
    assert p.local
    evs = _collect(p.chat("local-coder", [{"role": "user", "content": "hi"}], None, {"temperature": 0}))
    assert "".join(e["text"] for e in evs if e["type"] == "token") == "Hello"
    done = [e for e in evs if e["type"] == "done"][0]["stats"]
    assert done["prompt_tokens"] == 11 and done["completion_tokens"] == 2
    tools = [{"type": "function", "function": {"name": "read_file", "parameters": {"type": "object", "properties": {}}}}]
    evs = _collect(p.chat("local-coder", [{"role": "user", "content": "read a.py"}], tools, {}))
    calls = [e for e in evs if e["type"] == "tool_calls"][0]["calls"]
    assert calls == [{"id": "call_a", "name": "read_file", "arguments": {"path": "a.py"}}, {"id": "call_b", "name": "search", "arguments": {}}]
    assert any(e["type"] == "thinking" for e in evs)
    assert seen["body"]["tools"] == tools


def test_openai_compat_models_and_embeddings(fake_openai, mem_settings):
    from app.core.providers import OpenAICompatProvider
    url, _ = fake_openai
    p = OpenAICompatProvider("llamacpp", "llama.cpp", url)
    ms = asyncio.run(p.models())
    assert [m["key"] for m in ms] == ["llamacpp/local-coder", "llamacpp/nomic-embed-text"]
    assert ms[1]["embedding"] and not ms[0]["embedding"] and ms[0]["caps_known"] is False
    assert asyncio.run(p.embed("nomic-embed-text", ["a", "b"])) == [[0.0, 1.0], [1.0, 1.0]]


def test_cloud_provider_refused_in_local_only_mode(mem_settings):
    from app.core.providers import OpenAICompatProvider
    mem_settings["ai_manager"] = {"local_only": True}
    p = OpenAICompatProvider("openai", "OpenAI API", "https://api.openai.com/v1", "openai", cloud=True)
    evs = _collect(p.chat("gpt-x", [{"role": "user", "content": "hi"}]))
    assert evs[0]["type"] == "error" and "Local-only mode" in evs[0]["error"]


def test_provider_list_includes_extra_hosts(mem_settings):
    from app.core import providers as P
    mem_settings["core"] = {"ollama_hosts": [{"id": "laptop3080", "name": "RTX 3080 laptop", "url": "http://192.168.1.30:11434"}],
                            "endpoints": [{"id": "llamacpp", "name": "llama.cpp", "url": "http://127.0.0.1:8080/v1"}]}
    ps = P.all_providers()
    assert ps["ollama"].kind == "ollama" and ps["laptop3080"].kind == "ollama" and ps["laptop3080"].local
    assert ps["llamacpp"].kind == "openai"
    assert P.split_key("laptop3080/qwen3.5:9b") == ("laptop3080", "qwen3.5:9b")
