"""Reproduce the game-mesh decimation fallback on a generated mesh and measure folding after each step (Blender, headless).
argv after --: source.glb target_faces"""
import sys, json
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

a = sys.argv[sys.argv.index("--") + 1:]
src, target = a[0], int(a[1])
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=src)
objs = [o for o in bpy.context.scene.objects if o.type == "MESH"]
bpy.ops.object.select_all(action="DESELECT")
for o in objs:
    o.select_set(True)
bpy.context.view_layer.objects.active = objs[0]
if len(objs) > 1:
    bpy.ops.object.join()
hp = bpy.context.view_layer.objects.active
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
me = hp.data
verts = [v.co.copy() for v in me.vertices]
bvh = BVHTree.FromPolygons(verts, [list(p.vertices) for p in me.polygons])
lo = Vector((min(v.x for v in verts), min(v.y for v in verts), min(v.z for v in verts)))
hi = Vector((max(v.x for v in verts), max(v.y for v in verts), max(v.z for v in verts)))
size = (hi - lo).length
out = {"source_tris": len(me.polygons), "size": round(size, 4)}


def folded(o):
    area = f = 0.0
    for p in o.data.polygons:
        loc, hn, _, d = bvh.find_nearest(o.matrix_world @ p.center)
        if loc is None:
            continue
        area += p.area
        if p.normal.dot(hn) < 0:
            f += p.area
    return round(f / area, 4) if area else 0.0


def sel(o):
    bpy.ops.object.select_all(action="DESELECT"); o.select_set(True); bpy.context.view_layer.objects.active = o


def apply(o, m):
    sel(o); bpy.ops.object.modifier_apply(modifier=m.name)


def copy_of(o, name):
    c = o.copy(); c.data = o.data.copy(); c.name = name; bpy.context.collection.objects.link(c); return c


out["source_folded"] = folded(hp)
# the pipeline's base: decimate to 250k, voxel remesh at size/220
base = copy_of(hp, "base")
if len(base.data.polygons) > 250_000:
    d = base.modifiers.new("r", "DECIMATE"); d.ratio = 250_000 / len(base.data.polygons); apply(base, d)
base.data.remesh_voxel_size = size / 220.0
base.data.remesh_voxel_adaptivity = 0.0
sel(base); bpy.ops.object.voxel_remesh()
out["voxel_faces"] = len(base.data.polygons)
out["voxel_folded"] = folded(base)


def decimated(name):
    c = copy_of(base, name)
    d = c.modifiers.new("b", "DECIMATE"); d.ratio = max(0.0005, target * 2 / len(c.data.polygons)); apply(c, d)
    return c


A = decimated("A_dec"); out["A_decimated_only"] = {"faces": len(A.data.polygons), "folded": folded(A)}
B = decimated("B_dec_shrink_nearest")
sw = B.modifiers.new("fit", "SHRINKWRAP"); sw.target = hp; sw.wrap_method = "NEAREST_SURFACEPOINT"; apply(B, sw)
out["B_current_fallback_shrinkwrap_nearest"] = folded(B)
C = decimated("C_dec_shrink_project")
sw = C.modifiers.new("fit", "SHRINKWRAP"); sw.target = hp; sw.wrap_method = "PROJECT"; sw.use_negative_direction = True; sw.use_positive_direction = True
sw.project_limit = size * 0.01; apply(C, sw)
out["C_shrinkwrap_project_along_normal_1pct"] = folded(C)
D = copy_of(hp, "D_hp_decimated")
d = D.modifiers.new("b", "DECIMATE"); d.ratio = max(0.0005, target * 2 / len(D.data.polygons)); apply(D, d)
out["D_decimate_generated_mesh_directly"] = {"faces": len(D.data.polygons), "folded": folded(D)}
json.dump(out, open(a[2], "w"), indent=1)
import os
for o in (base, A, B, D):
    sel(o)
    bpy.ops.export_scene.gltf(filepath=os.path.join(os.path.dirname(a[2]), f"exp_{o.name}.glb"), export_format="GLB", use_selection=True)

