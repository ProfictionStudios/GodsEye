"""Motion tracks for RGB Mocap Studio: captured from a video, a webcam or several calibrated cameras, or generated from text. Stored per
character (characters/<id>/motions/<motion id>/) and retargeted onto the character's skeleton in Blender (blender_mocap.py).

Canonical track (what the retargeter reads):
  joints  names (see JOINTS)
  frames  [[ [x, y, z, conf] | None per joint ] per frame]   metres, Blender axes: Z up, the performer facing -Y
  root    "hip_centered" (one camera: MediaPipe's world landmarks are measured from the hips) or "absolute" (several cameras, text to motion:
          real positions, floor at z = 0)
  image   one camera only: [[u, v, conf] per joint] per frame (0..1 of the frame) and image_size [w, h]; used to estimate root motion
"""
from __future__ import annotations

import json
import math
import shutil
import tempfile
import time
import uuid
from pathlib import Path

from . import characters as CH

JOINTS = ["l_hip", "r_hip", "l_shoulder", "r_shoulder", "l_elbow", "r_elbow", "l_wrist", "r_wrist", "l_hand", "r_hand", "l_knee", "r_knee",
          "l_ankle", "r_ankle", "l_heel", "r_heel", "l_toe", "r_toe", "nose", "l_eye", "r_eye", "l_ear", "r_ear", "mouth"]
# MediaPipe Pose's 33 landmarks -> joints (a pair = the midpoint). MediaPipe's left / right are the person's own.
MP33 = {"nose": 0, "l_eye": 2, "r_eye": 5, "l_ear": 7, "r_ear": 8, "mouth": (9, 10), "l_shoulder": 11, "r_shoulder": 12, "l_elbow": 13,
        "r_elbow": 14, "l_wrist": 15, "r_wrist": 16, "l_hand": (17, 19), "r_hand": (18, 20), "l_hip": 23, "r_hip": 24, "l_knee": 25, "r_knee": 26,
        "l_ankle": 27, "r_ankle": 28, "l_heel": 29, "r_heel": 30, "l_toe": 31, "r_toe": 32}
# HumanML3D / SMPL 22 joints (MoMask output) -> joints
SMPL22 = {"pelvis": 0, "l_hip": 1, "r_hip": 2, "spine": 3, "l_knee": 4, "r_knee": 5, "spine2": 6, "l_ankle": 7, "r_ankle": 8, "chest": 9,
          "l_toe": 10, "r_toe": 11, "neck": 12, "l_collar": 13, "r_collar": 14, "head": 15, "l_shoulder": 16, "r_shoulder": 17, "l_elbow": 18,
          "r_elbow": 19, "l_wrist": 20, "r_wrist": 21}


# ------------------------------------------------------------------ conversions
def _pick(lms, ix, dims):
    if isinstance(ix, tuple):
        a, b = lms[ix[0]], lms[ix[1]]
        if a is None or b is None:
            return None
        return [(a[i] + b[i]) / 2 for i in range(dims)] + [min(_conf(a, dims), _conf(b, dims))]
    a = lms[ix]
    return None if a is None else list(a[:dims]) + [_conf(a, dims)]


def _conf(a, dims):
    vals = [v for v in a[dims:dims + 2] if v is not None]   # visibility, presence
    return float(min(vals)) if vals else 1.0


def from_mediapipe(world: list, image: list | None = None, image_size=None, fps: float = 30.0) -> dict:
    """world: per frame None (nobody found) or 33 x [x, y, z, visibility(, presence)] world landmarks (metres, y down, z towards the camera
    negative); image: the same frames' normalised image landmarks [u, v, visibility(, presence)]."""
    frames, img = [], []
    for k, w in enumerate(world):
        if not w or len(w) < 33:
            frames.append([None] * len(JOINTS))
            img.append([None] * len(JOINTS))
            continue
        row = []
        for j in JOINTS:
            p = _pick(w, MP33[j], 3)
            row.append(None if p is None else [p[0], p[2], -p[1], p[3]])   # MediaPipe (x right, y down, z to camera) -> Blender
        frames.append(row)
        im = image[k] if image and k < len(image) else None
        img.append([_pick_img(im, MP33[j]) if im else None for j in JOINTS])
    t = {"joints": JOINTS, "fps": float(fps), "root": "hip_centered", "frames": frames}
    if image:
        t["image"], t["image_size"] = img, list(image_size or [1, 1])
    return t


