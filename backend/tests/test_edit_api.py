"""The 3D edit / undo / Unity endpoints check their input and queue a job (no Blender run here)."""
import json

import pytest
from fastapi.testclient import TestClient

from app import main


@pytest.fixture
def client(tmp_path, monkeypatch):
    models = tmp_path / "3d-models"
    d = models / "chest"
    d.mkdir(parents=True)
    (d / "model.glb").write_bytes(b"glTF")
    (d / "report.json").write_text(json.dumps({"verify": {"triangles": 1}, "retopo": {}}))
    monkeypatch.setattr(main.C, "MODELS3D", models)
    queued = []

    async def fake_enqueue(j):
        queued.append(j)
    monkeypatch.setattr(main.jobs, "enqueue", fake_enqueue)
    c = TestClient(main.app, base_url="http://127.0.0.1:8700")
    c.queued, c.dir = queued, d
    return c


def test_edit_needs_the_editable_scene(client):
    r = client.post("/api/3d/chest/edit", json={"rename": {"a": "b"}})
    assert r.status_code == 409 and "rebuild" in r.json()["detail"]


def test_edit_validates_and_queues(client):
    (client.dir / "model.blend").write_bytes(b"BLENDER")
    assert client.post("/api/3d/chest/edit", json={}).status_code == 400                                   # nothing to apply
    assert client.post("/api/3d/chest/edit", json={"transforms": {"lid": {"quaternion": [0, 0, 1]}}}).status_code == 400
    assert client.post("/api/3d/chest/edit", json={"height_m": 9000}).status_code == 400
    assert client.post("/api/3d/chest/edit", json={"root_pivot": "left"}).status_code == 400
    r = client.post("/api/3d/chest/edit", json={"rename": {"lid": "Lid"}, "transforms": {"lid": {"position": [0, 0.1, 0]}}, "height_m": 0.6})
    assert r.status_code == 200, r.text
    j = client.queued[-1]
    assert j["kind"] == "edit3d" and j["params"]["edits"] == {"rename": {"lid": "Lid"}, "transforms": {"lid": {"position": [0, 0.1, 0]}}, "height_m": 0.6}


def test_undo_needs_history(client):
    assert client.post("/api/3d/chest/undo").status_code == 409
    (client.dir / "history" / "20261119-120000").mkdir(parents=True)
    assert client.post("/api/3d/chest/undo").status_code == 200 and client.queued[-1]["params"]["undo"] is True


def test_unity_package_needs_the_unity_fbx(client):
    assert client.get("/api/3d/chest/unity/urp.unitypackage").status_code == 409
    assert client.get("/api/3d/chest/unity/builtin.unitypackage").status_code == 400
