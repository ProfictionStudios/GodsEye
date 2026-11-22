"""RGB Mocap with several cameras: checkerboard calibration (OpenCV) and triangulation of MediaPipe's 2D landmarks into real 3D positions.

Calibration (stored in DATA_ROOT/mocap/calibrations/<id>.json, shared by all characters):
  each camera films the same printed checkerboard (moved around, seen by the cameras at the same time). Per camera: intrinsics and lens
  distortion (cv2.calibrateCamera); per camera pair with camera 0: the relative pose (cv2.stereoCalibrate with the intrinsics fixed) from the
  frames where both saw the board. Or: known camera matrices imported as JSON (a calibrated rig, a render).
Triangulation: per frame and joint, a weighted DLT over every camera that saw the joint (weight = visibility), reprojection error per joint as its
  confidence. The floor is the plane under the feet (fitted over the clip), up points to the head, the performer's first facing becomes -Y.
"""
from __future__ import annotations

import json
import math
import time
import uuid
from pathlib import Path

from .. import config as C

CAL_DIR = C.DATA_ROOT / "mocap" / "calibrations"


def _np():
    try:
        import cv2
        import numpy as np
    except ImportError as e:
        raise RuntimeError("OpenCV and NumPy are needed for several cameras: Settings > Dependencies > OpenCV + NumPy") from e
    return cv2, np


# ------------------------------------------------------------------ calibration
def board_points(cols: int, rows: int, square_m: float):
    _, np = _np()
    g = np.zeros((rows * cols, 3), np.float32)
    g[:, :2] = np.mgrid[0:cols, 0:rows].T.reshape(-1, 2) * square_m
    return g


def find_corners(gray, cols: int, rows: int):
    cv2, np = _np()
    ok, c = cv2.findChessboardCornersSB(gray, (cols, rows), flags=cv2.CALIB_CB_NORMALIZE_IMAGE | cv2.CALIB_CB_EXHAUSTIVE | cv2.CALIB_CB_ACCURACY)
    if not ok:
        ok, c = cv2.findChessboardCorners(gray, (cols, rows), flags=cv2.CALIB_CB_ADAPTIVE_THRESH | cv2.CALIB_CB_NORMALIZE_IMAGE)
        if ok:
            c = cv2.cornerSubPix(gray, c, (5, 5), (-1, -1), (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 40, 1e-3))
    return c.reshape(-1, 2).astype(np.float32) if ok else None


def video_frames(path: Path, step: int, offset: int = 0, max_frames: int = 400):
    cv2, _ = _np()
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise ValueError(f"cannot read {path.name}")
    i, n = 0, 0
    while n < max_frames:
        ok, f = cap.read()
        if not ok:
            break
        k = i - offset
        if k >= 0 and k % step == 0:
            yield k, f
            n += 1
        i += 1
    cap.release()


