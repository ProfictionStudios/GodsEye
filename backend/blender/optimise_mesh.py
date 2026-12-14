"""Local mesh optimisation (Blender, headless): clean-up and simplification, written as ONE new mesh. This is not retopology: the
faces are reduced or merged, never rebuilt as a new quad layout (that is the retopo stage). The input file is only read.

argv after "--": in_mesh out.glb cfg.json report.json
cfg.json: {"ops": [...], "target_tris": 100000, "merge_mm": 0.1, "dissolve_deg": 5.0, "planar_deg": 5.0, "voxel_mm": 2.0,
           "fragment_share": 0.002, "samples": 30000}
Operations (always run in this order, whatever order they are listed in):
  merge_by_distance  merge vertices closer than merge_mm (duplicate geometry) and delete faces that use the same vertices twice
  remove_degenerate  dissolve zero-area faces and zero-length edges
  remove_loose       delete loose vertices and edges, and pieces smaller than fragment_share of the faces (never the largest piece)
  recalc_normals     make every face point outward (consistent winding)
  limited_dissolve   merge faces that lie flat within dissolve_deg, keeping UV seams and material borders (n-gons; triangulated on export)
  planar             Blender's planar decimation at planar_deg, same limits: big savings on hard-surface props, little on organic shapes
  decimate           collapse decimation to target_tris triangles: keeps the shape, not the edge flow (props, background, LOD sources)
  voxel_remesh       rebuild a closed surface at voxel_mm. Closes holes and joins pieces, but features thinner than about 2 voxels
                     disappear and colours / UVs are dropped. Only run when asked; the report says what was lost.
Every step records triangles, faces, vertices, pieces and open edges. The result is compared with the input: surface distance both
ways (input -> result finds lost parts and holes, result -> input finds spikes), sampled, in mm, and the size change.
"""
import json
import math
import random
import sys
import time

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

args = sys.argv[sys.argv.index("--") + 1:]
src, out, cfg_path, rep_path = args[0], args[1], args[2], args[3]
cfg = json.load(open(cfg_path, encoding="utf-8"))
ORDER = ["merge_by_distance", "remove_degenerate", "remove_loose", "recalc_normals", "limited_dissolve", "planar", "decimate", "voxel_remesh"]
rep = {"ok": False, "steps": []}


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


def meshes():
    return [o for o in bpy.context.scene.objects if o.type == "MESH"]


def tris_of(me):
    return sum(len(p.vertices) - 2 for p in me.polygons)


def pieces(bm):
    """Connected pieces (by shared edges): their face counts, largest first."""
    bm.faces.ensure_lookup_table()
    seen, sizes = set(), []
    for f0 in bm.faces:
        if f0.index in seen:
            continue
        stack, n = [f0], 0
        seen.add(f0.index)
        while stack:
            f = stack.pop()
            n += 1
            for e in f.edges:
                for g in e.link_faces:
                    if g.index not in seen:
                        seen.add(g.index)
                        stack.append(g)
        sizes.append(n)
    return sorted(sizes, reverse=True)


def stats():
    t = f = v = oe = 0
    pcs = []
    for o in meshes():
        me = o.data
        t += tris_of(me)
        f += len(me.polygons)
        v += len(me.vertices)
        bm = bmesh.new()
        bm.from_mesh(me)
        oe += sum(1 for e in bm.edges if len(e.link_faces) == 1)
        pcs += pieces(bm)
        bm.free()
    return {"triangles": t, "faces": f, "vertices": v, "pieces": len(pcs), "open_edges": oe}


def world_tris():
    """All triangles in world space (for the distance measurements)."""
    verts, polys = [], []
    for o in meshes():
        dg = bpy.context.evaluated_depsgraph_get()
        me = o.evaluated_get(dg).to_mesh()
        me.calc_loop_triangles()
        base = len(verts)
        mw = o.matrix_world
        verts += [mw @ v.co for v in me.vertices]
        polys += [tuple(base + i for i in lt.vertices) for lt in me.loop_triangles]
        o.evaluated_get(dg).to_mesh_clear()
    return verts, polys


def sample(verts, polys, n, rng):
    """n points spread over the surface by area."""
    areas = []
    for p in polys:
        a, b, c = verts[p[0]], verts[p[1]], verts[p[2]]
        areas.append(((b - a).cross(c - a)).length / 2)
    total = sum(areas) or 1.0
    cum, s = [], 0.0
    for a in areas:
        s += a
        cum.append(s / total)
    pts = []
    import bisect
    for _ in range(n):
        i = min(bisect.bisect_left(cum, rng.random()), len(polys) - 1)
        a, b, c = (verts[k] for k in polys[i])
        r1, r2 = rng.random(), rng.random()
        if r1 + r2 > 1:
            r1, r2 = 1 - r1, 1 - r2
        pts.append(a + (b - a) * r1 + (c - a) * r2)
    return pts


def distances(pts, bvh):
    d = []
    for p in pts:
        hit = bvh.find_nearest(p)
        d.append((hit[0] - p).length if hit[0] is not None else float("inf"))
    d.sort()
    return d


