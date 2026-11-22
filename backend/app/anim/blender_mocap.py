"""Runs inside Blender (headless). RGB Mocap Studio / Mesh2Motion Studio: bone mapping, retargeting a motion track onto a character,
sampling a character's own animation as a track (ground truth for accuracy tests), and exports.

argv after "--":  mode src out_json [args...]
  map     <char>                                   bones, hierarchy, automatic role mapping, required roles that are missing
  apply   <char> out track.json dst.glb opts.json   bakes the track into a new action (the file's other animations are kept), exports GLB
  sample  <anim> out track.json [action]            one of the file's animations as a canonical joint track
  export  <char> out dst_dir opts.json              GLB / glTF / FBX / BVH; mesh, skeleton or both; all / chosen / separate / combined
                                                    animations; Unity, Unreal or Blender settings; every written file is re-imported to check it

Canonical track (see motion.py): joints = names, frames = [[ [x, y, z, conf] | null per joint ] per frame], metres, Blender axes (Z up), the
performer facing -Y. root = "hip_centered" (single-camera world landmarks; optional root_offset per frame) or "absolute" (floor at z = 0).

Retargeting: the pelvis and chest get full rotations from the hip / shoulder lines and the torso's up direction (spread over the spine bones), the
head from the eyes and mouth when the track has them, and every limb bone is swung so the bone points where the track's limb points (its twist
follows the parent). The performer is scaled to the character by leg length; the character's facing is taken from its own skeleton.
"""
import json, math, os, sys, traceback

import bpy
from mathutils import Matrix, Quaternion, Vector

sys.path.insert(0, os.path.dirname(__file__))
import rig_names as RN  # noqa: E402

args = sys.argv[sys.argv.index("--") + 1:]
mode, src, out = args[0], args[1], args[2]
extra = args[3:]
res = {"ok": False}


