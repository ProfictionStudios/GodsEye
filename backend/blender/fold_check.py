"""Runs inside Blender (headless): how much of a game mesh is folded or crumpled compared with the generated high poly it was made from.

argv after "--": game.glb high.glb out.json
For every game-mesh face: the nearest point of the high-poly surface (BVH) and that surface's normal there. A face whose normal points
more than 90 degrees away from it is folded over (it faces into the model), one more than 2 % of the model's size away from the surface is
loose debris. Shares are by area. Written 22 Nov 2026 after a rock whose decimation fallback crumpled the surface while every edge count
said "closed" and its silhouettes were complete.
"""
import json
import sys

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

args = sys.argv[sys.argv.index("--") + 1:]
game, high, out = args[0], args[1], args[2]
res = {"ok": False}


def load(path):
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=path)
    new = [o for o in bpy.data.objects if o not in before]
    shapes = {pb.custom_shape for a in new if a.type == "ARMATURE" for pb in a.pose.bones if pb.custom_shape}
    return [o for o in new if o.type == "MESH" and o not in shapes]


try:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    hs = load(high)
    dg = bpy.context.evaluated_depsgraph_get()
    verts, polys = [], []
    for o in hs:   # one BVH over every high-poly part, in world space
        ev = o.evaluated_get(dg)
        me = ev.to_mesh()
        base = len(verts)
        verts += [o.matrix_world @ v.co for v in me.vertices]
        polys += [[base + i for i in p.vertices] for p in me.polygons]
        ev.to_mesh_clear()
    bvh = BVHTree.FromPolygons(verts, polys)
    lo = Vector((min(v.x for v in verts), min(v.y for v in verts), min(v.z for v in verts)))
    hi_ = Vector((max(v.x for v in verts), max(v.y for v in verts), max(v.z for v in verts)))
    size = (hi_ - lo).length
    gs = load(game)
    gv = [o.matrix_world @ v.co for o in gs for v in o.data.vertices]
    glo = Vector((min(v.x for v in gv), min(v.y for v in gv), min(v.z for v in gv)))
    ghi = Vector((max(v.x for v in gv), max(v.y for v in gv), max(v.z for v in gv)))
    k = size / max((ghi - glo).length, 1e-9)   # a game mesh scaled to real size afterwards: compare it at the high poly's size and place
    gc, hc = (glo + ghi) / 2, (lo + hi_) / 2
    res["aligned_scale"] = round(k, 4)
    area = folded = far = 0.0
    n = 0
    for o in gs:
        mw, n3 = o.matrix_world, o.matrix_world.to_3x3().inverted().transposed()
        for p in o.data.polygons:
            a = p.area
            c = hc + (mw @ p.center - gc) * k
            nrm = (n3 @ p.normal).normalized()
            loc, hn, _, d = bvh.find_nearest(c)
            if loc is None:
                continue
            n += 1
            area += a
            if d > 0.02 * size:
                far += a
                continue
            if nrm.dot(hn) < 0:
                folded += a
    # (a per-edge crease measure, normals meeting at more than 120 degrees, read 0 % on the crumpled rock: its folds turn over several
    # faces, so only this comparison with the generated surface catches them)
    # Only meaningful against a solid generated mesh: a hollow skin (two walls facing apart, see process.py shell_walls) faces every way,
    # which read 17.7 % "folded" on a clean reduction of such a skin; the job skips this check for skins.
    res.update({"ok": True, "faces": n, "folded_share": round(folded / area, 4) if area else 0.0, "far_share": round(far / area, 4) if area else 0.0,
                "size_m": round(size, 4)})
except Exception as e:  # noqa
    res = {"ok": False, "error": f"{type(e).__name__}: {e}"}
json.dump(res, open(out, "w", encoding="utf-8"))
