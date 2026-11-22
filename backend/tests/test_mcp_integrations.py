"""MCP integration: God's Eye's own server list (other apps' files are never written), live tool discovery from a real stdio server,
images returned by a tool saved as files, server kinds, and the Code agent's studio tools."""
import json, sys
from pathlib import Path

import pytest

from app import codeagent, integrations, mcptools, studiotools

FAKE_SERVER = r'''
import json, sys, base64
PNG = base64.b64encode(bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                                     "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")).decode()
for line in sys.stdin:
    m = json.loads(line)
    if "id" not in m:
        continue
    if m["method"] == "initialize":
        r = {"protocolVersion": "2025-03-26", "capabilities": {"tools": {}}, "serverInfo": {"name": "fake-blender", "version": "1"}}
    elif m["method"] == "tools/list":
        r = {"tools": [{"name": "get_scene_info", "description": "Facts about the scene", "inputSchema": {"type": "object", "properties": {}}},
                       {"name": "look", "description": "See the scene", "inputSchema": {"type": "object", "properties": {}}}]}
    elif m["method"] == "tools/call" and m["params"]["name"] == "look":
        r = {"content": [{"type": "text", "text": "here"}, {"type": "image", "mimeType": "image/png", "data": PNG}]}
    else:
        r = {"content": [{"type": "text", "text": "2 objects"}]}
    print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": r}), flush=True)
'''


@pytest.fixture
def own(tmp_path, monkeypatch):
    f = tmp_path / "mcp.json"
    monkeypatch.setattr(mcptools, "OWN", f)
    monkeypatch.setattr(mcptools.Path, "home", staticmethod(lambda: tmp_path / "home"))   # no Claude / OpenCode files are read in the test
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    script = tmp_path / "fake_blender_mcp.py"
    script.write_text(FAKE_SERVER)
    return f, script


def test_own_servers_are_saved_with_a_backup_and_discovered(own):
    f, script = own
    mcptools.save_own("Blender test", {"command": sys.executable, "args": [str(script)]})
    mcptools.save_own("Unity editor", {"url": "http://127.0.0.1:8080/mcp"})
    found = {s["name"]: s for s in mcptools.discover()}
    assert found["Blender test"]["source"] == "God's Eye" and found["Blender test"]["transport"] == "stdio"
    assert mcptools.kind_of(found["Blender test"]) == "blender" and mcptools.kind_of(found["Unity editor"]) == "unity"
    assert [s["name"] for s in mcptools.find("unity")] == ["Unity editor"]
    mcptools.save_own("Unity editor", None)
    assert "Unity editor" not in mcptools.own_servers() and f.with_suffix(".json.bak").is_file()


def test_tools_are_listed_live_and_images_saved(own, tmp_path):
    f, script = own
    mcptools.save_own("Blender test", {"command": sys.executable, "args": [str(script)]})
    sid = next(s["id"] for s in mcptools.discover() if s["name"] == "Blender test")
    res = integrations.list_tools(sid)
    assert [t["name"] for t in res["tools"]] == ["get_scene_info", "look"] and not res.get("error")
    assert sid not in mcptools._servers                                   # it was not running before, so it is stopped again
    srv = mcptools.server(sid)
    try:
        txt = srv.call("look", {}, 30, images_to=tmp_path / "shots" / "view")
        assert (tmp_path / "shots" / "view.png").read_bytes()[:4] == b"\x89PNG" and "image saved" in txt
    finally:
        mcptools.stop(sid)
    listed = {s["id"]: s for s in integrations.servers()}
    assert listed[sid]["own"] and [t["name"] for t in listed[sid]["tool_list"]] == ["get_scene_info", "look"]


def test_a_broken_server_reports_its_error(own):
    mcptools.save_own("Broken", {"command": sys.executable, "args": ["-c", "import sys; sys.exit(3)"]})
    sid = next(s["id"] for s in mcptools.discover() if s["name"] == "Broken")
    res = integrations.list_tools(sid)
    assert res["tools"] is None and res["error"]


def test_studio_tools_for_the_code_agent(tmp_path):
    assert studiotools.wanted("make a game-ready helicopter", False) and studiotools.wanted("fix the bug", True)
    assert not studiotools.wanted("fix the failing test in utils.py", False)
    S = codeagent.setup(tmp_path, True, 1, False, None, [], True, True)
    names = {t["function"]["name"] for t in S["tools"]}
    assert studiotools.NAMES <= names and "studio_create_3d_model" in S["system"]
    S0 = codeagent.setup(tmp_path, True, 1, False, None, [], True, False)
    assert not studiotools.NAMES & {t["function"]["name"] for t in S0["tools"]}
    assert set(studiotools.NEEDS_APPROVAL) == {"studio_create_3d_model", "studio_unity_install"}


def test_studio_create_queues_a_prompt_job(tmp_path, monkeypatch):
    import asyncio
    from app import jobs
    queued = []

    async def fake_enqueue(j):
        queued.append(j)
    monkeypatch.setattr(jobs, "enqueue", fake_enqueue)
    out, summary = asyncio.run(studiotools.start(tmp_path, {"description": "an abandoned helicopter", "polygon_budget": "high", "unity": "hdrp", "open_in_blender": True}))
    j = queued[-1]
    assert j["kind"] == "prompt3d" and j["params"]["budget"] == "high" and j["params"]["deliver"] == {"unity": "hdrp", "blender": True}
    assert j["id"] in out and jobs.STAGE_BLENDER in j["stages"]
    bad, _ = asyncio.run(studiotools.start(tmp_path, {"description": "x", "image_path": "../secret.png"}))
    assert "Describe" in bad or "not a picture" in bad
