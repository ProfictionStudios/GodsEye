"""RGB Mocap tracks: MediaPipe conversion, gap filling, zero-lag smoothing, single-camera depth refinement (against a ground-truth animation),
root motion from the image, and the Blender retarget round trip (sample an animation -> track -> retarget -> sample again).

Fixture: Mesh2Motion's CC0 mannequin doing the CC0 "jumping-jacks" animation, rendered from the front in Blender and tracked with MediaPipe Pose
(heavy, 1.2.2) in God's Eye's RGB Mocap page; the ground truth is the same animation sampled from the skeleton."""
import json
import math
from pathlib import Path

import pytest

from app import services
from app.anim import characters as CH
from app.anim import motion as M

FIX = Path(__file__).parent / "fixtures"
HUMAN = Path(__file__).resolve().parents[2] / "vendor" / "mesh2motion-app" / "static" / "assets" / "human"
SEG = [("l_shoulder", "l_elbow"), ("l_elbow", "l_wrist"), ("r_shoulder", "r_elbow"), ("r_elbow", "r_wrist"), ("l_hip", "l_knee"), ("l_knee", "l_ankle"),
       ("r_hip", "r_knee"), ("r_knee", "r_ankle"), ("HM", "SM"), ("r_hip", "l_hip"), ("r_shoulder", "l_shoulder")]


def _p(fr, ix, n):
    if n in ("HM", "SM"):
        a, b = _p(fr, ix, "l_hip" if n == "HM" else "l_shoulder"), _p(fr, ix, "r_hip" if n == "HM" else "r_shoulder")
        return [(a[i] + b[i]) / 2 for i in range(3)]
    return fr[ix[n]][:3]


def _angle_error(track, gt):
    ix, gi = {j: i for i, j in enumerate(track["joints"])}, {j: i for i, j in enumerate(gt["joints"])}
    errs = []
    for k, fr in enumerate(track["frames"]):
        g = gt["frames"][k % (len(gt["frames"]) - 1)]
        for a, b in SEG:
            u = [y - x for x, y in zip(_p(fr, ix, a), _p(fr, ix, b))]
            v = [y - x for x, y in zip(_p(g, gi, a), _p(g, gi, b))]
            c = sum(x * y for x, y in zip(u, v)) / (math.hypot(*u) * math.hypot(*v))
            errs.append(math.degrees(math.acos(max(-1.0, min(1.0, c)))))
    return sum(errs) / len(errs)


def test_from_mediapipe_axes():
    w = [[[0.0, 0.0, 0.0, 1.0]] * 33]
    w[0] = [list(p) for p in w[0]]
    w[0][15] = [0.5, -0.3, -0.2, 0.9]   # left wrist: to the image's right, up, towards the camera
    t = M.from_mediapipe(w, None, None, 30)
    p = t["frames"][0][t["joints"].index("l_wrist")]
    assert p == [0.5, -0.2, 0.3, 0.9]   # Blender: +X = performer's left, -Y = towards the camera, +Z up


def test_gap_fill_and_smoothing():
    track = {"joints": ["l_hip"], "fps": 30, "frames": [[[0, 0, i * 0.01 + (0.02 if i % 2 else 0), 1]] if i not in (5, 6) else [None] for i in range(40)]}
    t, rep = M.clean(track, smooth=0.7)
    assert rep["joints"]["l_hip"]["gaps_filled"] == 1 and all(f[0] is not None for f in t["frames"])
    jit = lambda fr: sum(abs(fr[i + 1][0][2] - 2 * fr[i][0][2] + fr[i - 1][0][2]) for i in range(1, len(fr) - 1))
    assert jit(t["frames"]) < 0.5 * jit([f if f[0] else [[0, 0, 0, 1]] for f in track["frames"]])


def test_depth_refinement_beats_the_model_alone():
    track = json.loads((FIX / "mocap_jumping_jacks_face.json").read_text())
    gt = json.loads((FIX / "mocap_jumping_jacks_gt.json").read_text())
    clean, rep = M.clean(track, smooth=0.5)
    assert rep["frames_with_person"] >= 0.8 * len(track["frames"])   # 78 of 91: the gaps are filled
    raw_err = _angle_error(clean, gt)
    ref, _ = M.refine_depth(clean)
    ref_err = _angle_error(ref, gt)
    assert ref_err < 12.0 and ref_err < 0.75 * raw_err, (raw_err, ref_err)