def calibrate(videos: list[Path], cols: int, rows: int, square_mm: float, offsets: list[int] | None = None, step: int = 5,
              progress=None) -> dict:
    """videos: one calibration video per camera, recorded at the same time; offsets: frames to skip at the start of each (sync)."""
    cv2, np = _np()
    if len(videos) < 2:
        raise ValueError("at least two cameras")
    obj = board_points(cols, rows, square_mm / 1000.0)
    offsets = offsets or [0] * len(videos)
    seen: list[dict[int, object]] = []
    sizes = []
    for ci, v in enumerate(videos):
        d = {}
        size = None
        for k, f in video_frames(v, step, offsets[ci]):
            g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
            size = g.shape[::-1]
            c = find_corners(g, cols, rows)
            if c is not None:
                d[k] = c
            if progress:
                progress(f"camera {ci + 1}: frame {k}, board found in {len(d)}")
        if size is None:
            raise ValueError(f"camera {ci + 1}: the video has no frames")
        seen.append(d)
        sizes.append(size)
    cams = []
    for ci, d in enumerate(seen):
        if len(d) < 6:
            raise ValueError(f"camera {ci + 1}: the board was found in only {len(d)} frames (need 6+). Move it slowly, fill the picture, "
                             f"check the inner-corner count ({cols} x {rows})")
        keys = sorted(d)[:: max(1, len(d) // 40)]   # at most ~40 views per camera
        # k3 fixed: with ordinary (not fisheye) lenses it only trades off against the focal length and makes distances less accurate
        rms, K, D, _, _ = cv2.calibrateCamera([obj] * len(keys), [d[k] for k in keys], sizes[ci], None, None, flags=cv2.CALIB_FIX_K3)
        cams.append({"K": K.tolist(), "D": D.reshape(-1).tolist(), "size": list(sizes[ci]), "rms_px": round(float(rms), 3), "views": len(keys),
                     "R": np.eye(3).tolist(), "t": [0.0, 0.0, 0.0]})
    for ci in range(1, len(cams)):
        both = sorted(set(seen[0]) & set(seen[ci]))
        if len(both) < 4:
            raise ValueError(f"cameras 1 and {ci + 1} saw the board at the same time in only {len(both)} frames (need 4+): check the sync offsets")
        both = both[:: max(1, len(both) // 40)]
        K0, D0, Ki, Di = (np.array(cams[0]["K"]), np.array(cams[0]["D"]), np.array(cams[ci]["K"]), np.array(cams[ci]["D"]))
        # refines both cameras' intrinsics with the shared views too (the pair constrains focal length better than one camera alone)
        rms, K0n, D0n, Kin, Din, R, T, _, _ = cv2.stereoCalibrate([obj] * len(both), [seen[0][k] for k in both], [seen[ci][k] for k in both],
                                                                K0, D0, Ki, Di, sizes[0], flags=cv2.CALIB_USE_INTRINSIC_GUESS | cv2.CALIB_FIX_K3)
        cams[ci]["K"], cams[ci]["D"] = Kin.tolist(), Din.reshape(-1).tolist()
        if ci == 1:
            cams[0]["K"], cams[0]["D"] = K0n.tolist(), D0n.reshape(-1).tolist()
        cams[ci]["R"], cams[ci]["t"] = R.tolist(), T.reshape(-1).tolist()
        cams[ci]["stereo_rms_px"], cams[ci]["shared_views"] = round(float(rms), 3), len(both)
        cams[ci]["baseline_m"] = round(float(np.linalg.norm(T)), 3)
    return save_calibration({"board": {"cols": cols, "rows": rows, "square_mm": square_mm}, "cameras": cams, "source": "checkerboard"})


def save_calibration(cal: dict) -> dict:
    cal = dict(cal)
    cal.setdefault("id", time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4])
    cal.setdefault("created", time.time())
    cal.setdefault("name", f"{len(cal['cameras'])} cameras {time.strftime('%d %b %H:%M')}")
    for c in cal["cameras"]:
        if len(c.get("K", [])) != 3 or len(c.get("R", [])) != 3 or len(c.get("t", [])) != 3:
            raise ValueError("each camera needs K (3x3), R (3x3) and t (3)")
        c.setdefault("D", [0.0] * 5)
    CAL_DIR.mkdir(parents=True, exist_ok=True)
    (CAL_DIR / f"{cal['id']}.json").write_text(json.dumps(cal, indent=1), encoding="utf-8")
    return cal


def list_calibrations() -> list[dict]:
    out = []
    if CAL_DIR.is_dir():
        for f in sorted(CAL_DIR.glob("*.json"), reverse=True):
            try:
                c = json.loads(f.read_text(encoding="utf-8"))
                out.append({"id": c["id"], "name": c.get("name"), "created": c.get("created"), "cameras": len(c["cameras"]), "source": c.get("source"),
                            "rms_px": [cam.get("rms_px") for cam in c["cameras"]], "baselines_m": [cam.get("baseline_m") for cam in c["cameras"]]})
            except (OSError, ValueError, KeyError):
                pass
    return out


def load_calibration(cid: str) -> dict:
    if not cid or any(c in cid for c in "/\\.:"):
        raise ValueError("bad calibration id")
    return json.loads((CAL_DIR / f"{cid}.json").read_text(encoding="utf-8"))


# ------------------------------------------------------------------ synchronisation
def auto_offsets(tracks: list[list], max_lag: int = 90) -> list[int]:
    """Per camera, the frame lag (vs camera 1) that best lines up the overall 2D motion speed (view-independent enough to sync on)."""
    def speed(tr):
        s = []
        for a, b in zip(tr, tr[1:]):
            if not a or not b:
                s.append(0.0)
                continue
            s.append(sum(math.hypot(p[0] - q[0], p[1] - q[1]) for p, q in zip(a, b) if p and q and p[2] > 0.5 and q[2] > 0.5))
        m = sum(s) / max(1, len(s))
        return [x - m for x in s]
    ref = speed(tracks[0])
    out = [0]
    for tr in tracks[1:]:
        sp = speed(tr)
        best, bl = -1e18, 0
        for lag in range(-max_lag, max_lag + 1):
            pairs = [(ref[i], sp[i + lag]) for i in range(len(ref)) if 0 <= i + lag < len(sp)]
            if len(pairs) < 10:
                continue
            c = sum(a * b for a, b in pairs) / math.sqrt(sum(a * a for a, _ in pairs) * sum(b * b for _, b in pairs) + 1e-12)
            if c > best:
                best, bl = c, lag
        out.append(bl)
    return out


# ------------------------------------------------------------------ triangulation
def triangulate(cal: dict, tracks: list[list], offsets: list[int] | None = None, min_vis: float = 0.3) -> tuple[list, dict]:
    """tracks[c][frame] = None or 33 x [u, v, visibility] (normalised image coordinates, MediaPipe order). Returns frames of 33 x [x, y, z, conf]
    in camera 1's frame (metres) and a report (reprojection error per joint, cameras used)."""
    cv2, np = _np()
    cams = cal["cameras"]
    if len(tracks) != len(cams):
        raise ValueError(f"the calibration has {len(cams)} cameras, {len(tracks)} tracks were given")
    offsets = offsets or [0] * len(cams)
    Ps, Ks, Ds, sizes = [], [], [], []
    for c in cams:
        K, R, t = np.array(c["K"], float), np.array(c["R"], float), np.array(c["t"], float).reshape(3, 1)
        Ps.append(np.hstack([R, t]))   # normalised camera (points are undistorted to normalised coordinates first)
        Ks.append(K)
        Ds.append(np.array(c.get("D") or [0] * 5, float))
        sizes.append(c.get("size") or [1, 1])
    n = min(len(tr) - off for tr, off in zip(tracks, offsets))
    out, reproj, used = [], [[] for _ in range(33)], [0] * (len(cams) + 1)
    for f in range(max(0, n)):
        obs = []
        for ci, tr in enumerate(tracks):
            fr = tr[f + offsets[ci]] if 0 <= f + offsets[ci] < len(tr) else None
            if not fr:
                obs.append(None)
                continue
            W, H = sizes[ci]
            px = np.array([[p[0] * W, p[1] * H] for p in fr], float).reshape(-1, 1, 2)
            und = cv2.undistortPoints(px, Ks[ci], Ds[ci]).reshape(-1, 2)
            obs.append((und, [p[2] for p in fr], px.reshape(-1, 2)))
        row = []
        for j in range(33):
            A, ws, who = [], [], []
            for ci, o in enumerate(obs):
                if o is None or o[1][j] < min_vis:
                    continue
                x, y = o[0][j]
                P = Ps[ci]
                w = o[1][j]
                A.append(w * (x * P[2] - P[0]))
                A.append(w * (y * P[2] - P[1]))
                ws.append(w)
                who.append(ci)
            if len(who) < 2:
                row.append(None)
                used[len(who)] += 1
                continue
            _, _, Vt = np.linalg.svd(np.array(A))
            X = Vt[-1]
            if abs(X[3]) < 1e-12:
                row.append(None)
                continue
            X = X[:3] / X[3]
            errs = []
            for ci in who:   # reprojection error in pixels
                c = cams[ci]
                p, _ = cv2.projectPoints(X.reshape(1, 3), cv2.Rodrigues(np.array(c["R"], float))[0], np.array(c["t"], float), Ks[ci], Ds[ci])
                errs.append(float(np.linalg.norm(p.reshape(2) - obs[ci][2][j])))
            e = sum(errs) / len(errs)
            reproj[j].append(e)
            used[len(who) if len(who) <= len(cams) else len(cams)] += 1
            conf = (sum(ws) / len(ws)) * math.exp(-e / 15.0)
            row.append([float(X[0]), float(X[1]), float(X[2]), round(conf, 4)])
        out.append(row if any(p is not None for p in row) else None)
    rep = {"frames": len(out), "offsets": offsets, "reprojection_px": [round(sum(r) / len(r), 2) if r else None for r in reproj],
           "mean_reprojection_px": round(sum(sum(r) for r in reproj) / max(1, sum(len(r) for r in reproj)), 2),
           "points_by_camera_count": {str(k): v for k, v in enumerate(used) if v}}
    return out, rep


def to_world(frames33: list, fps: float) -> tuple[dict, dict]:
    """Camera-1 coordinates (x right, y down, z forward) -> canonical absolute track: floor = plane fitted under the feet (z = 0), up towards the
    head, the performer's first facing turned to -Y, centred on the first hip position."""
    _, np = _np()
    from .motion import MP33, JOINTS
    ups = []
    for fr in frames33:
        if fr and fr[11] and fr[12] and fr[23] and fr[24]:
            sm = np.mean([fr[11][:3], fr[12][:3]], axis=0)
            hm = np.mean([fr[23][:3], fr[24][:3]], axis=0)
            ups.append((sm - hm) / max(1e-9, np.linalg.norm(sm - hm)))
    if len(ups) < 3:
        raise ValueError("the torso was triangulated in fewer than 3 frames: check the calibration, the sync and that every camera sees the person")
    up = np.mean(ups, axis=0)
    up /= np.linalg.norm(up)
    feet = []   # per frame, the foot point lowest along the torso's mean up direction
    for fr in frames33:
        pts = [np.array(fr[i][:3]) for i in (27, 28, 29, 30, 31, 32) if fr and fr[i]]
        if pts:
            feet.append(min(pts, key=lambda p: float(np.dot(p, up))))
    floor_pts = np.array(feet) if len(feet) >= 3 else None
    if floor_pts is not None:   # a plane through the lowest foot points, normal close to the mean torso direction
        c = floor_pts.mean(axis=0)
        _, _, vt = np.linalg.svd(floor_pts - c)
        nrm = vt[2]
        if np.dot(nrm, up) < 0:
            nrm = -nrm
        if np.dot(nrm, up) > 0.8:   # trust the plane only when the feet spread over the floor; else keep the torso's mean direction
            up = nrm
    first = next(fr for fr in frames33 if fr and fr[23] and fr[24] and fr[11] and fr[12])
    hm0 = np.mean([first[23][:3], first[24][:3]], axis=0)
    lr = np.array(first[23][:3]) - np.array(first[24][:3])   # performer's right -> left
    lr -= up * np.dot(lr, up)
    lr /= np.linalg.norm(lr)
    back = np.cross(up, lr)   # z cross x = y (the back): the performer faces -back
    Rm = np.vstack([lr, back, up])   # rows: world X, Y, Z in camera coordinates
    ground = min(float(np.dot(np.array(p) - hm0, up)) for p in feet) if feet else -0.9
    frames = []
    for fr in frames33:
        if not fr:
            frames.append([None] * len(JOINTS))
            continue
        row = []
        for j in JOINTS:
            ix = MP33[j]
            pts = [fr[i] for i in (ix if isinstance(ix, tuple) else (ix,))]
            if any(p is None for p in pts):
                row.append(None)
                continue
            p = np.mean([q[:3] for q in pts], axis=0) - hm0
            w = Rm @ p
            row.append([float(w[0]), float(w[1]), float(w[2] - ground), min(q[3] for q in pts)])
        frames.append(row)
    return {"joints": JOINTS, "fps": float(fps), "root": "absolute", "frames": frames}, {"up_from": "feet plane" if floor_pts is not None else "torso",
                                                                                          "floor_offset_m": round(-ground, 3)}
