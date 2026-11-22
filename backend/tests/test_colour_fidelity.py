"""Colour fidelity inside the real 3D Engine (Blender, headless), 21 Nov 2026: the base colour bake must copy the authored colour exactly,
also on metallic surfaces (the old DIFFUSE/COLOR bake returned base x (1 - metallic): black at metallic 1), and the colour preview must
render and leave every material and the world as they were. Skipped when Blender is not installed."""
import pytest

from app import blender
from app.services import find_blender

pytestmark = pytest.mark.skipif(not find_blender(), reason="3D Engine (Blender) not installed")


def test_base_colour_bake_and_preview(tmp_path):
    rep = blender._run(["selftest_colour", str(tmp_path)], 600)
    exp = rep["expected"]
    for k in ("metallic_1", "metallic_0"):
        r = rep[k]
        assert all(abs(a - b) < 0.01 for a, b in zip(r["baked"], exp)), (k, r["baked"], exp)
        assert r["material_restored"] and r["emission_nodes_left"] == 0, r
    pv = rep["preview"]
    assert pv["written"] and pv["engine_restored"] and pv["world_restored"] and pv["specular_restored"], pv
    assert pv["preview_worlds_left"] == 0, pv
    mc = rep["metal_check"]
    assert max(mc["black_hair"]["base_after"]) < 0.02 and mc["black_hair"]["metallic_after"] == 0.0, mc["black_hair"]   # black plastic, not teal
    assert all(abs(x - 0.93) < 0.01 for x in mc["silver"]["base_after"]) and mc["silver"]["metallic_after"] == 1.0, mc["silver"]   # real metal kept