def test_root_from_image_is_an_estimate():
    track = json.loads((FIX / "mocap_jumping_jacks_face.json").read_text())
    offs, rep = M.root_from_image(M.clean(track, smooth=0.5)[0], 50)
    assert offs and len(offs) == len(track["frames"]) and rep["root_motion"] == "estimated from one camera"
    assert max(abs(o[0]) for o in offs if o) < 0.3   # jumping jacks in place: little sideways drift
    assert 2.0 < rep["median_distance_m"] < 9.0


@pytest.mark.skipif(not (services.find_blender() and (HUMAN / "model.glb").is_file()), reason="needs Blender and the Mesh2Motion human")
def test_retarget_round_trip(tmp_path):
    """An animation sampled from the skeleton, retargeted back onto the same skeleton, reproduces the joint positions."""
    model, anim = HUMAN / "model.glb", HUMAN / "animations" / "walk.glb"
    gtg = tmp_path / "gt.glb"
    import subprocess
    script = tmp_path / "merge.py"
    script.write_text(
        "import bpy, sys\na = sys.argv[sys.argv.index('--') + 1:]\nbpy.ops.wm.read_factory_settings(use_empty=True)\n"
        "bpy.ops.import_scene.gltf(filepath=a[0])\narm = max([o for o in bpy.context.scene.objects if o.type == 'ARMATURE'], key=lambda o: len(o.data.bones))\n"
        "[bpy.data.actions.remove(x) for x in list(bpy.data.actions)]\nb = set(bpy.context.scene.objects)\nbpy.ops.import_scene.gltf(filepath=a[1])\n"
        "[bpy.data.objects.remove(o) for o in set(bpy.context.scene.objects) - b]\nact = bpy.data.actions[0]; act.name = 'GT'\n"
        "ad = arm.animation_data or arm.animation_data_create(); ad.action = act\n"
        "ad.action_slot = act.slots[0] if hasattr(ad, 'action_slot') and act.slots else None\n"
        "bpy.ops.export_scene.gltf(filepath=a[2], export_format='GLB', export_animations=True)\n")
    subprocess.run([services.find_blender()["exe"], "-b", "--factory-startup", "--python", str(script), "--", str(model), str(anim), str(gtg)],
                   capture_output=True, timeout=300, creationflags=0x08000000)
    tr = tmp_path / "t.json"
    assert CH.run_blender("sample", gtg, extra=[str(tr), "GT"], script="blender_mocap.py")["ok"]
    (tmp_path / "o.json").write_text(json.dumps({"name": "rt"}))
    out = tmp_path / "rt.glb"
    r = CH.run_blender("apply", model, extra=[str(tr), str(out), str(tmp_path / "o.json")], script="blender_mocap.py")
    assert r["ok"], r.get("error")
    tr2 = tmp_path / "t2.json"
    assert CH.run_blender("sample", out, extra=[str(tr2), "rt"], script="blender_mocap.py")["ok"]
    A, B = json.loads(tr.read_text()), json.loads(tr2.read_text())
    ia, ib = {j: i for i, j in enumerate(A["joints"])}, {j: i for i, j in enumerate(B["joints"])}
    errs = [math.dist(fa[ia[j]][:3], fb[ib[j]][:3]) for fa, fb in zip(A["frames"], B["frames"]) for j in A["joints"] if j in ib]
    assert len(A["frames"]) == len(B["frames"])
    assert sum(errs) / len(errs) < 0.04, sum(errs) / len(errs)   # metres; legs are exact, the spine bend is inferred


@pytest.mark.skipif(not (services.find_blender() and (HUMAN / "model.glb").is_file()), reason="needs Blender and the Mesh2Motion human")
def test_bone_map_finds_the_human_roles():
    r = CH.run_blender("map", HUMAN / "model.glb", script="blender_mocap.py")
    assert r["ok"] and not r["missing_required"]
    assert r["auto"]["l_thigh"] and r["auto"]["head"]
