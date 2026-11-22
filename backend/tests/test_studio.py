"""Milestone 8 hand-off: installing a model into a Unity project (backups, records, removal), refusing projects it cannot serve,
the hand-off options on 3D jobs, retry of failed tasks, the task log, and game-asset requests in chat."""
import json, sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import intent, jobs, main, studio
from test_unitypkg import fake_model


def unity_project(tmp_path, pipeline_pkg="com.unity.render-pipelines.universal", name="Game"):
    p = tmp_path / name
    (p / "Assets").mkdir(parents=True)
    (p / "ProjectSettings").mkdir()
    (p / "Packages").mkdir()
    deps = {"com.unity.modules.physics": "1.0.0"}
    if pipeline_pkg:
        deps[pipeline_pkg] = "17.6.0"
    (p / "Packages" / "manifest.json").write_text(json.dumps({"dependencies": deps}))
    return p


@pytest.fixture
def lib(tmp_path, monkeypatch):
    models = tmp_path / "3d-models"
    models.mkdir()
    d = fake_model(models, "test_chest")
    (d / "model.glb").write_bytes(b"glTF")
    monkeypatch.setattr(studio.C, "MODELS3D", models)
    monkeypatch.setattr(studio.C, "EXPORTS", tmp_path / "exports")
    monkeypatch.setattr(studio, "INSTALLS", tmp_path / "exports" / "unity-installs")
    monkeypatch.setattr(studio, "unity_projects", lambda: [])
    return d


def test_install_writes_assets_backs_up_and_removes_cleanly(lib, tmp_path):
    proj = unity_project(tmp_path)
    mine = proj / "Assets" / "GodsEye" / "test_chest" / "Textures" / "test_chest_BaseColor.png"
    mine.parent.mkdir(parents=True)
    mine.write_bytes(b"the user's own edited texture")
    plan = studio.plan_install("test_chest", str(proj))
    assert plan["pipeline"] == "urp" and "Assets/GodsEye/test_chest/test_chest.fbx" in plan["files"]
    assert plan["replace"] == ["Assets/GodsEye/test_chest/Textures/test_chest_BaseColor.png"] and not plan["open_in_unity"]

    import asyncio
    res = asyncio.run(studio.install_unity("test_chest", str(proj)))
    assert res["files_ok"] and res["backups"] == 1 and res["written"] > 10
    assert res["compile"]["ok"] is None                                # no .csproj in a fresh project: reported as not compiled, not as passed
    assert res["unity"]["checked"] is False and "not open" in res["unity"]["note"]
    for f in plan["files"]:
        assert (proj / f).is_file() and (proj / (f + ".meta")).is_file()
    assert (proj / "Assets/GodsEye/Editor/GodsEyeModelPostprocessor.cs").is_file()
    assert json.loads((lib / "report.json").read_text())["unity_installs"][str(proj)]["files_ok"]

    out = studio.uninstall_unity("test_chest", str(proj))
    assert out["restored"] == 1 and out["removed"] > 10
    assert mine.read_bytes() == b"the user's own edited texture"      # the replaced file is back
    assert not (proj / "Assets/GodsEye/test_chest/test_chest.fbx").exists()
    assert not (proj / "Assets/GodsEye/Editor").exists()               # folders the install made are gone again
    assert str(proj) not in (json.loads((lib / "report.json").read_text()).get("unity_installs") or {})


def test_install_refuses_builtin_pipeline_and_non_projects(lib, tmp_path):
    with pytest.raises(ValueError, match="built-in render pipeline"):
        studio.plan_install("test_chest", str(unity_project(tmp_path, None, "Builtin")))
    with pytest.raises(ValueError, match="not a Unity project"):
        studio.plan_install("test_chest", str(tmp_path))
    with pytest.raises(ValueError, match="does not use HDRP"):
        studio.plan_install("test_chest", str(unity_project(tmp_path, name="Urp2")), "hdrp")


def test_install_reports_guid_conflicts(lib, tmp_path):
    proj = unity_project(tmp_path)
    fbx = proj / "Assets/GodsEye/test_chest/test_chest.fbx"
    fbx.parent.mkdir(parents=True)
    fbx.write_bytes(b"other")
    (proj / "Assets/GodsEye/test_chest/test_chest.fbx.meta").write_text("fileFormatVersion: 2\nguid: 0123456789abcdef0123456789abcdef\n")
    assert studio.plan_install("test_chest", str(proj))["guid_conflicts"] == ["Assets/GodsEye/test_chest/test_chest.fbx"]


def test_game_asset_requests_become_3d_with_handoff():
    assert intent.classify("Create a game-ready abandoned helicopter")["intent"] == "model3d"
    assert intent.classify("make a low poly barrel for unity")["intent"] == "model3d"
    assert intent.classify("write a game-ready player controller script")["intent"] == "chat"
    assert intent.classify("what is a game-ready asset?")["intent"] == "chat"
    assert intent.deliver_from_text("Create a game-ready abandoned helicopter") == {"unity": "auto", "blender": True}
    assert intent.deliver_from_text("a crate for HDRP")["unity"] == "hdrp"
    assert intent.deliver_from_text("a 3d model of a lamp") == {}


@pytest.fixture
def client(tmp_path, monkeypatch):
    queued = []

    async def fake_enqueue(j):
        queued.append(j)
    monkeypatch.setattr(main.jobs, "enqueue", fake_enqueue)
    monkeypatch.setattr(jobs, "LOG_DIR", tmp_path / "logs")
    c = TestClient(main.app, base_url="http://127.0.0.1:8700")
    c.queued = queued
    return c


