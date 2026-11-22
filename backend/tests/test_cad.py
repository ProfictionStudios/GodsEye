"""CAD Studio: spec rules, versions that never replace a valid model with an invalid one, and (when FreeCAD is installed) a real build,
validation and STEP / STL export read back."""
import json

import pytest


@pytest.fixture
def cad_root(tmp_path, monkeypatch):
    from app.cad import projects as PR
    monkeypatch.setattr(PR, "ROOT", tmp_path / "cad")
    return tmp_path / "cad"


def test_expressions_become_freecad_bindings():
    from app.cad import spec as S
    sp = S.normalise({"name": "x", "parameters": {"base_length": {"value": 100}, "inset": {"value": "=base_length/10"}},
                      "components": [{"name": "A", "features": [{"op": "box", "length": "=base_length", "width": 20, "height": "=inset * 2"},
                                                                 {"op": "hole", "positions": [["=base_length/2 - inset", 0]], "diameter": 6}]}]})
    f0, f1 = sp["components"][0]["features"]
    assert sp["parameters"]["inset"]["value"] == 10
    assert f0["length"] == {"value": 100.0, "expr": "Params.base_length"} and f0["height"] == {"value": 20.0, "expr": "Params.inset * 2"}
    assert f1["positions"][0][0] == {"value": 40.0, "expr": "Params.base_length/2 - Params.inset"}
    assert f0["id"] == "Box001" and f1["id"] == "Hole002"
    new = S.set_params(sp, {"base_length": 200})
    assert new["components"][0]["features"][0]["length"]["value"] == 200 and new["components"][0]["features"][1]["positions"][0][0]["value"] == 90


@pytest.mark.parametrize("bad, msg", [
    ({"components": []}, "no components"),
    ({"components": [{"name": "A", "features": [{"op": "teleport"}]}]}, "unknown operation"),
    ({"parameters": {"t": {"value": 1}}, "components": [{"name": "A", "features": [{"op": "box"}]}]}, "not allowed"),
    ({"components": [{"name": "A", "features": [{"op": "box", "length": "=nope*2"}]}]}, "unknown parameter"),
    ({"components": [{"name": "A", "features": [{"op": "pad"}]}]}, "needs a profile"),
    ({"components": [{"name": "A", "features": [{"op": "box"}]}, {"name": "A", "features": [{"op": "box"}]}]}, "two components"),
    ({"components": [{"name": "A", "features": [{"op": "box", "length": "=__import__('os')"}]}]}, "unsupported expression"),
])
def test_invalid_specs_are_refused_with_the_reason(bad, msg):
    from app.cad import spec as S
    with pytest.raises(S.SpecError, match=msg):
        S.normalise(bad)


def test_ai_json_is_found_in_a_reply():
    from app.cad import spec as S
    assert S.extract_json("Here:\n```json\n{\"name\": \"a\", \"components\": []}\n```")["name"] == "a"
    assert S.extract_json(S.EXAMPLE)["components"][0]["name"] == "Bracket"
    with pytest.raises(S.SpecError):
        S.extract_json("no json at all")


def test_an_invalid_rebuild_never_replaces_the_valid_model(cad_root, monkeypatch):
    from app.cad import kernel as K, projects as PR, service as SV, spec as S
    ok = {"ok": True, "errors": [], "warnings": [], "tree": [], "validation": {"status": "valid solids", "closed_solids": True, "issues": [], "components": {"A": {}}},
          "view": {"components": []}}
    bad = {"ok": True, "errors": [], "warnings": [], "tree": [], "validation": {"status": "not valid", "closed_solids": False, "issues": ["A: 2 solids"], "components": {"A": {}}},
           "view": {"components": []}}
    failed = {"ok": False, "errors": ["A / Fillet001: radius too large"], "warnings": []}
    seq = iter([ok, bad, failed])
    monkeypatch.setattr(K, "run_freecad", lambda job, timeout=600: json.loads(json.dumps(next(seq))))
    p = PR.create("t", "a box", [], "mm", "auto")
    spec = S.extract_json(S.EXAMPLE)
    assert SV.generate(p, spec, "v1")["current"] == 1
    r2 = SV.generate(PR.load(p["id"]), spec, "v2")
    assert r2["current"] == 1 and not r2["version"]["became_current"]       # not valid: v1 stays
    r3 = SV.generate(PR.load(p["id"]), spec, "v3")
    assert r3["current"] == 1 and r3["version"]["status"] == "failed"
    pr = PR.load(p["id"])
    assert [v["status"] for v in pr["versions"]] == ["valid solids", "not valid", "failed"] and pr["current"] == 1
    assert (cad_root / p["id"] / "v002" / "spec.json").is_file()            # every version is kept and viewable


requires_freecad = pytest.mark.skipif(not __import__("app.cad.kernel", fromlist=["x"]).freecad_exe(), reason="FreeCAD is not installed")


@requires_freecad
def test_real_freecad_build_validation_and_exports(tmp_path):
    from app.cad import kernel as K, spec as S
    sp = S.normalise(S.extract_json(S.EXAMPLE))
    r = K.run_freecad({"op": "build", "spec": sp, "out": str(tmp_path / "v")})
    assert r["ok"], r["errors"]
    feats = [f["type"] for f in r["tree"][0]["features"]]
    assert feats == ["PartDesign::AdditiveBox", "PartDesign::AdditiveBox", "PartDesign::Pocket", "PartDesign::Fillet"]
    c = r["validation"]["components"]["Bracket"]
    assert r["validation"]["closed_solids"] and c["solids"] == 1 and c["open_edges"] == 0 and c["bop_check"] == "ok"
    assert c["bbox_mm"] == [100.0, 60.0, 68.0]
    e = K.run_freecad({"op": "export", "fcstd": r["fcstd"], "settings": {"dest": str(tmp_path / "x"), "name": "b", "formats": ["step", "stl"],
                                                                          "step_schema": "AP242", "units": "mm"}})
    step = next(f for f in e["files"] if f["format"] == "step")
    stl = next(f for f in e["files"] if f["format"] == "stl")
    assert step["check"]["solids"] == 1 and step["check"]["volume_match"] and step["check"]["header_schema"].startswith("AP242")
    assert stl["check"]["watertight"] and stl["check"]["facets"] > 100
    # a parameter change rebuilds every dependent feature
    r2 = K.run_freecad({"op": "build", "spec": S.set_params(sp, {"base_length": 150, "thickness": 10}), "out": str(tmp_path / "v2")})
    assert r2["validation"]["components"]["Bracket"]["bbox_mm"][:1] == [150.0] and r2["validation"]["components"]["Bracket"]["bbox_mm"][2] == 70.0
