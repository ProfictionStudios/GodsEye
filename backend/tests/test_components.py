"""Whole object first, then components (21 Nov 2026): the 3D Engine cuts ONE mesh into named components from view boxes, and every
component keeps its place. Known answer: a box with a smaller box on top. Skipped when Blender is not installed."""
import pytest

from app import blender
from app.services import find_blender

pytestmark = pytest.mark.skipif(not find_blender(), reason="3D Engine (Blender) not installed")


def test_split_into_components_keeps_each_part_in_place(tmp_path):
    rep = blender._run(["selftest_components", str(tmp_path)], 600)
    assert not rep["missing"], rep
    parts = {p["name"]: p for p in rep["parts"]}
    assert set(parts) == {"base", "top"}, parts
    assert parts["base"]["z_min"] == pytest.approx(0.0, abs=1e-3) and parts["base"]["z_max"] <= 1.0 + 1e-3     # the lower box only
    assert parts["top"]["z_min"] >= 1.0 - 1e-3 and parts["top"]["z_max"] == pytest.approx(1.5, abs=1e-3)       # the upper box only
    share = {c["name"]: c["area_share"] for c in rep["components"]}
    assert 0.15 <= share["top"] <= 0.30, share          # 1.5 of 7.5 by area, plus the contact patch under the upper box
