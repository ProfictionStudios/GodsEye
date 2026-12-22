"""Model routing: exact KV sizes, GPU fit, and no silent fallback."""
import asyncio

import pytest

from app import routing

QWEN35_27B = {"general.architecture": "qwen35", "qwen35.block_count": 65, "qwen35.nextn_predict_layers": 1, "qwen35.full_attention_interval": 4,
              "qwen35.attention.head_count": 24, "qwen35.attention.head_count_kv": 4, "qwen35.attention.key_length": 256, "qwen35.attention.value_length": 256}


def model(name, caps, size=16.5, kv=65536, version=3.8, params=27, moe=False):
    return {"name": name, "caps": caps, "size_gb": size, "kv_per_token": kv, "max_ctx": 262144, "version": version, "param_b": params, "moe": moe, "loaded": None}


def test_kv_cache_size_matches_ollama():
    # hybrid qwen35: 64 layers / every 4th has a KV cache = 16 layers x 4 heads x (256 + 256) x 2 bytes
    assert routing.kv_bytes_per_token(QWEN35_27B, "qwen35") == 65536
    nine_b = {**QWEN35_27B, "qwen35.block_count": 33}
    assert routing.kv_bytes_per_token(nine_b, "qwen35") == 32768      # Ollama's log: 4096 tokens = 128 MiB
    assert routing.kv_bytes_per_token(QWEN35_27B, "qwen35", "q8_0") < 65536 * 0.6


def test_fit_ctx_grows_with_budget_and_is_zero_when_weights_do_not_fit():
    m = model("big", ["completion"])
    assert routing.fit_ctx(m, 21.7) > routing.fit_ctx(m, 19.0) > 0
    assert routing.fit_ctx(model("huge", ["completion"], size=21.1, kv=20480), 21.7) == 0


@pytest.fixture
def settings(monkeypatch):
    s = {"preferred_model": "", "routing": {}, "num_ctx": 16384}
    monkeypatch.setattr(routing.C, "get_settings", lambda: s)
    return s


def pick(task, cat, current=None):
    return asyncio.run(routing.pick(task, current, cat, budget=21.7))


def test_pinned_model_that_is_missing_raises(settings):
    settings["routing"]["vision"] = "gone:7b"
    with pytest.raises(routing.RoutingError, match="not installed"):
        pick("vision", [model("a", ["completion", "vision"])])


def test_pinned_model_without_the_capability_raises(settings):
    settings["routing"]["vision"] = "text:1b"
    with pytest.raises(routing.RoutingError, match="image input"):
        pick("vision", [model("text:1b", ["completion"])])


def test_automatic_without_any_capable_model_raises(settings):
    with pytest.raises(routing.RoutingError, match="needs image input"):
        pick("vision", [model("text:1b", ["completion"])])


def test_automatic_prefers_newer_dense_models_that_fit(settings):
    cat = [model("old:27b", ["completion", "tools"], version=3.5), model("new:27b", ["completion", "tools"], version=3.8),
           model("moe:35b", ["completion", "tools"], size=21.1, kv=20480, version=3.6, params=35, moe=True)]
    assert pick("code", cat)["model"] == "new:27b"


def test_inherit_tasks_follow_the_running_model(settings):
    cat = [model("small:9b", ["completion"], size=6.1, kv=32768, params=9), model("new:27b", ["completion"])]
    assert pick("memory", cat, current="small:9b")["model"] == "small:9b"


def test_chat_pin_is_the_default_model_setting(settings):
    settings["preferred_model"] = "small:9b"
    cat = [model("small:9b", ["completion"], size=6.1), model("new:27b", ["completion"])]
    r = pick("chat", cat)
    assert r["model"] == "small:9b" and not r["auto"]


def test_measured_models_follow_the_benchmark_not_version_numbers(settings):
    glm = {**model("glm-4.7-flash:latest", ["completion", "tools"], size=17.7, kv=28800, version=4.7, params=29.9, moe=True)}
    qwen = model("qwen3.8:27b", ["completion", "tools", "vision"], size=16.5, kv=34816, version=3.8, params=27.3)
    coder = model("qwen3-coder:30b", ["completion", "tools"], size=17.3, kv=52224, version=3, params=30.5, moe=True)
    cat = [glm, qwen, coder]
    assert pick("chat", cat)["model"] == "qwen3.8:27b"        # GLM's "4.7" no longer beats Qwen's "3.8"
    assert pick("code", cat)["model"] == "qwen3-coder:30b"    # the only model with 6/6 coding
    assert "benchmark" in pick("chat", cat)["why"]


def test_chat_prefers_the_responsive_model_vision_keeps_the_strongest(settings):
    gemma = model("gemma4:26b-a4b-it-mtp-q4_K_M", ["completion", "tools", "vision", "thinking"], size=17.4, kv=10880, version=4, params=25.2, moe=True)
    qwen = model("qwen3.8:27b", ["completion", "tools", "vision", "thinking"], size=16.5, kv=34816, version=3.8, params=27.3)
    assert pick("chat", [qwen, gemma])["model"] == "gemma4:26b-a4b-it-mtp-q4_K_M"   # ~2x faster, nearly the same quality
    assert pick("vision", [qwen, gemma])["model"] == "qwen3.8:27b"                   # overall quality ranking for the rest
