import bpy, sys
from mathutils import Vector
a = sys.argv[sys.argv.index("--") + 1:]
src, out = a[0], a[1]
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=src)
objs = [o for o in bpy.context.scene.objects if o.type == "MESH" and o.name != "Icosphere"]
sc = bpy.context.scene
sc.render.engine = "BLENDER_WORKBENCH"
sh = sc.display.shading
sh.light = "STUDIO"; sh.color_type = "SINGLE"; sh.single_color = (0.85, 0.85, 0.85)
sh.show_backface_culling = False
sc.render.film_transparent = True
sc.render.resolution_x = sc.render.resolution_y = 640
mn = Vector((min(min((o.matrix_world @ Vector(c)).x for c in o.bound_box) for o in objs), min(min((o.matrix_world @ Vector(c)).y for c in o.bound_box) for o in objs), min(min((o.matrix_world @ Vector(c)).z for c in o.bound_box) for o in objs)))
mx = Vector((max(max((o.matrix_world @ Vector(c)).x for c in o.bound_box) for o in objs), max(max((o.matrix_world @ Vector(c)).y for c in o.bound_box) for o in objs), max(max((o.matrix_world @ Vector(c)).z for c in o.bound_box) for o in objs)))
c = (mn + mx) / 2; r = (mx - mn).length
cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam")); sc.collection.objects.link(cam)
cam.data.lens = 60
cam.location = c + Vector((r * 0.95, -r * 1.35, r * 0.6))
cam.rotation_euler = (c - cam.location).to_track_quat("-Z", "Y").to_euler()
sc.camera = cam
sc.render.filepath = out
bpy.ops.render.render(write_still=True)
# also: faces whose normal points towards the object's inside (rough count from the centre of each part)
inward = total = 0
for o in objs:
    cen = sum((o.matrix_world @ v.co for v in o.data.vertices), Vector()) / max(1, len(o.data.vertices))
    for p in o.data.polygons:
        total += 1
        w = o.matrix_world @ p.center
        if (o.matrix_world.to_3x3() @ p.normal).dot(w - cen) < 0:
            inward += 1
print("@@", src.split("\\")[-1], "faces", total, "pointing inwards", f"{inward / max(1, total):.1%}")
