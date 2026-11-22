"""Local server: remote access stays closed unless turned on, then needs the token; local use is unchanged; structured log."""
import json

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def mem_settings(monkeypatch):
    from app import config as C
    store = dict(C.get_settings())
    store["core"] = {}
    monkeypatch.setattr(C, "get_settings", lambda: dict(store))
    monkeypatch.setattr(C, "save_settings", lambda patch: store.update(patch) or dict(store))
    return store


@pytest.fixture
def secrets(monkeypatch):
    from app.aimanager import secretstore
    vault = {}
    monkeypatch.setattr(secretstore, "save", lambda n, v: vault.__setitem__(n, v))
    monkeypatch.setattr(secretstore, "get", lambda n: vault.get(n))
    monkeypatch.setattr(secretstore, "has", lambda n: n in vault)
    monkeypatch.setattr(secretstore, "delete", lambda n: vault.pop(n, None) is not None)
    return vault


@pytest.fixture
def client(mem_settings, secrets):
    from app import main
    return main.app


def test_other_hosts_are_refused_while_remote_access_is_off(client):
    local = TestClient(client, base_url="http://127.0.0.1:8700")
    remote = TestClient(client, base_url="http://192.168.1.50:8700")
    assert local.get("/api/core/remote").status_code == 200
    assert remote.get("/api/core/agents").status_code == 403
    assert remote.get("/api/core/remote/login").status_code == 403          # not even the sign-in page while it is off


def test_remote_access_needs_the_token_and_is_managed_locally_only(client):
    local = TestClient(client, base_url="http://127.0.0.1:8700")
    tok = local.post("/api/core/remote", json={"enabled": True}).json()["token"]
    assert len(tok) > 30
    remote = TestClient(client, base_url="http://192.168.1.50:8700")
    assert remote.get("/api/core/agents").status_code == 403
    assert remote.get("/api/core/agents", headers={"Authorization": "Bearer wrong"}).status_code == 403
    assert remote.get("/api/core/agents", headers={"Authorization": f"Bearer {tok}"}).status_code == 200
    assert remote.get("/api/core/remote/login").status_code == 200
    r = remote.post("/api/core/remote/login", data={"token": tok}, follow_redirects=False)
    assert r.status_code == 303 and "ge_token" in r.headers.get("set-cookie", "")
    assert remote.get("/api/core/agents").status_code == 200                       # the cookie now signs it in
    assert remote.post("/api/core/remote", json={"enabled": False}).status_code == 403   # a remote client cannot change remote access
    h = {"Authorization": f"Bearer {tok}", "Origin": "http://evil.example"}
    assert remote.post("/api/core/tasks", json={"request": "x"}, headers=h).status_code == 403   # cross-site request refused
    local.post("/api/core/remote", json={"enabled": False})
    assert remote.get("/api/core/agents", headers={"Authorization": f"Bearer {tok}"}).status_code == 403


def test_skills_load_match_confine_and_respect_enabled(tmp_path, monkeypatch, mem_settings):
    import asyncio
    from app.core import skills
    monkeypatch.setattr(skills, "ROOT", tmp_path / "skills")
    d = tmp_path / "skills" / "unity-perf"
    (d / "refs").mkdir(parents=True)
    (d / "SKILL.md").write_text("---\nname: unity-perf\ndescription: Unity performance review of MonoBehaviour scripts (Update loops, GetComponent caching)\n---\n# Steps\n1. Cache components.\n", encoding="utf-8")
    (d / "refs" / "checklist.md").write_text("- no allocations in Update\n", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("do not read", encoding="utf-8")
    s = skills.all_skills()
    assert s[0]["id"] == "unity-perf" and s[0]["enabled"] and "refs/checklist.md" in s[0]["files"]
    assert [x["id"] for x in skills.relevant("Review the Update loops in my Unity scripts")] == ["unity-perf"]
    assert skills.relevant("bake a cake") == []
    assert "Cache components" in skills.read("unity-perf") and "allocations" in skills.read("unity-perf", "refs/checklist.md")
    with pytest.raises(FileNotFoundError):
        skills.read("unity-perf", "../../secret.txt")
    skills.set_enabled("unity-perf", False)
    with pytest.raises(PermissionError):
        skills.read("unity-perf")
    assert skills.relevant("Unity Update loops") == []
    with pytest.raises(ValueError):
        asyncio.run(skills.plan("not a repo", "x"))
    with pytest.raises(PermissionError):
        asyncio.run(skills.install("owner/repo", "x", confirm=False))     # never downloads without confirmation


def test_structured_log_lines(tmp_path):
    from app.core import store
    t = store.create_task("x", {})
    store.add_event(t["id"], "status", {"status": "running"})
    store.log_tool(t["id"], None, "coding", "read_file", {"path": "a"}, "read", "auto", True, "read a", 0.01, "text")
    lines = [json.loads(l) for l in (tmp_path / "core.jsonl").read_text(encoding="utf-8").splitlines()]
    assert lines[0]["kind"] == "event" and lines[0]["type"] == "status" and lines[1]["kind"] == "tool" and lines[1]["tool"] == "read_file"
