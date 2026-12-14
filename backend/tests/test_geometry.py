"""Redesign Batch 3: the Geometry workspace. Optimisation (clean-up and simplification as a new version, measured both ways), its
gates, the polygon presets, the automatic preset chain (approves only passing steps, stops at the first failure), and TRELLIS.2
without its texture branch. Blender tests are skipped when Blender is missing."""
import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from app import comfy, config as C, services
from app.pipeline import geometry, providers, runner, stages, states as S, store, validators
from app.services import find_blender

from test_pipeline import cube, write_glb

blender = pytest.mark.skipif(not find_blender(), reason="3D Engine (Blender) not installed")


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "SETTINGS_FILE", tmp_path / "settings.json")
    runner.AUTO_SUMMARY = False

    async def offline(deep=False):
        return {"state": "stopped"}
    monkeypatch.setattr(services, "comfy_status", offline)
    yield
    runner.AUTO_SUMMARY = True


# ------------------------------------------------------------------ TRELLIS.2 without its texture branch
def test_geometry_only_graph_saves_the_untextured_mesh_and_drops_the_texture_branch():
    full = comfy.build("3d", {}, 1, "x.png", "t")
    geo = comfy.build("3d", {"geometry_only": True}, 1, "x.png", "t")
    types = [n["type"] for n in geo["nodes"]]
    assert len(geo["nodes"]) < len(full["nodes"])
    for t in ("Trellis2TextureStage", "VaeDecodeTextureTrellis", "UnwrapMesh", "BakeTextureFromVoxel", "BakeNormalMapFromMesh",
              "BakeAmbientOcclusion", "ApplyTextureToMesh", "PaintMesh"):
        assert t not in types
    for t in ("Trellis2ShapeStage", "Trellis2UpsampleStage", "VaeDecodeShapeTrellis", "RemeshMesh", "DecimateMesh", "Save3DAdvanced"):
        assert t in types
    links = {l[0]: l for l in geo["links"]}
    for n in geo["nodes"]:                                  # every input still points at a link that exists
        for i in n.get("inputs") or []:
            assert i.get("link") is None or i["link"] in links, (n["id"], i["name"])
    save_in = next(i for i in next(n for n in geo["nodes"] if n["id"] == 285)["inputs"] if i["name"] == "mesh")
    assert links[save_in["link"]][1] == 238                 # MeshSmoothNormals after DecimateMesh
    assert "Trellis2TextureStage" in [n["type"] for n in full["nodes"]]   # the default graph is unchanged


def test_geometry_only_refuses_a_changed_template():
    wf = comfy.build("3d", {}, 1, "x.png", "t")
    next(n for n in wf["nodes"] if n["id"] == 238)["type"] = "SomethingElse"
    with pytest.raises(comfy.ComfyError, match="template changed"):
        comfy.geometry_only(wf)


def test_hd_mesh_passes_geometry_only_for_single_view(monkeypatch, tmp_path):
    from app import db, jobs
    from test_newmodel import picture
    made = {}

    def new_job(kind, params):
        made.update(params=params)
        return {"id": "j1", "kind": kind, "params": params, "status": "queued"}

    async def enqueue(j):
        return None
    monkeypatch.setattr(jobs, "new_job", new_job)
    monkeypatch.setattr(jobs, "enqueue", enqueue)
    p = store.create_project("Chest", category="prop", target="game")
    ref = asyncio.run(runner.start(p["id"], "reference", settings={"asset_id": picture(tmp_path)["id"]}))
    runner.approve(ref["outputs"][0], "test")
    asyncio.run(runner.start(p["id"], "hd_mesh", provider="local_hd", settings={"views": "single", "geometry_only": True}))
    assert made["params"]["geometry_only"] is True and made["params"]["views"] == "single"


# ------------------------------------------------------------------ optimise settings and gates
def test_optimise_presets_and_settings():
    cfg = providers.LocalOptimise.config({"preset": "balanced"})
    assert cfg["target_tris"] == 100_000 and cfg["ops"][-1] == "decimate" and "merge_by_distance" in cfg["ops"]
    assert providers.LocalOptimise.config({"preset": "original"}) == {"ops": providers.CLEANUP_OPS, "target_tris": None}
    assert providers.LocalOptimise.config({"preset": "low", "target_tris": 4000})["target_tris"] == 4000   # an edited preset wins
    with pytest.raises(ValueError, match="polygon target"):
        providers.LocalOptimise.config({"ops": ["decimate"]})
    with pytest.raises(ValueError, match="unknown operation"):
        providers.LocalOptimise.config({"ops": ["smooth_everything"]})
    with pytest.raises(ValueError, match="preset must be"):
        providers.LocalOptimise.config({"preset": "ultra"})
    assert providers.LocalOptimise.config({"ops": ["merge_by_distance"], "merge_mm": 500})["merge_mm"] == 50.0   # clamped


def _opt(**kw):
    base = {"ops": ["merge_by_distance", "decimate"], "size_m": 1.0, "dimensions_before_m": [1, 1, 1], "dimensions_after_m": [1, 1, 1],
            "triangles_before": 700000, "triangles_after": 99999, "target_triangles": 100000, "reduction": 0.857,
            "input_to_result_mm": {"p50": 0.02, "p95": 0.09, "max": 0.3}, "result_to_input_mm": {"p50": 0.02, "p95": 0.09, "max": 0.4},
            "surface_lost_share": 0.0, "steps": []}
    base.update(kw)
    return base


