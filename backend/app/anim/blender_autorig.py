"""Runs inside Blender (headless). The asset pipeline's rig and animation stages (docs/pipeline, Batch 8).

argv after "--":  mode src out_json [args...]
  rigcheck  <mesh>                          can this mesh get an automatic humanoid rig? Landmarks from the front silhouette (the pipeline's
                                            front is the view from -Y): legs apart, arms out, neck, T / A pose, left-right symmetry, facing
  autorig   <mesh> out dst.glb cfg.json     fits a humanoid skeleton (Mixamo bone names) to those landmarks, binds every mesh with bone-heat
                                            weights (nearest-bone weights for vertices heat leaves empty), at most 4 influences, normalised.
                                            The mesh is not changed (rest positions compared); exports a skinned GLB
  rigtest   <rigged.glb> out dir            analysis and the 6-pose deformation test (blender_rig.py), a front picture of every pose and of
                                            the rest pose, and the bones for drawing the skeleton
  animcheck <animated.glb> out dir cfg.json samples the clip: skin stretch / collapse over its frames, lowest point against the floor, root
                                            travel, bones that move; front pictures of 6 frames
"""
import json, math, os, sys, traceback

import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, os.path.dirname(__file__))
import blender_rig as BR  # noqa: E402  load, meshes, world_verts, find_bone, analyse, deform (its own dispatch does not run on import)

mode, src, out, extra = BR.mode, BR.src, BR.out, BR.extra
res = {"ok": False}
warnings = []


# ------------------------------------------------------------------ geometry helpers
def mesh_arrays(objs):
    """World-space vertices (N, 3) and triangles (M, 3) of the meshes as evaluated (modifiers applied)."""
    dg = bpy.context.evaluated_depsgraph_get()
    V, T, off = [], [], 0
    for o in objs:
        ev = o.evaluated_get(dg)
        me = ev.to_mesh()
        me.calc_loop_triangles()
        n = len(me.vertices)
        co = np.empty(n * 3); me.vertices.foreach_get("co", co); co = co.reshape(-1, 3)
        mw = np.array(ev.matrix_world)
        co = co @ mw[:3, :3].T + mw[:3, 3]
        tr = np.empty(len(me.loop_triangles) * 3, dtype=np.int64); me.loop_triangles.foreach_get("vertices", tr)
        V.append(co); T.append(tr.reshape(-1, 3) + off); off += n
        ev.to_mesh_clear()
    return np.concatenate(V), np.concatenate(T)


def front_mask(V, T, cell, x0, z0, nx, nz):
    """The silhouette seen from the front (X across, Z up): triangles rasterised on a grid of `cell` metres."""
    m = np.zeros((nz, nx), dtype=bool)
    P = np.stack([(V[:, 0] - x0) / cell, (V[:, 2] - z0) / cell], 1)
    vi = np.clip(P.astype(int), 0, [nx - 1, nz - 1])
    m[vi[:, 1], vi[:, 0]] = True
    A, B, C = P[T[:, 0]], P[T[:, 1]], P[T[:, 2]]
    lo = np.floor(np.minimum(np.minimum(A, B), C)).astype(int)
    hi = np.floor(np.maximum(np.maximum(A, B), C)).astype(int)
    big = np.nonzero(((hi - lo) >= 1).any(axis=1))[0]
    cen = ((A + B + C) / 3).astype(int)
    cen = np.clip(cen, 0, [nx - 1, nz - 1])
    m[cen[:, 1], cen[:, 0]] = True
    for i in big:
        a, b, c = A[i], B[i], C[i]
        x_lo, z_lo = max(lo[i][0], 0), max(lo[i][1], 0)
        x_hi, z_hi = min(hi[i][0], nx - 1), min(hi[i][1], nz - 1)
        if x_hi < x_lo or z_hi < z_lo:
            continue
        X, Z = np.meshgrid(np.arange(x_lo, x_hi + 1) + 0.5, np.arange(z_lo, z_hi + 1) + 0.5)
        d = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
        if abs(d) < 1e-12:
            continue
        w1 = ((b[1] - c[1]) * (X - c[0]) + (c[0] - b[0]) * (Z - c[1])) / d
        w2 = ((c[1] - a[1]) * (X - c[0]) + (a[0] - c[0]) * (Z - c[1])) / d
        inside = (w1 >= -0.05) & (w2 >= -0.05) & (w1 + w2 <= 1.05)
        m[z_lo:z_hi + 1, x_lo:x_hi + 1] |= inside
    # close pinholes (one cell)
    d = m.copy()
    d[1:, :] |= m[:-1, :]; d[:-1, :] |= m[1:, :]; d[:, 1:] |= m[:, :-1]; d[:, :-1] |= m[:, 1:]
    e = d.copy()
    e[1:, :] &= d[:-1, :]; e[:-1, :] &= d[1:, :]; e[:, 1:] &= d[:, :-1]; e[:, :-1] &= d[:, 1:]
    return e | m


