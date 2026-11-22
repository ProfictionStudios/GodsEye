"""AI Agent Manager + 3D Generation Model Manager: key storage, settings, local-only guard, routing, model registry refusals."""
import asyncio

import pytest

from app import config as C
from app.aimanager import benchmark, models3d as M, providers as P, secretstore, taskrouting as R


@pytest.fixture
def mem_settings(monkeypatch):
    """Settings in memory (the real settings file is never touched)."""
    store = {**C._defaults, "agents_enabled": {"claude": True, "codex": False}}
    monkeypatch.setattr(C, "get_settings", lambda: {**store})
    monkeypatch.setattr(C, "save_settings", lambda patch: store.update({k: v for k, v in patch.items() if k in C._defaults}) or {**store})
    return store


@pytest.fixture
def tmp_secrets(tmp_path, monkeypatch):
    monkeypatch.setattr(secretstore, "DIR", tmp_path / "secrets")
    return tmp_path / "secrets"


def test_key_is_encrypted_and_round_trips(tmp_secrets):
    secretstore.save("provider_openai", "sk-live-THIS-IS-SECRET")
    raw = (tmp_secrets / "provider_openai.bin").read_bytes()
    assert b"THIS-IS-SECRET" not in raw and b"sk-live" not in raw
    assert secretstore.get("provider_openai") == "sk-live-THIS-IS-SECRET"
    assert secretstore.delete("provider_openai") and not secretstore.has("provider_openai")
    with pytest.raises(ValueError):
        secretstore.save("../escape", "x")


def test_status_never_returns_a_key(mem_settings, tmp_secrets, monkeypatch):
    async def ol():
        return {"state": "connected", "version": "x", "models": [{"name": "m1"}]}
    monkeypatch.setattr(P.services, "ollama_status", ol)
    secretstore.save("provider_openai", "sk-abc-123-secret")
    st = asyncio.run(P.status())
    assert "sk-abc-123-secret" not in repr(st)
    o = next(p for p in st["providers"] if p["id"] == "openai")
    assert o["key_set"] is True and o["auth"]["state"] == "key saved"


def test_local_only_blocks_cloud_before_sending(mem_settings, monkeypatch):
    P.save({"local_only": True})
    sent = []

    async def fake_run(*a, **k):
        sent.append(a)
        return {"ok": True, "text": "should not happen"}
    monkeypatch.setattr(P.agents, "run", fake_run)

    async def chunk(_):
        return None
    for pid in ("claude", "codex", "openai", "opencode"):
        r = asyncio.run(P.run(pid, "hello", chunk))
        assert r["ok"] is False and r.get("blocked") and "Local-only" in r["error"]
    assert sent == []
    with pytest.raises(ValueError):
        P.choose("claude")


def test_config_validation_and_permissions(mem_settings):
    c = P.set_config("claude", {"model": "sonnet", "timeout": 5, "retries": 9, "permissions": "read_only"})
    assert c["model"] == "sonnet" and c["timeout"] == 30 and c["retries"] == 3 and c["permissions"] == "read_only"
    with pytest.raises(ValueError):
        P.set_config("claude", {"permissions": "shell"})
    with pytest.raises(ValueError):
        P.set_config("openai", {"endpoint": "ftp://x"})


def test_read_only_permission_overrides_an_edit_request(mem_settings, monkeypatch):
    P.set_config("claude", {"permissions": "read_only"})
    seen = {}

    async def fake_run(pid, prompt, on_chunk, timeout=420, cwd=None, edit=False, model=None):
        seen["edit"] = edit
        return {"ok": True, "text": "done"}
    monkeypatch.setattr(P.agents, "run", fake_run)

    async def chunk(_):
        return None
    asyncio.run(P.run("claude", "change the file", chunk, cwd="E:/x", edit=True))
    assert seen["edit"] is False


def test_choosing_a_cli_agent_needs_consent(mem_settings):
    with pytest.raises(ValueError):
        P.choose("codex")          # not enabled = no consent yet
    P.choose("claude", as_default=True)
    s = P.settings()
    assert s["active"] == "claude" and s["default"] == "claude"
    P.disconnect("claude")         # disabling never touches the CLI's own sign-in, and the active agent falls back to local Demon
    assert P.settings()["active"] == "ollama" and C.get_settings()["agents_enabled"]["claude"] is False


def test_custom_provider_local_or_cloud(mem_settings):
    P.add_custom("LM Studio", "http://127.0.0.1:1234/v1", False)
    P.add_custom("Router", "https://openrouter.ai/api/v1", True)
    cat = P.catalog()
    assert cat["custom_lm_studio"]["cloud"] is False and cat["custom_router"]["cloud"] is True
    with pytest.raises(ValueError):
        P.add_custom("bad", "localhost:1234", False)


