"""3D Asset Pipeline, Batch 2: store, state machine, gates, invalidation, providers without fallback, resume after a restart,
stage context, spec reuse. No GPU needed; the Blender inspection tests are skipped when Blender is missing."""
import asyncio
import json
import os
import stat
import struct
import time
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from app import db, jobs, services
from app.pipeline import context, providers, runner, stages, states as S, store, validators
from app.projectmemory import memory, projectdb
from app.services import find_blender


# ------------------------------------------------------------------ helpers
blender = pytest.mark.skipif(not find_blender(), reason="3D Engine (Blender) not installed")
@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    runner.AUTO_SUMMARY = False                                        # no Demon call after a run

    async def offline(deep=False):
        return {"state": "stopped"}
    monkeypatch.setattr(services, "comfy_status", offline)           # subject masks fall back to the background colour
    yield
    runner.AUTO_SUMMARY = True


def picture(tmp_path, name="ref.png", size=(600, 600), boxes=((150, 100, 450, 520),)):
    im = Image.new("RGB", size, (59, 59, 59))
    d = ImageDraw.Draw(im)
    for b in boxes:
        d.rectangle(b, fill=(140, 110, 80))
    p = tmp_path / name
    im.save(p)
    return db.add_asset("upload", p, "image/png", {"name": name})


def write_glb(path: Path, verts, tris):
    pos = struct.pack(f"<{len(verts) * 3}f", *[c for v in verts for c in v])
    idx = struct.pack(f"<{len(tris) * 3}I", *[i for t in tris for i in t])
    binary = pos + idx
    gltf = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}], "buffers": [{"byteLength": len(binary)}],
            "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": len(pos), "target": 34962},
                            {"buffer": 0, "byteOffset": len(pos), "byteLength": len(idx), "target": 34963}],
            "accessors": [{"bufferView": 0, "componentType": 5126, "count": len(verts), "type": "VEC3",
                           "min": [min(v[i] for v in verts) for i in range(3)], "max": [max(v[i] for v in verts) for i in range(3)]},
                          {"bufferView": 1, "componentType": 5125, "count": len(tris) * 3, "type": "SCALAR"}]}
    js = json.dumps(gltf).encode()
    js += b" " * (-len(js) % 4)
    binary += b"\0" * (-len(binary) % 4)
    body = struct.pack("<I4s", len(js), b"JSON") + js + struct.pack("<I4s", len(binary), b"BIN\0") + binary
    path.write_bytes(struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body)
    return path


CUBE_QUADS = [((0, 0, 0), (0, 0, 1), (0, 1, 1), (0, 1, 0)), ((1, 0, 0), (1, 1, 0), (1, 1, 1), (1, 0, 1)),
              ((0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1)), ((0, 1, 0), (0, 1, 1), (1, 1, 1), (1, 1, 0)),
              ((0, 0, 0), (0, 1, 0), (1, 1, 0), (1, 0, 0)), ((0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1))]


def cube(lo=0.0, hi=1.0, inward=False, verts=None, tris=None, n=6):
    """A closed cube, each side split into n x n quads (two triangles each), wound outward (or inward)."""
    verts, tris = (verts if verts is not None else []), (tris if tris is not None else [])
    index = {}

    def vid(p):
        q = tuple(round(lo + (hi - lo) * c, 9) for c in p)
        if q not in index:
            index[q] = len(verts)
            verts.append(q)
        return index[q]
    for p0, p1, p2, p3 in CUBE_QUADS:
        def at(u, w):
            return tuple(p0[i] + (p1[i] - p0[i]) * u + (p3[i] - p0[i]) * w for i in range(3))
        for i in range(n):
            for k in range(n):
                a, b, c, d = (vid(at(i / n, k / n)), vid(at((i + 1) / n, k / n)), vid(at((i + 1) / n, (k + 1) / n)), vid(at(i / n, (k + 1) / n)))
                tris += [(a, c, b), (a, d, c)] if inward else [(a, b, c), (a, c, d)]
    return verts, tris


def project_with_approved_reference(tmp_path):
    p = store.create_project("Test rock", category="prop", target="game")
    a = picture(tmp_path)
    r = asyncio.run(runner.start(p["id"], "reference", settings={"asset_id": a["id"]}))
    assert r["state"] == S.WAITING, r
    runner.approve(r["outputs"][0])
    return p, store.version(r["outputs"][0])


# ------------------------------------------------------------------ state machine and workflow
def test_state_machine_allows_only_the_documented_path():
    path = [S.PENDING, S.RUNNING, S.VALIDATING, S.PASSED, S.WAITING, S.APPROVED]
    for a, b in zip(path, path[1:]):
        S.check(a, b)
    for a, b in [(S.PENDING, S.APPROVED), (S.RUNNING, S.WAITING), (S.RUNNING, S.PASSED), (S.FAILED, S.RUNNING), (S.APPROVED, S.RUNNING),
                 (S.RETRY, S.RUNNING), (S.BLOCKED, S.RUNNING)]:
        with pytest.raises(S.TransitionError):
            S.check(a, b)


def test_workflow_follows_the_target_and_real_providers():
    printing = [w["stage"] for w in stages.workflow({"target": "print"})]
    # no texture, UV or rig for a print; optimise (redesign Batch 3) is optional, like repair: a 700k-triangle mesh is heavy to slice
    assert printing == ["reference", "hd_mesh", "inspect", "repair", "optimise", "export"]
    game = stages.workflow({"target": "game", "topology": "quad"})
    keys = [w["stage"] for w in game]
    assert "hd_mesh" in keys and "prod_mesh" not in keys                               # no local Smart Mesh provider yet
    assert next(w for w in game if w["stage"] == "retopo")["required"]
    char = [w["stage"] for w in stages.workflow({"target": "animation", "category": "character", "segmentation": True})]
    assert char[-3:] == ["rig", "animation", "export"] and "segment" in char


# ------------------------------------------------------------------ reference stage
def test_reference_is_stored_read_only_validated_and_waits_for_approval(tmp_path):
    p = store.create_project("Chair", category="furniture")
    a = picture(tmp_path)
    r = asyncio.run(runner.start(p["id"], "reference", settings={"asset_id": a["id"]}))
    assert r["state"] == S.WAITING and [h["state"] for h in json.loads(json.dumps(r["history"]))] == \
        [S.PENDING, S.RUNNING, S.VALIDATING, S.PASSED, S.WAITING]
    v = store.version(r["outputs"][0])
    assert {f["role"] for f in v["files"]} == {"original", "picture"} and store.intact(v)
    for f in v["files"]:
        assert not os.stat(projectdb.project_dir(p["id"]) / f["path"]).st_mode & stat.S_IWRITE     # nothing can write to it again
    assert store.passed(v["id"]) and store.current(p["id"], "reference") is None                  # validated, not yet approved
    res = runner.approve(v["id"], "looks right")
    assert store.run(r["id"])["state"] == S.APPROVED and store.current(p["id"], "reference")["id"] == v["id"]
    assert res["made_stale"] == []


def test_two_subjects_are_cut_to_one_and_the_original_is_kept(tmp_path):
    p = store.create_project("Rock sheet")
    a = picture(tmp_path, "two.png", (735, 449), ((42, 20, 325, 430), (457, 30, 697, 420)))
    r = asyncio.run(runner.start(p["id"], "reference", settings={"asset_id": a["id"]}))
    v = store.version(r["outputs"][0])
    with Image.open(store.file_path(v, "picture")) as im:
        assert im.size[0] == im.size[1]                                  # the square crop of one rock
    with Image.open(store.file_path(v, "original")) as im:
        assert im.size == (735, 449)
    assert v["settings"]["subjects"]["front"]["count"] == 2 and r["state"] == S.WAITING


def test_a_failed_check_needs_a_retry_and_cannot_be_approved(tmp_path):
    p = store.create_project("Tiny")
    a = picture(tmp_path, "tiny.png", (200, 200), ((50, 40, 150, 170),))
    r = asyncio.run(runner.start(p["id"], "reference", settings={"asset_id": a["id"]}))
    assert r["state"] == S.RETRY and "shortest side" in r["error"]
    v = store.version(r["outputs"][0])
    assert v["status"] == "failed_validation" and store.intact(v)       # kept as a failed version, never deleted
    with pytest.raises(ValueError):
        runner.approve(v["id"])
    r2 = asyncio.run(runner.retry(r["id"]))
    assert r2["retry_of"] == r["id"] and r2["attempt"] == 2


# ------------------------------------------------------------------ gates and providers
def test_stage_is_blocked_until_its_input_is_approved(tmp_path):
    p = store.create_project("Lamp")
    r = asyncio.run(runner.start(p["id"], "hd_mesh"))
    assert r["state"] == S.BLOCKED and "no approved reference yet" in r["history"][-1]["note"]


def test_a_stage_whose_provider_cannot_run_blocks_and_never_switches_provider(tmp_path, monkeypatch):
    # every stage has a provider since Batch 9; the rule holds for one that cannot run here (Smart Mesh: Tripo only, off)
    from app.pipeline import tripo
    monkeypatch.setattr(tripo, "status", lambda: {"available": False, "reason": "the Tripo provider is switched off (it is off by default)"})
    p = store.create_project("Sword")
    r = asyncio.run(runner.start(p["id"], "prod_mesh", override=True))
    note = r["history"][-1]["note"]
    assert r["state"] == S.BLOCKED and "cannot run" in note and "no other provider is used" in note
    assert r["provider"] == "tripo_smart"
    with pytest.raises(KeyError):
        providers.get("texture", "local_hd")


# ------------------------------------------------------------------ job-based stage and restart
def fake_job_system(monkeypatch, made):
    def new_job(kind, params):
        j = {"id": db.uid(), "kind": kind, "status": "queued", "params": params, "result": None, "error": None, "created": time.time(),
             "finished": None}
        db.save_job(j)
        made.append(j)
        return j

    async def enqueue(j):
        return None
    monkeypatch.setattr(jobs, "new_job", new_job)
    monkeypatch.setattr(jobs, "enqueue", enqueue)
    monkeypatch.setattr(providers.LocalHDMesh, "available", lambda self: {"ok": True, "reason": ""})


CANNED = {"ok": True, "game_triangles": 12, "nonfinite_vertices": 0, "dimensions_m": [1, 1, 1], "boundary_edges": 0, "non_manifold_edges": 0,
          "inconsistent_winding_edges": 0, "degenerate_faces": 0, "components": 1, "components_closed": 1, "signed_volume_m3": 1.0,
          "walls": {"thin_share": 0.0, "wall_mm_p10_p50_p90": [1000, 1000, 1000], "hollow_skin": False}}


