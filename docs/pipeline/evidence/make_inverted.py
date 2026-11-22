"""Synthetic defect: turn the faces of one region of a good game mesh inside out (geometry unchanged). argv: in.glb out.glb share"""
import sys
import bpy, bmesh
a = sys.argv[sys.argv.index("--") + 1:]
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=a[0])
objs = [o for o in bpy.context.scene.objects if o.type == "MESH"]
share = float(a[2])
for o in objs:
    bm = bmesh.new(); bm.from_mesh(o.data)
    xs = sorted(f.calc_center_median().x for f in bm.faces)
    cut = xs[int((1 - share) * (len(xs) - 1))]
    bmesh.ops.reverse_faces(bm, faces=[f for f in bm.faces if f.calc_center_median().x >= cut])
    bm.to_mesh(o.data); bm.free()
bpy.ops.object.select_all(action="SELECT")
bpy.ops.export_scene.gltf(filepath=a[1], export_format="GLB", use_selection=True)
