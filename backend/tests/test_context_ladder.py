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


def test_king_is_the_context_measured_on_this_3090_and_lower_levels_share_it(settings):
    best, src = routing.best_ctx({"max_ctx": 262144}, "gemma4:26b-a4b-it-mtp-q4_K_M")
    assert best == 131072 and "measured" in src
    assert routing.ladder(best, full=262144, legacy=True) == [32768, 49152, 65536, 81920, 98304, 114688, 131072, 262144]   # legacy
    assert routing.ladder(best, full=262144) == [4096, 8192, 16384, 32768, 51200, 81920, 131072, 262144]   # default: 4K, 8K ...
    assert routing.ladder(98304, full=262144) == [4096, 8192, 16384, 32768, 47104, 67584, 98304, 262144]
    assert routing.ladder(262144) == [4096, 8192, 16384, 32768, 65536, 131072, 262144, 262144]
    assert routing.ladder(32768, legacy=True) == [8192, 12288, 16384, 20480, 24576, 28672, 32768, 32768]   # no full window: Max = King
    lad = routing.ladder(81920, 32768, 262144)                                 # qwen3-coder in the Code tab
    assert lad == [32768, 40960, 49152, 57344, 65536, 73728, 81920, 262144] and len(set(lad)) == 8
    assert routing.ladder(32768, 32768) == [32768] * 8          # the Code tab never goes below 32K
    kings = {n: routing.best_ctx({"max_ctx": 262144}, n)[0] for n in routing.BEST_CTX}
    assert kings == {"qwen3.8:27b": 98304, "gemma4:26b-a4b-it-mtp-q4_K_M": 131072, "qwen3-coder:30b": 81920, "glm-4.7-flash:latest": 98304,
                     "gpt-oss:20b": 131072, "qwen3.5:4b": 262144, "llama3.2:latest": 131072}
    best, src = routing.best_ctx({"max_ctx": 262144}, "qwen3.8:27b-q8_0")   # another tag: not measured, the guide's safe value
    assert best == 32768 and "guide" in src