def runs(line):
    """[(start, end_inclusive), ...] of the filled stretches of a boolean row or column."""
    idx = np.nonzero(line)[0]
    if not len(idx):
        return []
    br = np.nonzero(np.diff(idx) > 1)[0]
    starts = np.concatenate([[idx[0]], idx[br + 1]])
    ends = np.concatenate([idx[br], [idx[-1]]])
    return list(zip(starts.tolist(), ends.tolist()))


# ------------------------------------------------------------------ landmarks (the rig check)
def landmarks(V, T):
    mn, mx = V.min(0), V.max(0)
    H = float(mx[2] - mn[2])
    if H <= 1e-6:
        raise ValueError("the mesh has no height")
    cell = H / 240.0
    x0, z0 = mn[0] - 2 * cell, mn[2] - 2 * cell
    nx, nz = int((mx[0] - x0) / cell) + 3, int((mx[2] - z0) / cell) + 3
    M = front_mask(V, T, cell, x0, z0, nx, nz)
    zr = lambda f: int((mn[2] + f * H - z0) / cell)                       # row of a height fraction
    zof = lambda r: z0 + (r + 0.5) * cell
    xof = lambda c: x0 + (c + 0.5) * cell
    cx = float((mn[0] + mx[0]) / 2)
    ci = int((cx - x0) / cell)
    rep = {"height_m": round(H, 4), "size_m": [round(float(s), 4) for s in (mx - mn)], "reasons": [], "warnings": []}
    # symmetry: the silhouette against its mirror image about the middle
    lo_c, hi_c = max(0, 2 * ci - (nx - 1)), min(nx - 1, 2 * ci)
    sub = M[:, lo_c:hi_c + 1]
    rep["symmetry"] = round(float((sub & sub[:, ::-1]).sum() / max((sub | sub[:, ::-1]).sum(), 1)), 3)
    # legs: the middle column is empty from the floor up to the crotch
    crotch = None
    for r in range(zr(0.04), zr(0.75)):
        if M[r, max(ci - 1, 0):ci + 2].any():
            crotch = r
            break
    legs_apart = crotch is not None and crotch >= zr(0.25)
    if not legs_apart:
        rep["warnings"].append("the legs are not apart in the front view: the hips are placed at 47 % of the height (stand the "
                               "character with its feet apart for a better rig)")
        crotch = zr(0.47)
    rep["legs_apart"] = bool(legs_apart)
    cz = zof(crotch)
    legs = {}
    for side, sgn in (("+x", 1), ("-x", -1)):
        xs = []
        for f in np.linspace(0.08, (cz - mn[2]) / H - 0.03, 8):
            rr = runs(M[zr(f)])
            cand = [(a, b) for a, b in rr if (a + b) / 2 * sgn > ci * sgn]
            if cand:
                a, b = min(cand, key=lambda t: abs((t[0] + t[1]) / 2 - ci))
                xs.append(xof((a + b) / 2))
        if xs:
            legs[side] = float(np.median(xs))
    if len(legs) < 2:
        rep["reasons"].append("two legs were not found in the front view")
    rep["legs_found"] = len(legs) == 2
    # arms: from each hand tip (the outermost point above the hips) inward, column by column, until the column becomes the torso
    arms = {}
    top_r = int((mx[2] - z0) / cell)
    low = zr(0.30)
    for side, sgn in (("+x", 1), ("-x", -1)):
        cols = range(nx - 1, ci, -1) if sgn > 0 else range(0, ci)
        tip = next((c for c in cols if M[low:top_r + 1, c].any()), None)
        if tip is None:
            continue
        rr = [(a + low, b + low) for a, b in runs(M[low:top_r + 1, tip])]
        cur = max(rr, key=lambda t: t[1] - t[0])
        pts, thick, bottoms = [], [], []
        c = tip
        junction = None
        while (c - ci) * sgn > 0:
            rr = [(a + low, b + low) for a, b in runs(M[low:top_r + 1, c])]
            ov = [t for t in rr if t[0] <= cur[1] + 1 and t[1] >= cur[0] - 1]
            if not ov:
                break
            t = max(ov, key=lambda t: t[1] - t[0])
            ext = t[1] - t[0] + 1
            if len(thick) >= 3 and abs(xof(c) - xof(tip)) > 0.15 * H:     # past the hand (a thumb below thin fingers is no armpit)
                med = float(np.median(thick[-8:]))                         # the arm's local thickness
                # the armpit: the arm's lower edge drops onto the side of the torso (or the column becomes the whole torso)
                ref = bottoms[-3] if len(bottoms) >= 3 else cur[0]        # a drop over three columns counts (a sloping armpit)
                if t[0] < ref - max(0.6 * med, 2) or ext > max(3.0 * med, 0.20 * H / cell):
                    junction = c
                    break
            pts.append((xof(c), zof((t[0] + t[1]) / 2)))
            thick.append(ext)
            bottoms.append(t[0])
            cur = t
            c -= sgn
        if junction is not None and len(pts) > 20:
            # the armpit is where the arm's lower edge starts to leave the arm's straight line, not where the drop gets steep: a sleeve or a
            # vest makes a sloping armpit (seen 23 Nov 2026: the shoulder landed 4 cm inside the chest of a generated character)
            xs = np.array([p[0] for p in pts]); bs = np.array(bottoms, dtype=float) * cell
            k0 = next((k for k, p in enumerate(pts) if abs(p[0] - xof(tip)) > 0.15 * H), 0)
            k1 = max(k0 + 6, len(pts) - 14)
            if k1 - k0 >= 6:
                a, b = np.polyfit(xs[k0:k1], bs[k0:k1], 1)
                res = bs - (a * xs + b)
                tol = max(0.15 * float(np.median(thick[k0:k1])) * cell, 1.5 * cell)       # the arm's own thickness, not the shoulder's
                k = len(pts) - 1
                while k > k0 and res[k] < -tol:
                    k -= 1
                if k < len(pts) - 1:
                    pts, thick, bottoms = pts[:k + 1], thick[:k + 1], bottoms[:k + 1]
        span = abs(pts[0][0] - pts[-1][0]) if pts else 0.0
        rep.setdefault("arm_trace", {})[side] = {"tip_x": round(xof(tip), 4), "stopped_x": round(xof(c), 4), "span_m": round(span, 4),
                                                 "armpit_found": junction is not None, "columns": len(pts),
                                                 "thickness_m": round(float(np.median(thick)) * cell, 4) if thick else None,
                                                 "profile_x_bottom_top": [[round(p[0], 3), round(zof(b), 3), round(zof(b) + (t - 1) * cell, 3)]
                                                                          for p, b, t in list(zip(pts, bottoms, thick))[-40::3]]}
        if junction is None or span < 0.12 * H:
            continue
        sh = pts[-1]
        tipp = pts[0]
        v = Vector((tipp[0] - sh[0], 0, tipp[1] - sh[1]))
        below = math.degrees(math.atan2(-(tipp[1] - sh[1]), abs(tipp[0] - sh[0])))
        arms[side] = {"shoulder": [float(sh[0] - sgn * 0.25 * cell * float(np.median(thick[-8:]))), float(sh[1])], "tip": [float(tipp[0]), float(tipp[1])],
                      "points": [[float(p[0]), float(p[1])] for p in pts[::max(1, len(pts) // 24)]] + [[float(sh[0]), float(sh[1])]],
                      "thickness_m": round(float(np.median(thick)) * cell, 4), "below_horizontal_deg": round(below, 1), "length_m": round(v.length, 4)}
    rep["arms_found"] = len(arms) == 2
    if len(arms) == 2 and rep["symmetry"] >= 0.85:
        # a symmetric body gets symmetric shoulders: the armpit found nearer the hand is the true one (a late stop runs into the chest)
        off = {s: abs(a["shoulder"][0] - cx) for s, a in arms.items()}
        best = max(off, key=off.get)
        for s, sgn in (("+x", 1), ("-x", -1)):
            if s != best:
                arms[s]["shoulder"] = [cx + sgn * off[best], arms[best]["shoulder"][1]]
                arms[s]["points"][-1] = list(arms[s]["shoulder"])
                arms[s]["points"] = [p for p in arms[s]["points"] if (p[0] - cx) * sgn >= off[best] - 1e-9]
        rep["shoulders_mirrored_from"] = best
    if len(arms) < 2:
        rep["reasons"].append("both arms were not found held away from the body (a T-pose or A-pose is needed)")
    if arms:
        ang = max(a["below_horizontal_deg"] for a in arms.values())
        rep["pose"] = "T-pose" if ang < 25 else "A-pose" if ang < 62 else "arms down"
        if ang >= 62:
            rep["reasons"].append(f"the arms hang {ang:.0f} degrees below horizontal: use a T-pose or A-pose")
    else:
        rep["pose"] = "unknown"
    # neck: the narrowest middle row between the shoulders and the top of the head
    sh_z = float(np.mean([a["shoulder"][1] for a in arms.values()])) if arms else mn[2] + 0.80 * H
    neck_r, best = None, None
    for r in range(int((sh_z - z0) / cell) + 1, max(int((mx[2] - z0) / cell) - int(0.06 * H / cell), 0)):
        rr = [t for t in runs(M[r]) if t[0] <= ci + 2 and t[1] >= ci - 2]
        if rr:
            w = rr[0][1] - rr[0][0]
            if best is None or w < best:
                best, neck_r = w, r
    neck_z = zof(neck_r) if neck_r is not None else sh_z + 0.05 * H
    if neck_z - sh_z < 0.01 * H:
        neck_z = sh_z + 0.04 * H
    rep["neck_found"] = neck_r is not None
    # facing: toes point forward. The pipeline's front is -Y; a character facing +Y gets its left and right swapped otherwise
    feet = V[V[:, 2] < mn[2] + 0.05 * H]
    ankle = V[(V[:, 2] > mn[2] + 0.06 * H) & (V[:, 2] < mn[2] + 0.12 * H)]
    facing = "-Y"
    if len(feet) and len(ankle):
        fwd_neg = float(np.median(ankle[:, 1]) - feet[:, 1].min())
        fwd_pos = float(feet[:, 1].max() - np.median(ankle[:, 1]))
        if fwd_pos > 1.3 * fwd_neg:
            facing = "+Y"
            rep["warnings"].append("the toes point to +Y: the character faces away from the pipeline's front view; left and right follow "
                                   "the character")
    rep["facing"] = facing
    rep["riggable"] = not rep["reasons"]
    rep["type"] = "biped" if rep["legs_found"] and rep["arms_found"] else "not a T/A-pose biped"
    L = {"mn": mn.tolist(), "mx": mx.tolist(), "H": H, "cx": cx, "crotch_z": float(cz), "legs": legs, "arms": arms, "shoulder_z": sh_z,
         "neck_z": float(neck_z), "top_z": float(mx[2]), "facing": facing}
    return rep, L


def depth_at(V, x, z, rx, rz):
    """Middle of the body's depth (Y) around (x, z): the joint sits inside the limb, not on its skin."""
    sel = V[(np.abs(V[:, 0] - x) < rx) & (np.abs(V[:, 2] - z) < rz)]
    if len(sel) < 3:
        sel = V[np.abs(V[:, 2] - z) < max(rz, 0.03 * (V[:, 2].max() - V[:, 2].min()))]
    if not len(sel):
        return float(np.median(V[:, 1]))
    return float((sel[:, 1].min() + sel[:, 1].max()) / 2)


def joints(V, L):
    """Joint positions (world, metres) of a Mixamo-named humanoid skeleton fitted to the landmarks."""
    H, cx, mn = L["H"], L["cx"], L["mn"]
    left, right = ("+x", "-x") if L["facing"] == "-Y" else ("-x", "+x")     # the character's own left
    J = {}
    hip_z = L["crotch_z"] + 0.035 * H
    neck_z, top = L["neck_z"], L["top_z"]
    sh_z = L["shoulder_z"]
    chest_top = min(sh_z + 0.01 * H, neck_z - 0.02 * H)
    rx = 0.10 * H

    def P(x, z, r=None, rzz=None):
        return Vector((x, depth_at(V, x, z, r or rx, rzz or 0.025 * H), z))
    J["Hips"] = P(cx, hip_z)
    for k, f in (("Spine", 0.22), ("Spine1", 0.48), ("Spine2", 0.74)):
        J[k] = P(cx, hip_z + f * (chest_top - hip_z))
    J["Neck"] = P(cx, chest_top + 0.25 * (neck_z - chest_top) if neck_z > chest_top else chest_top, 0.05 * H)
    J["Head"] = P(cx, neck_z + 0.03 * H, 0.06 * H)
    J["HeadTop_End"] = Vector((cx, J["Head"].y, top))
    for name, side in (("Left", left), ("Right", right)):
        lx = L["legs"].get(side)
        if lx is None:
            continue
        sgn = 1 if side == "+x" else -1
        hz = L["crotch_z"] + 0.02 * H
        az = mn[2] + 0.045 * H
        J[f"{name}UpLeg"] = P(lx, hz, 0.06 * H)
        J[f"{name}Leg"] = P(lx, az + 0.50 * (hz - az), 0.05 * H)
        J[f"{name}Foot"] = P(lx, az, 0.05 * H)
        foot = V[(V[:, 2] < mn[2] + 0.05 * H) & (np.abs(V[:, 0] - lx) < 0.08 * H)]
        fwd = -1.0 if L["facing"] == "-Y" else 1.0
        tip_y = float((foot[:, 1].min() if fwd < 0 else foot[:, 1].max())) if len(foot) else J[f"{name}Foot"].y + fwd * 0.1 * H
        toe_z = mn[2] + 0.015 * H
        J[f"{name}ToeBase"] = Vector((lx, J[f"{name}Foot"].y + 0.65 * (tip_y - J[f"{name}Foot"].y), toe_z))
        J[f"{name}Toe_End"] = Vector((lx, tip_y, toe_z))
    for name, side in (("Left", left), ("Right", right)):
        a = L["arms"].get(side)
        if not a:
            continue
        sgn = 1 if side == "+x" else -1
        pts = [Vector((p[0], 0, p[1])) for p in a["points"]][::-1]          # shoulder -> tip
        seg = [(pts[i + 1] - pts[i]).length for i in range(len(pts) - 1)]
        total = sum(seg) or 1e-6

        def along(f):
            d, acc = f * total, 0.0
            for i, s in enumerate(seg):
                if acc + s >= d:
                    return pts[i].lerp(pts[i + 1], (d - acc) / max(s, 1e-9))
                acc += s
            return pts[-1]
        r = max(0.6 * a["thickness_m"], 0.02 * H)
        sh = Vector((a["shoulder"][0], 0, a["shoulder"][1]))
        for k, q in ((f"{name}Arm", sh), (f"{name}ForeArm", along(0.42)), (f"{name}Hand", along(0.76)), (f"{name}HandTip_End", along(0.97))):
            J[k] = P(q.x, q.z, r, r)
        J[f"{name}Shoulder"] = P(cx + sgn * 0.035 * H, chest_top - 0.005 * H, 0.04 * H)
    return J


BONES = [  # name, head joint, tail joint, parent, connected
    ("Hips", "Hips", "Spine", None, False), ("Spine", "Spine", "Spine1", "Hips", True), ("Spine1", "Spine1", "Spine2", "Spine", True),
    ("Spine2", "Spine2", "Neck", "Spine1", True), ("Neck", "Neck", "Head", "Spine2", True), ("Head", "Head", "HeadTop_End", "Neck", True),
]
for _s in ("Left", "Right"):
    BONES += [(f"{_s}Shoulder", f"{_s}Shoulder", f"{_s}Arm", "Spine2", False), (f"{_s}Arm", f"{_s}Arm", f"{_s}ForeArm", f"{_s}Shoulder", True),
              (f"{_s}ForeArm", f"{_s}ForeArm", f"{_s}Hand", f"{_s}Arm", True), (f"{_s}Hand", f"{_s}Hand", f"{_s}HandTip_End", f"{_s}ForeArm", True),
              (f"{_s}UpLeg", f"{_s}UpLeg", f"{_s}Leg", "Hips", False), (f"{_s}Leg", f"{_s}Leg", f"{_s}Foot", f"{_s}UpLeg", True),
              (f"{_s}Foot", f"{_s}Foot", f"{_s}ToeBase", f"{_s}Leg", True), (f"{_s}ToeBase", f"{_s}ToeBase", f"{_s}Toe_End", f"{_s}Foot", True)]


def build_armature(J, H):
    data = bpy.data.armatures.new("Armature")
    arm = bpy.data.objects.new("Armature", data)
    bpy.context.scene.collection.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    arm.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    made = []
    for name, h, t, parent, conn in BONES:
        if h not in J or t not in J or (parent and parent not in made):
            continue
        b = data.edit_bones.new(name)
        b.head, b.tail = J[h], J[t]
        if (b.tail - b.head).length < 0.005 * H:
            b.tail = b.head + Vector((0, 0, 0.02 * H))
        if parent:
            b.parent = data.edit_bones[parent]
            b.use_connect = conn and (data.edit_bones[parent].tail - b.head).length < 1e-6
        d = (b.tail - b.head).normalized()
        b.align_roll(Vector((0, 0, 1)) if abs(d.z) < 0.5 and abs(d.y) > 0.7 else Vector((0, -1, 0)))
        made.append(name)
    bpy.ops.object.mode_set(mode="OBJECT")
    return arm, made


def nearest_bone_weights(o, arm, verts_idx):
    """Weights for vertices bone heat left empty: the 3 nearest deforming bones (distance to the bone segment), 1 / d^4, normalised."""
    mw = o.matrix_world
    bones = [b for b in arm.data.bones if b.use_deform]
    A = np.array([list(arm.matrix_world @ b.head_local) for b in bones])
    B = np.array([list(arm.matrix_world @ b.tail_local) for b in bones])
    P = np.array([list(mw @ o.data.vertices[i].co) for i in verts_idx])
    AB = B - A
    t = np.clip(((P[:, None, :] - A[None]) * AB[None]).sum(-1) / np.maximum((AB * AB).sum(-1), 1e-12)[None], 0, 1)
    D = np.linalg.norm(P[:, None, :] - (A[None] + t[..., None] * AB[None]), axis=-1)
    groups = {b.name: (o.vertex_groups.get(b.name) or o.vertex_groups.new(name=b.name)) for b in bones}
    for k, vi in enumerate(verts_idx):
        order = np.argsort(D[k])[:3]
        w = 1.0 / np.maximum(D[k][order], 1e-4) ** 4
        w /= w.sum()
        for j, wt in zip(order, w):
            if wt > 1e-3:
                groups[bones[j].name].add([int(vi)], float(wt), "REPLACE")


def deform_weight(o, arm, v):
    names = {b.name for b in arm.data.bones if b.use_deform}
    gi = {g.index: g.name for g in o.vertex_groups}
    return sum(g.weight for g in v.groups if gi.get(g.group) in names)


def autorig():
    dst, cfg_path = extra[0], extra[1]
    cfg = json.load(open(cfg_path, encoding="utf-8"))
    BR.load(src)
    for a in [o for o in bpy.context.scene.objects if o.type == "ARMATURE"]:
        if not cfg.get("replace_rig"):
            raise ValueError("the mesh already has a skeleton; set replace_rig to rig it again")
        bpy.data.objects.remove(a, do_unlink=True)
    ms = BR.meshes()
    for o in ms:
        for m in [m for m in o.modifiers if m.type == "ARMATURE"]:
            o.modifiers.remove(m)
    bpy.context.view_layer.update()
    V, T = mesh_arrays(ms)
    check, L = landmarks(V, T)
    rep = {"mode": "autorig", "rig_check": check}
    if not check["riggable"] and not cfg.get("force"):
        raise ValueError("not riggable automatically: " + "; ".join(check["reasons"]))
    if not (check["legs_found"] and check["arms_found"]):
        raise ValueError("no skeleton can be placed: " + "; ".join(check["reasons"]))
    J = joints(V, L)
    rest = {o.name: np.array([list(o.matrix_world @ v.co) for v in o.data.vertices]) for o in ms}
    arm, made = build_armature(J, L["H"])
    for b in arm.data.bones:
        if b.name.endswith("_End"):
            b.use_deform = False
    rep["bones"] = made
    rep["joints"] = {k: [round(c, 4) for c in v] for k, v in J.items()}
    # bind: bone heat (Blender's automatic weights) on a welded copy scaled to 2 m. Bone heat needs one connected surface (a GLB splits
    # vertices along UV seams: on a generated character with 929 UV islands heat weighted no vertex at all, 23 Nov 2026) and is known to
    # fail on small models. The weights are then copied to the original vertex at the same place; the original mesh is never edited.
    import bmesh
    from mathutils import Matrix
    from mathutils.kdtree import KDTree
    s = 2.0 / L["H"]
    Sm = Matrix.Scale(s, 4)
    tarm = arm.copy()
    bpy.context.scene.collection.objects.link(tarm)
    tarm.matrix_world = Sm @ arm.matrix_world
    welded = {}
    for o in ms:
        c = o.copy(); c.data = o.data.copy()
        bpy.context.scene.collection.objects.link(c)
        c.parent = None
        c.matrix_world = Sm @ o.matrix_world
        c.modifiers.clear(); c.vertex_groups.clear()
        bm = bmesh.new(); bm.from_mesh(c.data)
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-5 * L["H"] / max(o.matrix_world.to_scale().x, 1e-9))   # local units
        bm.to_mesh(c.data); bm.free()
        welded[o.name] = c
    bpy.ops.object.select_all(action="DESELECT")
    for c in welded.values():
        c.select_set(True)
    tarm.select_set(True)
    bpy.context.view_layer.objects.active = tarm
    try:
        bpy.ops.object.parent_set(type="ARMATURE_AUTO")
    except RuntimeError as e:
        warnings.append(f"bone heat reported: {e}")
    filled = 0
    per_mesh = {}
    for o in ms:
        c = welded[o.name]
        empty = [v.index for v in c.data.vertices if deform_weight(c, tarm, v) < 1e-4]
        per_mesh[o.name] = {"vertices": len(o.data.vertices), "welded_vertices": len(c.data.vertices), "heat_left_empty": len(empty)}
        if empty:
            nearest_bone_weights(c, tarm, empty)
            filled += len(empty)
        kd = KDTree(len(c.data.vertices))
        for v in c.data.vertices:
            kd.insert(c.matrix_world @ v.co, v.index)
        kd.balance()
        cg = {g.index: g.name for g in c.vertex_groups}
        o.vertex_groups.clear()
        og = {}
        far = 0.0
        for v in o.data.vertices:
            _, j, dist = kd.find(Sm @ (o.matrix_world @ v.co))
            far = max(far, dist / s)
            for g in c.data.vertices[j].groups:
                name = cg.get(g.group)
                if name and g.weight > 1e-6:
                    if name not in og:
                        og[name] = o.vertex_groups.get(name) or o.vertex_groups.new(name=name)
                    og[name].add([v.index], g.weight, "REPLACE")
        per_mesh[o.name]["weight_copy_max_distance_m"] = round(far, 7)
        mw = o.matrix_world.copy()
        o.parent = arm
        o.matrix_world = mw
        if not any(m.type == "ARMATURE" for m in o.modifiers):
            mod = o.modifiers.new("Armature", "ARMATURE"); mod.object = arm
    for c in welded.values():
        bpy.data.objects.remove(c, do_unlink=True)
    bpy.data.objects.remove(tarm, do_unlink=True)
    for o in ms:
        bpy.ops.object.select_all(action="DESELECT")
        o.select_set(True)
        bpy.context.view_layer.objects.active = o
        bpy.ops.object.vertex_group_clean(group_select_mode="ALL", limit=0.001)
        bpy.ops.object.vertex_group_limit_total(group_select_mode="ALL", limit=4)
        bpy.ops.object.vertex_group_normalize_all(group_select_mode="ALL", lock_active=False)
    total_v = sum(x["vertices"] for x in per_mesh.values())
    rep["weights"] = {"method": "bone heat" + (" + nearest bone" if filled else ""), "nearest_bone_vertices": filled,
                      "nearest_bone_share": round(filled / max(total_v, 1), 4), "per_mesh": per_mesh}
    if filled / max(total_v, 1) > 0.05:
        warnings.append(f"bone heat left {filled / total_v:.0%} of the vertices without weights (often loose or overlapping pieces); they got "
                        "nearest-bone weights")
    # the mesh at rest must be exactly what was given
    for pb in arm.pose.bones:
        pb.matrix_basis.identity()
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    dev = 0.0
    for o in ms:
        ev = o.evaluated_get(dg)
        me = ev.to_mesh()
        now = np.array([list(ev.matrix_world @ v.co) for v in me.vertices])
        ev.to_mesh_clear()
        if now.shape != rest[o.name].shape:
            dev = float("inf")
            break
        dev = max(dev, float(np.abs(now - rest[o.name]).max()))
    rep["rest_deviation_m"] = dev if dev != float("inf") else None
    rep["geometry_unchanged"] = dev <= 1e-5 * max(L["H"], 1.0)
    bpy.ops.object.select_all(action="DESELECT")
    for o in ms + [arm]:
        o.select_set(True)
    bpy.ops.export_scene.gltf(filepath=dst, export_format="GLB", use_selection=True, export_skins=True, export_animations=False, export_yup=True)
    rep["file"] = dst
    rep["ok"] = True
    return rep


# ------------------------------------------------------------------ pictures
_CAM = {}


def front_camera(objs, res=640, margin=1.3, yaw_deg=0.0):
    """Orthographic camera on the model: from the front (-Y, the skeleton overlay's projection), or turned about Z by yaw_deg."""
    sc = bpy.context.scene
    V, _ = mesh_arrays(objs)
    mn, mx = V.min(0), V.max(0)
    c = (mn + mx) / 2
    wide = float(mx[0] - mn[0]) if not yaw_deg else float(math.hypot(mx[0] - mn[0], mx[1] - mn[1]))
    size = max(wide, float(mx[2] - mn[2])) * margin
    cam_d = bpy.data.cameras.new("pcam"); cam_d.type = "ORTHO"; cam_d.ortho_scale = size
    cam = bpy.data.objects.new("pcam", cam_d); sc.collection.objects.link(cam)
    y = math.radians(yaw_deg)
    dist = 3 * size + float(mx[1] - mn[1])
    cam.location = (c[0] + math.sin(y) * dist, c[1] - math.cos(y) * dist, c[2]); cam.rotation_euler = (math.radians(90), 0, y)
    cam_d.clip_end = 20 * size
    sc.camera = cam
    sc.render.engine = "BLENDER_WORKBENCH"
    sh = sc.display.shading
    sh.light = "STUDIO"; sh.color_type = "TEXTURE"; sh.show_object_outline = False
    sh.background_type = "VIEWPORT"; sh.background_color = (0.25, 0.25, 0.25)
    try:
        sc.view_settings.view_transform = "Standard"
    except TypeError:
        pass
    sc.render.resolution_x = sc.render.resolution_y = res
    sc.render.image_settings.file_format = "PNG"; sc.render.image_settings.color_mode = "RGB"
    _CAM.update({"center": [float(c[0]), float(c[2])], "size": size, "res": res})
    return cam


def shoot(path):
    bpy.context.scene.render.filepath = path
    bpy.ops.render.render(write_still=True)


def rigtest():
    d = extra[0]
    os.makedirs(d, exist_ok=True)
    ana = BR.analyse()
    pics = {}

    def render(name):
        if "center" not in _CAM:                                   # framed on the first pose, wide enough for the raised arm
            front_camera(BR.meshes(), margin=1.45)
        p = os.path.join(d, f"pose_{name}.png")
        shoot(p)
        pics[name] = os.path.basename(p)
    dres = BR.deform(src, render=render)
    if "center" not in _CAM:
        front_camera(BR.meshes(), margin=1.45)
    p = os.path.join(d, "pose_rest.png")
    shoot(p)
    pics["rest"] = os.path.basename(p)
    arm = next(o for o in bpy.context.scene.objects if o.type == "ARMATURE")
    mw = arm.matrix_world
    bones = [{"name": b.name, "head": [round(x, 4) for x in (mw @ b.head_local)], "tail": [round(x, 4) for x in (mw @ b.tail_local)],
              "deform": b.use_deform} for b in arm.data.bones]
    return {"ok": True, "analysis": ana, "deformation": dres, "pictures": pics, "camera": dict(_CAM), "bones": bones}


# ------------------------------------------------------------------ animation check
def _assign(arm, act):
    ad = arm.animation_data or arm.animation_data_create()
    ad.action = act
    if hasattr(ad, "action_slot") and getattr(act, "slots", None):
        try:
            ad.action_slot = act.slots[0]
        except Exception:  # noqa
            pass


def animcheck():
    d, cfg_path = extra[0], extra[1]
    cfg = json.load(open(cfg_path, encoding="utf-8")) if os.path.isfile(cfg_path) else {}
    os.makedirs(d, exist_ok=True)
    BR.load(src)
    arms = [o for o in bpy.context.scene.objects if o.type == "ARMATURE"]
    ms = [o for o in BR.meshes() if any(m.type == "ARMATURE" for m in o.modifiers)]
    if not arms or not ms:
        raise ValueError("the file has no skinned mesh")
    arm = arms[0]
    acts = list(bpy.data.actions)
    if not acts:
        raise ValueError("the file has no animation")
    act = next((a for a in acts if a.name == cfg.get("action")), None) or max(acts, key=lambda a: a.frame_range[1] - a.frame_range[0])
    _assign(arm, act)
    sc = bpy.context.scene
    f0, f1 = int(act.frame_range[0]), int(act.frame_range[1])
    fps = sc.render.fps / sc.render.fps_base
    rest = {o.name: np.array([list(o.matrix_world @ v.co) for v in o.data.vertices]) for o in ms}
    edges = {o.name: np.array([e.vertices[:] for e in o.data.edges], dtype=np.int64) for o in ms}
    allv = np.concatenate(list(rest.values()))
    floor, H = float(allv[:, 2].min()), float(allv[:, 2].max() - allv[:, 2].min())
    l0 = {n: np.linalg.norm(rest[n][e[:, 0]] - rest[n][e[:, 1]], axis=1) for n, e in edges.items()}
    hips = BR.find_bone(arm, "hips")
    frames = sorted(set(int(round(x)) for x in np.linspace(f0, f1, min(36, max(2, f1 - f0 + 1)))))
    worst_s, worst_q, lowest, highest_low = 0.0, 0.0, float("inf"), -float("inf")
    root = []
    bone_heads = {b.name: [] for b in arm.pose.bones}
    for f in frames:
        sc.frame_set(f)
        dg = bpy.context.evaluated_depsgraph_get()
        mins = []
        for o in ms:
            ev = o.evaluated_get(dg)
            me = ev.to_mesh()
            now = np.empty(len(me.vertices) * 3); me.vertices.foreach_get("co", now); now = now.reshape(-1, 3)
            mwo = np.array(ev.matrix_world)
            now = now @ mwo[:3, :3].T + mwo[:3, 3]
            ev.to_mesh_clear()
            e = edges[o.name]
            if len(e):
                ok = l0[o.name] > 1e-7
                k = np.linalg.norm(now[e[:, 0]] - now[e[:, 1]], axis=1)[ok] / l0[o.name][ok]
                worst_s = max(worst_s, float((k > 2.0).mean()))
                worst_q = max(worst_q, float((k < 0.35).mean()))
            mins.append(float(now[:, 2].min()))
        lowest = min(lowest, min(mins))
        highest_low = max(highest_low, min(mins))
        if hips:
            root.append(list(arm.matrix_world @ arm.pose.bones[hips.name].head))
        for pb in arm.pose.bones:
            bone_heads[pb.name].append(list(arm.matrix_world @ pb.head))
    moving = [n for n, hs in bone_heads.items() if len(hs) > 1 and float(np.ptp(np.array(hs), axis=0).max()) > 0.01 * H]
    travel = float(np.linalg.norm(np.array(root[-1][:2]) - np.array(root[0][:2]))) if len(root) > 1 else 0.0
    rep = {"action": act.name, "actions": [a.name for a in acts], "frames": f1 - f0 + 1, "fps": round(fps, 3), "seconds": round((f1 - f0) / fps, 3),
           "sampled_frames": len(frames), "stretched_share_max": round(worst_s, 5), "squashed_share_max": round(worst_q, 5),
           "below_floor_m": round(max(0.0, floor - lowest), 4), "below_floor_share": round(max(0.0, floor - lowest) / max(H, 1e-9), 4),
           "highest_lowest_point_m": round(highest_low - floor, 4), "root_travel_m": round(travel, 4), "moving_bones": len(moving),
           "bones": len(arm.pose.bones), "height_m": round(H, 4)}
    # pictures of 6 frames (the camera framed on the whole clip's first frame, wide enough for the motion)
    sc.frame_set(f0)
    front_camera(ms, margin=1.3 + min(1.5, travel / max(H, 1e-6)), yaw_deg=40.0)      # three-quarter view: a stride shows
    pics = []
    for i, f in enumerate(sorted(set(int(round(x)) for x in np.linspace(f0, f1, 6)))):
        sc.frame_set(f)
        p = os.path.join(d, f"frame_{i}.png")
        shoot(p)
        pics.append({"frame": f, "file": os.path.basename(p)})
    rep["pictures"] = pics
    rep["ok"] = True
    return rep


def rigcheck():
    BR.load(src)
    ms = BR.meshes()
    V, T = mesh_arrays(ms)
    rep, L = landmarks(V, T)
    rep["rigged_already"] = any(o.type == "ARMATURE" for o in bpy.context.scene.objects)
    rep["landmarks"] = {"crotch_z": round(L["crotch_z"], 4), "shoulder_z": round(L["shoulder_z"], 4), "neck_z": round(L["neck_z"], 4),
                        "legs_x": {k: round(v, 4) for k, v in L["legs"].items()},
                        "arms": {k: {kk: vv for kk, vv in v.items() if kk != "points"} for k, v in L["arms"].items()}}
    rep["ok"] = True
    return rep


if __name__ == "__main__":        # process.py imports this file for landmarks() and joints() (the character segmentation)
    try:
        res.update({"rigcheck": rigcheck, "autorig": autorig, "rigtest": rigtest, "animcheck": animcheck}[mode]())
        res["done"] = True
    except Exception as e:  # noqa
        res["error"] = f"{type(e).__name__}: {e}"
        res["trace"] = traceback.format_exc()[-2000:]
    res["warnings"] = warnings + (res.get("warnings") or [])
    json.dump(res, open(out, "w", encoding="utf-8"))
