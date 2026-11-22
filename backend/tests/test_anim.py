"""Mesh2Motion Studio / RGB Mocap: character analysis, deformation test (good and deliberately broken rig) and T/A-pose conversion, in headless
Blender on Mesh2Motion's CC0 human (vendor/mesh2motion-app). Slow (each Blender run takes a few seconds); skipped without Blender or the asset."""
from pathlib import Path

import pytest

from app import services
from app.anim import characters as CH

HUMAN = Path(__file__).resolve().parents[2] / "vendor" / "mesh2motion-app" / "static" / "assets" / "human" / "model.glb"
pytestmark = pytest.mark.skipif(not (services.find_blender() and HUMAN.is_file()), reason="needs Blender and the Mesh2Motion human asset")


def test_analyse_human():
    a = CH.run_blender("analyse", HUMAN)
    assert a["ok"] and a["rigged"] and a["skeleton"]["bones"] > 20
    assert a["pose"]["type"] == "T-pose"
    assert a["skin"]["bound"] and a["skin"]["coverage"] > 0.95 and a["skin"]["not_normalised"] == 0


def test_good_rig_deforms_cleanly():
    d = CH.run_blender("deform", HUMAN)
    assert d["ran"] == 6 and d["ok"], d["tests"]


def test_broken_weights_are_caught(tmp_path):
    broken = tmp_path / "broken.glb"
    assert CH.run_blender("_break", HUMAN, extra=[str(broken)])["moved_vertices"] > 50
    d = CH.run_blender("deform", broken)
    assert not d["ok"]
    bad = {t["test"]: t for t in d["tests"] if not t.get("ok", True)}
    assert "head_turn" in bad and any("wrong bone influence" in p for p in bad["head_turn"]["problems"])
    assert "leg_raise" in bad


def test_t_to_a_and_back(tmp_path):
    a, t = tmp_path / "a.glb", tmp_path / "t.glb"
    r = CH.run_blender("topose", HUMAN, extra=["A", str(a)])
    assert r["ok"] and r["after"]["type"] == "A-pose" and abs(r["after"]["deg"] - 45) < 1.5
    assert CH.run_blender("analyse", a)["pose"]["type"] == "A-pose"
    assert CH.run_blender("deform", a)["ok"]
    r = CH.run_blender("topose", a, extra=["T", str(t)])
    assert r["ok"] and abs(r["after"]["deg"]) < 1.5
