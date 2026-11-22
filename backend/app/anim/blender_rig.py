"""Runs inside Blender (headless). Character analysis and rig deformation tests for Mesh2Motion Studio / RGB Mocap.

modes:
  analyse  <in.glb|fbx|obj> -> skeleton (bones, hierarchy), skin weights (coverage, max influences, normalisation), animations, bounding box,
           ground offset, facing, T-pose / A-pose estimate (from the upper-arm bones when rigged, from the mesh silhouette when not)
  deform   <in.glb>          -> poses the rig (arm raise, elbow bend, knee bend, leg raise, spine twist, head turn) and measures what the skin
           does: edges stretched > 2x or squashed < 0.35x (tearing / collapse), vertices far from the moved limb that move anyway
           (wrong influence), volume change of the posed mesh.
"""
import json, math, sys, traceback

import bpy
import bmesh
from mathutils import Euler, Matrix, Vector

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
    elif p.endswith(".obj"):
        bpy.ops.wm.obj_import(filepath=path)
    else:
        raise ValueError("unsupported file type")
    bpy.context.view_layer.update()


def meshes():
    """The model's meshes: not the display shapes the glTF importer makes for bones (an "Icosphere" far below the feet)."""
    shapes = {pb.custom_shape for a in bpy.context.scene.objects if a.type == "ARMATURE" for pb in a.pose.bones if pb.custom_shape}
    return [o for o in bpy.context.scene.objects if o.type == "MESH" and o not in shapes]


def world_verts(o, depsgraph=None):
    if depsgraph:
        ev = o.evaluated_get(depsgraph)
        me = ev.to_mesh()
        vs = [ev.matrix_world @ v.co for v in me.vertices]
        ev.to_mesh_clear()
        return vs
    return [o.matrix_world @ v.co for v in o.data.vertices]


sys.path.insert(0, __import__("os").path.dirname(__file__))
import rig_names  # noqa: E402  shared bone-role table (Mixamo, Mesh2Motion / Unreal, Rigify, Unity humanoid)

NAMES = rig_names.NAMES


def find_bone(arm, key):
    n = rig_names.find([b.name for b in arm.data.bones], key)
    return arm.data.bones[n] if n else None


def pose_type_from_arm(arm):
    b = find_bone(arm, "l_upperarm") or find_bone(arm, "r_upperarm")
    if not b:
        return None, None
    v = (arm.matrix_world.to_3x3() @ (b.tail_local - b.head_local)).normalized()
    ang = math.degrees(math.asin(max(-1.0, min(1.0, -v.z))))   # degrees below horizontal
    return ("T-pose" if ang < 20 else "A-pose" if ang < 60 else "arms down"), round(ang, 1)


def pose_type_from_mesh(vs, bb_min, bb_max):
    """Unrigged: at which height is the body widest? Arms out at shoulder height = T-pose; widest lower and narrower = A-pose."""
    H = bb_max.z - bb_min.z
    if H <= 0:
        return None, None
    bands = 40
    width = [0.0] * bands
    for v in vs:
        i = min(bands - 1, int((v.z - bb_min.z) / H * bands))
        width[i] = max(width[i], abs(v.x - (bb_min.x + bb_max.x) / 2))
    i_max = max(range(bands), key=lambda i: width[i])
    rel = (i_max + 0.5) / bands
    span = 2 * width[i_max] / H
    if span < 0.55:
        return "arms down", round(rel, 2)
    return ("T-pose" if rel > 0.72 else "A-pose"), round(rel, 2)