def test_hd_mesh_job_is_collected_after_a_restart(tmp_path, monkeypatch):
    made = []
    fake_job_system(monkeypatch, made)

    async def canned(path):
        assert Path(path).is_file()
        return dict(CANNED)
    monkeypatch.setattr(validators, "inspect", canned)
    p, ref = project_with_approved_reference(tmp_path)
    r = asyncio.run(runner.start(p["id"], "hd_mesh", settings={"views": "auto"}))
    assert r["state"] == S.RUNNING and r["job_id"] == made[0]["id"]
    assert made[0]["params"]["raw_only"] is True and made[0]["params"]["isolate"] == "off"   # the generator's mesh, unchanged

    projectdb._local.c[1].close()
    projectdb._local.c = None                                           # what a restart does to the connection
    model = tmp_path / "lib" / "test_rock_hd"
    src = write_glb((model / "source").mkdir(parents=True) or model / "source" / "comfyui_original.glb", *cube())
    Image.new("RGB", (64, 64)).save(model / "preview.png")
    job = {**made[0], "status": "done", "finished": time.time(), "result": {"model": {"name": "test_rock_hd", "dir": str(model)}}}
    db.save_job(job)

    settled = asyncio.run(runner.recover())
    assert [x["state"] for x in settled] == [S.WAITING]
    v = store.version(store.run(r["id"])["outputs"][0])
    assert v["kind"] == "hd_mesh" and v["inputs"] == [ref["id"]] and store.intact(v)
    assert v["files"][0]["sha256"] == __import__("app.projectmemory.refimages", fromlist=["x"]).sha256_file(src)
    runner.approve(v["id"])
    assert store.current(p["id"], "geometry")["id"] == v["id"]


def test_failed_job_needs_retry_and_retry_continues_from_the_job(tmp_path, monkeypatch):
    made = []
    fake_job_system(monkeypatch, made)
    p, _ = project_with_approved_reference(tmp_path)
    r = asyncio.run(runner.start(p["id"], "hd_mesh"))
    db.save_job({**made[0], "status": "error", "error": "Interrupted: God's Eye restarted", "finished": time.time()})
    asyncio.run(runner.recover())
    r = store.run(r["id"])
    assert r["state"] == S.RETRY and "Interrupted" in r["error"]
    retried = []

    def fake_retry(jid):
        retried.append(jid)
        j = {**made[0], "id": db.uid(), "status": "queued"}
        db.save_job(j)
        return j
    monkeypatch.setattr(jobs, "retry", fake_retry)
    r2 = asyncio.run(runner.retry(r["id"]))
    assert retried == [made[0]["id"]] and r2["state"] == S.RUNNING and r2["attempt"] == 2


def test_inspection_reports_on_the_mesh_and_ends_at_passed(tmp_path, monkeypatch):
    made = []
    fake_job_system(monkeypatch, made)

    async def canned(path):
        return dict(CANNED)
    monkeypatch.setattr(validators, "inspect", canned)
    monkeypatch.setattr(providers.BlenderInspect, "available", lambda self: {"ok": True, "reason": ""})
    p, _ = project_with_approved_reference(tmp_path)
    r = asyncio.run(runner.start(p["id"], "inspect"))
    assert r["state"] == S.BLOCKED and "no geometry yet" in r["history"][-1]["note"]
    hd = store.add_version(p["id"], "hd_mesh", "hd_mesh", [{"src": str(write_glb(tmp_path / "c.glb", *cube())), "role": "mesh"}])
    r = asyncio.run(runner.start(p["id"], "inspect"))
    assert r["state"] == S.PASSED and r["finished"] and r["outputs"] == []
    assert store.validations(hd["id"])[-1]["passed"] and not store.version(hd["id"])["approved"]   # a report, not an approval


def test_a_run_cut_off_inside_the_backend_becomes_retry_required(tmp_path):
    p = store.create_project("Cut")
    r = store.create_run(p["id"], "inspect", provider="blender_inspect")
    store.transition(r["id"], S.RUNNING, "working")
    asyncio.run(runner.recover())
    r = store.run(r["id"])
    assert r["state"] == S.RETRY and "restarted" in r["error"]


# ------------------------------------------------------------------ invalidation
def _approved(pid, stage, kind, src, inputs=(), parent=None):
    v = store.add_version(pid, stage, kind, [{"src": str(src), "role": "mesh" if kind != "reference" else "picture"}], inputs=list(inputs),
                          parent_id=parent)
    store.add_validation(pid, version_id=v["id"], run_id=None, kind="deterministic",
                         checks=[validators.chk("measured", 1, "1", True)])
    store.approve(v["id"])
    return store.version(v["id"])


def test_new_geometry_makes_uvs_and_textures_stale_but_keeps_them(tmp_path):
    p = store.create_project("Crate")
    f = tmp_path / "f.bin"
    f.write_bytes(b"x" * 64)
    ref = _approved(p["id"], "reference", "reference", f)
    hd = _approved(p["id"], "hd_mesh", "hd_mesh", f, [ref["id"]])
    uv = _approved(p["id"], "uv", "uv", f, [hd["id"]])
    tex = _approved(p["id"], "texture", "texture_set", f, [hd["id"], uv["id"]])
    assert store.resolve_inputs(p["id"], "texture")[1] == []                  # everything current: textures could run
    rep = _approved(p["id"], "repair", "repaired_mesh", f, [hd["id"]], parent=hd["id"])
    uv2, tex2 = store.version(uv["id"]), store.version(tex["id"])
    assert "the current geometry is now repaired_mesh v1" in uv2["stale"]
    assert "repaired_mesh v1" in tex2["stale"] or "stale" in tex2["stale"]   # made for the old geometry (and the stale UVs)
    assert uv2["approved"] and store.intact(uv2) and store.intact(tex2)       # kept: never deleted, files unchanged
    assert not store.version(hd["id"])["stale"]                               # the older geometry is history, not stale
    probs = store.resolve_inputs(p["id"], "texture")[1]
    assert any("stale" in x for x in probs)
    with pytest.raises(ValueError):
        store.approve(uv["id"])                                               # a stale version cannot be approved again
    assert store.current(p["id"], "geometry")["id"] == rep["id"]


# ------------------------------------------------------------------ context and spec
def test_stage_context_holds_only_the_stage_and_its_inputs(tmp_path):
    p, ref = project_with_approved_reference(tmp_path)
    memory.add_instruction(p["id"], "Keep the base flat")
    pkg = context.compile_stage(p["id"], "hd_mesh")
    assert [i["id"] for i in pkg["inputs"]] == [ref["id"]] and pkg["inputs"][0]["validation"]["passed"]
    assert pkg["attachments"] == [str(store.file_path(ref, "picture"))]          # the picture goes as an image input
    assert "Keep the base flat" in pkg["constraints"] and "chat history" in pkg["excluded"]
    assert "messages" not in pkg and pkg["tokens"] > 0 and pkg["blocked_by"] == []
    assert pkg["previous_stage"]["stage"] == "reference"


def test_spec_is_written_once_and_then_read_from_the_database(tmp_path, monkeypatch):
    calls = []

    async def fake_ask(pid, stage, task, inputs=None, num_ctx=8192):
        calls.append(stage)
        return {"model": "qwen-test", "answer": {"summary": "a stone pillar"}, "tokens": 120, "pictures": 1}
    monkeypatch.setattr(context, "ask", fake_ask)
    p = store.create_project("Pillar")
    first = asyncio.run(context.make_spec(p["id"]))
    second = asyncio.run(context.make_spec(p["id"]))
    assert not first["reused"] and second["reused"] and len(calls) == 1
    assert store.spec(p["id"])["spec"]["summary"] == "a stone pillar" and store.spec(p["id"])["spec_model"] == "qwen-test"
    asyncio.run(context.make_spec(p["id"], force=True))
    assert len(calls) == 2


# ------------------------------------------------------------------ Batch 3: subject picker, multi-view, variants, Tripo
def test_the_user_can_pick_which_subject_to_build(tmp_path):
    p = store.create_project("Pick")
    a = picture(tmp_path, "two.png", (735, 449), ((42, 20, 325, 430), (457, 30, 697, 420)))
    r = asyncio.run(runner.start(p["id"], "reference", settings={"asset_id": a["id"], "subject": 2}))
    v = store.version(r["outputs"][0])
    assert r["state"] == S.WAITING and v["settings"]["chosen"]["front"] == 2
    with Image.open(store.file_path(v, "picture")) as im:            # the right (smaller) rock: 240 x 390 px in a square crop
        assert abs(im.size[0] - (390 + 2 * int(0.08 * 390))) <= 4
    bad = asyncio.run(runner.start(p["id"], "reference", settings={"asset_id": a["id"], "subject": 3}))
    assert bad["state"] == S.RETRY and "subject 3 does not exist" in bad["error"]


def test_multi_view_set_reports_consistency_and_what_the_model_receives(tmp_path):
    p = store.create_project("Robot", input_mode="multi_image")
    views = {"front": picture(tmp_path, "f.png")["id"],
             "left": picture(tmp_path, "l.png", boxes=((200, 250, 400, 520),))["id"],        # much shorter: a scale mismatch
             "back": picture(tmp_path, "b.png")["id"], "top": picture(tmp_path, "t.png")["id"]}
    r = asyncio.run(runner.start(p["id"], "reference", settings={"views": views}))
    v = store.version(r["outputs"][0])
    roles = {f["role"] for f in v["files"]}
    assert {"original", "picture", "original_left", "view_left", "view_back", "view_top"} <= roles
    checks = {c["name"]: c for c in store.validations(v["id"])[-1]["checks"]}
    scale = checks["left: subject height vs front"]
    assert not scale["passed"] and not scale["gate"]                           # a warning before generation, not a block
    assert checks["back: subject height vs front"]["passed"]
    recv = checks["views a multi-view model receives"]
    assert recv["value"] == ["front", "left", "back"] and "top stored only" in recv["note"]
    assert r["state"] == S.WAITING


def test_hd_mesh_sends_the_approved_side_views(tmp_path, monkeypatch):
    made = []
    fake_job_system(monkeypatch, made)
    p = store.create_project("Robot", input_mode="multi_image")
    views = {"front": picture(tmp_path, "f.png")["id"], "left": picture(tmp_path, "l.png")["id"], "top": picture(tmp_path, "t.png")["id"]}
    r = asyncio.run(runner.start(p["id"], "reference", settings={"views": views}))
    runner.approve(r["outputs"][0])
    asyncio.run(runner.start(p["id"], "hd_mesh"))
    prm = made[0]["params"]
    assert prm["views"] == "multi" and set(prm["view_assets"]) == {"left"}      # top is stored, never sent


