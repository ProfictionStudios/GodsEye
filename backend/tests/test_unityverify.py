"""The Unity check's verdict (from what Unity reports) and how it picks an editor + pipeline version from your own projects."""
import copy, json

from app import unityverify as U

GOOD = {"unity": {
    "ok": True, "fbx_found": True, "script_found": True,
    "hierarchy": [{"path": "", "rot": [0, 0, 0], "scale": [1, 1, 1]}, {"path": "m_LOD0/lid", "rot": [0, 0, 0], "scale": [1, 1, 1]}],
    "lod_group": [{"height": 0.45, "renderers": ["lid", "base"]}, {"height": 0.18, "renderers": ["m_LOD1"]}, {"height": 0.04, "renderers": ["m_LOD2"]}],
    "colliders": [{"name": "UCX_m_00", "convex": True, "triangles": 120}],
    "renderers": [{"name": "lid", "materials": ["m_URP_Lit"]}, {"name": "base", "materials": ["m_URP_Lit"]}],
    "materials": [{"name": "m_URP_Lit", "shader": "Universal Render Pipeline/Lit",
                   "textures": ["_BaseMap=a", "_MetallicGlossMap=b", "_OcclusionMap=c", "_BumpMap=d"]}],
    "textures": [{"path": "x/m_BaseColor.png", "type": "Default", "srgb": True}, {"path": "x/m_Normal.png", "type": "NormalMap", "srgb": False}],
    "lod0_min": [-0.5, 0.0, -0.2], "lod0_max": [0.4, 1.0, 0.3], "lod0_front_vertex": [-0.1, 0.5, 0.3]},
    "log_errors": [], "compile_errors": []}
SUMMARY = {"pipeline": "URP", "parts": 2, "collision_pieces": 1, "bbox_blender": [[-0.4, -0.3, 0.0], [0.5, 0.2, 1.0]], "front_vertex_blender": [0.1, -0.3, 0.5]}


def test_a_correct_import_passes():
    v = U.verdict(GOOD, SUMMARY)
    assert v["verdict"] == "ok", v["reasons"]
    assert any("bounds match" in n for n in v["notes"]) and any("not mirrored" in n for n in v["notes"])


def test_problems_are_named():
    bad = copy.deepcopy(GOOD)
    bad["unity"]["hierarchy"][1]["rot"] = [270, 0, 0]                       # the classic Blender -> Unity -90 X
    bad["unity"]["colliders"][0]["convex"] = False
    bad["unity"]["textures"][1]["type"] = "Default"
    bad["unity"]["lod0_max"] = [0.4, 100.0, 0.3]                             # scale 100
    r = " | ".join(U.verdict(bad, SUMMARY)["reasons"])
    assert "rotation" in r and "not convex" in r and "normal map" in r and "bounds" in r


def test_missing_result_and_skips():
    assert U.verdict({"unity": None}, SUMMARY)["verdict"] == "failed"
    assert U.verdict({"skipped": "no editor"}, SUMMARY)["verdict"] == "skipped"


def test_combos_come_from_your_projects(tmp_path, monkeypatch):
    hub = tmp_path / "Hub"
    for v in ("6000.6.4f1", "6000.4.12f1"):
        (hub / v / "Editor").mkdir(parents=True)
        (hub / v / "Editor" / "Unity.exe").write_bytes(b"")
    projects = {}
    for i, (ver, pkg, pv) in enumerate([("6000.6.4f1", "com.unity.render-pipelines.universal", "17.6.0"),
                                         ("6000.4.12f1", "com.unity.render-pipelines.high-definition", "17.4.0"),
                                         ("2021.3.0f1", "com.unity.render-pipelines.universal", "12.1.0")]):   # editor not installed: ignored
        p = tmp_path / f"p{i}"
        (p / "Packages").mkdir(parents=True)
        (p / "Packages" / "manifest.json").write_text(json.dumps({"dependencies": {pkg: pv}}))
        projects[str(p)] = {"path": str(p), "version": ver, "title": f"p{i}"}
    pj = tmp_path / "projects-v1.json"
    pj.write_text(json.dumps({"data": projects}))
    monkeypatch.setattr(U, "HUB_EDITORS", [hub])
    monkeypatch.setattr(U, "PROJECTS_JSON", pj)
    c = U.combos()
    assert c["urp"]["editor"] == "6000.6.4f1" and c["urp"]["version"] == "17.6.0"
    assert c["hdrp"]["editor"] == "6000.4.12f1" and c["hdrp"]["version"] == "17.4.0"