def analyse():
    load(src)
    ms, arms = meshes(), [o for o in bpy.context.scene.objects if o.type == "ARMATURE"]
    vs = [v for o in ms for v in world_verts(o)]
    if not vs:
        raise ValueError("no mesh in the file")
    mn = Vector((min(v.x for v in vs), min(v.y for v in vs), min(v.z for v in vs)))
    mx = Vector((max(v.x for v in vs), max(v.y for v in vs), max(v.z for v in vs)))
    size = mx - mn
    r = {"meshes": [{"name": o.name, "vertices": len(o.data.vertices), "faces": len(o.data.polygons), "materials": len(o.data.materials)} for o in ms],
         "bbox_m": [round(size.x, 4), round(size.y, 4), round(size.z, 4)], "ground_offset_m": round(mn.z, 4),
         "up_axis": "Z (Blender) / Y (glTF)", "height_m": round(size.z, 4),
         "proportions": {"width_to_height": round(size.x / max(size.z, 1e-9), 3), "depth_to_height": round(size.y / max(size.z, 1e-9), 3)}}
    r["orientation_note"] = "upright" if size.z >= max(size.x, size.y) * 0.8 else ("lying down or very wide: check orientation" if size.z < 0.6 * max(size.x, size.y) else "wide pose")
    r["rigged"] = bool(arms)
    if arms:
        arm = arms[0]
        bones = arm.data.bones
        r["skeleton"] = {"armature": arm.name, "bones": len(bones), "roots": [b.name for b in bones if not b.parent],
                         "hierarchy": [{"name": b.name, "parent": b.parent.name if b.parent else None} for b in bones][:400]}
        pt, ang = pose_type_from_arm(arm)
        r["pose"] = {"type": pt or pose_type_from_mesh(vs, mn, mx)[0], "upper_arm_below_horizontal_deg": ang, "method": "upper-arm bone" if pt else "silhouette"}
        weighted = total = over4 = unnorm = 0
        for o in ms:
            gi = {g.index: g.name for g in o.vertex_groups}
            names = {b.name for b in bones}
            for v in o.data.vertices:
                total += 1
                ws = [g.weight for g in v.groups if gi.get(g.group) in names and g.weight > 1e-4]
                if ws:
                    weighted += 1
                    over4 += len(ws) > 4
                    unnorm += abs(sum(ws) - 1.0) > 0.02
        r["skin"] = {"vertices": total, "weighted": weighted, "coverage": round(weighted / max(total, 1), 4), "more_than_4_influences": over4,
                     "not_normalised": unnorm, "bound": any(m.type == "ARMATURE" for o in ms for m in o.modifiers) or any(o.parent == arm for o in ms)}
    else:
        pt, rel = pose_type_from_mesh(vs, mn, mx)
        r["pose"] = {"type": pt, "widest_at_height_fraction": rel, "method": "silhouette"}
    r["animations"] = [{"name": a.name, "frames": [int(a.frame_range[0]), int(a.frame_range[1])], "fps": bpy.context.scene.render.fps} for a in bpy.data.actions]
    return r


def _volume(verts, o):
    """Signed volume of a mesh from given vertex positions (posed or at rest); open meshes give a number that is still comparable."""
    m = o.data
    m.calc_loop_triangles()
    v = 0.0
    for t in m.loop_triangles:
        a, b, c = verts[t.vertices[0]], verts[t.vertices[1]], verts[t.vertices[2]]
        v += a.dot(b.cross(c)) / 6.0
    return v


def seg_dist(p, a, b):
    ab = b - a
    t = 0.0 if ab.length_squared < 1e-12 else max(0.0, min(1.0, (p - a).dot(ab) / ab.length_squared))
    return (p - (a + ab * t)).length


TESTS = [("arm_raise", "l_upperarm", Euler((0, 0, math.radians(-70)))), ("elbow_bend", "l_forearm", Euler((math.radians(90), 0, 0))),
         ("knee_bend", "l_shin", Euler((math.radians(-90), 0, 0))), ("leg_raise", "l_thigh", Euler((math.radians(-60), 0, 0))),
         ("spine_twist", "spine", Euler((0, math.radians(35), 0))), ("head_turn", "head", Euler((0, math.radians(45), 0)))]


