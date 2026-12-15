"""Thinking per model (measured on the 3090): gemma4 off, GLM capped; the capped stream stops endless thinking and asks again
without thinking."""
import asyncio

from app import qwen, routing


def test_policy_per_model():
    think, cap, note = routing.think_for("gemma4:26b-a4b-it-mtp-q4_K_M", True)
    assert think is False and cap is None and "gemma4" in note
    assert routing.think_for("glm-4.7-flash:latest", True) == (True, 6000, "")
    assert routing.think_for("qwen3.8:27b", True) == (True, routing.THINK_DEFAULT_CAP, "")   # every thinker is capped
    assert routing.think_for("gemma4:26b-a4b-it-mtp-q4_K_M", False) == (False, None, "")   # nothing to say when thinking was not asked for


def fake_rounds(monkeypatch, scripts):
    """Replace _round: each call plays the next script; records the payloads and whether each stream was closed."""
    calls = []

    def _round(client, payload):
        script = scripts[len(calls)]
        rec = {"payload": payload, "closed": False}
        calls.append(rec)

        async def gen():
            try:
                for item in script:
                    yield item
            finally:
                rec["closed"] = True
        return gen()

    monkeypatch.setattr(qwen, "_round", _round)
    return calls


def collect(payload, cap):
    async def go():
        return [kv async for kv in qwen.stream(None, payload, cap)]
    return asyncio.run(go())


def test_endless_thinking_is_stopped_and_asked_again_without_thinking(monkeypatch):
    calls = fake_rounds(monkeypatch, [[("thinking", "x")] * 50 + [("token", "late")],
                                      [("token", "The answer is 400."), ("done", {"eval_count": 5})]])
    out = collect({"model": "glm-4.7-flash:latest", "think": True}, 10)
    assert ("retry", 11) in out and ("token", "late") not in out
    assert ("token", "The answer is 400.") in out
    assert calls[0]["closed"] and calls[1]["payload"]["think"] is False and calls[0]["payload"]["think"] is True


def test_thinking_that_reaches_an_answer_is_left_alone(monkeypatch):
    calls = fake_rounds(monkeypatch, [[("thinking", "x")] * 5 + [("token", "Done.")] + [("thinking", "y")] * 50 + [("done", {})]])
    out = collect({"think": True}, 10)
    assert not any(k == "retry" for k, _ in out) and len(calls) == 1 and ("token", "Done.") in out
    fake_rounds(monkeypatch, [[("thinking", "x")] * 3 + [("tool_calls", [{"function": {"name": "web_search"}}])] + [("thinking", "y")] * 20])
    assert not any(k == "retry" for k, _ in collect({"think": True}, 5))   # a tool call counts as acting, not looping


def test_no_cap_passes_everything_through(monkeypatch):
    fake_rounds(monkeypatch, [[("thinking", "x")] * 100 + [("token", "ok")]])
    out = collect({"think": True}, None)
    assert len(out) == 101 and out[-1] == ("token", "ok")
