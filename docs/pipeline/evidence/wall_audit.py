"""Wall thickness of a generated mesh: from sampled faces, cast a ray inward (against the normal) and measure the distance to the next
surface. A solid object gives object-sized distances; a hollow thin shell gives millimetres. argv after --: in.glb out.json"""
import sys, json, random
import bpy, bmesh
from mathutils import Vector
from mathutils.bvhtree import BVHTree

a = sys.argv[sys.argv.index("--") + 1:]
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=a[0])
objs = [o for o in bpy.context.scene.objects if o.type == "MESH"]
verts, polys = [], []
for o in objs:
    base = len(verts)
    verts += [o.matrix_world @ v.co for v in o.data.vertices]
    polys += [[base + i for i in p.vertices] for p in o.data.polygons]
bm = bmesh.new()
vs = [bm.verts.new(v) for v in verts]
for p in polys:
    try:
        bm.faces.new([vs[i] for i in p])
    except ValueError:
        pass
bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-6)
bm.normal_update()
vol = bm.calc_volume(signed=True)
bvh = BVHTree.FromBMesh(bm)
lo = Vector((min(v.co.x for v in bm.verts), min(v.co.y for v in bm.verts), min(v.co.z for v in bm.verts)))
hi = Vector((max(v.co.x for v in bm.verts), max(v.co.y for v in bm.verts), max(v.co.z for v in bm.verts)))
size = (hi - lo).length
random.seed(1)
faces = list(bm.faces)
sample = random.sample(faces, min(4000, len(faces)))
d_in, area_w = [], []
for f in sample:
    c = f.calc_center_median(); n = f.normal
    loc, _, _, d = bvh.ray_cast(c - n * size * 1e-4, -n, size * 2)
    d_in.append(d if loc is not None else None)
hits = [d for d in d_in if d is not None]
hits.sort()
thin = sum(1 for d in hits if d < size * 0.01)
q = lambda p: round(hits[int(p * (len(hits) - 1))] * 1000, 2) if hits else None
# rays through the bounding box: how many surface crossings per line (solid closed object: 2 per object crossed; hollow shell: 4)
cross = []
for i in range(400):
    p = Vector((random.uniform(lo.x, hi.x), lo.y - size, random.uniform(lo.z, hi.z)))
    n, start = 0, p
    while n < 40:
        loc, _, _, d = bvh.ray_cast(start, Vector((0, 1, 0)), size * 4)
        if loc is None:
            break
        n += 1; start = loc + Vector((0, size * 1e-5, 0))
    if n:
        cross.append(n)
hist = {k: cross.count(k) for k in sorted(set(cross))}
json.dump({"file": a[0], "signed_volume_m3_after_merge": round(vol, 6), "size_m": round(size, 4), "sampled_faces": len(sample),
           "inward_ray_hits": len(hits), "wall_mm_p10_p50_p90": [q(0.1), q(0.5), q(0.9)],
           "share_walls_under_1pct_of_size": round(thin / max(1, len(hits)), 3), "surface_crossings_per_line": hist}, open(a[1], "w"), indent=1)