def test_task_classification():
    assert R.classify("write a MonoBehaviour that opens a door") == "unity_csharp"
    assert R.classify("bpy script that adds a cube") == "blender_python"
    assert R.classify("analyze my project and list the risks") == "project_analysis"
    assert R.classify("fix this python traceback") == "coding"
    assert R.classify("good morning") == "chat"


def test_routing_never_switches_silently(mem_settings, monkeypatch):
    monkeypatch.setattr(R, "available", lambda pid, st=None: (pid in ("ollama", "claude"), "" if pid in ("ollama", "claude") else "not enabled"))
    r = R.route("write a MonoBehaviour")              # automatic routing off: the active agent
    assert r["provider"] == "ollama" and r["how"] == "active"
    P.save({"auto_routing": True})
    r = R.route("write a MonoBehaviour")              # on: the first available coding agent, and the reply says so
    assert r["provider"] == "claude" and r["how"] == "automatic" and "automatic routing" in r["reason"]
    R.set_override("unity_csharp", "codex")           # a hand-set task wins even when unavailable: the error is shown, no swap
    r = R.route("write a MonoBehaviour")
    assert r["provider"] == "codex" and r["how"] == "override" and r["available"] is False
    assert R.fallbacks("claude") == []                # fallback off by default


def test_3d_registry_refusals(mem_settings):
    if not M._present(M.MODELS["hunyuan3d_2mv"]["files"][0]) and M.plan("hunyuan3d_2mv")["fits"]:
        with pytest.raises(ValueError, match="confirm"):          # nothing is downloaded without confirmation
            asyncio.run(M.download("hunyuan3d_2mv", confirm=False))
        assert "hunyuan3d_2mv" not in M._tasks
    with pytest.raises(ValueError, match="own Python environment"):
        asyncio.run(M.download("triposg", confirm=True))
    with pytest.raises(ValueError, match="not connected to the 3D pipeline"):
        M.set_default("single", "hunyuan3d_2")         # single-view Hunyuan is not wired into the pipeline
    if all(M._present(f) for f in M.MODELS["hunyuan3d_2mv"]["files"]):
        assert M.set_default("multi", "hunyuan3d_2mv")["multi"] == "hunyuan3d_2mv"   # wired in after winning the benchmark (20 Nov 2026)
    with pytest.raises(ValueError, match="current default"):
        M.remove("trellis2_pixal3d", confirm=True)
    with pytest.raises(ValueError):
        M.set_default("single", "pixal3d_mv")        # a multi-view model is not a single-picture model


def test_download_refused_without_disk_space(mem_settings, monkeypatch):
    monkeypatch.setattr(M, "disk", lambda: {"folder": "X:/models", "free_gb": 3.0, "total_gb": 100.0})
    pl = M.plan("hunyuan3d_21")
    if pl["files"]:
        assert pl["fits"] is False
        with pytest.raises(ValueError, match="not enough disk space"):
            asyncio.run(M.download("hunyuan3d_21", confirm=True))


def test_hunyuan_graphs_follow_the_official_templates():
    g = M.hunyuan_graph("hunyuan3d_2mv", {"front": "f.png", "left": "l.png", "back": "b.png", "right": "r.png"}, 7, "3d/x")
    assert g["cond"]["class_type"] == "Hunyuan3Dv2ConditioningMultiView" and set(g["cond"]["inputs"]) == {"front", "left", "back", "right"}
    assert g["ks"]["inputs"]["steps"] == 20 and g["ks"]["inputs"]["cfg"] == 7.5 and g["dec"]["inputs"]["octree_resolution"] == 256
    t = M.hunyuan_graph("hunyuan3d_2mv_turbo", {"front": "f.png", "back": "b.png"}, 7, "3d/x")
    assert t["ks"]["inputs"]["positive"] == ["fg", 0] and set(t["cond"]["inputs"]) == {"front", "back"}
    s = M.hunyuan_graph("hunyuan3d_21", {"front": "f.png"}, 7, "3d/x")
    assert s["cond"]["class_type"] == "Hunyuan3Dv2Conditioning" and s["lat"]["inputs"]["resolution"] == 4096 and s["ks"]["inputs"]["steps"] == 30
    with pytest.raises(ValueError):
        M.hunyuan_graph("hunyuan3d_2", {}, 7, "3d/x")


def test_benchmark_only_runs_installed_wired_models():
    assert benchmark.runnable("triposg") == (False, "no benchmark graph for this model yet")
    ok, why = benchmark.runnable("hunyuan3d_2mv")
    assert ok or why == "not installed"
    with pytest.raises(ValueError):
        asyncio.run(benchmark.start({"models": ["triposg"], "asset_id": "x"}))
