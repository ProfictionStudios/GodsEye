"""Export Studio: request rules, engine names, texture packing (the engine checks themselves run end to end)."""
import asyncio
import json

import pytest
from PIL import Image

from app import config as C, exportstudio, jobs, refstudio


@pytest.fixture
def model(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "MODELS3D", tmp_path / "models")
    d = tmp_path / "models" / "test_crate"
    (d / "textures").mkdir(parents=True)
    (d / "model.blend").write_bytes(b"BLENDER")
    Image.new("RGB", (64, 64), (200, 100, 50)).save(d / "textures" / "base_color.png")
    Image.new("RGB", (64, 64), (128, 200, 255)).save(d / "textures" / "normal.png")
    Image.new("RGB", (64, 64), (255, 128, 0)).save(d / "textures" / "occlusion_roughness_metallic.png")
    (d / "report.json").write_text(json.dumps({"name": "test_crate"}), encoding="utf-8")

    async def no_enqueue(j):
        pass
    monkeypatch.setattr(jobs, "enqueue", no_enqueue)
    return d


def test_engine_names():
    assert exportstudio.engine_name("vintage_desk_fan_assembled") == "VintageDeskFanAssembled"
    assert exportstudio.engine_name("m5test_single") == "M5testSingle"


def test_request_rules(model, monkeypatch):
    monkeypatch.setattr(exportstudio, "unreal_editor", lambda: None)
    with pytest.raises(ValueError, match="target"):
        asyncio.run(exportstudio.start("test_crate", {"target": "godot"}))
    with pytest.raises(ValueError, match="fewer triangles"):
        asyncio.run(exportstudio.start("test_crate", {"target": "none", "lods": [50, 60]}))
    with pytest.raises(ValueError, match="texture size"):
        asyncio.run(exportstudio.start("test_crate", {"target": "none", "tex": 3000}))
    with pytest.raises(ValueError, match="not installed"):     # an Unreal check that cannot run is refused, not faked
        asyncio.run(exportstudio.start("test_crate", {"target": "unreal5"}))
    j = asyncio.run(exportstudio.start("test_crate", {"target": "unreal5", "validate": False, "formats": ["glb", "usd", "max"]}))
    assert j["params"]["formats"] == ["glb", "usd"] and j["params"]["lods"] == [0.5, 0.25, 0.12] and j["stages"] == exportstudio.STAGES
    with pytest.raises(ValueError, match="model.blend"):
        asyncio.run(exportstudio.start("nope", {"target": "none"}))


def test_orm_with_baked_ao(model, tmp_path):
    ao = tmp_path / "ao.png"
    Image.new("L", (32, 32), 128).save(ao)
    orm = exportstudio._orm(model, 16, ao)
    r, g, b = orm.getpixel((3, 3))
    assert orm.size == (16, 16) and abs(r - 128) <= 1 and g == 128 and b == 0     # occlusion x baked AO, roughness / metallic kept
    assert exportstudio._orm(model, 16, None).getpixel((0, 0)) == (255, 128, 0)


def test_part_box_from_two_views():
    # a 1000 px picture with the object filling x 300-700, y 100-900 (800 px tall = 1 unit)
    obj = (300, 100, 700, 900)
    # a part in the top-right of the front picture (the object's LEFT side, +X) and at the front in the right view (image right = -Y)
    b = refstudio.part_box([600, 100, 700, 300], (1000, 1000), obj, [600, 100, 700, 300], (1000, 1000), obj)
    x0, x1, y0, y1, z0, z1, guessed = b
    assert (round(x0, 3), round(x1, 3)) == (0.125, 0.25)            # +X: the object's left
    assert (round(y0, 3), round(y1, 3)) == (-0.25, -0.125)          # -Y: the front
    assert (round(z0, 3), round(z1, 3)) == (0.75, 1.0) and not guessed
    # not found in the right view: depth = its own width, centred
    b = refstudio.part_box([400, 700, 600, 900], (1000, 1000), obj)
    assert b[6] and round(b[2], 3) == -0.125 and round(b[3], 3) == 0.125 and round(b[4], 3) == 0.0