def test_handoff_options_are_validated_and_add_stages(client, tmp_path):
    assert client.post("/api/jobs/prompt3d", json={"prompt": "a crate", "deliver": {"unity": "unreal"}}).status_code == 400
    assert client.post("/api/jobs/prompt3d", json={"prompt": "a crate", "deliver": {"project": str(tmp_path)}}).status_code == 400
    assert client.post("/api/jobs/prompt3d", json={"prompt": "a crate", "deliver": {"unity": "urp", "project": str(tmp_path)}}).status_code == 400
    r = client.post("/api/jobs/prompt3d", json={"prompt": "a crate", "deliver": {"unity": "auto", "blender": True, "junk": 1}})
    assert r.status_code == 200, r.text
    j = client.queued[-1]
    assert j["params"]["deliver"] == {"unity": "auto", "blender": True}
    assert j["stages"][-2:] == [jobs.STAGE_UNITY, jobs.STAGE_BLENDER]
    plain = client.post("/api/jobs/prompt3d", json={"prompt": "a crate"}).json()
    assert jobs.STAGE_UNITY not in plain["stages"]


def test_retry_runs_the_same_request_again(client):
    j = jobs.new_job("prompt3d", {"prompt": "a crate", "budget": "low", "deliver": {"unity": "urp"}})
    j.update(status="error", error="Davency crashed")
    j["params"].update(asset_id="x", _analysis={"a": 1}, design={"prompt": "p"})   # written by the pipeline while it ran
    r = client.post(f"/api/jobs/{j['id']}/retry")
    assert r.status_code == 200, r.text
    new = client.queued[-1]
    assert new["id"] != j["id"] and new["params"] == {"prompt": "a crate", "budget": "low", "deliver": {"unity": "urp"}, "retry_of": j["id"]}
    done = jobs.new_job("image", {"prompt": "x"})
    done["status"] = "done"
    assert client.post(f"/api/jobs/{done['id']}/retry").status_code == 409
    assert client.post("/api/jobs/nope/retry").status_code == 404


def test_task_log_is_kept_on_disk(client):
    import asyncio
    j = jobs.new_job("image", {"prompt": "x"})
    asyncio.run(jobs.emit(j, status="running", stage=1, message="Generating"))
    asyncio.run(jobs.emit(j, progress=0.5))                     # same message: no new line
    asyncio.run(jobs.finish(j, "error", error="out of memory"))
    log = jobs.read_log(j["id"])
    # 19 Nov 2026: the log opens with what was asked and ends with an explicit "Job failed" line
    assert [l["message"] for l in log][1:] == ["Generating", "Job failed: out of memory"] and log[1]["stage"] == j["stages"][1]
    assert log[0]["message"].startswith("Job created: image")
    d = client.get(f"/api/tasks/{j['id']}").json()
    assert d["can_retry"] and d["log"][-1]["message"] == "Job failed: out of memory" and d["phase"] == "Failed"


def test_models_used_are_read_from_the_result():
    res = {"model": {"analysis": {"model": "qwen3.8:27b"}, "design": {"by": "qwen3.8:27b"}, "similarity": {"model": "qwen3.6:27b"},
                     "media": [{"engine": "t2i_h3"}], "name": "crate"}}
    assert main._models_used(res) == ["qwen3.8:27b", "qwen3.6:27b", "t2i_h3"]


def test_unity_bridge_counts_only_when_its_port_listens(tmp_path, monkeypatch):
    import socket
    monkeypatch.setattr(studio.Path, "home", staticmethod(lambda: tmp_path))
    d = tmp_path / ".unity-mcp"
    d.mkdir()
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0)); srv.listen(1)
    port = srv.getsockname()[1]
    try:
        (d / "unity-mcp-status-aaa.json").write_text(json.dumps({"unity_port": port, "project_path": str(tmp_path / "Game" / "Assets"), "project_name": "Game"}))
        (d / "unity-mcp-status-bbb.json").write_text(json.dumps({"unity_port": 1, "project_path": "C:/Old/Assets", "project_name": "Old"}))   # stale: nothing listens
        b = studio.unity_bridges()
        assert [x["name"] for x in b] == ["Game"] and Path(b[0]["project"]) == tmp_path / "Game"
    finally:
        srv.close()


def test_reinstall_and_two_models_remove_cleanly(lib, tmp_path):
    import asyncio, shutil
    proj = unity_project(tmp_path, name="Game2")
    asyncio.run(studio.install_unity("test_chest", str(proj)))
    (lib / "model_unity.fbx").write_bytes(b"Kaydara FBX Binary  \x00changed")      # the model was edited, then installed again
    res = asyncio.run(studio.install_unity("test_chest", str(proj)))
    assert res["backups"] == 0                                                   # God's Eye's own earlier file is not "the user's" file
    other = shutil.copytree(lib, lib.parent / "barrel")
    (other / "report.json").write_text((lib / "report.json").read_text())
    asyncio.run(studio.install_unity("barrel", str(proj)))
    out = studio.uninstall_unity("test_chest", str(proj))
    assert out["restored"] == 0 and not (proj / "Assets/GodsEye/test_chest").exists()
    script = proj / "Assets/GodsEye/Editor/GodsEyeModelPostprocessor.cs"
    assert script.is_file()                                                      # the barrel still needs the shared import script
    studio.uninstall_unity("barrel", str(proj))
    assert not script.exists() and not (proj / "Assets/GodsEye").exists()       # the last removal takes the shared files too
