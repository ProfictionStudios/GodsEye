"""Runs INSIDE Unreal Editor (UnrealEditor-Cmd <project> -run=pythonscript -script="ue_import_check.py <spec.json>").

Imports an Export Studio Unreal package into the throwaway project the way an artist would (static mesh FBX with its UCX_ collision,
the LOD FBX files as LOD1..n, the three textures, one material wired from them) and writes what Unreal made of it to spec["out_json"].
"""
import json
import sys
import traceback

import unreal

import os
spec = json.load(open(os.environ.get("GODSEYE_UE_SPEC") or sys.argv[-1], encoding="utf-8"))
res = {"errors": [], "steps": []}


def step(t):
    res["steps"].append(t)


try:
    # the legacy FBX importer reads FbxImportUI (Interchange, the 5.x default, ignores these options)
    unreal.SystemLibrary.execute_console_command(None, "Interchange.FeatureFlags.Import.FBX 0")
    dest = spec["dest"]
    if unreal.EditorAssetLibrary.does_directory_exist(dest):
        unreal.EditorAssetLibrary.delete_directory(dest)
    tools = unreal.AssetToolsHelpers.get_asset_tools()

    def task(filename, options=None, name=None):
        t = unreal.AssetImportTask()
        t.filename, t.destination_path, t.automated, t.save, t.replace_existing = filename, dest, True, True, True
        if name:
            t.destination_name = name
        if options:
            t.options = options
        return t

    ui = unreal.FbxImportUI()
    ui.import_mesh, ui.import_as_skeletal, ui.import_materials, ui.import_textures, ui.import_animations = True, False, False, False, False
    ui.mesh_type_to_import = unreal.FBXImportType.FBXIT_STATIC_MESH
    sd = ui.static_mesh_import_data
    sd.combine_meshes = True
    sd.auto_generate_collision = False
    sd.generate_lightmap_u_vs = True
    mt = task(spec["mesh"], ui)
    tex_tasks = {k: task(v) for k, v in spec["textures"].items()}
    tools.import_asset_tasks([mt] + list(tex_tasks.values()))
    step("imported " + ", ".join([spec["mesh"]] + list(spec["textures"].values())))
    mesh = next((a for a in (unreal.load_asset(p) for p in mt.imported_object_paths) if isinstance(a, unreal.StaticMesh)), None)
    if mesh is None:
        raise RuntimeError("Unreal made no static mesh from " + spec["mesh"])
    tex = {}
    for k, t in tex_tasks.items():
        a = next((unreal.load_asset(p) for p in t.imported_object_paths), None)
        if a is None:
            res["errors"].append(f"texture {k} was not imported")
            continue
        if k == "normal":
            a.set_editor_property("compression_settings", unreal.TextureCompressionSettings.TC_NORMALMAP)
            a.set_editor_property("srgb", False)
        elif k == "orm":
            a.set_editor_property("compression_settings", unreal.TextureCompressionSettings.TC_MASKS)
            a.set_editor_property("srgb", False)
        unreal.EditorAssetLibrary.save_loaded_asset(a)
        tex[k] = a
    # material: base colour, normal, ORM (R = ambient occlusion, G = roughness, B = metallic)
    mel = unreal.MaterialEditingLibrary
    mat = tools.create_asset(spec["material"], dest, unreal.Material, unreal.MaterialFactoryNew())

    def sample(t, x, y, kind):
        e = mel.create_material_expression(mat, unreal.MaterialExpressionTextureSample, x, y)
        e.set_editor_property("texture", t)
        e.set_editor_property("sampler_type", kind)
        return e
    if "base" in tex:
        mel.connect_material_property(sample(tex["base"], -500, -200, unreal.MaterialSamplerType.SAMPLERTYPE_COLOR), "RGB", unreal.MaterialProperty.MP_BASE_COLOR)
    if "normal" in tex:
        mel.connect_material_property(sample(tex["normal"], -500, 100, unreal.MaterialSamplerType.SAMPLERTYPE_NORMAL), "RGB", unreal.MaterialProperty.MP_NORMAL)
    if "orm" in tex:
        e = sample(tex["orm"], -500, 400, unreal.MaterialSamplerType.SAMPLERTYPE_LINEAR_COLOR)
        mel.connect_material_property(e, "R", unreal.MaterialProperty.MP_AMBIENT_OCCLUSION)
        mel.connect_material_property(e, "G", unreal.MaterialProperty.MP_ROUGHNESS)
        mel.connect_material_property(e, "B", unreal.MaterialProperty.MP_METALLIC)
    mel.recompile_material(mat)
    unreal.EditorAssetLibrary.save_loaded_asset(mat)
    for i in range(len(mesh.static_materials)):
        mesh.set_material(i, mat)
    step("material " + spec["material"] + " made and assigned")
    sub = unreal.get_editor_subsystem(unreal.StaticMeshEditorSubsystem) or getattr(unreal, "EditorStaticMeshLibrary", None)
    if sub is None:
        raise RuntimeError("no static mesh editing API in this Unreal session (StaticMeshEditorSubsystem missing)")

    def convex_count():
        try:
            bs = mesh.get_editor_property("body_setup")
            return len(bs.get_editor_property("agg_geom").get_editor_property("convex_elems")) if bs else 0
        except Exception as e:  # noqa
            return f"unknown ({e})"
    res["convex_after_mesh_import"] = convex_count()
    for i, f in enumerate(spec.get("lods") or [], start=1):
        got = sub.import_lod(mesh, i, f)
        if got != i:
            res["errors"].append(f"LOD{i} import returned {got} for {f}")
    unreal.EditorAssetLibrary.save_loaded_asset(mesh)
    res["convex_after_lod_import"] = convex_count()
    n = sub.get_lod_count(mesh)
    res["lods"] = [{"level": i, "triangles": mesh.get_num_triangles(i), "vertices": mesh.get_num_vertices(i)} for i in range(n)]
    # the collision as Unreal stores it: convex pieces in the body setup (StaticMeshEditorSubsystem.get_simple_collision_count returned 0
    # with a convex piece present in testing, so the pieces are counted directly)
    res["simple_collision"] = res["convex_after_lod_import"]
    bb = mesh.get_bounding_box()
    res["bounds_cm"] = [round(bb.max.x - bb.min.x, 2), round(bb.max.y - bb.min.y, 2), round(bb.max.z - bb.min.z, 2)]
    res["material_slots"] = len(mesh.static_materials)
    res["materials"] = sorted({str(m.material_interface.get_name()) for m in mesh.static_materials if m.material_interface})
    res["mesh"] = mesh.get_path_name()
    res["engine_version"] = unreal.SystemLibrary.get_engine_version()
except Exception as e:  # noqa
    res["errors"].append(f"{type(e).__name__}: {e}")
    res["trace"] = traceback.format_exc()[-1500:]
open(spec["out_json"], "w", encoding="utf-8").write(json.dumps(res, indent=2))
if spec.get("quit"):    # started as a full (headless) editor with -ExecutePythonScript: close it
    unreal.SystemLibrary.quit_editor()
