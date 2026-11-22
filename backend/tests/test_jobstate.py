"""19 Nov 2026 fixes for 'reconstruction not completing / partial model shown': staged builds with atomic promotion, failed builds
never listed as models, a failed rebuild never replacing a good model, standard job phases, duplicate requests refused, the
generated mesh found again for recovery, deleted models shown as deleted, deletions logged, state kept across a restart."""
import asyncio
import json
import time
from pathlib import Path

import pytest

from app import config as C, db, jobs, main, refstudio, store


@pytest.fixture
def lib(tmp_path, monkeypatch):
    models = tmp_path / "3d-models"
    models.mkdir()
    monkeypatch.setattr(C, "MODELS3D", models)
    monkeypatch.setattr(C, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(jobs, "LOG_DIR", tmp_path / "logs" / "jobs")
    yield models
    for k in [k for k, j in jobs._jobs.items() if (j.get("params") or {}).get("_test")]:
        jobs._jobs.pop(k, None)


def staged_build(j: dict, name: str) -> Path:
    out = jobs.staging_root() / j["id"] / name
    (out / "source").mkdir(parents=True)
    (out / "model.glb").write_bytes(b"glTF" + b"0" * 2048)
    (out / "preview.png").write_bytes(b"\x89PNG" + b"0" * 2048)
    j["_build_dir"] = str(out)
    return out


def test_build_in_progress_is_never_a_model_and_promotion_is_one_rename(lib):
    j = jobs.new_job("model3d", {"name": "crate", "_test": True})
    out = staged_build(j, "crate")
    assert main.models3d() == []                                   # the library ignores the staging folder
    meta = {"name": "crate", "dir": str(out), "verify": {"triangles": 12}, "report": {"glb": str(out / "model.glb")}, "final_check": {"ok": True}}
    final, meta = jobs.promote(j, out, meta)
    assert final == lib / "crate" and final.is_dir() and not out.exists()
    rep = json.loads((final / "report.json").read_text(encoding="utf-8"))
    assert rep["dir"] == str(final) and rep["report"]["glb"] == str(final / "model.glb")   # paths point at the library folder
    assert [m["name"] for m in main.models3d()] == ["crate"]


def test_failed_build_is_parked_and_never_listed(lib):
    j = jobs.new_job("model3d", {"name": "broken", "_test": True})
    j["params"]["_resume"] = {"raw": str(staged_build(j, "broken") / "source" / "comfyui_original.glb")}
    dest = jobs.park_failed(j, "failed")
    assert dest == jobs.failed_root() / j["id"] / "broken" and dest.is_dir()
    assert j["params"]["_resume"]["raw"].startswith(str(dest))      # the checkpoint follows the files
    assert main.models3d() == []
    asyncio.run(jobs.finish(j, "error", error="Geometry check failed"))
    b = main.model_builds()
    assert any(f["job"] == j["id"] and f["kept_in"] == str(dest) for f in b["failed"])


def test_model_that_failed_its_final_check_is_not_listed_as_a_model(lib):
    d = lib / "old_failed"
    d.mkdir()
    (d / "model.glb").write_bytes(b"glTF")
    (d / "report.json").write_text(json.dumps({"verify": {"triangles": 3}, "final_check": {"ok": False, "problems": ["collapsed"]}}))
    assert main.models3d() == []
    assert any(f["name"] == "old_failed" for f in main.model_builds()["failed"])


def test_running_build_is_listed_as_processing(lib):
    j = jobs.new_job("model3d", {"name": "fan", "_test": True})
    asyncio.run(jobs.emit(j, status="running", stage=1, progress=0.3, message="Sampling step 3/12"))
    a = next(x for x in main.model_builds()["active"] if x["job"] == j["id"])
    assert a["phase"] == "Generating geometry" and a["stage"] == jobs.STAGES_3D[1] and a["heartbeat"] and a["progress"] == 0.3
    assert main.models3d() == []


def test_phases_follow_the_real_stage():
    def ph(stage, msg, status="running", kind="model3d", op=None):
        return jobs.phase({"status": status, "kind": kind, "params": {"op": op} if op else {}, "stages": jobs.STAGES_3D, "stage": stage, "message": msg})
    assert ph(0, "", "queued") == "Queued"
    assert ph(0, "Starting") == "Initialising"
    assert ph(0, "Demon is analysing and checking the reference image") == "Loading references"
    assert ph(1, "Preparing GPU for 3D generation") == "Preparing reconstruction"
    assert ph(1, "Sampling step 4/12") == "Generating geometry"
    assert ph(2, "3D Engine: geometry check, repair and export") == "Extracting mesh"
    assert ph(3, "3D Engine: rebuilding as clean quads (about 6,000 faces) and baking the textures") == "Optimising mesh"
    assert ph(4, "3D Engine: re-importing the exported GLB to verify it") == "Validating"
    assert ph(4, "x", "done") == "Completed" and ph(4, "x", "error") == "Failed" and ph(4, "x", "cancelled") == "Cancelled"
    assert jobs.phase({"status": "running", "kind": "refstudio", "params": {"op": "assemble"}, "stage": 1,
                       "stages": ["Find the parts in the views (Demon)", "Place parts and pack the atlas (3D Engine)", "Verify"],
                       "message": "3D Engine: placing 6 parts"}) == "Assembling model"


def test_the_same_build_is_never_queued_twice(lib):
    req = {"asset_id": "a1", "name": "fan", "budget": "medium", "_test": True}
    first = jobs.new_job("model3d", dict(req))
    with pytest.raises(jobs.DuplicateJob) as e:
        jobs.new_job("model3d", dict(req))
    assert e.value.job["id"] == first["id"]
    other = jobs.new_job("model3d", {**req, "name": "fan_b"})          # a different request is fine
    chat = [jobs.new_job("model3d", {**req, "message_id": m}) for m in ("m1", "m2")]   # each chat message is its own request
    assert len({other["id"], *[c["id"] for c in chat]}) == 3
    first["status"] = "done"
    assert jobs.new_job("model3d", dict(req))["id"] != first["id"]    # once it finished, asking again starts a new build


def test_enqueue_never_puts_one_job_in_the_queue_twice(lib):
    async def go():
        jobs._queue = asyncio.Queue()
        j = jobs.new_job("image", {"prompt": "x", "_test": True})
        await jobs.enqueue(j)
        await jobs.enqueue(j)
        return jobs._queue.qsize()
    assert asyncio.run(go()) == 1


def test_duplicate_request_answers_409(lib):
    from fastapi.testclient import TestClient
    c = TestClient(main.app)
    j = jobs.new_job("retopo3d", {"name": "fan", "budget": "low", "tex": 1024, "smooth": 2, "_test": True})
    r = main.app.exception_handlers[jobs.DuplicateJob]
    resp = asyncio.run(r(None, jobs.DuplicateJob(j)))
    assert resp.status_code == 409 and j["id"] in resp.body.decode()


def test_generated_mesh_is_found_by_the_logged_submit_time(lib, tmp_path, monkeypatch):
    out = tmp_path / "comfy_out"
    (out / "3d" / "godseye").mkdir(parents=True)
    monkeypatch.setattr(C, "COMFY_OUT", out)
    created = time.mktime((2026, 11, 19, 16, 0, 4, 0, 0, -1))
    j = {"id": "abc123", "kind": "model3d", "created": created, "params": {"name": "fan_base"}}
    jobs.LOG_DIR.mkdir(parents=True, exist_ok=True)
    (jobs.LOG_DIR / "abc123.log").write_text("16:00:04\tImage analysis (Demon)\tStarting\n"
                                             "16:00:21\t3D generation (Davency)\tSubmitting TRELLIS.2 + Pixal3D workflow\n", encoding="utf-8")
    sub = time.mktime((2026, 11, 19, 16, 0, 21, 0, 0, -1))
    (out / "3d" / "godseye" / f"m3d_{int(sub) - 600}_00001.glb").write_bytes(b"x")    # another build, ten minutes earlier
    assert jobs.find_raw(j) is None
    hit = out / "3d" / "godseye" / f"m3d_{int(sub) - 3}_00001.glb"
    hit.write_bytes(b"x")
    r = jobs.find_raw(j)
    assert r["path"] == str(hit) and "3 s apart" in r["how"]
    (out / "3d" / "godseye" / f"m3d_{int(sub) - 2}_00001.glb").write_bytes(b"x")      # two equally good matches: refuse to guess
    assert jobs.find_raw(j) is None
    j["params"]["_resume"] = {"raw": str(hit)}
    assert jobs.find_raw(j)["how"] == "the job's checkpoint copy"


def test_recover_rebuilds_a_deleted_model_from_its_mesh_without_generating(lib, tmp_path, monkeypatch):
    raw = tmp_path / "raw.glb"
    raw.write_bytes(b"glTF")
    old = jobs.new_job("model3d", {"asset_id": "a1", "name": "fan_hub", "views": "single", "studio_project": "p1", "_test": True})
    old.update(status="done", result={"model": {"name": "fan_hub", "analysis": {"object_type": "fan hub"}}})
    old["params"]["_resume"] = {"raw": str(raw), "tag": "m3d_1"}
    seen = []
    monkeypatch.setattr(jobs, "ON_RECOVER", [lambda o, n: seen.append((o["id"], n["id"]))])
    new = jobs.recover(old["id"])
    p = new["params"]
    assert p["name"] == "fan_hub" and p["recover_of"] == old["id"] and p["_resume"]["raw"] == str(raw) and p["_analysis"] == {"object_type": "fan hub"}
    assert seen == [(old["id"], new["id"])]
    (lib / "fan_hub").mkdir()
    (lib / "fan_hub" / "model.glb").write_bytes(b"glTF")
    new["status"] = "done"
    with pytest.raises(ValueError):    # it exists again: nothing to recover
        jobs.recover(old["id"])


def test_project_shows_a_deleted_model_as_deleted_not_done(lib):
    j = jobs.new_job("model3d", {"name": "fan_neck", "_test": True})
    j.update(status="done", result={"model": {"name": "fan_neck", "verify": {"triangles": 100}}})
    rows = refstudio.model_results({"models": [{"job": j["id"], "source": "part:fan_neck", "label": "part: fan neck"}]})
    assert rows[0]["status"] == "deleted" and rows[0]["deleted"] and "deleted from the 3D library" in rows[0]["error"]
    (lib / "fan_neck").mkdir()
    (lib / "fan_neck" / "model.glb").write_bytes(b"glTF")
    assert refstudio.model_results({"models": [{"job": j["id"], "source": "part:fan_neck"}]})[0]["status"] == "done"


def test_delete_is_logged_and_refused_while_a_rebuild_runs(lib):
    d = lib / "zz_delete_check"
    d.mkdir()
    (d / "model.glb").write_bytes(b"glTF")
    busy = jobs.new_job("retopo3d", {"name": "zz_delete_check", "_test": True})
    with pytest.raises(store.ModelInUse):
        store.delete_model3d("zz_delete_check")
    busy["status"] = "done"
    r = store.delete_model3d("zz_delete_check")
    assert r["ok"] and not d.exists()
    line = json.loads((C.DATA_ROOT / "logs" / "deletions.log").read_text(encoding="utf-8").splitlines()[-1])
    assert line["model"] == "zz_delete_check" and line["via"] == "api" and "time" in line


def test_failed_rebuild_keeps_the_current_model(lib, monkeypatch):
    out = lib / "crate"
    (out / "source").mkdir(parents=True)
    (out / "source" / "comfyui_original.glb").write_bytes(b"raw")
    (out / "model.glb").write_bytes(b"OLD" * 1000)
    (out / "preview.png").write_bytes(b"P" * 2000)
    (out / "report.json").write_text(json.dumps({"verify": {"triangles": 5}, "reference_materials": []}))

    async def fake_retopo(src, tmp, *a, **k):
        Path(tmp, "model.glb").write_bytes(b"NEW" * 1000)      # no thumbnail: the check must fail
        return {"textures": [], "dimensions_m": [1, 1, 1]}

    async def fake_verify(glb):
        return {"triangles": 10, "vertices": 10, "dimensions_m": [1, 1, 1], "health": {}}

    async def nothing(*a, **k):
        return None
    monkeypatch.setattr(jobs.blender, "retopo", fake_retopo)
    monkeypatch.setattr(jobs.blender, "verify", fake_verify)
    monkeypatch.setattr(jobs, "gpu_prepare", nothing)
    j = jobs.new_job("retopo3d", {"name": "crate", "budget": "low", "_test": True})
    with pytest.raises(RuntimeError, match="kept unchanged"):
        asyncio.run(jobs.run_retopo3d(j))
    assert (out / "model.glb").read_bytes() == b"OLD" * 1000          # the good model is untouched
    assert (jobs.failed_root() / j["id"] / "crate_rebuild" / "model.glb").read_bytes() == b"NEW" * 1000


def test_job_state_survives_a_restart(lib):
    j = jobs.new_job("model3d", {"name": "fan", "_test": True})
    j["started"] = time.time() - 30
    asyncio.run(jobs.emit(j, status="running", stage=2, progress=0.72, message="3D Engine: geometry check, repair and export"))
    d = db.get_job(j["id"])
    assert d["stage"] == 2 and d["phase"] == "Extracting mesh" and d["last_event"] and d["started"] and d["stages"] == jobs.STAGES_3D
    jobs._jobs.pop(j["id"])           # what a restart does: the in-memory job is gone, the database row stays
    jobs.interrupt_stale()
    d = db.get_job(j["id"])
    assert d["status"] == "error" and "stage 3/5 'Mesh processing (3D Engine)'" in d["error"] and "last report at" in d["error"]
    assert d["phase"] == "Failed"


def test_a_name_built_again_marks_the_earlier_entry_replaced(lib):
    first = jobs.new_job("refstudio", {"op": "assemble", "project": "p", "_test": True})
    first.update(status="done", result={"model": {"name": "fan_assembled", "verify": {"triangles": 100}}})
    second = jobs.new_job("refstudio", {"op": "assemble", "project": "p", "stretch": False, "_test": True})
    second.update(status="done", result={"model": {"name": "fan_assembled", "verify": {"triangles": 99}}})
    (lib / "fan_assembled").mkdir()
    (lib / "fan_assembled" / "model.glb").write_bytes(b"glTF")
    rows = refstudio.model_results({"models": [{"job": first["id"], "source": "assembly"}, {"job": second["id"], "source": "assembly"}]})
    assert [r["status"] for r in rows] == ["replaced", "done"] and rows[0]["replaced"]