def test_variants_start_independent_runs_through_the_api(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.pipeline import api
    made = []
    fake_job_system(monkeypatch, made)
    p, _ = project_with_approved_reference(tmp_path)
    app = FastAPI()
    app.include_router(api.router)
    c = TestClient(app)
    res = c.post(f"/api/pipeline/projects/{p['id']}/stages/hd_mesh/run", json={"variants": 2}).json()
    assert [r["state"] for r in res["runs"]] == [S.RUNNING, S.RUNNING] and len({r["job_id"] for r in res["runs"]}) == 2
    assert [m["params"]["pipeline_run"] for m in made] == [r["id"] for r in res["runs"]]
    assert c.post(f"/api/pipeline/projects/{p['id']}/stages/reference/run", json={"variants": 2}).status_code == 400
    detail = c.get(f"/api/pipeline/projects/{p['id']}").json()
    hd = next(s for s in detail["stages"] if s["stage"] == "hd_mesh")
    assert hd["latest_run"]["state"] == S.RUNNING and len(hd["runs"]) == 2


@pytest.fixture
def tripo_env(tmp_path, monkeypatch):
    """Settings, secrets, job logs and the Tripo API all faked: nothing touches the real settings, secrets or Tripo."""
    from app import config as C, store as appstore
    from app.aimanager import secretstore
    from app.pipeline import tripo
    import httpx
    cfg = {**C._defaults}
    monkeypatch.setattr(C, "get_settings", lambda: {**cfg})
    monkeypatch.setattr(C, "save_settings", lambda patch: cfg.update({k: v for k, v in patch.items() if k in C._defaults}) or {**cfg})
    monkeypatch.setattr(secretstore, "DIR", tmp_path / "secrets")
    monkeypatch.setattr(jobs, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(appstore, "check_space", lambda *a, **k: None)
    monkeypatch.setattr(services, "gpu_info", lambda: {})
    monkeypatch.setattr(tripo, "POLL_S", 0)
    monkeypatch.setattr(C, "CACHE_DIR", tmp_path / "cache")
    calls = []
    glb = write_glb(tmp_path / "remote.glb", *cube()).read_bytes()
    polls = {"n": 0}

    def handler(req: httpx.Request):
        calls.append((req.method, req.url.path, req.headers.get("authorization")))
        if req.url.path == "/v3/files":
            return httpx.Response(200, json={"code": 0, "data": {"file_token": "file_1"}})
        if req.url.path == "/v3/generation/image-to-model":
            calls.append(("body", json.loads(req.content)))
            return httpx.Response(200, json={"code": 0, "data": {"task_id": "t1"}})
        if req.url.path == "/v3/tasks/t1":
            polls["n"] += 1
            if polls["n"] == 1:
                return httpx.Response(200, json={"code": 0, "data": {"task_id": "t1", "status": "running", "progress": 40}})
            return httpx.Response(200, json={"code": 0, "data": {"task_id": "t1", "status": "success", "progress": 100, "credits_consumed": 110.0,
                                                                 "output": {"model_url": "https://cdn.example/out/model.glb",
                                                                            "rendered_image_url": "https://cdn.example/out/preview.png"}}})
        if req.url.path == "/out/model.glb":
            return httpx.Response(200, content=glb)
        if req.url.path == "/out/preview.png":
            return httpx.Response(200, content=b"\x89PNG fake")
        return httpx.Response(404, json={"code": 4001})
    monkeypatch.setattr(tripo, "TRANSPORT", httpx.MockTransport(handler))

    async def run_now(j):                       # no queue worker in tests: run the job where it is queued
        await tripo.run_job(j)
    monkeypatch.setattr(jobs, "enqueue", run_now)

    async def canned(path):
        return dict(CANNED)
    monkeypatch.setattr(validators, "inspect", canned)
    return {"tripo": tripo, "calls": calls, "cfg": cfg}


def test_tripo_is_off_by_default_and_refused_in_local_only_mode(tripo_env):
    tr = tripo_env["tripo"]
    s = tr.status()
    assert not s["enabled"] and not s["has_key"] and not s["available"] and "off by default" in s["reason"]
    tr.configure(enabled=True, key="sk-test-123")
    assert tr.status()["available"]
    tripo_env["cfg"]["ai_manager"] = {"local_only": True}
    assert not tr.status()["available"] and "local-only" in tr.status()["reason"]
    assert "sk-test-123" not in json.dumps(tr.status())                        # the key is never sent back


def test_tripo_smart_mesh_runs_as_a_job_and_keeps_the_task_for_retry(tmp_path, tripo_env):
    tr, calls = tripo_env["tripo"], tripo_env["calls"]
    tr.configure(enabled=True, key="sk-test-123")
    p = store.create_project("Crate", target="game", topology="quad", poly_budget=8000)
    a = picture(tmp_path)
    r = asyncio.run(runner.start(p["id"], "reference", settings={"asset_id": a["id"]}))
    runner.approve(r["outputs"][0])
    assert any(w["stage"] == "prod_mesh" for w in stages.workflow(store.spec(p["id"])))   # Smart Mesh is offered once Tripo can run
    run = asyncio.run(runner.start(p["id"], "prod_mesh"))
    assert run["state"] == S.WAITING, run
    body = next(c[1] for c in calls if c[0] == "body")
    assert body == {"model": "P2-20260801", "texture": False, "pbr": False, "quad": True, "face_limit": 8000, "input": "file_1"}
    assert all(c[2] == "Bearer sk-test-123" for c in calls if c[0] in ("GET", "POST") and c[1].startswith("/v3/"))
    v = store.version(run["outputs"][0])
    assert v["kind"] == "prod_mesh" and v["provider"] == "tripo_smart" and v["settings"]["credits_consumed"] == 110.0
    assert v["settings"]["tripo_task"] == "t1" and store.intact(v)
    job = db.get_job(run["job_id"])
    assert job["params"]["tripo_task"] == "t1" and "sk-test-123" not in json.dumps(job)       # checkpoint kept, key never stored
    before = len(calls)
    job2 = {**job, "id": db.uid(), "status": "queued", "result": None, "events": [], "stage": 0}
    asyncio.run(tr.run_job(job2))                                               # a retry with the checkpoint: no new upload or task
    assert not any(c[1] in ("/v3/files", "/v3/generation/image-to-model") for c in calls[before:] if len(c) == 3)


# ------------------------------------------------------------------ Batch 4: repair plan, repair, rollback, restore
def test_repair_plan_follows_the_measurements():
    base = {"faces": 1000, "components": 1, "largest_components": [{"faces": 1000}], "boundary_edges": 0, "non_manifold_edges": 0,
            "degenerate_faces": 0, "inconsistent_winding_edges": 0, "walls": {"hollow_skin": False}, "self_intersections": {"share": 0.0}}
    assert validators.repair_plan(base) == []                                   # nothing to repair: nothing proposed
    holed = {**base, "boundary_edges": 12}
    assert [p["op"] for p in validators.repair_plan(holed)] == ["merge_seams", "fill_holes"]
    assert [p["op"] for p in validators.repair_plan(holed, "print")] == ["merge_seams", "quick_cap"]   # a print needs every hole capped
    frag = {**base, "components": 3, "largest_components": [{"faces": 990}, {"faces": 6}, {"faces": 4}]}
    assert "remove_fragments" in [p["op"] for p in validators.repair_plan(frag)]
    skin = {**base, "walls": {"hollow_skin": True, "thin_share": 1.0, "enclosure_median": 0.96}}
    assert "thicken_skin" in [p["op"] for p in validators.repair_plan(skin)]
    crumpled = {**base, "self_intersections": {"share": 0.115}}
    assert validators.repair_plan(crumpled) == [] and "regenerate" in validators.unrepairable(crumpled)[0]


def _mesh_version(pid, tmp_path, name, verts, tris, kind="hd_mesh", stage="hd_mesh"):
    v = store.add_version(pid, stage, kind, [{"src": str(write_glb(tmp_path / name, verts, tris)), "role": "mesh"}])
    return v


@blender
def test_repair_fills_a_hole_is_measured_and_can_be_approved(tmp_path):
    p = store.create_project("Holed crate")
    v, t = cube()
    hd = _mesh_version(p["id"], tmp_path, "holed.glb", v, t[:-2])                 # one square missing: 4 open edges
    r = asyncio.run(runner.start(p["id"], "inspect"))
    assert r["state"] == S.PASSED
    plan = validators.repair_plan(validators.last_report(hd["id"]))
    assert [x["op"] for x in plan] == ["merge_seams", "fill_holes"]
    rr = asyncio.run(runner.start(p["id"], "repair"))
    assert rr["state"] == S.WAITING, rr
    rep = store.version(rr["outputs"][0])
    checks = {c["name"]: c for c in store.validations(rep["id"])[-1]["checks"]}
    assert checks["open edges not more than before"]["value"] == "4 -> 0" and checks["measured improvement"]["passed"]
    assert rep["parent_id"] == hd["id"] and rep["settings"]["ops"] == ["merge_seams", "fill_holes"]
    runner.approve(rep["id"])
    assert store.current(p["id"], "geometry")["id"] == rep["id"]
    assert store.intact(store.version(hd["id"]))                                 # the input is kept as it was


@blender
def test_a_worse_repair_is_rolled_back_and_an_older_mesh_can_be_restored(tmp_path, monkeypatch):
    p = store.create_project("Rollback")
    v, t = cube()
    hd = _mesh_version(p["id"], tmp_path, "holed.glb", v, t[:-2])
    store.add_validation(p["id"], version_id=hd["id"], run_id=None, kind="deterministic", checks=[validators.chk("m", 1, "1", True)],
                         summary=json.dumps(validators.inspect_file(store.file_path(hd, "mesh"))))
    store.approve(hd["id"])
    worse = write_glb(tmp_path / "worse.glb", v, t[:-8])                         # a "repair" that opens more holes

    def fake_repair(src, out, ops, options=None, timeout=1800):
        Path(out).write_bytes(worse.read_bytes())
        return {"ok": True, "ops": ops, "steps": [{"op": "fill_holes"}], "size_m": 1.73, "deviation_mm": {"p95": 0.0}}
    monkeypatch.setattr(validators, "repair_file", fake_repair)
    rr = asyncio.run(runner.start(p["id"], "repair"))
    assert rr["state"] == S.RETRY and "input stays the current mesh" in rr["history"][-1]["note"]
    assert store.current(p["id"], "geometry")["id"] == hd["id"]                  # nothing replaced
    bad = store.version(rr["outputs"][0])
    assert bad["status"] == "failed_validation" and store.intact(bad)
    with pytest.raises(ValueError):
        runner.approve(bad["id"])
    # restore: approving an older, still valid version makes it current again
    h2 = _mesh_version(p["id"], tmp_path, "second.glb", *cube())
    store.add_validation(p["id"], version_id=h2["id"], run_id=None, kind="deterministic", checks=[validators.chk("m", 1, "1", True)])
    store.approve(h2["id"])
    assert store.current(p["id"], "geometry")["id"] == h2["id"]
    runner.approve(hd["id"], "restore")
    assert store.current(p["id"], "geometry")["id"] == hd["id"]


@blender
def test_hollow_skin_is_thickened_into_a_closed_shell(tmp_path):
    v, t = cube(n=8)
    cube(0.0005, 0.9995, inward=True, verts=v, tris=t, n=8)
    src = write_glb(tmp_path / "skin.glb", v, t)
    before = validators.inspect_file(src)
    assert before["walls"]["hollow_skin"]
    rep = validators.repair_file(src, tmp_path / "thick.glb", ["merge_seams", "thicken_skin"], {"skin_voxels": 2.0})
    after = validators.inspect_file(tmp_path / "thick.glb")
    assert not after["walls"]["hollow_skin"] and after["boundary_edges"] == 0 and after["non_manifold_edges"] == 0
    checks = {c["name"]: c for c in validators.repair_checks(before, after, rep)}
    assert checks["measured improvement"]["passed"] and "hollow skin -> closed thick shell" in checks["measured improvement"]["value"]
    assert checks["surface moved (p95, m)"]["passed"]


@blender
def test_inspection_counts_faces_that_cross_each_other(tmp_path):
    v, t = cube()
    cube(0.37, 1.37, verts=v, tris=t)          # a second cube pushed into the first (off its vertex grid, so no vertex is shared)
    rep = validators.inspect_file(write_glb(tmp_path / "x.glb", v, t))
    assert rep["self_intersections"]["pairs"] > 0 and rep["components"] == 2
    solo = validators.inspect_file(write_glb(tmp_path / "c.glb", *cube()))
    assert solo["self_intersections"]["pairs"] == 0


# ------------------------------------------------------------------ Batch 5: segmentation into volumes, part editing
DUMBBELL = r'''
import bpy, sys
a = sys.argv[sys.argv.index("--") + 1:]
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add(size=1.0, location=(-1.0, 0, 0))
left = bpy.context.active_object
bpy.ops.mesh.primitive_cube_add(size=1.0, location=(1.0, 0, 0))
right = bpy.context.active_object
bpy.ops.mesh.primitive_cylinder_add(radius=0.12, depth=1.4, location=(0, 0, 0), rotation=(0, 1.5708, 0), vertices=24)
bar = bpy.context.active_object
for o in (right, bar):
    m = left.modifiers.new("u", "BOOLEAN"); m.operation = "UNION"; m.object = o; m.solver = "EXACT"
    bpy.context.view_layer.objects.active = left
    bpy.ops.object.modifier_apply(modifier=m.name)
    bpy.data.objects.remove(o, do_unlink=True)
left.modifiers.new("s", "SUBSURF").levels = 2
bpy.ops.object.modifier_apply(modifier="s")
bpy.ops.export_scene.gltf(filepath=a[0], export_format="GLB")
'''


def _dumbbell(tmp_path):
    import subprocess
    s = tmp_path / "make.py"
    s.write_text(DUMBBELL, encoding="utf-8")
    out = tmp_path / "dumbbell.glb"
    subprocess.run([find_blender()["exe"], "-b", "--factory-startup", "--python", str(s), "--", str(out)], capture_output=True, timeout=300)
    assert out.is_file()
    return out


def test_parts_checks_say_which_parts_are_closed_and_which_are_mostly_cap():
    seg = {"surface_area_m2": {"input": 2.0, "parts_without_caps": 2.0},
           "parts": [{"name": "base", "faces": 100, "closed": True, "area_share": 0.8, "cap_area_share": 0.02},
                     {"name": "hair", "faces": 40, "closed": False, "open_edges": 12, "non_manifold_edges": 0, "area_share": 0.2,
                      "cap_area_share": 0.4}]}
    c = {x["name"]: x for x in validators.parts_checks(seg)}
    assert c["surface kept (parts without caps vs input)"]["passed"] and c["every part has faces"]["passed"]
    assert c["part base"]["passed"] and c["part base"]["value"] == "closed volume"
    assert not c["part hair"]["passed"] and not c["part hair"]["gate"] and "mostly cap" in c["part hair"]["note"]


@blender
def test_segmentation_cuts_volumes_at_the_neck_and_edits_make_new_versions(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.pipeline import api

    async def no_names(d, rep, pic, what):
        return {"skipped": "test"}
    monkeypatch.setattr(providers, "name_parts", no_names)
    p = store.create_project("Dumbbell", target="game")
    hd = store.add_version(p["id"], "hd_mesh", "hd_mesh", [{"src": str(_dumbbell(tmp_path)), "role": "mesh"}])
    store.add_validation(p["id"], version_id=hd["id"], run_id=None, kind="deterministic", checks=[validators.chk("m", 1, "1", True)])
    store.approve(hd["id"])
    r = asyncio.run(runner.start(p["id"], "segment", settings={"granularity": "balanced"}))
    assert r["state"] == S.WAITING, r
    v = store.version(r["outputs"][0])
    parts = v["settings"]["segment"]["parts"]
    assert len(parts) >= 2                                                   # the two blocks are separate volumes
    big = sorted(parts, key=lambda x: -x["area_share"])[:2]
    assert all(x["closed"] for x in big) and all(x["cap_area_share"] < 0.1 for x in big)   # cut at the narrow bar: small, closed caps
    assert big[0]["area_share"] <= 0.62                                      # neither block swallowed the other (the bar goes with one)
    roles = {f["role"] for f in v["files"]}
    assert "mesh" in roles and sum(1 for x in roles if x.startswith("part:")) == len(parts)
    app = FastAPI(); app.include_router(api.router); c = TestClient(app)
    names = [x["name"] for x in parts]
    e = c.post(f"/api/pipeline/versions/{v['id']}/parts-edit", json={"ops": [{"op": "rename", "part": names[0], "name": "Left Block"}]}).json()
    assert e["state"] == S.WAITING, e.get("error")
    v2 = store.version(e["outputs"][0])
    assert "left_block" in {x["name"] for x in v2["settings"]["segment"]["parts"]} and v2["parent_id"] == v["id"]
    assert store.intact(v)                                                   # the old parts version is kept as it was
    m = c.post(f"/api/pipeline/versions/{v2['id']}/parts-edit",
               json={"ops": [{"op": "merge", "parts": ["left_block"] + names[1:], "name": "whole"}]}).json()
    assert m["state"] == S.WAITING, m.get("error")
    whole = store.version(m["outputs"][0])["settings"]["segment"]["parts"]
    assert [x["name"] for x in whole] == ["whole"] and whole[0]["closed"], whole   # the facing caps were removed: one closed volume again
    assert c.post(f"/api/pipeline/versions/{v['id']}/parts-edit", json={"ops": [{"op": "explode"}]}).status_code == 400


# ------------------------------------------------------------------ Batch 6: retopology and UV stages
def test_retopo_and_uv_checks_hold_the_measured_limits():
    good = {"outline_min_all": 0.97, "surface_lost_max": 0.001, "spikes_max": 0.0, "faces_total": 5500, "budget": 6000, "topology": "quad",
            "quad_ratio": 1.0, "dimensions_before_m": [1, 1, 1], "dimensions_after_m": [0.99, 1, 1]}
    assert all(c["passed"] for c in validators.retopo_checks(good) if c["gate"])
    shredded = {**good, "outline_min_all": 0.7, "surface_lost_max": 0.2}
    failed = {c["name"] for c in validators.retopo_checks(shredded) if c["gate"] and not c["passed"]}
    assert failed == {"outline kept (worst view, worst part)", "surface lost (thin features gone)"}
    uv = {"geometry_unchanged": True, "outside_share": 0.0, "overlap_share": 0.0, "coverage": 0.65, "stretch_p05_p50_p95": [0.8, 1.0, 1.1],
          "density_spread": 1.2, "islands": 100}
    assert all(c["passed"] for c in validators.uv_checks(uv))
    bad = {c["name"] for c in validators.uv_checks({**uv, "overlap_share": 0.05, "geometry_unchanged": False}) if not c["passed"]}
    assert bad == {"overlapping UV area", "geometry unchanged by the unwrap"}


@pytest.fixture
def job_queue_inline(tmp_path, monkeypatch):
    """Pipeline jobs run where they are queued (no worker in tests); logs, storage check and GPU probe faked."""
    from app import store as appstore, config as C
    monkeypatch.setattr(jobs, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(appstore, "check_space", lambda *a, **k: None)
    monkeypatch.setattr(services, "gpu_info", lambda: {})
    monkeypatch.setattr(C, "CACHE_DIR", tmp_path / "cache")

    async def run_now(j):
        await providers.run_pipeline_task(j)
    monkeypatch.setattr(jobs, "enqueue", run_now)


def _approved_mesh(p, tmp_path, kind="hd_mesh"):
    v = store.add_version(p["id"], kind, kind, [{"src": str(_dumbbell(tmp_path)), "role": "mesh"}])
    store.add_validation(p["id"], version_id=v["id"], run_id=None, kind="deterministic", checks=[validators.chk("m", 1, "1", True)],
                         summary=json.dumps(validators.inspect_file(store.file_path(v, "mesh"))))
    store.approve(v["id"])
    return v


@blender
def test_retopo_then_uv_as_jobs_mesh_first(tmp_path, job_queue_inline):
    p = store.create_project("Dumbbell", target="game", poly_budget=2000)
    hd = _approved_mesh(p, tmp_path)
    r = asyncio.run(runner.start(p["id"], "retopo", settings={"topology": "quad", "smoothing": 0}))
    assert r["state"] == S.WAITING, (r["state"], r.get("error"))
    rt = store.version(r["outputs"][0])
    m = rt["settings"]["retopo"]
    assert rt["kind"] == "retopo_mesh" and rt["parent_id"] == hd["id"] and m["budget"] == 2000
    assert m["outline_min_all"] >= 0.85 and m["surface_lost_max"] <= 0.03 and m["faces_total"] <= 2600
    checks = {c["name"]: c for c in store.validations(rt["id"])[-1]["checks"]}
    assert checks["outline kept (worst view, worst part)"]["passed"] and checks["faces against the budget"]["passed"]
    assert db.get_job(r["job_id"])["kind"] == "pipeline_task"                    # ran as a queued job
    runner.approve(rt["id"])
    u = asyncio.run(runner.start(p["id"], "uv"))
    assert u["state"] == S.WAITING, (u["state"], u.get("error"))
    uv = store.version(u["outputs"][0])
    um = uv["settings"]["uv"]
    assert um["geometry_unchanged"] and um["overlap_share"] <= 0.01 and um["outside_share"] == 0 and uv["inputs"] == [rt["id"]]
    assert {f["role"] for f in uv["files"]} == {"mesh", "uv_preview"}
    runner.approve(uv["id"])
    assert store.resolve_inputs(p["id"], "texture")[1] == []                     # geometry and UVs approved: textures may be made (Batch 7)


@blender
def test_a_smart_mesh_is_not_retopologized_without_force(tmp_path, job_queue_inline):
    p = store.create_project("Smart", target="game")
    _approved_mesh(p, tmp_path, kind="prod_mesh")
    r = asyncio.run(runner.start(p["id"], "retopo"))
    assert r["state"] == S.RETRY and "Smart Mesh" in r["error"]


# ------------------------------------------------------------------ Blender inspection (real 3D Engine)


@blender
def test_inspection_measures_a_closed_cube_and_finds_a_hollow_skin(tmp_path):
    solid = validators.inspect_file(write_glb(tmp_path / "cube.glb", *cube()))
    assert solid["boundary_edges"] == 0 and solid["components"] == 1 and solid["components_closed"] == 1
    assert abs(abs(solid["signed_volume_m3"]) - 1.0) < 0.01 and not solid["walls"]["hollow_skin"]
    assert all(c["passed"] for c in validators.mesh_checks(solid) if c["gate"])
    v, t = cube()
    cube(0.0005, 0.9995, inward=True, verts=v, tris=t)                       # inner wall 0.5 mm inside, facing the cavity
    skin = validators.inspect_file(write_glb(tmp_path / "skin.glb", v, t))
    assert skin["walls"]["hollow_skin"] and skin["walls"]["thin_share"] > 0.9
    hollow = next(c for c in validators.mesh_checks(skin) if c["name"].startswith("hollow skin"))
    assert not hollow["passed"] and hollow["gate"]


@blender
def test_open_edges_block_only_a_print_asset(tmp_path):
    v, t = cube()
    plane = validators.inspect_file(write_glb(tmp_path / "open.glb", v, t[:-2]))   # one small square missing
    assert plane["boundary_edges"] == 4
    gate = lambda target: next(c for c in validators.mesh_checks(plane, target) if c["name"].startswith("open edges"))
    assert gate("print")["gate"] and not gate("print")["passed"]
    assert not gate("game")["gate"]


# ------------------------------------------------------------------ Batch 7: textures (by button only, never changing the mesh or UVs)
def test_texture_checks_gate_on_unchanged_geometry_and_measured_maps():
    good = {"geometry_and_uvs_unchanged": True, "textures": [{"role": "base_color"}, {"role": "normal"}, {"role": "orm"}],
            "map_checks": {"unbaked_colour_area": 0.0, "invalid_normal_texels": 0.003},
            "seams": {"mean_difference": 0.01, "p95_difference": 0.04, "seam_edges": 300}, "pbr": {"roughness": "map", "metallic": 0.0},
            "texture_size": 2048}
    assert all(c["passed"] for c in validators.texture_checks(good))
    moved = {c["name"] for c in validators.texture_checks({**good, "geometry_and_uvs_unchanged": False}) if c["gate"] and not c["passed"]}
    assert moved == {"geometry and UVs unchanged by texturing"}
    skipped = validators.texture_checks({**good, "map_checks": {"verdict": "skipped"}})
    unb = next(c for c in skipped if c["name"].startswith("colour left unbaked"))
    assert unb["value"] == "not measured" and unb["gate"] and not unb["passed"]          # not measured is not a pass
    empty = next(c for c in validators.texture_checks({**good, "map_checks": {"unbaked_colour_area": 0.3, "invalid_normal_texels": 0}})
                 if c["name"].startswith("colour left unbaked"))
    assert not empty["passed"]
    no_normal = validators.texture_checks({**good, "textures": [{"role": "base_color"}], "map_checks": {"unbaked_colour_area": 0.0}})
    assert all(c["passed"] for c in no_normal if c["gate"]) and any(c["name"] == "normal map" for c in no_normal)
    grey = next(c for c in validators.texture_checks({**good, "colours_from": "none"}) if c["name"] == "colour source")   # shape-only, no pictures
    assert grey["gate"] and not grey["passed"]


COLOURED = r'''
import bpy, sys
a = sys.argv[sys.argv.index("--") + 1:]
bpy.ops.wm.read_factory_settings(use_empty=True)
def mat(name, rgb):
    m = bpy.data.materials.new(name); m.use_nodes = True
    b = next(n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    b.inputs["Base Color"].default_value = (*rgb, 1.0)
    return m
objs = []
for x, rgb in ((-1.0, (0.8, 0.05, 0.05)), (1.0, (0.05, 0.1, 0.8))):
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(x, 0, 0))
    objs.append(bpy.context.active_object)
    objs[-1].data.materials.append(mat("end%d" % len(objs), rgb))
bpy.ops.mesh.primitive_cylinder_add(radius=0.12, depth=1.0, location=(0, 0, 0), rotation=(0, 1.5708, 0), vertices=24)
objs.append(bpy.context.active_object)
objs[-1].data.materials.append(mat("bar", (0.1, 0.7, 0.1)))
for o in objs:
    o.select_set(True)
bpy.context.view_layer.objects.active = objs[0]
bpy.ops.object.join()
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
bpy.ops.export_scene.gltf(filepath=a[0], export_format="GLB")
'''


def _coloured(tmp_path):
    """A generator-style source with its own colours: a red end at -X, a blue end at +X, a green bar between them."""
    import subprocess
    s = tmp_path / "make_coloured.py"
    s.write_text(COLOURED, encoding="utf-8")
    out = tmp_path / "coloured.glb"
    subprocess.run([find_blender()["exe"], "-b", "--factory-startup", "--python", str(s), "--", str(out)], capture_output=True, timeout=300)
    assert out.is_file()
    return out


def _uv_project(tmp_path):
    """An approved coloured HD mesh and its approved UVs (made by the UV stage), ready for GENERATE TEXTURES."""
    p = store.create_project("Painted dumbbell", target="game")
    hd = store.add_version(p["id"], "hd_mesh", "hd_mesh", [{"src": str(_coloured(tmp_path)), "role": "mesh"}])
    store.add_validation(p["id"], version_id=hd["id"], run_id=None, kind="deterministic", checks=[validators.chk("m", 1, "1", True)],
                         summary=json.dumps(validators.inspect_file(store.file_path(hd, "mesh"))))
    store.approve(hd["id"])
    u = asyncio.run(runner.start(p["id"], "uv"))
    assert u["state"] == S.WAITING, (u["state"], u.get("error"))
    runner.approve(u["outputs"][0])
    return p, store.version(hd["id"]), store.version(u["outputs"][0])


def _pixel(path, fx, fy):
    with Image.open(path) as im:
        im = im.convert("RGB")
        return im.getpixel((int(fx * im.width), int(fy * im.height)))


def _sha(v, role):
    return next(f["sha256"] for f in v["files"] if f["role"] == role)


@blender
def test_generate_textures_bakes_onto_the_approved_uvs_and_regenerating_changes_nothing_else(tmp_path, job_queue_inline):
    """Test E: textures are made only by the button, onto the approved mesh's approved UVs; making them again leaves the geometry and UV
    files (their SHA-256) exactly as they were, and every texture run is a new version."""
    p, hd, uv = _uv_project(tmp_path)
    assert not [v for v in store.versions(p["id"]) if v["kind"] == "texture_set"]          # nothing is textured before the button
    assert providers.get("texture").key == "blender_texture_bake"                         # the default is local, never Tripo
    hashes = {v["id"]: [(f["role"], f["sha256"]) for f in v["files"]] for v in (hd, uv)}
    t1 = asyncio.run(runner.start(p["id"], "texture", settings={"tex": 512}))
    assert t1["state"] == S.WAITING, (t1["state"], t1.get("error"))
    assert db.get_job(t1["job_id"])["kind"] == "pipeline_task"
    v1 = store.version(t1["outputs"][0])
    tr = v1["settings"]["texture"]
    assert v1["kind"] == "texture_set" and v1["inputs"] == [hd["id"], uv["id"]] and v1["settings"]["source"] == hd["id"]
    assert tr["geometry_and_uvs_unchanged"] and tr["texture_size"] == 512 and tr["map_checks"]["unbaked_colour_area"] <= 0.02
    assert tr["source_colours"] == "material colours" and tr["colours_from"] == "the generated model's own colours"   # auto: its own
    # Batch 5 (#63): every map's empty space is padded from its neighbours, so mipmaps never mix black / glossy texels into the islands
    fx = tr["fix"]
    assert "error" not in fx and 0 < fx["padded_share"] < 1 and {"base_color.png", "normal.png"} <= set(fx["padded_maps"]), fx
    from PIL import Image
    import numpy as np
    base = np.asarray(Image.open(store.file_path(v1, "map:base_color")).convert("RGB"), dtype=np.float32)
    assert (base.max(axis=2) < 3).mean() < 0.01                                          # (almost) no pure-black texels left
    roles = {f["role"] for f in v1["files"]}
    assert {"mesh", "map:base_color", "map:normal", "render_front", "render_right", "render_back", "render_left"} <= roles
    checks = store.validations(v1["id"])[-1]["checks"]
    assert all(c["passed"] for c in checks if c["gate"]), checks
    front = store.file_path(v1, "render_front")                        # the colours came from the source: red at -X, blue at +X
    left, right = _pixel(front, 0.2, 0.5), _pixel(front, 0.8, 0.5)
    assert left[0] > 2 * left[2] and right[2] > 2 * right[0], (left, right)
    runner.approve(v1["id"])
    t2 = asyncio.run(runner.start(p["id"], "texture", settings={"tex": 512, "normal": False}))      # REGENERATE TEXTURES
    assert t2["state"] == S.WAITING, (t2["state"], t2.get("error"))
    v2 = store.version(t2["outputs"][0])
    assert v2["number"] == 2 and "map:normal" not in {f["role"] for f in v2["files"]}
    assert v2["settings"]["texture"]["geometry_and_uvs_unchanged"]
    for v in (hd, uv):                                                  # Test E: the approved geometry and UVs are untouched
        now = store.version(v["id"])
        assert [(f["role"], f["sha256"]) for f in now["files"]] == hashes[v["id"]] and store.intact(now)
        assert now["approved"] and not now["stale"]
    assert store.current(p["id"], "geometry")["id"] == hd["id"] and store.current(p["id"], "uv")["id"] == uv["id"]
    runner.approve(v2["id"])
    assert store.current(p["id"], "texture")["id"] == v2["id"]
    assert store.intact(store.version(v1["id"])) and store.version(v1["id"])["approved"]           # the older texture set is kept


@blender
def test_hunyuan_paint_puts_the_painted_maps_on_the_approved_uvs(tmp_path, job_queue_inline, monkeypatch):
    """Hunyuan3D 2.1 Paint (faked here: no GPU model in tests) paints albedo / metallic / roughness for the approved UV mesh; God's Eye
    uses them as they are (no colour bake), still bakes the normal map from the source, pads and checks every map, and the geometry and
    UVs stay as approved. The reference picture is cut out of its background first."""
    import numpy as np
    from app.allsides import quality
    from app.pipeline import hy3dpaint
    p, hd, uv = _uv_project(tmp_path)
    pic = tmp_path / "ref.png"
    Image.new("RGB", (256, 256), (200, 200, 200)).save(pic)
    _approved(p["id"], "reference", "reference", pic)
    seen = {}

    async def fake_masks(paths, tag):
        m = tmp_path / "mask.png"
        im = Image.new("L", (256, 256), 0)
        ImageDraw.Draw(im).rectangle((64, 64, 192, 192), fill=255)
        im.save(m)
        return [str(m)]

    async def no_gpu(family):
        seen["gpu"] = family

    def fake_paint(mesh_obj, picture, out, tex=4096, views=6, resolution=512, seed=0, render=2048, timeout=3600):
        seen.update(obj=Path(mesh_obj).read_text(encoding="utf-8"), picture=str(picture), tex=tex, views=views, res=resolution, seed=seed)
        out.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (tex, tex), (20, 180, 60)).save(out / "albedo.png")        # painted colour: green everywhere
        Image.new("L", (tex, tex), 200).save(out / "metallic.png")
        Image.new("L", (tex, tex), 70).save(out / "roughness.png")
        Image.new("RGB", (64, 64), (20, 180, 60)).save(out / "view_0_albedo.png")
        Image.new("RGB", (64, 64), (0, 70, 200)).save(out / "view_0_mr.png")
        return {"ok": True, "views": [{"elev": 0, "azim": 0, "weight": 1}], "seconds": {"total": 1.0}, "peak_vram_gb": 0.0}
    monkeypatch.setattr(quality, "masks", fake_masks)
    monkeypatch.setattr(jobs, "gpu_prepare", no_gpu)
    monkeypatch.setattr(hy3dpaint, "status", lambda: {"installed": True, "missing": [], "have": {}})
    monkeypatch.setattr(hy3dpaint, "paint", fake_paint)
    hashes = {v["id"]: [(f["role"], f["sha256"]) for f in v["files"]] for v in (hd, uv)}
    assert providers.get("texture", "hunyuan21_paint").available()["ok"]
    t = asyncio.run(runner.start(p["id"], "texture", provider="hunyuan21_paint", settings={"tex": 512, "views": 8, "seed": 3}))
    assert t["state"] == S.WAITING, (t["state"], t.get("error"))
    v = store.version(t["outputs"][0])
    tr = v["settings"]["texture"]
    assert seen["gpu"] == "paint" and seen["tex"] == 512 and seen["views"] == 8 and seen["seed"] == 3 and seen["res"] == 512
    assert "\nvt " in seen["obj"] and "\nf " in seen["obj"]                       # the painter got the mesh WITH its UVs
    assert seen["picture"].endswith("paint_reference.png")                         # the cut-out, not the picture with its background
    assert tr["geometry_and_uvs_unchanged"] and tr["colours_from"].startswith("Hunyuan3D 2.1 Paint")
    assert tr["pbr"]["roughness"] == "painted" and tr["pbr"]["metallic"] == "painted"
    roles = {f["role"] for f in v["files"]}
    assert {"mesh", "map:base_color", "map:normal", "map:roughness", "map:metallic", "paint_views", "paint_reference", "render_front"} <= roles
    base = np.asarray(Image.open(store.file_path(v, "map:base_color")).convert("RGB"), dtype=np.int16)
    assert (np.abs(base - np.array([20, 180, 60])).max(axis=2) <= 2).mean() > 0.98    # the painted colour, as painted
    rough = np.asarray(Image.open(store.file_path(v, "map:roughness")).convert("L"), dtype=np.int16)
    metal = np.asarray(Image.open(store.file_path(v, "map:metallic")).convert("L"), dtype=np.int16)
    assert np.abs(rough - 70).max() <= 2 and np.abs(metal - 200).max() <= 2
    front = _pixel(store.file_path(v, "render_front"), 0.5, 0.5)
    assert front[1] > front[0] and front[1] > front[2], front                     # the textured model renders green
    assert v["settings"]["colors"] == "hunyuan21_paint" and v["settings"]["source"] == hd["id"]
    for x in (hd, uv):
        now = store.version(x["id"])
        assert [(f["role"], f["sha256"]) for f in now["files"]] == hashes[x["id"]] and store.intact(now)


@blender
def test_region_edit_rewrites_only_the_boxed_visible_colour_as_a_new_version(tmp_path, job_queue_inline, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app import comfy
    from app.pipeline import api
    p, hd, uv = _uv_project(tmp_path)
    t = asyncio.run(runner.start(p["id"], "texture", settings={"tex": 512}))
    v1 = store.version(t["outputs"][0])
    seen = {}

    async def nothing(*a, **k):
        return None

    async def fake_h3(task, params, seed, img, tag, on_progress, timeout=1800, cancelled=None):
        # stands in for MiniMax H3 (no GPU in tests): the picture it returns is the crop it was given, painted yellow
        seen.update(task=task, prompt=params["prompt"], img=img)
        await on_progress(0.5, "editing")
        out = tmp_path / "h3_out.png"
        with Image.open(img) as im:
            Image.new("RGB", im.size, (240, 220, 20)).save(out)
        return {"files": [{"path": str(out)}]}
    monkeypatch.setattr(comfy, "missing", lambda task, fast=True: [])
    monkeypatch.setattr(comfy, "stage_input", lambda src: src)
    monkeypatch.setattr(comfy, "run_workflow", fake_h3)
    monkeypatch.setattr(jobs, "ensure_comfy", nothing)
    monkeypatch.setattr(jobs, "gpu_prepare", nothing)
    app = FastAPI()
    app.include_router(api.router)
    c = TestClient(app)
    assert c.post(f"/api/pipeline/versions/{v1['id']}/texture-edit", json={"box": [0.5, 0.5, 0.4, 0.6], "prompt": "x"}).status_code == 400
    r = c.post(f"/api/pipeline/versions/{v1['id']}/texture-edit",
               json={"view": "front", "box": [0.05, 0.3, 0.35, 0.7], "prompt": "yellow paint on the red end"}).json()
    assert r["state"] == S.WAITING, (r["state"], r.get("error"))
    assert seen["task"] == "edit_h3" and "yellow paint on the red end" in seen["prompt"]
    v2 = store.version(r["outputs"][0])
    ed = v2["settings"]["texture"]["edit"]
    assert v2["kind"] == "texture_set" and v2["parent_id"] == v1["id"] and v2["inputs"] == [v1["id"], hd["id"], uv["id"]]
    assert ed["texels_changed"] > 0 and ed["view"] == "front" and v2["settings"]["texture"]["geometry_and_uvs_unchanged"]
    assert _sha(v2, "map:base_color") != _sha(v1, "map:base_color") and _sha(v2, "map:normal") == _sha(v1, "map:normal")
    checks = store.validations(v2["id"])[-1]["checks"]
    assert all(c["passed"] for c in checks if c["gate"]), checks
    fl, fr = _pixel(store.file_path(v2, "render_front"), 0.2, 0.5), _pixel(store.file_path(v2, "render_front"), 0.8, 0.5)
    assert fl[0] > 150 and fl[1] > 150 and fl[2] < 110, fl                     # the boxed red end is yellow from the front
    assert fr[2] > 2 * fr[0], fr                                                # the blue end, outside the box, is unchanged
    back = _pixel(store.file_path(v2, "render_back"), 0.8, 0.5)                # the red end from behind: its back was not visible
    assert back[0] > 2 * back[2] and back[1] < 120, back                       # from the front, so it is still red
    assert store.intact(store.version(v1["id"])) and store.version(v1["id"])["status"] != "rejected"     # the edited version is kept
    assert store.current(p["id"], "geometry")["id"] == hd["id"] and not store.version(uv["id"])["stale"]


@blender
def test_tripo_texture_is_baked_onto_the_approved_uvs_and_records_credits(tmp_path, tripo_env, job_queue_inline, monkeypatch):
    import httpx
    tr = tripo_env["tripo"]
    p, hd, uv = _uv_project(tmp_path)
    blocked = asyncio.run(runner.start(p["id"], "texture", provider="tripo_texture", settings={"prompt": "paint"}))
    assert blocked["state"] == S.BLOCKED and "off by default" in blocked["history"][-1]["note"]          # off until switched on
    tr.configure(enabled=True, key="sk-test-123")
    painted = store.file_path(hd, "mesh").read_bytes()                  # Tripo's painted model: here, the coloured mesh itself
    calls = []

    def handler(req: httpx.Request):
        calls.append((req.method, req.url.path, req.headers.get("authorization")))
        if req.url.path == "/v3/files":
            return httpx.Response(200, json={"code": 0, "data": {"file_token": "file_1"}})
        if req.url.path == "/v3/models/texture":
            calls.append(("body", json.loads(req.content)))
            return httpx.Response(200, json={"code": 0, "data": {"task_id": "tx1"}})
        if req.url.path == "/v3/tasks/tx1":
            return httpx.Response(200, json={"code": 0, "data": {"task_id": "tx1", "type": "texture_model", "status": "success", "progress": 100,
                                                                 "credits_consumed": 40.0, "output": {"model_url": "https://cdn.example/out/painted.glb"}}})
        if req.url.path == "/out/painted.glb":
            return httpx.Response(200, content=painted)
        return httpx.Response(404, json={"code": 4001})
    monkeypatch.setattr(tr, "TRANSPORT", httpx.MockTransport(handler))
    r = asyncio.run(runner.start(p["id"], "texture", provider="tripo_texture", settings={"prompt": "red and blue paint", "tex": 512}))
    assert r["state"] == S.WAITING, (r["state"], r.get("error"))
    body = next(c[1] for c in calls if c[0] == "body")
    assert body == {"model": "v3.5-20260815", "pbr": True, "texture_quality": "standard", "input": "file_1",
                    "texture_prompt": {"text": "red and blue paint"}}
    assert all(c[2] == "Bearer sk-test-123" for c in calls if c[0] in ("GET", "POST") and c[1].startswith("/v3/"))
    v = store.version(r["outputs"][0])
    t = v["settings"]["tripo"]
    assert v["provider"] == "tripo_texture" and t["task_id"] == "tx1" and t["credits_consumed"] == 40.0
    assert v["settings"]["texture"]["geometry_and_uvs_unchanged"] and v["inputs"] == [hd["id"], uv["id"]]
    left, right = _pixel(store.file_path(v, "render_front"), 0.2, 0.5), _pixel(store.file_path(v, "render_front"), 0.8, 0.5)
    assert left[0] > 2 * left[2] and right[2] > 2 * right[0], (left, right)
    job = db.get_job(r["job_id"])
    assert job["params"]["tripo_task"] == "tx1" and "sk-test-123" not in json.dumps(job)        # checkpoint kept, key never stored


# ------------------------------------------------------------------ Batch 8: rig and animation (a rig counts only after measured deformation)
def test_rig_and_animation_checks_hold_their_limits():
    tests = [{"test": n, "ok": True, "volume_change": 0.01} for n in ("arm_raise", "elbow_bend", "knee_bend", "leg_raise", "spine_twist", "head_turn")]
    good = {"geometry_unchanged": True, "rest_deviation_m": 0.0, "deformation": {"tests": tests, "passed": 6, "ran": 6}, "missing_roles": [],
            "analysis": {"skin": {"coverage": 1.0, "more_than_4_influences": 0, "not_normalised": 0}, "pose": {"type": "T-pose"}}, "bones": 22}
    assert all(c["passed"] for c in validators.rig_checks(good))
    bad_pose = {**good, "deformation": {"tests": tests[:5] + [{"test": "head_turn", "ok": False, "problems": ["collapse"]}]}}
    assert {c["name"] for c in validators.rig_checks(bad_pose) if c["gate"] and not c["passed"]} == {"joint deformation test (poses passed / run)"}
    untested = {**good, "deformation": {"tests": tests[:3]}}                          # too few poses ran: not a pass
    assert not next(c for c in validators.rig_checks(untested) if c["name"].startswith("joint deformation"))["passed"]
    sloppy = {**good, "missing_roles": ["l_shin"], "analysis": {"skin": {"coverage": 0.97, "more_than_4_influences": 12, "not_normalised": 3}}}
    assert {c["name"] for c in validators.rig_checks(sloppy) if c["gate"] and not c["passed"]} == {
        "skin covers every vertex", "vertices with more than 4 influences", "weights not normalised",
        "bones a retarget needs (hips, thighs, shins, upper arms, forearms)"}
    clip = {"frames": 90, "moving_bones": 20, "stretched_share_max": 0.0, "squashed_share_max": 0.0001, "below_floor_share": 0.005,
            "same_mesh_as_rig": {"same": True, "triangles": [100, 100]}}
    assert all(c["passed"] for c in validators.animation_checks(clip))
    sunk = {**clip, "below_floor_share": 0.08, "moving_bones": 0}
    assert {c["name"] for c in validators.animation_checks(sunk) if c["gate"] and not c["passed"]} == {
        "bones that move", "lowest point below the floor (share of height)"}


HUMAN = Path(__file__).resolve().parents[2] / "vendor" / "mesh2motion-app" / "static" / "assets" / "human" / "model.glb"
human = pytest.mark.skipif(not (find_blender() and HUMAN.is_file()), reason="needs Blender and Mesh2Motion's CC0 human")
STRIP = r'''
import bpy, sys
a = sys.argv[sys.argv.index("--") + 1:]
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=a[0])
arms = [o for o in bpy.context.scene.objects if o.type == "ARMATURE"]
shapes = {pb.custom_shape for x in arms for pb in x.pose.bones if pb.custom_shape}
for arm in arms:
    if arm.animation_data:
        arm.animation_data_clear()
    for pb in arm.pose.bones:
        pb.matrix_basis.identity()
bpy.context.view_layer.update()
ms = [o for o in bpy.context.scene.objects if o.type == "MESH" and o not in shapes]
for o in ms:
    mw = o.matrix_world.copy()
    for m in [m for m in o.modifiers if m.type == "ARMATURE"]:
        o.modifiers.remove(m)
    o.parent = None
    o.matrix_world = mw
    o.vertex_groups.clear()
for x in list(bpy.context.scene.objects):
    if x not in ms:
        bpy.data.objects.remove(x, do_unlink=True)
bpy.ops.object.select_all(action="SELECT")
bpy.ops.export_scene.gltf(filepath=a[1], export_format="GLB", export_animations=False, export_skins=False)
'''


def _unrigged_human(tmp_path):
    """Mesh2Motion's CC0 mannequin with its skeleton and weights taken away: an unrigged T-pose character."""
    import subprocess
    s = tmp_path / "strip.py"
    s.write_text(STRIP, encoding="utf-8")
    out = tmp_path / "mannequin.glb"
    subprocess.run([find_blender()["exe"], "-b", "--factory-startup", "--python", str(s), "--", str(HUMAN), str(out)], capture_output=True, timeout=300)
    assert out.is_file()
    return out


def _character_project(tmp_path):
    p = store.create_project("Mannequin", category="character", target="animation", rig=True)
    hd = store.add_version(p["id"], "hd_mesh", "hd_mesh", [{"src": str(_unrigged_human(tmp_path)), "role": "mesh"}])
    store.add_validation(p["id"], version_id=hd["id"], run_id=None, kind="deterministic", checks=[validators.chk("m", 1, "1", True)],
                         summary=json.dumps(validators.inspect_file(store.file_path(hd, "mesh"))))
    store.approve(hd["id"])
    return p, store.version(hd["id"])


def _stand_in_momask(monkeypatch):
    """MoMask needs its GPU environment: tests use the mocap fixture (jumping jacks sampled from the same mannequin) as its motion."""
    from app.anim import momask, motion as M
    track = json.loads((Path(__file__).parent / "fixtures" / "mocap_jumping_jacks_gt.json").read_text())
    seen = {}

    def run(req, timeout=900):
        seen.update(req)
        return {"ok": True, "device": "cpu (stand-in)", "seconds": 0.0, "samples": [{"joints": [[[0.0, 0.0, 0.0]] * 22] * 31, "frames": 31}]}
    monkeypatch.setattr(momask, "status", lambda: {"installed": True})
    monkeypatch.setattr(momask, "run", run)
    monkeypatch.setattr(momask, "postprocess", lambda joints, *a, **k: joints)
    monkeypatch.setattr(M, "from_smpl22", lambda joints, fps=20.0: json.loads(json.dumps(track)))
    return seen, track


@human
def test_automatic_rig_passes_only_after_measured_deformation_then_a_motion_is_measured(tmp_path, job_queue_inline, monkeypatch):
    from app.anim import characters as CH, motion as M
    p, hd = _character_project(tmp_path)
    assert [w["stage"] for w in stages.workflow(store.spec(p["id"]))][-3:] == ["rig", "animation", "export"]
    r = asyncio.run(runner.start(p["id"], "rig"))
    assert r["state"] == S.WAITING, (r["state"], r.get("error"))
    assert db.get_job(r["job_id"])["kind"] == "pipeline_task"
    v = store.version(r["outputs"][0])
    rig = v["settings"]["rig"]
    assert v["kind"] == "rig" and v["inputs"] == [hd["id"]] and v["parent_id"] == hd["id"]
    assert rig["geometry_unchanged"] and rig["rest_deviation_m"] < 1e-5                       # the mesh at rest is exactly the approved one
    assert rig["rig_check"]["riggable"] and rig["rig_check"]["pose"] == "T-pose" and rig["rig_check"]["facing"] == "-Y"
    assert rig["bones"] == 22 and not rig["missing_roles"] and rig["deformation"]["ran"] == 6 and rig["deformation"]["passed"] == 6
    assert rig["analysis"]["skin"]["coverage"] == 1.0 and rig["analysis"]["skin"]["more_than_4_influences"] == 0
    checks = store.validations(v["id"])[-1]["checks"]
    assert all(c["passed"] for c in checks if c["gate"]), checks
    assert {"mesh", "preview", "rig_poses"} <= {f["role"] for f in v["files"]}
    # the gate catches a broken rig: the left thigh's weights moved onto the head
    broken = tmp_path / "broken.glb"
    assert CH.run_blender("_break", store.file_path(v, "mesh"), extra=[str(broken)])["moved_vertices"] > 50
    rep, _ = asyncio.run(providers._rig_test(broken, tmp_path / "broken_test"))
    failed = {c["name"] for c in validators.rig_checks({**rep, "geometry_unchanged": True, "rest_deviation_m": 0.0}) if c["gate"] and not c["passed"]}
    assert failed == {"joint deformation test (poses passed / run)"}
    # a box is not a biped: the rig check says why
    rc = providers._anim_blender("rigcheck", write_glb(tmp_path / "box.glb", *cube()), [])
    assert rc["ok"] and not rc["riggable"] and len(rc["reasons"]) == 2
    runner.approve(v["id"])
    # animation: a motion (stand-in for MoMask) retargeted onto the approved rig and measured over its frames
    seen, track = _stand_in_momask(monkeypatch)
    a = asyncio.run(runner.start(p["id"], "animation", settings={"prompt": "jumping jacks", "seed": 5}))
    assert a["state"] == S.WAITING, (a["state"], a.get("error"))
    assert seen["text"].startswith("jumping jacks") and seen["seed"] == 5
    av = store.version(a["outputs"][0])
    an = av["settings"]["animation"]
    assert av["kind"] == "animation" and av["inputs"] == [v["id"]] and an["same_mesh_as_rig"]["same"]
    assert an["moving_bones"] >= 10 and an["frames"] >= 20 and an["below_floor_share"] <= 0.02
    assert all(c["passed"] for c in store.validations(av["id"])[-1]["checks"] if c["gate"])
    assert {"mesh", "preview", "track"} <= {f["role"] for f in av["files"]}
    # a motion saved in the Anim Studio, applied the same way (the character store in a temporary folder)
    monkeypatch.setattr(CH, "ROOT", tmp_path / "characters")
    CH.save({"id": "c1", "name": "studio", "source": "test", "original": "o.glb", "created": 0, "versions": [], "current": None, "motions": [],
             "history": []})
    m = M.save_motion("c1", "jacks", "video", "test", track)
    s2 = asyncio.run(runner.start(p["id"], "animation", provider="studio_motion", settings={"character": "c1", "motion": m["id"]}))
    assert s2["state"] == S.WAITING, (s2["state"], s2.get("error"))
    assert store.version(s2["outputs"][0])["settings"]["animation"]["moving_bones"] >= 10
    # a new mesh makes the rig stale, and the rig's animations with it (kept, never deleted)
    hd2 = store.add_version(p["id"], "hd_mesh", "hd_mesh", [{"src": str(store.file_path(hd, "mesh")), "role": "mesh"}])
    store.add_validation(p["id"], version_id=hd2["id"], run_id=None, kind="deterministic", checks=[validators.chk("m", 1, "1", True)])
    runner.approve(av["id"])
    store.approve(hd2["id"])
    assert store.version(v["id"])["stale"] and store.version(av["id"])["stale"] and store.intact(store.version(av["id"]))


@human
def test_tripo_rig_and_presets_through_a_fake_server(tmp_path, tripo_env, job_queue_inline, monkeypatch):
    import httpx
    tr = tripo_env["tripo"]

    async def real_inspect(path):                       # the fixture's canned inspection would hide a mesh mismatch: measure for real
        return await asyncio.to_thread(validators.inspect_file, path)
    monkeypatch.setattr(validators, "inspect", real_inspect)
    p, hd = _character_project(tmp_path)
    blocked = asyncio.run(runner.start(p["id"], "rig", provider="tripo_rig"))
    assert blocked["state"] == S.BLOCKED and "off by default" in blocked["history"][-1]["note"]
    tr.configure(enabled=True, key="sk-test-123")
    (tmp_path / "cfg.json").write_text("{}")
    assert providers._anim_blender("autorig", store.file_path(hd, "mesh"), [tmp_path / "remote_rig.glb", tmp_path / "cfg.json"])["ok"]
    track = json.loads((Path(__file__).parent / "fixtures" / "mocap_jumping_jacks_gt.json").read_text())
    (tmp_path / "track.json").write_text(json.dumps(track))
    (tmp_path / "opts.json").write_text(json.dumps({"name": "walk", "mapping": {}}))
    assert providers._anim_blender("apply", tmp_path / "remote_rig.glb", [tmp_path / "track.json", tmp_path / "remote_anim.glb", tmp_path / "opts.json"],
                                   900, "blender_mocap.py")["ok"]
    calls = []

    def handler(req: httpx.Request):
        path = req.url.path
        calls.append((req.method, path))
        if path == "/v3/files":
            return httpx.Response(200, json={"code": 0, "data": {"file_token": "file_1"}})
        if path in ("/v3/animations/rig-check", "/v3/animations/rig", "/v3/animations/retarget"):
            calls.append(("body", path, json.loads(req.content)))
            return httpx.Response(200, json={"code": 0, "data": {"task_id": {"/v3/animations/rig-check": "rc1", "/v3/animations/rig": "rg1",
                                                                             "/v3/animations/retarget": "rt1"}[path]}})
        if path == "/v3/tasks/rc1":
            return httpx.Response(200, json={"code": 0, "data": {"status": "success", "output": {"riggable": True, "rig_type": "biped"},
                                                                 "credits_consumed": 0.0}})
        if path == "/v3/tasks/rg1":
            return httpx.Response(200, json={"code": 0, "data": {"status": "success", "credits_consumed": 25.0,
                                                                 "output": {"model_url": "https://cdn.example/out/rigged.glb"}}})
        if path == "/v3/tasks/rt1":
            return httpx.Response(200, json={"code": 0, "data": {"status": "success", "credits_consumed": 10.0,
                                                                 "output": {"model_url": "https://cdn.example/out/animated.glb"}}})
        if path == "/out/rigged.glb":
            return httpx.Response(200, content=(tmp_path / "remote_rig.glb").read_bytes())
        if path == "/out/animated.glb":
            return httpx.Response(200, content=(tmp_path / "remote_anim.glb").read_bytes())
        return httpx.Response(404, json={"code": 4001})
    monkeypatch.setattr(tr, "TRANSPORT", httpx.MockTransport(handler))
    r = asyncio.run(runner.start(p["id"], "rig", provider="tripo_rig"))
    assert r["state"] == S.WAITING, (r["state"], r.get("error"))
    bodies = {c[1]: c[2] for c in calls if c[0] == "body"}
    assert bodies["/v3/animations/rig-check"] == {"input": "file_1"}
    assert bodies["/v3/animations/rig"] == {"input": "file_1", "model": "v3.0-20260909", "rig_type": "biped", "out_format": "glb", "spec": "mixamo"}
    v = store.version(r["outputs"][0])
    assert v["provider"] == "tripo_rig" and v["settings"]["tripo"]["task_id"] == "rg1" and v["settings"]["tripo"]["credits_consumed"] == 25.0
    assert v["settings"]["rig"]["deformation"]["passed"] == 6                                # Tripo's rig gets the same measured test
    assert db.get_job(r["job_id"])["params"]["tripo_task"] == "rg1" and "sk-test-123" not in json.dumps(db.get_job(r["job_id"]))
    runner.approve(v["id"])
    t = asyncio.run(runner.start(p["id"], "animation", provider="tripo_retarget", settings={"animations": ["preset:walk", "preset:nope"]}))
    assert t["state"] == S.WAITING, (t["state"], t.get("error"))
    body = next(c[2] for c in calls if c[0] == "body" and c[1] == "/v3/animations/retarget")
    assert body == {"input": "rg1", "animations": ["preset:walk"], "out_format": "glb", "animate_in_place": False}   # unknown presets dropped
    av = store.version(t["outputs"][0])
    assert av["settings"]["tripo"]["credits_consumed"] == 10.0 and av["settings"]["animation"]["moving_bones"] >= 10


# ------------------------------------------------------------------ Batch 9: export, every file read back and compared (Test G)
def test_export_checks_compare_only_what_each_format_carries():
    src = {"triangles": 1000, "size_m": [1.0, 0.5, 2.0], "materials": 1, "images": 3, "bones": 22, "bone_names": ["Hips", "Spine"],
           "skinned_meshes": 1, "clips": [{"name": "walk", "frames": 95}]}
    same = dict(src)
    fbx = {**src, "images": 2, "clips": [{"name": "Armature|walk", "frames": 95}]}            # other clip name, one map fewer
    stl = {"triangles": 1000, "size_m": [1.0, 0.5, 2.0], "materials": 0, "images": 0, "bones": 0, "clips": []}
    e = {"formats": ["glb", "fbx", "stl"], "blender": {"source": src, "reimport": {"glb": same, "fbx": fbx, "stl": stl}}}
    checks = validators.export_checks(e)
    assert all(c["passed"] for c in checks if c["gate"]), checks
    assert any(c["name"] == "FBX texture maps" and c["value"] == "2/3" and not c["gate"] for c in checks)
    broken = {"formats": ["glb", "usd"], "blender": {"source": src, "reimport": {"glb": {**same, "bones": 20, "clips": []},
                                                                                "usd": {**same, "size_m": [100.0, 50.0, 200.0]}}}}
    bad = {c["name"]: c for c in validators.export_checks(broken) if c["gate"] and not c["passed"]}
    assert set(bad) == {"GLB read back matches the asset", "USD read back matches the asset"}
    assert "bones" in bad["GLB read back matches the asset"]["value"] and "clips" in bad["GLB read back matches the asset"]["value"]
    assert "size" in bad["USD read back matches the asset"]["value"]
    failed = {"formats": ["obj"], "blender": {"source": src, "errors": {"obj": "RuntimeError: disk full"}, "reimport": {}},
              "engine_summary": {"target_name": "Unreal Engine 5", "status": "failed", "validation": {"problems": ["Unreal has 2 LODs"]}}}
    assert {c["name"] for c in validators.export_checks(failed) if c["gate"] and not c["passed"]} == {
        "OBJ written", "engine package (Unreal Engine 5) and its import check"}
    assert not validators.export_checks({"formats": [], "blender": {}})[0]["passed"]           # nothing exported is not a pass


@blender
def test_export_writes_every_format_reads_it_back_and_goes_stale_with_its_texture(tmp_path, job_queue_inline):
    p, hd, uv = _uv_project(tmp_path)
    blocked = asyncio.run(runner.start(p["id"], "export"))
    assert blocked["state"] == S.BLOCKED and "approve a texture set" in blocked["history"][-1]["note"]     # the spec asks for textures
    t = asyncio.run(runner.start(p["id"], "texture", settings={"tex": 512}))
    runner.approve(t["outputs"][0])
    tex = store.version(t["outputs"][0])
    r = asyncio.run(runner.start(p["id"], "export", settings={"formats": list(providers.EXPORT_FORMATS), "preset": "unreal", "name": "Painted"}))
    assert r["state"] == S.WAITING, (r["state"], r.get("error"))
    v = store.version(r["outputs"][0])
    e = v["settings"]["export"]
    assert v["kind"] == "export" and set(v["inputs"]) == {hd["id"], tex["id"]} and e["source"]["kind"] == "texture_set"
    checks = store.validations(v["id"])[-1]["checks"]
    assert all(c["passed"] for c in checks if c["gate"]), checks
    assert sum(1 for c in checks if c["name"].endswith("read back matches the asset")) == 7
    src = e["blender"]["source"]
    maps = sorted(f["role"][4:] for f in tex["files"] if f["role"].startswith("map:"))      # this asset's PBR values are constants: no ORM map
    assert src["images"] == len(maps) and src["materials"] == 1 and not src["bones"]
    assert e["blender"]["reimport"]["glb"]["images"] == len(maps) and e["blender"]["reimport"]["stl"]["size_m"] == src["size_m"]   # STL back from mm
    assert e["engine_textures"] == ["T_Painted_BC.png", "T_Painted_N.png"] + (["T_Painted_ORM.png"] if "occlusion_roughness_metallic" in maps else [])
    roles = {f["role"] for f in v["files"]}
    assert {"mesh", "file:gltf", "file:fbx", "file:obj", "file:stl", "file:usd", "file:blend", "zip"} <= roles and "file:glb" not in roles
    # a new texture set makes the export stale (kept)
    t2 = asyncio.run(runner.start(p["id"], "texture", settings={"tex": 512, "normal": False}))
    runner.approve(t2["outputs"][0])
    assert "texture" in store.version(v["id"])["stale"] and store.intact(store.version(v["id"]))


@human
def test_export_of_a_rigged_animated_character_keeps_skeleton_and_clip(tmp_path, job_queue_inline, monkeypatch):
    p, hd = _character_project(tmp_path)
    rig = asyncio.run(runner.start(p["id"], "rig"))
    runner.approve(rig["outputs"][0])
    _stand_in_momask(monkeypatch)
    an = asyncio.run(runner.start(p["id"], "animation", settings={"prompt": "jumping jacks"}))
    runner.approve(an["outputs"][0])
    # the spec asks for textures; this test character has none, so the export is started with the gate overridden
    r = asyncio.run(runner.start(p["id"], "export", override=True, settings={"formats": ["glb", "fbx", "usd", "blend"], "preset": "unity"}))
    assert r["state"] == S.WAITING, (r["state"], r.get("error"))
    assert "gate overridden" in r["history"][1]["note"]
    v = store.version(r["outputs"][0])
    e = v["settings"]["export"]
    src = e["blender"]["source"]
    assert e["source"]["kind"] == "animation" and src["bones"] == 22 and src["skinned_meshes"] == 1 and src["clips"]
    for fmt in ("glb", "fbx", "usd", "blend"):
        got = e["blender"]["reimport"][fmt]
        assert got["bones"] == 22 and got["skinned_meshes"] == 1 and len(got["clips"]) == 1, (fmt, got)
    assert all(c["passed"] for c in store.validations(v["id"])[-1]["checks"] if c["gate"])
    # a static copy (a statue): the rest pose without skeleton or clip
    s = asyncio.run(runner.start(p["id"], "export", override=True, settings={"formats": ["glb"], "static": True}))
    sv = store.version(s["outputs"][0])
    assert sv["settings"]["export"]["static"] and sv["settings"]["export"]["blender"]["reimport"]["glb"]["bones"] == 0
    # an engine package with LODs and collision is for static meshes: refused for the rigged character
    bad = asyncio.run(runner.start(p["id"], "export", override=True, settings={"formats": ["fbx"], "engine": "unreal5"}))
    assert bad["state"] == S.RETRY and "static meshes" in bad["error"]


# ------------------------------------------------------------------ Batch 10, closing Test B: see-through holes, segmentation along the skeleton
def test_retopo_checks_refuse_see_through_holes():
    good = {"outline_min_all": 0.98, "surface_lost_max": 0.005, "spikes_max": 0.0, "holes_max": 0.001, "faces_total": 5000, "budget": 6000,
            "topology": "quad", "quad_ratio": 1.0, "dimensions_before_m": [1, 1, 1], "dimensions_after_m": [1, 1, 1]}
    assert all(c["passed"] for c in validators.retopo_checks(good) if c["gate"])
    holed = {c["name"] for c in validators.retopo_checks({**good, "holes_max": 0.0035}) if c["gate"] and not c["passed"]}
    assert holed == {"see-through holes (worst view)"}                     # a cape with tunnels: outline 98%, closed, still refused
    assert not any(c["name"].startswith("see-through") for c in validators.retopo_checks({k: v for k, v in good.items() if k != "holes_max"}))


@human
def test_character_segmentation_cuts_head_arms_legs_into_closed_parts(tmp_path):
    from app import blender as bl
    (tmp_path / "cfg.json").write_text("{}")
    src = _unrigged_human(tmp_path)
    src_x = (validators.inspect_file(src).get("self_intersections") or {}).get("share", 0)   # the mannequin's rings sit inside its limbs
    r = bl._run(["segment_body", str(src), str(tmp_path / "out"), str(tmp_path / "cfg.json")], 900)
    parts = {p["name"]: p for p in r["parts"]}
    assert set(parts) == {"torso", "head", "left_arm", "right_arm", "left_leg", "right_leg"}
    # the mannequin is built from separate overlapping pieces (a neck ring): a cut through overlapping shells cannot always be capped
    # cleanly, so at least 5 of the 6 parts are closed volumes and none has more than a few open edges
    assert sum(p["closed"] for p in parts.values()) >= 5, {n: (p["open_edges"], p["non_manifold_edges"]) for n, p in parts.items()}
    assert all(p["open_edges"] <= 4 for p in parts.values())
    assert parts["torso"]["area_share"] > max(p["area_share"] for n, p in parts.items() if n != "torso")
    assert abs(parts["left_arm"]["area_share"] - parts["right_arm"]["area_share"]) < 0.02           # a symmetric body: symmetric cuts
    assert abs(parts["left_leg"]["area_share"] - parts["right_leg"]["area_share"]) < 0.02
    rep = validators.inspect_file(tmp_path / "out" / "parts.glb")
    assert (rep.get("self_intersections") or {}).get("share", 1) <= src_x + 0.05, (src_x, rep.get("self_intersections"))   # the cuts add little
    assert {"parts.glb"} <= {f.name for f in (tmp_path / "out").iterdir()} and len(list((tmp_path / "out" / "parts").glob("*.glb"))) == 6
