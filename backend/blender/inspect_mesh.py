"""Deterministic mesh inspection (Blender, headless): every number a pipeline validation needs about one mesh file.

argv after "--": mesh_file out.json
Measured after merging duplicate vertices (generators split vertices along UV seams, so raw open-edge counts are mostly seams):
open (boundary), non-manifold, wire and inconsistently wound edges; degenerate faces; duplicate and non-finite vertices; connected
components with their volume, area and open edges; total signed volume; size; triangles / quads / n-gons; materials, images and UV
layers; and wall thickness (rays cast inward from sampled faces: a hollow skin has walls under 1 % of the model's size).
"""
import json
import math
import random
import sys

import bmesh
import bpy
from mathutils.bvhtree import BVHTree

args = sys.argv[sys.argv.index("--") + 1:]
src, out = args[0], args[1]
res = {"ok": False, "file": src}


def load(path):
    ext = path.lower().rsplit(".", 1)[-1]
    if ext in ("glb", "gltf"):
        bpy.ops.import_scene.gltf(filepath=path)
    elif ext == "obj":
        bpy.ops.wm.obj_import(filepath=path)
    elif ext == "fbx":
        bpy.ops.import_scene.fbx(filepath=path)
    elif ext == "stl":
        bpy.ops.wm.stl_import(filepath=path)
    else:
        raise RuntimeError(f"unsupported mesh file type .{ext}")


try:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    load(src)
    objs = [o for o in bpy.context.scene.objects if o.type == "MESH"]
    if not objs:
        raise RuntimeError("the file holds no mesh")
    tri = quad = ngon = game_tris = 0
    for o in objs:
        for p in o.data.polygons:
            n = p.loop_total
            game_tris += n - 2
            if n == 3:
                tri += 1
            elif n == 4:
                quad += 1
            else:
                ngon += 1
    res.update({"objects": len(objs), "materials": len({m.name for o in objs for m in o.data.materials if m}),
                "images": len([i for i in bpy.data.images if i.size[0] > 0]),
                "uv_layers": max(len(o.data.uv_layers) for o in objs), "faces": tri + quad + ngon, "triangles": tri, "quads": quad,
                "ngons": ngon, "game_triangles": game_tris})

    bm = bmesh.new()
    for o in objs:
        me = o.data.copy()
        me.transform(o.matrix_world)
        bm.from_mesh(me)
        bpy.data.meshes.remove(me)
    raw_v = len(bm.verts)
    nonfinite = sum(1 for v in bm.verts if not all(math.isfinite(c) for c in v.co))
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-6)
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.normal_update()

    # connected components: union-find over vertices
    parent = list(range(len(bm.verts)))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for e in bm.edges:
        a, b = find(e.verts[0].index), find(e.verts[1].index)
        if a != b:
            parent[a] = b
    label = [find(i) for i in range(len(parent))]

    comps = {}
    def comp(k):
        c = comps.get(k)
        if c is None:
            c = comps[k] = {"faces": 0, "volume": 0.0, "area": 0.0, "open_edges": 0}
        return c

    boundary = nonman = wire = incons = 0
    for e in bm.edges:
        n = len(e.link_faces)
        if n == 0:
            wire += 1
        elif n == 1:
            boundary += 1
            comp(label[e.verts[0].index])["open_edges"] += 1
        elif n > 2:
            nonman += 1
        else:
            lp = e.link_loops
            if lp[0].vert == lp[1].vert:      # both faces run along the edge the same way: opposite orientation
                incons += 1
    degenerate = 0
    for f in bm.faces:
        a = f.calc_area()
        if a < 1e-12:
            degenerate += 1
        c = comp(label[f.verts[0].index])
        c["faces"] += 1
        c["area"] += a
        vs = [v.co for v in f.verts]
        for i in range(1, len(vs) - 1):
            c["volume"] += vs[0].dot(vs[i].cross(vs[i + 1])) / 6.0
    co = [v.co for v in bm.verts]
    lo = [min(v[i] for v in co) for i in range(3)]
    hi = [max(v[i] for v in co) for i in range(3)]
    size = math.dist(lo, hi)
    cl = sorted(comps.values(), key=lambda c: -c["faces"])
    res.update({"vertices": len(bm.verts), "vertices_raw": raw_v, "duplicate_vertices": raw_v - len(bm.verts), "nonfinite_vertices": nonfinite,
                "edges": len(bm.edges), "boundary_edges": boundary, "non_manifold_edges": nonman, "wire_edges": wire,
                "inconsistent_winding_edges": incons, "degenerate_faces": degenerate, "components": len(cl),
                "components_closed": sum(1 for c in cl if c["open_edges"] == 0),
                "largest_components": [{"faces": c["faces"], "volume_m3": round(c["volume"], 6), "area_m2": round(c["area"], 5),
                                        "open_edges": c["open_edges"]} for c in cl[:12]],
                "signed_volume_m3": round(sum(c["volume"] for c in cl), 6), "area_m2": round(sum(c["area"] for c in cl), 5),
                "dimensions_m": [round(hi[i] - lo[i], 5) for i in range(3)], "size_m": round(size, 5)})

    # wall thickness (as process.py shell_walls): inward rays from sampled faces
    tree = BVHTree.FromBMesh(bm)
    rnd = random.Random(1)
    faces = list(bm.faces)
    pick = faces if len(faces) <= 1500 else rnd.sample(faces, 1500)
    eps, lim = size * 1e-4, size * 0.01
    walls, thin = [], 0
    for f in pick:
        c, nv = f.calc_center_median(), f.normal
        if nv.length < 0.5:
            continue
        loc, _, _, d = tree.ray_cast(c - nv * eps, -nv, size * 2)
        if loc is None:
            continue
        walls.append(d)
        thin += d < lim
    walls.sort()
    q = (lambda t: round(walls[int(t * (len(walls) - 1))] * 1000, 2)) if walls else (lambda t: None)
    share = thin / len(walls) if walls else 0.0
    res["walls"] = {"sampled": len(pick), "inward_hits": len(walls), "thin_share": round(share, 3), "thin_limit_mm": round(lim * 1000, 2),
                    "wall_mm_p10_p50_p90": [q(0.1), q(0.5), q(0.9)], "hollow_skin": bool(len(walls) >= 50 and share >= 0.5)}
    bm.free()
    res["ok"] = True
except Exception as e:  # noqa
    res["error"] = f"{type(e).__name__}: {e}"
json.dump(res, open(out, "w", encoding="utf-8"), indent=1)
