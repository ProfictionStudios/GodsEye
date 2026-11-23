"""Redesign Batch 2: the New Model workspace backend and the per-workspace AI agent. No GPU, no network: generation and agents are
stubbed; the tests check what really happens on Generate (gates, approval, background chain) and that nothing switches silently."""
import asyncio

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from app import config as C, db, services
from app.pipeline import agent as AG, context, newmodel, runner, states as S, store


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "SETTINGS_FILE", tmp_path / "settings.json")       # never the real settings.json
    runner.AUTO_SUMMARY = False

    async def offline(deep=False):
        return {"state": "stopped"}
    monkeypatch.setattr(services, "comfy_status", offline)                   # subject masks fall back to the background colour
    yield
    runner.AUTO_SUMMARY = True


def picture(tmp_path, name="ref.png", boxes=((150, 100, 450, 520),)):
    im = Image.new("RGB", (600, 600), (59, 59, 59))
    d = ImageDraw.Draw(im)
    for b in boxes:
        d.rectangle(b, fill=(140, 110, 80))
    p = tmp_path / name
    im.save(p)
    return db.add_asset("upload", p, "image/png", {"name": name})


def client():
    from app import main
    return TestClient(main.app, base_url="http://127.0.0.1:8700")


async def fake_available():
    return [{"id": "auto", "name": "Qwen", "status": "ok", "reason": ""},
            {"id": "cli:claude", "name": "Claude Code", "status": "not enabled", "reason": "enable it in Settings > Other agents"}]


def test_agent_choice_is_per_workspace_and_persisted():
    assert AG.choice("model3d") == "auto" and AG.choice("texture") == "auto"
    AG.set_choice("texture", "cli:gemini")
    assert AG.choice("texture") == "cli:gemini"
    assert AG.choice("model3d") == "auto"                                     # other workspaces keep their own choice
    assert C.get_settings()["workspace_agents"]["texture"] == "cli:gemini"   # stored, not just in memory
    with pytest.raises(ValueError):
        AG.set_choice("nowhere", "auto")
    with pytest.raises(ValueError):
        AG.set_choice("model3d", "gpt")                                        # must be auto, model:<key> or cli:<id>
    assert AG.workspace_for_stage("texture") == "texture" and AG.workspace_for_stage("hd_mesh") == "model3d"


def test_json_from_agent_text():
    assert AG._json_from('{"prompt": "a chest"}') == {"prompt": "a chest"}
    assert AG._json_from('Sure!\n```json\n{"prompt": "a chest"}\n```') == {"prompt": "a chest"}
    assert "raw" in AG._json_from("no json here")


def test_cli_agent_gets_text_only_and_says_so(monkeypatch):
    from app import agents as cli
    seen = {}

    async def fake_run(aid, prompt, on_chunk, **kw):
        seen["aid"], seen["prompt"] = aid, prompt
        return {"ok": True, "text": '{"prompt": "x"}', "seconds": 1}
    monkeypatch.setattr(cli, "run", fake_run)
    res = asyncio.run(AG.ask_json("cli:claude", "Task", images=["aGVsbG8="]))
    assert seen["aid"] == "claude" and "JSON" in seen["prompt"]
    assert res["pictures_sent"] == 0 and "not sent" in res["note"]


def test_unavailable_agent_raises_never_switches(monkeypatch):
    from app import agents as cli

    async def fail(aid, prompt, on_chunk, **kw):
        return {"ok": False, "text": "", "error": "Claude Code is not enabled"}
    monkeypatch.setattr(cli, "run", fail)
    with pytest.raises(AG.AgentError, match="not enabled"):
        asyncio.run(AG.ask_json("cli:claude", "Task"))


def test_stage_ask_routes_to_the_workspace_agent(monkeypatch, tmp_path):
    p = store.create_project("Chest", category="prop", target="game")
    a = picture(tmp_path)
    asyncio.run(runner.start(p["id"], "reference", settings={"asset_id": a["id"]}))
    AG.set_choice("model3d", "cli:codex")
    got = {}

    async def fake_ask(agent_id, text, images=None, num_ctx=8192):
        got["agent"], got["images"] = agent_id, images
        return {"agent": agent_id, "name": "Codex", "model": "Codex", "answer": {"summary": "a chest"}, "pictures_sent": 0,
                "note": "Codex receives text only: 1 picture(s) not sent"}
    monkeypatch.setattr(AG, "ask_json", fake_ask)
    res = asyncio.run(context.make_spec(p["id"], force=True))
    assert got["agent"] == "cli:codex" and res["agent"] == "cli:codex" and "not sent" in res["note"]
    assert store.spec(p["id"])["spec"]["summary"] == "a chest"


