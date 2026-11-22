"""Parts + exports inside the real 3D Engine (Blender, headless): a two-material grid must split into exactly two parts with a tiny
loose speck merged into one of them, pivots at each part's centre, and every export (GLB/FBX/OBJ/STL, LODs, collision, Unity FBX,
model.blend, edge and UV lists) written. Skipped when Blender is not installed."""
import pytest

from app import blender
from app.services import find_blender

pytestmark = pytest.mark.skipif(not find_blender(), reason="3D Engine (Blender) not installed")


def test_parts_and_exports(tmp_path):
    rep = blender._run(["selftest", str(tmp_path)], 600)
    assert rep["parts"] == 2, rep
    assert all(abs(s - 0.5) < 0.02 for s in rep["shares"]), rep["shares"]       # left / right halves, the speck joined one of them
    assert set(rep["names"]) == {"left_half", "right_half"}
    assert rep["pivots_centred"]
    for f in ("model.glb", "model.fbx", "model.obj", "model.stl", "model_unity.fbx", "model.blend", "edges.bin", "uv_edges.bin",
              "lods/model_LOD1.glb", "lods/model_LOD2.fbx", "collision/model_collision.glb", "collision/model_collision.fbx", "parts_front.png"):
        assert f in rep["files"], f
    l0, l1, l2 = rep["lods"]
    assert l0 > l1 > l2 > 0
    assert rep["collision"]["pieces"] >= 1 and all(t <= 236 for t in rep["collision"]["triangles"])
    assert [n for _off, n in rep["part_edges"]] and all(n > 0 for _off, n in rep["uv_edges"])
    assert not [w for w in rep["warnings"] if "failed" in w], rep["warnings"]


def test_edit_mode_renames_moves_and_scales(tmp_path):
    out = tmp_path / "m"
    blender._run(["selftest", str(out)], 600)
    import asyncio, json
    ed = asyncio.run(blender.edit(str(out / "model.blend"), str(tmp_path / "e"), {
        "rename": {"left_half": "Left Wing"}, "transforms": {"right_half": {"position": [0.25, 0.3, 0.0], "quaternion": [0, 0, 0, 1], "scale": [1, 1, 1]}},
        "height_m": 2.0, "root_pivot": "bottom"}, "selftest"))
    names = {p["name"]: p for p in ed["parts"]}
    assert "left_wing" in names and names["left_wing"]["display"] == "Left Wing"
    assert abs(ed["dimensions_m"][2] - 2.0) < 1e-3                                # real height applied to every part
    assert min(p["bbox_min"][1] for p in ed["parts"]) == pytest.approx(0.0, abs=1e-4)   # origin back at the bottom
    assert any("renamed" in a for a in ed["edits_applied"]) and any("scaled" in a for a in ed["edits_applied"])


def test_touching_parts_with_one_name_merge(tmp_path):
    out = tmp_path / "m"
    blender._run(["selftest", str(out)], 600)
    import asyncio
    ed = asyncio.run(blender.edit(str(out / "model.blend"), str(tmp_path / "e"), {
        "merge_touching": [["left_half", "right_half"]], "rename": {"left_half": "panel"}, "materials": {"left_half": "steel"}}, "selftest"))
    assert len(ed["parts"]) == 1 and ed["parts"][0]["name"] == "panel" and ed["parts"][0]["material"] == "steel"
    assert any(a.startswith("merged right_half") for a in ed["edits_applied"])