def _pick_img(lms, ix):
    p = _pick(lms, ix, 2)
    return None if p is None else [p[0], p[1], p[2]]


def from_smpl22(positions: list, fps: float = 20.0) -> dict:
    """positions: frames x 22 x [x, y, z] (HumanML3D / SMPL: Y up, the body facing +Z, +X the body's left) -> absolute canonical track."""
    names = list(SMPL22)
    frames = [[[p[i][0], -p[i][2], p[i][1], 1.0] for i in range(22)] for p in positions]
    return {"joints": names, "fps": float(fps), "root": "absolute", "frames": frames}


# ------------------------------------------------------------------ cleaning
class OneEuro:
    """One Euro filter (Casiez et al. 2012): smooths jitter at low speed, follows fast moves with little lag."""
    def __init__(self, freq, min_cutoff=1.0, beta=0.4, d_cutoff=1.0):
        self.f, self.mc, self.b, self.dc = freq, min_cutoff, beta, d_cutoff
        self.x = self.dx = None

    def _a(self, c):
        tau = 1.0 / (2 * math.pi * c)
        return 1.0 / (1.0 + tau * self.f)

    def __call__(self, x):
        if self.x is None:
            self.x, self.dx = x, 0.0
            return x
        dx = (x - self.x) * self.f
        self.dx = self._a(self.dc) * dx + (1 - self._a(self.dc)) * self.dx
        a = self._a(self.mc + self.b * abs(self.dx))
        self.x = a * x + (1 - a) * self.x
        return self.x


def _series_fill(vals: list, max_gap: int):
    """Linear interpolation over gaps of at most max_gap frames; longer gaps hold the nearest value. Returns (filled, short, long gaps)."""
    n = len(vals)
    out = list(vals)
    known = [i for i, v in enumerate(vals) if v is not None]
    if not known:
        return out, 0, 0
    short = long_ = 0
    for i in range(known[0]):
        out[i] = vals[known[0]]
    for i in range(known[-1] + 1, n):
        out[i] = vals[known[-1]]
    for a, b in zip(known, known[1:]):
        gap = b - a - 1
        if gap <= 0:
            continue
        if gap <= max_gap:
            short += 1
            for i in range(a + 1, b):
                w = (i - a) / (b - a)
                out[i] = [vals[a][d] * (1 - w) + vals[b][d] * w for d in range(len(vals[a]))]
        else:
            long_ += 1
            for i in range(a + 1, b):
                out[i] = vals[a] if i - a <= b - i else vals[b]
    return out, short, long_


def _smooth(series: list, fps: float, strength: float):
    """Zero-lag One Euro: forward and backward passes averaged. strength 0 = raw, 1 = heavy."""
    if strength <= 0 or len(series) < 3:
        return series
    mc = 4.0 * (1 - strength) + 0.25
    dims = len(series[0])
    out = [list(v) for v in series]
    for d in range(dims):
        if d == dims - 1 and dims in (3, 4):
            continue   # the last value is the confidence: not smoothed
        f = OneEuro(fps, mc, 0.4)
        fw = [f(v[d]) for v in series]
        f = OneEuro(fps, mc, 0.4)
        bw = [f(v[d]) for v in reversed(series)][::-1]
        for i in range(len(series)):
            out[i][d] = (fw[i] + bw[i]) / 2
    return out