def test_measured_models_fit_at_king_with_a_normal_desktop(settings):
    # 24 GB card, desktop ~2 GB, 0.5 GB kept free: the budget God's Eye computes on this PC is about 21.5 GB
    for name, (ctx, real) in routing.BEST_CTX.items():
        m = {"name": name, "size_gb": 17.0, "kv_per_token": 30000, "kv_fixed_gb": 0.1, "max_ctx": 262144}
        assert routing.need_gb(m, ctx) == pytest.approx(real)                 # anchored to the measurement, not the formula
        assert routing.fit_ctx(m, 21.5) >= ctx                               # so King is not cut short
        assert routing.need_gb(m, ctx // 2) < real                           # lower levels need less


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
    assert asyncio.run(routing.effort_ctx("qwen3.8:27b", 1))[0] == 8192       # Medium = 8K (default slider)
    settings["legacy_ladder"] = True
    assert asyncio.run(routing.effort_ctx("qwen3.8:27b", 1))[0] == 24576      # legacy: one step above a quarter of your 64K
    settings["legacy_ladder"] = False
    assert asyncio.run(routing.effort_ctx("qwen3.8:27b", 6))[0] == 65536      # King = your 64K
    assert asyncio.run(routing.num_ctx_for("qwen3.8:27b", 32768, own=False))[0] == 32768
    assert asyncio.run(routing.num_ctx_for("qwen3.8:27b", 16384))[0] == 65536  # helpers still use the per-model setting
    assert asyncio.run(routing.effort_ctx("qwen3.8:27b", 7))[0] == 262144     # Max = the model's full window
    assert routing.is_full(7) and not routing.is_full(6)


def test_max_keeps_the_full_window_by_using_system_ram(settings, monkeypatch):
    from app import sysmon
    cat = [{"name": "qwen3.8:27b", "size_gb": 16.52, "kv_per_token": 34816, "kv_fixed_gb": 0, "max_ctx": 262144}]

    async def fake_catalog():
        return cat

    async def fake_budget(c=None):
        return {"available": True, "budget_gb": 21.5}

    monkeypatch.setattr(routing, "catalog", fake_catalog)
    monkeypatch.setattr(routing, "vram_budget", fake_budget)
    monkeypatch.setattr(sysmon, "ram", lambda: {"total_gb": 64, "used_gb": 24})
    settings.update(ram_context=False, combined=False)
    capped, note = asyncio.run(routing.num_ctx_for("qwen3.8:27b", 262144, own=False))
    assert capped < 262144 and "stays on the GPU" in note                      # King and below: GPU only (RAM setting off)
    full, note = asyncio.run(routing.num_ctx_for("qwen3.8:27b", 262144, own=False, allow_ram=True))
    assert full == 262144 and "system RAM" in note                             # Max: the full window, the rest in RAM


def test_models_without_thinking_never_get_think_true(monkeypatch):
    monkeypatch.setitem(routing._caps, "llama3.2:latest", ["completion", "tools"])
    think, cap, note = routing.think_for("llama3.2:latest", True)
    assert think is False and "no thinking mode" in note           # Ollama refuses: "does not support thinking"
    monkeypatch.setitem(routing._caps, "qwen3.8:27b", ["completion", "vision", "tools", "thinking"])
    assert routing.think_for("qwen3.8:27b", True) == (True, routing.THINK_DEFAULT_CAP, "")


def test_best_level_is_king_with_the_reason_for_each_model(settings):
    coder = {"name": "qwen3-coder:30b", "caps": ["completion", "tools"], "max_ctx": 262144}
    why = routing.recommend_why(coder, 81920, 262144, "measured on this 3090")
    assert "King" in why and "80K" in why and "no thinking mode" in why and "system RAM" in why
    gemma = {"name": "gemma4:26b-a4b-it-mtp-q4_K_M", "caps": ["completion", "tools", "thinking"], "max_ctx": 262144}
    assert "Thinking stays off" in routing.recommend_why(gemma, 131072, 262144, "measured on this 3090")
    gptoss = {"name": "gpt-oss:20b", "caps": ["completion", "tools", "thinking"], "max_ctx": 131072}
    assert "Max adds nothing" in routing.recommend_why(gptoss, 131072, 131072, "measured on this 3090")
    assert routing.KING_LEVEL == 6 and routing.MAX_LEVEL == 7


def test_dot_goes_to_the_measured_best_level_and_ties_go_to_the_faster_one(tmp_path, monkeypatch):
    import json as _json
    f = tmp_path / "level_results.json"
    f.write_text(_json.dumps({"models": {
        "qwen3-coder:30b": {"1": {"right": 12, "n": 12, "avg_s": 5.5}, "2": {"right": 10, "n": 12, "avg_s": 5.9}, "6": {"right": 11, "n": 12, "avg_s": 11.7}},
        "qwen3.8:27b": {"1": {"right": 10, "n": 12, "avg_s": 9.6}, "2": {"right": 11, "n": 12, "avg_s": 26.0}, "6": {"right": 11, "n": 12, "avg_s": 45.6}}}}))
    monkeypatch.setattr(routing, "LEVEL_RESULTS", f)
    routing._lr.update(mtime=None, data={})
    assert routing.best_level("qwen3-coder:30b")[0] == 1          # Medium beat King for this model
    assert routing.best_level("qwen3.8:27b")[0] == 2              # High ties King: the faster level wins
    assert routing.best_level("gemma4:26b-a4b-it-mtp-q4_K_M") is None   # not measured: the dot stays on King
    why = routing.recommend_why({"name": "qwen3.8:27b", "caps": ["completion", "tools", "thinking"]}, 98304, 262144, "measured")
    assert "Medium 10/12" in why and "King 11/12" in why and "tie goes to the faster level" in why
    gemma = routing.recommend_why({"name": "gemma4:26b-a4b-it-mtp-q4_K_M", "caps": ["completion", "tools", "thinking"]}, 131072, 262144, "measured")
    assert gemma.startswith("Not measured yet: King by design")


def test_loaded_context_is_reused_and_levels_up_to_king_stay_on_the_gpu(monkeypatch):
    calls = []

    async def want(model, effort, floor=8192):
        return ({1: 36864, 6: 98304, 7: 262144}[effort], "measured")

    async def ctx_for(model, requested, own=True, allow_ram=False, gpu_only=False):
        calls.append((requested, allow_ram, gpu_only))
        return requested, ""

    loaded = {}

    async def info(model):
        return loaded.get(model)

    monkeypatch.setattr(routing, "effort_ctx", want)
    monkeypatch.setattr(routing, "num_ctx_for", ctx_for)
    monkeypatch.setattr(routing, "loaded_info", info)
    loaded["qwen3.8:27b"] = {"context": 98304, "on_gpu": True}
    assert asyncio.run(routing.chat_ctx("qwen3.8:27b", 1)) == (98304, "") and calls == []      # bigger and on the GPU: no reload
    loaded["qwen3.8:27b"] = {"context": 262144, "on_gpu": False}                              # Max left it partly in RAM
    assert asyncio.run(routing.chat_ctx("qwen3.8:27b", 1))[0] == 36864 and calls[-1] == (36864, False, True)   # reload, GPU only
    assert asyncio.run(routing.chat_ctx("qwen3.8:27b", 7))[0] == 262144                       # Max may keep using RAM
    loaded.clear()
    asyncio.run(routing.chat_ctx("qwen3.8:27b", 6))
    assert calls[-1] == (98304, False, True)                                                  # King: GPU only, whatever the RAM setting
    asyncio.run(routing.chat_ctx("qwen3.8:27b", 7))
    assert calls[-1] == (262144, True, False)                                                 # Max: RAM allowed



def test_growing_the_context_unloads_first_or_keeps_a_near_one(monkeypatch):
    async def want(model, effort, floor=8192):
        return (98304, "measured")

    state = {"loaded": {"context": 88064, "on_gpu": True}, "unloaded": 0, "guess": 94208}

    async def info(model):
        return state["loaded"]

    async def ctx_for(model, requested, own=True, allow_ram=False, gpu_only=False):
        return (state["guess"] if state["loaded"] else 90112), ""

    async def unload(model):
        state["unloaded"] += 1
        state["loaded"] = None
        return {"unloaded": True}

    monkeypatch.setattr(routing, "effort_ctx", want)
    monkeypatch.setattr(routing, "loaded_info", info)
    monkeypatch.setattr(routing, "num_ctx_for", ctx_for)
    monkeypatch.setattr(routing, "unload", unload)
    assert asyncio.run(routing.chat_ctx("qwen3.8:27b", 6)) == (88064, "") and state["unloaded"] == 0   # 88K vs 94K: not worth a reload
    state.update(loaded={"context": 36864, "on_gpu": True}, guess=94208)
    assert asyncio.run(routing.chat_ctx("qwen3.8:27b", 6))[0] == 90112 and state["unloaded"] == 1      # measured with the model unloaded
