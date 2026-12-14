"""Context per Thinking level (King = the model's best context on the 3090) and the KV estimate for sliding-window and latent-attention
models, checked against real nvidia-smi measurements made on the RTX 3090 on 15 Dec 2026 (q8_0 KV cache, flash attention)."""
import asyncio

import pytest

from app import routing

# metadata as Ollama's /api/show reports it for the installed models
GEMMA4 = {"general.architecture": "gemma4", "gemma4.block_count": 30, "gemma4.attention.head_count": 16,
          "gemma4.attention.head_count_kv": [8, 8, 8, 8, 8, 2] * 5, "gemma4.attention.key_length": 512, "gemma4.attention.value_length": 512,
          "gemma4.attention.key_length_swa": 256, "gemma4.attention.value_length_swa": 256, "gemma4.attention.sliding_window": 1024,
          "gemma4.attention.sliding_window_pattern": [True, True, True, True, True, False] * 5}
GLM = {"general.architecture": "glm4moelite", "glm4moelite.block_count": 47, "glm4moelite.attention.head_count": 20,
       "glm4moelite.attention.head_count_kv": 20, "glm4moelite.attention.key_length": 256, "glm4moelite.attention.value_length": 256,
       "glm4moelite.attention.kv_lora_rank": 512, "glm4moelite.rope.dimension_count": 64}
GPT_OSS = {"general.architecture": "gpt-oss", "gpt-oss.block_count": 24, "gpt-oss.attention.head_count": 64, "gpt-oss.attention.head_count_kv": 8,
           "gpt-oss.attention.key_length": 64, "gpt-oss.attention.value_length": 64, "gpt-oss.attention.sliding_window": 128}


def entry(info, arch, size):
    return {"size_gb": size, "kv_per_token": routing.kv_bytes_per_token(info, arch, "q8_0"),
            "kv_fixed_gb": routing.kv_fixed_bytes(info, arch, "q8_0") / 2**30, "max_ctx": 262144}


def test_sliding_window_layers_do_not_grow_with_context():
    # only the 5 full-attention layers (2 KV heads each, 512 + 512) grow: 5 x 2 x 1024 x 34/32 bytes
    assert routing.kv_bytes_per_token(GEMMA4, "gemma4", "q8_0") == 10880
    assert 0.05 < routing.kv_fixed_bytes(GEMMA4, "gemma4", "q8_0") / 2**30 < 0.2
    # gpt-oss: every other layer is sliding-window
    assert routing.kv_bytes_per_token(GPT_OSS, "gpt-oss", "f16") == 12 * 8 * 128 * 2


def test_latent_attention_caches_one_compressed_vector_per_layer():
    assert routing.kv_bytes_per_token(GLM, "glm4moelite", "f16") == 47 * (512 + 64) * 2


@pytest.mark.parametrize("info,arch,size,ctx,real", [
    (GEMMA4, "gemma4", 17.44, 65536, 19.44),
    (GLM, "glm4moelite", 17.71, 32768, 18.84),
    (GPT_OSS, "gpt-oss", 12.85, 32768, 12.66),
])
def test_estimate_is_safe_and_close_to_the_measurement(info, arch, size, ctx, real):
    est = routing.need_gb(entry(info, arch, size), ctx)
    assert real <= est <= real + 2.0     # never below the real use (no surprise spill to the CPU), and not wildly above


@pytest.fixture
def settings(monkeypatch):
    s = {"model_ctx": {}}
    monkeypatch.setattr(routing.C, "get_settings", lambda: s)
    return s


def test_king_is_the_guide_context_and_lower_levels_share_it(settings):
    best, src = routing.best_ctx({"max_ctx": 262144}, "gemma4:26b-a4b-it-mtp-q4_K_M")
    assert best == 65536 and "guide" in src
    assert routing.ladder(best) == [32768, 32768, 32768, 49152, 49152, 49152, 65536]
    assert routing.ladder(32768) == [16384, 16384, 16384, 24576, 24576, 24576, 32768]
    assert routing.ladder(32768, 32768) == [32768] * 7          # the Code tab never goes below 32K
    assert routing.best_ctx({"max_ctx": 262144}, "qwen3.8:27b")[0] == 32768
    assert routing.best_ctx({"max_ctx": 262144}, "qwen3.8:27b-q8_0")[0] == 32768   # another tag of a guide model


def test_own_setting_wins_and_the_model_maximum_caps(settings):
    settings["model_ctx"] = {"qwen3.8:27b": 49152}
    assert routing.best_ctx({"max_ctx": 262144}, "qwen3.8:27b") == (49152, "your setting in Settings > Models")
    assert routing.best_ctx({"max_ctx": 16384}, "gemma4:26b-a4b-it-mtp-q4_K_M")[0] == 16384


def test_unknown_model_gets_the_largest_size_that_fits(settings):
    m = {"size_gb": 20.0, "kv_per_token": 65536, "max_ctx": 131072}
    best, src = routing.best_ctx(m, "something:new", card_gb=22.4)
    assert best == 16384 and routing.need_gb(m, best) <= 22.4 < routing.need_gb(m, 32768)
    assert "not in your guide" in src


def test_effort_ctx_and_num_ctx_for_do_not_apply_the_own_setting_twice(settings, monkeypatch):
    cat = [{"name": "qwen3.8:27b", "size_gb": 16.52, "kv_per_token": 34816, "kv_fixed_gb": 0, "max_ctx": 262144}]

    async def fake_catalog():
        return cat

    async def fake_budget(c=None):
        return {"available": True, "budget_gb": 21.5}

    monkeypatch.setattr(routing, "catalog", fake_catalog)
    monkeypatch.setattr(routing, "vram_budget", fake_budget)
    settings["model_ctx"] = {"qwen3.8:27b": 65536}
    assert asyncio.run(routing.effort_ctx("qwen3.8:27b", 1))[0] == 32768      # Medium = half of your 64K
    assert asyncio.run(routing.effort_ctx("qwen3.8:27b", 6))[0] == 65536      # King = your 64K
    assert asyncio.run(routing.num_ctx_for("qwen3.8:27b", 32768, own=False))[0] == 32768
    assert asyncio.run(routing.num_ctx_for("qwen3.8:27b", 16384))[0] == 65536  # helpers still use the per-model setting