def deform(path=None, render=None):
    """render: optional callable(name) called with each pose set (the pipeline renders a picture of every test pose)."""
    load(path or src)
    arms = [o for o in bpy.context.scene.objects if o.type == "ARMATURE"]
    ms = [o for o in meshes() if any(m.type == "ARMATURE" for m in o.modifiers)]
    if not arms or not ms:
        raise ValueError("the character is not rigged (no armature bound to a mesh)")
    arm = arms[0]
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="POSE")
    for pb in arm.pose.bones:
        pb.rotation_mode = "XYZ"; pb.rotation_euler = (0, 0, 0); pb.location = (0, 0, 0)
    dg = bpy.context.evaluated_depsgraph_get()
    rest = {o.name: world_verts(o, dg) for o in ms}
    edges = {o.name: [(e.vertices[0], e.vertices[1]) for e in o.data.edges] for o in ms}
    H = max(v.z for vs in rest.values() for v in vs) - min(v.z for vs in rest.values() for v in vs)
    out = []
    for name, key, rot in TESTS:
        b = find_bone(arm, key)
        if not b:
            out.append({"test": name, "skipped": f"no {key} bone found"})
            continue
        pb = arm.pose.bones[b.name]
        pb.rotation_euler = rot
        bpy.context.view_layer.update()
        dg = bpy.context.evaluated_depsgraph_get()
        stretched = squashed = n_e = 0
        moved_far = 0
        chain = {b.name} | {c.name for c in b.children_recursive}   # the posed bone and every bone below it
        Mw = arm.matrix_world
        segs = [(Mw @ arm.data.bones[n].head_local, Mw @ arm.data.bones[n].tail_local) for n in chain]
        distant = 0
        for o in ms:   # vertices weighted to this chain but far from all of its bones: influence painted onto the wrong body part
            gi = {g.index: g.name for g in o.vertex_groups}
            for vi, v0 in enumerate(rest[o.name]):
                if sum(g.weight for g in o.data.vertices[vi].groups if gi.get(g.group) in chain) >= 0.25 and min(seg_dist(v0, a, c) for a, c in segs) > 0.25 * H:
                    distant += 1
        for o in ms:
            posed = world_verts(o, dg)
            r0 = rest[o.name]
            for a, c in edges[o.name]:
                l0 = (r0[a] - r0[c]).length
                if l0 < 1e-7:
                    continue
                k = (posed[a] - posed[c]).length / l0
                n_e += 1
                stretched += k > 2.0
                squashed += k < 0.35
            # a vertex with no weight on the posed bone or any bone below it must not move: if it does, influence leaks into other body parts
            gi = {g.index: g.name for g in o.vertex_groups}
            for vi, (v0, v1) in enumerate(zip(r0, posed)):
                if (v1 - v0).length > 0.02 * H:
                    w = sum(g.weight for g in o.data.vertices[vi].groups if gi.get(g.group) in chain)
                    if w < 0.01:
                        moved_far += 1
        problems = []
        if stretched / max(n_e, 1) > 0.002: problems.append("mesh tearing / extreme stretching")
        if squashed / max(n_e, 1) > 0.004: problems.append("collapse (e.g. shoulder / elbow / knee pinching)")
        if moved_far > 20: problems.append("vertices far from the joint move: wrong bone influence")
        if distant > 20: problems.append(f"{distant} vertices far from {b.name} are weighted to it: wrong bone influence")
        vol0 = sum(_volume(rest[o.name], o) for o in ms)
        vol1 = sum(_volume(world_verts(o, dg), o) for o in ms)
        out.append({"test": name, "bone": b.name, "edges": n_e, "stretched": stretched, "squashed": squashed, "far_vertices_moved": moved_far,
                    "distant_weighted": distant, "stretched_share": round(stretched / max(n_e, 1), 5), "squashed_share": round(squashed / max(n_e, 1), 5),
                    "volume_change": round((vol1 - vol0) / vol0, 4) if abs(vol0) > 1e-12 else None,
                    "ok": not problems, "problems": problems})
        if render:
            render(name)
        pb.rotation_euler = (0, 0, 0)
    bpy.ops.object.mode_set(mode="OBJECT")
    ran = [t for t in out if "ok" in t]
    return {"tests": out, "passed": sum(t["ok"] for t in ran), "ran": len(ran), "ok": bool(ran) and all(t["ok"] for t in ran)}


def export_glb(path, animations=True):
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.export_scene.gltf(filepath=path, export_format="GLB", export_animations=animations, export_skins=True, export_yup=True)


def rigged_parts():
    arms = [o for o in bpy.context.scene.objects if o.type == "ARMATURE"]
    ms = [o for o in meshes() if any(m.type == "ARMATURE" for m in o.modifiers)]
    if not arms or not ms:
        raise ValueError("the character is not rigged (no armature bound to a mesh): rig it in the Rig & skin tab first")
    return arms[0], ms