def clean(track: dict, smooth: float = 0.5, max_gap_s: float = 0.5, min_conf: float = 0.3) -> tuple[dict, dict]:
    """Drops low-confidence points, fills short gaps, smooths without lag. Returns the cleaned track and a report."""
    fps = float(track.get("fps") or 30)
    n, J = len(track["frames"]), track["joints"]
    max_gap = max(1, int(max_gap_s * fps))
    t = dict(track)
    rep = {"frames": n, "fps": fps, "seconds": round(max(0, n - 1) / fps, 2), "smoothing": smooth, "joints": {}}
    detected = sum(1 for f in track["frames"] if any(p is not None for p in f))
    rep["frames_with_person"] = detected
    cols = []
    for k, j in enumerate(J):
        raw = [f[k] if f[k] is not None and (f[k][3] if len(f[k]) > 3 else 1) >= min_conf else None for f in track["frames"]]
        confs = [f[k][3] for f in track["frames"] if f[k] is not None and len(f[k]) > 3]
        filled, short, long_ = _series_fill(raw, max_gap)
        if all(v is None for v in filled):
            cols.append([None] * n)
            rep["joints"][j] = {"confidence": 0.0, "missing": True}
            continue
        cols.append(_smooth(filled, fps, smooth))
        rep["joints"][j] = {"confidence": round(sum(confs) / len(confs), 3) if confs else 0.0, "low_conf_frames": sum(1 for v in raw if v is None),
                            "gaps_filled": short, "long_gaps_held": long_}
    t["frames"] = [[cols[k][i] for k in range(len(J))] for i in range(n)]
    if track.get("image"):
        icols = []
        for k in range(len(J)):
            raw = [f[k] if f and f[k] is not None and f[k][2] >= min_conf else None for f in track["image"]]
            filled, _, _ = _series_fill(raw, max_gap)
            icols.append(_smooth([v if v is None else v[:2] + [v[2]] for v in filled], fps, smooth) if any(v is not None for v in filled) else filled)
        t["image"] = [[icols[k][i] for k in range(len(J))] for i in range(n)]
    confs = [v["confidence"] for v in rep["joints"].values()]
    rep["confidence"] = round(sum(confs) / len(confs), 3) if confs else 0.0
    rep["low_confidence_joints"] = [j for j, v in rep["joints"].items() if v["confidence"] < 0.5]
    return t, rep


# ------------------------------------------------------------------ one camera: depth from the image and bone lengths
BONES = [("HM", "l_hip"), ("HM", "r_hip"), ("HM", "SM"), ("SM", "l_shoulder"), ("SM", "r_shoulder"), ("SM", "nose"), ("nose", "l_eye"), ("nose", "r_eye"),
         ("nose", "mouth"), ("l_eye", "l_ear"), ("r_eye", "r_ear")]
for _s in "lr":
    BONES += [(f"{_s}_shoulder", f"{_s}_elbow"), (f"{_s}_elbow", f"{_s}_wrist"), (f"{_s}_wrist", f"{_s}_hand"), (f"{_s}_hip", f"{_s}_knee"),
              (f"{_s}_knee", f"{_s}_ankle"), (f"{_s}_ankle", f"{_s}_heel"), (f"{_s}_ankle", f"{_s}_toe")]


def _pt(row, J, n):
    if n in ("HM", "SM"):
        a, b = _pt(row, J, "l_hip" if n == "HM" else "l_shoulder"), _pt(row, J, "r_hip" if n == "HM" else "r_shoulder")
        return None if a is None or b is None else [(a[i] + b[i]) / 2 for i in range(len(a))]
    return row[J[n]] if row and n in J else None


MAJOR = [("HM", "SM"), ("SM", "l_shoulder"), ("SM", "r_shoulder"), ("HM", "l_hip"), ("HM", "r_hip"), ("l_shoulder", "l_elbow"), ("r_shoulder", "r_elbow"),
         ("l_elbow", "l_wrist"), ("r_elbow", "r_wrist"), ("l_hip", "l_knee"), ("r_hip", "r_knee"), ("l_knee", "l_ankle"), ("r_knee", "r_ankle")]


def _mirror(b):
    sw = lambda n: ("r_" + n[2:]) if n.startswith("l_") else ("l_" + n[2:]) if n.startswith("r_") else n
    return (sw(b[0]), sw(b[1]))