def pct(d, q):
    return d[min(len(d) - 1, int(q * (len(d) - 1)))] if d else 0.0


def bbox():
    lo, hi = Vector((1e18,) * 3), Vector((-1e18,) * 3)
    for o in meshes():
        for c in o.bound_box:
            w = o.matrix_world @ Vector(c)
            lo = Vector(map(min, lo, w))
            hi = Vector(map(max, hi, w))
    return lo, hi


def apply_modifier(o, mod):
    """Bake one modifier into the mesh without needing a UI context (background mode)."""
    dg = bpy.context.evaluated_depsgraph_get()
    new = bpy.data.meshes.new_from_object(o.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg)
    o.modifiers.remove(mod)
    old = o.data
    o.data = new
    if old.users == 0:
        bpy.data.meshes.remove(old)


def run():
    t0 = time.time()
    bpy.ops.wm.read_factory_settings(use_empty=True)
    load(src)
    objs = meshes()
    if not objs:
        raise RuntimeError("the file has no mesh")
    lo, hi = bbox()
    size = max((hi - lo).length, 1e-9)
    dims_before = [round(x, 5) for x in (hi - lo)]
    before = stats()
    rep["before"] = before
    verts0, polys0 = world_tris()
    bvh0 = BVHTree.FromPolygons(verts0, polys0)
    rng = random.Random(7)
    n = int(cfg.get("samples") or 30000)
    pts0 = sample(verts0, polys0, n, rng)

    ops = [o for o in ORDER if o in (cfg.get("ops") or [])]
    unknown = [o for o in (cfg.get("ops") or []) if o not in ORDER]
    if unknown:
        raise RuntimeError(f"unknown operation(s): {', '.join(unknown)}")
    if not ops:
        raise RuntimeError("no operation chosen")
    keep_materials = True
    for op in ops:
        t1 = time.time()
        step = {"op": op}
        if op in ("merge_by_distance", "remove_degenerate", "remove_loose", "recalc_normals", "limited_dissolve"):
            for o in meshes():
                bm = bmesh.new()
                bm.from_mesh(o.data)
                if op == "merge_by_distance":
                    dist = float(cfg.get("merge_mm", 0.1)) / 1000.0
                    nv = len(bm.verts)
                    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=dist)
                    step["merged_vertices"] = step.get("merged_vertices", 0) + nv - len(bm.verts)
                    seen, dup = set(), []
                    for f in bm.faces:                     # faces over the same vertices twice
                        k = tuple(sorted(v.index for v in f.verts))
                        if k in seen:
                            dup.append(f)
                        else:
                            seen.add(k)
                    if dup:
                        bmesh.ops.delete(bm, geom=dup, context="FACES_ONLY")
                    step["duplicate_faces"] = step.get("duplicate_faces", 0) + len(dup)
                    step["merge_mm"] = float(cfg.get("merge_mm", 0.1))
                elif op == "remove_degenerate":
                    nf = len(bm.faces)
                    bmesh.ops.dissolve_degenerate(bm, edges=bm.edges, dist=1e-7 * size)
                    step["faces_removed"] = step.get("faces_removed", 0) + nf - len(bm.faces)
                elif op == "remove_loose":
                    loose_v = [v for v in bm.verts if not v.link_faces]
                    loose_e = [e for e in bm.edges if not e.link_faces]
                    if loose_e:
                        bmesh.ops.delete(bm, geom=loose_e, context="EDGES")
                    loose_v = [v for v in bm.verts if not v.link_faces and v.is_valid]
                    if loose_v:
                        bmesh.ops.delete(bm, geom=loose_v, context="VERTS")
                    bm.faces.ensure_lookup_table()
                    share = float(cfg.get("fragment_share", 0.002))
                    total = len(bm.faces)
                    groups, seen = [], set()
                    for f0 in bm.faces:
                        if f0.index in seen:
                            continue
                        g, stack = [], [f0]
                        seen.add(f0.index)
                        while stack:
                            f = stack.pop()
                            g.append(f)
                            for e in f.edges:
                                for h in e.link_faces:
                                    if h.index not in seen:
                                        seen.add(h.index)
                                        stack.append(h)
                        groups.append(g)
                    groups.sort(key=len, reverse=True)
                    small = [g for g in groups[1:] if len(g) < share * total]
                    gone = [f for g in small for f in g]
                    if gone:
                        bmesh.ops.delete(bm, geom=gone, context="FACES")
                    step["pieces_removed"] = step.get("pieces_removed", 0) + len(small)
                    step["faces_removed"] = step.get("faces_removed", 0) + len(gone)
                    step["fragment_share"] = share
                elif op == "recalc_normals":
                    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
                elif op == "limited_dissolve":
                    nf = len(bm.faces)
                    ang = math.radians(float(cfg.get("dissolve_deg", 5.0)))
                    bmesh.ops.dissolve_limit(bm, angle_limit=ang, verts=bm.verts, edges=bm.edges, delimit={"UV", "MATERIAL"})
                    step["faces_merged"] = step.get("faces_merged", 0) + nf - len(bm.faces)
                    step["angle_deg"] = float(cfg.get("dissolve_deg", 5.0))
                bm.to_mesh(o.data)
                bm.free()
                o.data.update()
        elif op == "planar":
            for o in meshes():
                m = o.modifiers.new("planar", "DECIMATE")
                m.decimate_type = "DISSOLVE"
                m.angle_limit = math.radians(float(cfg.get("planar_deg", 5.0)))
                m.delimit = {"UV", "MATERIAL"}
                apply_modifier(o, m)
            step["angle_deg"] = float(cfg.get("planar_deg", 5.0))
        elif op == "decimate":
            target = int(cfg.get("target_tris") or 0)
            if target <= 0:
                raise RuntimeError("decimate needs target_tris")
            now = sum(tris_of(o.data) for o in meshes())
            step["target_triangles"] = target
            if now <= target:
                step["skipped"] = f"already {now:,} triangles, at or under the target"
            else:
                # collapse on n-gons (after a dissolve) tore 267 open edges into the chest (23 Nov 2026); on triangles it kept them at 2:
                # triangulate first, the same way the export would
                for o in meshes():
                    if any(len(p.vertices) > 3 for p in o.data.polygons):
                        bm = bmesh.new()
                        bm.from_mesh(o.data)
                        bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 3], quad_method="BEAUTY", ngon_method="BEAUTY")
                        bm.to_mesh(o.data)
                        bm.free()
                        step["triangulated_first"] = True
                for attempt in range(3):                   # collapse counts faces; correct the ratio until within 3 % of the target
                    now = sum(tris_of(o.data) for o in meshes())
                    if now <= target * 1.03:
                        break
                    ratio = max(1e-4, min(1.0, target / now))
                    for o in meshes():
                        m = o.modifiers.new("lod", "DECIMATE")
                        m.decimate_type = "COLLAPSE"
                        m.ratio = ratio
                        m.use_collapse_triangulate = True
                        apply_modifier(o, m)
                    step["passes"] = attempt + 1
        elif op == "voxel_remesh":
            vox = float(cfg.get("voxel_mm") or 0) / 1000.0
            if vox <= 0:
                vox = size / 400.0
            for o in meshes():
                m = o.modifiers.new("vox", "REMESH")
                m.mode = "VOXEL"
                m.voxel_size = vox
                m.use_smooth_shade = True
                apply_modifier(o, m)
            keep_materials = False
            step["voxel_mm"] = round(vox * 1000, 3)
            step["warning"] = (f"features thinner than about {round(2 * vox * 1000, 2)} mm are gone; holes are closed and pieces joined; "
                               "colours and UVs were dropped")
        step["after"] = stats()
        step["seconds"] = round(time.time() - t1, 1)
        rep["steps"].append(step)

    after = rep["steps"][-1]["after"]
    lo2, hi2 = bbox()
    verts1, polys1 = world_tris()
    if not polys1:
        raise RuntimeError("the result has no faces left")
    bvh1 = BVHTree.FromPolygons(verts1, polys1)
    pts1 = sample(verts1, polys1, n, rng)
    d01 = distances(pts0, bvh1)                       # input surface -> result: lost parts and holes
    d10 = distances(pts1, bvh0)                       # result surface -> input: spikes and bulges
    lost_lim = 0.01 * size
    rep.update({
        "ok": True, "ops": ops, "size_m": round(size, 5), "dimensions_before_m": dims_before,
        "dimensions_after_m": [round(x, 5) for x in (hi2 - lo2)], "after": after,
        "triangles_before": before["triangles"], "triangles_after": after["triangles"],
        "reduction": round(1 - after["triangles"] / max(before["triangles"], 1), 4),
        "target_triangles": int(cfg.get("target_tris") or 0) or None,
        "input_to_result_mm": {"p50": round(pct(d01, .5) * 1000, 3), "p95": round(pct(d01, .95) * 1000, 3), "max": round(d01[-1] * 1000, 3)},
        "result_to_input_mm": {"p50": round(pct(d10, .5) * 1000, 3), "p95": round(pct(d10, .95) * 1000, 3), "max": round(d10[-1] * 1000, 3)},
        "surface_lost_share": round(sum(1 for x in d01 if x > lost_lim) / max(len(d01), 1), 5),
        "lost_limit_mm": round(lost_lim * 1000, 3), "samples": n, "materials_kept": keep_materials,
    })
    bpy.ops.object.select_all(action="DESELECT")
    for o in meshes():
        o.select_set(True)
    bpy.ops.export_scene.gltf(filepath=out, export_format="GLB", use_selection=True, export_materials="EXPORT" if keep_materials else "NONE",
                              export_normals=True, export_texcoords=keep_materials)
    rep["seconds"] = round(time.time() - t0, 1)


try:
    run()
except Exception as e:  # noqa: the report carries the error to the caller
    import traceback
    rep["ok"] = False
    rep["error"] = f"{type(e).__name__}: {e}"
    rep["trace"] = traceback.format_exc()[-1500:]
with open(rep_path, "w", encoding="utf-8") as f:
    json.dump(rep, f, indent=1)