def topose():
    """Converts a rigged character's rest pose to a T-pose (arms horizontal) or an A-pose (arms 45 degrees down): poses both upper arms, bakes the
    skin into the meshes at that pose, and makes it the armature's new rest pose. Animations made for the old rest pose are dropped (they would
    play wrong); re-apply them from the library."""
    target, dst = extra[0].upper(), extra[1]
    want = math.radians(0.0 if target == "T" else 45.0)
    load(src)
    arm, ms = rigged_parts()
    if any(o.data.shape_keys for o in ms):
        raise ValueError("a mesh has shape keys (blend shapes); changing the rest pose would lose them, so it is not done automatically")
    before = pose_type_from_arm(arm)
    dropped = [a.name for a in bpy.data.actions]
    for o in [arm] + ms:
        o.animation_data_clear()
    for a in list(bpy.data.actions):
        bpy.data.actions.remove(a)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="POSE")
    for pb in arm.pose.bones:
        pb.matrix_basis = Matrix()
    bpy.context.view_layer.update()   # parents must be at rest before the arms are posed (the import leaves frame 1 of an animation applied)
    Mw = arm.matrix_world.to_3x3().normalized()
    done = []
    for key, side in (("l_upperarm", 1.0), ("r_upperarm", -1.0)):
        b = find_bone(arm, key)
        if not b:
            raise ValueError(f"no {key} bone found: bone names this tool knows: {', '.join(NAMES[key])}")
        v = (b.tail_local - b.head_local).normalized()
        vw = (Mw @ v).normalized()
        h = Vector((vw.x, vw.y, 0.0))
        if h.length < 1e-4:
            h = Vector((side, 0.0, 0.0))
        h.normalize()
        t = (Mw.inverted() @ (h * math.cos(want) + Vector((0.0, 0.0, -math.sin(want))))).normalized()
        R = v.rotation_difference(t).to_matrix().to_4x4()
        M = b.matrix_local.copy()
        head = M.translation.copy()
        arm.pose.bones[b.name].matrix = Matrix.Translation(head) @ R @ Matrix.Translation(-head) @ M
        bpy.context.view_layer.update()
        done.append(b.name)
    bpy.ops.object.mode_set(mode="OBJECT")
    for o in ms:   # bake the posed skin into the mesh, then bind it again
        mod = next(m for m in o.modifiers if m.type == "ARMATURE")
        name, obj, idx = mod.name, mod.object, list(o.modifiers).index(mod)
        with bpy.context.temp_override(object=o, active_object=o, selected_objects=[o], selected_editable_objects=[o]):
            bpy.ops.object.modifier_apply(modifier=name)
            m2 = o.modifiers.new(name, "ARMATURE")
            m2.object = obj
            bpy.ops.object.modifier_move_to_index(modifier=name, index=idx)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="POSE")
    bpy.ops.pose.select_all(action="SELECT")
    bpy.ops.pose.armature_apply(selected=False)
    bpy.ops.object.mode_set(mode="OBJECT")
    after = pose_type_from_arm(arm)
    export_glb(dst, animations=False)
    return {"ok": True, "target": target, "before": {"type": before[0], "deg": before[1]}, "after": {"type": after[0], "deg": after[1]},
            "bones": done, "dropped_animations": dropped, "file": dst}


def break_weights():
    """TEST ONLY: moves the left thigh's skin weights onto the head bone, to check that the deformation test catches a broken rig."""
    dst = extra[0]
    load(src)
    arm, ms = rigged_parts()
    th, hd = find_bone(arm, "l_thigh"), find_bone(arm, "head")
    moved = 0
    for o in ms:
        g_th, g_hd = o.vertex_groups.get(th.name), o.vertex_groups.get(hd.name) or o.vertex_groups.new(name=hd.name)
        if not g_th:
            continue
        for v in o.data.vertices:
            for g in v.groups:
                if g.group == g_th.index and g.weight > 0:
                    g_hd.add([v.index], g.weight, "ADD")
                    moved += 1
        g_th.remove([v.index for v in o.data.vertices])
    export_glb(dst)
    return {"ok": True, "moved_vertices": moved, "file": dst}


if __name__ == "__main__" and mode in ("analyse", "deform", "topose", "_break"):   # blender_autorig.py imports this file for its helpers
    try:
        res.update({"analyse": analyse, "deform": deform, "topose": topose, "_break": break_weights}[mode]())
        res["ok"] = True if mode == "analyse" else res.get("ok", False)
        res["done"] = True
    except Exception as e:
        res["error"] = f"{type(e).__name__}: {e}"
        res["trace"] = traceback.format_exc()[-1500:]
    json.dump(res, open(out, "w", encoding="utf-8"))