def test_optimise_checks_pass_a_good_decimation_and_refuse_lost_parts():
    good = validators.optimise_checks(_opt(), {"boundary_edges": 2, "non_manifold_edges": 0, "components": 1},
                                      {"boundary_edges": 2, "non_manifold_edges": 0, "components": 1})
    assert all(c["passed"] for c in good if c.get("gate", True))
    lost = validators.optimise_checks(_opt(surface_lost_share=0.0036), None, None)
    assert not next(c for c in lost if c["name"].startswith("parts lost"))["passed"]
    holes = validators.optimise_checks(_opt(), {"boundary_edges": 3, "non_manifold_edges": 0}, {"boundary_edges": 267, "non_manifold_edges": 0})
    assert not next(c for c in holes if c["name"] == "open edges not more than before")["passed"]
    moved = validators.optimise_checks(_opt(input_to_result_mm={"p95": 9.0, "max": 20}), None, None)
    assert not next(c for c in moved if c["name"].startswith("surface kept"))["passed"]        # 9 mm > 0.5% of 1 m
    voxel = validators.optimise_checks(_opt(ops=["voxel_remesh"], input_to_result_mm={"p95": 9.0, "max": 20},
                                            steps=[{"op": "voxel_remesh", "warning": "thin features gone"}]), None, None)
    assert next(c for c in voxel if c["name"].startswith("surface kept"))["passed"]          # a voxel remesh may move up to 1%
    assert any(c["name"] == "voxel_remesh warning" and not c.get("gate", True) for c in voxel)


def test_optimise_stage_is_optional_and_makes_geometry():
    st = stages.STAGES["optimise"]
    assert st.output == "optimised_mesh" and stages.GROUP["optimised_mesh"] == "geometry" and st.needs == ("geometry",)
    wf = {w["stage"]: w["required"] for w in stages.workflow({"target": "game"})}
    assert wf["optimise"] is False and list(wf).index("optimise") > list(wf).index("repair")


@blender
def test_optimise_file_on_a_real_mesh(tmp_path):
    v, t = cube(n=20)                                       # 20 x 20 quads per side = 4,800 triangles
    src = write_glb(tmp_path / "cube.glb", v, t)
    rep = validators.optimise_file(src, tmp_path / "out.glb",
                                   {"ops": ["merge_by_distance", "remove_degenerate", "remove_loose", "recalc_normals", "decimate"], "target_tris": 600})
    assert rep["triangles_before"] == 4800 and rep["triangles_after"] <= 600 * 1.03
    assert rep["input_to_result_mm"]["p95"] < 5 and rep["surface_lost_share"] == 0       # a flat-sided cube survives decimation
    assert [s["op"] for s in rep["steps"]] == ["merge_by_distance", "remove_degenerate", "remove_loose", "recalc_normals", "decimate"]
    assert (tmp_path / "out.glb").is_file()
    with pytest.raises(RuntimeError, match="unknown operation"):
        validators.optimise_file(src, tmp_path / "x.glb", {"ops": ["melt"]})


# ------------------------------------------------------------------ automatic preset chain
def _client():
    from app import main
    return TestClient(main.app, base_url="http://127.0.0.1:8700")


def test_auto_validates_steps_and_settings():
    p = store.create_project("Rock", category="prop", target="game")
    c = _client()
    assert c.post(f"/api/pipeline/projects/{p['id']}/geometry/auto", json={"steps": ["melt"]}).status_code == 400
    r = c.post(f"/api/pipeline/projects/{p['id']}/geometry/auto", json={"steps": ["optimise"], "optimise": {"ops": ["decimate"]}})
    assert r.status_code == 400 and "polygon target" in r.json()["detail"]
    assert c.post("/api/pipeline/projects/nope/geometry/auto", json={"steps": ["inspect"]}).status_code == 404


def test_auto_chain_approves_passing_steps_skips_needless_repair_and_stops_at_a_failure(monkeypatch):
    p = store.create_project("Rock", category="prop", target="game")
    pid = p["id"]
    runs = {"r_inspect": {"id": "r_inspect", "state": S.PASSED, "outputs": []},
            "r_optimise": {"id": "r_optimise", "state": S.WAITING, "outputs": ["v_opt"]},
            "r_uv": {"id": "r_uv", "state": S.RETRY, "outputs": [], "error": "validation failed: overlapping UV area"}}
    started, approved = [], []

    async def start(pid_, stage, **kw):
        started.append((stage, kw.get("settings")))
        return runs[f"r_{stage}"]
    monkeypatch.setattr(runner, "start", start)
    monkeypatch.setattr(runner, "approve", lambda vid, note="": approved.append((vid, note)))
    monkeypatch.setattr(store, "run", lambda rid: runs[rid])
    monkeypatch.setattr(store, "newest", lambda pid_, g: {"id": "v_hd"})
    monkeypatch.setattr(validators, "last_report", lambda vid: {"boundary_edges": 0, "non_manifold_edges": 0, "components": 1})
    real_version = store.version
    monkeypatch.setattr(store, "version", lambda vid: {"id": "v_opt", "kind": "optimised_mesh", "number": 1} if vid == "v_opt" else real_version(vid))
    asyncio.run(geometry._chain(pid, geometry.AutoReq(steps=["inspect", "repair", "optimise", "uv"], optimise={"preset": "balanced"})))
    assert [s for s, _ in started] == ["inspect", "optimise", "uv"]           # repair skipped: the inspection found nothing to repair
    assert started[1][1] == {"preset": "balanced"}
    assert approved == [("v_opt", "approved by the automatic geometry preset you started (every gate passed)")]   # never the failed UV
    st = store.project(pid)["state"]["geometry_auto"]
    assert st["status"] == "stopped" and "overlapping UV area" in st["error"]
    assert [d["step"] for d in st["done"]] == ["inspect", "repair", "optimise"]