def refine_depth(track: dict, mode: str = "min") -> tuple[dict, dict]:
    """One camera. Bone lengths are measured in the image (each long bone's longest 2D length over the clip = when it lies in the picture plane,
    left and right averaged), after removing the person's changing distance; each frame is then rebuilt from the hips outward: in-plane offset
    from the image, depth from the bone length (Pythagoras), depth direction from the model. mode "min" also caps the depth at the model's own
    depth for that bone (both overestimate in different situations). Weak perspective."""
    img, size = track.get("image"), track.get("image_size") or [1, 1]
    if not img:
        return track, {"depth": "model only (no image track)"}
    W, H = float(size[0]), float(size[1])
    J = {n: i for i, n in enumerate(track["joints"])}
    bones = [(p, c) for p, c in BONES if (p in J or p in ("HM", "SM")) and c in J or c == "SM"]
    n = len(track["frames"])

    def px(im, p, c):
        a, b = _pt(im, J, p), _pt(im, J, c)
        return None if a is None or b is None else math.hypot((a[0] - b[0]) * W, (a[1] - b[1]) * H)

    def wl(wf, p, c):
        a, b = _pt(wf, J, p), _pt(wf, J, c)
        return None if a is None or b is None else math.dist(a[:3], b[:3])
    # 1. the person's apparent size per frame (distance changes), from the long bones' typical lengths
    med = {}
    for b in MAJOR:
        v = sorted(x for x in (px(im, *b) for im in img) if x)
        if v:
            med[b] = v[len(v) // 2]
    s = []
    for im in img:
        r = sorted(x / med[b] for b in med for x in [px(im, *b)] if x)
        s.append(r[int(len(r) * 0.75)] if r else None)
    s, _, _ = _series_fill([[v] if v else None for v in s], 10 ** 6)
    s = [v[0] if v else 1.0 for v in _smooth([v or [1.0] for v in s], float(track.get("fps") or 30), 0.85)]
    # 2. bone lengths in (distance-normalised) pixels: the 95th percentile of each bone's 2D length, left / right averaged
    L = {}
    SOFT = {("HM", "SM"), ("SM", "l_shoulder"), ("SM", "r_shoulder")}   # shoulders rise with the arms: not rigid, use the typical length
    for b in bones:
        v = sorted(x / s[i] for i, im in enumerate(img) for x in [px(im, *b)] if x)
        if v:
            L[b] = v[len(v) // 2] if b in SOFT else v[int(len(v) * 0.95)]
    for b in list(L):
        m = _mirror(b)
        if m in L and m != b:
            L[b] = L[m] = (L[b] + L[m]) / 2
    # metres per (normalised) pixel: the model's metric lengths of the long bones against their image lengths
    ratios = sorted(sorted(x for x in (wl(wf, *b) for wf in track["frames"]) if x)[n // 2 if n else 0] / L[b] for b in MAJOR
                    if b in L and any(wl(wf, *b) for wf in track["frames"]))
    mpp = ratios[len(ratios) // 2] if ratios else 0.004
    out, rebuilt = [], 0
    for i, (wf, im) in enumerate(zip(track["frames"], img)):
        hm_w = _pt(wf, J, "HM")
        if hm_w is None or _pt(im, J, "HM") is None:
            out.append(wf)
            continue
        pos = {"HM": [0.0, 0.0, 0.0]}
        for p, c in bones:
            if p not in pos or (p, c) not in L:
                continue
            a_i, b_i, a_w, b_w = _pt(im, J, p), _pt(im, J, c), _pt(wf, J, p), _pt(wf, J, c)
            if None in (a_i, b_i, a_w, b_w):
                continue
            dx, dz = (b_i[0] - a_i[0]) * W / s[i], -(b_i[1] - a_i[1]) * H / s[i]
            Lb = L[(p, c)]
            tol = 0.02 + 2.0 / max(Lb, 1.0)   # a 2D length a little short of the bone length is pixel noise, not depth
            l2 = min(Lb * Lb, (dx * dx + dz * dz) / (1 - min(tol, 0.2)) ** 2)
            if l2 >= Lb * Lb:
                dy = 0.0
            else:
                dy = math.sqrt(Lb * Lb - l2)
                if mode == "min":
                    dy = min(dy, abs(b_w[1] - a_w[1]) / mpp)
                dy = math.copysign(dy, b_w[1] - a_w[1])
            pos[c] = [pos[p][0] + dx * mpp, pos[p][1] + dy * mpp, pos[p][2] + dz * mpp]
        row = list(wf)
        for nme, k in J.items():
            if nme in pos and wf[k] is not None:
                row[k] = [hm_w[0] + pos[nme][0], hm_w[1] + pos[nme][1], hm_w[2] + pos[nme][2], wf[k][3]]
                rebuilt += 1
        out.append(row)
    t = dict(track)
    t["frames"] = out
    return t, {"depth": f"image + bone lengths ({mode}), one camera, weak perspective", "points_rebuilt": rebuilt, "metres_per_pixel": round(mpp, 5)}


# ------------------------------------------------------------------ one camera: root motion from the image
SEGMENTS = [("l_shoulder", "r_shoulder"), ("l_hip", "l_knee"), ("r_hip", "r_knee"), ("l_knee", "l_ankle"), ("r_knee", "r_ankle"),
            ("l_shoulder", "l_elbow"), ("r_shoulder", "r_elbow"), ("SM", "HM")]


def root_from_image(track: dict, fov_deg: float = 60.0) -> tuple[list | None, dict]:
    """Where the hips are, frame by frame, from one camera: left-right and up-down from the image, distance from the body's size in the image
    (pixels per metre of its least foreshortened limb) and the camera's field of view. An estimate: shown as such in the report."""
    img, size = track.get("image"), track.get("image_size") or [1, 1]
    if not img:
        return None, {"root_motion": "none (no image track)"}
    W, H = float(size[0]), float(size[1])
    f = (W / 2) / math.tan(math.radians(fov_deg) / 2)
    J = {n: i for i, n in enumerate(track["joints"])}

    def g(row, n):
        if n == "SM":
            a, b = g(row, "l_shoulder"), g(row, "r_shoulder")
        elif n == "HM":
            a, b = g(row, "l_hip"), g(row, "r_hip")
        else:
            return row[J[n]] if row and n in J else None
        return None if a is None or b is None else [(a[i] + b[i]) / 2 for i in range(len(a))]
    ppm, hip = [], []
    for wr, ir in zip(track["frames"], img):
        best = None
        for a, b in SEGMENTS:
            wa, wb, ia, ib = g(wr, a), g(wr, b), g(ir, a), g(ir, b)
            if None in (wa, wb, ia, ib):
                continue
            m = math.dist(wa[:3], wb[:3])
            px = math.hypot((ia[0] - ib[0]) * W, (ia[1] - ib[1]) * H)
            if m > 0.05:
                best = max(best or 0, px / m)
        h = g(ir, "HM")
        ppm.append(best)
        hip.append(None if h is None else [h[0] * W, h[1] * H])
    known = [p for p in ppm if p]
    if len(known) < 2:
        return None, {"root_motion": "none (the body was not seen well enough)"}
    # pixels per metre: median over half a second, then smoothed
    fps = float(track.get("fps") or 30)
    w = max(1, int(fps * 0.25))
    filled, _, _ = _series_fill([[p] if p else None for p in ppm], 10 ** 6)
    med = []
    for i in range(len(filled)):
        win = sorted(v[0] for v in filled[max(0, i - w):i + w + 1])
        med.append([win[len(win) // 2]])
    ppm_s = [v[0] for v in _smooth(med, fps, 0.7)]
    hip_f, _, _ = _series_fill(hip, 10 ** 6)
    pos = []
    for p, h in zip(ppm_s, hip_f):
        if h is None:
            pos.append(None)
            continue
        D = f / p
        pos.append([(h[0] - W / 2) / p, D, -(h[1] - H / 2) / p])   # Blender axes: x right, y away from the camera, z up
    first = next(p for p in pos if p)
    offs = [None if p is None else [p[0] - first[0], p[1] - first[1], p[2] - first[2]] for p in pos]
    dist = sorted(p[1] for p in pos if p)
    return offs, {"root_motion": "estimated from one camera", "field_of_view_deg": fov_deg, "median_distance_m": round(dist[len(dist) // 2], 2),
                  "distance_range_m": [round(dist[0], 2), round(dist[-1], 2)],
                  "note": "Left-right and up-down come from the image; distance to the camera is estimated from the body's size in the image and "
                          "the field of view, so movement towards or away from the camera is the least reliable part."}


# ------------------------------------------------------------------ storage
def _mdir(cid: str, mid: str) -> Path:
    if not mid or any(c in mid for c in "/\\.:"):
        raise ValueError("bad motion id")
    return CH._dir(cid) / "motions" / mid


def save_motion(cid: str, name: str, source: str, model: str, track: dict, meta: dict | None = None, video: tuple[str, bytes] | None = None) -> dict:
    ch = CH.load(cid)
    mid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
    d = _mdir(cid, mid)
    d.mkdir(parents=True, exist_ok=True)
    (d / "track.json").write_text(json.dumps(track), encoding="utf-8")
    _, rep = clean(track, smooth=0.0)
    m = {"id": mid, "name": (name or source)[:80], "source": source, "model": model, "created": time.time(), "fps": track.get("fps"),
         "frames": len(track["frames"]), "seconds": rep["seconds"], "root": track.get("root"), "confidence": rep["confidence"],
         "frames_with_person": rep["frames_with_person"], "low_confidence_joints": rep["low_confidence_joints"], **(meta or {})}
    if video:
        ext = Path(video[0]).suffix.lower()[:6] or ".mp4"
        (d / f"source{ext}").write_bytes(video[1])
        m["video"] = f"source{ext}"
    (d / "motion.json").write_text(json.dumps(m, indent=1), encoding="utf-8")
    ch.setdefault("motions", []).append(m)
    ch["history"].append({"t": time.time(), "what": f"motion {m['name']} ({source}, {m['seconds']} s, model {model})"})
    CH.save(ch)
    return m


def load_track(cid: str, mid: str) -> dict:
    return json.loads((_mdir(cid, mid) / "track.json").read_text(encoding="utf-8"))


def delete_motion(cid: str, mid: str):
    ch = CH.load(cid)
    ch["motions"] = [m for m in ch.get("motions", []) if m["id"] != mid]
    CH.save(ch)
    shutil.rmtree(_mdir(cid, mid), ignore_errors=True)


def bone_map(cid: str, which: str = "current") -> dict:
    return CH.run_blender("map", CH.file_of(cid, which), script="blender_mocap.py", timeout=300)


def prepare_track(track: dict, o: dict) -> tuple[dict, dict, dict]:
    """Before a retarget: cleaning, depth refinement and the root estimate of a one-camera track. Shared by the Anim Studio and the asset
    pipeline's animation stage. Returns (track, cleaning report, root report)."""
    track, rep = clean(track, smooth=float(o.get("smooth", 0.5)), max_gap_s=float(o.get("max_gap_s", 0.5)), min_conf=float(o.get("min_conf", 0.3)))
    root_rep = {}
    if track.get("root") == "hip_centered" and track.get("image") and o.get("refine_depth", True):
        track, depth_rep = refine_depth(track)
        track, _ = clean(track, smooth=min(1.0, float(o.get("smooth", 0.5)) * 0.6), max_gap_s=0.0, min_conf=0.0)   # settle the rebuilt depth
        rep["depth"] = depth_rep.get("depth")
    if track.get("root") == "hip_centered" and o.get("root_xy", "in_place") != "in_place" or o.get("vertical") == "track" and track.get("root") == "hip_centered":
        offs, root_rep = root_from_image(track, float(o.get("fov_deg", 60)))
        if offs:
            track["root_offset"] = offs
    return track, rep, root_rep


def apply_motion(cid: str, mid: str, which: str = "current", opts: dict | None = None) -> dict:
    """Cleans the track, estimates root motion (one camera), retargets it onto a version of the character in Blender and saves a new version
    that keeps the version's other animations."""
    o = dict(opts or {})
    ch = CH.load(cid)
    meta = next((m for m in ch.get("motions", []) if m["id"] == mid), None)
    if not meta:
        raise FileNotFoundError("no such motion")
    track, rep, root_rep = prepare_track(load_track(cid, mid), o)
    src = CH.file_of(cid, which)
    name = (o.get("name") or meta["name"])[:60]
    bo = {"name": name, "mapping": o.get("mapping") or {}}
    for k in ("root_xy", "vertical"):
        if o.get(k):
            bo[k] = o[k]
    with tempfile.TemporaryDirectory(prefix="ge_mocap_") as d:
        tf, of, dst = Path(d) / "track.json", Path(d) / "opts.json", Path(d) / "out.glb"
        tf.write_text(json.dumps(track), encoding="utf-8")
        of.write_text(json.dumps(bo), encoding="utf-8")
        r = CH.run_blender("apply", src, extra=[str(tf), str(dst), str(of)], script="blender_mocap.py", timeout=1800)
        if not r.get("ok") or not dst.is_file():
            return {"ok": False, "error": r.get("error") or "retargeting failed", "cleaning": rep}
        note = f"motion '{name}' ({meta['source']}, {meta.get('model', '')}) on {which}; smoothing {rep['smoothing']}, confidence {rep['confidence']}"
        ver = CH.add_version(cid, dst.read_bytes(), "mocap", note, "mocap.glb")
    ver["retarget"] = {k: r.get(k) for k in ("action", "frames", "scene_fps", "seconds", "scale", "facing_yaw_deg", "root_xy", "vertical",
                                              "mapping", "spine_chain", "neck_chain", "warnings")}
    ch = CH.load(cid)
    for v in ch["versions"]:
        if v["n"] == ver["n"]:
            v["retarget"], v["cleaning"], v["root_estimate"], v["motion"] = ver["retarget"], rep, root_rep, mid
    CH.save(ch)
    return {"ok": True, "version": ver, "cleaning": rep, "root": root_rep, "retarget": ver["retarget"]}


def export_character(cid: str, which: str, opts: dict) -> Path:
    """Exports a version with Blender (format, preset, content, animations) into characters/<id>/exports/; several files are zipped."""
    import zipfile
    ch = CH.load(cid)
    src = CH.file_of(cid, which)
    o = {"name": ch["name"], **opts}
    out_dir = CH._dir(cid) / "exports"
    out_dir.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ge_exp_") as d:
        of = Path(d) / "opts.json"
        of.write_text(json.dumps(o), encoding="utf-8")
        files = Path(d) / "files"
        files.mkdir()
        r = CH.run_blender("export", src, extra=[str(files), str(of)], script="blender_mocap.py", timeout=1800)
        if not r.get("ok"):
            raise RuntimeError(r.get("error") or "export failed")
        written = [files / n for n in r["files"]]
        stamp = time.strftime("%Y%m%d-%H%M%S")
        if len(written) == 1:
            dst = out_dir / f"{stamp}_{written[0].name}"
            shutil.copyfile(written[0], dst)
        else:
            dst = out_dir / f"{stamp}_{o['name'][:40]}_{o.get('fmt', 'glb')}.zip"
            with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as z:
                for p in written:
                    z.write(p, p.name)
                    for extra_f in files.glob(p.stem + "*"):   # glTF separate: .bin and textures
                        if extra_f != p:
                            z.write(extra_f, extra_f.name)
        ch = CH.load(cid)
        ch["history"].append({"t": time.time(), "what": f"exported {which} as {dst.name} ({o.get('fmt')}, {o.get('preset')}, {o.get('content')}, "
                                                         f"{o.get('anim_mode')})"})
        ch.setdefault("exports", []).append({"file": dst.name, "created": time.time(), "version": which, "options": opts, "validation": r.get("validation")})
        CH.save(ch)
        dst.with_suffix(dst.suffix + ".json").write_text(json.dumps(r, indent=1), encoding="utf-8")
    return dst
