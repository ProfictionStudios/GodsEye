"""Long memory (RAM split) and Graphify project graphs."""
import asyncio
from pathlib import Path

import pytest

from app import config as C, graphctx, routing

M27 = {"name": "qwen3.8:27b", "size_gb": 16.52, "max_ctx": 262144, "kv_per_token": 65536}


def test_ram_split_numbers():
    sp = routing.ram_split(M27, 200000, 21.0, 46.0)
    assert sp["fits_gpu"] is False and sp["fits_ram"] is True
    assert sp["gpu_gb"] == 21.0 and abs(sp["need_gb"] - (sp["gpu_gb"] + sp["ram_gb"])) < 0.02
    assert routing.ram_split(M27, 32768, 21.0, 46.0)["fits_gpu"] is True
    assert routing.ram_split(M27, 262144, 21.0, 10.0)["fits_ram"] is False          # 6 GB of RAM always stays free
    assert routing.max_ctx_with_ram(M27, 21.0, 46.0) == 262144                      # never above the model's own maximum
    assert routing.max_ctx_with_ram(M27, 21.0, 8.0) < 262144


@pytest.fixture
def settings(monkeypatch):
    store = {**C._defaults}
    monkeypatch.setattr(C, "get_settings", lambda: {**store})
    monkeypatch.setattr(routing, "catalog", lambda: asyncio.sleep(0, [dict(M27)]))
    monkeypatch.setattr(routing, "vram_budget", lambda cat=None: asyncio.sleep(0, {"budget_gb": 21.0}))
    from app import sysmon
    monkeypatch.setattr(sysmon, "ram", lambda: {"total_gb": 63.9, "used_gb": 17.9})
    return store


def test_gpu_only_caps_and_says_how_to_keep_it(settings):
    n, note = asyncio.run(routing.num_ctx_for("qwen3.8:27b", 200000))
    assert n < 200000 and "stays on the GPU" in note and "Use RAM when the GPU is full" in note


def test_ram_context_keeps_200k_and_reports_the_split(settings):
    settings["ram_context"] = True
    n, note = asyncio.run(routing.num_ctx_for("qwen3.8:27b", 200000))
    assert n == 200000 and "system RAM" in note


def test_never_above_the_model_maximum(settings):
    settings["ram_context"] = True
    n, note = asyncio.run(routing.num_ctx_for("qwen3.8:27b", 400000))
    assert n == 262144 and "at most 262,144" in note


def test_graph_mirror_never_writes_into_the_project(tmp_path, monkeypatch):
    if not graphctx._exe():
        pytest.skip("graphify is not installed")
    proj = tmp_path / "proj"
    (proj / "src").mkdir(parents=True)
    (proj / "src" / "door.py").write_text("class Door:\n    def open(self):\n        return lock()\n\n\ndef lock():\n    return True\n", encoding="utf-8")
    (proj / "node_modules").mkdir()
    (proj / "node_modules" / "skip.js").write_text("function x() {}\n", encoding="utf-8")
    monkeypatch.setattr(graphctx, "BASE", tmp_path / "cache")
    monkeypatch.setattr(graphctx, "enabled", lambda: True)
    before = sorted(str(p.relative_to(proj)) for p in proj.rglob("*"))
    i = graphctx.build(proj)
    assert i["graph"] and i["nodes"] and not i["error"], i
    assert sorted(str(p.relative_to(proj)) for p in proj.rglob("*")) == before            # nothing written into the project
    assert not (tmp_path / "cache" / graphctx._id(proj) / "src" / "node_modules").exists()  # skipped folders are not mirrored
    out = graphctx.query(proj, "how does the door open", 400)
    assert out and "door.py" in out
    assert graphctx.remove(proj) and graphctx.query(proj, "door", 400) is None
