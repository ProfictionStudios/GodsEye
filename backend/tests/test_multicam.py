"""Several cameras: checkerboard calibration from videos of synthetic board views (known cameras), triangulation of projected joints, and
conversion to a floor-aligned world track."""
import json
import math
from pathlib import Path

import pytest

cv2 = pytest.importorskip("cv2")
np = pytest.importorskip("numpy")

from app.anim import multicam as MC  # noqa: E402

FIX = Path(__file__).parent / "fixtures"
W, H = 1280, 720
K = np.array([[900.0, 0, 640], [0, 900.0, 360], [0, 0, 1]])
COLS, ROWS, SQ = 9, 6, 0.04


def rot(ax, deg):
    return cv2.Rodrigues(np.array(ax, float) * math.radians(deg))[0]


# camera 2: 0.9 m to the right of camera 1 and 0.1 m back, turned 25 degrees towards the middle
R2 = rot([0, 1, 0], 25)
T2 = -R2 @ np.array([0.9, 0.0, -0.1])   # x2 = R2 x1 + T2


def board_texture(S=60, margin=40):
    tex = np.full(((ROWS + 1) * S + 2 * margin, (COLS + 1) * S + 2 * margin), 255, np.uint8)
    for j in range(ROWS + 1):
        for i in range(COLS + 1):
            if (i + j) % 2 == 0:
                tex[margin + j * S: margin + (j + 1) * S, margin + i * S: margin + (i + 1) * S] = 0
    A = np.array([[SQ / S, 0, -(margin + S) * SQ / S], [0, SQ / S, -(margin + S) * SQ / S], [0, 0, 1]])
    return tex, A


def render(Rb, tb, Rc, tc, tex, A):
    Rw, tw = Rc @ Rb, Rc @ tb + tc   # board -> camera
    Hm = K @ np.column_stack([Rw[:, 0], Rw[:, 1], tw]) @ A
    img = cv2.warpPerspective(tex, Hm, (W, H), borderValue=128)
    return cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)


@pytest.fixture(scope="module")
def calibration(tmp_path_factory):
    d = tmp_path_factory.mktemp("cal")
    mp = pytest.MonkeyPatch()
    mp.setattr(MC, "CAL_DIR", d / "calibrations")   # never the real data folder
    tex, A = board_texture()
    rng = np.random.default_rng(3)
    vids = [cv2.VideoWriter(str(d / f"cam{c}.avi"), cv2.VideoWriter_fourcc(*"MJPG"), 10, (W, H)) for c in (1, 2)]
    for k in range(36):
        Rb = rot(rng.uniform(-1, 1, 3), rng.uniform(5, 35))
        tb = np.array([rng.uniform(-0.45, 0.2), rng.uniform(-0.25, 0.1), rng.uniform(1.3, 2.3)])
        vids[0].write(render(Rb, tb, np.eye(3), np.zeros(3), tex, A))
        vids[1].write(render(Rb, tb, R2, T2, tex, A))
    for v in vids:
        v.release()
    yield MC.calibrate([d / "cam1.avi", d / "cam2.avi"], COLS, ROWS, SQ * 1000, step=1)
    mp.undo()


def test_calibration_recovers_the_cameras(calibration):
    c1, c2 = calibration["cameras"]
    for c in (c1, c2):
        Kc = np.array(c["K"])
        assert abs(Kc[0, 0] - 900) / 900 < 0.02 and abs(Kc[1, 1] - 900) / 900 < 0.02
        assert c["rms_px"] < 1.0
    dR = np.array(c2["R"]) @ R2.T
    ang = math.degrees(math.acos(max(-1, min(1, (np.trace(dR) - 1) / 2))))
    assert ang < 0.5
    assert np.linalg.norm(np.array(c2["t"]) - T2) < 0.015   # metres (measured: 0.5 cm with both cameras refined together)
    assert abs(c2["baseline_m"] - np.linalg.norm(T2)) < 0.02
    assert any(x["id"] == calibration["id"] for x in MC.list_calibrations())


def _mp33_from_track(fr, joints):
    """Ground-truth joints -> a 33-landmark list (only the landmarks the ground truth has)."""
    ix = {j: i for i, j in enumerate(joints)}
    m = {11: "l_shoulder", 12: "r_shoulder", 13: "l_elbow", 14: "r_elbow", 15: "l_wrist", 16: "r_wrist", 23: "l_hip", 24: "r_hip", 25: "l_knee",
         26: "r_knee", 27: "l_ankle", 28: "r_ankle", 31: "l_toe", 32: "r_toe"}
    return [fr[ix[m[i]]][:3] if i in m and m[i] in ix else None for i in range(33)]


def test_triangulation_and_world_track():
    gt = json.loads((FIX / "mocap_jumping_jacks_gt.json").read_text())
    # place the performer 3.2 m in front of camera 1 (Blender world: Z up, facing -Y -> camera: x right, y down, z forward)
    to_cam = lambda p: np.array([-p[0], -p[2] + 1.0, 3.2 + p[1]])   # the performer faces the camera: their left is the image's right
    cal = {"cameras": [{"K": K.tolist(), "D": [0] * 5, "R": np.eye(3).tolist(), "t": [0, 0, 0], "size": [W, H]},
                       {"K": K.tolist(), "D": [0] * 5, "R": R2.tolist(), "t": T2.tolist(), "size": [W, H]}]}
    rng = np.random.default_rng(7)
    tracks, truth = [[], []], []
    for fr in gt["frames"]:
        pts = _mp33_from_track(fr, gt["joints"])
        cam_pts = [to_cam(p) if p is not None else None for p in pts]
        truth.append(cam_pts)
        for ci, (R, t) in enumerate(((np.eye(3), np.zeros(3)), (R2, T2))):
            row = []
            for p in cam_pts:
                if p is None:
                    row.append([0, 0, 0.0])
                    continue
                q = K @ (R @ p + t)
                u, v = q[0] / q[2] + rng.normal(0, 1.0), q[1] / q[2] + rng.normal(0, 1.0)   # 1 px noise
                row.append([u / W, v / H, 0.95])
            tracks[ci].append(row)
    frames, rep = MC.triangulate(cal, tracks)
    errs = [np.linalg.norm(np.array(frames[f][j][:3]) - truth[f][j]) for f in range(len(frames)) for j in range(33) if truth[f][j] is not None]
    assert np.mean(errs) < 0.025, np.mean(errs)   # 1 px noise, 3.2 m away, 0.92 m baseline: depth error ~ Z^2 / (f B) = 1.2 cm per pixel
    assert rep["mean_reprojection_px"] < 2.0
    world, info = MC.to_world(frames, 24)
    ix = {j: i for i, j in enumerate(world["joints"])}
    f0 = world["frames"][0]
    assert f0[ix["l_hip"]][0] > f0[ix["r_hip"]][0]                       # the performer's left is +X
    assert min(f0[ix[j]][2] for j in ("l_ankle", "r_ankle", "l_toe", "r_toe")) < 0.12   # feet near the floor (z = 0)
    assert f0[ix["l_shoulder"]][2] > 1.0                                   # shoulders well above the floor


def test_auto_offsets_finds_a_lag():
    rng = np.random.default_rng(1)
    base = [[[0.5 + 0.1 * math.sin(i * 0.3 + j), 0.5 + 0.1 * math.cos(i * 0.21 + j), 0.9] for j in range(33)] for i in range(120)]
    lagged = [None] * 7 + base[:-7]
    assert MC.auto_offsets([base, lagged], max_lag=20) == [0, 7]
