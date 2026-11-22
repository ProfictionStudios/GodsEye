"""Runs inside Blender (headless). Per-component meshes tessellated by FreeCAD -> FBX / GLB / glTF with the component hierarchy,
names, materials and real size, then each written file is imported again into an empty scene and checked.
The CAD project itself (feature tree, FCStd, STEP) is never replaced by these meshes."""
import json, os, sys, traceback

import bpy

man = json.load(open(sys.argv[sys.argv.index("--") + 1], encoding="utf-8"))
res = {"ok": False, "files": [], "errors": []}


def clear():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def build_scene():
    clear()
    root = bpy.data.objects.new(man["name"], None)
    bpy.context.scene.collection.objects.link(root)
    s = float(man.get("scale_to_m", 0.001))   # STL parts are in mm; Blender (and Unity / Unreal through FBX) work in metres
    for p in man["parts"]:
        bpy.ops.wm.stl_import(filepath=p["stl"])
        ob = bpy.context.selected_objects[0]
        ob.name = ob.data.name = p["name"]
        ob.scale = (s, s, s)
        mat = bpy.data.materials.new(p.get("material") or p["name"])
        mat.use_nodes = True
        bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
        c = p.get("color") or [0.7, 0.72, 0.75]
        bsdf.inputs["Base Color"].default_value = (c[0], c[1], c[2], 1.0)
        bsdf.inputs["Metallic"].default_value = 1.0 if p.get("metal") else 0.0
        bsdf.inputs["Roughness"].default_value = 0.4
        ob.data.materials.append(mat)
        ob.parent = root
    bpy.context.view_layer.update()
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)


def dims():
    out = {}
    for ob in bpy.context.scene.objects:
        if ob.type == "MESH":
            out[ob.name.split(".")[0]] = [round(x, 5) for x in ob.dimensions]
    return out


try:
    build_scene()
    made = dims()
    for fmt in man["formats"]:
        path = os.path.join(man["dest"], f"{man['name']}.{ 'gltf' if fmt == 'gltf' else fmt }")
        if fmt == "fbx":   # Unity / Unreal: -Z forward, Y up, units applied, one material per part
            bpy.ops.export_scene.fbx(filepath=path, use_selection=False, apply_unit_scale=True, apply_scale_options="FBX_SCALE_UNITS",
                                     axis_forward="-Z", axis_up="Y", object_types={"EMPTY", "MESH"}, mesh_smooth_type="FACE",
                                     path_mode="COPY", embed_textures=False, bake_space_transform=False)
        elif fmt in ("glb", "gltf"):
            bpy.ops.export_scene.gltf(filepath=path, export_format="GLB" if fmt == "glb" else "GLTF_SEPARATE", use_selection=False)
        else:
            continue
        clear()   # read it back
        if fmt == "fbx":
            bpy.ops.import_scene.fbx(filepath=path)
        else:
            bpy.ops.import_scene.gltf(filepath=path)
        got = dims()
        names_ok = sorted(made) == sorted(got)
        size_ok = names_ok and all(all(abs(a - b) <= max(1e-4, 0.002 * max(made[n])) for a, b in zip(sorted(made[n]), sorted(got[n]))) for n in made)
        res["files"].append({"format": fmt, "path": path, "bytes": os.path.getsize(path),
                             "check": {"objects": len(got), "names_match": names_ok, "size_match_m": size_ok, "dimensions_m": got}})
        build_scene()
    res["ok"] = True
except Exception as e:
    res["errors"].append(f"{type(e).__name__}: {e}")
    res["trace"] = traceback.format_exc()[-2000:]
json.dump(res, open(man["result"], "w", encoding="utf-8"))