def load(path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    p = path.lower()
    if p.endswith((".glb", ".gltf")):
        bpy.ops.import_scene.gltf(filepath=path)
    elif p.endswith(".fbx"):
        bpy.ops.import_scene.fbx(filepath=path, automatic_bone_orientation=True)
    elif p.endswith(".bvh"):
        bpy.ops.import_anim.bvh(filepath=path)
    elif p.endswith(".obj"):
        bpy.ops.wm.obj_import(filepath=path)
    else:
        raise ValueError("unsupported file type")
    bpy.context.view_layer.update()


def armature():
    a = [o for o in bpy.context.scene.objects if o.type == "ARMATURE"]
    if not a:
        raise ValueError("no skeleton in the file: rig the character first (Mesh2Motion > Rig & skin)")
    return max(a, key=lambda o: len(o.data.bones))


def roles_for(arm, overrides=None):
    names = [b.name for b in arm.data.bones]
    m = RN.auto_map(names)
    for r, b in (overrides or {}).items():
        if r in RN.ROLES:
            m[r] = b if b in names else None
    return m


def mapping():
    load(src)
    arm = armature()
    m = roles_for(arm)
    return {"armature": arm.name, "bones": [{"name": b.name, "parent": b.parent.name if b.parent else None} for b in arm.data.bones],
            "auto": m, "roles": RN.ROLES, "required": RN.REQUIRED, "missing_required": [r for r in RN.REQUIRED if not m.get(r)]}


# ------------------------------------------------------------------ helpers
def frame_from(x, up):
    """Orthonormal basis (columns x, y, z): x along the left-right line, z up, y = z cross x (the back)."""
    x = x.normalized()
    z = up - x * up.dot(x)
    if z.length < 1e-8:
        return None
    z.normalize()
    y = z.cross(x)
    return Matrix((x, y, z)).transposed()


def ancestors(b):
    out = []
    while b.parent:
        b = b.parent
        out.append(b)
    return out


def mid(a, b):
    return None if a is None or b is None else (a + b) * 0.5


def parent_first(arm):
    order = []
    def walk(b):
        order.append(b)
        for c in b.children:
            walk(c)
    for b in arm.data.bones:
        if not b.parent:
            walk(b)
    return order


def assign_action(arm, act):
    ad = arm.animation_data or arm.animation_data_create()
    ad.action = act
    if hasattr(ad, "action_slot") and act is not None and getattr(act, "slots", None) and ad.action_slot is None:
        ad.action_slot = act.slots[0]


def stash(arm, act):
    """Puts an action on its own NLA track (muted) so the exporters write it as a separate animation, as glTF import does."""
    ad = arm.animation_data or arm.animation_data_create()
    tr = ad.nla_tracks.new()
    tr.name = act.name
    st = tr.strips.new(act.name, int(act.frame_range[0]), act)
    if hasattr(st, "action_slot") and getattr(act, "slots", None) and st.action_slot is None:
        st.action_slot = act.slots[0]
    tr.mute = True
    return tr


# ------------------------------------------------------------------ retarget
def apply():
    track_f, dst, opts_f = extra[0], extra[1], extra[2]
    T = json.load(open(track_f, encoding="utf-8"))
    O = json.load(open(opts_f, encoding="utf-8"))
    load(src)
    arm = armature()
    R = roles_for(arm, O.get("mapping"))
    miss = [r for r in RN.REQUIRED if not R.get(r)]
    if miss:
        raise ValueError("these bones were not found, map them by hand: " + ", ".join(miss))
    B = arm.data.bones
    Mw = arm.matrix_world.copy()
    Mw3 = Mw.to_3x3()
    Mw3i = Mw3.inverted()
    wpt = lambda name, tail=False: Mw @ (B[name].tail_local if tail else B[name].head_local)

    # --- the character's rest frames and facing
    lh, rh, ls, rs = wpt(R["l_thigh"]), wpt(R["r_thigh"]), wpt(R["l_upperarm"]), wpt(R["r_upperarm"])
    up_rest = mid(ls, rs) - mid(lh, rh)
    F_hips_rest, F_chest_rest = frame_from(lh - rh, up_rest), frame_from(ls - rs, up_rest)
    fwd = -F_hips_rest.col[1]
    fwd_h = Vector((fwd.x, fwd.y, 0.0)).normalized()
    yaw = math.atan2(fwd_h.x, -fwd_h.y)   # angle from -Y (the track's facing) to the character's facing, about +Z
    Ryaw = Matrix.Rotation(yaw, 3, "Z")

    # --- bone chains
    hips = R["hips"]
    common = [a.name for a in ancestors(B[R["l_upperarm"]]) if a.name in {x.name for x in ancestors(B[R["r_upperarm"]])}]
    chest = common[0] if common else None
    spine = []
    if chest:
        spine = [chest] + [a.name for a in ancestors(B[chest])]
        spine = spine[:spine.index(hips)] if hips in spine else []
        spine.reverse()   # bottom up
    head = R.get("head")
    neck = []
    if head and chest:
        anc = [a.name for a in ancestors(B[head])]
        neck = list(reversed(anc[:anc.index(chest)])) if chest in anc else []

    def lvec(name, child_role):
        c = R.get(child_role) if child_role else None
        if c and c in B and B[name] in ancestors(B[c]):
            return B[name].matrix_local.inverted() @ B[c].head_local
        return Vector((0.0, B[name].length, 0.0))
    AIMS = {}
    for s in "lr":
        for role, j0, j1, child in (("upperarm", "shoulder", "elbow", "forearm"), ("forearm", "elbow", "wrist", "hand"), ("hand", "wrist", "hand", None),
                                    ("thigh", "hip", "knee", "shin"), ("shin", "knee", "ankle", "foot"), ("foot", "ankle", "toe", "toe")):
            b = R.get(f"{s}_{role}")
            if b:
                AIMS[b] = (f"{s}_{j0}", f"{s}_{j1}", lvec(b, f"{s}_{child}" if child else None))

    # --- the track: resample to the scene frame rate, rotate into the character's facing
    J = T["joints"]
    idx = {n: i for i, n in enumerate(J)}
    raw = T["frames"]
    if not raw:
        raise ValueError("the track has no frames")
    tfps = float(T.get("fps") or 30)
    sfps = bpy.context.scene.render.fps / bpy.context.scene.render.fps_base
    n_out = max(1, int(round((len(raw) - 1) / tfps * sfps)) + 1)
    offs = T.get("root_offset")

    def at(i, name):
        k = idx.get(name)
        if k is None:
            return None
        v = raw[i][k]
        return None if v is None or (len(v) > 3 and v[3] is not None and v[3] < 0.05) else Vector(v[:3])

    def sample(u):
        i0 = min(len(raw) - 1, int(math.floor(u)))
        i1 = min(len(raw) - 1, i0 + 1)
        w = u - i0
        P = {}
        for n in J:
            a, b = at(i0, n), at(i1, n)
            v = a.lerp(b, w) if a is not None and b is not None else (a if a is not None else b)
            P[n] = Ryaw @ v if v is not None else None
        for s in "lr":   # derived points
            if P.get(f"{s}_hand") is None and P.get(f"{s}_wrist") is not None and P.get(f"{s}_elbow") is not None:
                P[f"{s}_hand"] = P[f"{s}_wrist"] + (P[f"{s}_wrist"] - P[f"{s}_elbow"]) * 0.35
        o = None
        if offs:
            a, b = offs[i0], offs[i1]
            if a and b:
                o = Ryaw @ Vector(a).lerp(Vector(b), w)
        return P, o

    # --- scale: the character's leg length over the performer's (median over the track)
    leg_c = (wpt(R["l_thigh"]) - wpt(R["l_shin"])).length + (wpt(R["l_shin"]) - (wpt(R["l_foot"]) if R.get("l_foot") else wpt(R["l_shin"], True))).length
    legs = []
    for i in range(len(raw)):
        for s in "lr":
            h, k, a = at(i, f"{s}_hip"), at(i, f"{s}_knee"), at(i, f"{s}_ankle")
            if h is not None and k is not None and a is not None:
                legs.append((h - k).length + (k - a).length)
    legs.sort()
    leg_t = legs[len(legs) // 2] if legs else 0.0
    scale = leg_c / leg_t if leg_t > 1e-4 else 1.0

    # --- floor: lowest foot points of the rest pose (character) and of the track
    FEET = [(R[r], t) for r in ("l_foot", "r_foot", "l_toe", "r_toe") if R.get(r) for t in (False, True)]
    if not FEET:
        FEET = [(R[r], True) for r in ("l_shin", "r_shin")]
    def feet_min_z(pose):
        return min((Mw @ (pose[b] @ Vector((0.0, B[b].length if t else 0.0, 0.0)))).z for b, t in FEET)
    rest_pose = {b.name: b.matrix_local for b in B}
    floor_c = feet_min_z(rest_pose)
    # the track's foot joints are ankles / balls / heels: compare them with the same points of the character (foot and toe bone heads)
    floor_joint_c = min([wpt(R[r]).z for r in ("l_foot", "r_foot", "l_toe", "r_toe") if R.get(r)] or [floor_c])
    absolute = T.get("root") == "absolute"
    floor_t = 0.0
    if absolute:
        mins = sorted(min(v.z for v in (at(i, n) for n in ("l_ankle", "r_ankle", "l_toe", "r_toe", "l_heel", "r_heel")) if v is not None)
                      for i in range(len(raw)) if any(at(i, n) is not None for n in ("l_ankle", "r_ankle")))
        floor_t = mins[len(mins) // 20] if mins else 0.0
    hips_rest_w = wpt(hips)
    hipmid_rest_w = mid(lh, rh)
    under_hips = {b.name for b in B if b.name == hips or B[hips] in ancestors(b)}
    root_xy = O.get("root_xy", "track" if (absolute or offs) else "in_place")
    vertical = O.get("vertical", "track" if absolute else "ground_lock")

    order = parent_first(arm)
    rel = {b.name: (b.parent.matrix_local.inverted() @ b.matrix_local) if b.parent else b.matrix_local.copy() for b in order}
    keyed = set([hips] + spine + neck + ([head] if head else []) + list(AIMS))
    ad = arm.animation_data or arm.animation_data_create()
    ad.action = None
    for pb in arm.pose.bones:
        pb.rotation_mode = "QUATERNION"
        pb.matrix_basis = Matrix()
    prev = {}
    first_hip = None
    start = 1
    warn = {"frames_without_torso": 0}
    for k in range(n_out):
        u = min(len(raw) - 1, k / sfps * tfps)
        P, off = sample(u)
        hm, sm = mid(P.get("l_hip"), P.get("r_hip")), mid(P.get("l_shoulder"), P.get("r_shoulder"))
        if hm is None or sm is None:
            warn["frames_without_torso"] += 1
            continue
        Fh, Fc = frame_from(P["l_hip"] - P["r_hip"], sm - hm), frame_from(P["l_shoulder"] - P["r_shoulder"], sm - hm)
        if Fh is None or Fc is None:
            warn["frames_without_torso"] += 1
            continue
        q_h = (Mw3i @ (Fh @ F_hips_rest.inverted()) @ Mw3).to_quaternion()
        q_c = (Mw3i @ (Fc @ F_chest_rest.inverted()) @ Mw3).to_quaternion()
        absrot = {hips: q_h}
        for i, b in enumerate(spine):
            absrot[b] = q_h.slerp(q_c, (i + 1) / len(spine))
        face = None
        if all(P.get(n) is not None for n in ("l_eye", "r_eye", "mouth")):
            face = frame_from(P["l_eye"] - P["r_eye"], mid(P["l_eye"], P["r_eye"]) - P["mouth"])
        elif all(P.get(n) is not None for n in ("l_ear", "r_ear", "nose")):
            face = frame_from(P["l_ear"] - P["r_ear"], mid(P["l_ear"], P["r_ear"]) - P["nose"] + (sm - hm).normalized() * 0.02)
        if face is not None and head:
            q_hd = (Mw3i @ (face @ F_chest_rest.inverted()) @ Mw3).to_quaternion()
            for i, b in enumerate(neck):
                absrot[b] = q_c.slerp(q_hd, (i + 1) / (len(neck) + 1))
            absrot[head] = q_hd
        neck_aim = {}
        if face is None and head and P.get("neck") is not None and P.get("head") is not None:   # no face points: the head bone follows neck -> head
            neck_aim[head] = ("neck", "head", Vector((0.0, B[head].length, 0.0)))

        # hips position (world); absolute tracks are placed exactly after posing (below)
        pos = hips_rest_w.copy()
        if not absolute and off is not None:
            if root_xy == "track":
                pos.x += off.x * scale
                pos.y += off.y * scale
            if vertical == "track":
                pos.z += off.z * scale
        pos_a = Mw.inverted() @ pos

        pose, basis = {}, {}
        for b in order:
            n = b.name
            base = pose[b.parent.name] @ rel[n] if b.parent else rel[n].copy()
            m = base
            if n in absrot:
                m = (absrot[n].to_matrix() @ B[n].matrix_local.to_3x3()).to_4x4()
                m.translation = pos_a if n == hips else base.translation
            elif n in AIMS or n in neck_aim:
                j0, j1, lv = AIMS.get(n) or neck_aim[n]
                if P.get(j0) is not None and P.get(j1) is not None:
                    d = Mw3i @ (P[j1] - P[j0])
                    c = base.to_3x3() @ lv
                    if d.length > 1e-6 and c.length > 1e-6:
                        m = (c.rotation_difference(d).to_matrix() @ base.to_3x3()).to_4x4()
                        m.translation = base.translation
            pose[n] = m
        shift_w = Vector((0.0, 0.0, 0.0))
        if absolute:   # put the posed hip joints where the (scaled) track has them; the floor of the track meets the character's floor
            if first_hip is None:
                first_hip = hm.copy()
            cur = Mw @ mid(pose[R["l_thigh"]].translation, pose[R["r_thigh"]].translation)
            if root_xy == "track":   # the track's own positions (scaled about the world origin)
                shift_w.x, shift_w.y = hm.x * scale - cur.x, hm.y * scale - cur.y
            elif root_xy == "track_from_start":   # the track's movement, starting where the character stands
                shift_w.x = hipmid_rest_w.x + (hm.x - first_hip.x) * scale - cur.x
                shift_w.y = hipmid_rest_w.y + (hm.y - first_hip.y) * scale - cur.y
            if vertical == "track":
                shift_w.z = floor_joint_c + (hm.z - floor_t) * scale - cur.z
        if vertical == "ground_lock":
            shift_w.z = floor_c - feet_min_z(pose)
        if shift_w.length > 0:
            shift = Mw3i @ shift_w
            for n in under_hips:   # everything under the hips moves with them
                pose[n] = Matrix.Translation(shift) @ pose[n]
        for b in order:
            n = b.name
            if n not in keyed:
                continue
            base = pose[b.parent.name] @ rel[n] if b.parent else rel[n]
            mb = base.inverted() @ pose[n]
            pb = arm.pose.bones[n]
            q = mb.to_quaternion()
            if n in prev and q.dot(prev[n]) < 0:
                q.negate()
            prev[n] = q
            pb.rotation_quaternion = q
            pb.keyframe_insert("rotation_quaternion", frame=start + k)
            if n == hips:
                pb.location = mb.translation
                pb.keyframe_insert("location", frame=start + k)
    act = ad.action
    if act is None:
        raise ValueError("no frame had a visible torso (both hips and both shoulders): nothing to retarget")
    act.name = (O.get("name") or "mocap")[:60]
    stash(arm, act)
    ad.action = None
    for pb in arm.pose.bones:
        pb.matrix_basis = Matrix()
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.export_scene.gltf(filepath=dst, export_format="GLB", export_animations=True, export_skins=True, export_yup=True)
    return {"ok": True, "action": act.name, "frames": n_out, "scene_fps": sfps, "track_fps": tfps, "seconds": round((len(raw) - 1) / tfps, 2),
            "scale": round(scale, 4), "facing_yaw_deg": round(math.degrees(yaw), 1), "root_xy": root_xy, "vertical": vertical,
            "mapping": {r: R.get(r) for r in RN.ROLES}, "spine_chain": spine, "neck_chain": neck, "keyed_bones": len(keyed), "warnings": warn,
            "actions_in_file": [a.name for a in bpy.data.actions]}


def sample_track():
    """A character's own animation as a canonical absolute track (bone heads = joints), for accuracy tests and as a source to retarget from."""
    dst = extra[0]
    want = extra[1] if len(extra) > 1 else None
    load(src)
    arm = armature()
    R = roles_for(arm)
    acts = list(bpy.data.actions)
    act = next((a for a in acts if a.name == want), None) if want else (acts[0] if acts else None)
    if not act:
        raise ValueError("the file has no animation")
    ad = arm.animation_data or arm.animation_data_create()
    for t in ad.nla_tracks:
        t.mute = True
    assign_action(arm, act)
    pts = {"l_hip": ("l_thigh", 0), "r_hip": ("r_thigh", 0), "l_knee": ("l_shin", 0), "r_knee": ("r_shin", 0), "l_ankle": ("l_foot", 0),
           "r_ankle": ("r_foot", 0), "l_toe": ("l_toe", 0), "r_toe": ("r_toe", 0), "l_shoulder": ("l_upperarm", 0), "r_shoulder": ("r_upperarm", 0),
           "l_elbow": ("l_forearm", 0), "r_elbow": ("r_forearm", 0), "l_wrist": ("l_hand", 0), "r_wrist": ("r_hand", 0), "l_hand": ("l_hand", 1),
           "r_hand": ("r_hand", 1), "neck": ("head", 0), "head": ("head", 1)}
    pts = {j: v for j, v in pts.items() if R.get(v[0])}
    joints = list(pts)
    f0, f1 = int(act.frame_range[0]), int(act.frame_range[1])
    frames = []
    for f in range(f0, f1 + 1):
        bpy.context.scene.frame_set(f)
        row = []
        for j in joints:
            role, tail = pts[j]
            pb = arm.pose.bones[R[role]]
            p = arm.matrix_world @ (pb.tail if tail else pb.head)
            row.append([p.x, p.y, p.z, 1.0])
        frames.append(row)
    track = {"joints": joints, "fps": bpy.context.scene.render.fps / bpy.context.scene.render.fps_base, "root": "absolute", "frames": frames,
             "source": f"sampled from {os.path.basename(src)} / {act.name}"}
    json.dump(track, open(dst, "w", encoding="utf-8"))
    return {"ok": True, "action": act.name, "frames": len(frames), "joints": joints, "file": dst}


# ------------------------------------------------------------------ export
FBX_PRESETS = {
    "unity": dict(apply_unit_scale=True, apply_scale_options="FBX_SCALE_ALL", axis_forward="-Z", axis_up="Y", add_leaf_bones=False,
                  use_armature_deform_only=True, mesh_smooth_type="FACE", bake_anim_simplify_factor=0.0),
    "unreal": dict(apply_unit_scale=True, apply_scale_options="FBX_SCALE_UNITS", axis_forward="-Z", axis_up="Y", add_leaf_bones=False,
                   use_armature_deform_only=True, mesh_smooth_type="FACE", bake_anim_simplify_factor=0.0),
    "blender": dict(add_leaf_bones=False, bake_anim_simplify_factor=1.0),
    "generic": dict(add_leaf_bones=False),
}


def _prepare(content, keep):
    """Keeps the chosen animations (names; empty = all) and the chosen content (both, mesh, skeleton)."""
    arm = next(iter(sorted([o for o in bpy.context.scene.objects if o.type == "ARMATURE"], key=lambda o: -len(o.data.bones))), None)
    if arm and arm.animation_data:
        for t in list(arm.animation_data.nla_tracks):
            if keep and t.name not in keep and not any(s.action and s.action.name in keep for s in t.strips):
                arm.animation_data.nla_tracks.remove(t)
        arm.animation_data.action = None
    for a in list(bpy.data.actions):
        if keep and a.name not in keep:
            bpy.data.actions.remove(a)
    if content == "mesh":
        for o in [o for o in bpy.context.scene.objects if o.type == "MESH"]:
            for m in [m for m in o.modifiers if m.type == "ARMATURE"]:
                o.modifiers.remove(m)
            mw = o.matrix_world.copy()
            o.parent = None
            o.matrix_world = mw
        for o in [o for o in bpy.context.scene.objects if o.type == "ARMATURE"]:
            bpy.data.objects.remove(o)
        for a in list(bpy.data.actions):
            bpy.data.actions.remove(a)
        arm = None
    elif content == "skeleton":
        for o in [o for o in bpy.context.scene.objects if o.type in ("MESH", "CURVE", "SURFACE", "EMPTY") and o.type != "ARMATURE"]:
            bpy.data.objects.remove(o)
    return arm


def _combine(arm, name="Combined"):
    """Plays the kept animations one after another and bakes them into one action."""
    acts = [a for a in bpy.data.actions]
    if not acts:
        return None
    ad = arm.animation_data or arm.animation_data_create()
    for t in list(ad.nla_tracks):
        ad.nla_tracks.remove(t)
    frames = []   # (action, frame)
    for a in acts:
        frames += [(a, f) for f in range(int(a.frame_range[0]), int(a.frame_range[1]) + 1)]
    data = []
    for a, f in frames:
        assign_action(arm, a)
        bpy.context.scene.frame_set(f)
        data.append({pb.name: (pb.matrix_basis.to_quaternion(), pb.matrix_basis.translation.copy()) for pb in arm.pose.bones})
    ad.action = None
    for a in acts:
        bpy.data.actions.remove(a)
    for pb in arm.pose.bones:
        pb.rotation_mode = "QUATERNION"
    prev = {}
    for i, row in enumerate(data):
        for n, (q, t) in row.items():
            pb = arm.pose.bones[n]
            if n in prev and q.dot(prev[n]) < 0:
                q.negate()
            prev[n] = q
            pb.rotation_quaternion = q
            pb.location = t
            pb.keyframe_insert("rotation_quaternion", frame=1 + i)
            pb.keyframe_insert("location", frame=1 + i)
    act = ad.action
    act.name = name
    stash(arm, act)
    ad.action = None
    return act


def _write(path, fmt, preset, arm, single_action=None):
    bpy.ops.object.select_all(action="SELECT")
    if fmt in ("glb", "gltf"):
        bpy.ops.export_scene.gltf(filepath=path, export_format="GLB" if fmt == "glb" else "GLTF_SEPARATE", export_animations=True,
                                  export_skins=True, export_yup=True)
    elif fmt == "fbx":
        kw = dict(FBX_PRESETS.get(preset, FBX_PRESETS["generic"]))
        bpy.ops.export_scene.fbx(filepath=path, use_selection=False, object_types={"ARMATURE", "MESH"}, bake_anim=bool(bpy.data.actions),
                                 bake_anim_use_all_actions=True, bake_anim_use_nla_strips=False, **kw)
    elif fmt == "bvh":
        if not arm or not single_action:
            raise ValueError("BVH holds a skeleton and one animation")
        for t in (arm.animation_data.nla_tracks if arm.animation_data else []):
            t.mute = True
        assign_action(arm, single_action)
        bpy.context.view_layer.objects.active = arm
        arm.select_set(True)
        f0, f1 = int(single_action.frame_range[0]), int(single_action.frame_range[1])
        bpy.ops.export_anim.bvh(filepath=path, frame_start=f0, frame_end=f1, root_transform_only=False)
    else:
        raise ValueError("format: glb, gltf, fbx or bvh")


def _validate(path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    p = path.lower()
    if p.endswith((".glb", ".gltf")):
        bpy.ops.import_scene.gltf(filepath=path)
    elif p.endswith(".fbx"):
        bpy.ops.import_scene.fbx(filepath=path)
    elif p.endswith(".bvh"):
        bpy.ops.import_anim.bvh(filepath=path)
    objs = bpy.context.scene.objects
    arms = [o for o in objs if o.type == "ARMATURE"]
    return {"file": os.path.basename(path), "bytes": os.path.getsize(path), "meshes": sum(o.type == "MESH" for o in objs),
            "vertices": sum(len(o.data.vertices) for o in objs if o.type == "MESH"), "bones": max((len(a.data.bones) for a in arms), default=0),
            "animations": [{"name": a.name, "frames": [int(a.frame_range[0]), int(a.frame_range[1])]} for a in bpy.data.actions]}


def export():
    dst_dir, opts_f = extra[0], extra[1]
    O = json.load(open(opts_f, encoding="utf-8"))
    fmt, preset, content = O.get("fmt", "glb"), O.get("preset", "generic"), O.get("content", "both")
    keep = O.get("animations") or []
    anim_mode = O.get("anim_mode", "all")
    base = "".join(c if c.isalnum() or c in "-_" else "_" for c in (O.get("name") or "character"))[:60]
    load(src)
    available = [a.name for a in bpy.data.actions]
    chosen = [a for a in available if not keep or a in keep]
    if fmt == "bvh" and content == "mesh":
        raise ValueError("BVH has no mesh: choose skeleton")
    written = []
    if fmt == "bvh" or (anim_mode == "separate" and chosen and content != "mesh"):
        for a in chosen:
            load(src)
            arm = _prepare(content if fmt != "bvh" else "skeleton", [a])
            act = bpy.data.actions.get(a)
            p = os.path.join(dst_dir, f"{base}_{''.join(c if c.isalnum() or c in '-_' else '_' for c in a)[:60]}.{fmt}")
            _write(p, fmt, preset, arm, act)
            written.append(p)
    else:
        arm = _prepare(content, chosen if keep else [])
        if anim_mode == "combined" and arm and len(bpy.data.actions) > 1:
            _combine(arm, O.get("combined_name") or "Combined")
        p = os.path.join(dst_dir, f"{base}.{fmt}")
        _write(p, fmt, preset, arm)
        written.append(p)
    checks = [_validate(p) for p in written]
    return {"ok": True, "files": [os.path.basename(p) for p in written], "validation": checks, "available_animations": available,
            "exported_animations": chosen if content != "mesh" else [], "fmt": fmt, "preset": preset, "content": content, "anim_mode": anim_mode}


try:
    r = {"map": mapping, "apply": apply, "sample": sample_track, "export": export}[mode]()
    res.update(r)
    res["ok"] = r.get("ok", True)
except Exception as e:
    res["ok"] = False
    res["error"] = f"{type(e).__name__}: {e}"
    res["trace"] = traceback.format_exc()[-2000:]
json.dump(res, open(out, "w", encoding="utf-8"))