def test_new_model_validates_before_doing_anything(monkeypatch, tmp_path):
    monkeypatch.setattr(AG, "available", fake_available)
    c = client()
    a = picture(tmp_path)
    r = c.post("/api/pipeline/new-model", json={"name": "x", "views": {"front": a["id"]}, "generator": "local_single", "mode": "multi"})
    assert r.status_code == 400 and "does not do multi" in r.json()["detail"]
    r = c.post("/api/pipeline/new-model", json={"name": "x", "views": {"front": a["id"]}, "generator": "local_multi", "mode": "multi",
                                                "textures": "generator"})
    assert r.status_code == 400 and "no colours of its own" in r.json()["detail"]
    r = c.post("/api/pipeline/new-model", json={"name": "x", "views": {}, "generator": "local_single"})
    assert r.status_code == 400 and "front picture" in r.json()["detail"]
    assert store.projects() == []                                             # nothing was created


def test_new_model_refuses_an_agent_that_cannot_run(monkeypatch, tmp_path):
    monkeypatch.setattr(AG, "available", fake_available)
    monkeypatch.setattr(newmodel, "_available", lambda k: {"ok": True, "reason": ""})
    a = picture(tmp_path)
    r = client().post("/api/pipeline/new-model", json={"name": "x", "views": {"front": a["id"]}, "generator": "local_single",
                                                       "agent": "cli:claude"})
    assert r.status_code == 409 and "Choose another agent" in r.json()["detail"]
    assert store.projects() == []


def test_new_model_generate_approves_a_passing_reference_and_starts_geometry(monkeypatch, tmp_path):
    monkeypatch.setattr(AG, "available", fake_available)
    monkeypatch.setattr(newmodel, "_available", lambda k: {"ok": True, "reason": ""})
    chain = {}

    async def fake_chain(pid, stage, provider, settings, variants, agent_id):
        chain.update(pid=pid, stage=stage, provider=provider, settings=settings, variants=variants, agent=agent_id)
    monkeypatch.setattr(newmodel, "_after_reference", fake_chain)
    a = picture(tmp_path)
    r = client().post("/api/pipeline/new-model", json={"name": "Chest", "prompt": "wooden chest", "views": {"front": a["id"]},
                                                       "generator": "local_multi", "mode": "multi", "view_mp": 2.4, "variants": 2})
    assert r.status_code == 200, r.text
    out = r.json()
    pid = out["project"]["id"]
    assert out["started"] is True and out["stage"] == "hd_mesh"
    ref = store.current(pid, "reference")
    assert ref and ref["approved"]                                             # Generate = the user's approval of these pictures
    assert chain == {"pid": pid, "stage": "hd_mesh", "provider": "local_hd", "settings": {"views": "multi", "view_mp": 2.4},
                     "variants": 2, "agent": "auto"}
    st = store.project(pid)["state"]["new_model"]
    assert st["generator"] == "local_multi" and st["textures"] == "off"
    assert store.spec(pid)["texture"] == "pbr"                                 # the Textures step stays in the workflow


def test_new_model_stops_on_a_failing_reference(monkeypatch, tmp_path):
    monkeypatch.setattr(AG, "available", fake_available)
    monkeypatch.setattr(newmodel, "_available", lambda k: {"ok": True, "reason": ""})
    called = []

    async def fake_chain(*a):
        called.append(a)
    monkeypatch.setattr(newmodel, "_after_reference", fake_chain)
    small = tmp_path / "tiny.png"
    Image.new("RGB", (64, 64), (200, 10, 10)).save(small)                      # far below the reference resolution gate
    a = db.add_asset("upload", small, "image/png", {"name": "tiny.png"})
    out = client().post("/api/pipeline/new-model", json={"name": "Tiny", "views": {"front": a["id"]}, "generator": "local_single"}).json()
    assert out["started"] is False and out["stopped"]
    assert not called                                                          # no generation from a failing reference
    assert not (store.current(out["project"]["id"], "reference") or {}).get("approved")


def test_hd_mesh_passes_the_drawn_view_resolution(monkeypatch, tmp_path):
    from app import jobs
    from app.pipeline import providers
    made = {}

    def new_job(kind, params):
        made.update(kind=kind, params=params)
        return {"id": "j1", "kind": kind, "params": params, "status": "queued"}

    async def enqueue(j):
        return None
    monkeypatch.setattr(jobs, "new_job", new_job)
    monkeypatch.setattr(jobs, "enqueue", enqueue)
    p = store.create_project("Chest", category="prop", target="game")
    a = picture(tmp_path)
    ref = asyncio.run(runner.start(p["id"], "reference", settings={"asset_id": a["id"]}))
    runner.approve(ref["outputs"][0], "test")
    r = asyncio.run(runner.start(p["id"], "hd_mesh", provider="local_hd", settings={"views": "multi", "view_mp": 2.4}))
    assert r["state"] == S.RUNNING and made["params"]["views"] == "multi" and made["params"]["view_mp"] == 2.4