def test_export_results_list_no_fake_ai_models():
    """The Task Manager lists the AI models a task used from 'model' / 'engine' keys: an export must not show up as using
    the 3D model's name or Unreal's version string."""
    from app import main
    res = {"export": {"model_name": "vintage_desk_fan", "validation": {"unreal": {"engine_version": "5.8.3-58210709+++UE5+Release-5.8"}}}}
    assert main._models_used(res) == []


def test_assembly_needs_two_part_meshes(tmp_path, monkeypatch):
    monkeypatch.setattr(refstudio, "ROOT", tmp_path / "rs")
    d = refstudio.create({"prompt": "a fan"})
    with pytest.raises(ValueError, match="two part meshes"):
        asyncio.run(refstudio.start_assemble(d["id"], {}))


def test_real_size_comparison_does_not_reward_a_fragment():
    """A small leftover piece of the model must not score well just because it is stretched to the reference's height
    (19 Nov 2026: two fragments scored 67% that way)."""
    from PIL import Image, ImageDraw
    ref = Image.new("L", (400, 400), 0)
    ImageDraw.Draw(ref).rectangle((150, 50, 250, 350), fill=255)            # the view: a tall object
    whole = Image.new("L", (512, 512), 0)
    ImageDraw.Draw(whole).rectangle((206, 106, 306, 406), fill=255)         # the model's full outline inside its frame
    frame = [206, 106, 307, 407]
    frag = Image.new("L", (512, 512), 0)
    ImageDraw.Draw(frag).rectangle((206, 106, 231, 181), fill=255)          # a small piece with the object's proportions survived
    good, _ = refstudio.overlap_framed(whole, frame, ref, "front")
    bad, _ = refstudio.overlap_framed(frag, frame, ref, "front")
    old_bad, _ = refstudio.overlap(frag, ref)                                # the old method stretched the fragment
    assert good > 0.95 and bad < 0.1 and old_bad > 0.9      # the old method called the small piece a near-perfect match
    v = refstudio.verdict(round(100 * bad), {k: {"iou": bad} for k in ("front", "back", "left", "right")})
    assert v["status"] == "needs improvement" and set(v["weak_views"]) == {"front", "back", "left", "right"}


def test_model_detail_route_and_game_ready_gate(tmp_path, monkeypatch):
    """GET /api/3d/{name} must answer with the model and its GAME READY verdict (a decorator once ended up on the wrong function)."""
    from fastapi.testclient import TestClient
    from app import main
    monkeypatch.setattr(C, "MODELS3D", tmp_path / "models")
    d = tmp_path / "models" / "m1"
    d.mkdir(parents=True)
    (d / "model.glb").write_bytes(b"glTF" + b"0" * 2000)
    iso = {"kind": "surface regions of one shell", "closed_parts": 0, "total_parts": 2, "note": "holes",
           "parts": [{"name": "a", "non_manifold_edges": 0}, {"name": "b", "non_manifold_edges": 0}]}
    rep = {"name": "m1", "retopo": {"uv_texture_checks": {"verdict": "ok"}}, "final_check": {"ok": True, "problems": []},
           "verify": {"health": {"nonfinite_vertices": 0, "degenerate_objects": [], "isolation": iso}}}
    (d / "report.json").write_text(json.dumps(rep), encoding="utf-8")
    r = TestClient(main.app).get("/api/3d/m1", headers={"host": "127.0.0.1:8700"})
    assert r.status_code == 200, r.text
    g = r.json()["game_ready"]
    assert g["status"] == "needs_improvement" and any("surface regions" in f for f in g["failed"])
    iso.update(kind="independent closed parts", closed_parts=2)
    (d / "report.json").write_text(json.dumps(rep), encoding="utf-8")
    assert TestClient(main.app).get("/api/3d/m1", headers={"host": "127.0.0.1:8700"}).json()["game_ready"]["status"] == "game_ready"
