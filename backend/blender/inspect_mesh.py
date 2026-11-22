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
ENCLOSED = 0.9          # median share of directions that meet the mesh next to a thin wall, above which it encloses a cavity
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
    # not the bone-display shape the glTF importer adds to every skinned file (an 80-triangle "Icosphere"; seen 23 Nov 2026: a rigged copy
    # of a mesh measured 80 triangles more than the mesh)
    shapes = {pb.custom_shape for a in bpy.context.scene.objects if a.type == "ARMATURE" for pb in a.pose.bones if pb.custom_shape}
    for s in shapes:
        bpy.data.objects.remove(s, do_unlink=True)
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

    # seam duplicates are merged inside each object only: separate parts of an assembly stay separate (welding across parts fused the
    # flat caps of neighbouring parts into 955 'non-manifold' edges on a segmented fan, 22 Nov 2026)
    bm = bmesh.new()
    raw_v = nonfinite = 0
    for o in objs:
        me = o.data.copy()
        me.transform(o.matrix_world)
        b1 = bmesh.new()
        b1.from_mesh(me)
        raw_v += len(b1.verts)
        nonfinite += sum(1 for v in b1.verts if not all(math.isfinite(c) for c in v.co))
        bmesh.ops.remove_doubles(b1, verts=b1.verts, dist=1e-6)
        b1.to_mesh(me)
        b1.free()
        bm.from_mesh(me)
        bpy.data.meshes.remove(me)
    bm.verts.index_update()      # several from_mesh calls leave each object's own numbering: renumber before counting pieces
    bm.edges.index_update()
    bm.faces.index_update()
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

    # self-intersections: triangle pairs that cross each other without sharing a vertex (BVH overlap of the mesh with itself).
    # Measured 22 Nov 2026: a crumpled game mesh 2,626 pairs on 23,988 triangles; good meshes 3 (raw generator, 699,514) and 30
    # (game mesh, 55,484). 0.5 s on 700k triangles.
    tb = bm.copy()
    bmesh.ops.triangulate(tb, faces=tb.faces[:])
    tb.faces.ensure_lookup_table()
    tt = BVHTree.FromBMesh(tb)
    fv = [frozenset(v.index for v in f.verts) for f in tb.faces]
    hit = set()
    npairs = 0
    for i, k in tt.overlap(tt):
        if i < k and not (fv[i] & fv[k]):
            npairs += 1
            hit.add(i)
            hit.add(k)
    res["self_intersections"] = {"pairs": npairs, "faces": len(hit), "share": round(len(hit) / max(1, len(tb.faces)), 5)}
    tb.free()

    # wall thickness (as process.py shell_walls): inward rays from sampled faces
    tree = BVHTree.FromBMesh(bm)
    rnd = random.Random(1)
    faces = list(bm.faces)
    pick = faces if len(faces) <= 1500 else rnd.sample(faces, 1500)
    eps, lim = size * 1e-4, size * 0.01
    from mathutils import Vector
    dirs = []
    for k in range(26):                                   # evenly spread directions (Fibonacci sphere)
        z = 1 - 2 * (k + 0.5) / 26
        r = math.sqrt(max(0.0, 1 - z * z))
        a = k * math.pi * (3 - math.sqrt(5))
        dirs.append(Vector((r * math.cos(a), r * math.sin(a), z)))

    def enclosed(p) -> float:
        """Share of directions from p that meet the mesh: about 1 inside a closed cavity, low in open air."""
        return sum(1 for dv in dirs if tree.ray_cast(p, dv, size * 3)[0] is not None) / len(dirs)
    walls, thin, encl = [], 0, []
    for f in pick:
        c, nv = f.calc_center_median(), f.normal
        if nv.length < 0.5:
            continue
        loc, _, _, d = tree.ray_cast(c - nv * eps, -nv, size * 2)
        if loc is None:
            continue
        walls.append(d)
        if d < lim and len(encl) < 400:
            # a hollow skin has a closed cavity on one side of its thin wall; a thin sheet such as a fan blade has open air on both
            # sides. Measured 22 Nov 2026: a fan's game mesh had 73 % thin walls, so thinness alone cannot tell them apart.
            off = max(eps * 10, size * 0.002)
            encl.append(max(enclosed(c + nv * off), enclosed(loc - nv * off)))
        if d < lim:
            thin += 1
    walls.sort()
    q = (lambda t: round(walls[int(t * (len(walls) - 1))] * 1000, 2)) if walls else (lambda t: None)
    share = thin / len(walls) if walls else 0.0
    encl.sort()
    enc_med = encl[len(encl) // 2] if encl else 0.0
    res["walls"] = {"sampled": len(pick), "inward_hits": len(walls), "thin_share": round(share, 3), "thin_limit_mm": round(lim * 1000, 2),
                    "wall_mm_p10_p50_p90": [q(0.1), q(0.5), q(0.9)], "enclosure_median": round(enc_med, 3),
                    "hollow_skin": bool(len(walls) >= 50 and share >= 0.5 and enc_med >= ENCLOSED)}
    bm.free()
    res["ok"] = True
except Exception as e:  # noqa
    res["error"] = f"{type(e).__name__}: {e}"
json.dump(res, open(out, "w", encoding="utf-8"), indent=1)
