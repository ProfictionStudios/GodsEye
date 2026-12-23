"""Runs INSIDE Blender (blender -b --factory-startup --python process.py -- <mode> ...).

  process <in.glb> <out_dir>   import, inspect, repair non-destructively, extract real textures, export model.glb
  verify  <model.glb>          re-import an exported GLB in a clean scene and report what it contains

Prints one line:  @@REPORT@@{json}
Geometry is never decimated, merged or deleted. Only: normals made consistent (winding of flipped faces),
transforms applied, origin placed at bottom-centre, a UV map generated ONLY when a mesh has none, and a neutral
material ONLY when a mesh has none. Every action is listed in report["actions"].
"""
import bpy, bmesh, sys, os, json, traceback, math, re
import numpy as np
from mathutils import Vector, Euler, Matrix

argv = sys.argv[sys.argv.index("--") + 1:]
mode = argv[0]
actions, warnings = [], []


def emit(obj):
    print("@@REPORT@@" + json.dumps(obj), flush=True)


def reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def meshes():
    return [o for o in bpy.context.scene.objects if o.type == "MESH"]


def mesh_stats(objs):
    v = f = t = 0
    for o in objs:
        m = o.data
        v += len(m.vertices)
        f += len(m.polygons)
        t += sum(max(0, len(p.vertices) - 2) for p in m.polygons) if len(m.polygons) < 3_000_000 else len(m.loop_triangles) or len(m.polygons)
    return v, f, t


def bbox(objs):
    pts = []
    for o in objs:
        mw = o.matrix_world
        for c in o.bound_box:
            pts.append(mw @ Vector(c))
    if not pts:
        return None
    mn = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    mx = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    return mn, mx


def upstream_image(sock, depth=0, hint=None):
    """Follow links upstream from a socket to the first Image Texture node. Returns (image, channel_hint)."""
    if depth > 8 or not sock.is_linked:
        return None, hint
    for link in sock.links:
        n = link.from_node
        if n.type == "TEX_IMAGE" and n.image:
            return n.image, hint
        h = hint
        if n.type in ("SEPARATE_COLOR", "SEPARATE_RGB"):
            h = link.from_socket.name
        for s in n.inputs:
            if s.is_linked:
                img, hh = upstream_image(s, depth + 1, h)
                if img:
                    return img, hh
    return None, hint


def collect_materials(objs):
    """Return (materials_report, role->image map) using only textures actually wired into the shader graph."""
    mats, seen = [], set()
    roles = {}  # image name -> set(roles)
    imgs = {}
    for o in objs:
        for slot in o.material_slots:
            m = slot.material
            if not m or m.name in seen:
                continue
            seen.add(m.name)
            entry = {"name": m.name, "use_nodes": m.use_nodes, "textures": {}, "factors": {}}
            if m.use_nodes:
                for n in m.node_tree.nodes:
                    if n.type == "BSDF_PRINCIPLED":
                        for label, key in (("base_color", "Base Color"), ("metallic", "Metallic"), ("roughness", "Roughness"),
                                           ("normal", "Normal"), ("emission", "Emission Color"), ("alpha", "Alpha")):
                            s = n.inputs.get(key)
                            if s is None:
                                continue
                            img, hint = upstream_image(s)
                            if img:
                                entry["textures"][label] = {"image": img.name, "size": list(img.size), "channel": hint}
                                roles.setdefault(img.name, set()).add(label)
                                imgs[img.name] = img
                            elif not s.is_linked and hasattr(s, "default_value") and label in ("metallic", "roughness"):
                                entry["factors"][label] = round(float(s.default_value), 4)
                            elif not s.is_linked and label == "base_color":
                                entry["factors"][label] = [round(float(x), 4) for x in s.default_value]
                    elif n.type == "GROUP" and n.node_tree and "glTF" in n.node_tree.name:
                        s = n.inputs.get("Occlusion")
                        if s is not None:
                            img, hint = upstream_image(s)
                            if img:
                                entry["textures"]["occlusion"] = {"image": img.name, "size": list(img.size), "channel": hint}
                                roles.setdefault(img.name, set()).add("occlusion")
                                imgs[img.name] = img
            mats.append(entry)
    return mats, roles, imgs


ORDER = ["base_color", "occlusion", "roughness", "metallic", "normal", "emission", "alpha"]


def save_textures(roles, imgs, out_dir):
    tex_dir = os.path.join(out_dir, "textures")
    os.makedirs(tex_dir, exist_ok=True)
    saved = []
    for name, rs in roles.items():
        rs = sorted(rs, key=ORDER.index)
        fname = "_".join(rs) + ".png"
        path = os.path.join(tex_dir, fname)
        img = imgs[name]
        try:
            img.filepath_raw = path
            img.file_format = "PNG"
            img.save()
            note = None
            if {"occlusion", "roughness", "metallic"} & set(rs) and len(rs) > 1:
                note = "glTF packed map: R=occlusion, G=roughness, B=metallic"
            saved.append({"file": f"textures/{fname}", "roles": rs, "size": list(img.size), "bytes": os.path.getsize(path), "note": note})
        except Exception as e:
            warnings.append(f"could not save texture {name}: {e}")
    return saved


def import_glb(path):
    bpy.ops.import_scene.gltf(filepath=path)


def _edge_face_counts(m):
    """How many faces use each edge (1 = open border / hole, more than 2 = non-manifold)."""
    if not len(m.polygons):
        return np.zeros(len(m.edges), dtype=np.int64)
    le = np.empty(len(m.loops), dtype=np.int64)
    m.loops.foreach_get("edge_index", le)
    return np.bincount(le, minlength=len(m.edges))


def clean_geometry(objs):
    """Geometry gate for generated meshes. Splits the mesh into connected pieces, removes specks of dust, small fragments
    floating away from the object and a flat ground slab under it (image-to-3D models sometimes build the floor or shadow),
    then measures holes and non-manifold edges. Returns (object, report) with a verdict: ok, warning or failed."""
    for o in objs:
        w = o.matrix_world.copy(); o.parent = None; o.matrix_world = w
    for o in [x for x in bpy.context.scene.objects if x.type != "MESH"]:
        bpy.data.objects.remove(o, do_unlink=True)
    objs = meshes()
    bpy.ops.object.select_all(action="DESELECT")
    for o in objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = objs[0]
    bpy.ops.object.make_single_user(object=True, obdata=True)
    bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
    if len(objs) > 1:
        bpy.ops.object.join()
    o = bpy.context.view_layer.objects.active
    mn0, mx0 = bbox([o])
    weld = max((mx0 - mn0).length, 1e-6) * 2e-6
    vbefore = len(o.data.vertices)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    # generators store separate vertex copies along UV seams, so every UV island would look like a loose piece: weld them
    # first (UVs live on face corners and survive). Only coincident vertices merge; the shape does not change.
    bpy.ops.mesh.remove_doubles(threshold=weld)
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.mesh.separate(type="LOOSE")
    bpy.ops.object.mode_set(mode="OBJECT")
    welded = vbefore - sum(len(x.data.vertices) for x in meshes())
    parts = meshes()
    info = []
    for pt in parts:
        mn, mx = bbox([pt])
        info.append({"o": pt, "v": len(pt.data.vertices), "mn": mn, "mx": mx})
    total = sum(x["v"] for x in info) or 1
    gmn = Vector((min(x["mn"].x for x in info), min(x["mn"].y for x in info), min(x["mn"].z for x in info)))
    gmx = Vector((max(x["mx"].x for x in info), max(x["mx"].y for x in info), max(x["mx"].z for x in info)))
    size = max((gmx - gmn).x, (gmx - gmn).y, (gmx - gmn).z, 1e-9)
    height = max((gmx - gmn).z, 1e-9)
    main = max(info, key=lambda x: x["v"])
    pad = size * 0.02
    dust = frags = 0
    slab = None
    removed_v = 0

    def touches_main(x):
        a0, a1, b0, b1 = x["mn"], x["mx"], main["mn"] - Vector((pad, pad, pad)), main["mx"] + Vector((pad, pad, pad))
        return all(a0[i] <= b1[i] and a1[i] >= b0[i] for i in range(3))

    main_foot = max((main["mx"] - main["mn"]).x * (main["mx"] - main["mn"]).y, 1e-12)
    for x in info:
        if x is main:
            continue
        ext = x["mx"] - x["mn"]
        kind = None   # most specific first: a floor slab, then pieces floating away from the object, then attached specks
        if ext.z < 0.04 * height and ext.x * ext.y > 0.5 * main_foot and x["mx"].z < gmn.z + 0.08 * height and x["v"] < 0.3 * total:
            kind = "slab"
        elif x["v"] < 0.02 * total and not touches_main(x):
            kind = "fragment"
        elif x["v"] < 0.002 * total:
            kind = "dust"
        if kind:
            removed_v += x["v"]
            dust += kind == "dust"
            frags += kind == "fragment"
            if kind == "slab":
                slab = {"vertices": x["v"], "size_m": [round(ext.x, 4), round(ext.y, 4), round(ext.z, 4)]}
            bpy.data.objects.remove(x["o"], do_unlink=True)
    kept = meshes()
    kept_v = [len(k.data.vertices) for k in kept]
    bpy.ops.object.select_all(action="DESELECT")
    for k in kept:
        k.select_set(True)
    bpy.context.view_layer.objects.active = main["o"]
    if len(kept) > 1:
        bpy.ops.object.join()
    o = bpy.context.view_layer.objects.active
    o.name = "generated"
    efc = _edge_face_counts(o.data)
    open_e = int((efc == 1).sum())
    nonman = int((efc > 2).sum())
    main_share = round(max(kept_v) / max(sum(kept_v), 1), 3)
    rep = {"pieces": len(info), "kept_pieces": len(kept), "welded_seam_vertices": welded, "removed": {"dust": dust, "floating_fragments": frags, "ground_slab": slab},
           "removed_vertex_share": round(removed_v / total, 4), "main_piece_share": main_share,
           "open_edges": open_e, "open_edge_ratio": round(open_e / max(len(efc), 1), 4), "non_manifold_edges": nonman}
    reasons, verdict = [], "ok"
    if len(kept) > 20 and main_share < 0.4:
        verdict = "failed"
        reasons.append(f"the mesh is broken into {len(kept)} separate pieces and the largest holds only {main_share:.0%} of it")
    if not sum(kept_v):
        verdict = "failed"
        reasons.append("no geometry left after removing fragments")
    if verdict != "failed":
        if main_share < 0.75:
            verdict = "warning"; reasons.append(f"{len(kept)} separate pieces (largest {main_share:.0%}); fine for multi-part objects, otherwise check it")
        if rep["open_edge_ratio"] > 0.02:
            verdict = "warning"; reasons.append(f"{open_e:,} open edges ({rep['open_edge_ratio']:.1%}): the surface has holes (the game mesh rebuild closes them)")
        if rep["removed_vertex_share"] > 0.15:
            verdict = "warning"; reasons.append(f"{rep['removed_vertex_share']:.0%} of the generated geometry was removed as fragments or floor")
    rep["verdict"], rep["reasons"] = verdict, reasons
    if dust or frags or slab:
        actions.append("geometry gate: removed " + ", ".join(s for s in (f"{dust} specks" if dust else "", f"{frags} floating fragments" if frags else "",
                                                                          "a ground slab" if slab else "") if s))
    return o, rep


def smooth_surface(objs, iters, kpb=0.1, lam=0.5):
    """Taubin (shrink-free) smoothing on welded vertices, then smooth normals. UVs/materials are untouched.
    Done with numpy because the Laplacian modifier does not move open meshes in background mode."""
    mu = 1.0 / (kpb - 1.0 / lam)  # Taubin: pass-band frequency kpb = 1/lam + 1/mu (smaller kpb removes larger features)
    moved, mx, welded = 0.0, 0.0, 0
    total = 0
    for o in objs:
        bpy.ops.object.select_all(action="DESELECT")
        bpy.context.view_layer.objects.active = o
        o.select_set(True)
        bpy.ops.mesh.customdata_custom_splitnormals_clear()
        before = len(o.data.vertices)
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.mesh.remove_doubles(threshold=1e-6)  # weld UV-seam duplicates so both sides move together (UVs live on loops, so they survive)
        bpy.ops.object.mode_set(mode="OBJECT")
        m = o.data
        welded += before - len(m.vertices)
        n = len(m.vertices)
        x = np.empty(n * 3, dtype=np.float64)
        m.vertices.foreach_get("co", x)
        x = x.reshape(-1, 3)
        x0 = x.copy()
        ed = np.empty(len(m.edges) * 2, dtype=np.int64)
        m.edges.foreach_get("vertices", ed)
        ed = ed.reshape(-1, 2)
        deg = np.maximum(np.bincount(ed.ravel(), minlength=n), 1).astype(np.float64)

        def lap(p):
            out = np.empty_like(p)
            for k in range(3):
                s = np.bincount(ed[:, 0], weights=p[ed[:, 1], k], minlength=n) + np.bincount(ed[:, 1], weights=p[ed[:, 0], k], minlength=n)
                out[:, k] = s / deg - p[:, k]
            return out

        for _ in range(iters):
            x += lam * lap(x)
            x += mu * lap(x)
        d = np.linalg.norm(x - x0, axis=1)
        moved += float(d.sum())
        mx = max(mx, float(d.max()))
        total += n
        m.vertices.foreach_set("co", x.astype(np.float32).ravel())
        m.update()
        for p in m.polygons:
            p.use_smooth = True
    return {"mean_move_mm": round(moved / max(total, 1) * 1000, 3), "max_move_mm": round(mx * 1000, 3), "welded_vertices": welded}


def run_process(src, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    reset()
    import_glb(src)
    objs = meshes()
    if not objs:
        raise RuntimeError("GLB contains no mesh objects")
    v0, f0, t0 = mesh_stats(objs)
    report = {"source": src, "before": {"vertices": v0, "faces": f0, "triangles": t0, "objects": len(objs)}}
    _o, report["geometry"] = clean_geometry(objs)
    objs = meshes()

    # --- inspection + non-destructive repair per mesh
    per_mesh = []
    for o in objs:
        m = o.data
        nf = len(m.polygons)
        info = {"object": o.name, "vertices": len(m.vertices), "faces": nf, "uv_layers": [u.name for u in m.uv_layers]}
        # loose vertices / degenerate faces (reported only)
        if nf:
            areas = np.empty(nf, dtype=np.float32)
            m.polygons.foreach_get("area", areas)
            info["zero_area_faces"] = int((areas < 1e-14).sum())
        used = np.zeros(len(m.vertices), dtype=bool)
        if len(m.edges):
            ed = np.empty(len(m.edges) * 2, dtype=np.int32)
            m.edges.foreach_get("vertices", ed)
            used[ed] = True
        info["loose_vertices"] = int((~used).sum())
        # normals consistency: make outward-consistent, count faces whose normal flipped
        if 0 < nf <= 6_000_000:
            before = np.empty(nf * 3, dtype=np.float32)
            m.polygons.foreach_get("normal", before)
            orig_mesh = m.copy()
            bpy.context.view_layer.objects.active = o
            for ob in bpy.context.selected_objects:
                ob.select_set(False)
            o.select_set(True)
            bpy.ops.object.mode_set(mode="EDIT")
            bpy.ops.mesh.select_all(action="SELECT")
            bpy.ops.mesh.normals_make_consistent(inside=False)
            bpy.ops.object.mode_set(mode="OBJECT")
            after = np.empty(nf * 3, dtype=np.float32)
            m.polygons.foreach_get("normal", after)
            dots = (before.reshape(-1, 3) * after.reshape(-1, 3)).sum(axis=1)
            flipped = int((dots < 0).sum())
            frac = flipped / nf
            info["inconsistent_normals_detected"] = flipped
            if flipped and frac > 0.02:
                # Too many to be a defect: Blender's heuristic is unreliable on open / non-manifold meshes.
                o.data = orig_mesh
                bpy.data.meshes.remove(m)
                m = o.data
                info["flipped_normals_fixed"] = 0
                warnings.append(f"{o.name}: Blender flagged {flipped} faces ({frac:.1%}) as inconsistent on an open mesh; "
                                "original face orientation was kept")
            else:
                bpy.data.meshes.remove(orig_mesh)
                info["flipped_normals_fixed"] = flipped
                if flipped:
                    actions.append(f"{o.name}: recalculated normals ({flipped} flipped faces corrected)")
        else:
            info["flipped_normals_fixed"] = None
            warnings.append(f"{o.name}: normal check skipped ({nf} faces)")
        # UVs: verify, generate only if absent
        if not m.uv_layers:
            bpy.context.view_layer.objects.active = o
            o.select_set(True)
            bpy.ops.object.mode_set(mode="EDIT")
            bpy.ops.mesh.select_all(action="SELECT")
            bpy.ops.uv.smart_project(angle_limit=math.radians(66), island_margin=0.003)
            bpy.ops.object.mode_set(mode="OBJECT")
            info["uv_layers"] = [u.name for u in m.uv_layers]
            actions.append(f"{o.name}: no UV map found - generated one with Smart UV Project")
        else:
            uv = m.uv_layers.active
            arr = np.empty(len(uv.data) * 2, dtype=np.float32)
            uv.data.foreach_get("uv", arr)
            arr = arr.reshape(-1, 2)
            info["uv_bounds"] = [round(float(arr[:, 0].min()), 3), round(float(arr[:, 1].min()), 3),
                                 round(float(arr[:, 0].max()), 3), round(float(arr[:, 1].max()), 3)]
            info["uv_outside_0_1"] = bool((arr.min() < -0.001) or (arr.max() > 1.001))
        # material: neutral only when missing
        if not o.material_slots or not any(s.material for s in o.material_slots):
            mat = bpy.data.materials.new(f"{o.name}_material")
            mat.use_nodes = True
            o.data.materials.append(mat)
            actions.append(f"{o.name}: had no material - assigned a neutral Principled material")
        per_mesh.append(info)
    report["meshes"] = per_mesh

    # --- transforms: flatten hierarchy, apply rotation/scale, stand on the ground at origin
    for o in objs:
        w = o.matrix_world.copy()
        o.parent = None
        o.matrix_world = w
    for o in [x for x in bpy.context.scene.objects if x.type != "MESH"]:
        bpy.data.objects.remove(o, do_unlink=True)
    objs = meshes()
    bpy.ops.object.select_all(action="DESELECT")
    for o in objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = objs[0]
    bpy.ops.object.make_single_user(object=True, obdata=True)
    bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
    mn, mx = bbox(objs)
    shift = Vector((-(mn.x + mx.x) / 2, -(mn.y + mx.y) / 2, -mn.z))
    for o in objs:
        o.location += shift
    bpy.ops.object.transform_apply(location=True, rotation=False, scale=False)
    mn, mx = bbox(objs)
    dims = mx - mn
    actions.append("applied rotation/scale, centred on origin with the base at Z=0")
    report["dimensions_m"] = [round(dims.x, 4), round(dims.y, 4), round(dims.z, 4)]

    # --- surface smoothing: the generator's voxel stage leaves faint facets that glossy materials expose.
    smooth_iters = int(argv[3]) if len(argv) > 3 else 0
    smooth_kpb = float(argv[4]) if len(argv) > 4 else 0.1
    report["smoothing"] = {"iterations": smooth_iters, "passband": smooth_kpb}
    if smooth_iters > 0:
        sm = smooth_surface(objs, smooth_iters, smooth_kpb)
        report["smoothing"].update(sm)
        actions.append(f"smoothed the surface (Taubin, {smooth_iters} iterations, mean move {sm['mean_move_mm']} mm) and rebuilt smooth normals")

    # --- materials + textures (only maps really wired into the shader)
    mats, roles, imgs = collect_materials(objs)
    report["materials"] = mats
    report["textures"] = save_textures(roles, imgs, out_dir)
    v1, f1, t1 = mesh_stats(objs)
    report["after"] = {"vertices": v1, "faces": f1, "triangles": t1}

    # --- export
    glb = os.path.join(out_dir, "model.glb")
    bpy.ops.object.select_all(action="SELECT")
    kw = dict(filepath=glb, export_format="GLB", export_image_format="AUTO", export_texcoords=True, export_normals=True,
              export_materials="EXPORT", use_selection=False)
    try:
        bpy.ops.export_scene.gltf(**kw)
    except TypeError:
        bpy.ops.export_scene.gltf(filepath=glb, export_format="GLB")
    report["glb"] = glb
    report["glb_bytes"] = os.path.getsize(glb) if os.path.isfile(glb) else 0
    report["actions"], report["warnings"] = actions, warnings
    report["blender"] = bpy.app.version_string
    emit(report)


def geometry_health(objs):
    """Finite positions, non-degenerate objects and the real bounds (world space), for the strict final check.
    On 19 Nov 2026 a finished model had a part whose 4,346 vertices were all NaN (written to the GLB as one point): the triangle
    count looked fine, the model was not."""
    nonfinite, degenerate, lo, hi = 0, [], None, None
    for o in objs:
        n = len(o.data.vertices)
        if not n:
            degenerate.append(o.name)
            continue
        co = np.empty(n * 3, dtype=np.float64)
        o.data.vertices.foreach_get("co", co)
        co = co.reshape(-1, 3)
        mw = np.array(o.matrix_world)
        w = co @ mw[:3, :3].T + mw[:3, 3]
        ok = np.isfinite(w).all(axis=1)
        nonfinite += int((~ok).sum())
        if ok.sum() < 3:
            degenerate.append(o.name)
            continue
        wf = w[ok]
        omn, omx = wf.min(axis=0), wf.max(axis=0)
        if float((omx - omn).max()) < 1e-6 or not ok.all():
            degenerate.append(o.name)
        lo = omn if lo is None else np.minimum(lo, omn)
        hi = omx if hi is None else np.maximum(hi, omx)
    dims = [round(float(x), 4) for x in (hi - lo)] if lo is not None else None
    return {"nonfinite_vertices": nonfinite, "degenerate_objects": degenerate, "dimensions_m": dims,
            "bounds_min": [round(float(x), 4) for x in lo] if lo is not None else None,
            "bounds_max": [round(float(x), 4) for x in hi] if hi is not None else None}


def part_isolation(objs):
    """Each mesh object on its own: is it a CLOSED volume (no open edges), how much volume does it enclose, how many separate
    pieces. Hiding one object only leaves the rest complete when every object is a closed volume of its own; a single shell split
    into surface regions has open cut edges on every region (19 Nov 2026: hiding 'hair' left a hole in 'head')."""
    rows = []
    for o in objs:
        bm = bmesh.new()
        bm.from_mesh(o.data)
        bm.transform(o.matrix_world)
        # a GLB splits vertices along UV seams; weld vertices at the same position first, so only real holes count as open edges
        if bm.verts:
            co = np.array([v.co[:] for v in bm.verts])
            size = float(np.ptp(co, axis=0).max()) if len(co) > 1 else 0.0
            bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=max(1e-7, size * 1e-5))
        open_e = sum(1 for e in bm.edges if len(e.link_faces) == 1)
        nonman = sum(1 for e in bm.edges if len(e.link_faces) > 2)
        try:
            vol = abs(bm.calc_volume(signed=True))
        except Exception:
            vol = 0.0
        bm.verts.ensure_lookup_table()
        seen, pieces = set(), 0
        for v in bm.verts:
            if v.index in seen:
                continue
            pieces += 1
            stack = [v]
            seen.add(v.index)
            while stack:
                x = stack.pop()
                for e in x.link_edges:
                    y = e.other_vert(x)
                    if y.index not in seen:
                        seen.add(y.index)
                        stack.append(y)
        rows.append({"name": o.name, "faces": len(bm.faces), "open_edges": open_e, "non_manifold_edges": nonman,
                     "closed": open_e == 0 and len(bm.faces) > 0, "volume_m3": round(vol, 7), "pieces": pieces,
                     "parent": o.parent.name if o.parent else None})
        bm.free()
    closed = [r for r in rows if r["closed"] and r["volume_m3"] > 0]
    if len(rows) <= 1:
        kind = "one object"
    elif len(closed) == len(rows):
        kind = "independent closed parts"
    elif not closed:
        kind = "surface regions of one shell"
    else:
        kind = "mixed"
    return {"kind": kind, "parts": rows, "closed_parts": len(closed), "total_parts": len(rows),
            "note": {"independent closed parts": "every part is its own closed volume: hiding any part leaves the others complete",
                     "surface regions of one shell": "the parts are regions of one surface: hiding one leaves a hole in the model",
                     "mixed": "some parts are closed volumes, some are open surface regions (hiding those leaves holes)",
                     "one object": "a single object"}[kind]}


def shell_walls(o, size, samples=2000):
    """How thick the generated surface is. From sampled faces a ray goes inward (against the face normal) to the next surface: a solid
    object gives object-sized distances, a hollow skin gives millimetres. 22 Nov 2026: a rock from a two-view picture came back from the
    3D generator as a closed skin 0.6-1.0 mm thick (every sampled wall under 1 % of its size, signed volume 0.0009 m3 against 0.14 m3
    for a solid rock of the same size). The rebuild's voxel copy (about size / 220 per voxel, 5.5 mm there) cannot resolve such a wall,
    punched pits through it, and the decimation that followed crumpled the game mesh. Solid models measured 0 to 10 % thin walls."""
    import random
    from mathutils.bvhtree import BVHTree
    me = o.data
    mw = o.matrix_world
    vs = [mw @ v.co for v in me.vertices]
    tree = BVHTree.FromPolygons(vs, [tuple(p.vertices) for p in me.polygons])
    n3 = mw.to_3x3().inverted().transposed()
    rnd = random.Random(1)
    idx = list(range(len(me.polygons)))
    pick = idx if len(idx) <= samples else rnd.sample(idx, samples)
    eps, lim = size * 1e-4, size * 0.01
    dirs = []
    for k in range(26):                                   # evenly spread directions (Fibonacci sphere)
        z = 1 - 2 * (k + 0.5) / 26
        r = math.sqrt(max(0.0, 1 - z * z))
        a = k * math.pi * (3 - math.sqrt(5))
        dirs.append(Vector((r * math.cos(a), r * math.sin(a), z)))

    def enclosed(pt) -> float:
        return sum(1 for dv in dirs if tree.ray_cast(pt, dv, size * 3)[0] is not None) / len(dirs)
    hits = thin = 0
    walls, encl = [], []
    for i in pick:
        p = me.polygons[i]
        c = mw @ p.center
        nv = (n3 @ p.normal).normalized()
        loc, _, _, d = tree.ray_cast(c - nv * eps, -nv, size * 2)
        if loc is None:
            continue
        hits += 1
        walls.append(d)
        if d < lim:
            thin += 1
            if len(encl) < 400:
                # 22 Nov 2026: thin walls alone also describe a fan (blades, grille: 55 % thin in its generated mesh). A hollow skin has a
                # closed cavity on one side of the wall (median 0.96 of directions meet the mesh there); a blade has open air (0.65-0.69).
                off = max(eps * 10, size * 0.002)
                encl.append(max(enclosed(c + nv * off), enclosed(loc - nv * off)))
    walls.sort()
    encl.sort()
    share = thin / hits if hits else 0.0
    enc = encl[len(encl) // 2] if encl else 0.0
    q = (lambda t: round(walls[int(t * (len(walls) - 1))] * 1000, 2)) if walls else (lambda t: None)
    return {"sampled": len(pick), "inward_hits": hits, "thin_share": round(share, 3), "wall_mm_p10_p50_p90": [q(0.1), q(0.5), q(0.9)],
            "thin_limit_mm": round(lim * 1000, 2), "enclosure_median": round(enc, 3),
            "thin_shell": bool(hits >= 50 and share >= 0.5 and enc >= 0.9)}


def close_game_mesh(o, min_share=0.01):
    """Make a rebuilt game mesh one closed volume: drop loose fragments under min_share of its faces, fill the holes left by
    QuadriFlow or decimation, make normals consistent. Measured 19 Nov 2026: QuadriFlow left 814 open edges on a thin sleeve, and
    decimation (after QuadriFlow failed) left 48 open edges and 18 fragments on a torso."""
    bm = bmesh.new()
    bm.from_mesh(o.data)
    bm.faces.ensure_lookup_table()
    seen, islands = set(), []
    for f in bm.faces:
        if f.index in seen:
            continue
        stack, isl = [f], []
        seen.add(f.index)
        while stack:
            x = stack.pop()
            isl.append(x)
            for e in x.edges:
                for y in e.link_faces:
                    if y.index not in seen:
                        seen.add(y.index)
                        stack.append(y)
        islands.append(isl)
    n = len(bm.faces)
    small = [isl for isl in islands if len(isl) < max(8, min_share * n)] if len(islands) > 1 else []
    removed = sum(len(i) for i in small)
    if small:
        bmesh.ops.delete(bm, geom=[f for isl in small for f in isl], context="FACES")
        bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context="VERTS")
    # a hole that touches a non-manifold edge (3+ faces on one edge) cannot be filled: remove the faces on those edges first,
    # which turns them into ordinary holes (measured: a sleeve kept 2 open + 1 non-manifold edge through hole filling)
    nonman = [e for e in bm.edges if len(e.link_faces) > 2]
    if nonman:
        bmesh.ops.delete(bm, geom=list({f for e in nonman for f in e.link_faces}), context="FACES")
        bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context="VERTS")
    open_before = sum(1 for e in bm.edges if len(e.link_faces) == 1)
    if open_before:
        bmesh.ops.holes_fill(bm, edges=[e for e in bm.edges if len(e.link_faces) == 1], sides=0)
        bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 4])
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    open_after = sum(1 for e in bm.edges if len(e.link_faces) == 1)
    bm.to_mesh(o.data)
    bm.free()
    o.data.update()
    return {"fragments_removed": len(small), "fragment_faces_removed": removed, "non_manifold_removed": len(nonman), "open_edges_before": open_before,
            "open_edges_after": open_after}


def same_size(dims, ref, tol=0.15):
    """Every dimension within tol (share of the largest reference dimension) of the reference size."""
    return bool(dims and ref) and all(abs(a - b) <= tol * max(ref) for a, b in zip(dims, ref))


def run_verify(glb):
    reset()
    import_glb(glb)
    objs = meshes()
    v, f, t = mesh_stats(objs)
    health = geometry_health(objs)
    try:
        health["isolation"] = part_isolation(objs)
    except Exception as e:  # noqa
        health["isolation"] = {"error": f"{type(e).__name__}: {e}"}
    mats, roles, imgs = collect_materials(objs)
    emit({"glb": glb, "objects": len(objs), "vertices": v, "faces": f, "triangles": t,
          "uv_layers": sum(len(o.data.uv_layers) for o in objs), "materials": len(mats),
          "texture_roles": {k: sorted(v_) for k, v_ in roles.items()},
          "textures_embedded": sorted({i.name for i in bpy.data.images if i.size[0] > 0 and i.users}),
          "dimensions_m": health["dimensions_m"], "health": health})


# ---------------------------------------------------------------- game-ready retopology (quads) + texture baking
def _select_only(objs, active):
    bpy.ops.object.select_all(action="DESELECT")
    for o in objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = active


def _apply_mod(o, mod):
    _select_only([o], o)
    bpy.ops.object.modifier_apply(modifier=mod.name)


def topology_stats(o):
    sizes = np.empty(len(o.data.polygons), dtype=np.int32)
    o.data.polygons.foreach_get("loop_total", sizes)
    quads, tris = int((sizes == 4).sum()), int((sizes == 3).sum())
    return {"faces": int(len(sizes)), "quads": quads, "triangles_faces": tris, "ngons": int((sizes > 4).sum()),
            "quad_ratio": round(quads / max(len(sizes), 1), 4), "vertices": len(o.data.vertices),
            "game_triangles": int(np.maximum(sizes - 2, 0).sum())}


def _gpu_bake_device():
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    try:
        prefs = bpy.context.preferences.addons["cycles"].preferences
        for kind in ("OPTIX", "CUDA"):
            try:
                prefs.compute_device_type = kind
                prefs.get_devices()
                devs = [d for d in prefs.devices if d.type == kind]
                if devs:
                    for d in prefs.devices:
                        d.use = d.type == kind
                    scene.cycles.device = "GPU"
                    return kind
            except Exception:
                continue
    except Exception:
        pass
    scene.cycles.device = "CPU"
    return "CPU"


def _ref_mask(px):
    """Foreground mask of the reference image (alpha if it has one, else distance from the border colour)."""
    h, w, _ = px.shape
    if px[..., 3].min() < 0.95:   # a cut-out (BiRefNet alpha): shrink it a little so the soft edge / background never gets projected
        m = px[..., 3] > 0.5
        r = max(2, int(0.004 * max(h, w)))
        for _ in range(r):
            m = m & np.roll(m, 1, 0) & np.roll(m, -1, 0) & np.roll(m, 1, 1) & np.roll(m, -1, 1)
        return m
    border = np.concatenate([px[0, :, :3], px[-1, :, :3], px[:, 0, :3], px[:, -1, :3]])
    bg = np.median(border, axis=0)
    d = np.linalg.norm(px[..., :3] - bg, axis=2)
    return d > max(0.12, float(np.percentile(np.linalg.norm(border - bg, axis=1), 95)) * 1.5)


def _surface_points(me, n=150000):
    """Area-weighted random points on a mesh's surface (mesh coordinates; a fixed seed so a check gives the same answer twice)."""
    me.calc_loop_triangles()
    tris = np.empty(len(me.loop_triangles) * 3, dtype=np.int64); me.loop_triangles.foreach_get("vertices", tris); tris = tris.reshape(-1, 3)
    co = np.empty(len(me.vertices) * 3, dtype=np.float64); me.vertices.foreach_get("co", co); co = co.reshape(-1, 3)
    if not len(tris):
        return co
    a, b, c = co[tris[:, 0]], co[tris[:, 1]], co[tris[:, 2]]
    area = 0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1)
    if not np.isfinite(area).all() or area.sum() <= 0:
        return co
    rng = np.random.default_rng(0)
    idx = rng.choice(len(tris), size=n, p=area / area.sum())
    r1, r2 = rng.random(n), rng.random(n)
    sq = np.sqrt(r1)
    return a[idx] * (1 - sq)[:, None] + b[idx] * (sq * (1 - r2))[:, None] + c[idx] * (sq * r2)[:, None]


def outline_kept(ref_me, new_me, res=128):
    """How much of the reference mesh's outline the new mesh keeps, seen from the front, the side and the top (IoU per view, framed by
    the reference's bounds). 20 Nov 2026: QuadriFlow 'succeeded' on a Hunyuan3D desk fan but shredded its blades and grille and added
    long spikes; size and finiteness checks passed, the outline did not."""
    P, Q = _surface_points(ref_me), _surface_points(new_me)
    lo, hi = P.min(axis=0), P.max(axis=0)
    span = np.maximum(hi - lo, 1e-9)
    out = {}
    for name, (i, j) in (("front", (0, 2)), ("side", (1, 2)), ("top", (0, 1))):
        def occ(X):
            uv = np.stack([(X[:, i] - lo[i]) / span[i], (X[:, j] - lo[j]) / span[j]], axis=1)
            outside = float((~((uv >= -0.02) & (uv <= 1.02)).all(axis=1)).mean())
            return _occupancy(np.clip(uv, 0, 1), res), outside
        (a, _), (b, out_share) = occ(P), occ(Q)
        out[name] = round(float((a & b).sum() / max((a | b).sum(), 1)), 3)
        out[name + "_outside"] = round(out_share, 4)        # share of the new surface outside the reference's bounds (spikes)
        # see-through holes: covered by the reference, not by the new mesh, and enclosed by the new mesh's outline (left, right, above
        # and below). A voxel remesh of a thin cape kept a closed surface with tunnels through it: 0 open edges, outline 97.8%, but you
        # could see the background through the cape (regression Test B, 23 Nov 2026)
        uvP = np.clip(np.stack([(P[:, i] - lo[i]) / span[i], (P[:, j] - lo[j]) / span[j]], axis=1), 0, 1)
        uvQ = np.clip(np.stack([(Q[:, i] - lo[i]) / span[i], (Q[:, j] - lo[j]) / span[j]], axis=1), 0, 1)
        A2, B2 = _occupancy(uvP, 2 * res), _occupancy(uvQ, 2 * res)
        enclosed = (np.maximum.accumulate(B2, axis=0) & np.maximum.accumulate(B2[::-1], axis=0)[::-1] &
                    np.maximum.accumulate(B2, axis=1) & np.maximum.accumulate(B2[:, ::-1], axis=1)[:, ::-1])
        out[name + "_holes"] = round(float((A2 & ~B2 & enclosed).sum() / max(A2.sum(), 1)), 4)
    return out


OUTLINE_MIN = 0.85     # a rebuilt game mesh must keep at least this much of the outline in every view, else the rebuild is rejected
SURFACE_LOST_MAX = 0.03   # ... and lose at most this share of the original surface (points farther than 2.5 voxels from the new mesh)


def surface_lost(ref_me, new_me, tol, n=40000):
    """Share of the reference surface that the new mesh no longer covers: points sampled on the reference that are farther than `tol`
    from the new surface. Catches inner parts that disappear without changing the outline (20 Nov 2026: QuadriFlow at 30k quads dropped
    a desk fan's blades inside its grille; the grille ring kept the outline at 93%)."""
    from mathutils.bvhtree import BVHTree
    bm = bmesh.new(); bm.from_mesh(new_me)
    tree = BVHTree.FromBMesh(bm)
    pts = _surface_points(ref_me, n)
    far = 0
    for q in pts:
        hit = tree.find_nearest(Vector((float(q[0]), float(q[1]), float(q[2]))), tol)
        if hit[0] is None:
            far += 1
    bm.free()
    return far / max(len(pts), 1)


def _occupancy(uv, n=96):
    g = np.zeros((n, n), dtype=bool)
    ij = np.clip((uv * (n - 1)).astype(int), 0, n - 1)
    g[ij[:, 1], ij[:, 0]] = True
    # close small holes so a vertex cloud reads as a silhouette
    for _ in range(2):
        g = g | np.roll(g, 1, 0) | np.roll(g, -1, 0) | np.roll(g, 1, 1) | np.roll(g, -1, 1)
    return g


def project_reference(hp, ref_path, mode="auto"):
    """Put the reference picture onto the model before baking, so the colours follow the image the user gave
    instead of the 3D generator's own (often different) texture. Front and back get the projected image, steep
    sides and anything outside the object's outline in the picture keep the generator's colours."""
    img = bpy.data.images.load(ref_path)
    W, H = img.size
    px = np.empty(W * H * 4, dtype=np.float32); img.pixels.foreach_get(px); px = px.reshape(H, W, 4)   # rows bottom-up
    mask = _ref_mask(px)
    frac = float(mask.mean())
    if not 0.03 < frac < 0.92:
        raise RuntimeError(f"could not find the object in the reference picture (foreground {frac:.0%})")
    ys, xs = np.nonzero(mask)
    x0, x1, y0, y1 = xs.min(), xs.max(), ys.min(), ys.max()
    ref_occ = _occupancy(np.stack([(xs - x0) / max(x1 - x0, 1), (ys - y0) / max(y1 - y0, 1)], axis=1))
    m = hp.data
    co = np.empty(len(m.vertices) * 3, dtype=np.float64); m.vertices.foreach_get("co", co); co = co.reshape(-1, 3)
    nrm = np.empty(len(m.vertices) * 3, dtype=np.float64); m.vertex_normals.foreach_get("vector", nrm); nrm = nrm.reshape(-1, 3)
    # Find the camera the picture was taken from: orthographic views on a grid of azimuths (the model faces -Y, azimuth 0 = front)
    # and elevations, compared by outline overlap with the picture's object mask. A three-quarter photo matches azimuth +-30..60,
    # which the old four-side test could never find, so its colours used to be skipped.
    def cam_axes(az, el):
        a, e = math.radians(az), math.radians(el)
        pos = np.array([math.sin(a) * math.cos(e), -math.cos(a) * math.cos(e), math.sin(e)])   # camera direction from the object
        right = np.array([math.cos(a), math.sin(a), 0.0])
        up = np.cross(right, -pos)
        return pos, right, up / max(np.linalg.norm(up), 1e-9)

    sample = co[:: max(1, len(co) // 60000)]
    ref_aspect = (x1 - x0) / max(y1 - y0, 1)
    scores = {}
    # The picture projected here is the one the model was generated from, and the generators build the model in that picture's
    # camera frame (it faces -Y). So the camera is near azimuth 0; outlines of boxy objects match at +-45 too (a false match moved
    # a chest's lock onto its side in testing), so only a small azimuth range is searched and 0 is preferred. Elevation is free.
    for az in (-30, -15, 0, 15, 30):
        for el in (0, 10, 20, 30, 40):
            cam, right, up = cam_axes(az, el)
            u, v = sample @ right, sample @ up
            occ = _occupancy(np.stack([(u - u.min()) / max(np.ptp(u), 1e-9), (v - v.min()) / max(np.ptp(v), 1e-9)], axis=1))
            iou = float((occ & ref_occ).sum() / max((occ | ref_occ).sum(), 1))
            aspect = abs(np.log((np.ptp(u) / max(np.ptp(v), 1e-9)) / ref_aspect))
            scores[(az, el)] = (iou - 0.3 * aspect + (0.04 if az == 0 else 0.0), iou)
    (az, el), (score, iou) = max(scores.items(), key=lambda kv: kv[1][0])
    name = f"azimuth {az}°, elevation {el}°"
    if iou < 0.55:
        raise RuntimeError(f"the model's outline does not match the picture from any camera angle well enough (best {iou:.2f} at {name}); kept the generator's colours")
    cam, right, up = cam_axes(az, el)
    u, v = co @ right, co @ up
    s = x0 + (u - u.min()) / max(np.ptp(u), 1e-9) * (x1 - x0)
    t = y0 + (v - v.min()) / max(np.ptp(v), 1e-9) * (y1 - y0)
    inside = mask[np.clip(t.astype(int), 0, H - 1), np.clip(s.astype(int), 0, W - 1)]
    # visibility: only surfaces the camera actually sees get the picture (a depth buffer over the projected outline)
    G = 384
    gi = np.clip(((u - u.min()) / max(np.ptp(u), 1e-9) * (G - 1)).astype(np.int64), 0, G - 1)
    gj = np.clip(((v - v.min()) / max(np.ptp(v), 1e-9) * (G - 1)).astype(np.int64), 0, G - 1)
    depth = -(co @ cam)                     # smaller = closer to the camera
    zbuf = np.full(G * G, np.inf)
    np.minimum.at(zbuf, gj * G + gi, depth)
    size_ = float(np.ptp(co, axis=0).max())
    visible = depth <= zbuf[gj * G + gi] + size_ * 0.015
    facing = np.abs(nrm @ cam)
    weight = (np.clip((facing - 0.15) / 0.4, 0, 1) * inside * visible).astype(np.float64)
    # soften the border of the projected area so there is no visible seam
    ed = np.empty(len(m.edges) * 2, dtype=np.int64); m.edges.foreach_get("vertices", ed); ed = ed.reshape(-1, 2)
    deg = np.maximum(np.bincount(ed.ravel(), minlength=len(co)), 1)
    for _ in range(12):
        nb = np.bincount(ed[:, 0], weights=weight[ed[:, 1]], minlength=len(co)) + np.bincount(ed[:, 1], weights=weight[ed[:, 0]], minlength=len(co))
        weight = 0.5 * weight + 0.5 * nb / deg
    corner_v = np.empty(len(m.loops), dtype=np.int64); m.loops.foreach_get("vertex_index", corner_v)
    # Auto: only replace the generator's colours when they clearly differ from the picture
    ref_mean = px[mask][:, :3].mean(axis=0)
    gen_mean, diff = None, None
    try:
        mat0 = next(sl.material for sl in hp.material_slots if sl.material)
        b0 = next(n for n in mat0.node_tree.nodes if n.type == "BSDF_PRINCIPLED").inputs["Base Color"]
        gimg, _h = upstream_image(b0)
        guv = hp.data.uv_layers[0]
        if gimg is not None and guv.name != "ref_uv":
            gw, gh = gimg.size
            gpx = np.empty(gw * gh * 4, dtype=np.float32); gimg.pixels.foreach_get(gpx); gpx = gpx.reshape(gh, gw, 4)
            uvs = np.empty(len(m.loops) * 2, dtype=np.float32); guv.data.foreach_get("uv", uvs); uvs = uvs.reshape(-1, 2)
            sel = weight[corner_v] > 0.5
            if sel.any():
                ii = np.clip((uvs[sel, 1] % 1.0 * gh).astype(int), 0, gh - 1); jj = np.clip((uvs[sel, 0] % 1.0 * gw).astype(int), 0, gw - 1)
                gen_mean = gpx[ii, jj, :3].mean(axis=0)
                diff = float(np.linalg.norm(gen_mean - ref_mean))
    except Exception:
        pass
    if mode == "auto" and diff is not None and diff < 0.18:
        raise RuntimeError(f"the generated colours already match the picture (difference {diff:.2f}), so they were kept")
    # per-corner projected UVs (full image resolution in the shader), per-vertex blend weight
    uv = m.uv_layers.new(name="ref_uv")
    uv.data.foreach_set("uv", np.stack([s[corner_v] / W, t[corner_v] / H], axis=1).astype(np.float32).ravel())
    att = m.attributes.new("ref_w", "FLOAT", "POINT")
    att.data.foreach_set("value", weight.astype(np.float32))
    for mat in [sl.material for sl in hp.material_slots if sl.material]:
        nt = mat.node_tree
        bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if not bsdf:
            continue
        bc = bsdf.inputs["Base Color"]
        old = bc.links[0].from_socket if bc.is_linked else None
        mix = nt.nodes.new("ShaderNodeMix"); mix.data_type = "RGBA"; mix.blend_type = "MIX"
        tex = nt.nodes.new("ShaderNodeTexImage"); tex.image = img; tex.extension = "EXTEND"
        uvn = nt.nodes.new("ShaderNodeUVMap"); uvn.uv_map = "ref_uv"
        attn = nt.nodes.new("ShaderNodeAttribute"); attn.attribute_name = "ref_w"
        nt.links.new(uvn.outputs["UV"], tex.inputs["Vector"])
        if old is not None:
            nt.links.new(old, mix.inputs[6])
        else:
            mix.inputs[6].default_value = tuple(bc.default_value)
        nt.links.new(tex.outputs["Color"], mix.inputs[7])
        nt.links.new(attn.outputs["Fac"], mix.inputs[0])
        nt.links.new(mix.outputs[2], bc)
    return {"view": name, "silhouette_match": round(iou, 3), "covered": round(float((weight > 0.5).mean()), 3), "image": [W, H],
            "visible_from_camera": round(float(visible.mean()), 3), "colour_difference": None if diff is None else round(diff, 3), "mode": mode}


VIEW_AZIMUTH = {"front": 0.0, "left": 90.0, "back": 180.0, "right": -90.0}   # same cameras as SIL_VIEWS (front looks from -Y, left from +X)


def project_views(hp, spec_path):
    """Colour an (often untextured) generated mesh from several approved views (multi-view models such as Hunyuan3D 2.0 build shape only).
    spec: {"views": {"front": png, "left": png, "back": png, "right": png}, "yaw": deg}; relative paths are next to the spec file.
    Each view is projected orthographically from its own side (front 0, left 90, back 180, right -90 degrees, eye level), only onto
    surfaces that camera really sees (depth buffer) and that face it. Where several views see a surface, they are blended by how
    squarely they face it; surfaces no view sees take the colour of the most facing view anyway, so nothing stays grey."""
    spec = json.load(open(spec_path, encoding="utf-8"))
    base = os.path.dirname(os.path.abspath(spec_path))
    yaw = float(spec.get("yaw") or 0.0)
    m = hp.data
    co = np.empty(len(m.vertices) * 3, dtype=np.float64); m.vertices.foreach_get("co", co); co = co.reshape(-1, 3)
    nrm = np.empty(len(m.vertices) * 3, dtype=np.float64); m.vertex_normals.foreach_get("vector", nrm); nrm = nrm.reshape(-1, 3)
    corner_v = np.empty(len(m.loops), dtype=np.int64); m.loops.foreach_get("vertex_index", corner_v)
    size_ = float(np.ptp(co, axis=0).max())
    G = 384
    views, weights, facings, used = [], [], [], []
    for name, rel in (spec.get("views") or {}).items():
        if name not in VIEW_AZIMUTH:
            continue
        path = rel if os.path.isabs(rel) else os.path.join(base, rel)
        if not os.path.isfile(path):
            continue
        img = bpy.data.images.load(path)
        W, H = img.size
        px = np.empty(W * H * 4, dtype=np.float32); img.pixels.foreach_get(px); px = px.reshape(H, W, 4)
        mask = _ref_mask(px)
        frac = float(mask.mean())
        if not 0.03 < frac < 0.92:
            continue                                      # no clear object in this view: skip it rather than paint the background
        ys, xs = np.nonzero(mask)
        x0, x1, y0, y1 = xs.min(), xs.max(), ys.min(), ys.max()
        a = math.radians(VIEW_AZIMUTH[name] + yaw)
        cam = np.array([math.sin(a), -math.cos(a), 0.0])  # direction from the object to the camera
        right = np.array([math.cos(a), math.sin(a), 0.0])
        up = np.array([0.0, 0.0, 1.0])
        u, v = co @ right, co @ up
        # registration: one scale from the height (the views are orthographic, pixels are square), and horizontally the legs-and-torso
        # band (5-55 % of the height) aligned, not the bounding boxes. A hand drawn reaching forward in a side view widened the picture's
        # box and shifted the whole projection onto the backdrop (regression Test B, 23 Nov 2026: side views Delta E 26-27)
        hh = max(y1 - y0, 1)
        s = hh / max(np.ptp(v), 1e-9)
        vb = (v - v.min()) / max(np.ptp(v), 1e-9)
        band = (vb > 0.05) & (vb < 0.55)
        cu = (u[band].min() + u[band].max()) / 2 if band.any() else (u.min() + u.max()) / 2
        rows = mask[int(y0 + 0.05 * hh):int(y0 + 0.55 * hh) + 1]
        cols = np.nonzero(rows.any(axis=0))[0] if rows.size else np.array([])
        cx = (cols.min() + cols.max()) / 2 if len(cols) else (x0 + x1) / 2
        sx = cx + (u - cu) * s
        ty = y0 + (v - v.min()) * s
        # holes inside the outline (bright highlights read as backdrop) are filled: a pixel with the object to its left, right, above and
        # below is the object (regression Test B: white flecks where the mask had holes and the vertices fell back to the backdrop)
        lft = np.maximum.accumulate(mask, axis=1); rgt = np.maximum.accumulate(mask[:, ::-1], axis=1)[:, ::-1]
        dwn = np.maximum.accumulate(mask, axis=0); upw = np.maximum.accumulate(mask[::-1, :], axis=0)[::-1, :]
        mask = mask | (lft & rgt & dwn & upw)
        # a view colours a vertex only well inside the object's outline in its picture (edge pixels mix with the backdrop)
        er = mask.copy()
        for _ in range(max(2, int(0.008 * hh))):
            e2 = er.copy()
            e2[1:, :] &= er[:-1, :]; e2[:-1, :] &= er[1:, :]; e2[:, 1:] &= er[:, :-1]; e2[:, :-1] &= er[:, 1:]
            er = e2
        yi, xi = np.clip(ty.astype(int), 0, H - 1), np.clip(sx.astype(int), 0, W - 1)
        inside = er[yi, xi]
        inside_raw = mask[yi, xi]
        gi = np.clip(((u - u.min()) / max(np.ptp(u), 1e-9) * (G - 1)).astype(np.int64), 0, G - 1)
        gj = np.clip(((v - v.min()) / max(np.ptp(v), 1e-9) * (G - 1)).astype(np.int64), 0, G - 1)
        depth = -(co @ cam)
        zbuf = np.full(G * G, np.inf)
        np.minimum.at(zbuf, gj * G + gi, depth)
        visible = depth <= zbuf[gj * G + gi] + size_ * 0.015
        facing = np.clip(nrm @ cam, 0, 1)
        # a picture counts only for surfaces it faces within about 70 degrees: a grazing side view put its colours on the front of a
        # generated cape that bulges outside the front picture's outline (regression Test B, 23 Nov 2026: grey patches on the cape)
        steep = facing >= 0.35
        w = (facing ** 3) * inside * visible * steep
        views.append({"name": name, "img": img, "sx": sx / W, "ty": ty / H,
                      "w_raw": ((facing ** 3) * inside_raw * visible * steep).astype(np.float64)})
        weights.append(w.astype(np.float64))
        facings.append(facing)
        used.append(name)
    if not views:
        raise RuntimeError("none of the views showed a clear object to project")
    Wm = np.stack(weights)                                    # views x vertices
    tot = Wm.sum(axis=0)
    near = tot <= 1e-6                                        # not well inside any outline: a view whose outline holds them, before the last resort
    if near.any():
        Wr = np.stack([vw["w_raw"] for vw in views])
        Wm[:, near] = Wr[:, near]
        tot = Wm.sum(axis=0)
    unseen = tot <= 1e-6
    borrowed = 0
    if unseen.any() and (~unseen).any():
        # surfaces no picture shows inside its outline (a generated cape wider than the drawn one) take the colour place of the nearest
        # vertex a picture does show, instead of sampling the backdrop (regression Test B, 23 Nov 2026: light patches on the cape)
        from mathutils.kdtree import KDTree
        seen_i = np.nonzero(~unseen)[0]
        kd = KDTree(len(seen_i))
        for k_, i_ in enumerate(seen_i):
            kd.insert(co[i_], int(i_))
        kd.balance()
        for i_ in np.nonzero(unseen)[0]:
            _, j_, _ = kd.find(co[i_])
            Wm[:, i_] = Wm[:, j_]
            for vw in views:
                vw["sx"][i_], vw["ty"][i_] = vw["sx"][j_], vw["ty"][j_]
            borrowed += 1
        tot = Wm.sum(axis=0)
        unseen = tot <= 1e-6
    if unseen.any():                                          # surfaces no camera sees: the most facing view (by absolute facing) colours them
        best = np.argmax(np.stack([np.abs(nrm @ np.array([math.sin(math.radians(VIEW_AZIMUTH[n] + yaw)), -math.cos(math.radians(VIEW_AZIMUTH[n] + yaw)), 0.0]))
                                   for n in used]), axis=0)
        Wm[:, unseen] = 0.0
        Wm[best[unseen], np.nonzero(unseen)[0]] = 1.0
        tot = Wm.sum(axis=0)
    Wn = Wm / np.maximum(tot, 1e-9)
    # blend in the shader: c = v0; c = mix(c, v_k, w_k / (w_0 + ... + w_k)) gives the weighted average of all views
    cum = np.cumsum(Wn, axis=0)
    if not hp.material_slots or not any(sl.material for sl in hp.material_slots):
        mat = bpy.data.materials.new("generated_material"); mat.use_nodes = True
        hp.data.materials.append(mat)
    for k, vw in enumerate(views):
        uvl = m.uv_layers.new(name=f"view_uv_{k}")
        uvl.data.foreach_set("uv", np.stack([vw["sx"][corner_v], vw["ty"][corner_v]], axis=1).astype(np.float32).ravel())
        att = m.attributes.new(f"view_w_{k}", "FLOAT", "POINT")
        att.data.foreach_set("value", (Wn[k] / np.maximum(cum[k], 1e-9)).astype(np.float32))
    for mat in [sl.material for sl in hp.material_slots if sl.material]:
        nt = mat.node_tree
        bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if not bsdf:
            continue
        bc = bsdf.inputs["Base Color"]
        prev = None
        for k, vw in enumerate(views):
            tex = nt.nodes.new("ShaderNodeTexImage"); tex.image = vw["img"]; tex.extension = "EXTEND"
            uvn = nt.nodes.new("ShaderNodeUVMap"); uvn.uv_map = f"view_uv_{k}"
            nt.links.new(uvn.outputs["UV"], tex.inputs["Vector"])
            if prev is None:
                prev = tex.outputs["Color"]
                continue
            mix = nt.nodes.new("ShaderNodeMix"); mix.data_type = "RGBA"; mix.blend_type = "MIX"
            attn = nt.nodes.new("ShaderNodeAttribute"); attn.attribute_name = f"view_w_{k}"
            nt.links.new(prev, mix.inputs[6]); nt.links.new(tex.outputs["Color"], mix.inputs[7]); nt.links.new(attn.outputs["Fac"], mix.inputs[0])
            prev = mix.outputs[2]
        nt.links.new(prev, bc)
    seen = float((tot > 1e-6).mean()) if not unseen.all() else 0.0
    return {"mode": "views", "views": used, "yaw": yaw, "covered_by_some_view": round(float((~unseen).mean()), 3), "borrowed_from_nearest": borrowed,
            "per_view_share": {n: round(float((Wn[k] > 0.5).mean()), 3) for k, n in enumerate(used)}, "seen": round(seen, 3)}


def _channel_source(mat, channel):
    """(socket feeding the channel, constant) for roughness / metallic / occlusion of an imported glTF material."""
    nt = mat.node_tree
    if channel in ("roughness", "metallic"):
        b = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if not b:
            return None, 0.5 if channel == "roughness" else 0.0
        s = b.inputs["Roughness" if channel == "roughness" else "Metallic"]
        return (s.links[0].from_socket, None) if s.is_linked else (None, float(s.default_value))
    g = next((n for n in nt.nodes if n.type == "GROUP" and n.node_tree and "glTF" in n.node_tree.name), None)
    s = g.inputs.get("Occlusion") if g else None
    return (s.links[0].from_socket, None) if s is not None and s.is_linked else (None, 1.0)


def bake_base_colour(hp, cage, margin=16):
    """Bake the high poly's base colour exactly: whatever feeds each material's Base Color goes through an Emission shader, baked with EMIT.
    Measured 21 Nov 2026 with a known colour: Cycles' DIFFUSE/COLOR pass returns base colour x (1 - metallic) x 0.963 (Principled
    specular layer), i.e. 96% at metallic 0, 48% at 0.5 and BLACK at metallic 1, so every part the generator made metallic (a silver
    jacket the generator painted at luminance 0.93, gold trim, chrome) was baked dark. EMIT copies the authored colour (0.8 -> 0.8)."""
    mats = [sl.material for sl in hp.material_slots if sl.material and sl.material.use_nodes]
    restore = []
    try:
        for m in mats:
            mnt = m.node_tree
            b = next((n for n in mnt.nodes if n.type == "BSDF_PRINCIPLED"), None)
            outn = next((n for n in mnt.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None) \
                or next((n for n in mnt.nodes if n.type == "OUTPUT_MATERIAL"), None)
            if outn is None:
                continue
            prev = outn.inputs["Surface"].links[0].from_socket if outn.inputs["Surface"].is_linked else None
            em = mnt.nodes.new("ShaderNodeEmission")
            em.inputs["Strength"].default_value = 1.0
            if b is not None and b.inputs["Base Color"].is_linked:
                mnt.links.new(b.inputs["Base Color"].links[0].from_socket, em.inputs["Color"])
            elif b is not None:
                em.inputs["Color"].default_value = tuple(b.inputs["Base Color"].default_value)
            else:
                em.inputs["Color"].default_value = tuple(m.diffuse_color)
            mnt.links.new(em.outputs["Emission"], outn.inputs["Surface"])
            restore.append((mnt, outn, prev, em))
        bpy.ops.object.bake(type="EMIT", use_selected_to_active=True, cage_extrusion=cage, margin=margin)
    finally:
        for mnt, outn, prev, em in restore:
            if prev is not None:
                mnt.links.new(prev, outn.inputs["Surface"])
            mnt.nodes.remove(em)


def bake_pbr_channels(hp, nt, tex_size, out_dir, cage):
    """Carry the generator's roughness, metallic and ambient occlusion over to the game mesh. Each channel is routed through an
    Emission shader on the high poly and baked with EMIT, which copies the authored values exactly (Cycles has no metallic pass).
    A channel that is a constant everywhere becomes a factor, not a map."""
    mats = [sl.material for sl in hp.material_slots if sl.material and sl.material.use_nodes]
    out = {}
    for ch in ("roughness", "metallic", "occlusion"):
        srcs = [_channel_source(m, ch) for m in mats]
        if not srcs:
            continue
        if all(s is None for s, _ in srcs):
            vals = [c for _, c in srcs]
            out[ch] = {"constant": round(sum(vals) / len(vals), 4)}
            continue
        img = bpy.data.images.new(ch, tex_size, tex_size, alpha=False)
        img.colorspace_settings.name = "Non-Color"
        node = nt.nodes.new("ShaderNodeTexImage"); node.image = img
        nt.nodes.active = node
        restore = []
        for m, (sock, const) in zip(mats, srcs):
            mnt = m.node_tree
            outn = next((n for n in mnt.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None) or next(n for n in mnt.nodes if n.type == "OUTPUT_MATERIAL")
            prev = outn.inputs["Surface"].links[0].from_socket if outn.inputs["Surface"].is_linked else None
            em = mnt.nodes.new("ShaderNodeEmission")
            if sock is not None:
                mnt.links.new(sock, em.inputs["Color"])
            else:
                em.inputs["Color"].default_value = (const, const, const, 1.0)
            mnt.links.new(em.outputs["Emission"], outn.inputs["Surface"])
            restore.append((mnt, outn, prev, em))
        try:
            bpy.ops.object.bake(type="EMIT", use_selected_to_active=True, cage_extrusion=cage, margin=16)
        finally:
            for mnt, outn, prev, em in restore:
                if prev is not None:
                    mnt.links.new(prev, outn.inputs["Surface"])
                mnt.nodes.remove(em)
        path = os.path.join(out_dir, "textures", f"{ch}.png")
        img.filepath_raw = path; img.file_format = "PNG"; img.save()
        out[ch] = {"image": img, "node": node, "path": path}
    return out


def reference_brightness(ref_path):
    """Mean sRGB luminance of the object in its reference picture (pixels that differ from the picture's border colour)."""
    if not ref_path or not os.path.isfile(ref_path):
        return None
    img = bpy.data.images.load(ref_path)
    w, h = img.size
    px = np.empty(w * h * img.channels, dtype=np.float32); img.pixels.foreach_get(px)
    px = px.reshape(h, w, img.channels)[:, :, :3]
    bpy.data.images.remove(img)
    border = np.concatenate([px[0], px[-1], px[:, 0], px[:, -1]])
    bg = np.median(border, axis=0)
    obj = np.linalg.norm(px - bg, axis=2) > 0.12
    if obj.mean() < 0.01:
        return None
    return float((px[obj] @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)).mean())


def metal_plausibility(base_img, pbr, tex_size, ref_lum=None):
    """Physically, a metal's base colour is its reflectance and is bright (iron ~0.56 linear, silver ~0.97). The generator sometimes
    splits a bright shiny surface into DARK base colour + metallic 1, which renders almost black under neutral light (19 Nov 2026:
    a silver jacket, 38% of the surface metallic with base colour 83/255). Metal texels are lifted to a plausible metal brightness:
    L' = 0.70 + 0.30 L (order and detail kept, hue kept), blended in by the metallic value. Non-metal texels are untouched."""
    v = pbr.get("metallic", {})
    if "image" not in v:
        return None
    n = tex_size * tex_size
    met = np.empty(n * 4, dtype=np.float32); v["image"].pixels.foreach_get(met); met = met[0::4]
    px = np.empty(n * 4, dtype=np.float32); base_img.pixels.foreach_get(px); px = px.reshape(-1, 4)
    rgb = px[:, :3]
    lum = rgb @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
    # near-black "metal" is glossy black plastic / rubber / hair (any dielectric reflects ~4%, a black one shows only that): make it
    # non-metal and keep its colour. Lifting it as metal turned glossy black Funko hair teal (19 Nov 2026).
    # which way a dark "metal" texel goes is decided by the picture the part was built from: a bright object (a silver jacket) is
    # lifted to metal, a dark one (hair, boots) becomes glossy black plastic, a mixed one (striped sleeve) splits at luminance 0.20.
    # (Brightness alone cannot tell them apart: the generator gave the silver jacket and the black hair the same near-black colour.)
    # 0.55: a silver jacket measured 0.59; a silver-and-black striped sleeve 0.47 and a silver buckle on a black strap 0.47 are mixed
    mode = "bright" if ref_lum is not None and ref_lum >= 0.55 else "dark" if ref_lum is not None and ref_lum <= 0.25 else "mixed"
    black = (met > 0.5) & (lum < (0.0 if mode == "bright" else 0.55 if mode == "dark" else 0.20))
    black_darkened = 0.0
    if black.any():
        mpx = np.empty(n * 4, dtype=np.float32); v["image"].pixels.foreach_get(mpx); mpx = mpx.reshape(-1, 4)
        mpx[black, :3] = 0.0
        v["image"].pixels.foreach_set(mpx.ravel())
        if v.get("path"):
            v["image"].filepath_raw = v["path"]; v["image"].save()
        # The generator's colour on a "metal" texel is a reflectance tint, not the diffuse colour of black plastic: as a dielectric it must
        # be (nearly) black. Measured 21 Nov 2026: a Funko's black hair kept the generator's dark teal (flat render clearly green) once the
        # base colour was baked exactly. Darken it by (1 - metallic), in linear light, which is what the old bake did on these texels only.
        f = (1.0 - met[black])[:, None]
        c = np.clip(rgb[black], 0.0, 1.0)
        lin = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4) * f
        rgb[black] = np.where(lin <= 0.0031308, lin * 12.92, 1.055 * np.power(np.maximum(lin, 0.0), 1 / 2.4) - 0.055)
        base_img.pixels.foreach_set(px.ravel())
        if base_img.filepath_raw:
            base_img.save()
        black_darkened = float(black.mean())
        met = np.where(black, 0.0, met)
    dark_metal = (met > 0.5) & (lum < 0.55)
    share = float(dark_metal.mean())
    if share < 0.02:
        return {"changed_share": round(share, 4), "black_dielectric_share": round(float(black.mean()), 4), "applied": False,
                "black_darkened_share": round(black_darkened, 4), "reference_luminance": None if ref_lum is None else round(ref_lum, 3), "mode": mode}
    w = np.clip((met - 0.3) / 0.4, 0.0, 1.0)
    target = 0.70 + 0.30 * lum
    new_lum = lum + w * (target - lum)
    scale = np.where(lum > 1e-4, new_lum / np.maximum(lum, 1e-4), 1.0)
    out = np.where((w > 0)[:, None] & (lum <= 1e-4)[:, None], np.repeat(new_lum[:, None], 3, axis=1), rgb * scale[:, None])
    px[:, :3] = np.clip(out, 0.0, 1.0)
    base_img.pixels.foreach_set(px.ravel())
    if base_img.filepath_raw:
        base_img.save()
    return {"changed_share": round(share, 4), "black_dielectric_share": round(float(black.mean()), 4), "applied": True,
            "black_darkened_share": round(black_darkened, 4),
            "reference_luminance": None if ref_lum is None else round(ref_lum, 3), "mode": mode,
            "method": "near-black metal texels -> non-metal (glossy black plastic); mid-dark metal texels lifted to L' = 0.70 + 0.30 L"}


def _save_plane(name, plane, tex_size, path):
    """Write a single-channel float plane (tex_size*tex_size, Blender pixel order) as a grey Non-Color PNG."""
    img = bpy.data.images.new(name, tex_size, tex_size, alpha=False)
    img.colorspace_settings.name = "Non-Color"
    p = plane.astype(np.float32)
    img.pixels.foreach_set(np.stack([p, p, p, np.ones_like(p)], axis=1).ravel())
    img.filepath_raw = path; img.file_format = "PNG"; img.save()
    return img


def wire_pbr(nt, bsdf, pbr, tex_size, out_dir, override=None, override_note=None):
    """Pack the channels into the glTF occlusion/roughness/metallic map (R/G/B) and wire it the way Blender's glTF exporter reads it
    (Separate Color G->Roughness, B->Metallic, R->glTF Material Output Occlusion). `override` holds full-size planes that replace
    flat generator channels (material regions from the reference). Returns texture entries for the report."""
    entries = []
    override = override or {}
    if not any("image" in v for v in pbr.values()) and not override:
        for ch, sock in (("roughness", "Roughness"), ("metallic", "Metallic")):
            if "constant" in pbr.get(ch, {}):
                bsdf.inputs[sock].default_value = pbr[ch]["constant"]
        return entries
    n = tex_size * tex_size
    planes = {}
    for ch, default in (("occlusion", 1.0), ("roughness", 0.6), ("metallic", 0.0)):
        v = pbr.get(ch, {})
        if "node" in v:
            nt.nodes.remove(v["node"])
        if ch in override:
            planes[ch] = override[ch].astype(np.float32)
            path = os.path.join(out_dir, "textures", f"{ch}.png")
            _save_plane(ch + "_regions", planes[ch], tex_size, path)
            entries.append({"file": f"textures/{ch}.png", "roles": [ch], "size": [tex_size, tex_size], "bytes": os.path.getsize(path),
                            "note": override_note or "separate map, from the materials Demon found in the reference (the generator's own channel was flat)"})
        elif "image" in v:
            a = np.empty(n * 4, dtype=np.float32); v["image"].pixels.foreach_get(a)
            planes[ch] = a[0::4].copy()
            entries.append({"file": f"textures/{ch}.png", "roles": [ch], "size": [tex_size, tex_size], "bytes": os.path.getsize(v["path"]),
                            "note": "separate map (Unity, Unreal and other engines that want one channel per file)"})
        else:
            planes[ch] = np.full(n, v.get("constant", default), dtype=np.float32)
    orm = np.stack([planes["occlusion"], planes["roughness"], planes["metallic"], np.ones(n, dtype=np.float32)], axis=1).ravel()
    oimg = bpy.data.images.new("occlusion_roughness_metallic", tex_size, tex_size, alpha=False)
    oimg.colorspace_settings.name = "Non-Color"
    oimg.pixels.foreach_set(orm)
    opath = os.path.join(out_dir, "textures", "occlusion_roughness_metallic.png")
    oimg.filepath_raw = opath; oimg.file_format = "PNG"; oimg.save()
    tex = nt.nodes.new("ShaderNodeTexImage"); tex.image = oimg
    sep = nt.nodes.new("ShaderNodeSeparateColor")
    nt.links.new(tex.outputs["Color"], sep.inputs["Color"])
    nt.links.new(sep.outputs["Green"], bsdf.inputs["Roughness"])
    nt.links.new(sep.outputs["Blue"], bsdf.inputs["Metallic"])
    grp = bpy.data.node_groups.get("glTF Material Output") or bpy.data.node_groups.new("glTF Material Output", "ShaderNodeTree")
    if not any(getattr(s, "name", "") == "Occlusion" and getattr(s, "in_out", "INPUT") == "INPUT" for s in grp.interface.items_tree):
        grp.interface.new_socket(name="Occlusion", in_out="INPUT", socket_type="NodeSocketFloat")
    gnode = nt.nodes.new("ShaderNodeGroup"); gnode.node_tree = grp
    nt.links.new(sep.outputs["Red"], gnode.inputs["Occlusion"])
    entries.insert(0, {"file": "textures/occlusion_roughness_metallic.png", "roles": ["occlusion", "roughness", "metallic"], "size": [tex_size, tex_size],
                       "bytes": os.path.getsize(opath), "note": "glTF packed map: R=occlusion, G=roughness, B=metallic"})
    return entries


def _uv_tris(o):
    """UVs per loop and the UV-space triangles (fan of every polygon) as loop index arrays (A, B, C) plus their polygon index."""
    m = o.data
    uvs = np.empty(len(m.loops) * 2, dtype=np.float64); m.uv_layers.active.data.foreach_get("uv", uvs); uvs = uvs.reshape(-1, 2)
    npoly = len(m.polygons)
    ls = np.empty(npoly, dtype=np.int64); m.polygons.foreach_get("loop_start", ls)
    lt = np.empty(npoly, dtype=np.int64); m.polygons.foreach_get("loop_total", lt)
    ta, tb, tc, tp = [], [], [], []
    for k in range(1, int(lt.max()) - 1):
        sel = np.nonzero(lt >= k + 2)[0]
        ta.append(ls[sel]); tb.append(ls[sel] + k); tc.append(ls[sel] + k + 1); tp.append(sel)
    return uvs, *(np.concatenate(x) for x in (ta, tb, tc, tp))


def _uv_coverage(uvs, A, B, Cc, res):
    """How many UV triangles cover each texel of a res x res grid (rows bottom-up, like Blender's pixel arrays)."""
    cnt = np.zeros((res, res), dtype=np.int16)
    S = uvs * res
    for i in range(len(A)):
        qa, qb, qc = S[A[i]], S[B[i]], S[Cc[i]]
        x0, x1 = max(int(min(qa[0], qb[0], qc[0])), 0), min(int(max(qa[0], qb[0], qc[0])) + 1, res)
        y0, y1 = max(int(min(qa[1], qb[1], qc[1])), 0), min(int(max(qa[1], qb[1], qc[1])) + 1, res)
        if x1 <= x0 or y1 <= y0:
            continue
        d = (qb[1] - qc[1]) * (qa[0] - qc[0]) + (qc[0] - qb[0]) * (qa[1] - qc[1])
        if abs(d) < 1e-12:
            continue
        X, Y = np.meshgrid(np.arange(x0, x1) + 0.5, np.arange(y0, y1) + 0.5)
        w1 = ((qb[1] - qc[1]) * (X - qc[0]) + (qc[0] - qb[0]) * (Y - qc[1])) / d
        w2 = ((qc[1] - qa[1]) * (X - qc[0]) + (qa[0] - qc[0]) * (Y - qc[1])) / d
        cnt[y0:y1, x0:x1] += ((w1 > 0) & (w2 > 0) & (w1 + w2 < 1)).astype(np.int16)
    return cnt


def _srgb_to_lab(rgb):
    """sRGB (0-1, ...x3) to CIE Lab (D65)."""
    c = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    xyz = c @ np.array([[0.4124, 0.2126, 0.0193], [0.3576, 0.7152, 0.1192], [0.1805, 0.0722, 0.9505]], dtype=np.float32)
    xyz = xyz / np.array([0.95047, 1.0, 1.08883], dtype=np.float32)
    f = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16 / 116)
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])], axis=-1)


def material_regions(base_img, regions, used512, tex_size):
    """Material ID from the reference: every texel of the baked colour map goes to the nearest listed material by colour (CIE Lab,
    lightness weighted down because painted textures carry baked-in shading). Returns full-size metallic / roughness planes, the
    label map at the working resolution, and each material's share of the used texture area."""
    res = min(tex_size, 2048)
    px = _small_pixels(base_img, res)[..., :3]
    lab = _srgb_to_lab(np.clip(px, 0, 1))
    refs = []
    for r in regions:
        h = str(r.get("color", "#808080")).lstrip("#")
        rgb = np.array([int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)], dtype=np.float32) if len(h) == 6 else np.full(3, 0.5, dtype=np.float32)
        refs.append(_srgb_to_lab(rgb[None])[0])
    refs = np.array(refs, dtype=np.float32)
    w = np.array([0.5, 1.0, 1.0], dtype=np.float32)
    used = np.kron(used512, np.ones((res // 512, res // 512), dtype=bool)) if res > 512 else used512
    # The listed colours are idealised (a picture's "gold" is brighter than the baked albedo), so start from them and let
    # k-means move each material's centre onto the texture's real colours. Material i stays material i.
    centres = refs * w
    pts = (lab[used] * w)[:: max(1, int(used.sum()) // 150_000)]
    for _ in range(12):
        lbl = (((pts[:, None, :] - centres[None]) ** 2).sum(-1)).argmin(-1)
        moved = centres.copy()
        for i in range(len(centres)):
            sel = lbl == i
            if sel.sum() >= 50:
                moved[i] = pts[sel].mean(0)
        if np.abs(moved - centres).max() < 0.05:
            centres = moved
            break
        centres = moved
    d = (((lab * w)[:, :, None, :] - centres[None, None, :, :]) ** 2).sum(-1)
    labels = d.argmin(-1)
    # majority filter (5x5): painted highlights in wood grain would otherwise speckle the metal mask
    if len(regions) > 1:
        def box(a, r=2):
            p = np.pad(a, r, mode="edge").cumsum(0).cumsum(1)
            p = np.pad(p, ((1, 0), (1, 0)))
            n = 2 * r + 1
            return p[n:, n:] - p[:-n, n:] - p[n:, :-n] + p[:-n, :-n]
        labels = np.stack([box((labels == i).astype(np.float32)) for i in range(len(regions))]).argmax(0)
    metal = np.array([1.0 if r.get("metallic") in (True, 1, "1", "true", "yes") or (isinstance(r.get("metallic"), (int, float)) and r["metallic"] >= 0.5) else 0.0
                      for r in regions], dtype=np.float32)
    rough = np.array([float(np.clip(float(r.get("roughness", 0.6)), 0.05, 1.0)) for r in regions], dtype=np.float32)
    k = tex_size // res
    up = (lambda a: np.kron(a, np.ones((k, k), dtype=a.dtype))) if k > 1 else (lambda a: a)
    shares = [round(float((labels[used] == i).mean()), 3) if used.any() else 0.0 for i in range(len(regions))]
    return {"metallic": up(metal[labels]).ravel(), "roughness": up(rough[labels]).ravel(), "labels": labels, "res": res, "shares": shares}


def _small_pixels(img, res):
    """RGBA float array (res, res, 4) of an image, downscaled on a copy (the baked image itself is untouched)."""
    c = img.copy()
    c.scale(res, res)
    a = np.empty(res * res * 4, dtype=np.float32); c.pixels.foreach_get(a)
    bpy.data.images.remove(c)
    return a.reshape(res, res, 4)


def _full_pixels(img):
    w, h = img.size
    a = np.empty(w * h * 4, dtype=np.float32); img.pixels.foreach_get(a)
    return a.reshape(h, w, 4)


def uv_texture_checks(o, base_img=None, normal_img=None, res=512, map_res=None):
    """Before export: UV overlap, texture usage, area stretch, UVs outside 0-1, unbaked (empty) colour areas, invalid normal-map texels.
    map_res: measure the maps at their own resolution over the UV coverage at that resolution. At 512 px a 4096 px map with many small
    islands blends island edges with the empty background (measured 23 Nov 2026 on the fan: 3.8 % "invalid" normal texels at 512 px,
    0.19 % at 4096 px over the exact coverage)."""
    m = o.data
    npoly = len(m.polygons)
    a3 = np.empty(npoly, dtype=np.float64); m.polygons.foreach_get("area", a3)
    uvs, A, B, Cc, P = _uv_tris(o)
    pa, pb, pc = uvs[A], uvs[B], uvs[Cc]
    tri_uv = 0.5 * np.abs((pb[:, 0] - pa[:, 0]) * (pc[:, 1] - pa[:, 1]) - (pc[:, 0] - pa[:, 0]) * (pb[:, 1] - pa[:, 1]))
    a2 = np.zeros(npoly); np.add.at(a2, P, tri_uv)
    ratio = (a2 / max(a2.sum(), 1e-12)) / np.maximum(a3 / max(a3.sum(), 1e-12), 1e-12)
    stretched = float(a3[(ratio > 2) | (ratio < 0.5)].sum() / max(a3.sum(), 1e-12))
    outside = float(((uvs < -0.001) | (uvs > 1.001)).any(axis=1).mean())
    cnt = _uv_coverage(uvs, A, B, Cc, res)
    used = cnt > 0
    rep = {"texture_used": round(float(used.mean()), 3), "uv_overlap": round(float((cnt > 1).sum() / max(used.sum(), 1)), 4),
           "stretched_area": round(stretched, 4), "uv_outside_0_1": round(outside, 4)}
    mused = used
    if map_res and map_res != res:
        mused = _uv_coverage(uvs, A, B, Cc, map_res) > 0
        rep["maps_measured_px"] = int(map_res)

    def pix(img):
        if map_res and tuple(img.size) == (map_res, map_res):
            return _full_pixels(img)
        return _small_pixels(img, map_res or res)
    if base_img is not None:
        px = pix(base_img)[..., :3]
        lum = px @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
        rep["unbaked_colour_area"] = round(float((lum[mused] < 0.004).mean()) if mused.any() else 0.0, 4)
        del px, lum
    if normal_img is not None:
        n = pix(normal_img)[..., :3] * 2 - 1
        ln = np.linalg.norm(n, axis=2)
        bad = (np.abs(ln - 1) > 0.25) | (n[..., 2] < 0)
        rep["invalid_normal_texels"] = round(float(bad[mused].mean()) if mused.any() else 0.0, 4)
        del n, ln, bad
    reasons = []
    if rep["uv_overlap"] > 0.02:
        reasons.append(f"{rep['uv_overlap']:.1%} of the used texture area is shared by overlapping UVs (texture would repeat on two places)")
    if rep["stretched_area"] > 0.10:
        reasons.append(f"{rep['stretched_area']:.0%} of the surface has stretched or squashed UVs (blurry or smeared texture there)")
    if rep["texture_used"] < 0.30:
        reasons.append(f"only {rep['texture_used']:.0%} of the texture is used (wasted resolution)")
    if rep["uv_outside_0_1"] > 0.001:
        reasons.append(f"{rep['uv_outside_0_1']:.1%} of UV points lie outside the 0-1 square")
    if rep.get("unbaked_colour_area", 0) > 0.02:
        reasons.append(f"{rep['unbaked_colour_area']:.1%} of the colour map stayed empty (the bake missed the original surface there)")
    if rep.get("invalid_normal_texels", 0) > 0.02:
        reasons.append(f"{rep['invalid_normal_texels']:.1%} of normal-map pixels are invalid")
    rep["verdict"], rep["reasons"] = ("warning" if reasons else "ok"), reasons
    return rep


# ---------------------------------------------------------------- parts, hierarchy, LODs, collision and every export (M7)
# Distinct, nameable colours for the parts sheet the vision model reads (part i = colour i).
PART_COLOURS = [("red", (0.90, 0.10, 0.10)), ("green", (0.10, 0.72, 0.15)), ("blue", (0.12, 0.30, 0.95)), ("yellow", (0.96, 0.86, 0.10)),
                ("magenta", (0.88, 0.12, 0.80)), ("cyan", (0.10, 0.85, 0.90)), ("orange", (1.00, 0.50, 0.05)), ("purple", (0.48, 0.20, 0.80)),
                ("white", (0.96, 0.96, 0.96)), ("pink", (1.00, 0.62, 0.72)), ("brown", (0.50, 0.30, 0.10)), ("lime", (0.62, 1.00, 0.30))]


def slug(s, fallback="part"):
    s = re.sub(r"[^a-z0-9]+", "_", str(s).lower()).strip("_")
    return (s or fallback)[:40]


def _poly_loops(m):
    """Per polygon: loop_start, loop_total, area; per corner (in polygon order): its polygon and its loop index."""
    n = len(m.polygons)
    ls = np.empty(n, dtype=np.int64); m.polygons.foreach_get("loop_start", ls)
    lt = np.empty(n, dtype=np.int64); m.polygons.foreach_get("loop_total", lt)
    area = np.empty(n, dtype=np.float64); m.polygons.foreach_get("area", area)
    pid = np.repeat(np.arange(n), lt)
    li = np.repeat(ls, lt) + (np.arange(int(lt.sum())) - np.repeat(np.cumsum(lt) - lt, lt))
    return ls, lt, area, pid, li


def _face_pairs(m, pid, li):
    """Pairs of faces that share an edge."""
    le = np.empty(len(m.loops), dtype=np.int64); m.loops.foreach_get("edge_index", le)
    e = le[li]
    order = np.argsort(e, kind="stable")
    es, ps = e[order], pid[order]
    same = es[1:] == es[:-1]
    a, b = ps[:-1][same], ps[1:][same]
    keep = a != b
    return a[keep], b[keep]


def _loop_uvs(m):
    uvs = np.empty(len(m.loops) * 2, dtype=np.float64)
    m.uv_layers.active.data.foreach_get("uv", uvs)
    return uvs.reshape(-1, 2)


def _face_labels(m, labels, res, pid, li, lt):
    """Material label of every face: majority of the label map sampled at its UV centre (weight 2) and near each corner."""
    n = len(m.polygons)
    if labels is None:
        return np.zeros(n, dtype=np.int64)
    cu = _loop_uvs(m)[li]
    cen = np.zeros((n, 2)); np.add.at(cen, pid, cu); cen /= lt[:, None]
    votes = np.zeros((n, int(labels.max()) + 1))

    def at(pts):
        x = np.clip((pts[:, 0] * res).astype(np.int64), 0, res - 1)
        y = np.clip((pts[:, 1] * res).astype(np.int64), 0, res - 1)
        return labels[y, x]
    np.add.at(votes, (np.arange(n), at(cen)), 2.0)
    np.add.at(votes, (pid, at(0.6 * cu + 0.4 * cen[pid])), 1.0)
    return votes.argmax(1)


def _components(n, a, b, lab):
    """Connected groups of faces that share an edge and a label: face -> group id."""
    adj = [[] for _ in range(n)]
    same = lab[a] == lab[b]
    for x, y in zip(a[same].tolist(), b[same].tolist()):
        adj[x].append(y); adj[y].append(x)
    comp = [-1] * n
    k = 0
    for s in range(n):
        if comp[s] >= 0:
            continue
        comp[s] = k
        stack = [s]
        while stack:
            x = stack.pop()
            for y in adj[x]:
                if comp[y] < 0:
                    comp[y] = k
                    stack.append(y)
        k += 1
    return np.array(comp, dtype=np.int64), k


def segment_parts(o, labels=None, res=512, min_share=0.004, max_parts=24):
    """Parts of the game mesh: every face gets the material found in the reference picture (label map), each connected region
    of one material becomes a part, a region smaller than min_share of the surface joins the neighbour it shares most edges
    with, and separate shells too small to matter join the nearest part. Without a label map the parts are the separate shells.
    Returns (face -> part, [{label, area_share}]) with part 0 the largest."""
    m = o.data
    n = len(m.polygons)
    ls, lt, area, pid, li = _poly_loops(m)
    a, b = _face_pairs(m, pid, li)
    lab = _face_labels(m, labels, res, pid, li, lt)
    if labels is not None and n:
        L = int(lab.max()) + 1
        for _ in range(2):   # a face surrounded by another material takes it (smooths the stair-stepped border)
            cnt = np.zeros((n, L)); np.add.at(cnt, (a, lab[b]), 1); np.add.at(cnt, (b, lab[a]), 1)
            best = cnt.argmax(1)
            deg = np.maximum(cnt.sum(1), 1)
            lab = np.where((cnt[np.arange(n), best] >= 0.75 * deg) & (best != lab), best, lab)
    total = max(float(area.sum()), 1e-12)
    thr = min_share
    for _ in range(80):
        comp, k = _components(n, a, b, lab)
        carea = np.bincount(comp, weights=area, minlength=k)
        clab = np.zeros(k, dtype=np.int64); clab[comp] = lab
        small = carea < thr * total
        ca, cb = comp[a], comp[b]
        cross = ca != cb
        nb = {}
        for s_, d_ in zip(np.concatenate([ca[cross], cb[cross]]).tolist(), np.concatenate([cb[cross], ca[cross]]).tolist()):
            if small[s_]:
                row = nb.setdefault(s_, {})
                row[d_] = row.get(d_, 0) + 1
        if nb:
            for c in sorted(nb, key=lambda c: carea[c]):
                clab[c] = clab[max(nb[c].items(), key=lambda kv: (kv[1], carea[kv[0]]))[0]]
            lab = clab[comp]
            continue
        if int((~small).sum()) <= max_parts:
            break
        thr *= 1.6
    big = np.nonzero(~small)[0]
    if not len(big):
        big = np.array([int(np.argmax(carea))])
    if len(big) < k:   # leftover small shells (not touching anything): join the nearest big part
        cen = np.empty(n * 3, dtype=np.float64); m.polygons.foreach_get("center", cen); cen = cen.reshape(-1, 3)
        csum = np.zeros((k, 3)); np.add.at(csum, comp, cen * area[:, None])
        ccen = csum / np.maximum(carea, 1e-12)[:, None]
        target = np.arange(k)
        for c in np.nonzero(small)[0]:
            if c not in big:
                target[c] = big[int(np.argmin(((ccen[big] - ccen[c]) ** 2).sum(1)))]
        comp = target[comp]
    ids, comp = np.unique(comp, return_inverse=True)
    k = len(ids)
    carea = np.bincount(comp, weights=area, minlength=k)
    order = np.argsort(-carea)
    remap = np.empty(k, dtype=np.int64); remap[order] = np.arange(k)
    comp = remap[comp]
    carea = carea[order]
    la = np.zeros((k, int(lab.max()) + 1)); np.add.at(la, (comp, lab), area)
    return comp, [{"label": int(la[i].argmax()), "area_share": round(float(carea[i] / total), 4)} for i in range(k)]


def default_part_names(info, materials, model_name):
    """'dark_wood_planks', 'gold_trim_1', 'gold_trim_2' ... (the vision model may rename them later)."""
    if len(info) == 1:
        return ["body"]
    base = [slug(materials[p["label"]]["name"]) if materials and p["label"] < len(materials) else "part" for p in info]
    count = {b: base.count(b) for b in base}
    seen, out = {}, []
    for b in base:
        if count[b] > 1:
            seen[b] = seen.get(b, 0) + 1
            b = f"{b}_{seen[b]}"
        out.append(b + "_part" if b == model_name else b)
    return out


def split_parts(lp, comp, k):
    """One object per part. Custom normals keep the shading identical across the cuts (no seams where parts meet)."""
    m = lp.data
    m.normals_split_custom_set([tuple(c.vector) for c in m.corner_normals])
    if k <= 1:
        return [lp]
    mat = m.materials[0] if len(m.materials) else None
    at = m.attributes.new("ge_part", "INT", "FACE")
    at.data.foreach_set("value", comp.astype(np.int32))
    for _ in range(k - 1):
        m.materials.append(mat)
    m.polygons.foreach_set("material_index", comp.astype(np.int32))
    m.update()
    before = set(bpy.data.objects)
    _select_only([lp], lp)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.mesh.separate(type="MATERIAL")
    bpy.ops.object.mode_set(mode="OBJECT")
    parts = [None] * k
    for o in [lp] + [x for x in bpy.data.objects if x not in before and x.type == "MESH"]:
        d = o.data
        v = np.empty(len(d.polygons), dtype=np.int32); d.attributes["ge_part"].data.foreach_get("value", v)
        parts[int(np.bincount(v).argmax())] = o
        d.attributes.remove(d.attributes["ge_part"])
        d.materials.clear()
        d.materials.append(mat)
        d.polygons.foreach_set("material_index", np.zeros(len(d.polygons), dtype=np.int32))
        d.update()
    return [p for p in parts if p is not None]


def build_hierarchy(name, parts, info, names):
    """Root empty (the model's origin: bottom centre) with the parts as children, each with its pivot at its own centre."""
    root = bpy.data.objects.new(name, None)
    bpy.context.scene.collection.objects.link(root)
    root["ge_root"] = 1
    root.empty_display_size = 0.1
    for i, (o, nm) in enumerate(zip(parts, names)):
        o.name = nm
        o.data.name = nm
        o["ge_index"] = i
        o["ge_label"] = info[i].get("label_name", "")
        o.parent = root
        _select_only([o], o)
        bpy.ops.object.origin_set(type="ORIGIN_GEOMETRY", center="BOUNDS")
    return root


def scene_parts():
    root = next((o for o in bpy.data.objects if o.get("ge_root")), None)
    parts = sorted((o for o in (root.children if root else []) if o.type == "MESH"), key=lambda o: o.get("ge_index", 0))
    return root, parts


def _link(o):
    bpy.context.scene.collection.objects.link(o)
    return o


def _remove(objs):
    for o in objs:
        me = o.data if o.type == "MESH" else None
        bpy.data.objects.remove(o, do_unlink=True)
        if me is not None and me.users == 0:
            bpy.data.meshes.remove(me)


def _tri_count(o):
    lt = np.empty(len(o.data.polygons), dtype=np.int64); o.data.polygons.foreach_get("loop_total", lt)
    return int(np.maximum(lt - 2, 0).sum())


def _smooth_all(o):
    o.data.polygons.foreach_set("use_smooth", np.ones(len(o.data.polygons), dtype=bool))


def joined_copy(parts, name):
    """All parts as one mesh in model space, with the cuts between parts welded again (what STL, LODs and collision use)."""
    copies = []
    for p in parts:
        c = p.copy(); c.data = p.data.copy()
        _link(c)
        mw = p.matrix_world.copy()
        c.parent = None
        c.matrix_world = mw
        copies.append(c)
    _select_only(copies, copies[0])
    if len(copies) > 1:
        bpy.ops.object.join()
    j = bpy.context.view_layer.objects.active
    j.name = name
    j.data.name = name
    _select_only([j], j)
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    try:
        bpy.ops.mesh.customdata_custom_splitnormals_clear()
    except Exception:
        pass
    mn, mx = bbox([j])
    bm = bmesh.new(); bm.from_mesh(j.data)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=max((mx - mn).length, 1e-6) * 1e-6)
    bm.to_mesh(j.data); bm.free()
    _smooth_all(j)
    return j


def make_lods(j, name, fracs=(0.5, 0.25)):
    """LOD1 / LOD2: the welded mesh triangulated and collapse-decimated to 50% / 25% of the triangles (same UVs and textures)."""
    out = []
    base = _tri_count(j)
    for lvl, frac in enumerate(fracs, start=1):
        c = j.copy(); c.data = j.data.copy(); _link(c)
        c.name = c.data.name = f"{name}_LOD{lvl}"
        _apply_mod(c, c.modifiers.new("tri", "TRIANGULATE"))
        d = c.modifiers.new("lod", "DECIMATE"); d.decimate_type = "COLLAPSE"; d.ratio = frac; d.use_collapse_triangulate = True
        _apply_mod(c, d)
        _smooth_all(c)
        out.append((c, {"level": lvl, "triangles": _tri_count(c), "target_ratio": frac, "ratio": round(_tri_count(c) / max(base, 1), 3)}))
    return out


def _hull_bm(points):
    bm = bmesh.new()
    for p in points:
        bm.verts.new(p)
    if len(bm.verts) < 4:
        return bm
    r = bmesh.ops.convex_hull(bm, input=bm.verts[:], use_existing_faces=False)
    junk = {g for g in r["geom_interior"] + r["geom_unused"] if isinstance(g, bmesh.types.BMVert)}
    if junk:
        bmesh.ops.delete(bm, geom=list(junk), context="VERTS")
    return bm


def _hull_volume(points):
    bm = _hull_bm(points)
    v = bm.calc_volume(signed=False) if len(bm.faces) else 0.0
    bm.free()
    return v


def _bm_cut(bm, co, no, keep_positive):
    """The part of a closed bmesh on one side of a plane, closed again with a cap."""
    h = bm.copy()
    bmesh.ops.bisect_plane(h, geom=h.verts[:] + h.edges[:] + h.faces[:], dist=1e-7, plane_co=co, plane_no=no,
                           clear_inner=keep_positive, clear_outer=not keep_positive)
    edges = [e for e in h.edges if e.is_boundary]
    if edges:
        try:
            bmesh.ops.holes_fill(h, edges=edges, sides=0)
        except Exception:
            pass
    return h


def convex_pieces(src, max_pieces=8, max_depth=3, tol=1.3):
    """Approximate convex decomposition for collision: a piece whose convex hull is much larger than the piece itself is cut in two
    (the axis-aligned plane at 30/50/70% that shrinks the summed hulls most), up to max_pieces. Returns point sets, one per piece."""
    bm0 = bmesh.new(); bm0.from_mesh(src.data)
    total = max(bm0.calc_volume(signed=False), 1e-12)
    done, todo, junk = [], [(bm0, 0)], []
    while todo:
        bm, depth = todo.pop(0)
        pts = [v.co.copy() for v in bm.verts]
        vol = bm.calc_volume(signed=False)
        hv = _hull_volume(pts)
        if depth >= max_depth or len(done) + len(todo) + 2 > max_pieces or hv <= tol * max(vol, 1e-12) or vol < 0.04 * total:
            done.append(pts)
            junk.append(bm)
            continue
        P = np.array([p[:] for p in pts])
        mn, mx = P.min(0), P.max(0)
        best = None
        for axis in range(3):
            ext = mx[axis] - mn[axis]
            if ext < 1e-6:
                continue
            for t in (0.3, 0.5, 0.7):
                co = Vector(mn.tolist()); co[axis] = mn[axis] + t * ext
                no = Vector((0.0, 0.0, 0.0)); no[axis] = 1.0
                pos, neg = _bm_cut(bm, co, no, True), _bm_cut(bm, co, no, False)
                if len(pos.verts) < 4 or len(neg.verts) < 4:
                    pos.free(); neg.free()
                    continue
                s = _hull_volume([v.co for v in pos.verts]) + _hull_volume([v.co for v in neg.verts])
                if best is None or s < best[0]:
                    if best:
                        best[1].free(); best[2].free()
                    best = (s, pos, neg)
                else:
                    pos.free(); neg.free()
        junk.append(bm)
        if best and best[0] < 0.8 * hv:
            todo += [(best[1], depth + 1), (best[2], depth + 1)]
        else:
            if best:
                best[1].free(); best[2].free()
            done.append(pts)
    for bm in junk:
        try:
            bm.free()
        except Exception:
            pass
    return done, total


def hull_object(points, name, max_points=120):
    """Convex hull mesh of a point set with at most 2*max_points-4 triangles (Unity's convex MeshCollider allows 255)."""
    bm = _hull_bm(points)
    H = np.array([v.co[:] for v in bm.verts]); bm.free()
    if len(H) > max_points:   # farthest-point sampling keeps the hull's extremes
        sel = [int(np.argmax(((H - H.mean(0)) ** 2).sum(1)))]
        d = ((H - H[sel[0]]) ** 2).sum(1)
        for _ in range(max_points - 1):
            i = int(np.argmax(d)); sel.append(i)
            d = np.minimum(d, ((H - H[i]) ** 2).sum(1))
        H = H[sel]
    bm = _hull_bm([Vector(p) for p in H])
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    me = bpy.data.meshes.new(name)
    vol = bm.calc_volume(signed=False)
    bm.to_mesh(me); bm.free()
    o = _link(bpy.data.objects.new(name, me))
    return o, vol, len(me.polygons)


def _select(objs):
    bpy.ops.object.select_all(action="DESELECT")
    for o in objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = objs[0]


def _export_glb(path, objs, materials=True):
    _select(objs)
    bpy.ops.export_scene.gltf(filepath=path, export_format="GLB", use_selection=True, export_image_format="AUTO", export_texcoords=True,
                              export_normals=True, export_materials="EXPORT" if materials else "NONE")


def _export_fbx(path, objs, embed=True, unity=False):
    _select(objs)
    kw = dict(filepath=path, use_selection=True, object_types={"EMPTY", "MESH"}, mesh_smooth_type="FACE", use_mesh_modifiers=False,
              bake_anim=False, add_leaf_bones=False)
    kw.update(dict(path_mode="COPY", embed_textures=True) if embed else dict(path_mode="STRIP", embed_textures=False))
    if unity:   # metres, Y up, the axis conversion baked into the data so Unity shows no -90 degree root rotation
        kw.update(apply_scale_options="FBX_SCALE_UNITS", axis_forward="-Z", axis_up="Y", bake_space_transform=True)
    bpy.ops.export_scene.fbx(**kw)


def _gl(v):
    """Blender (Z up) -> glTF / three.js (Y up)."""
    return [round(float(v[0]), 5), round(float(v[2]), 5), round(float(-v[1]), 5)]


def write_part_edges(parts, path):
    """Quad edges of every part in the part's own frame (glTF axes), float32 [x1 y1 z1 x2 y2 z2 ...]; returns [offset, count] per part."""
    chunks, ranges, off = [], [], 0
    for o in parts:
        m = o.data
        co = np.empty(len(m.vertices) * 3, dtype=np.float32); m.vertices.foreach_get("co", co); co = co.reshape(-1, 3)
        gl = np.stack([co[:, 0], co[:, 2], -co[:, 1]], axis=1)
        ed = np.empty(len(m.edges) * 2, dtype=np.int64); m.edges.foreach_get("vertices", ed)
        chunks.append(gl[ed].astype(np.float32).ravel())
        ranges.append([off, len(m.edges)])
        off += len(m.edges)
    (np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)).tofile(path)
    return ranges


def write_uv_edges(parts, path):
    """UV layout of every part (each polygon edge once), float32 [u1 v1 u2 v2 ...]; returns [offset, count] per part."""
    chunks, ranges, off = [], [], 0
    for o in parts:
        m = o.data
        ls, lt, _a, _p, li = _poly_loops(m)
        uvs = _loop_uvs(m)
        start = np.repeat(ls, lt)
        nxt = start + ((li - start + 1) % np.repeat(lt, lt))
        p, q = uvs[li], uvs[nxt]
        swap = (p[:, 0] > q[:, 0]) | ((p[:, 0] == q[:, 0]) & (p[:, 1] > q[:, 1]))
        seg = np.where(swap[:, None], np.concatenate([q, p], 1), np.concatenate([p, q], 1))
        seg = np.unique(np.round(seg, 6), axis=0).astype(np.float32)
        chunks.append(seg.ravel())
        ranges.append([off, len(seg)])
        off += len(seg)
    (np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)).tofile(path)
    return ranges


def _base_image():
    return next((i for i in bpy.data.images if i.name.startswith("base_color") and i.users), None)


def part_stats(o, total_area, base_px=None):
    m = o.data
    ls, lt, area, pid, li = _poly_loops(m)
    mw = o.matrix_world
    pts = [mw @ Vector(c) for c in o.bound_box]
    mn = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    mx = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    sc = mw.to_scale()
    st = {"name": o.name, "display": o.get("ge_display") or o.name.replace("_", " "), "material": o.get("ge_label", ""),
          "index": int(o.get("ge_index", 0)), "faces": int(len(lt)), "quads": int((lt == 4).sum()), "triangles": int(np.maximum(lt - 2, 0).sum()),
          "vertices": len(m.vertices), "area_share": round(float(area.sum() * abs(sc.x * sc.y)) / max(total_area, 1e-12), 4),
          "pivot": _gl(mw.translation), "bbox_min": _gl(Vector((mn.x, mx.y, mn.z))), "bbox_max": _gl(Vector((mx.x, mn.y, mx.z)))}
    if base_px is not None and len(lt):
        res = base_px.shape[0]
        cu = _loop_uvs(m)[li]
        cen = np.zeros((len(lt), 2)); np.add.at(cen, pid, cu); cen /= lt[:, None]
        x = np.clip((cen[:, 0] * res).astype(np.int64), 0, res - 1); y = np.clip((cen[:, 1] * res).astype(np.int64), 0, res - 1)
        c = np.average(base_px[y, x, :3], axis=0, weights=np.maximum(area, 1e-12))
        st["colour"] = "#" + "".join(f"{int(round(max(0.0, min(1.0, float(v))) * 255)):02x}" for v in c)
    return st


def render_parts_sheet(parts, out_dir, res=640):
    """Front and back pictures with every part in its own flat colour, plus where each part's label goes (visible samples, found by
    ray casts from the camera), so the vision model can name the parts."""
    from bpy_extras.object_utils import world_to_camera_view
    sc = bpy.context.scene
    sc.render.engine = "BLENDER_WORKBENCH"
    sh = sc.display.shading
    sh.light = "FLAT"; sh.color_type = "OBJECT"; sh.show_object_outline = False; sh.show_cavity = False
    sc.render.film_transparent = True
    try:
        sc.view_settings.view_transform = "Standard"
    except TypeError:
        pass
    sc.render.image_settings.color_mode = "RGBA"
    sc.render.resolution_x = sc.render.resolution_y = int(res)
    saved = [tuple(o.color) for o in parts]
    for i, o in enumerate(parts):
        lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in PART_COLOURS[i % len(PART_COLOURS)][1]]
        o.color = (*lin, 1.0)
    mn, mx = bbox(parts)
    c = (mn + mx) / 2
    r = (mx - mn).length
    cam = _link(bpy.data.objects.new("sheet_cam", bpy.data.cameras.new("sheet_cam")))
    cam.data.lens = 60
    sc.camera = cam
    views = []
    dg = bpy.context.evaluated_depsgraph_get()
    for view, off in (("front", Vector((0.0, -r * 1.75, r * 0.12))), ("back", Vector((0.0, r * 1.75, r * 0.12)))):
        cam.location = c + off
        cam.rotation_euler = (c - cam.location).to_track_quat("-Z", "Y").to_euler()
        bpy.context.view_layer.update()
        f = f"parts_{view}.png"
        sc.render.filepath = os.path.join(out_dir, f)
        bpy.ops.render.render(write_still=True)
        dg = bpy.context.evaluated_depsgraph_get()
        labels = []
        for i, o in enumerate(parts):
            vs = o.data.vertices
            step = max(1, len(vs) // 160)
            xs, ys = [], []
            for v in list(vs)[::step]:
                w = o.matrix_world @ v.co
                d = w - cam.location
                dist = d.length
                hit, loc, _n, _i, obj, _m = sc.ray_cast(dg, cam.location, d.normalized(), distance=dist * 1.001)
                if hit and obj is not None and obj.name == o.name and (loc - w).length < r * 0.01:
                    p = world_to_camera_view(sc, cam, w)
                    xs.append(p.x * res); ys.append((1 - p.y) * res)
            if xs:
                labels.append({"part": i, "x": round(float(np.median(xs)), 1), "y": round(float(np.median(ys)), 1), "visible": len(xs)})
        views.append({"view": view, "file": f, "labels": labels})
    _remove([cam])
    for o, col in zip(parts, saved):
        o.color = col
    return {"views": views, "colours": [PART_COLOURS[i % len(PART_COLOURS)][0] for i in range(len(parts))]}


def save_blend(out_dir):
    """The editable scene (root + parts + material) next to the exports; textures stay as files in textures/."""
    try:   # the high poly's packed textures and helper materials are no longer used: keep them out of the file (23 MB -> ~2 MB)
        bpy.data.orphans_purge(do_local_ids=True, do_linked_ids=True, do_recursive=True)
    except Exception:
        pass
    for img in bpy.data.images:
        if img.users and img.filepath_raw:
            fn = os.path.basename(bpy.path.abspath(img.filepath_raw))
            if os.path.isfile(os.path.join(out_dir, "textures", fn)) or img.filepath_raw.startswith("//textures/"):
                img.filepath_raw = "//textures/" + fn
    try:   # opened in Blender: nothing selected, textured solid view (Workbench has no Material Preview), the model framed
        root, parts = scene_parts()
        for o in bpy.data.objects:
            o.select_set(False)
        if parts:
            mn, mx = bbox(parts)
            for scr in bpy.data.screens:
                for a in scr.areas:
                    if a.type == "VIEW_3D":
                        sp = a.spaces[0]
                        sp.shading.type = "SOLID"
                        sp.shading.color_type = "TEXTURE"
                        r3 = sp.region_3d
                        if r3:
                            r3.view_perspective = "PERSP"
                            r3.view_rotation = Euler((math.radians(68), 0, math.radians(-32))).to_quaternion()
                            r3.view_location = (mn + mx) / 2
                            r3.view_distance = max(mx - mn) * 1.9
    except Exception as e:  # noqa
        warnings.append(f"viewport setup for model.blend skipped: {e}")
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out_dir, "model.blend"), relative_remap=False, compress=True, copy=True)


def export_all(out_dir, name):
    """Every file of the game model from the scene's root + parts: GLB/FBX/OBJ (hierarchy), STL (one welded mesh), LOD1/LOD2,
    convex collision pieces, the Unity FBX (LOD0 parts + LODs + UCX colliders), edge and UV lists, previews, parts sheet, model.blend."""
    root, parts = scene_parts()
    if not root or not parts:
        raise RuntimeError("the scene has no model root with parts")
    for sub in ("lods", "collision"):
        os.makedirs(os.path.join(out_dir, sub), exist_ok=True)
    rep, exports = {}, {}
    _export_glb(os.path.join(out_dir, "model.glb"), [root] + parts)
    exports["glb"] = "model.glb"
    try:   # FBX and OBJ keep the quads (GLB can only hold triangles); game engines import FBX directly
        _export_fbx(os.path.join(out_dir, "model.fbx"), [root] + parts)
        exports["fbx"] = "model.fbx"
    except Exception as e:
        warnings.append(f"FBX export failed: {e}")
    try:
        _select(parts)
        bpy.ops.wm.obj_export(filepath=os.path.join(out_dir, "model.obj"), export_selected_objects=True, export_materials=True,
                              path_mode="RELATIVE", export_triangulated_mesh=False)
        exports["obj"] = "model.obj"
    except Exception as e:
        warnings.append(f"OBJ export failed: {e}")
    derived = []
    try:
        j = joined_copy(parts, f"{name}_welded"); derived.append(j)
        try:
            _select([j])
            bpy.ops.wm.stl_export(filepath=os.path.join(out_dir, "model.stl"), export_selected_objects=True, ascii_format=False)
            exports["stl"] = "model.stl"
        except Exception as e:
            warnings.append(f"STL export failed: {e}")
        lods = make_lods(j, name); derived += [o for o, _ in lods]
        rep["lods"] = [{"level": 0, "triangles": sum(_tri_count(p) for p in parts), "ratio": 1.0, "file": "model.glb"}]
        for o, info in lods:
            f = f"lods/model_LOD{info['level']}"
            _export_glb(os.path.join(out_dir, f + ".glb"), [o])
            _export_fbx(os.path.join(out_dir, f + ".fbx"), [o])
            rep["lods"].append({**info, "file": f + ".glb", "fbx": f + ".fbx"})
        pieces, vol = convex_pieces(lods[-1][0])
        hulls = []
        for i, pts in enumerate(pieces):
            o, hv, nt = hull_object(pts, f"UCX_{name}_{i:02d}")
            hulls.append((o, hv, nt)); derived.append(o)
        croot = _link(bpy.data.objects.new(f"{name}_Collision", None)); derived.append(croot)
        for o, _hv, _nt in hulls:
            o.parent = croot
        hobjs = [o for o, _hv, _nt in hulls]
        _export_glb(os.path.join(out_dir, "collision", "model_collision.glb"), hobjs, materials=False)
        _export_fbx(os.path.join(out_dir, "collision", "model_collision.fbx"), [croot] + hobjs, embed=False)
        hull_vol = sum(hv for _o, hv, _nt in hulls)
        rep["collision"] = {"pieces": len(hulls), "triangles": [nt for _o, _hv, nt in hulls], "file": "collision/model_collision.glb",
                            "fbx": "collision/model_collision.fbx", "hull_volume_ratio": round(hull_vol / max(vol, 1e-12), 3),
                            "note": "convex pieces (Unity MeshCollider convex / Unreal UCX_); each piece has at most 236 triangles"}
        # Unity: every level is a group node <name>_LOD<n> (LOD0 holds the parts, LOD1/LOD2 one mesh each). Unity's FBX importer reads
        # _LODn names on meshes only, so with all three as groups it no longer warns "inconsistent LOD naming"; God's Eye's import script
        # builds the LOD Group from the groups.
        lod_groups = []
        for o, info in lods:
            o.name = o.data.name = f"{name}_mesh_L{info['level']}"   # first, so the group gets the exact name; no "_LOD" in it, Unity matches that inside names
            g = _link(bpy.data.objects.new(f"{name}_LOD{info['level']}", None)); derived.append(g); lod_groups.append(g)
            o.parent = g
        root.name = f"{name}_LOD0"
        try:
            _export_fbx(os.path.join(out_dir, "model_unity.fbx"), [root] + parts + lod_groups + [o for o, _ in lods] + [croot] + hobjs, embed=False, unity=True)
            exports["unity_fbx"] = "model_unity.fbx"
        finally:
            root.name = name
    except Exception as e:
        warnings.append(f"LOD / collision / STL step failed: {type(e).__name__}: {e}")
    rep["exports"] = exports
    rep["part_edges"] = write_part_edges(parts, os.path.join(out_dir, "edges.bin"))
    rep["uv_edges"] = write_uv_edges(parts, os.path.join(out_dir, "uv_edges.bin"))
    rep["edges"] = sum(n for _o, n in rep["part_edges"])
    _remove(derived)
    base = _base_image()
    base_px = _small_pixels(base, 256) if base is not None and base.size[0] > 0 else None
    total_area = 0.0
    for p in parts:
        sc = p.matrix_world.to_scale()
        total_area += sum(f.area for f in p.data.polygons) * abs(sc.x * sc.y)
    rep["parts"] = [part_stats(p, total_area, base_px) for p in parts]
    for st, (pe, ue) in zip(rep["parts"], zip(rep["part_edges"], rep["uv_edges"])):
        st["edges"], st["uv_edges"] = pe, ue
    mn, mx = bbox(parts)
    rep["dimensions_m"] = [round(x, 4) for x in (mx - mn)]
    rep["root"] = name
    pts = []
    for p in parts:   # exact vertex bounds + the front-most vertex (Blender axes): the Unity check compares them with what Unity imports
        co = np.empty(len(p.data.vertices) * 3, dtype=np.float64); p.data.vertices.foreach_get("co", co); co = co.reshape(-1, 3)
        mw = np.array(p.matrix_world)
        pts.append(co @ mw[:3, :3].T + mw[:3, 3])
    pts = np.concatenate(pts)
    rep["bbox_blender"] = [[round(float(x), 5) for x in pts.min(0)], [round(float(x), 5) for x in pts.max(0)]]
    rep["front_vertex_blender"] = [round(float(x), 5) for x in pts[int(np.argmin(pts[:, 1]))]]
    for p in parts:   # previews show the colour map
        for sl in p.material_slots:
            if sl.material and sl.material.use_nodes:
                n = next((n for n in sl.material.node_tree.nodes if n.type == "TEX_IMAGE" and n.image and n.image.name.startswith("base_color")), None)
                if n:
                    sl.material.node_tree.nodes.active = n
    try:
        render_preview(parts, os.path.join(out_dir, "preview_wire.png"), 768, "wire")
        render_preview(parts, os.path.join(out_dir, "preview.png"), 768, "textured")
        render_preview(parts, os.path.join(out_dir, "preview_front.png"), 640, "textured", view="front")   # compared with the reference picture
        rep["previews"] = ["preview.png", "preview_wire.png", "preview_front.png"]
    except Exception as e:
        warnings.append(f"preview render failed: {e}")
    if len(parts) > 1:
        try:
            rep["parts_sheet"] = render_parts_sheet(parts, out_dir)
        except Exception as e:
            warnings.append(f"parts sheet failed: {e}")
    save_blend(out_dir)
    exports["blend"] = "model.blend"
    lt_all = [len(p.data.vertices) for p in parts]
    rep["after"] = {"vertices": int(sum(lt_all)), "faces": int(sum(len(p.data.polygons) for p in parts)), "triangles": int(sum(_tri_count(p) for p in parts))}
    glb = os.path.join(out_dir, "model.glb")
    rep["glb"], rep["glb_bytes"] = glb, os.path.getsize(glb)
    return rep


def _touching_groups(objs):
    """Groups of the given parts that touch each other (share a vertex position), in the given order."""
    mn, mx = bbox(objs)
    q = max((mx - mn).length, 1e-6) * 1e-5
    keys = []
    for o in objs:
        co = np.empty(len(o.data.vertices) * 3, dtype=np.float64); o.data.vertices.foreach_get("co", co); co = co.reshape(-1, 3)
        mw = np.array(o.matrix_world)
        keys.append({tuple(r) for r in np.round((co @ mw[:3, :3].T + mw[:3, 3]) / q).astype(np.int64).tolist()})
    parent = list(range(len(objs)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i in range(len(objs)):
        for j in range(i + 1, len(objs)):
            if find(i) != find(j) and not keys[i].isdisjoint(keys[j]):
                parent[find(j)] = find(i)
    groups = {}
    for i, o in enumerate(objs):
        groups.setdefault(find(i), []).append(o)
    return list(groups.values())


def run_selftest_colour(out_dir):
    """Regression test of colour fidelity without any AI model (21 Nov 2026): a known base colour baked from a source plane onto a target
    plane must come out exactly at metallic 1 and at metallic 0 (the old DIFFUSE/COLOR bake gave black and 96%), and the colour preview
    must render with EEVEE and put every material input and the world back."""
    os.makedirs(out_dir, exist_ok=True)
    col = (0.8, 0.6, 0.5)
    res = {}
    for metal in (1.0, 0.0):
        reset()
        _gpu_bake_device()
        sc = bpy.context.scene
        sc.cycles.samples = 4
        bpy.ops.mesh.primitive_plane_add(size=2, location=(0, 0, 0)); src = bpy.context.active_object
        bpy.ops.mesh.primitive_plane_add(size=2, location=(0, 0, 0.001)); dst = bpy.context.active_object
        ms = bpy.data.materials.new("src"); ms.use_nodes = True
        b = next(n for n in ms.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
        b.inputs["Base Color"].default_value = (*col, 1.0); b.inputs["Metallic"].default_value = metal; b.inputs["Roughness"].default_value = 0.5
        src.data.materials.append(ms)
        md = bpy.data.materials.new("dst"); md.use_nodes = True; dst.data.materials.append(md)
        img = bpy.data.images.new("bc", 32, 32, alpha=False, float_buffer=True)
        t = md.node_tree.nodes.new("ShaderNodeTexImage"); t.image = img; md.node_tree.nodes.active = t
        _select_only([src, dst], dst)
        out_before = next(n for n in ms.node_tree.nodes if n.type == "OUTPUT_MATERIAL").inputs["Surface"].links[0].from_node.type
        bake_base_colour(src, 0.01, 2)
        out_after = next(n for n in ms.node_tree.nodes if n.type == "OUTPUT_MATERIAL").inputs["Surface"].links[0].from_node.type
        px = np.empty(32 * 32 * 4, dtype=np.float32); img.pixels.foreach_get(px)
        res[f"metallic_{metal:g}"] = {"baked": [round(float(x), 4) for x in px.reshape(-1, 4)[:, :3].mean(axis=0)],
                                      "material_restored": out_before == out_after == "BSDF_PRINCIPLED",
                                      "emission_nodes_left": sum(1 for n in ms.node_tree.nodes if n.type == "EMISSION")}
    # metal check: dark teal "metal" (a black hair texel) becomes black plastic; a bright silver metal texel is left as it is
    reset()
    out_mc = {}   # metal_plausibility works on square tex_size x tex_size images: one 1x1 image per case
    for label, texel, ref_l in (("black_hair", (0.05, 0.20, 0.18), 0.08), ("silver", (0.93, 0.93, 0.93), 0.66)):
        bi = bpy.data.images.new("bc_" + label, 1, 1, alpha=False); bi.pixels.foreach_set(np.array([*texel, 1.0], dtype=np.float32))
        mi = bpy.data.images.new("met_" + label, 1, 1, alpha=False); mi.colorspace_settings.name = "Non-Color"
        mi.pixels.foreach_set(np.array([1.0, 1.0, 1.0, 1.0], dtype=np.float32))
        mc = metal_plausibility(bi, {"metallic": {"image": mi}}, 1, ref_l)
        bp = np.empty(4, dtype=np.float32); bi.pixels.foreach_get(bp)
        mp = np.empty(4, dtype=np.float32); mi.pixels.foreach_get(mp)
        out_mc[label] = {"base_after": [round(float(x), 4) for x in bp[:3]], "metallic_after": round(float(mp[0]), 3), "report": mc}
    res["metal_check"] = out_mc
    # preview: EEVEE colour render restores the specular level, the world and the engine
    reset()
    bpy.ops.mesh.primitive_uv_sphere_add(radius=0.5); o = bpy.context.active_object
    m = bpy.data.materials.new("m"); m.use_nodes = True; o.data.materials.append(m)
    b = next(n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    b.inputs["Base Color"].default_value = (*col, 1.0)
    b.inputs["Specular IOR Level"].default_value = 0.5
    sc = bpy.context.scene
    world_before, engine_before = sc.world, sc.render.engine
    png = os.path.join(out_dir, "preview.png")
    render_preview([o], png, 128, "textured")
    # render_preview has always left the scene on Workbench; the EEVEE colour render must hand back exactly that, never EEVEE
    res["preview"] = {"written": os.path.isfile(png) and os.path.getsize(png) > 500, "engine_restored": sc.render.engine == "BLENDER_WORKBENCH",
                      "world_restored": sc.world == world_before, "specular_restored": abs(b.inputs["Specular IOR Level"].default_value - 0.5) < 1e-6,
                      "preview_worlds_left": sum(1 for w in bpy.data.worlds if w.name.startswith("preview_world"))}
    emit({"expected": list(col), **res})


def run_selftest_components(out_dir):
    """Regression test of the component split with a known answer: ONE mesh made of a 1 x 1 x 1 box with a 0.5 x 0.5 x 0.5 box on top, as
    one part; front and left view boxes say 'base' is the lower box and 'top' the upper one. The split must give exactly those two,
    with the upper box's surface share (its 5 outer faces = 1.25 of 6.75) and no face of one inside the other's bounds."""
    os.makedirs(out_dir, exist_ok=True)
    reset()
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, 0.5)); lo_ = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(size=0.5, location=(0, 0, 1.25)); up_ = bpy.context.active_object
    for o in (lo_, up_):
        _select_only([o], o); bpy.ops.object.mode_set(mode="EDIT"); bpy.ops.mesh.subdivide(number_cuts=4); bpy.ops.object.mode_set(mode="OBJECT")
    _select_only([lo_, up_], lo_); bpy.ops.object.join(); o = bpy.context.view_layer.objects.active
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    mat = bpy.data.materials.new("game_material"); mat.use_nodes = True; o.data.materials.append(mat)
    build_hierarchy("selftest", [o], [{"label": 0, "label_name": "body"}], ["body"])
    # pictures 1000 x 1000; the object (1.0 wide, 1.5 tall) drawn 400 px per unit: x 300..700, y 200..800
    view = {"size": [1000, 1000], "obj": [300, 200, 700, 800],
            "boxes": {"base": [300, 400, 700, 800], "top": [400, 200, 600, 400]}}
    rep_ = regroup_components({"names": ["base", "top"], "views": {"front": view, "left": view}, "model_name": "selftest"})
    root, parts = scene_parts()
    res = {"components": rep_["components"], "missing": rep_["missing"], "parts": []}
    for pc in parts:
        mw = pc.matrix_world
        zs = [(mw @ v.co).z for v in pc.data.vertices]
        res["parts"].append({"name": pc.name, "faces": len(pc.data.polygons), "z_min": round(min(zs), 4), "z_max": round(max(zs), 4)})
    emit(res)


def run_selftest(out_dir):
    """Regression test of parts + every export without any AI model: a 20x20 grid whose label map says 'left half = material 0,
    right half = material 1', plus a tiny separate speck (0.2% of the area) that must join a part instead of becoming one."""
    reset()
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=20, y_subdivisions=20, size=1.0)
    g = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(size=0.02, location=(0.7, 0.0, 0.0))
    speck = bpy.context.active_object
    bpy.ops.object.mode_set(mode="EDIT"); bpy.ops.mesh.select_all(action="SELECT"); bpy.ops.uv.smart_project(); bpy.ops.object.mode_set(mode="OBJECT")
    _select_only([g, speck], g)
    bpy.ops.object.join()
    o = bpy.context.view_layer.objects.active
    mat = bpy.data.materials.new("game_material"); mat.use_nodes = True
    o.data.materials.append(mat)
    res = 64
    labels = np.zeros((res, res), dtype=np.int64); labels[:, res // 2:] = 1
    comp, info = segment_parts(o, labels, res)
    for p, nm in zip(info, ("left", "right")):
        p["label_name"] = nm
    names = default_part_names(info, [{"name": "left half"}, {"name": "right half"}], "selftest")
    parts = split_parts(o, comp, len(info))
    build_hierarchy("selftest", parts, info, names)
    rep = export_all(out_dir, "selftest")
    root, ps = scene_parts()
    centred = all((p.matrix_world.translation - (p.matrix_world @ (sum((Vector(c) for c in p.bound_box), Vector()) / 8))).length < 1e-5 for p in ps)
    emit({"parts": len(info), "shares": [p["area_share"] for p in info], "names": [p.name for p in ps], "pivots_centred": centred,
          "exports": rep.get("exports"), "lods": [l["triangles"] for l in rep.get("lods", [])], "collision": rep.get("collision"),
          "part_edges": rep.get("part_edges"), "uv_edges": rep.get("uv_edges"), "warnings": warnings,
          "files": sorted(os.path.relpath(os.path.join(dp, f), out_dir).replace("\\", "/") for dp, _d, fs in os.walk(out_dir) for f in fs)})


def _component_votes(parts, spec):
    """Per part object: (face centres, votes[faces, components]) from 3D boxes of the components. spec: {"names": [...], "views": {view:
    {"size": [W, H], "obj": [x0, y0, x1, y1] (object box in picture pixels), "boxes": {name: [x0, y0, x1, y1] pixels}}}}.
    A 2D box only says where a component is across the picture, not how deep: a hub and the motor behind it, or blades inside a grille,
    overlap in the front view (21 Nov 2026: face-by-face 2D voting labelled the back of the motor as the hub and mixed the grille wires
    with the blades). So the views are combined into a 3D box per component, the way the views frame the model (side views by height,
    bottom centred): front / back give its width and height, left / right its depth. A face belongs to the smallest box that contains it
    (a hub before the motor housing that encloses it), and to the nearest box when none does."""
    names = list(spec["names"])
    K = len(names)
    per, allco = [], []
    for o in parts:
        me = o.data
        R = np.array(o.matrix_world.to_3x3()); T = np.array(o.matrix_world.translation)
        co = np.empty(len(me.vertices) * 3); me.vertices.foreach_get("co", co); co = co.reshape(-1, 3) @ R.T + T
        cen = np.empty(len(me.polygons) * 3); me.polygons.foreach_get("center", cen); cen = cen.reshape(-1, 3) @ R.T + T
        per.append(cen); allco.append(co)
    V = np.concatenate(allco)
    vmin, vmax = V.min(axis=0), V.max(axis=0)
    size = float((vmax - vmin).max())
    ranges = {n: {0: [], 1: [], 2: []} for n in names}      # per axis: (lo, hi) estimates from the views
    used = {}
    for view, vs in (spec.get("views") or {}).items():
        if view not in SIL_VIEWS or view in ("top", "bottom") or not vs.get("boxes"):
            continue
        d, up = (np.array(x, dtype=np.float64) for x in SIL_VIEWS[view])
        right = np.cross(-d, up); right /= np.linalg.norm(right)
        U, Wz = V @ right, V @ up
        x0, y0, x1, y1 = vs["obj"]
        sc = (y1 - y0) / max(np.ptp(Wz), 1e-9)
        uc, cx = (U.min() + U.max()) / 2, (x0 + x1) / 2
        ax = int(np.argmax(np.abs(right)))                 # which model axis this view's picture-x runs along (X for front/back, Y for sides)
        sign = float(np.sign(right[ax]))
        n_ok = 0
        for n, (bx0, by0, bx1, by1) in vs["boxes"].items():
            if n not in ranges:
                continue
            u0, u1 = uc + (bx0 - cx) / sc, uc + (bx1 - cx) / sc
            lo, hi = sorted((u0 * sign, u1 * sign))
            ranges[n][ax].append((lo, hi))
            ranges[n][2].append((Wz.min() + (y1 - by1) / sc, Wz.min() + (y1 - by0) / sc))
            n_ok += 1
        used[view] = n_ok
    boxes = np.zeros((K, 2, 3))
    known = np.zeros((K, 3), dtype=bool)
    for i, n in enumerate(names):
        for ax in range(3):
            r = ranges[n][ax]
            if r:
                boxes[i, 0, ax] = float(np.median([x[0] for x in r])); boxes[i, 1, ax] = float(np.median([x[1] for x in r])); known[i, ax] = True
            else:                                          # not seen along this axis: the whole object's extent (no information)
                boxes[i, 0, ax], boxes[i, 1, ax] = vmin[ax], vmax[ax]
    # left / right pairs: the views say WHERE the pair is better than WHICH side is which (21 Nov 2026: Demon gave a figure's left and right
    # arm, and both legs, the same horizontal range). The model faces -Y, so its own left is +X: merge each pair's boxes and split at the
    # model's centre plane.
    cx = float((vmin[0] + vmax[0]) / 2)
    idx = {n.lower(): i for i, n in enumerate(names)}
    pairs = []
    for i, n in enumerate(names):
        w = n.lower().split()
        if w and w[0] == "left" and " ".join(["right"] + w[1:]) in idx:
            j = idx[" ".join(["right"] + w[1:])]
            if known[i].any() or known[j].any():
                ulo = np.minimum(boxes[i, 0], boxes[j, 0]); uhi = np.maximum(boxes[i, 1], boxes[j, 1])
                boxes[i, 0], boxes[i, 1] = ulo.copy(), uhi.copy(); boxes[j, 0], boxes[j, 1] = ulo.copy(), uhi.copy()
                boxes[i, 0, 0], boxes[i, 1, 0] = max(cx, ulo[0]), max(cx, uhi[0])    # left: +X side
                boxes[j, 0, 0], boxes[j, 1, 0] = min(cx, ulo[0]), min(cx, uhi[0])    # right: -X side
                known[i] |= known[j]; known[j] = known[i].copy()
                pairs.append(" ".join(w[1:]))
    margin = 0.02 * size
    lo, hi = boxes[:, 0, :] - margin, boxes[:, 1, :] + margin
    # smaller boxes win, but by their linear size (cube root of the volume), not the volume: by volume an eye's box beat the head's by about
    # 270x, so the eye boxes took the skin around the eyes whatever its colour (21 Nov 2026); by size it is about 6x, and colour decides
    vol = np.cbrt(np.prod(np.maximum(boxes[:, 1, :] - boxes[:, 0, :], 1e-6), axis=1))
    found = known.any(axis=1)
    # colour: a colour region (each part object is one) votes more for components of its colour. Geometry alone cannot separate parts the
    # generator fused at the same depth (21 Nov 2026: the desk fan's front grille rings and blades); silver vs green can.
    def _rgb(h):
        try:
            h = str(h).lstrip("#"); return np.array([int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)])
        except (ValueError, TypeError):
            return None
    comp_col = [_rgb((spec.get("colours") or {}).get(n)) for n in names]
    reg_col = [_rgb((spec.get("region_colours") or {}).get(o.name)) for o in parts]

    def _face_colours(o):
        """Each face's own colour: the base-colour texture at the face's UV centre (colour regions can be mixed: generated textures blend
        blades seen through a grille). None when the part has no base-colour texture."""
        try:
            mat = next(sl.material for sl in o.material_slots if sl.material and sl.material.use_nodes)
            bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
            img, _h = upstream_image(bsdf.inputs["Base Color"])
            me = o.data
            if img is None or not me.uv_layers:
                return None
            w_, h_ = img.size
            px = np.empty(w_ * h_ * 4, dtype=np.float32); img.pixels.foreach_get(px); px = px.reshape(h_, w_, 4)[..., :3]
            uv = np.empty(len(me.loops) * 2, dtype=np.float32); me.uv_layers.active.data.foreach_get("uv", uv); uv = uv.reshape(-1, 2)
            ls_ = np.empty(len(me.polygons), dtype=np.int64); me.polygons.foreach_get("loop_start", ls_)
            lt_ = np.empty(len(me.polygons), dtype=np.int64); me.polygons.foreach_get("loop_total", lt_)
            pid_ = np.repeat(np.arange(len(ls_)), lt_)
            c = np.zeros((len(ls_), 2)); np.add.at(c, pid_, uv[np.concatenate([np.arange(a_, a_ + t_) for a_, t_ in zip(ls_, lt_)])]); c /= lt_[:, None]
            ii = np.clip((c[:, 1] % 1.0 * h_).astype(int), 0, h_ - 1); jj = np.clip((c[:, 0] % 1.0 * w_).astype(int), 0, w_ - 1)
            col = px[ii, jj]
            if img.colorspace_settings.name.lower().startswith("srgb") and not img.is_float:
                return col                                  # byte sRGB pixels are already display values, like the picture colours
            return np.where(col <= 0.0031308, col * 12.92, 1.055 * np.power(np.maximum(col, 0), 1 / 2.4) - 0.055)
        except (StopIteration, AttributeError, KeyError, ValueError):
            return None
    votes = []
    for k, cen in enumerate(per):
        inside = np.all((cen[:, None, :] >= lo[None]) & (cen[:, None, :] <= hi[None]), axis=2) & found[None]
        score = inside / vol[None]
        # outside every box: distance to each box, the nearest one gets it
        dist = np.linalg.norm(np.maximum(0, np.maximum(lo[None] - cen[:, None, :], cen[:, None, :] - hi[None])), axis=2)
        dist[:, ~found] = np.inf
        none = ~inside.any(axis=1)
        if none.any():
            near = dist[none].argmin(axis=1)
            score[np.nonzero(none)[0], near] = 1e-9
        fc = _face_colours(parts[k])
        if fc is None and reg_col[k] is not None:
            fc = np.repeat(reg_col[k][None], len(cen), axis=0)
        if fc is not None and any(c is not None for c in comp_col):
            cw = np.stack([0.05 + 0.95 * np.exp(-(np.linalg.norm(fc - c[None], axis=1) / 0.25) ** 2) if c is not None else np.ones(len(fc))
                           for c in comp_col], axis=1)
            score = score * cw
        votes.append(score)
    box_rep = {n: {"min": [round(float(x), 4) for x in boxes[i, 0]], "max": [round(float(x), 4) for x in boxes[i, 1]],
                   "axes_seen": "".join("xyz"[a] for a in range(3) if known[i, a]), "colour": (spec.get("colours") or {}).get(n)}
               for i, n in enumerate(names)}
    if pairs:
        box_rep["_pairs_split_at_centre"] = pairs
    return names, per, votes, box_rep, used


def regroup_components(spec):
    """Turn the model's parts (connected regions of one material) into the named components of the object, cut from this one mesh:
    every component keeps exactly the scale, orientation and attachment it has in the whole object (21 Nov 2026, replaces assembling
    separately generated part meshes). A colour region goes to one component as a whole when its faces vote clearly for it (>= 70%),
    so boundaries follow real material edges (a silver grille vs green blades); a region shared by several components (green plastic
    over base, neck and motor) is split face by face, then cleaned: borders smoothed, specks merged into their neighbour."""
    root, parts = scene_parts()
    names, per, votes, box_rep, used = _component_votes(parts, spec)
    K = len(names)
    labs, region_rep = [], []
    for k, o in enumerate(parts):
        vt = votes[k]
        pick = np.where(vt.max(axis=1) > 0, vt.argmax(axis=1), -1)
        cnt = np.bincount(pick[pick >= 0], minlength=K).astype(float)
        if cnt.sum() > 0 and cnt.max() >= 0.70 * cnt.sum():
            lab = np.full(len(vt), int(cnt.argmax()))
            region_rep.append({"part": o.name, "component": names[int(cnt.argmax())], "share": round(float(cnt.max() / cnt.sum()), 3), "whole": True})
        else:
            lab = pick
            region_rep.append({"part": o.name, "split": True, "faces": {names[i]: round(float(t / max(cnt.sum(), 1e-9)), 3) for i, t in enumerate(cnt) if t > 0}})
        labs.append(lab)
        at = o.data.attributes.get("ge_comp") or o.data.attributes.new("ge_comp", "INT", "FACE")
        at.data.foreach_set("value", lab.astype(np.int32))
    # one mesh, then clean labels on it
    keep_root_mw = root.matrix_world.copy()
    for o in parts:
        mw = o.matrix_world.copy(); o.parent = None; o.matrix_world = mw
    _select_only(parts, parts[0])
    bpy.ops.object.join()
    o = bpy.context.view_layer.objects.active
    _select_only([o], o)
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    bpy.data.objects.remove(root, do_unlink=True)
    # one continuous surface again: the colour regions were cut apart, so their seams are duplicate open edges, not holes. Welded, the only
    # boundaries after the split are the real cuts between components (22 Nov 2026: capping the duplicate seams built walls inside a part,
    # 1,941 non-manifold edges on the figure). UVs live on face corners, so UV seams survive the weld.
    bm = bmesh.new(); bm.from_mesh(o.data)
    vco = np.array([v.co[:] for v in bm.verts]) if bm.verts else np.zeros((1, 3))
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=float(np.ptp(vco, axis=0).max()) * 1e-6)
    bm.to_mesh(o.data); bm.free(); o.data.update()
    m = o.data
    n = len(m.polygons)
    lab = np.empty(n, dtype=np.int32); m.attributes["ge_comp"].data.foreach_get("value", lab); lab = lab.astype(np.int64)
    ls, lt, area, pid, li = _poly_loops(m)
    a, b = _face_pairs(m, pid, li)
    for _ in range(200):       # faces no view saw (inner surfaces): take the label their neighbours have
        miss = lab < 0
        if not miss.any():
            break
        cnt = np.zeros((n, K)); ok = lab >= 0
        np.add.at(cnt, (a[ok[b]], lab[b[ok[b]]]), 1); np.add.at(cnt, (b[ok[a]], lab[a[ok[a]]]), 1)
        has = cnt.sum(1) > 0
        upd = miss & has
        if not upd.any():
            break
        lab[upd] = cnt[upd].argmax(1)
    lab[lab < 0] = int(np.bincount(lab[lab >= 0], minlength=K).argmax()) if (lab >= 0).any() else 0
    for _ in range(3):         # stair-stepped borders: a face surrounded by another component takes it
        cnt = np.zeros((n, K)); np.add.at(cnt, (a, lab[b]), 1); np.add.at(cnt, (b, lab[a]), 1)
        best = cnt.argmax(1); deg = np.maximum(cnt.sum(1), 1)
        lab = np.where((cnt[np.arange(n), best] >= 0.75 * deg) & (best != lab), best, lab)
    total = max(float(area.sum()), 1e-12)
    for _ in range(30):        # specks: an island under 0.3% of the surface joins the component it borders most
        comp, kk = _components(n, a, b, lab)
        carea = np.bincount(comp, weights=area, minlength=kk)
        clab = np.zeros(kk, dtype=np.int64); clab[comp] = lab
        lab_area = np.bincount(lab, weights=area, minlength=K)
        small = [c for c in range(kk) if carea[c] < 0.003 * total and carea[c] < 0.5 * lab_area[clab[c]]]
        if not small:
            break
        changed = False
        for c in small:
            fa = comp[a] == c; fb = comp[b] == c
            nb = np.concatenate([lab[b[fa & (comp[b] != c)]], lab[a[fb & (comp[a] != c)]]])
            nb = nb[nb != clab[c]]
            if len(nb):
                lab[comp == c] = int(np.bincount(nb, minlength=K).argmax()); changed = True
        if not changed:
            break
    present = [i for i in range(K) if (lab == i).any()]
    remap = {old: new for new, old in enumerate(present)}
    comp_ix = np.array([remap[x] for x in lab], dtype=np.int64)
    shares = np.bincount(comp_ix, weights=area, minlength=len(present)) / total
    pieces = split_parts(o, comp_ix, len(present))
    caps = _cap_cuts(pieces)
    caps_by_index = [caps.get(pc.name) for pc in pieces]
    info = [{"label": i, "label_name": names[present[i]], "area_share": round(float(shares[i]), 4)} for i in range(len(present))]
    taken, out_names = set(), []
    for i in range(len(present)):
        base = slug(names[present[i]]) or f"component_{i}"
        nm, j = base, 2
        while nm in taken:
            nm = f"{base}_{j}"; j += 1
        taken.add(nm); out_names.append(nm)
    for i, pc in enumerate(pieces):          # free the names first: an earlier split's objects can still hold them (front_grille.001)
        pc.name = f"__component_{i}"; pc.data.name = f"__component_{i}"
    for nm in out_names:
        for coll in (bpy.data.objects, bpy.data.meshes):
            other = coll.get(nm)
            if other is not None and other not in pieces and getattr(other, "data", None) not in [x.data for x in pieces]:
                other.name = nm + "_previous"
    new_root = build_hierarchy(spec.get("model_name") or "model", pieces, info, out_names)
    new_root.matrix_world = keep_root_mw
    for pc, i in zip(pieces, present):
        pc["ge_display"] = names[i][:60]
    missing = [nm for i, nm in enumerate(names) if i not in present]
    return {"components": [{"name": out_names[i], "display": names[present[i]], "area_share": info[i]["area_share"],
                            "caps": caps_by_index[i]} for i in range(len(present))],
            "missing": missing, "regions": region_rep, "views_used": used, "boxes_3d": box_rep}


def _component_pbr(pieces, values, out_dir):
    """One material per component: write each component's metallic and roughness into its own UV area of the shared maps.
    values: {piece object name: (metallic, roughness)}. 22 Nov 2026: materials used to be assigned per texel by colour, and on a texture
    projected from photo-like views the highlights made 27% of a green painted base, 31% of the blades and 19% of the motor 'chrome' (they
    rendered as grey metal). Baked with EMIT from every component at once into one image (each fills only its own UV islands), then put
    into the green (roughness) and blue (metallic) channels of occlusion_roughness_metallic.png; occlusion (red) is kept. The separate
    metallic.png / roughness.png are rewritten to match. Returns {piece: (metallic, roughness)} as applied, or {} when nothing was done."""
    todo = [pc for pc in pieces if pc.name in values]
    if not todo:
        return {}
    mat = next((sl.material for sl in todo[0].material_slots if sl.material and sl.material.use_nodes), None)
    if mat is None:
        return {}
    orm_node = next((n for n in mat.node_tree.nodes if n.type == "TEX_IMAGE" and n.image and "roughness" in n.image.name.lower()
                     and "metallic" in n.image.name.lower()), None)
    if orm_node is None:
        return {}
    orm = orm_node.image
    W, H = orm.size
    tmp = bpy.data.images.new("component_pbr", W, H, alpha=True, float_buffer=True)
    tmp.colorspace_settings.name = "Non-Color"
    tmp.pixels.foreach_set(np.zeros(W * H * 4, dtype=np.float32))
    saved = {}
    temps = []
    for pc in todo:
        m_, r_ = values[pc.name]
        tm = bpy.data.materials.new(f"__pbr_{pc.name}"); tm.use_nodes = True
        nt = tm.node_tree
        for n in list(nt.nodes):
            if n.type != "OUTPUT_MATERIAL":
                nt.nodes.remove(n)
        outn = next(n for n in nt.nodes if n.type == "OUTPUT_MATERIAL")
        em = nt.nodes.new("ShaderNodeEmission"); em.inputs["Color"].default_value = (0.0, float(r_), float(m_), 1.0); em.inputs["Strength"].default_value = 1.0
        nt.links.new(em.outputs["Emission"], outn.inputs["Surface"])
        tn = nt.nodes.new("ShaderNodeTexImage"); tn.image = tmp; nt.nodes.active = tn
        saved[pc.name] = [sl.material for sl in pc.material_slots]
        for sl in pc.material_slots:
            sl.material = tm
        temps.append(tm)
    try:
        _gpu_bake_device()
        sc = bpy.context.scene
        sc.cycles.samples = 1
        _select(todo)
        bpy.context.view_layer.objects.active = todo[0]
        bpy.ops.object.bake(type="EMIT", use_selected_to_active=False, margin=4)
    finally:
        for pc in todo:
            for sl, m0 in zip(pc.material_slots, saved[pc.name]):
                sl.material = m0
        for tm in temps:
            bpy.data.materials.remove(tm)
    tp = np.empty(W * H * 4, dtype=np.float32); tmp.pixels.foreach_get(tp); tp = tp.reshape(H, W, 4)
    covered = tp[..., 3] > 0.5
    op = np.empty(W * H * 4, dtype=np.float32); orm.pixels.foreach_get(op); op = op.reshape(H, W, 4)
    op[covered, 1] = tp[covered, 1]
    op[covered, 2] = tp[covered, 2]
    orm.pixels.foreach_set(op.ravel())
    for img_name, ch in (("metallic", 2), ("roughness", 1)):
        f = os.path.join(out_dir, "textures", f"{img_name}.png") if out_dir else None
        im = bpy.data.images.get(img_name)
        if im is None and f and os.path.isfile(f):
            im = bpy.data.images.load(f)
        if im is None:
            continue
        if tuple(im.size) != (W, H):
            im.scale(W, H)
        ip = np.empty(W * H * 4, dtype=np.float32); im.pixels.foreach_get(ip); ip = ip.reshape(H, W, 4)
        for c in range(3):
            ip[covered, c] = tp[covered, ch]
        im.pixels.foreach_set(ip.ravel())
        if f:
            im.filepath_raw = f; im.file_format = "PNG"; im.save()
    if out_dir:
        orm.filepath_raw = os.path.join(out_dir, "textures", "occlusion_roughness_metallic.png"); orm.file_format = "PNG"; orm.save()
    bpy.data.images.remove(tmp)
    return {pc.name: values[pc.name] for pc in todo}


def _cap_cuts(pieces):
    """Close the cuts where that is safe: a component cut out of one surface is open where it touched its neighbours. Only SIMPLE boundary
    loops (every vertex on exactly two boundary edges) get a cap; filling branching loops created non-manifold edges (22 Nov 2026: 1,406
    on a figure's hair), which is worse for a game engine than an open seam inside a joint. Caps are internal faces in the joint.
    Returns {piece name: {"loops", "capped", "open_edges_before", "open_edges_after"}}."""
    out = {}
    for pc in pieces:
        bm = bmesh.new(); bm.from_mesh(pc.data)
        bnd = [e for e in bm.edges if e.is_boundary]
        n_open0 = len(bnd)
        deg = {}
        for e in bnd:
            for v in e.verts:
                deg[v] = deg.get(v, 0) + 1
        pinch = [v for v, k in deg.items() if k > 2]
        if pinch:   # a cut loop that touches itself at a vertex: split it there so each loop is simple and can be capped
            try:
                bmesh.ops.split_edges(bm, edges=[e for e in bnd if any(v in pinch for v in e.verts)], verts=pinch, use_verts=True)
            except Exception:  # noqa
                pass
            bnd = [e for e in bm.edges if e.is_boundary]
            deg = {}
            for e in bnd:
                for v in e.verts:
                    deg[v] = deg.get(v, 0) + 1
        seen, loops = set(), []
        for e in bnd:
            if e in seen:
                continue
            loop, stack = [], [e]
            while stack:
                x = stack.pop()
                if x in seen:
                    continue
                seen.add(x); loop.append(x)
                for v in x.verts:
                    for y in v.link_edges:
                        if y.is_boundary and y not in seen:
                            stack.append(y)
            loops.append(loop)
        capped = 0
        cap_faces = []
        for loop in loops:
            vs = {v for e in loop for v in e.verts}
            if len(loop) < 3 or any(deg.get(v, 0) != 2 for v in vs):
                continue
            try:
                # the UV the cap will use: a corner of an original face on this loop (inside the component's own island)
                anchor = None
                uvl = bm.loops.layers.uv.active
                if uvl is not None:
                    for e in loop:
                        for lp_ in e.link_loops:
                            anchor = lp_[uvl].uv.copy(); break
                        if anchor is not None:
                            break
                made = bmesh.ops.holes_fill(bm, edges=loop, sides=0)["faces"]
                if made:
                    tri = bmesh.ops.triangulate(bm, faces=made, quad_method="BEAUTY", ngon_method="BEAUTY")
                    new = list(tri.get("faces") or made)
                    # 22 Nov 2026: caps got their UVs from the cut boundary and stretched across many islands in texture space; the
                    # per-component material bake then painted those giant triangles over other components' texels. Zero UV area instead.
                    if uvl is not None and anchor is not None:
                        for f in new:
                            if f.is_valid:
                                for l_ in f.loops:
                                    l_[uvl].uv = anchor
                    cap_faces += new
                    capped += 1
            except Exception:  # noqa: that loop stays open
                pass
        if cap_faces:
            # orient ONLY the new caps; recalculating the whole component flipped parts of open, irregular components and their normal
            # map then read inside out (22 Nov 2026: a green painted fan base rendered silver-grey)
            bmesh.ops.recalc_face_normals(bm, faces=[f for f in cap_faces if f.is_valid])
        res = {"loops": len(loops), "capped": capped, "pinch_vertices_split": len(pinch), "open_edges_before": n_open0,
               "open_edges_after": sum(1 for e in bm.edges if e.is_boundary)}
        bm.to_mesh(pc.data); bm.free(); pc.data.update()
        out[pc.name] = res
    return out


def run_edit(blend, out_dir, edits_path, name):
    """Apply edits from the 3D page to the saved scene (model.blend) and export everything again into out_dir.
    edits: {"rename": {part: "new name"}, "transforms": {part: {"position": [x,y,z], "quaternion": [x,y,z,w], "scale": [x,y,z]}},
            "pivots": {part: [x,y,z]}, "height_m": float, "root_pivot": "bottom" | "center"}   (vectors in glTF axes, model frame)."""
    import time
    t0 = time.time()
    bpy.ops.wm.open_mainfile(filepath=blend)
    edits = json.load(open(edits_path, encoding="utf-8"))
    root, parts = scene_parts()
    if not root:
        raise RuntimeError("model.blend has no model root (rebuild the model first)")
    if not parts:
        raise RuntimeError(f"the model root '{root.name}' has no mesh parts under it (in Blender, parent the parts to it)")
    left_out = [o.name for o in bpy.data.objects if o.type == "MESH" and o.parent is not root]
    if left_out:   # e.g. a mesh added in Blender but not parented to the root
        warnings.append(f"left out {len(left_out)} mesh(es) that are not under the model root: {', '.join(left_out[:5])}")
    done = []
    comp_rep = None
    if edits.get("components"):
        comp_rep = regroup_components({**edits["components"], "model_name": root.name})
        root, parts = scene_parts()
        cm = edits["components"].get("materials") or {}
        if cm:   # one material per component (metallic / roughness from the reference material that matches its colour)
            vals = {}
            for c in comp_rep["components"]:
                v = cm.get(c["display"])
                if v:
                    vals[c["name"]] = (float(v["metallic"]), float(v["roughness"]))
            try:
                applied = _component_pbr(parts, vals, out_dir)
                comp_rep["materials"] = {k: {"metallic": a, "roughness": b, "material": (cm.get(next((c["display"] for c in comp_rep["components"] if c["name"] == k), "")) or {}).get("material")}
                                         for k, (a, b) in applied.items()}
                done.append("one material per component: " + ", ".join(f"{k} {v['material']}" for k, v in comp_rep["materials"].items()))
            except Exception as e:  # noqa: the split itself stands
                warnings.append(f"component materials not applied: {e}")
        done.append("split into components: " + ", ".join(c["display"] for c in comp_rep["components"])
                    + (f" (not found in the views: {', '.join(comp_rep['missing'])})" if comp_rep["missing"] else ""))
    byname = {p.name: p for p in parts}
    for nm, t in (edits.get("transforms") or {}).items():
        o = byname.get(nm)
        if not o:
            continue
        if t.get("position") is not None:
            x, y, z = t["position"]; o.location = (x, -z, y)
        if t.get("quaternion") is not None:
            qx, qy, qz, qw = t["quaternion"]; o.rotation_mode = "QUATERNION"; o.rotation_quaternion = (qw, qx, -qz, qy)
        if t.get("scale") is not None:
            sx, sy, sz = t["scale"]; o.scale = (sx, sz, sy)
        done.append(f"moved {nm}")
    bpy.context.view_layer.update()
    for nm, pv in (edits.get("pivots") or {}).items():
        o = byname.get(nm)
        if not o or pv is None:
            continue
        bpy.context.scene.cursor.location = root.matrix_world @ Vector((pv[0], -pv[2], pv[1]))
        _select_only([o], o)
        bpy.ops.object.origin_set(type="ORIGIN_CURSOR")
        done.append(f"set the pivot of {nm}")
    # parts the vision model named the same are one component the colours split (a liquid's darker rim, a two-tone cork): merge the
    # ones that touch. Four separate legs that share a name stay four parts, because they do not touch.
    for group in (edits.get("merge_touching") or []):
        objs = [byname[n] for n in group if n in byname]
        for comp in _touching_groups(objs) if len(objs) > 1 else []:
            if len(comp) < 2:
                continue
            gone = [o.name for o in comp[1:]]
            keep = comp[0]
            _select_only(comp, keep)
            bpy.ops.object.join()
            _select_only([keep], keep)
            bpy.ops.object.origin_set(type="ORIGIN_GEOMETRY", center="BOUNDS")
            done.append(f"merged {', '.join(gone)} into {keep.name}")
    root, parts = scene_parts()
    def _area(o):
        sc = o.matrix_world.to_scale()
        return sum(f.area for f in o.data.polygons) * abs(sc.x * sc.y)
    for i, o in enumerate(sorted(parts, key=_area, reverse=True)):
        o["ge_index"] = i
    root, parts = scene_parts()
    byname = {p.name: p for p in parts}
    for nm, lab in (edits.get("materials") or {}).items():
        if nm in byname and str(lab).strip():
            byname[nm]["ge_label"] = str(lab).strip()[:60]
    taken = {p.name for p in parts} | {name}
    for old, new in (edits.get("rename") or {}).items():
        o = byname.get(old)
        if not o or not str(new).strip():
            continue
        s = slug(new)
        taken.discard(old)
        base, k = s, 2
        while s in taken or s == name:
            s = f"{base}_{k}"; k += 1
        taken.add(s)
        o.name = s; o.data.name = s
        o["ge_display"] = str(new).strip()[:60]
        done.append(f"renamed {old} to {s}")
    bpy.context.view_layer.update()
    h = edits.get("height_m")
    if h:
        mn, mx = bbox(parts)
        cur = mx.z - mn.z
        if cur > 1e-9 and float(h) > 0:
            s = float(h) / cur
            for o in parts:
                o.location = o.location * s
                o.scale = o.scale * s
                _select_only([o], o)
                bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
            done.append(f"scaled the model to {float(h):.3f} m tall (x{s:.3f})")
    bpy.context.view_layer.update()
    if edits.get("root_pivot") or h:   # moving one part (opening a lid) must not shift the rest, so re-anchor only on request
        mn, mx = bbox(parts)
        pivot = edits.get("root_pivot") or root.get("ge_root_pivot") or "bottom"
        off = Vector(((mn.x + mx.x) / 2, (mn.y + mx.y) / 2, mn.z if pivot == "bottom" else (mn.z + mx.z) / 2))
        if off.length > 1e-7:
            for o in parts:
                o.location = o.location - off
            done.append(f"moved the model origin to its {'bottom centre' if pivot == 'bottom' else 'centre'}")
        root["ge_root_pivot"] = pivot
    bpy.context.view_layer.update()
    rep = export_all(out_dir, name)
    if comp_rep:
        rep["components"] = comp_rep
    rep.update({"mode": "edit", "edits_applied": done, "seconds": round(time.time() - t0, 1), "actions": done, "warnings": warnings, "blender": bpy.app.version_string})
    emit(rep)


def run_retopo(src, out_dir, target_faces, tex_size, smooth_iters, smooth_kpb, bake_normal, ref_path=None, ref_mode="auto", materials_path=None,
               model_name="model", parts_mode="auto", geometry_only=False, topology="quad"):
    """Rebuild the mesh as clean quads with a polygon budget, then bake the original colours and surface detail onto it.
    geometry_only (the pipeline's Retopo stage, mesh-first): stop after the new geometry is checked and write retopo.glb, with no UVs, no
    bake and no exports. topology = triangle: collapse decimation of the source to target_faces triangles instead of QuadriFlow (the most
    shape detail per polygon, Tripo's advice for static props)."""
    import time
    t0 = time.time()
    materials = None
    if materials_path and os.path.isfile(materials_path):
        try:
            materials = [r for r in json.load(open(materials_path, encoding="utf-8")) if isinstance(r, dict) and r.get("color")][:6] or None
        except (OSError, ValueError):
            warnings.append("could not read the material list; using the generator's channels")
    os.makedirs(os.path.join(out_dir, "textures"), exist_ok=True)
    reset()
    import_glb(src)
    objs = meshes()
    if not objs:
        raise RuntimeError("GLB contains no mesh objects")
    hp, geometry = clean_geometry(objs)   # same gate as the high-poly export: no fragments or ground slab get baked into the game mesh
    hp.name = "highpoly"
    mn, mx = bbox([hp])
    shift = Vector((-(mn.x + mx.x) / 2, -(mn.y + mx.y) / 2, -mn.z))
    hp.location += shift
    _select_only([hp], hp)
    bpy.ops.object.transform_apply(location=True, rotation=False, scale=False)
    mn, mx = bbox([hp])
    dims = mx - mn
    size = max(dims.x, dims.y, dims.z)
    v0, f0, t0_ = mesh_stats([hp])
    report = {"mode": "retopo", "source": src, "before": {"vertices": v0, "faces": f0, "triangles": t0_}, "dimensions_m": [round(dims.x, 4), round(dims.y, 4), round(dims.z, 4)],
              "geometry": geometry}

    # 1. remove the "scaly" voxel noise from the source surface (it would otherwise be baked into the normal map)
    if smooth_iters > 0:
        sm = smooth_surface([hp], smooth_iters, smooth_kpb)
        actions.append(f"smoothed the source surface ({smooth_iters} Taubin iterations) so the voxel 'scales' are not baked in")
        report["smoothing"] = sm

    # 2. low poly copy: reduce, make watertight, then quad remesh to the budget
    lp = hp.copy(); lp.data = hp.data.copy(); lp.name = "game_mesh"
    bpy.context.collection.objects.link(lp)
    lp.data.materials.clear()
    walls = shell_walls(hp, size)
    report["walls"] = walls
    thin_shell = walls["thin_shell"]
    fit_target = hp
    if thin_shell:
        # a hollow skin (walls thinner than the voxel copy's resolution around a cavity). 22 Nov 2026, Batch 4: reducing it directly (the
        # Batch 1 route) left its two 0.8 mm walls crossing each other (11.6 % of faces). It is now thickened outward along its normals
        # by 1.5 voxels into a closed thick-walled shell (the pipeline's thicken_skin repair, measured: no pits, 0.02 % crossings, surface
        # 8.3 mm out on a 1.2 m rock) and then takes the normal voxel / QuadriFlow route, fitted to the thickened shell.
        vox_ = size / 220.0
        t_ = 1.5 * vox_
        bm_t = bmesh.new(); bm_t.from_mesh(lp.data)
        bmesh.ops.remove_doubles(bm_t, verts=bm_t.verts, dist=max(size * 1e-7, 1e-8))
        bm_t.normal_update()
        for v_ in bm_t.verts:
            v_.co += v_.normal * t_
        bm_t.to_mesh(lp.data); bm_t.free(); lp.data.update()
        fit_target = lp.copy(); fit_target.data = lp.data.copy(); fit_target.name = "thickened_skin"
        bpy.context.collection.objects.link(fit_target)
        fit_target.hide_render = True
        warnings.append(f"the generated mesh is a hollow skin (walls {walls['wall_mm_p10_p50_p90'][1]} mm thick, {walls['thin_share']:.0%} of "
                        f"sampled walls under 1% of the model's size around a closed cavity): it was thickened outward by {t_ * 1000:.1f} mm into a "
                        "closed shell before the rebuild, so the outer surface is that much larger. Generating from a picture of one object "
                        "(one view) usually gives a solid model")
        actions.append(f"thickened the hollow skin by {t_ * 1000:.1f} mm into a closed shell, then rebuilt it as usual")
    if topology == "triangle":
        # weld the generator's UV-seam splits first: decimated unwelded, every seam opened and the closing step then voxel-rebuilt
        # the mesh (23 Nov 2026: 18,683 faces, 5,317 of them quads, for a 12,000-triangle request)
        bm_w = bmesh.new(); bm_w.from_mesh(lp.data)
        bmesh.ops.remove_doubles(bm_w, verts=bm_w.verts, dist=max(size * 1e-7, 1e-8))
        bm_w.to_mesh(lp.data); bm_w.free(); lp.data.update()
        n0 = len(lp.data.polygons)
        if n0 > target_faces:
            d = lp.modifiers.new("budget", "DECIMATE"); d.ratio = max(0.0005, target_faces / n0)
            _apply_mod(lp, d)
        quad_ok, attempts = False, []
        actions.append(f"reduced to {len(lp.data.polygons):,} triangles (triangle topology: collapse decimation keeps the most detail per polygon)")
    else:
        if t0_ > 250_000:
            d = lp.modifiers.new("reduce", "DECIMATE"); d.ratio = 250_000 / t0_
            _apply_mod(lp, d)
        # the watertight base: a voxel remesh. A sheet thinner than the voxel (a cape) tears into see-through holes, so the base is measured
        # against the source and remeshed finer when it opened holes (regression Test B, 23 Nov 2026: 8.9 mm voxels tore a ranger's cape)
        src_me = lp.data.copy()
        # (tried 23 Nov 2026 and removed: a Solidify of the whole surface to thicken open sheets turned a mesh with 34,118 non-manifold
        # edges into spikes; open sheets are better closed by the Repair stage first)
        for div in (220.0, 440.0, 660.0):
            if div > 220.0:
                old_me = lp.data
                lp.data = src_me.copy()
                bpy.data.meshes.remove(old_me)
            lp.data.remesh_voxel_size = size / div
            lp.data.remesh_voxel_adaptivity = 0.0
            _select_only([lp], lp)
            bpy.ops.object.voxel_remesh()
            okb = outline_kept(src_me, lp.data)
            holes_b = max(okb[k + "_holes"] for k in ("front", "side", "top"))
            actions.append(f"made a watertight base with a {size / div * 1000:.1f} mm voxel remesh (see-through holes {holes_b:.2%})")
            if holes_b <= 0.002:
                break
        bpy.data.meshes.remove(src_me)
        quad_ok = True
        # QuadriFlow's pre-check rejects any edge shorter than 0.0001 units (an absolute size); a voxel remesh of a
        # 1 m model leaves a few of those. Remesh at 100 units across and scale back afterwards.
        up = 100.0 / max(size, 1e-6)
        lp.scale = (up, up, up)
        _select_only([lp], lp)
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
        base_mesh = lp.data.copy()            # the watertight voxel mesh: every QuadriFlow attempt starts from it
        base_dims = list(geometry_health([lp])["dimensions_m"] or [])
        attempts = []
        quad_ok = False                       # set only by an attempt that passed its checks
        for seed in ((0, 1, 2) if os.environ.get("GODSEYE_QUADRIFLOW") != "0" else ()):   # "0": a previous run crashed in QuadriFlow
            try:
                if seed:
                    old_me = lp.data
                    lp.data = base_mesh.copy()
                    bpy.data.meshes.remove(old_me)
                before_f = len(lp.data.polygons)
                _select_only([lp], lp)
                r = bpy.ops.object.quadriflow_remesh(use_mesh_symmetry=False, use_preserve_sharp=False, use_preserve_boundary=False, preserve_attributes=False,
                                                     smooth_normals=True, mode="FACES", target_faces=int(target_faces), seed=seed)
                if "FINISHED" not in r or len(lp.data.polygons) == before_f:
                    raise RuntimeError(f"QuadriFlow returned {r}")
                h = geometry_health([lp])   # QuadriFlow is multi-threaded and can return NaN vertices or a collapsed mesh
                if h["nonfinite_vertices"] or h["degenerate_objects"] or not same_size(h["dimensions_m"], base_dims, 0.10):
                    raise RuntimeError(f"QuadriFlow (seed {seed}) gave a broken mesh: {h['nonfinite_vertices']} non-finite vertices, "
                                       f"size {h['dimensions_m']} vs {base_dims}")
                ok_ = outline_kept(base_mesh, lp.data)    # did the quads keep the shape? (thin parts, spikes)
                worst = min(ok_[k] for k in ("front", "side", "top"))
                spikes = max(ok_[k + "_outside"] for k in ("front", "side", "top"))
                if worst < OUTLINE_MIN or spikes > 0.002:
                    raise RuntimeError(f"QuadriFlow (seed {seed}) changed the shape: outline kept front {ok_['front']:.0%}, side {ok_['side']:.0%}, "
                                       f"top {ok_['top']:.0%} (needs {OUTLINE_MIN:.0%}); {spikes:.2%} of the surface sticks out of the model's bounds")
                lost = surface_lost(base_mesh, lp.data, (size / 220.0) * up * 2.5)   # 2.5 voxels of the watertight base, at the remesh scale
                if lost > SURFACE_LOST_MAX:
                    raise RuntimeError(f"QuadriFlow (seed {seed}) lost {lost:.1%} of the surface (thin parts such as blades or wires collapsed; "
                                       f"limit {SURFACE_LOST_MAX:.0%})")
                ok_["surface_lost"] = round(lost, 4)
                attempts.append({"seed": seed, "ok": True, "outline_kept": ok_})
                quad_ok = True
                break
            except Exception as e:
                attempts.append({"seed": seed, "ok": False, "error": str(e)[:200]})
                quad_ok = False
        if quad_ok:
            actions.append(f"rebuilt the mesh as quads with QuadriFlow (target {int(target_faces)} faces"
                           + (f", attempt {len(attempts)}" if len(attempts) > 1 else "") + ")")
        else:
            warnings.append(("quad remesh failed (" + "; ".join(a.get("error", "") for a in attempts) + ")" if attempts else
                             "quad remesh switched off after a QuadriFlow crash") + "; fell back to triangle decimation")
            old_me = lp.data
            lp.data = base_mesh.copy()
            bpy.data.meshes.remove(old_me)
            d = lp.modifiers.new("budget", "DECIMATE"); d.ratio = max(0.0005, target_faces * 2 / max(len(lp.data.polygons), 1))
            _apply_mod(lp, d)
        bpy.data.meshes.remove(base_mesh)
        lp.scale = (1 / up, 1 / up, 1 / up)
        _select_only([lp], lp)
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
        # snap the new surface onto the (smoothed) original so the silhouette matches
        sw = lp.modifiers.new("fit", "SHRINKWRAP"); sw.target = fit_target; sw.wrap_method = "NEAREST_SURFACEPOINT"
        _apply_mod(lp, sw)
    for poly in lp.data.polygons:
        poly.use_smooth = True
    try:
        rep_close = close_game_mesh(lp)
        report["closing"] = rep_close
        if rep_close["fragments_removed"] or rep_close["open_edges_before"]:
            actions.append(f"closed the game mesh: removed {rep_close['fragments_removed']} loose fragment(s), filled holes along "
                           f"{rep_close['open_edges_before']} open edges ({rep_close['open_edges_after']} left)")
        iso = part_isolation([lp])["parts"][0]
        if (iso["open_edges"] or iso["non_manifold_edges"]) and topology == "triangle":
            # triangle topology keeps the decimated surface: a voxel rebuild would throw away the detail it was chosen for (23 Nov 2026:
            # 8 open edges turned a 12,000-triangle request into 18,683 voxel quads). The gap is reported and measured downstream.
            warnings.append(f"the triangle mesh keeps {iso['open_edges']} open and {iso['non_manifold_edges']} non-manifold edges (not "
                            "voxel-rebuilt, to keep the detail); the Repair stage can fill them")
        elif iso["open_edges"] or iso["non_manifold_edges"]:
            # still open: QuadriFlow / decimation left a surface hole filling cannot close (measured: 301 open + 43 non-manifold edges
            # on a torso after closing). A voxel remesh is closed and manifold by construction; voxel size from the face budget,
            # capped so thin parts (sleeves) keep their thickness; then fitted back onto the generated surface.
            area = sum(f.area for f in lp.data.polygons)
            vox = min(max(math.sqrt(area / max(target_faces, 100)), size / 400.0), size / 120.0)
            lp.data.remesh_voxel_size = vox
            lp.data.remesh_voxel_adaptivity = 0.0
            _select_only([lp], lp)
            bpy.ops.object.voxel_remesh()
            sw2 = lp.modifiers.new("fit2", "SHRINKWRAP"); sw2.target = fit_target; sw2.wrap_method = "NEAREST_SURFACEPOINT"
            _apply_mod(lp, sw2)
            ref_dims = [round(float(x), 4) for x in dims]
            keep0 = lp.data.copy()
            frag = close_game_mesh(lp, min_share=0.002)   # inner debris of the voxel surface: drop it, unless the part shrinks
            if not same_size(geometry_health([lp])["dimensions_m"], ref_dims, 0.10):
                # a thin part made of hundreds of shell pieces (a sleeve: 391) loses its outer pieces here; keep them
                old_me = lp.data; lp.data = keep0; bpy.data.meshes.remove(old_me)
                frag = {**frag, "reverted": "removing fragments made the part smaller than the generated one"}
            else:
                bpy.data.meshes.remove(keep0)
            # down to the face budget, gentler steps if a thin part shrinks; never accept an open or smaller mesh
            reduced = None
            if len(lp.data.polygons) > 1.5 * target_faces:
                reduced = "not reduced: every step made the part smaller or opened it"
                for mult in (1, 2, 4):
                    if len(lp.data.polygons) <= 1.5 * target_faces * mult:
                        break
                    keep = lp.data.copy()
                    d2 = lp.modifiers.new("budget2", "DECIMATE"); d2.ratio = max(0.01, target_faces * mult / len(lp.data.polygons))
                    _apply_mod(lp, d2)
                    chk = part_isolation([lp])["parts"][0]
                    shrunk = not same_size(geometry_health([lp])["dimensions_m"], ref_dims, 0.10)
                    if chk["open_edges"] or chk["non_manifold_edges"] or shrunk:
                        old_me = lp.data; lp.data = keep; bpy.data.meshes.remove(old_me)
                        continue
                    bpy.data.meshes.remove(keep)
                    reduced = f"reduced to {len(lp.data.polygons):,} faces" + (f" ({mult}x the budget: a smaller mesh lost the part's shape)" if mult > 1 else "")
                    break
            for poly in lp.data.polygons:
                poly.use_smooth = True
            after = part_isolation([lp])["parts"][0]
            report["closing"]["voxel_rebuild"] = {"reason": f"{iso['open_edges']} open and {iso['non_manifold_edges']} non-manifold edges left",
                                                  "voxel_mm": round(vox * 1000, 2), "faces": len(lp.data.polygons), "fragments_removed": frag["fragments_removed"],
                                                  "budget": reduced, "pieces": after["pieces"],
                                                  "open_edges": after["open_edges"], "non_manifold_edges": after["non_manifold_edges"]}
            actions.append(f"rebuilt the game mesh as a closed voxel surface ({len(lp.data.polygons):,} quads, {vox * 1000:.1f} mm): the quad remesh "
                           f"had {iso['open_edges']} open and {iso['non_manifold_edges']} non-manifold edges that could not be closed")
    except Exception as e:  # noqa
        warnings.append(f"closing the game mesh failed: {e}")
    if fit_target is not hp:   # the thickened skin only guided the fit; it is never baked from or exported
        bpy.data.objects.remove(fit_target, do_unlink=True)
    report["topology"] = topology_stats(lp)
    report["topology"]["quad_remesh"] = quad_ok
    report["topology"]["quad_attempts"] = attempts
    src_dims = [round(float(x), 4) for x in dims]
    h = geometry_health([lp])
    if h["nonfinite_vertices"] or h["degenerate_objects"] or not same_size(h["dimensions_m"], src_dims):
        raise RuntimeError(f"the rebuilt game mesh lost geometry (non-finite vertices {h['nonfinite_vertices']}, size {h['dimensions_m']} m "
                           f"vs the generated {src_dims} m); nothing was exported")

    # 2b. every face pointing outward before anything is baked onto it. 22 Nov 2026: a desk fan's triangle-decimation fallback left faces
    # flipped (9.8% of its normal-map texels pointed backwards, against 0.8% on an earlier build of the same views), so the green painted
    # base rendered silver; the colours and metallic map were right. The game mesh is a closed shell here, so the recalculation is reliable.
    bm_ = bmesh.new(); bm_.from_mesh(lp.data)
    before_ = [f.normal.copy() for f in bm_.faces]
    bmesh.ops.recalc_face_normals(bm_, faces=bm_.faces[:])
    flipped_ = sum(1 for f, n0 in zip(bm_.faces, before_) if f.normal.dot(n0) < 0)
    bm_.to_mesh(lp.data); bm_.free(); lp.data.update()
    report["topology"]["faces_flipped_outward"] = flipped_
    if flipped_:
        actions.append(f"turned {flipped_:,} inward-facing faces outward before baking")

    if geometry_only:
        # the pipeline's Retopo stage: measure the new geometry against the source, export it, stop (no UVs, no bake: mesh-first)
        report["outline_kept"] = outline_kept(hp.data, lp.data)
        report["surface_lost"] = round(surface_lost(hp.data, lp.data, 2.5 * size / 220.0), 4)
        report["target_faces"] = int(target_faces)
        report["topology_requested"] = topology
        report["dimensions_after_m"] = geometry_health([lp])["dimensions_m"]
        while len(lp.data.uv_layers):            # no UVs from the source: the UV stage makes them for this geometry
            lp.data.uv_layers.remove(lp.data.uv_layers[0])
        for poly in lp.data.polygons:
            poly.use_smooth = True
        # back where the source was: the rebuild centres its work on the base (a library model's origin), but a part must keep its place
        # in the assembly (23 Nov 2026: four retopologized fan parts all landed on the origin)
        lp.location -= shift
        _select_only([lp], lp)
        bpy.ops.object.transform_apply(location=True, rotation=False, scale=False)
        os.makedirs(out_dir, exist_ok=True)
        bpy.ops.export_scene.gltf(filepath=os.path.join(out_dir, "retopo.glb"), export_format="GLB", use_selection=True)
        report.update({"actions": actions, "warnings": warnings, "seconds": round(time.time() - t0, 1), "glb": "retopo.glb"})
        emit(report)
        return

    # 3. UVs for the new mesh
    _select_only([lp], lp)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project(angle_limit=math.radians(60), island_margin=0.004, correct_aspect=True)
    try:
        bpy.ops.uv.pack_islands(margin=0.004)
    except Exception:
        pass
    bpy.ops.object.mode_set(mode="OBJECT")
    actions.append("unwrapped new UVs for the game mesh")

    # 3b. colours from the reference picture (optional)
    if ref_path and os.path.isfile(ref_path) and ref_path.lower().endswith(".json"):
        # several approved views (multi-view models that build shape only): every side gets its own picture
        try:
            report["reference_projection"] = project_views(hp, ref_path)
            rp = report["reference_projection"]
            actions.append(f"projected the {len(rp['views'])} approved views ({', '.join(rp['views'])}) onto the model "
                           f"({rp['covered_by_some_view']:.0%} of the surface seen by at least one view)")
        except Exception as e:
            report["reference_projection"] = {"skipped": str(e)}
            actions.append(f"could not project the views: {e}")
    elif ref_path and os.path.isfile(ref_path) and ref_mode != "off":
        try:
            report["reference_projection"] = project_reference(hp, ref_path, ref_mode)
            rp = report["reference_projection"]
            actions.append(f"projected the reference picture onto the {rp['view']} side ({rp['covered']:.0%} of the surface)")
        except Exception as e:
            report["reference_projection"] = {"skipped": str(e)}
            actions.append(f"kept the generator's colours: {e}")
    # 4. bake colour (and surface detail) from the original onto the new UVs
    device = _gpu_bake_device()
    sc = bpy.context.scene
    sc.cycles.samples = 4
    bk = sc.render.bake
    bk.use_selected_to_active = True
    bk.cage_extrusion = size * 0.015
    bk.max_ray_distance = size * 0.05
    bk.margin = 16
    mat = bpy.data.materials.new("game_material"); mat.use_nodes = True
    lp.data.materials.append(mat)
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Roughness"].default_value = 0.6
    base_img = bpy.data.images.new("base_color", tex_size, tex_size, alpha=False)
    base = nt.nodes.new("ShaderNodeTexImage"); base.image = base_img
    _select_only([hp, lp], lp)
    nt.nodes.active = base
    tb = time.time()
    bake_base_colour(hp, bk.cage_extrusion, 16)   # EMIT, not DIFFUSE/COLOR (that pass blackens metallic areas)
    base_path = os.path.join(out_dir, "textures", "base_color.png")
    base_img.filepath_raw = base_path; base_img.file_format = "PNG"; base_img.save()
    nt.links.new(base.outputs["Color"], bsdf.inputs["Base Color"])
    textures = [{"file": "textures/base_color.png", "roles": ["base_color"], "size": [tex_size, tex_size], "bytes": os.path.getsize(base_path), "note": "baked from the original"}]
    if bake_normal:
        nimg = bpy.data.images.new("normal", tex_size, tex_size, alpha=False)
        nimg.colorspace_settings.name = "Non-Color"
        nn = nt.nodes.new("ShaderNodeTexImage"); nn.image = nimg
        nt.nodes.active = nn
        bpy.ops.object.bake(type="NORMAL", normal_space="TANGENT", use_selected_to_active=True, cage_extrusion=bk.cage_extrusion, margin=16)
        # 22 Nov 2026: a generated surface had inward-facing patches (a desk fan's base and neck): baked from them, the tangent-space normal
        # pointed straight backwards (0, 0, -1) and the green painted base rendered silver. The game mesh is closed and consistently
        # oriented, so its outward side is the truth: a texel pointing away from it is turned around (the whole vector, keeping its tilt).
        npx = np.empty(tex_size * tex_size * 4, dtype=np.float32); nimg.pixels.foreach_get(npx); npx = npx.reshape(-1, 4)
        nv = npx[:, :3] * 2.0 - 1.0
        back = nv[:, 2] < 0.0
        if back.any():
            nv[back] = -nv[back]
            npx[:, :3] = nv * 0.5 + 0.5
            nimg.pixels.foreach_set(npx.ravel())
        report["normal_map_turned_around"] = round(float(back.mean()), 4)
        if back.mean() > 0.001:
            actions.append(f"turned {back.mean():.1%} of the normal map around (baked from inward-facing patches of the generated surface)")
        npath = os.path.join(out_dir, "textures", "normal.png")
        nimg.filepath_raw = npath; nimg.file_format = "PNG"; nimg.save()
        nm = nt.nodes.new("ShaderNodeNormalMap")
        nt.links.new(nn.outputs["Color"], nm.inputs["Color"])
        nt.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])
        textures.append({"file": "textures/normal.png", "roles": ["normal"], "size": [tex_size, tex_size], "bytes": os.path.getsize(npath), "note": "tangent-space normal map baked from the original"})
    # 4b. the rest of the PBR set: roughness, metallic, ambient occlusion
    pbr = bake_pbr_channels(hp, nt, tex_size, out_dir, bk.cage_extrusion)
    report["pbr"] = {ch: ("map" if "image" in v else v.get("constant")) for ch, v in pbr.items()}
    # 4c. where the generator left metallic / roughness flat, use the materials found in the reference picture (material ID map).
    #     The same label map also splits the mesh into parts (step 5), so it is made whenever there are two or more materials.
    override = {}
    mr = None
    if materials:
        try:
            uvs_, A_, B_, C_, _p = _uv_tris(lp)
            used512 = _uv_coverage(uvs_, A_, B_, C_, 512) > 0
            flat = {}
            for ch in ("metallic", "roughness"):
                v = pbr.get(ch, {})
                flat[ch] = float(_small_pixels(v["image"], 512)[..., 0][used512].std()) < 0.03 if "image" in v else True
            if any(flat.values()) or (parts_mode != "off" and len(materials) > 1):
                mr = material_regions(base_img, materials, used512, tex_size)
                pal = np.array([[int(str(r.get("color", "#808080")).lstrip("#")[i:i + 2] or "80", 16) / 255 for i in (0, 2, 4)] for r in materials], dtype=np.float32)
                ids = pal[mr["labels"]]
                idimg = bpy.data.images.new("material_id", mr["res"], mr["res"], alpha=False)
                idimg.pixels.foreach_set(np.concatenate([ids, np.ones(ids.shape[:2] + (1,), dtype=np.float32)], axis=2).ravel())
                idpath = os.path.join(out_dir, "textures", "material_id.png")
                idimg.filepath_raw = idpath; idimg.file_format = "PNG"; idimg.save()
                textures.append({"file": "textures/material_id.png", "roles": ["material_id"], "size": [mr["res"], mr["res"]], "bytes": os.path.getsize(idpath),
                                 "note": "which material each texel belongs to (colours = the materials listed in the report)"})
            if any(flat.values()):
                override = {ch: mr[ch] for ch in flat if flat[ch]}
                report["materials"] = {"regions": [{**r, "share": s} for r, s in zip(materials, mr["shares"])], "from_reference": sorted(override),
                                       "kept_from_generator": [ch for ch in flat if not flat[ch]]}
                actions.append(f"assigned {len(materials)} materials from the reference picture to the texture ({', '.join(sorted(override))} were flat in the generator's output)")
            else:
                report["materials"] = {"kept_from_generator": ["metallic", "roughness"], "note": "the generator authored real metallic/roughness variation; it was kept"}
                if mr:
                    report["materials"]["regions"] = [{**r, "share": s} for r, s in zip(materials, mr["shares"])]
        except Exception as e:
            warnings.append(f"material regions skipped: {e}")
    try:
        try:
            ref_lum = reference_brightness(ref_path)
        except Exception:  # noqa
            ref_lum = None
        mp = metal_plausibility(base_img, pbr, tex_size, ref_lum)
        if mp:
            report["metal_check"] = mp
            if mp.get("applied"):
                actions.append(f"lifted the colour of {mp['changed_share']:.0%} of the surface that the generator made dark metal "
                               "(a dark base colour with metallic 1 renders black; real metals reflect brightly)")
    except Exception as e:  # noqa
        warnings.append(f"metal colour check skipped: {e}")
    textures += wire_pbr(nt, bsdf, pbr, tex_size, out_dir, override)
    report["pbr"].update({ch: "map (from reference materials)" for ch in override})
    report["bake"] = {"device": device, "seconds": round(time.time() - tb, 1), "texture_size": tex_size, "normal_map": bool(bake_normal)}
    baked = ["colour"] + (["normal"] if bake_normal else []) + [ch for ch, v in pbr.items() if "image" in v]
    actions.append(f"baked {', '.join(baked)} maps at {tex_size}px from the original ({device})")
    # 4c. UV and texture checks before export
    try:
        report["uv_texture_checks"] = uv_texture_checks(lp, base_img, nimg if bake_normal else None)
    except Exception as e:
        report["uv_texture_checks"] = {"verdict": "skipped", "reasons": [f"check failed: {e}"]}

    # 5. keep only the game mesh, split it into parts (one per connected region of one material) under a root
    bpy.data.objects.remove(hp, do_unlink=True)
    for m in list(bpy.data.materials):
        if m.users == 0:
            bpy.data.materials.remove(m)
    comp, pinfo = None, None
    if parts_mode != "off":
        try:
            comp, pinfo = segment_parts(lp, mr["labels"] if mr else None, mr["res"] if mr else 512)
        except Exception as e:
            warnings.append(f"part split skipped: {type(e).__name__}: {e}")
    if comp is None:
        comp, pinfo = np.zeros(len(lp.data.polygons), dtype=np.int64), [{"label": 0, "area_share": 1.0}]
    mats_for_names = materials if mr else None
    for p in pinfo:
        p["label_name"] = mats_for_names[p["label"]]["name"] if mats_for_names and p["label"] < len(mats_for_names) else ""
    names = default_part_names(pinfo, mats_for_names, model_name)
    nt.nodes.active = base   # the colour map is what previews (and Workbench) should show
    part_objs = split_parts(lp, comp, len(pinfo))
    build_hierarchy(model_name, part_objs, pinfo, names)
    if len(part_objs) > 1:
        actions.append(f"split the game mesh into {len(part_objs)} parts (connected regions of one material), each with its pivot at its centre")
    else:
        actions.append("kept the game mesh as one part" + (" (parts are off)" if parts_mode == "off" else " (one material, one connected piece)"))
    report["textures"] = textures
    final = geometry_health(part_objs)
    report["final_geometry"] = {**final, "source_dimensions_m": src_dims}
    try:   # on the authored parts (exact topology); a re-imported GLB splits vertices at UV seams and rounds positions
        report["isolation"] = part_isolation(part_objs)
    except Exception as e:  # noqa
        report["isolation"] = {"error": str(e)}
    if final["nonfinite_vertices"] or final["degenerate_objects"] or not same_size(final["dimensions_m"], src_dims):
        raise RuntimeError(f"the game parts are broken (non-finite vertices {final['nonfinite_vertices']}, degenerate parts "
                           f"{final['degenerate_objects']}, size {final['dimensions_m']} m vs the generated {src_dims} m); nothing was exported")
    # 6. every export: GLB / FBX / OBJ with the hierarchy, STL, LODs, collision, Unity FBX, edges, previews, model.blend
    report.update(export_all(out_dir, model_name))
    if report.get("lods"):
        actions.append("made LOD1 and LOD2 (" + ", ".join(f"{l['triangles']:,}" for l in report["lods"][1:]) + " triangles)")
    if report.get("collision"):
        actions.append(f"made {report['collision']['pieces']} convex collision piece(s)")
    report["seconds"] = round(time.time() - t0, 1)
    report["actions"], report["warnings"] = actions, warnings
    report["blender"] = bpy.app.version_string
    emit(report)


def _render_true_colour(sc, objs):
    """Colour previews that show the model's real colours. Measured 21 Nov 2026 against the Funkos' reference pictures (medians over the
    same pixels): Workbench studio lighting showed skin at 65% (the best studio light 85%), so every card looked muddy and Demon scored
    colours too low. A uniform white world showed skin right but made metal flat white (a metal shows what it reflects). Blender's
    bundled city.exr scaled to an average brightness of 1, with dielectric reflections at 0.1: skin 94-103%, silver 148 vs 145,
    whole object 103%. Falls back to the uniform white world when the HDRI is missing. Everything changed here is put back.
    Returns False (the caller renders with Workbench) when EEVEE cannot render."""
    old_engine, old_world = sc.render.engine, sc.world
    spec = []
    for o in objs:
        for slot in o.material_slots:
            m = slot.material
            if m and m.use_nodes:
                for n in m.node_tree.nodes:
                    if n.type == "BSDF_PRINCIPLED" and "Specular IOR Level" in n.inputs and not n.inputs["Specular IOR Level"].is_linked:
                        spec.append((n, n.inputs["Specular IOR Level"].default_value))
    world = None
    try:
        for eng in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"):
            try:
                sc.render.engine = eng
                break
            except TypeError:
                continue
        else:
            return False
        world = bpy.data.worlds.new("preview_world"); world.use_nodes = True
        bg = next(n for n in world.node_tree.nodes if n.type == "BACKGROUND")
        bg.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
        bg.inputs["Strength"].default_value = 1.0
        try:
            hdr = os.path.join(bpy.utils.system_resource("DATAFILES", path="studiolights/world"), "city.exr")
            env_img = bpy.data.images.load(hdr, check_existing=True)
            w_, h_ = env_img.size
            epx = np.empty(w_ * h_ * 4, dtype=np.float32); env_img.pixels.foreach_get(epx); epx = epx.reshape(h_, w_, 4)[..., :3]
            wts = np.cos((np.arange(h_) + 0.5) / h_ * np.pi - np.pi / 2)[:, None]        # equirectangular: rows near the poles cover less
            mean = float(((epx @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)) * wts).sum() / (wts.sum() * w_))
            if mean > 1e-6:
                env = world.node_tree.nodes.new("ShaderNodeTexEnvironment"); env.image = env_img
                world.node_tree.links.new(env.outputs["Color"], bg.inputs["Color"])
                bg.inputs["Strength"].default_value = 1.0 / mean
        except Exception:  # noqa: no HDRI -> the uniform white world
            pass
        sc.world = world
        try:
            sc.eevee.taa_render_samples = 32
        except AttributeError:
            pass
        for n, _v in spec:
            n.inputs["Specular IOR Level"].default_value = 0.1
        bpy.ops.render.render(write_still=True)
        return True
    except Exception:  # noqa: any EEVEE problem -> the Workbench render
        return False
    finally:
        for n, v in spec:
            n.inputs["Specular IOR Level"].default_value = v
        sc.world = old_world
        if world is not None:
            bpy.data.worlds.remove(world)
        try:
            sc.render.engine = old_engine
        except TypeError:
            pass


def render_preview(objs, out_png, res=900, style="wire", view="three-quarter"):
    """style: wire = white model with dark edges (a topology sheet), textured = colours only, both = colours with edges.
    view: three-quarter (the card picture) or front (straight on from -Y at mid height, as the reference picture is framed)."""
    sc = bpy.context.scene
    sc.render.engine = "BLENDER_WORKBENCH"
    sh = sc.display.shading
    sh.light = "STUDIO"
    sh.show_object_outline = False
    sh.show_cavity = False
    sh.background_type = "VIEWPORT"
    sh.background_color = (0.45, 0.45, 0.45)
    sc.render.film_transparent = True  # cards sit on the app's own background
    try:
        sc.view_settings.view_transform = "Standard"  # show the baked colours as they are (AgX/Filmic would grey them)
    except TypeError:
        pass
    sc.render.image_settings.color_mode = "RGBA"
    sc.render.resolution_x = sc.render.resolution_y = int(res)
    sc.display.render_aa = "8"
    mn, mx = bbox(objs)
    c = (mn + mx) / 2
    r = (mx - mn).length
    extra, saved = [], {}
    if style in ("wire", "both"):
        dark = bpy.data.materials.new("preview_edges")
        dark.diffuse_color = (0.02, 0.02, 0.02, 1.0)
        for o in objs:
            w = o.copy(); w.data = o.data.copy(); w.name = o.name + "_edges"
            sc.collection.objects.link(w)
            w.data.materials.clear(); w.data.materials.append(dark)
            wf = w.modifiers.new("wire", "WIREFRAME")
            wf.thickness = r * 0.0014
            wf.use_replace = True
            wf.use_even_offset = False   # "even thickness" scales by 1/sin(angle): thin sliver triangles became long spikes in the preview
            extra.append(w)
    if style == "wire":
        sh.color_type = "MATERIAL"
        light = bpy.data.materials.new("preview_surface")
        light.diffuse_color = (0.93, 0.93, 0.93, 1.0)
        for o in objs:
            saved[o.name] = list(o.data.materials)
            o.data.materials.clear(); o.data.materials.append(light)
    else:
        sh.color_type = "TEXTURE"
    cam = bpy.data.objects.new("preview_cam", bpy.data.cameras.new("preview_cam")); sc.collection.objects.link(cam)
    cam.data.lens = 60
    cam.location = c + (Vector((0.0, -r * 1.75, r * 0.12)) if view == "front" else Vector((r * 0.95, -r * 1.35, r * 0.6)))
    cam.rotation_euler = (c - cam.location).to_track_quat("-Z", "Y").to_euler()
    sc.camera = cam
    sc.render.filepath = out_png
    if style == "textured" and _render_true_colour(sc, objs):
        pass
    else:
        bpy.ops.render.render(write_still=True)
    # put the scene back the way it was
    for o in objs:
        if o.name in saved:
            o.data.materials.clear()
            for m in saved[o.name]:
                o.data.materials.append(m)
    for w in extra:
        bpy.data.objects.remove(w, do_unlink=True)
    bpy.data.objects.remove(cam, do_unlink=True)
    return out_png


def write_edges(o, path):
    """The real (quad) edges in glTF axes, as float32 [x1 y1 z1 x2 y2 z2 ...], so the web viewer can draw quads
    even though GLB itself only stores triangles."""
    m = o.data
    co = np.empty(len(m.vertices) * 3, dtype=np.float32); m.vertices.foreach_get("co", co); co = co.reshape(-1, 3)
    mw = np.array(o.matrix_world, dtype=np.float32)
    co = co @ mw[:3, :3].T + mw[:3, 3]
    gl = np.stack([co[:, 0], co[:, 2], -co[:, 1]], axis=1)   # Blender Z-up -> glTF Y-up
    ed = np.empty(len(m.edges) * 2, dtype=np.int64); m.edges.foreach_get("vertices", ed)
    gl[ed].astype(np.float32).tofile(path)
    return len(m.edges)


# ------------------------------------------------------------------ assembly of separately built part models
def _part_meshes(blend):
    """The mesh parts of a God's Eye model.blend (the children of its ge_root), joined into one object in world space."""
    with bpy.data.libraries.load(blend, link=False) as (src, dst):
        dst.objects = list(src.objects)
    loaded = [o for o in dst.objects if o is not None]
    for o in loaded:
        bpy.context.scene.collection.objects.link(o)
    bpy.context.view_layer.update()
    root = next((o for o in loaded if o.get("ge_root")), None)
    parts = [o for o in loaded if o.type == "MESH" and (root is None or o.parent is root)]
    if not parts:
        raise RuntimeError(f"{blend} has no mesh parts")
    for o in parts:
        mw = o.matrix_world.copy()
        o.parent = None
        o.matrix_world = mw
    _remove([o for o in loaded if o not in parts])
    _select_only(parts, parts[0])
    if len(parts) > 1:
        bpy.ops.object.join()
    o = bpy.context.view_layer.objects.active
    _select_only([o], o)
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    return o


def _coords(o):
    co = np.empty(len(o.data.vertices) * 3, dtype=np.float64)
    o.data.vertices.foreach_get("co", co)
    return co.reshape(-1, 3)


def _set_coords(o, co):
    o.data.vertices.foreach_set("co", co.astype(np.float64).ravel())
    o.data.update()


def _rot_z(co, deg):
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    out = co.copy()
    out[:, 0] = co[:, 0] * c - co[:, 1] * s
    out[:, 1] = co[:, 0] * s + co[:, 1] * c
    return out


def _shelf_pack(sizes, pad):
    """Square tiles of the given relative sizes into the unit square (shelf packing, biggest first) -> [(x, y, size)] or None."""
    order = sorted(range(len(sizes)), key=lambda i: -sizes[i])
    pos = [None] * len(sizes)
    x = y = row_h = 0.0
    for i in order:
        s = sizes[i]
        if x + s + pad > 1.0 + 1e-9:
            x, y, row_h = 0.0, y + row_h + pad, 0.0
        if y + s + pad > 1.0 + 1e-9 or s + pad > 1.0:
            return None
        pos[i] = (x + pad / 2, y + pad / 2, s)
        x += s + pad
        row_h = max(row_h, s)
    return pos


def _load_pixels(path, w, h, default):
    """RGBA float pixels of an image file scaled to w x h (bottom row first, as Blender stores them), or a flat default."""
    if path and os.path.isfile(path):
        img = bpy.data.images.load(path, check_existing=False)
        img.colorspace_settings.name = "Non-Color"     # copy the stored values as they are (no colour conversion)
        img.scale(w, h)
        px = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(px)
        bpy.data.images.remove(img)
        return px.reshape(h, w, 4)
    out = np.empty((h, w, 4), dtype=np.float32)
    out[:] = default
    return out


def _save_rgba(name, arr, path, srgb):
    h, w = arr.shape[:2]
    img = bpy.data.images.new(name, w, h, alpha=False)
    img.colorspace_settings.name = "sRGB" if srgb else "Non-Color"
    img.pixels.foreach_set(arr.astype(np.float32).ravel())
    img.filepath_raw = path
    img.file_format = "PNG"
    img.save()
    return img


def run_assemble(spec_path, out_dir):
    """Assemble separately built part models into one game model.
    spec: {name, height_m, atlas, stretch, parts: [{name, label, dir, box: [x0, x1, y0, y1, z0, z1], yaw: [candidate degrees], moving}]}
    Boxes are in object-height units with the model's front facing -Y (as the reference views): x/z from the front view, y from the
    right view. Each part: its model.blend meshes, turned by the candidate yaw whose proportions fit its box best, scaled to the box
    (uniform, plus at most 25% per axis when `stretch`), centred in it; small gaps to the nearest part are closed. One texture atlas
    (each part's own maps in a tile sized by its surface area) and one material, then the same exports as every game model."""
    import time
    from mathutils.bvhtree import BVHTree
    t0 = time.time()
    spec = json.load(open(spec_path, encoding="utf-8"))
    name = spec["name"]
    reset()
    placed, info = [], []
    for p in spec["parts"]:
        o = _part_meshes(os.path.join(p["dir"], "model.blend"))
        try:   # every part must be a closed volume of its own (hiding another part must never reveal a hole); close tiny leftovers
            p["_closing"] = close_game_mesh(o, min_share=0.002)
        except Exception as e:  # noqa
            p["_closing"] = {"error": str(e)}
        co = _coords(o)
        bx = p["box"]
        t = np.array([bx[1] - bx[0], bx[3] - bx[2], bx[5] - bx[4]], dtype=np.float64)
        tc = np.array([(bx[0] + bx[1]) / 2, (bx[2] + bx[3]) / 2, (bx[4] + bx[5]) / 2])
        # which turn fits the box? compare the part's width/height and depth/height with the box's (a small pull to the first guess)
        best = None
        cands = p.get("yaw") or [0.0]

        def fit(a):
            r = _rot_z(co, a)
            d = r.max(0) - r.min(0)
            e = abs(math.log(max(d[0], 1e-6) / max(d[2], 1e-6)) - math.log(max(t[0], 1e-6) / max(t[2], 1e-6))) + \
                abs(math.log(max(d[1], 1e-6) / max(d[2], 1e-6)) - math.log(max(t[1], 1e-6) / max(t[2], 1e-6))) * (0.5 if p.get("depth_guessed") else 1.0)
            return e, r, d
        for k, a in enumerate(cands):
            err, r, d = fit(a)
            err += 0.01 * k
            if best is None or err < best[0]:
                best = (err, a, r, d)
        narrow = (best[0], best[1])
        # a left/right twin: another part on the other side that shares a noun ("left sleeve without hand" / "right sleeve")
        filler = {"left", "right", "the", "a", "of", "with", "without"}
        words = set(p["name"].lower().split())
        side = "left" if "left" in words else "right" if "right" in words else None
        has_twin = bool(side) and any({"left": "right", "right": "left"}[side] in q["name"].lower().split()
                                      and (words - filler) & (set(q["name"].lower().split()) - filler) for q in spec["parts"])
        if best[0] > 0.6 and not has_twin and not p.get("depth_guessed"):
            # very poor fit within the guessed turn +-15 deg: try turns up to 90 deg either way. A far turn is taken only when its own
            # fit is under half the best near one, and it pays 0.004 per degree away from the guess. Box proportions alone cannot
            # tell a right turn from a wrong one, so left/right twins (they must keep matching turns) and parts with a guessed depth
            # are never turned this way. (20 Nov 2026: the desk fan's motor housing fitted at 0.74 at 30 deg and sat diagonally
            # behind the grille; turned 60 deg further it fits its box exactly. An unguarded search turned a Funko boot sideways.)
            for dd in (-90, -75, -60, -45, -30, 30, 45, 60, 75, 90):
                a = cands[0] + dd
                if any(abs(((a - c + 180) % 360) - 180) < 1 for c in cands):
                    continue
                raw, r, d = fit(a)
                err = raw + 0.004 * abs(dd)
                if raw < 0.5 * narrow[0] and err < best[0]:
                    best = (err, a, r, d)
        _err, yaw, co, d = best
        p["_turn_search"] = {"narrow_best": [round(float(narrow[1]), 1), round(float(narrow[0]), 3)], "widened": bool(narrow[0] > 0.6 and not has_twin and not p.get("depth_guessed")),
                             "chosen": [round(float(yaw), 1), round(float(_err), 3)]}
        ratios = [t[i] / d[i] for i in range(3) if d[i] > 1e-6 and t[i] > 1e-6]
        s = float(np.median(ratios)) if ratios else 1.0
        if p.get("depth_guessed"):          # no right view box: keep the part's own depth proportion
            ratios = [t[0] / d[0], t[2] / d[2]] if d[0] > 1e-6 and d[2] > 1e-6 else ratios
            s = float(np.median(ratios)) if ratios else s
        si = np.array([min(max(t[i] / d[i], s / 1.25), s * 1.25) if spec.get("stretch", True) and d[i] > 1e-6 and t[i] > 1e-6 and not (i == 1 and p.get("depth_guessed"))
                       else s for i in range(3)])
        c = (co.max(0) + co.min(0)) / 2
        co = (co - c) * si + tc
        _set_coords(o, co)
        placed.append(o)
        info.append({"name": p["name"], "label_name": p.get("label", ""), "yaw": yaw, "scale": [round(float(x), 4) for x in si],
                     "fit_error": round(float(_err), 3), "box": bx, "depth_guessed": bool(p.get("depth_guessed")),
                     "turn_search": p.get("_turn_search")})
    # close small gaps: move each part (smallest first) onto its nearest neighbour when they are less than 4% of the height apart
    H = max(max(_coords(o)[:, 2].max() for o in placed) - min(_coords(o)[:, 2].min() for o in placed), 1e-9)
    def vol(o):
        q = _coords(o); dd = q.max(0) - q.min(0); return float(dd[0] * dd[1] * dd[2])
    contacts = []

    def tree_of(b):
        return BVHTree.FromPolygons([Vector(v) for v in _coords(b)], [tuple(pl.vertices) for pl in b.data.polygons])
    # surface features (eyes, eyebrows, nose, mouth, badges, buttons) sit ON the part around them: cast a ray from the front at the
    # feature's centre onto the smallest much larger part whose front outline contains it, and seat the feature there, 35% embedded.
    # Box depths cannot do this: the generated head was slightly turned, so a depth copied from the right eye buried the left eye
    # and eyebrow inside the head (19 Nov 2026).
    import re as _re
    feat = _re.compile(r"(?:^|\s)(eye|eyes|eyeball|eyeballs|eyebrow|eyebrows|brow|brows|nose|mouth|lips|badge|logo|button|buttons|emblem)", _re.I)
    seated = []
    for o, inf in zip(placed, info):
        if not feat.search(inf["name"].replace("_", " ")):
            continue
        seated.append({"part": inf["name"], "object": o.name, "checked": True})
        q = _coords(o)
        omn, omx = q.min(0), q.max(0)
        hosts = []
        for b in placed:
            if b is o:
                continue
            bq = _coords(b)
            bmn, bmx = bq.min(0), bq.max(0)
            inside = bmn[0] <= omn[0] and omx[0] <= bmx[0] and bmn[2] <= omn[2] and omx[2] <= bmx[2]
            if inside and vol(b) > 20 * max(vol(o), 1e-12):
                hosts.append(b)
        if not hosts:
            seated.append({"part": inf["name"], "skipped": "no much larger part around it in the front view",
                           "box": [round(float(x), 3) for x in (omn[0], omx[0], omn[2], omx[2])]})
            continue
        host = min(hosts, key=vol)
        cx, cz = (omn[0] + omx[0]) / 2, (omn[2] + omx[2]) / 2
        hit = tree_of(host).ray_cast(Vector((cx, float(host_mn := _coords(host).min(0)[1]) - 1.0, cz)), Vector((0, 1, 0)))
        if hit[0] is None:
            seated.append({"part": inf["name"], "skipped": f"the ray from the front missed {host.name}"})
            continue
        depth = float(omx[1] - omn[1])
        target_back = hit[0].y + 0.35 * depth          # the feature's back (largest y) goes 35% of its depth into the surface
        dy = target_back - float(omx[1])
        q[:, 1] += dy
        _set_coords(o, q)
        seated.append({"part": inf["name"], "on": host.name, "moved_mm": round(dy * 1000, 1)})
    for o in sorted(placed, key=vol):
        others = [x for x in placed if x is not o]
        if not others:
            break
        co = _coords(o)
        sample = co[:: max(1, len(co) // 1500)]
        best = None
        for b in others:
            tree = tree_of(b)
            for v in sample:
                hit = tree.find_nearest(Vector(v))
                if hit[0] is not None and (best is None or hit[3] < best[0]):
                    best = (hit[3], Vector(v), hit[0], b)
        if not best:
            continue
        dist, pa, pb, b = best
        i, nb = placed.index(o), info[placed.index(best[3])]["name"]
        gap = dist / H
        info[i]["nearest"] = {"part": nb, "gap": round(gap, 4)}
        if 0.003 < gap < 0.04:     # 0.2% is the contact gap left on purpose; up to 0.3% counts as touching already
            _set_coords(o, co + np.array(pb - pa) * (1 - 0.002 / gap))
            info[i]["nearest"]["gap_after"] = 0.002
            contacts.append(f"{info[i]['name']} moved {gap * 100:.1f}% of the height onto {nb}")
        elif gap >= 0.04:
            warnings.append(f"{info[i]['name']} is {gap * 100:.1f}% of the height away from the nearest part ({nb}): not joined")
    # real size: object height -> height_m, origin at the bottom centre
    allc = np.concatenate([_coords(o) for o in placed])
    mn, mx = allc.min(0), allc.max(0)
    k = float(spec.get("height_m") or 1.0) / max(mx[2] - mn[2], 1e-9)
    off = np.array([(mn[0] + mx[0]) / 2, (mn[1] + mx[1]) / 2, mn[2]])
    for o in placed:
        _set_coords(o, (_coords(o) - off) * k)
    # texture atlas: one tile per part, sized by its surface area
    N = int(spec.get("atlas", 2048))
    areas = [max(sum(f.area for f in o.data.polygons), 1e-9) for o in placed]
    rel = [math.sqrt(a / sum(areas)) for a in areas]
    pad = 8.0 / N
    lo, hi = 0.05, 3.0
    for _ in range(40):
        mid = (lo + hi) / 2
        if _shelf_pack([r * mid for r in rel], pad):
            lo = mid
        else:
            hi = mid
    tiles = _shelf_pack([r * lo for r in rel], pad)
    maps = {"base_color": ((0.5, 0.5, 0.5, 1.0), True), "normal": ((0.5, 0.5, 1.0, 1.0), False),
            "occlusion_roughness_metallic": ((1.0, 0.6, 0.0, 1.0), False)}
    atlas = {k_: np.zeros((N, N, 4), dtype=np.float32) for k_ in maps}
    for k_, (dflt, _s) in maps.items():
        atlas[k_][:] = dflt
    inset = 2.0 / N
    for o, (tx, ty, ts), p, inf in zip(placed, tiles, spec["parts"], info):
        px = max(4, int(round(ts * N)))
        x0, y0 = int(round(tx * N)), int(round(ty * N))
        px = min(px, N - x0, N - y0)
        for k_, (dflt, _s) in maps.items():
            src = os.path.join(p["dir"], "textures", f"{k_}.png")
            atlas[k_][y0:y0 + px, x0:x0 + px] = _load_pixels(src, px, px, dflt)
        uvl = o.data.uv_layers.active
        if uvl is None:
            uvl = o.data.uv_layers.new(name="UVMap")
            warnings.append(f"{inf['name']} had no UV map: an empty one was added")
        uv = np.empty(len(uvl.data) * 2, dtype=np.float64); uvl.data.foreach_get("uv", uv); uv = uv.reshape(-1, 2)
        span = px / N - 2 * inset
        uv = np.clip(uv, 0.0, 1.0) * span + np.array([x0 / N + inset, y0 / N + inset])
        uvl.data.foreach_set("uv", uv.ravel())
        for extra in [l for l in o.data.uv_layers if l != uvl]:
            o.data.uv_layers.remove(extra)
        inf["atlas_tile"] = {"x": x0, "y": y0, "px": px, "texel_share": round((px * px) / (N * N), 4)}
    os.makedirs(os.path.join(out_dir, "textures"), exist_ok=True)
    imgs = {}
    for k_, (_d, srgb) in maps.items():
        imgs[k_] = _save_rgba(k_, atlas[k_], os.path.join(out_dir, "textures", f"{k_}.png"), srgb)
    textures = [{"file": f"textures/{k_}.png", "roles": [k_] if k_ != "occlusion_roughness_metallic" else ["occlusion", "roughness", "metallic"],
                 "size": [N, N], "bytes": os.path.getsize(os.path.join(out_dir, "textures", f"{k_}.png")),
                 "note": "atlas of the parts' own maps"} for k_ in maps]
    for i, ch in enumerate(("occlusion", "roughness", "metallic")):   # one channel per file too (Unreal and other engines)
        plane = np.repeat(atlas["occlusion_roughness_metallic"][:, :, i:i + 1], 3, axis=2)
        plane = np.concatenate([plane, np.ones((N, N, 1), dtype=np.float32)], axis=2)
        _save_rgba(ch, plane, os.path.join(out_dir, "textures", f"{ch}.png"), False)
        textures.append({"file": f"textures/{ch}.png", "roles": [ch], "size": [N, N], "bytes": os.path.getsize(os.path.join(out_dir, "textures", f"{ch}.png")),
                         "note": "separate map"})
    # one material for all parts. Every part arrives with its own "game_material", so free the name first: on 19 Nov 2026 the
    # assembled material came out as "game_material.014" and the Unity package (which looks for "game_material") had no textures
    for m in list(bpy.data.materials):
        if m.name.startswith("game_material"):
            m.name = "part_src_" + m.name
    mat = bpy.data.materials.new("game_material")
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    tb = nt.nodes.new("ShaderNodeTexImage"); tb.image = imgs["base_color"]
    nt.links.new(tb.outputs["Color"], bsdf.inputs["Base Color"])
    tn = nt.nodes.new("ShaderNodeTexImage"); tn.image = imgs["normal"]
    nm = nt.nodes.new("ShaderNodeNormalMap")
    nt.links.new(tn.outputs["Color"], nm.inputs["Color"]); nt.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])
    to = nt.nodes.new("ShaderNodeTexImage"); to.image = imgs["occlusion_roughness_metallic"]
    sep = nt.nodes.new("ShaderNodeSeparateColor")
    nt.links.new(to.outputs["Color"], sep.inputs["Color"])
    nt.links.new(sep.outputs["Green"], bsdf.inputs["Roughness"]); nt.links.new(sep.outputs["Blue"], bsdf.inputs["Metallic"])
    grp = bpy.data.node_groups.get("glTF Material Output") or bpy.data.node_groups.new("glTF Material Output", "ShaderNodeTree")
    if not any(getattr(s_, "name", "") == "Occlusion" and getattr(s_, "in_out", "INPUT") == "INPUT" for s_ in grp.interface.items_tree):
        grp.interface.new_socket(name="Occlusion", in_out="INPUT", socket_type="NodeSocketFloat")
    gnode = nt.nodes.new("ShaderNodeGroup"); gnode.node_tree = grp
    nt.links.new(sep.outputs["Red"], gnode.inputs["Occlusion"])
    nt.nodes.active = tb
    for o in placed:
        o.data.materials.clear()
        o.data.materials.append(mat)
        _smooth_all(o)
    names, taken = [], {name}
    for inf in info:
        s_ = slug(inf["name"]); b_, n_ = s_, 2
        while s_ in taken:
            s_ = f"{b_}_{n_}"; n_ += 1
        taken.add(s_); names.append(s_)
    root = build_hierarchy(name, placed, info, names)
    for o, inf in zip(placed, info):
        o["ge_display"] = inf["name"]
        if inf.get("label_name"):
            o["ge_label"] = inf["label_name"]
    root["ge_root_pivot"] = "bottom"
    bpy.context.view_layer.update()
    try:   # exact part check on the assembled parts before export (see run_retopo)
        iso_asm = part_isolation([o for o in placed if o.type == "MESH"])
    except Exception as e:  # noqa
        iso_asm = {"error": str(e)}
    rep = export_all(out_dir, name)
    rep["isolation"] = iso_asm
    topo = [topology_stats(o) for o in placed]
    rep["topology"] = {"faces": sum(x["faces"] for x in topo), "quads": sum(x["quads"] for x in topo),
                       "quad_ratio": round(sum(x["quads"] for x in topo) / max(sum(x["faces"] for x in topo), 1), 4),
                       "vertices": sum(x["vertices"] for x in topo), "game_triangles": sum(x["game_triangles"] for x in topo)}
    rep["textures"] = textures
    rep.update({"mode": "assemble", "assembly": {"parts": info, "contacts": contacts, "seated_features": seated, "atlas": N, "height_m": float(spec.get("height_m") or 1.0)},
                "warnings": warnings, "seconds": round(time.time() - t0, 1), "blender": bpy.app.version_string})
    emit(rep)


# ------------------------------------------------------------------ Export Studio
def _scene_counts(objs):
    mats = {s.material.name for o in objs if o.type == "MESH" for s in o.material_slots if s.material}
    ms = [o for o in objs if o.type == "MESH"]
    return {"objects": len(ms), "triangles": int(sum(_tri_count(o) for o in ms)), "vertices": int(sum(len(o.data.vertices) for o in ms)),
            "materials": len(mats)}


def _mesh_checks(parts):
    """Counted mesh problems per part (nothing is changed): open / non-manifold edges, loose vertices, zero-area faces, vertices at the
    same position, faces whose normal points into the part (flipped), and the transform (applied or not)."""
    out = []
    for o in parts:
        bm = bmesh.new(); bm.from_mesh(o.data)
        bm.verts.ensure_lookup_table(); bm.faces.ensure_lookup_table()
        size = max(o.dimensions) or 1.0
        boundary = sum(1 for e in bm.edges if e.is_boundary)
        nonman = sum(1 for e in bm.edges if not e.is_manifold and not e.is_boundary)
        loose = sum(1 for v in bm.verts if not v.link_edges)
        degen = sum(1 for f in bm.faces if f.calc_area() < (size * 1e-5) ** 2)
        co = np.array([v.co[:] for v in bm.verts]) if bm.verts else np.zeros((0, 3))
        q = np.round(co / (size * 1e-6)).astype(np.int64) if len(co) else co
        dup = int(len(q) - len(np.unique(q, axis=0))) if len(co) else 0
        # flipped: faces Blender's "Recalculate Outside" would turn round (winding inconsistent with the rest of the surface)
        bm2 = bm.copy()
        before = [f.normal.copy() for f in bm2.faces]
        bmesh.ops.recalc_face_normals(bm2, faces=bm2.faces[:])
        flipped = sum(1 for f, n0 in zip(bm2.faces, before) if f.normal.dot(n0) < 0)
        bm2.free()
        out.append({"part": o.name, "faces": len(bm.faces), "open_edges": boundary, "non_manifold_edges": nonman, "loose_vertices": loose,
                    "zero_area_faces": degen, "duplicate_vertices": dup, "flipped_faces": flipped,
                    "scale_applied": all(abs(s - 1) < 1e-4 for s in o.scale), "rotation_applied": all(abs(r) < 1e-5 for r in o.rotation_euler)})
        bm.free()
    return out


def _bake_ao(parts, size, out_png, samples=64):
    """Cycles ambient occlusion of the whole model (parts shade each other) into the parts' shared UV layout."""
    dev = _gpu_bake_device()
    sc = bpy.context.scene
    sc.cycles.samples = samples
    img = bpy.data.images.new("ao_bake", size, size, alpha=False)
    img.colorspace_settings.name = "Non-Color"
    added = []
    for m in {s.material for o in parts for s in o.material_slots if s.material}:
        m.use_nodes = True
        n = m.node_tree.nodes.new("ShaderNodeTexImage")
        n.image = img
        m.node_tree.nodes.active = n
        added.append((m, n))
    _select_only(parts, parts[0])
    bpy.ops.object.bake(type="AO", margin=16, use_clear=True)
    img.filepath_raw = out_png
    img.file_format = "PNG"
    img.save()
    for m, n in added:
        m.node_tree.nodes.remove(n)
    return dev


def _reimport(path):
    """Import an exported file into an empty scene and count what came back (the export's own check)."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    ext = os.path.splitext(path)[1].lower()
    if ext in (".glb", ".gltf"):
        bpy.ops.import_scene.gltf(filepath=path)
    elif ext == ".fbx":
        bpy.ops.import_scene.fbx(filepath=path)
    elif ext == ".obj":
        bpy.ops.wm.obj_import(filepath=path)
    elif ext in (".usd", ".usdc", ".usda"):
        bpy.ops.wm.usd_import(filepath=path)
    else:
        raise RuntimeError(f"no importer for {ext}")
    objs = list(bpy.context.scene.objects)
    c = _scene_counts(objs)
    ms = [o for o in objs if o.type == "MESH"]
    if ms:
        mn, mx = bbox(ms)
        c["size"] = [round(x, 4) for x in (mx - mn)]
    c["names"] = sorted(o.name for o in objs)[:40]
    return c


def run_export_pack(spec_path):
    """Export Studio: engine-ready files of a game model (its model.blend) for one target.
    spec: {blend, out_dir, name, engine_name, target: unity_urp|unity_hdrp|unreal5|none, formats: [fbx, glb, gltf, obj, usd],
           lods: [fractions for LOD1..LOD3], tex, bake_ao}"""
    import time
    t0 = time.time()
    spec = json.load(open(spec_path, encoding="utf-8"))
    out = spec["out_dir"]
    os.makedirs(out, exist_ok=True)
    name, en = spec["name"], spec["engine_name"]
    fracs = [float(f) for f in spec.get("lods") or []][:3]
    tex = int(spec.get("tex") or 2048)
    rep = {"files": {}, "lods": [], "validation": {}, "target": spec.get("target")}

    def open_model():
        bpy.ops.wm.open_mainfile(filepath=spec["blend"])
        root, parts = scene_parts()
        if not root or not parts:
            raise RuntimeError("model.blend has no model root with parts")
        for img in bpy.data.images:   # the chosen texture size for everything written from the scene (glTF / USD embed or copy them)
            try:
                if img.size[0] > tex:
                    img.scale(tex, tex)
            except Exception:
                pass
        return root, parts

    def lod_meshes(parts, base_name):
        j = joined_copy(parts, f"{base_name}_welded")
        lods = make_lods(j, base_name, tuple(fracs)) if fracs else []
        return j, lods

    def note(path):
        rep["files"][os.path.relpath(path, out).replace("\\", "/")] = os.path.getsize(path)

    root, parts = open_model()
    rep["lod0"] = _scene_counts(parts)
    rep["parts"] = [p.name for p in parts]
    rep["dimensions_m"] = [round(x, 4) for x in (bbox(parts)[1] - bbox(parts)[0])]
    rep["mesh_checks"] = _mesh_checks(parts)
    mn_, mx_ = bbox(parts)
    rep["pivot"] = {"origin_to_bottom_centre_m": [round(float((mn_.x + mx_.x) / 2), 4), round(float((mn_.y + mx_.y) / 2), 4), round(float(mn_.z), 4)]}
    if spec.get("bake_ao"):
        ao = os.path.join(out, "ao_bake.png")
        rep["ao"] = {"file": "ao_bake.png", "device": _bake_ao(parts, min(tex, 2048), ao), "size": min(tex, 2048)}
        note(ao)
    j, lods = lod_meshes(parts, name)
    base_tris = rep["lod0"]["triangles"]
    rep["lods"] = [{"level": 0, "triangles": base_tris, "vertices": rep["lod0"]["vertices"], "ratio": 1.0}] + \
        [{"level": i["level"], "triangles": i["triangles"], "vertices": len(o.data.vertices), "ratio": i["ratio"], "target_ratio": i["target_ratio"]} for o, i in lods]
    target = spec.get("target")
    # ---- Unity: the same FBX layout as every God's Eye Unity package, with the chosen LODs (the packager reads it from unity/<name>/)
    if target in ("unity_urp", "unity_hdrp"):
        ud = os.path.join(out, "unity", name)
        os.makedirs(ud, exist_ok=True)
        pieces, _vol = convex_pieces(lods[-1][0] if lods else j)
        hobjs = [hull_object(pts, f"UCX_{name}_{i:02d}")[0] for i, pts in enumerate(pieces)]
        croot = _link(bpy.data.objects.new(f"{name}_Collision", None))
        for o in hobjs:
            o.parent = croot
        groups = []
        for o, info in lods:
            o.name = o.data.name = f"{name}_mesh_L{info['level']}"
            g = _link(bpy.data.objects.new(f"{name}_LOD{info['level']}", None)); groups.append(g)
            o.parent = g
        root.name = f"{name}_LOD0"
        _export_fbx(os.path.join(ud, "model_unity.fbx"), [root] + parts + groups + [o for o, _ in lods] + [croot] + hobjs, embed=False, unity=True)
        root.name = name
        note(os.path.join(ud, "model_unity.fbx"))
        rep["collision_pieces"] = len(hobjs)
    # ---- Unreal Engine 5: SM_<Name>.fbx (all parts + UCX_ collision) and SM_<Name>_LOD<n>.fbx; front turned to +X (Unreal's forward)
    if target == "unreal5":
        root, parts = open_model()
        root.rotation_euler.z += math.radians(90)      # model front -Y -> +X
        bpy.context.view_layer.update()
        sm = f"SM_{en}"
        ud = os.path.join(out, "unreal")
        os.makedirs(ud, exist_ok=True)
        j, lods = lod_meshes(parts, sm)
        pieces, _vol = convex_pieces(lods[-1][0] if lods else j)
        # Unreal's FBX importer matches UCX_<mesh node name>_NN to a mesh node in the file (named after the asset, it was ignored:
        # no collision in testing), so the pieces are named after the first part; with Combine Meshes they belong to the whole mesh
        hobjs = [hull_object(pts, f"UCX_{parts[0].name}_{i:02d}")[0] for i, pts in enumerate(pieces)]
        root.name = sm
        _export_fbx(os.path.join(ud, f"{sm}.fbx"), [root] + parts + hobjs, embed=False)
        note(os.path.join(ud, f"{sm}.fbx"))
        for o, info in lods:
            o.name = o.data.name = f"{sm}_LOD{info['level']}"
            p = os.path.join(ud, f"{sm}_LOD{info['level']}.fbx")
            _export_fbx(p, [o], embed=False)
            note(p)
        rep["collision_pieces"] = len(hobjs)
        rep["unreal_mesh"] = sm
    # ---- general formats (the model as it is in model.blend, textures at the chosen size)
    fd = os.path.join(out, "formats")
    os.makedirs(fd, exist_ok=True)
    fmts = spec.get("formats") or []
    if fmts:
        root, parts = open_model()
        objs = [root] + parts
        for f in fmts:
            try:
                if f == "glb":
                    p = os.path.join(fd, f"{name}.glb"); _export_glb(p, objs)
                elif f == "gltf":
                    gd = os.path.join(fd, "gltf"); os.makedirs(gd, exist_ok=True)
                    p = os.path.join(gd, f"{name}.gltf"); _select(objs)
                    bpy.ops.export_scene.gltf(filepath=p, export_format="GLTF_SEPARATE", use_selection=True, export_materials="EXPORT")
                elif f == "fbx":
                    p = os.path.join(fd, f"{name}.fbx"); _export_fbx(p, objs, embed=True)
                elif f == "obj":
                    p = os.path.join(fd, f"{name}.obj"); _select(parts)
                    bpy.ops.wm.obj_export(filepath=p, export_selected_objects=True, export_materials=True, path_mode="COPY", export_triangulated_mesh=False)
                elif f == "usd":
                    p = os.path.join(fd, f"{name}.usdc"); _select(objs)
                    bpy.ops.wm.usd_export(filepath=p, selected_objects_only=True, export_materials=True)
                else:
                    continue
                note(p)
                rep.setdefault("formats", {})[f] = os.path.relpath(p, out).replace("\\", "/")
            except Exception as e:
                rep.setdefault("format_errors", {})[f] = f"{type(e).__name__}: {e}"
    # ---- re-import every model file written and count what came back
    checks = [r for r in rep["files"] if r.lower().endswith((".fbx", ".glb", ".gltf", ".obj", ".usdc"))]
    for rel in checks:
        try:
            rep["validation"][rel] = _reimport(os.path.join(out, rel))
        except Exception as e:
            rep["validation"][rel] = {"error": f"{type(e).__name__}: {e}"}
    rep.update({"seconds": round(time.time() - t0, 1), "warnings": warnings, "blender": bpy.app.version_string})
    emit(rep)



# ------------------------------------------------------------------ asset pipeline export (Batch 9)
PIPE_FBX = {   # the Anim Studio's engine presets (anim/blender_mocap.py), used for static and rigged assets alike
    "unity": dict(apply_unit_scale=True, apply_scale_options="FBX_SCALE_ALL", axis_forward="-Z", axis_up="Y", use_armature_deform_only=True,
                  bake_anim_simplify_factor=0.0),
    "unreal": dict(apply_unit_scale=True, apply_scale_options="FBX_SCALE_UNITS", axis_forward="-Z", axis_up="Y", use_armature_deform_only=True,
                   bake_anim_simplify_factor=0.0),
    "blender": dict(bake_anim_simplify_factor=1.0),
    "generic": dict(),
}
PIPE_FORMATS = ("glb", "gltf", "fbx", "obj", "stl", "usd", "blend")


def _op_kw(op, **kw):
    """Only the keyword arguments this Blender's operator knows (exporter options differ between versions)."""
    known = {p.identifier for p in op.get_rna_type().properties}
    return {k: v for k, v in kw.items() if k in known}


def _pe_drop_bone_shapes():
    shapes = {pb.custom_shape for a in bpy.context.scene.objects if a.type == "ARMATURE" for pb in a.pose.bones if pb.custom_shape}
    for s in shapes:
        bpy.data.objects.remove(s, do_unlink=True)


def _pe_stats():
    """What a scene holds, measured the same way for the source and every re-imported file (rest positions, not a posed frame)."""
    objs = list(bpy.context.scene.objects)
    ms = [o for o in objs if o.type == "MESH"]
    arms = [o for o in objs if o.type == "ARMATURE"]
    pts = []
    for o in ms:
        co = np.empty(len(o.data.vertices) * 3); o.data.vertices.foreach_get("co", co)
        if len(co):
            mw = np.array(o.matrix_world)
            pts.append(co.reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3])
    P = np.concatenate(pts) if pts else np.zeros((0, 3))
    mats = sorted({s.material.name for o in ms for s in o.material_slots if s.material})
    imgs = set()
    for o in ms:
        for s in o.material_slots:
            m = s.material
            if m and m.use_nodes:
                imgs |= {n.image.name for n in m.node_tree.nodes if n.type == "TEX_IMAGE" and n.image}
    bones = sorted({b.name for a in arms for b in a.data.bones})
    clips = [{"name": a.name, "frames": int(round(a.frame_range[1] - a.frame_range[0])) + 1} for a in bpy.data.actions
             if a.frame_range[1] > a.frame_range[0]]
    return {"meshes": len(ms), "triangles": int(sum(_tri_count(o) for o in ms)), "vertices": int(sum(len(o.data.vertices) for o in ms)),
            "size_m": [round(float(x), 5) for x in (P.max(0) - P.min(0))] if len(P) else [0, 0, 0], "materials": len(mats),
            "material_names": mats[:20], "images": len(imgs), "bones": len(bones), "bone_names": bones[:300], "armatures": len(arms),
            "skinned_meshes": sum(1 for o in ms if any(m.type == "ARMATURE" for m in o.modifiers)), "clips": clips[:50]}


def _pe_write(fmt, path, preset, has_arm, has_anim):
    bpy.ops.object.select_all(action="SELECT")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if fmt in ("glb", "gltf"):
        op = bpy.ops.export_scene.gltf
        op(**_op_kw(op, filepath=path, export_format="GLB" if fmt == "glb" else "GLTF_SEPARATE", use_selection=False, export_animations=has_anim,
                    export_skins=has_arm, export_yup=True, export_materials="EXPORT", export_image_format="AUTO", export_texcoords=True,
                    export_normals=True))
    elif fmt == "fbx":
        kw = dict(filepath=path, use_selection=False, object_types={"ARMATURE", "MESH", "EMPTY"}, mesh_smooth_type="FACE", add_leaf_bones=False,
                  bake_anim=has_anim, bake_anim_use_all_actions=True, bake_anim_use_nla_strips=False, path_mode="COPY", embed_textures=True)
        kw.update(PIPE_FBX.get(preset, PIPE_FBX["generic"]))
        if preset == "unity" and not has_arm:     # static: the axis change baked into the data, so Unity shows no -90 degree root rotation
            kw["bake_space_transform"] = True
        bpy.ops.export_scene.fbx(**kw)
    elif fmt == "obj":
        # textures that exist only inside the imported GLB have no file for the MTL to point at: write them next to the OBJ first
        tdir = os.path.join(os.path.dirname(path), "textures")
        os.makedirs(tdir, exist_ok=True)
        for img in {n.image for o in meshes() for s in o.material_slots if s.material and s.material.use_nodes
                    for n in s.material.node_tree.nodes if n.type == "TEX_IMAGE" and n.image}:
            if img.packed_file or not os.path.isfile(bpy.path.abspath(img.filepath or "")):
                safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in img.name)[:60] or "texture"
                img.filepath_raw = os.path.join(tdir, safe + ".png")
                img.file_format = "PNG"
                img.save()
                if img.packed_file:
                    img.unpack(method="REMOVE")
        op = bpy.ops.wm.obj_export
        op(**_op_kw(op, filepath=path, export_selected_objects=False, apply_modifiers=False, export_materials=True, path_mode="RELATIVE",
                    export_triangulated_mesh=False))
    elif fmt == "stl":                            # 3D print: millimetres, the rest pose
        op = bpy.ops.wm.stl_export
        op(**_op_kw(op, filepath=path, export_selected_objects=False, apply_modifiers=False, global_scale=1000.0, ascii_format=False))
    elif fmt == "usd":
        op = bpy.ops.wm.usd_export
        op(**_op_kw(op, filepath=path, selected_objects_only=False, export_materials=True, export_textures=True, export_animation=has_anim,
                    export_armatures=has_arm, export_skins=has_arm))
    elif fmt == "blend":
        try:
            bpy.ops.file.pack_all()
        except RuntimeError as e:
            warnings.append(f"packing textures into the .blend: {e}")
        bpy.ops.wm.save_as_mainfile(filepath=path, copy=True, compress=True)
    else:
        raise ValueError(f"unknown format {fmt}")


def _pe_reimport(path, fmt):
    reset()
    if fmt in ("glb", "gltf"):
        bpy.ops.import_scene.gltf(filepath=path)
    elif fmt == "fbx":
        bpy.ops.import_scene.fbx(filepath=path)
    elif fmt == "obj":
        bpy.ops.wm.obj_import(filepath=path)
    elif fmt == "stl":
        op = bpy.ops.wm.stl_import
        op(**_op_kw(op, filepath=path, global_scale=0.001))           # back from millimetres
    elif fmt == "usd":
        bpy.ops.wm.usd_import(filepath=path)
    elif fmt == "blend":
        bpy.ops.wm.open_mainfile(filepath=path)
    _pe_drop_bone_shapes()
    return _pe_stats()


def run_pipeline_export(spec_path):
    """The pipeline's export stage: the approved asset (animation file, else rig, else textured mesh, else mesh) written in the chosen
    formats with an engine preset, then every file imported again and measured the same way as the source (Test G: size, triangles,
    materials, maps, skeleton, clips). spec: src, materials_from, out_dir, name, formats, preset, static, studio_blend."""
    import time
    t0 = time.time()
    spec = json.load(open(spec_path, encoding="utf-8"))
    out, name, preset = spec["out_dir"], spec["name"], spec.get("preset") or "generic"
    os.makedirs(out, exist_ok=True)
    rep = {"mode": "pipeline_export", "preset": preset, "files": {}, "reimport": {}, "errors": {}}
    reset()
    mats_from = None
    if spec.get("materials_from"):
        bpy.ops.import_scene.gltf(filepath=spec["materials_from"])
        _pe_drop_bone_shapes()
        mobjs = meshes()
        mats_from = ([s.material for o in mobjs for s in o.material_slots if s.material], int(sum(_tri_count(o) for o in mobjs)))
        for m in mats_from[0]:
            m.use_fake_user = True
        for o in list(bpy.context.scene.objects):
            bpy.data.objects.remove(o, do_unlink=True)
    bpy.ops.import_scene.gltf(filepath=spec["src"])
    _pe_drop_bone_shapes()
    ms = meshes()
    if mats_from:
        mats, tris = mats_from
        here = int(sum(_tri_count(o) for o in ms))
        if mats and here == tris:
            for o in ms:
                o.data.materials.clear()
                o.data.materials.append(mats[0])
            rep["materials_from"] = {"file": os.path.basename(spec["materials_from"]), "material": mats[0].name}
        else:
            warnings.append(f"the current texture set was not applied: its mesh has {tris:,} triangles, the export source {here:,}")
    arms = [o for o in bpy.context.scene.objects if o.type == "ARMATURE"]
    if spec.get("static") and arms:                # a static copy of a rigged asset: the rest pose, no skeleton, no clips
        for o in ms:
            mw = o.matrix_world.copy()
            for m in [m for m in o.modifiers if m.type == "ARMATURE"]:
                o.modifiers.remove(m)
            o.parent = None
            o.matrix_world = mw
            o.vertex_groups.clear()
        for a in arms:
            bpy.data.objects.remove(a, do_unlink=True)
        for act in list(bpy.data.actions):
            bpy.data.actions.remove(act)
        for o in [o for o in bpy.context.scene.objects if o.type == "EMPTY"]:
            bpy.data.objects.remove(o, do_unlink=True)
        arms = []
        rep["made_static"] = True
    has_arm, has_anim = bool(arms), bool(arms) and any(a.frame_range[1] > a.frame_range[0] for a in bpy.data.actions)
    if arms:                                        # measured and written from the clips' first frame
        bpy.context.scene.frame_set(int(min((a.frame_range[0] for a in bpy.data.actions), default=1)))
    rep["source"] = _pe_stats()
    rep["rigged"], rep["animated"] = has_arm, has_anim
    paths = {"glb": f"{name}.glb", "gltf": f"gltf/{name}.gltf", "fbx": f"{name}.fbx", "obj": f"obj/{name}.obj", "stl": f"{name}_mm.stl",
             "usd": f"usd/{name}.usdc", "blend": f"{name}.blend"}
    written = []
    for fmt in [f for f in spec.get("formats") or [] if f in PIPE_FORMATS and f != "blend"] + (["blend"] if "blend" in (spec.get("formats") or []) else []):
        p = os.path.join(out, paths[fmt])
        try:
            _pe_write(fmt, p, preset, has_arm, has_anim)
            rep["files"][fmt] = paths[fmt]
            written.append((fmt, p))
        except Exception as e:  # noqa
            rep["errors"][fmt] = f"{type(e).__name__}: {e}"[:400]
    if spec.get("studio_blend") and not has_arm:
        # the Export Studio's model.blend: one root object marked ge_root, the parts under it in order (process.py scene_parts)
        # the Unity package maps the model's material by the library's name, "game_material", to its own URP / HDRP material
        # (unitypkg.model_meta externalObjects); a pipeline texture set's material is called pipeline_texture (seen 23 Nov 2026: Unity
        # imported it as a Standard material with no textures)
        used = []
        for o in meshes():
            for s in o.material_slots:
                if s.material and s.material not in used:
                    used.append(s.material)
        if used:
            used[0].name = "game_material"
            if len(used) > 1:
                warnings.append(f"the engine package maps one material; {len(used) - 1} other material(s) keep their own names")
        root = _link(bpy.data.objects.new(name, None))
        root["ge_root"] = True
        for i, o in enumerate(sorted(meshes(), key=lambda o: o.name)):
            mw = o.matrix_world.copy()
            o.parent = root
            o.matrix_world = mw
            o["ge_index"] = i
        try:
            bpy.ops.file.pack_all()
        except RuntimeError:
            pass
        os.makedirs(os.path.dirname(spec["studio_blend"]), exist_ok=True)
        bpy.ops.wm.save_as_mainfile(filepath=spec["studio_blend"], copy=True)
        rep["studio_blend"] = spec["studio_blend"]
    for fmt, p in written:
        try:
            rep["reimport"][fmt] = _pe_reimport(p, fmt)
        except Exception as e:  # noqa
            rep["reimport"][fmt] = {"error": f"{type(e).__name__}: {e}"[:400]}
    for fmt, rel in rep["files"].items():
        top = os.path.join(out, os.path.dirname(rel)) if "/" in rel else os.path.join(out, rel)
        if os.path.isdir(top):
            rep.setdefault("bytes", {})[fmt] = sum(os.path.getsize(os.path.join(dp, f)) for dp, _, fs in os.walk(top) for f in fs)
        else:
            rep.setdefault("bytes", {})[fmt] = os.path.getsize(top)
    rep.update({"seconds": round(time.time() - t0, 1), "warnings": warnings, "blender": bpy.app.version_string})
    emit(rep)


# ------------------------------------------------------------------ character segmentation along the skeleton (closing regression Test B)
BODY_PARTS = ["torso", "head", "left_arm", "right_arm", "left_leg", "right_leg"]


def _face_components(bm, faces):
    """Connected groups of the given faces (through shared edges whose both faces are in the set)."""
    fset = set(faces)
    seen, comps = set(), []
    for f in faces:
        if f in seen:
            continue
        stack, comp = [f], []
        seen.add(f)
        while stack:
            g = stack.pop()
            comp.append(g)
            for e in g.edges:
                for h in e.link_faces:
                    if h is not g and h in fset and h not in seen:
                        seen.add(h)
                        stack.append(h)
        comps.append(comp)
    return comps


def _seg_dist(p, a, b):
    ab = b - a
    t = 0.0 if ab.length_squared < 1e-12 else max(0.0, min(1.0, (p - a).dot(ab) / ab.length_squared))
    return (p - (a + ab * t)).length


def run_segment_body(src, out_dir, cfg_path):
    """A biped character cut along its own skeleton (the rig check's landmarks and joints, anim/blender_autorig.py): the head at the neck,
    each arm at its shoulder joint, each leg at the hip, every cut a plane across that limb only (inside a capsule around the limb's
    bones, so a cape or a coat hanging nearby is not sliced off with it), then capped flat. Parts: head, torso, left / right arm, left /
    right leg (the character's own left). The volume watershed cut characters at narrow necks only (regression Test B, 23 Nov 2026:
    parts crossing 5.5-7.1 %, most open, the head inside the torso, both arms one part)."""
    import time
    t0 = time.time()
    cfg = json.load(open(cfg_path, encoding="utf-8"))
    os.makedirs(out_dir, exist_ok=True)
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app", "anim"))
    import blender_autorig as BA
    reset()
    import_glb(src)
    o = _one_object()
    bm = bmesh.new(); bm.from_mesh(o.data)
    size = float(max(o.dimensions)) or 1.0
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=size * 1e-6)      # seams split by the GLB: one surface for connectivity
    bm.to_mesh(o.data); bm.free(); o.data.update()
    V, T = BA.mesh_arrays([o])
    check, L = BA.landmarks(V, T)
    if not (check["legs_found"] and check["arms_found"]):
        raise RuntimeError("not a biped in a T- or A-pose (" + "; ".join(check["reasons"]) + "): use the volume segmentation")
    J = BA.joints(V, L)
    H, cx = L["H"], L["cx"]
    left_sgn = 1.0 if L["facing"] == "-Y" else -1.0                     # the character's left is +X when it faces -Y
    rep = {"mode": "segment_body", "cue": "skeleton: each limb cut at its root joint (rig check landmarks), caps flat", "rig_check": check,
           "joints": {k: [round(c, 4) for c in v] for k, v in J.items()}}
    arm_r = max(1.6 * max(a["thickness_m"] for a in L["arms"].values()), 0.04 * H)
    limbs = [("head", [J["Neck"], J["Head"], J["HeadTop_End"]], J["Neck"].lerp(J["Head"], 0.55), (J["HeadTop_End"] - J["Neck"]).normalized(),
              J["HeadTop_End"], 0.16 * H, 0.0)]
    for side, sgn in (("left", left_sgn), ("right", -left_sgn)):
        S = "Left" if side == "left" else "Right"
        if f"{S}Arm" in J:
            limbs.append((f"{side}_arm", [J[f"{S}Arm"], J[f"{S}ForeArm"], J[f"{S}Hand"], J[f"{S}HandTip_End"]], J[f"{S}Arm"],
                          (J[f"{S}ForeArm"] - J[f"{S}Arm"]).normalized(), J[f"{S}HandTip_End"], arm_r, sgn))
        if f"{S}UpLeg" in J:
            limbs.append((f"{side}_leg", [J[f"{S}UpLeg"], J[f"{S}Leg"], J[f"{S}Foot"], J[f"{S}Toe_End"]],
                          Vector((J[f"{S}UpLeg"].x, J[f"{S}UpLeg"].y, L["crotch_z"])), (J[f"{S}Leg"] - J[f"{S}UpLeg"]).normalized(),
                          J[f"{S}Foot"], 0.14 * H, sgn))
    label = {}                                                          # face index -> part index (torso when absent)
    cuts = {}
    for name, chain, pco, pno, end, rad, sgn in limbs:
        bm = bmesh.new(); bm.from_mesh(o.data)
        bm.faces.ensure_lookup_table()

        def near(f, r=rad):
            c = f.calc_center_median()
            return min(_seg_dist(c, chain[i], chain[i + 1]) for i in range(len(chain) - 1)) <= r and \
                (sgn == 0 or (c.x - cx) * sgn > 0)
        before = len(bm.faces)
        region = [f for f in bm.faces if f.index not in label and near(f, rad * 1.15)]
        geom = list({v for f in region for v in f.verts}) + list({e for f in region for e in f.edges}) + region
        if region:
            bmesh.ops.bisect_plane(bm, geom=geom, plane_co=pco, plane_no=pno)
        bm.faces.index_update()                     # new faces from the cut get the indices to_mesh will give them (appended)
        bm.faces.ensure_lookup_table()
        # faces made by the bisect keep the old labels of the faces they came from (bisect splits faces in place, new ones at the end)
        bm.to_mesh(o.data); o.data.update()
        bm.faces.ensure_lookup_table()
        cand = [f for f in bm.faces if f.index not in label and near(f) and (f.calc_center_median() - pco).dot(pno) > 0]
        comps = _face_components(bm, cand)
        if not comps:
            warnings.append(f"{name}: nothing found beyond its root joint")
            bm.free()
            continue
        best = min(comps, key=lambda cmp: min((f.calc_center_median() - end).length for f in cmp))
        idx = BODY_PARTS.index(name)
        for f in best:
            label[f.index] = idx
        cuts[name] = {"faces": len(best), "cut_at": [round(c, 4) for c in pco], "normal": [round(c, 3) for c in pno],
                      "faces_added_by_cut": len(bm.faces) - before, "other_pieces_left_with_torso": len(comps) - 1}
        bm.free()
    rep["cuts"] = cuts
    m = o.data
    comp = np.array([label.get(i, 0) for i in range(len(m.polygons))], dtype=np.int64)
    present = sorted(set(comp.tolist()))
    remap = {old: new for new, old in enumerate(present)}
    comp = np.array([remap[c] for c in comp], dtype=np.int64)
    names = [BODY_PARTS[old] for old in present]
    ls, lt, area, pid, li = _poly_loops(m)
    total_area = float(area.sum())
    pieces = split_parts(o, comp, len(present))
    before = {}
    for i, pc in enumerate(pieces):
        pc.name = names[i]; pc.data.name = names[i]
        bmx = bmesh.new(); bmx.from_mesh(pc.data); before[pc.name] = sum(f.calc_area() for f in bmx.faces); bmx.free()
    nfaces = {pc.name: len(pc.data.polygons) for pc in pieces}
    caps = _cap_cuts(pieces) if cfg.get("cap", True) else {}
    for pc in pieces:
        _tag_caps(pc, nfaces[pc.name])
    info = [{"label_name": names[i]} for i in range(len(pieces))]
    root = build_hierarchy("parts", pieces, info, [pc.name for pc in pieces])
    rep["parts"] = _part_measures(pieces)
    for p in rep["parts"]:
        p["caps"] = caps.get(p["name"])
        p["area_share"] = round(before.get(p["name"], 0) / total_area, 4) if total_area else 0.0
    rep["surface_area_m2"] = {"input": round(total_area, 6), "parts_without_caps": round(sum(before.values()), 6)}
    rep["granularity"] = "character"
    try:
        rep["sheet"] = render_parts_sheet(pieces, out_dir)
    except Exception as e:  # noqa
        warnings.append(f"parts sheet not rendered: {e}")
    _export_parts(root, pieces, out_dir)
    rep["seconds"] = round(time.time() - t0, 1)
    rep["warnings"] = warnings
    emit(rep)

# camera position (direction from the model centre) and image-up for the six reference views; the model's front faces -Y
# (as preview_front). They match the 3D Reference Studio's view pictures: left = camera at the object's left (+X) with its front
# pointing image-left, top = looking down with the front at the image bottom, bottom = looking up with the front at the image top.
SIL_VIEWS = {"front": ((0, -1, 0), (0, 0, 1)), "back": ((0, 1, 0), (0, 0, 1)), "left": ((1, 0, 0), (0, 0, 1)),
             "right": ((-1, 0, 0), (0, 0, 1)), "top": ((0, 0, 1), (0, 1, 0)), "bottom": ((0, 0, -1), (0, -1, 0))}


def run_silhouettes(glb, out_dir, res=512, yaw=0.0, scan=0):
    """White-on-black orthographic outlines of the model from the six reference directions (for the reference comparison).
    yaw: turn the model this many degrees about the up axis first. scan > 0: instead, write only the FRONT outline for the model
    turned by every (360 / scan) degrees (scan_<deg>.png): a model built from a three-quarter picture faces the picture's camera,
    not its own front, so the comparison first finds the turn that matches the views best."""
    reset()
    import_glb(glb)
    objs = meshes()
    if not objs:
        raise RuntimeError("no mesh in the model")
    mn0, mx0 = bbox(objs)
    pivot = bpy.data.objects.new("sil_pivot", None)
    bpy.context.scene.collection.objects.link(pivot)
    pivot.location = (mn0 + mx0) / 2
    bpy.context.view_layer.update()
    for o in [o for o in bpy.context.scene.objects if o.parent is None and o is not pivot]:
        mw = o.matrix_world.copy()
        o.parent = pivot
        o.matrix_world = mw
    pivot.rotation_euler = (0, 0, math.radians(float(yaw)))
    bpy.context.view_layer.update()
    sc = bpy.context.scene
    sc.render.engine = "BLENDER_WORKBENCH"
    sh = sc.display.shading
    sh.light = "FLAT"
    sh.color_type = "SINGLE"
    sh.single_color = (1.0, 1.0, 1.0)
    sh.background_type = "VIEWPORT"
    sh.background_color = (0.0, 0.0, 0.0)
    sh.show_object_outline = False
    sh.show_cavity = False
    sc.render.film_transparent = False
    try:
        sc.view_settings.view_transform = "Standard"
    except TypeError:
        pass
    sc.render.image_settings.color_mode = "BW"
    sc.render.resolution_x = sc.render.resolution_y = int(res)
    sc.display.render_aa = "8"
    mn, mx = bbox(objs)
    c = (mn + mx) / 2
    size = (mx0 - mn0).length          # the bounding sphere: the model fits the frame at every turn
    cam = bpy.data.objects.new("sil_cam", bpy.data.cameras.new("sil_cam")); sc.collection.objects.link(cam)
    cam.data.type = "ORTHO"
    cam.data.ortho_scale = size * 1.05
    cam.data.clip_end = size * 20
    sc.camera = cam

    frames = {}

    def shoot(view, path):
        d, up = (Vector(x) for x in SIL_VIEWS[view])
        cam.location = c + d * size * 3
        z = d.normalized()                 # camera looks along -Z, so its +Z points back toward the camera position
        x = up.cross(z).normalized()
        y = z.cross(x)
        cam.matrix_world = Matrix((
            (x.x, y.x, z.x, cam.location.x), (x.y, y.y, z.y, cam.location.y), (x.z, y.z, z.z, cam.location.z), (0, 0, 0, 1)))
        # the turned model's bounding box corners -> pixels (orthographic: offset along the camera's x / y axes)
        corners = [Vector((a, b, e)) for a in (mn.x, mx.x) for b in (mn.y, mx.y) for e in (mn.z, mx.z)]
        px = [((p - c).dot(x) / cam.data.ortho_scale + 0.5) * res for p in corners]
        py = [(0.5 - (p - c).dot(y) / cam.data.ortho_scale) * res for p in corners]
        frames[view] = [round(min(px), 2), round(min(py), 2), round(max(px), 2), round(max(py), 2)]
        sc.render.filepath = path
        bpy.ops.render.render(write_still=True)
        return path

    out = {}
    if int(scan) > 0:
        step = 360.0 / int(scan)
        for k in range(int(scan)):
            a = k * step
            pivot.rotation_euler = (0, 0, math.radians(a))
            bpy.context.view_layer.update()
            out[str(round(a, 2))] = shoot("front", os.path.join(out_dir, f"scan_{round(a)}.png"))
        emit({"scan": out})
        return
    for v in SIL_VIEWS:
        out[v] = shoot(v, os.path.join(out_dir, f"sil_{v}.png"))
    # the same six cameras again, now with the model's own texture colours, unlit (FLAT) on a transparent background: the colour
    # fidelity check compares them with the view pictures (app/fidelity.py)
    colours = {}
    try:
        activate_base_colour_nodes(objs)       # the base colour, not whichever map node is active
        sh.color_type = "TEXTURE"
        sc.render.film_transparent = True
        sc.render.image_settings.color_mode = "RGBA"
        for v in SIL_VIEWS:
            colours[v] = shoot(v, os.path.join(out_dir, f"colour_{v}.png"))
    except Exception as e:  # noqa: the outline comparison does not depend on it
        warnings.append(f"colour views not rendered: {e}")
    emit({"silhouettes": out, "colours": colours, "frames": frames, "yaw": float(yaw),
          "size_m": [round((mx0 - mn0).x, 4), round((mx0 - mn0).y, 4), round((mx0 - mn0).z, 4)]})


def run_wire(glb, out_png, res, style="wire"):
    reset()
    if glb.lower().endswith(".obj"):  # the game mesh: OBJ keeps the quads, GLB would show triangles
        bpy.ops.wm.obj_import(filepath=glb)
    else:
        import_glb(glb)
    render_preview(meshes(), out_png, res, style)
    emit({"png": out_png, "style": style})


def run_carve(glb, spec_path, out_glb):
    """Six-view silhouette carving (visual hull): remove the generated faces that fall outside the approved views' outlines.
    spec: {"yaw": deg, "max_view_share": 0.25, "views": {view: {"mask": png (white = object, already dilated), "box": [x0, y0, x1, y1],
    "size": [w, h]}}}. Each view's mask is placed on the model the same way the comparison places it: side views by height at the
    bottom centre, top / bottom views by width at the centre, all inside the model's whole bounding box seen from that side.
    A view that would remove more than max_view_share of the surface is treated as inconsistent with the model and skipped."""
    spec = json.load(open(spec_path, encoding="utf-8"))
    reset()
    import_glb(glb)
    objs = meshes()
    if not objs:
        raise RuntimeError("no mesh in the model")
    _select_only(objs, objs[0])
    if len(objs) > 1:
        bpy.ops.object.join()
    o = bpy.context.view_layer.objects.active
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    me = o.data
    n = len(me.polygons)
    cen = np.empty(n * 3, dtype=np.float64); me.polygons.foreach_get("center", cen); cen = cen.reshape(-1, 3)
    area = np.empty(n, dtype=np.float64); me.polygons.foreach_get("area", area)
    co = np.empty(len(me.vertices) * 3, dtype=np.float64); me.vertices.foreach_get("co", co); co = co.reshape(-1, 3)
    mn, mx = co.min(axis=0), co.max(axis=0)
    c = (mn + mx) / 2
    a = math.radians(float(spec.get("yaw", 0.0)))
    R = np.array([[math.cos(a), -math.sin(a), 0], [math.sin(a), math.cos(a), 0], [0, 0, 1]])
    pts = (cen - c) @ R.T                               # the model turned like the comparison turns it
    corners = (co - c) @ R.T                            # frame = extent of the TURNED model (as run_silhouettes frames it)
    outside_any = np.zeros(n, dtype=bool)
    report = {"faces": n, "views": {}}
    for view, vs in (spec.get("views") or {}).items():
        d, up = (np.array(v, dtype=np.float64) for v in SIL_VIEWS[view])
        z = d / np.linalg.norm(d)
        x = np.cross(up, z); x /= np.linalg.norm(x)
        y = np.cross(z, x)
        u, w = pts @ x, pts @ y
        cu, cw = corners @ x, corners @ y
        umin, umax, wmin, wmax = cu.min(), cu.max(), cw.min(), cw.max()
        x0, y0, x1, y1 = vs["box"]
        W, H = vs["size"]
        if view in ("top", "bottom"):
            sc = (x1 - x0) / max(umax - umin, 1e-9)
            px = (x0 + x1) / 2 + (u - (umin + umax) / 2) * sc
            py = (y0 + y1) / 2 - (w - (wmin + wmax) / 2) * sc
        else:
            sc = (y1 - y0) / max(wmax - wmin, 1e-9)
            px = (x0 + x1) / 2 + (u - (umin + umax) / 2) * sc
            py = y1 - (w - wmin) * sc
        img = bpy.data.images.load(vs["mask"])
        iw, ih = img.size
        pix = np.empty(iw * ih * img.channels, dtype=np.float32); img.pixels.foreach_get(pix)
        m = pix.reshape(ih, iw, img.channels)[::-1, :, 0] > 0.5      # Blender stores rows bottom-up
        ix = np.clip(np.round(px * iw / W).astype(np.int64), -1, iw)
        iy = np.clip(np.round(py * ih / H).astype(np.int64), -1, ih)
        inside_img = (ix >= 0) & (ix < iw) & (iy >= 0) & (iy < ih)
        hit = np.zeros(n, dtype=bool)
        hit[inside_img] = m[iy[inside_img], ix[inside_img]]
        out_v = ~hit
        share = float(area[out_v].sum() / max(area.sum(), 1e-12))
        used = share <= float(spec.get("max_view_share", 0.25))
        report["views"][view] = {"outside_area_share": round(share, 4), "used": used}
        if used:
            outside_any |= out_v
        bpy.data.images.remove(img)
    removed = float(area[outside_any].sum() / max(area.sum(), 1e-12))
    report.update(removed_faces=int(outside_any.sum()), removed_area_share=round(removed, 4))
    if outside_any.any():
        bm = bmesh.new(); bm.from_mesh(me); bm.faces.ensure_lookup_table()
        bmesh.ops.delete(bm, geom=[bm.faces[i] for i in np.nonzero(outside_any)[0]], context="FACES")
        loose = [v for v in bm.verts if not v.link_faces]
        bmesh.ops.delete(bm, geom=loose, context="VERTS")
        bm.to_mesh(me); bm.free(); me.update()
    _select_only([o], o)
    bpy.ops.export_scene.gltf(filepath=out_glb, export_format="GLB", use_selection=True)
    report["glb"] = out_glb
    emit(report)


# ------------------------------------------------------------------ pipeline segmentation (Batch 5, 22 Nov 2026)
# k = thickness classes; min_share = smallest part (share of the surface); max_parts. Tripo's levels: simple 3-6, balanced 6-15, detailed 15+.
SEG_LEVELS = {"simple": {"k": 3, "min_share": 0.03, "max_parts": 6},
              "balanced": {"k": 5, "min_share": 0.01, "max_parts": 15},
              "detailed": {"k": 8, "min_share": 0.004, "max_parts": 30}}


def _sdf(o, size):
    """Shape diameter of every face (Shapira et al. 2008): rays into the volume in a 60-degree cone around the inward normal, the median
    of the distances that agree. A part has one thickness; it changes where parts meet (a neck, a handle's root), so cutting by it gives
    volumes, not surface patches (22 Nov 2026: cutting by texture colour gave 15 'parts' on a plain stone pillar, half of each part a cap)."""
    from mathutils.bvhtree import BVHTree
    m = o.data
    tree = BVHTree.FromPolygons([v.co for v in m.vertices], [tuple(p.vertices) for p in m.polygons])
    n = len(m.polygons)
    nor = np.empty(n * 3); m.polygons.foreach_get("normal", nor); nor = nor.reshape(-1, 3)
    cen = np.empty(n * 3); m.polygons.foreach_get("center", cen); cen = cen.reshape(-1, 3)
    out = np.full(n, np.nan)
    eps = size * 1e-4
    tilts = [(0.0, 0.0)] + [(math.radians(30), a) for a in (0, 2.1, 4.2)] + [(math.radians(55), a) for a in (1.05, 3.15, 5.25)]
    for i in range(n):
        nv = Vector(nor[i])
        if nv.length < 0.5:
            continue
        d0 = -nv
        t = d0.orthogonal().normalized(); b = d0.cross(t)
        c = Vector(cen[i]) - nv * eps
        ds = []
        for ang, az in tilts:
            dv = (d0 * math.cos(ang) + (t * math.cos(az) + b * math.sin(az)) * math.sin(ang)).normalized()
            loc, hn, _, dist = tree.ray_cast(c, dv, size)
            if loc is not None and hn.dot(dv) > 0:          # met the far side of the volume (facing away from the ray)
                ds.append(dist)
        if ds:
            ds.sort()
            med = ds[len(ds) // 2]
            keep = [x for x in ds if abs(x - med) <= max(0.5 * med, eps)]
            out[i] = keep[len(keep) // 2]
    return out


def _labels_to_regions(m, lab, min_share, max_parts):
    """Connected regions of one label; regions under min_share of the surface join the neighbour they share most edges with (the
    threshold grows until at most max_parts remain). Returns face -> region, largest first."""
    n = len(m.polygons)
    ls, lt, area, pid, li = _poly_loops(m)
    a, b = _face_pairs(m, pid, li)
    total = max(float(area.sum()), 1e-12)
    thr = min_share
    for _ in range(80):
        comp, k = _components(n, a, b, lab)
        carea = np.bincount(comp, weights=area, minlength=k)
        clab = np.arange(k)
        small = carea < thr * total
        ca, cb = comp[a], comp[b]
        cross = ca != cb
        nb = {}
        for s_, d_ in zip(np.concatenate([ca[cross], cb[cross]]).tolist(), np.concatenate([cb[cross], ca[cross]]).tolist()):
            if small[s_]:
                row = nb.setdefault(s_, {})
                row[d_] = row.get(d_, 0) + 1
        if nb:
            for c in sorted(nb, key=lambda c: carea[c]):
                clab[c] = max(nb[c].items(), key=lambda kv: (kv[1], carea[kv[0]]))[0]
            for _r in range(k):                              # follow chains of merges to their end
                nxt = clab[clab]
                if (nxt == clab).all():
                    break
                clab = nxt
            lab = clab[comp]
            continue
        if int((~small).sum()) <= max_parts:
            lab = comp
            break
        thr *= 1.6
        lab = comp
    # small shells that touch nothing (a grille's separate wires): join the nearest large region (by centre)
    comp, k = _components(n, a, b, lab)
    carea = np.bincount(comp, weights=area, minlength=k)
    small = carea < thr * total
    if small.any() and (~small).any():
        cen = np.empty(n * 3); m.polygons.foreach_get("center", cen); cen = cen.reshape(-1, 3)
        csum = np.zeros((k, 3)); np.add.at(csum, comp, cen * area[:, None])
        ccen = csum / np.maximum(carea, 1e-12)[:, None]
        big = np.nonzero(~small)[0]
        target = np.arange(k)
        for c in np.nonzero(small)[0]:
            target[c] = big[int(np.argmin(((ccen[big] - ccen[c]) ** 2).sum(1)))]
        lab = target[comp]
    ids, lab = np.unique(lab, return_inverse=True)
    k = len(ids)
    carea = np.bincount(lab, weights=area, minlength=k)
    order = np.argsort(-carea)
    remap = np.empty(k, dtype=np.int64); remap[order] = np.arange(k)
    return remap[lab]


def _clean_transferred(m, comp, min_share):
    """One pass on the full mesh after labels came from the reduced copy: islands under half the smallest part size take the label they
    border most, or the nearest large part's when they touch nothing."""
    n = len(m.polygons)
    ls, lt, area, pid, li = _poly_loops(m)
    a, b = _face_pairs(m, pid, li)
    total = max(float(area.sum()), 1e-12)
    isl, k = _components(n, a, b, comp)
    iarea = np.bincount(isl, weights=area, minlength=k)
    ilab = np.zeros(k, dtype=np.int64); ilab[isl] = comp
    small = iarea < 0.5 * min_share * total
    if small.any():
        ia, ib = isl[a], isl[b]
        cross = ia != ib
        votes = {}
        for s_, d_ in zip(np.concatenate([ia[cross], ib[cross]]).tolist(), np.concatenate([ib[cross], ia[cross]]).tolist()):
            if small[s_] and not small[d_]:
                row = votes.setdefault(s_, {})
                row[ilab[d_]] = row.get(ilab[d_], 0) + 1
        cen = np.empty(n * 3); m.polygons.foreach_get("center", cen); cen = cen.reshape(-1, 3)
        csum = np.zeros((k, 3)); np.add.at(csum, isl, cen * area[:, None])
        icen = csum / np.maximum(iarea, 1e-12)[:, None]
        big = np.nonzero(~small)[0]
        for c in np.nonzero(small)[0]:
            if c in votes:
                ilab[c] = max(votes[c].items(), key=lambda kv: kv[1])[0]
            elif len(big):
                ilab[c] = ilab[big[int(np.argmin(((icen[big] - icen[c]) ** 2).sum(1)))]]
        comp = ilab[isl]
    ids, comp = np.unique(comp, return_inverse=True)
    return comp


def _sdf_labels(o, size, k):
    """Faces in k thickness classes: k-means on log shape diameter, faces without a measure take their neighbours', then smoothed."""
    m = o.data
    sd = _sdf(o, size)
    n = len(sd)
    ls, lt, area, pid, li = _poly_loops(m)
    a, b = _face_pairs(m, pid, li)
    for _ in range(50):                                      # fill faces without a measure from their neighbours
        miss = np.isnan(sd)
        if not miss.any():
            break
        acc = np.zeros(n); cnt = np.zeros(n)
        ok_b = ~np.isnan(sd[b]); ok_a = ~np.isnan(sd[a])
        np.add.at(acc, a[ok_b], sd[b][ok_b]); np.add.at(cnt, a[ok_b], 1)
        np.add.at(acc, b[ok_a], sd[a][ok_a]); np.add.at(cnt, b[ok_a], 1)
        upd = miss & (cnt > 0)
        if not upd.any():
            break
        sd[upd] = acc[upd] / cnt[upd]
    sd[np.isnan(sd)] = np.nanmedian(sd) if not np.isnan(sd).all() else size * 0.1
    x = np.log(np.maximum(sd, size * 1e-4))
    for _ in range(3):                                       # smooth the measure over neighbours (noise on single faces)
        acc = x.copy(); cnt = np.ones(n)
        np.add.at(acc, a, x[b]); np.add.at(cnt, a, 1); np.add.at(acc, b, x[a]); np.add.at(cnt, b, 1)
        x = acc / cnt
    qs = np.quantile(x, np.linspace(0.05, 0.95, k))
    cen = qs.copy()
    w = area / area.sum()
    for _ in range(40):                                      # 1-D k-means, area weighted
        lab = np.abs(x[:, None] - cen[None, :]).argmin(1)
        new = np.array([np.average(x[lab == i], weights=w[lab == i]) if (lab == i).any() else cen[i] for i in range(k)])
        if np.allclose(new, cen, atol=1e-5):
            break
        cen = new
    for _ in range(4):                                       # a face surrounded by another class takes it
        cnt = np.zeros((n, k)); np.add.at(cnt, (a, lab[b]), 1); np.add.at(cnt, (b, lab[a]), 1)
        best = cnt.argmax(1); deg = np.maximum(cnt.sum(1), 1)
        lab = np.where((cnt[np.arange(n), best] >= 0.6 * deg) & (best != lab), best, lab)
    return lab, {"thickness_mm_classes": [round(float(np.exp(c)) * 1000, 2) for c in sorted(cen)]}


def _one_object():
    """All imported meshes joined into one world-space object (materials kept as slots); armatures and empties removed."""
    objs = meshes()
    if not objs:
        raise RuntimeError("the file holds no mesh")
    for o in objs:
        w = o.matrix_world.copy(); o.parent = None; o.matrix_world = w
    for o in [x for x in bpy.context.scene.objects if x.type != "MESH"]:
        bpy.data.objects.remove(o, do_unlink=True)
    objs = meshes()
    _select_only(objs, objs[0])
    if len(objs) > 1:
        bpy.ops.object.join()
    o = bpy.context.view_layer.objects.active
    _select_only([o], o)
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    return o


def _colour_label_map(o, k, res=512):
    """Colour regions of the mesh's own base-colour texture: k-means (k colours) over the texels its faces use, then every texel of a
    res x res map gets its nearest colour. None when the mesh has no base-colour image."""
    img = None
    for slot in o.material_slots:
        m = slot.material
        if not (m and m.use_nodes):
            continue
        bsdf = next((n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf and bsdf.inputs["Base Color"].is_linked:
            nd = bsdf.inputs["Base Color"].links[0].from_node
            if nd.type == "TEX_IMAGE" and nd.image and nd.image.size[0] > 0:
                img = nd.image
                break
    if img is None or not o.data.uv_layers:
        return None, None
    w, h = img.size
    px = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(px)
    px = px.reshape(h, w, 4)[:, :, :3]
    ys = (np.arange(res) * h / res).astype(np.int64)
    xs = (np.arange(res) * w / res).astype(np.int64)
    small = px[ys][:, xs]                                   # res x res, row 0 = v 0 (Blender pixel order)
    m = o.data
    ls, lt, area, pid, li = _poly_loops(m)
    uv = _loop_uvs(m)
    ix = np.clip((uv[:, 0] * res).astype(np.int64), 0, res - 1)
    iy = np.clip((uv[:, 1] * res).astype(np.int64), 0, res - 1)
    used = small[iy, ix]
    rng = np.random.default_rng(1)
    pts = used[rng.choice(len(used), size=min(60000, len(used)), replace=False)] if len(used) else small.reshape(-1, 3)
    cen = pts[rng.choice(len(pts), size=k, replace=False)].copy()
    for _ in range(25):                                     # plain k-means in RGB
        d = ((pts[:, None, :] - cen[None, :, :]) ** 2).sum(-1)
        lab = d.argmin(1)
        new = np.array([pts[lab == i].mean(0) if (lab == i).any() else cen[i] for i in range(k)])
        if np.allclose(new, cen, atol=1e-4):
            break
        cen = new
    flat = small.reshape(-1, 3)
    labels = np.empty(len(flat), dtype=np.int64)
    for s in range(0, len(flat), 65536):
        labels[s:s + 65536] = ((flat[s:s + 65536, None, :] - cen[None, :, :]) ** 2).sum(-1).argmin(1)
    srgb = [("#%02x%02x%02x" % tuple(int(255 * min(1.0, max(0.0, (c * 12.92 if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055))))
                                     for c in col)) for col in cen]
    return labels.reshape(res, res), srgb


CAP_MAT = "ge_cap"


def _cap_slot(o):
    """The part's cap material slot (a copy of its own material named ge_cap, so caps render like the part and survive a GLB round trip
    as their own primitive). Created when missing."""
    for i, sl in enumerate(o.material_slots):
        if sl.material and sl.material.name.startswith(CAP_MAT):
            return i
    base = o.data.materials[0] if len(o.data.materials) else None
    cap = bpy.data.materials.get(CAP_MAT) or (base.copy() if base else bpy.data.materials.new(CAP_MAT))
    cap.name = CAP_MAT
    o.data.materials.append(cap)
    return len(o.data.materials) - 1


def _tag_caps(o, first_new):
    """Faces from index first_new on were added by capping: give them the cap material."""
    m = o.data
    n = len(m.polygons)
    if n <= first_new:
        return 0
    slot = _cap_slot(o)
    mi = np.empty(n, dtype=np.int32); m.polygons.foreach_get("material_index", mi)
    mi[first_new:] = slot
    m.polygons.foreach_set("material_index", mi); m.update()
    return n - first_new


def _is_cap_face(o, f):
    sl = o.material_slots[f.material_index].material if f.material_index < len(o.material_slots) else None
    return bool(sl and sl.name.startswith(CAP_MAT))


def _part_measures(pieces, before_area=None):
    out = []
    for o in pieces:
        bm = bmesh.new(); bm.from_mesh(o.data)
        # a part read back from a GLB is split along its UV seams: measure it welded (a copy; the part itself is not changed)
        vco = np.array([v.co[:] for v in bm.verts]) if bm.verts else np.zeros((1, 3))
        bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=max(float(np.linalg.norm(np.ptp(vco, axis=0))) * 1e-7, 1e-9))
        area = sum(f.calc_area() for f in bm.faces)
        cap = sum(f.calc_area() for f in bm.faces if _is_cap_face(o, f))
        out.append({"name": o.name, "faces": len(bm.faces), "area_m2": round(area, 6),
                    "open_edges": sum(1 for e in bm.edges if len(e.link_faces) == 1),
                    "non_manifold_edges": sum(1 for e in bm.edges if len(e.link_faces) > 2),
                    "volume_m3": round(bm.calc_volume(signed=True), 7),
                    "cap_area_share": round(cap / area, 4) if area else 0.0})
        out[-1]["closed"] = out[-1]["open_edges"] == 0 and out[-1]["non_manifold_edges"] == 0
        bm.free()
    return out


def _export_parts(root, pieces, out_dir):
    os.makedirs(os.path.join(out_dir, "parts"), exist_ok=True)
    _select_only([root] + pieces, root)
    bpy.ops.export_scene.gltf(filepath=os.path.join(out_dir, "parts.glb"), export_format="GLB", use_selection=True)
    for o in pieces:
        _select_only([o], o)
        bpy.ops.export_scene.gltf(filepath=os.path.join(out_dir, "parts", f"{o.name}.glb"), export_format="GLB", use_selection=True)


# ------------------------------------------------------------------ volumetric parts (Batch 5): necks in the volume, not patches on the skin
SEG_NECK = {"simple": 0.55, "balanced": 0.72, "detailed": 0.86}   # merge two volumes when their joint is at least this wide (share of the
                                                                    # thinner one's thickness); higher = only clear necks are kept


def _inside_grid(o, size, res):
    """Occupancy of a res-voxel grid (longest side) by ray parity along x, y and z (majority, so a small hole does not flood a volume)."""
    from mathutils.bvhtree import BVHTree
    m = o.data
    vs = np.array([v.co[:] for v in m.vertices])
    lo, hi = vs.min(0), vs.max(0)
    vox = float((hi - lo).max()) / res
    lo = lo - 1.5 * vox
    dims = np.ceil((hi - lo) / vox).astype(int) + 2
    tree = BVHTree.FromPolygons([v.co for v in m.vertices], [tuple(p.vertices) for p in m.polygons])
    votes = np.zeros(dims, dtype=np.int8)
    eps = vox * 1e-3
    for ax in range(3):
        u, w = [i for i in range(3) if i != ax]
        dirv = Vector((0.0, 0.0, 0.0)); dirv[ax] = 1.0
        for i in range(dims[u]):
            for j in range(dims[w]):
                p = [0.0, 0.0, 0.0]
                p[u] = lo[u] + (i + 0.5) * vox; p[w] = lo[w] + (j + 0.5) * vox; p[ax] = lo[ax] - vox
                start = Vector(p)
                hits = []
                for _ in range(64):
                    loc, _n, _f, _d = tree.ray_cast(start, dirv, float(dims[ax] + 2) * vox)
                    if loc is None:
                        break
                    hits.append(loc[ax])
                    start = loc + dirv * eps
                if len(hits) < 2:
                    continue
                cells = (np.arange(dims[ax]) + 0.5) * vox + lo[ax]
                inside = (np.searchsorted(np.array(hits), cells) % 2) == 1
                idx = [slice(None)] * 3
                idx[u] = i; idx[w] = j
                votes[tuple(idx)] += inside.astype(np.int8)
    return votes >= 2, lo, vox


def _shift(a, d, fill):
    out = np.full_like(a, fill)
    sl_src = [slice(None)] * 3; sl_dst = [slice(None)] * 3
    for ax, k in enumerate(d):
        if k > 0:
            sl_src[ax] = slice(0, -k); sl_dst[ax] = slice(k, None)
        elif k < 0:
            sl_src[ax] = slice(-k, None); sl_dst[ax] = slice(0, k)
    out[tuple(sl_dst)] = a[tuple(sl_src)]
    return out


N6 = [(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)]
N26 = [(i, j, k) for i in (-1, 0, 1) for j in (-1, 0, 1) for k in (-1, 0, 1) if (i, j, k) != (0, 0, 0)]


def _volume_parts(inside, neck):
    """Watershed of the distance to the surface: every inside voxel climbs to its local thickness maximum (steepest ascent), each maximum
    is a volume; two volumes stay apart only where the joint between them is a neck (saddle < neck x the thinner one's own thickness)."""
    dist = np.zeros(inside.shape, dtype=np.float32)
    cur = inside.copy()
    k = 0
    while cur.any() and k < 400:                       # city-block distance by erosion
        k += 1
        dist[cur] = k
        nxt = cur.copy()
        for d in N6:
            nxt &= _shift(cur, d, False)
        cur = nxt
    flat = dist.ravel()
    idx = np.arange(flat.size).reshape(dist.shape)
    best_v, best_i = dist.copy(), idx.copy()
    for d in N26:                                      # each voxel points to its highest neighbour (or itself at a maximum)
        sv = _shift(dist, d, -1.0); si = _shift(idx, d, -1)
        better = sv > best_v
        best_v = np.where(better, sv, best_v); best_i = np.where(better, si, best_i)
    ptr = best_i.ravel()
    for _ in range(40):                                # pointer jumping to the maximum each voxel climbs to
        nxt = ptr[ptr]
        if (nxt == ptr).all():
            break
        ptr = nxt
    lab = np.full(flat.size, -1, dtype=np.int64)
    ins = inside.ravel()
    lab[ins] = ptr[ins]
    # plateaus: maxima next to each other with the same value are one maximum
    roots, lab_c = np.unique(lab[ins], return_inverse=True)
    lab[ins] = lab_c
    L = len(roots)
    peak = flat[roots]
    parent = list(range(L))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    lab3 = lab.reshape(dist.shape)
    # joints between volumes: for every pair of neighbouring voxels with different labels, the joint value is the smaller distance
    sad = {}
    for d in N6[::2]:
        la, lb = lab3, _shift(lab3, d, -1)
        da, db = dist, _shift(dist, d, 0.0)
        msk = (la >= 0) & (lb >= 0) & (la != lb)
        if not msk.any():
            continue
        pa, pb, s = la[msk], lb[msk], np.minimum(da[msk], db[msk])
        key = np.minimum(pa, pb) * L + np.maximum(pa, pb)
        order = np.lexsort((-s, key))
        key, s = key[order], s[order]
        first = np.r_[True, key[1:] != key[:-1]]
        for kk, ss in zip(key[first].tolist(), s[first].tolist()):
            sad[kk] = max(sad.get(kk, 0.0), ss)
    edges = sorted(((s_ / max(1.0, min(peak[kk // L], peak[kk % L])), kk // L, kk % L, s_) for kk, s_ in sad.items()), reverse=True)
    pk = {i: float(peak[i]) for i in range(L)}
    for ratio, a_, b_, s_ in edges:                    # widest joints first: merge unless the joint is a neck
        ra, rb = find(a_), find(b_)
        if ra == rb:
            continue
        if s_ >= neck * min(pk[ra], pk[rb]) or min(pk[ra], pk[rb]) <= 1.5:
            parent[rb] = ra
            pk[ra] = max(pk[ra], pk[rb])
    comp = np.array([find(i) for i in range(L)], dtype=np.int64)
    out = np.full(flat.size, -1, dtype=np.int64)
    out[ins] = comp[lab[ins]]
    return out.reshape(dist.shape), dist


def _volume_face_labels(o, size, level, res=96):
    """Volume part of every face: the inside voxel half a voxel behind it (or the nearest labelled voxel within 2); faces with no volume
    behind them (thin sheets: blades, a grille, cloth) get their own label, -1."""
    m = o.data
    inside, lo, vox = _inside_grid(o, size, res)
    if inside.sum() < 50:
        return None, {"volume": "the mesh encloses no measurable volume at this resolution (an open or very thin mesh)"}
    vlab, dist = _volume_parts(inside, SEG_NECK.get(level, 0.72))
    n = len(m.polygons)
    nor = np.empty(n * 3); m.polygons.foreach_get("normal", nor); nor = nor.reshape(-1, 3)
    cen = np.empty(n * 3); m.polygons.foreach_get("center", cen); cen = cen.reshape(-1, 3)
    lab = np.full(n, -1, dtype=np.int64)
    for depth in (0.6, 1.2, 2.0):
        miss = lab < 0
        if not miss.any():
            break
        p = cen[miss] - nor[miss] * vox * depth
        ijk = np.floor((p - lo) / vox).astype(np.int64)
        ok = (ijk >= 0).all(1) & (ijk < np.array(vlab.shape)).all(1)
        got = np.full(len(p), -1, dtype=np.int64)
        got[ok] = vlab[ijk[ok, 0], ijk[ok, 1], ijk[ok, 2]]
        sub = np.nonzero(miss)[0]
        lab[sub] = got
    vols, cnt = np.unique(vlab[vlab >= 0], return_counts=True)
    return lab, {"grid": list(vlab.shape), "voxel_mm": round(vox * 1000, 2), "volumes": int(len(vols)),
                 "max_thickness_voxels": float(dist.max()), "thin_faces": int((lab < 0).sum())}

def run_segment(src, out_dir, cfg_path):
    """Cut a mesh into real, separate parts (pipeline Segment stage). Faces are grouped by the colour regions of the mesh's own texture
    and by connectivity (segment_parts), on a reduced copy when the mesh is large (labels go back to every face by nearest face); each
    part becomes its own object; cut openings are capped where the boundary is a simple loop (_cap_cuts: flat caps, so a hidden surface
    is NOT reconstructed); every part is measured (closed or not, cap share). Writes parts.glb, parts/<name>.glb, parts_front/back.png."""
    import time
    t0 = time.time()
    cfg = json.load(open(cfg_path, encoding="utf-8"))
    lvl = SEG_LEVELS.get(cfg.get("granularity") or "balanced", SEG_LEVELS["balanced"])
    os.makedirs(out_dir, exist_ok=True)
    reset()
    import_glb(src)
    o = _one_object()
    bm = bmesh.new(); bm.from_mesh(o.data)
    vco = np.array([v.co[:] for v in bm.verts]) if bm.verts else np.zeros((1, 3))
    size = float(np.linalg.norm(np.ptp(vco, axis=0)))
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=max(size * 1e-7, 1e-8))
    bm.to_mesh(o.data); bm.free(); o.data.update()
    m = o.data
    n = len(m.polygons)
    _labels_img, colours = _colour_label_map(o, 6)        # the colours are reported (for naming); the parts come from the volume
    proxy_n = int(cfg.get("proxy_faces") or 40_000)
    rep = {"mode": "segment", "granularity": cfg.get("granularity") or "balanced", "faces": n, "size_m": round(size, 4),
           "colour_clusters": colours, "cue": "shape diameter (thickness) + connectivity: parts are volumes cut where the thickness changes"}
    px = o
    if n > proxy_n:
        px = o.copy(); px.data = o.data.copy(); px.name = "seg_proxy"
        bpy.context.collection.objects.link(px)
        d = px.modifiers.new("r", "DECIMATE"); d.ratio = proxy_n / n
        _apply_mod(px, d)
    level = cfg.get("granularity") or "balanced"
    lab_p, sinfo = _volume_face_labels(px, size, level, int(cfg.get("grid") or 96))
    if lab_p is None:                                   # no volume to cut: thickness classes on the surface instead (reported)
        lab_p, s2 = _sdf_labels(px, size, int(cfg.get("k") or lvl["k"]))
        sinfo.update(s2)
        rep["cue"] = "shape diameter on the surface (the mesh encloses no volume to cut)"
    else:
        rep["cue"] = "volume watershed: parts are volumes cut at necks; thin sheets (no volume behind them) are their own parts"
        lab_p = np.where(lab_p < 0, lab_p.max() + 1, lab_p)   # the thin-sheet faces: one more label, split by connectivity below
    rep.update(sinfo)
    comp_p = _labels_to_regions(px.data, lab_p, lvl["min_share"], lvl["max_parts"])
    if px is not o:
        from mathutils.bvhtree import BVHTree
        pm = px.data
        tree = BVHTree.FromPolygons([v.co for v in pm.vertices], [tuple(p.vertices) for p in pm.polygons])
        cen = np.empty(n * 3); m.polygons.foreach_get("center", cen); cen = cen.reshape(-1, 3)
        idx = np.fromiter((tree.find_nearest(Vector(c))[2] for c in cen), dtype=np.int64, count=n)
        comp = comp_p[idx]
        rep["proxy_faces"] = len(pm.polygons)
        bpy.data.objects.remove(px, do_unlink=True)
        ls, lt, area, pid, li = _poly_loops(m)
        a, b = _face_pairs(m, pid, li)
        K = int(comp.max()) + 1
        for _ in range(3):   # the transferred labels: a face surrounded by another part takes it
            cnt = np.zeros((n, K)); np.add.at(cnt, (a, comp[b]), 1); np.add.at(cnt, (b, comp[a]), 1)
            best = cnt.argmax(1); deg = np.maximum(cnt.sum(1), 1)
            comp = np.where((cnt[np.arange(n), best] >= 0.75 * deg) & (best != comp), best, comp)
        comp = _clean_transferred(m, comp, lvl["min_share"])
    else:
        comp = comp_p
    k = int(comp.max()) + 1
    ls, lt, area, pid, li = _poly_loops(m)
    carea = np.bincount(comp, weights=area, minlength=k)
    order = np.argsort(-carea)
    remap = np.empty(k, dtype=np.int64); remap[order] = np.arange(k)
    comp = remap[comp]
    names = [f"part_{i + 1}" for i in range(k)]
    total_area = float(area.sum())
    pieces = split_parts(o, comp, k)
    before = {}
    for i, pc in enumerate(pieces):
        pc.name = names[i]; pc.data.name = names[i]
        bmx = bmesh.new(); bmx.from_mesh(pc.data); before[pc.name] = sum(f.calc_area() for f in bmx.faces); bmx.free()
    nfaces = {pc.name: len(pc.data.polygons) for pc in pieces}
    caps = _cap_cuts(pieces) if cfg.get("cap", True) else {}
    for pc in pieces:
        _tag_caps(pc, nfaces[pc.name])
    info = [{"label_name": names[i]} for i in range(len(pieces))]
    root = build_hierarchy("parts", pieces, info, [pc.name for pc in pieces])
    rep["parts"] = _part_measures(pieces)
    for p in rep["parts"]:
        p["caps"] = caps.get(p["name"])
        p["area_share"] = round(before.get(p["name"], 0) / total_area, 4) if total_area else 0.0
    rep["surface_area_m2"] = {"input": round(total_area, 6), "parts_without_caps": round(sum(before.values()), 6)}
    try:
        rep["sheet"] = render_parts_sheet(pieces, out_dir)
    except Exception as e:  # noqa
        warnings.append(f"parts sheet not rendered: {e}")
    _export_parts(root, pieces, out_dir)
    rep["seconds"] = round(time.time() - t0, 1)
    rep["warnings"] = warnings
    emit(rep)


def run_parts_edit(src, out_dir, ops_path):
    """Edit a parts file (pipeline): ops [{"op": "rename", "part", "name"} | {"op": "merge", "parts": [...], "name"} | {"op": "delete",
    "part"} | {"op": "cap", "part"} | {"op": "split_loose", "part"}]. Merge welds the parts and removes the caps that faced each other at
    their cut, so the surface between them is the original one again. Writes the same files as run_segment."""
    import time
    t0 = time.time()
    ops = json.load(open(ops_path, encoding="utf-8")).get("ops") or []
    os.makedirs(out_dir, exist_ok=True)
    reset()
    import_glb(src)
    for x in [x for x in bpy.context.scene.objects if x.type != "MESH"]:
        bpy.data.objects.remove(x, do_unlink=True)
    for x in meshes():
        w = x.matrix_world.copy(); x.parent = None; x.matrix_world = w
    done = []

    def part(nm):
        ob = bpy.data.objects.get(nm)
        if ob is None or ob.type != "MESH":
            raise RuntimeError(f"no part named {nm}")
        return ob
    for op in ops:
        kind = op.get("op")
        if kind == "rename":
            ob = part(op["part"])
            new = slug(op.get("name") or "", "part")
            if bpy.data.objects.get(new) and bpy.data.objects.get(new) is not ob:
                raise RuntimeError(f"a part is already named {new}")
            ob.name = new; ob.data.name = new
            done.append(f"renamed {op['part']} to {new}")
        elif kind == "delete":
            ob = part(op["part"])
            bpy.data.objects.remove(ob, do_unlink=True)
            done.append(f"deleted {op['part']}")
        elif kind == "merge":
            obs = [part(p) for p in op.get("parts") or []]
            if len(obs) < 2:
                raise RuntimeError("merge needs at least two parts")
            _select_only(obs, obs[0])
            bpy.ops.object.join()
            ob = bpy.context.view_layer.objects.active
            bm = bmesh.new(); bm.from_mesh(ob.data)
            vco = np.array([v.co[:] for v in bm.verts])
            bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=max(float(np.linalg.norm(np.ptp(vco, axis=0))) * 1e-6, 1e-8))
            # the caps on the cut between the merged parts: connected cap regions whose whole rim is now shared with the other part
            # (non-manifold after the weld). Removing both caps makes the original surface continuous again; caps on other cuts stay.
            capf = {f for f in bm.faces if _is_cap_face(ob, f)}
            gone, seen = [], set()
            for f0 in capf:
                if f0 in seen:
                    continue
                reg, st = [], [f0]
                seen.add(f0)
                while st:
                    f = st.pop(); reg.append(f)
                    for e in f.edges:
                        for g in e.link_faces:
                            if g in capf and g not in seen:
                                seen.add(g); st.append(g)
                rs = set(reg)
                rim = [e for f in reg for e in f.edges if sum(1 for g in e.link_faces if g in rs) == 1]
                if rim and all(len(e.link_faces) > 2 for e in rim):
                    gone += reg
            bmesh.ops.delete(bm, geom=gone, context="FACES")
            bm.to_mesh(ob.data); bm.free(); ob.data.update()
            new = slug(op.get("name") or obs[0].name, "part")
            ob.name = new; ob.data.name = new
            done.append(f"merged {', '.join(op['parts'])} into {new} ({len(gone)} cap faces between them removed)")
        elif kind == "cap":
            ob = part(op["part"])
            n0 = len(ob.data.polygons)
            r = _cap_cuts([ob])
            _tag_caps(ob, n0)
            done.append(f"capped {op['part']}: {r.get(ob.name)}")
        elif kind == "split_loose":
            ob = part(op["part"])
            base = ob.name
            _select_only([ob], ob)
            bpy.ops.object.mode_set(mode="EDIT"); bpy.ops.mesh.select_all(action="SELECT")
            bpy.ops.mesh.separate(type="LOOSE"); bpy.ops.object.mode_set(mode="OBJECT")
            new = [x for x in meshes() if x.name == base or x.name.startswith(base + ".")]
            for i, x in enumerate(sorted(new, key=lambda x: -len(x.data.polygons))):
                x.name = f"{base}_{i + 1}"; x.data.name = x.name
            done.append(f"split {base} into {len(new)} loose pieces")
        else:
            raise RuntimeError(f"unknown parts operation {kind}")
    pieces = sorted(meshes(), key=lambda x: -len(x.data.polygons))
    before = {}
    for pc in pieces:
        bmx = bmesh.new(); bmx.from_mesh(pc.data); before[pc.name] = sum(f.calc_area() for f in bmx.faces); bmx.free()
    root = build_hierarchy("parts", pieces, [{"label_name": pc.name} for pc in pieces], [pc.name for pc in pieces])
    rep = {"mode": "parts_edit", "applied": done, "parts": _part_measures(pieces)}
    try:
        rep["sheet"] = render_parts_sheet(pieces, out_dir)
    except Exception as e:  # noqa
        warnings.append(f"parts sheet not rendered: {e}")
    _export_parts(root, pieces, out_dir)
    rep["seconds"] = round(time.time() - t0, 1)
    rep["warnings"] = warnings
    emit(rep)

# ------------------------------------------------------------------ pipeline UV stage and part combining (Batch 6, 23 Nov 2026)
def _uv_measures(objs, res=1024):
    """UV quality of the objects' active UV maps, measured: islands, UVs outside 0..1, texture-space coverage, overlap (rasterised at
    res x res: pixel centres covered by two or more triangles), and area stretch (each triangle's UV area / 3D area against the mesh's
    average: 1 = no stretch). Returns (measures, count grid)."""
    grid = np.zeros((res, res), dtype=np.uint16)
    ratios, w3 = [], []
    islands = out_pts = n_pts = 0
    a3_tot = auv_tot = 0.0
    for o in objs:
        m = o.data
        if not m.uv_layers:
            continue
        m.calc_loop_triangles()
        nt = len(m.loop_triangles)
        lt = np.empty(nt * 3, dtype=np.int64); m.loop_triangles.foreach_get("loops", lt); lt = lt.reshape(-1, 3)
        vt = np.empty(nt * 3, dtype=np.int64); m.loop_triangles.foreach_get("vertices", vt); vt = vt.reshape(-1, 3)
        uv = np.empty(len(m.loops) * 2); m.uv_layers.active.data.foreach_get("uv", uv); uv = uv.reshape(-1, 2)
        co = np.empty(len(m.vertices) * 3); m.vertices.foreach_get("co", co); co = co.reshape(-1, 3)
        co = (np.array(o.matrix_world)[:3, :3] @ co.T).T
        P = co[vt]; U = uv[lt]
        a3 = 0.5 * np.linalg.norm(np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]), axis=1)
        e1, e2 = U[:, 1] - U[:, 0], U[:, 2] - U[:, 0]
        au = 0.5 * np.abs(e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0])
        ratios.append(au); w3.append(a3)
        a3_tot += float(a3.sum()); auv_tot += float(au.sum())
        n_pts += len(uv); out_pts += int(((uv < -1e-3) | (uv > 1 + 1e-3)).any(axis=1).sum())
        for t in range(nt):                                   # rasterise: pixel centres inside the triangle
            tri = U[t] * res - 0.5
            x0, y0 = np.floor(tri.min(0)).astype(int); x1, y1 = np.ceil(tri.max(0)).astype(int)
            x0, y0 = max(x0, 0), max(y0, 0); x1, y1 = min(x1, res - 1), min(y1, res - 1)
            if x1 < x0 or y1 < y0:
                continue
            xs, ys = np.meshgrid(np.arange(x0, x1 + 1), np.arange(y0, y1 + 1))
            p = np.stack([xs.ravel(), ys.ravel()], 1).astype(np.float64)
            a, b, c = tri
            d1 = (p[:, 0] - b[0]) * (a[1] - b[1]) - (a[0] - b[0]) * (p[:, 1] - b[1])
            d2 = (p[:, 0] - c[0]) * (b[1] - c[1]) - (b[0] - c[0]) * (p[:, 1] - c[1])
            d3 = (p[:, 0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (p[:, 1] - a[1])
            inside = ((d1 > 0) & (d2 > 0) & (d3 > 0)) | ((d1 < 0) & (d2 < 0) & (d3 < 0))
            if inside.any():
                grid[p[inside, 1].astype(int), p[inside, 0].astype(int)] += 1
        bm = bmesh.new(); bm.from_mesh(m)                      # islands: faces joined by edges whose UVs match on both sides
        uvl = bm.loops.layers.uv.active
        bm.faces.ensure_lookup_table()
        par = list(range(len(bm.faces)))

        def fnd(x):
            while par[x] != x:
                par[x] = par[par[x]]
                x = par[x]
            return x
        for e in bm.edges:
            lf = e.link_loops
            if len(lf) != 2:
                continue
            l1, l2 = lf
            a1, b1 = l1[uvl].uv, l1.link_loop_next[uvl].uv
            a2, b2 = l2[uvl].uv, l2.link_loop_next[uvl].uv
            if (a1 - b2).length < 1e-6 and (b1 - a2).length < 1e-6:
                r1, r2 = fnd(l1.face.index), fnd(l2.face.index)
                if r1 != r2:
                    par[r1] = r2
        islands += len({fnd(i) for i in range(len(bm.faces))})
        bm.free()
    if not ratios:
        return {"uv": False}, grid
    au = np.concatenate(ratios); a3 = np.concatenate(w3)
    mean = auv_tot / max(a3_tot, 1e-12)
    r = au / np.maximum(a3, 1e-15) / max(mean, 1e-15)
    ok = a3 > 0
    order = np.argsort(r[ok]); cw = np.cumsum(a3[ok][order]) / a3[ok].sum()
    q = lambda t: float(r[ok][order][min(int(np.searchsorted(cw, t)), len(order) - 1)])
    cov = int((grid > 0).sum())
    # coverage from the exact UV triangle areas: pixel centres miss islands thinner than a pixel (23 Nov 2026: a fan with 1,779 small
    # islands read 12 % by pixels); the pixel grid is used for overlap and the picture only
    return {"uv": True, "islands": islands, "outside_share": round(out_pts / max(n_pts, 1), 5),
            "coverage": round(min(1.0, auv_tot), 4), "coverage_pixels": round(cov / grid.size, 4),
            "overlap_share": round(int((grid > 1).sum()) / max(cov, 1), 5),
            "stretch_p05_p50_p95": [round(q(0.05), 3), round(q(0.5), 3), round(q(0.95), 3)],
            "density_spread": round((q(0.95) / max(q(0.05), 1e-9)) ** 0.5, 3)}, grid


def _uv_png(grid, path):
    res = grid.shape[0]
    img = bpy.data.images.new("uv_layout", res, res, alpha=True)
    px = np.zeros((res, res, 4), dtype=np.float32)
    px[..., 3] = 1.0
    px[..., :3] = 0.12
    px[grid == 1, :3] = (0.55, 0.62, 0.70)
    px[grid > 1, :3] = (0.95, 0.20, 0.15)                      # overlaps in red
    img.pixels.foreach_set(px.ravel())
    img.filepath_raw = path
    img.file_format = "PNG"
    img.save()


def run_uv(src, out_dir, cfg_path):
    """The pipeline's UV stage: unwrap every object of the mesh into one shared 0..1 layout (Smart UV Project, then pack), measure it,
    and export the same geometry with the new UVs. The geometry is checked to be unchanged."""
    import time
    t0 = time.time()
    cfg = json.load(open(cfg_path, encoding="utf-8"))
    os.makedirs(out_dir, exist_ok=True)
    reset()
    import_glb(src)
    for x in [x for x in bpy.context.scene.objects if x.type != "MESH"]:
        if not any(c.type == "MESH" for c in x.children_recursive):
            bpy.data.objects.remove(x, do_unlink=True)
    objs = meshes()
    if not objs:
        raise RuntimeError("the file holds no mesh")
    before = {o.name: np.array([v.co[:] for v in o.data.vertices]) for o in objs}
    for o in objs:                                             # one fresh UV map per object
        while len(o.data.uv_layers):
            o.data.uv_layers.remove(o.data.uv_layers[0])
        o.data.uv_layers.new(name="UVMap")
    _select_only(objs, objs[0])
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    margin = float(cfg.get("margin") or 0.004)
    bpy.ops.uv.smart_project(angle_limit=math.radians(float(cfg.get("angle") or 60)), island_margin=margin, correct_aspect=True)
    try:
        bpy.ops.uv.pack_islands(margin=margin)
    except Exception as e:  # noqa
        warnings.append(f"packing failed: {e}")
    bpy.ops.object.mode_set(mode="OBJECT")
    same = all(np.array_equal(before[o.name], np.array([v.co[:] for v in o.data.vertices])) for o in objs)
    meas, grid = _uv_measures(objs, int(cfg.get("res") or 1024))
    _uv_png(grid, os.path.join(out_dir, "uv_layout.png"))
    _select_only([x for x in bpy.context.scene.objects], objs[0])
    bpy.ops.export_scene.gltf(filepath=os.path.join(out_dir, "uv.glb"), export_format="GLB", use_selection=True)
    emit({"mode": "uv", "objects": len(objs), "faces": sum(len(o.data.polygons) for o in objs), "geometry_unchanged": bool(same),
          "method": "Smart UV Project (one shared 0..1 layout), packed", "margin": margin, **meas, "warnings": warnings,
          "seconds": round(time.time() - t0, 1)})


def run_combine_parts(spec_path, out_dir):
    """Retopologized parts back into one parts file: spec {"parts": [{"name", "path"}]}; each part's object takes the part's name."""
    spec = json.load(open(spec_path, encoding="utf-8"))
    os.makedirs(out_dir, exist_ok=True)
    reset()
    pieces = []
    for p in spec["parts"]:
        before = set(bpy.data.objects)
        import_glb(p["path"])
        new = [o for o in bpy.data.objects if o not in before]
        ms = [o for o in new if o.type == "MESH"]
        for o in new:
            if o.type != "MESH":
                bpy.data.objects.remove(o, do_unlink=True)
        for o in ms:
            w = o.matrix_world.copy(); o.parent = None; o.matrix_world = w
        _select_only(ms, ms[0])
        if len(ms) > 1:
            bpy.ops.object.join()
        o = bpy.context.view_layer.objects.active
        o.name = p["name"]; o.data.name = p["name"]
        pieces.append(o)
    root = build_hierarchy("parts", pieces, [{"label_name": o.name} for o in pieces], [o.name for o in pieces])
    rep = {"mode": "combine_parts", "parts": _part_measures(pieces)}
    try:
        rep["sheet"] = render_parts_sheet(pieces, out_dir)
    except Exception as e:  # noqa
        warnings.append(f"parts sheet not rendered: {e}")
    _export_parts(root, pieces, out_dir)
    rep["warnings"] = warnings
    emit(rep)

# ------------------------------------------------------------------ pipeline texture stage (Batch 7, 23 Nov 2026)
SIDE_VIEWS = {"front": (0.0, -1.0), "right": (1.0, 0.0), "back": (0.0, 1.0), "left": (-1.0, 0.0)}


def _side_camera(objs, view, res=768, ortho=True):
    """A camera looking at the objects from one side (front = from -Y, Blender's front for glTF models), framing their bounds."""
    sc = bpy.context.scene
    mn, mx = bbox(objs)
    c = (mn + mx) / 2
    r = (mx - mn).length
    dx, dy = SIDE_VIEWS[view]
    cam = _link(bpy.data.objects.new(f"cam_{view}", bpy.data.cameras.new(f"cam_{view}")))
    cam.location = c + Vector((dx * r * 2.0, dy * r * 2.0, 0.0))
    cam.rotation_euler = (c - cam.location).to_track_quat("-Z", "Y").to_euler()
    if ortho:
        cam.data.type = "ORTHO"
        cam.data.ortho_scale = r * 1.05
    cam.data.clip_end = r * 10
    sc.camera = cam
    sc.render.resolution_x = sc.render.resolution_y = int(res)
    return cam


def activate_base_colour_nodes(objs):
    """Workbench "texture" colour draws each material's ACTIVE image node: make it the one feeding Base Color (after a bake the normal
    or ORM node is often the active one, and the picture would show that map instead of the colour; seen 23 Nov 2026)."""
    for o in objs:
        for slot in o.material_slots:
            mt = slot.material
            if not mt or not mt.use_nodes:
                continue
            bsdf = next((n for n in mt.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
            link = next((l for l in mt.node_tree.links if bsdf and l.to_node == bsdf and l.to_socket.name == "Base Color"), None)
            src_node = link.from_node if link else None
            while src_node is not None and src_node.type != "TEX_IMAGE" and src_node.inputs:      # through a mix / colour node
                up = next((l.from_node for l in mt.node_tree.links if l.to_node == src_node), None)
                src_node = up
            if src_node is not None and src_node.type == "TEX_IMAGE":
                mt.node_tree.nodes.active = src_node


def _render_side(objs, view, path, res=768):
    """Textured picture of one side (flat-lit base colour, workbench), and the camera used (for projecting an edit back)."""
    sc = bpy.context.scene
    sc.render.engine = "BLENDER_WORKBENCH"
    sh = sc.display.shading
    sh.light = "FLAT"; sh.color_type = "TEXTURE"; sh.show_object_outline = False; sh.show_cavity = False
    sh.background_type = "VIEWPORT"; sh.background_color = (0.25, 0.25, 0.25)
    sc.render.film_transparent = False
    try:
        sc.view_settings.view_transform = "Standard"
    except TypeError:
        pass
    sc.render.image_settings.color_mode = "RGB"
    activate_base_colour_nodes(objs)
    cam = _side_camera(objs, view, res)
    sc.render.filepath = path
    bpy.ops.render.render(write_still=True)
    return cam


def _texel_positions(o, res):
    """For every texel of a res x res map covered by the object's UVs: its 3D position and face (world space). Returns (iy, ix, pos, face)."""
    uvs, A, B, Cc, P = _uv_tris(o)
    m = o.data
    m.calc_loop_triangles()
    nt = len(m.loop_triangles)
    vt = np.empty(nt * 3, dtype=np.int64); m.loop_triangles.foreach_get("vertices", vt); vt = vt.reshape(-1, 3)
    co = np.empty(len(m.vertices) * 3); m.vertices.foreach_get("co", co); co = co.reshape(-1, 3)
    mw = np.array(o.matrix_world)
    co = (mw[:3, :3] @ co.T).T + mw[:3, 3]
    ys, xs, pos, fc = [], [], [], []
    for t in range(len(A)):
        ta, tb, tc = uvs[A[t]] * res - 0.5, uvs[B[t]] * res - 0.5, uvs[Cc[t]] * res - 0.5
        lo = np.floor(np.minimum(np.minimum(ta, tb), tc)).astype(int); hi = np.ceil(np.maximum(np.maximum(ta, tb), tc)).astype(int)
        lo = np.maximum(lo, 0); hi = np.minimum(hi, res - 1)
        if (hi < lo).any():
            continue
        gx, gy = np.meshgrid(np.arange(lo[0], hi[0] + 1), np.arange(lo[1], hi[1] + 1))
        p = np.stack([gx.ravel(), gy.ravel()], 1).astype(np.float64)
        v0, v1, v2 = tb - ta, tc - ta, p - ta
        den = v0[0] * v1[1] - v1[0] * v0[1]
        if abs(den) < 1e-12:
            continue
        w1 = (v2[:, 0] * v1[1] - v1[0] * v2[:, 1]) / den
        w2 = (v0[0] * v2[:, 1] - v2[:, 0] * v0[1]) / den
        w0 = 1 - w1 - w2
        ok = (w0 >= 0) & (w1 >= 0) & (w2 >= 0)
        if not ok.any():
            continue
        tri = vt[t]
        pts = w0[ok, None] * co[tri[0]] + w1[ok, None] * co[tri[1]] + w2[ok, None] * co[tri[2]]
        ys.append(p[ok, 1].astype(int)); xs.append(p[ok, 0].astype(int)); pos.append(pts); fc.append(np.full(int(ok.sum()), P[t]))
    if not ys:
        return np.zeros(0, int), np.zeros(0, int), np.zeros((0, 3)), np.zeros(0, int)
    return np.concatenate(ys), np.concatenate(xs), np.concatenate(pos), np.concatenate(fc)


def _seam_mismatch(o, img, res=512):
    if res >= img.size[0]:
        px = _full_pixels(img)[..., :3]
        return _seam_mismatch_px(o, px, img.size[0])
    return _seam_mismatch_px(o, _small_pixels(img, res)[..., :3], res)


def _seam_mismatch_px(o, px, res):
    """Colour difference across UV seams: for every 3D edge whose two faces sit in different UV places, the colour on each side at the
    edge's middle (mean absolute RGB difference, 0-1). Low = seams invisible."""
    bm = bmesh.new(); bm.from_mesh(o.data)
    # a mesh read from GLB is split along its UV seams: weld positions (UVs stay on the corners) so a seam is an edge with two faces
    vco = np.array([v.co[:] for v in bm.verts]) if bm.verts else np.zeros((1, 3))
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=max(float(np.linalg.norm(np.ptp(vco, axis=0))) * 1e-7, 1e-9))
    uvl = bm.loops.layers.uv.active
    diffs = []
    if uvl is None:
        bm.free()
        return None
    for e in bm.edges:
        lf = e.link_loops
        if len(lf) != 2:
            continue
        l1, l2 = lf
        a1, b1 = l1[uvl].uv, l1.link_loop_next[uvl].uv
        a2, b2 = l2[uvl].uv, l2.link_loop_next[uvl].uv
        if (a1 - b2).length < 1e-6 and (b1 - a2).length < 1e-6:
            continue
        m1, m2 = (a1 + b1) / 2, (a2 + b2) / 2
        c1 = px[min(res - 1, max(0, int(m1.y * res))), min(res - 1, max(0, int(m1.x * res)))]
        c2 = px[min(res - 1, max(0, int(m2.y * res))), min(res - 1, max(0, int(m2.x * res)))]
        diffs.append(float(np.abs(c1 - c2).mean()))
    bm.free()
    if not diffs:
        return {"seam_edges": 0}
    d = np.array(diffs)
    return {"seam_edges": len(d), "mean_difference": round(float(d.mean()), 4), "p95_difference": round(float(np.quantile(d, 0.95)), 4)}


# ---------------------------------------------------------------- texture fixing (redesign Batch 5, issue #63)
def _img_px(img):
    """Pixels of a Blender image as (h, w, 4) float32, rows bottom-up."""
    w, h = img.size
    a = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(a)
    return a.reshape(h, w, 4)


def _uv_valid_mask(o, res, grow=2):
    """Texels covered by the UV islands of o at res x res (rows bottom-up), grown by `grow` texels so the bake's edge texels count."""
    uvs, A, B, Cc, _ = _uv_tris(o)
    m = _uv_coverage(uvs, A, B, Cc, res) > 0
    for _ in range(grow):
        g = m.copy()
        g[1:, :] |= m[:-1, :]; g[:-1, :] |= m[1:, :]; g[:, 1:] |= m[:, :-1]; g[:, :-1] |= m[:, 1:]
        m = g
    return m


def push_pull_fill(img, valid):
    """Fill the texels outside `valid` from their surroundings: an image pyramid of valid-weighted averages (push), then each empty
    texel takes the value of the coarsest level's estimate refined level by level (pull). Valid texels are returned unchanged."""
    c = img * valid[..., None]
    w = valid.astype(np.float32)
    levels = []
    while min(c.shape[:2]) > 1:
        levels.append((c, w))
        h2, w2 = c.shape[0] // 2 * 2, c.shape[1] // 2 * 2
        c = c[:h2:2, :w2:2] + c[1:h2:2, :w2:2] + c[:h2:2, 1:w2:2] + c[1:h2:2, 1:w2:2]
        w = w[:h2:2, :w2:2] + w[1:h2:2, :w2:2] + w[:h2:2, 1:w2:2] + w[1:h2:2, 1:w2:2]
    col = c / np.maximum(w, 1e-8)[..., None]
    for cl, wl in reversed(levels):
        cur = cl / np.maximum(wl, 1e-8)[..., None]
        up = np.repeat(np.repeat(col, 2, axis=0), 2, axis=1)
        if up.shape[0] < cur.shape[0] or up.shape[1] < cur.shape[1]:
            up = np.pad(up, ((0, cur.shape[0] - up.shape[0]), (0, cur.shape[1] - up.shape[1]), (0, 0)), mode="edge")
        up = up[:cur.shape[0], :cur.shape[1]]
        col = np.where((wl > 0)[..., None], cur, up)
    return np.where(valid[..., None], img, col)


def pad_image(img, valid, normal=False):
    """Push-pull padding of a Blender image in place (memory and its file). Returns the padded share of the texture."""
    px = _img_px(img)
    if px.shape[:2] != valid.shape:
        return None
    out = push_pull_fill(px[..., :3], valid)
    if normal:   # averaged normals are shorter than 1: re-normalise the filled texels
        nv = out * 2.0 - 1.0
        nv /= np.maximum(np.linalg.norm(nv, axis=2, keepdims=True), 1e-6)
        out = np.where(valid[..., None], out, nv * 0.5 + 0.5)
    px[..., :3] = out
    img.pixels.foreach_set(px.ravel())
    if img.filepath_raw:
        img.save()
    return round(float(1.0 - valid.mean()), 4)


def _seam_pairs(o, res):
    """Texel positions along both sides of every UV seam: (P1, P2) arrays of matching points (x, y in texels, rows bottom-up)."""
    bm = bmesh.new(); bm.from_mesh(o.data)
    vco = np.array([v.co[:] for v in bm.verts]) if bm.verts else np.zeros((1, 3))
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=max(float(np.linalg.norm(np.ptp(vco, axis=0))) * 1e-7, 1e-9))
    uvl = bm.loops.layers.uv.active
    p1, p2 = [], []
    if uvl is not None:
        for e in bm.edges:
            lf = e.link_loops
            if len(lf) != 2:
                continue
            l1, l2 = lf
            a1, b1 = np.array(l1[uvl].uv[:]), np.array(l1.link_loop_next[uvl].uv[:])
            a2, b2 = np.array(l2[uvl].uv[:]), np.array(l2.link_loop_next[uvl].uv[:])
            if np.linalg.norm(a1 - b2) < 1e-6 and np.linalg.norm(b1 - a2) < 1e-6:
                continue                                      # the same place in UV space: not a seam
            k = max(2, int(max(np.linalg.norm(b1 - a1), np.linalg.norm(a2 - b2)) * res) + 1)
            t = np.linspace(0.0, 1.0, k)[:, None]
            p1.append((a1 + t * (b1 - a1)) * res)            # a1 meets b2 and b1 meets a2 (the loops run opposite ways)
            p2.append((b2 + t * (a2 - b2)) * res)
    bm.free()
    if not p1:
        return None, None
    return np.concatenate(p1), np.concatenate(p2)


def _bilinear(px, P):
    h, w = px.shape[:2]
    x = np.clip(P[:, 0] - 0.5, 0, w - 1.001); y = np.clip(P[:, 1] - 0.5, 0, h - 1.001)
    x0, y0 = x.astype(np.int64), y.astype(np.int64); fx, fy = (x - x0)[:, None], (y - y0)[:, None]
    return (px[y0, x0] * (1 - fx) * (1 - fy) + px[y0, x0 + 1] * fx * (1 - fy) + px[y0 + 1, x0] * (1 - fx) * fy + px[y0 + 1, x0 + 1] * fx * fy)


def seam_blend(o, img, radius=6):
    """Pull the colour on both sides of every UV seam to their mean, fading linearly to nothing `radius` texels into each island.
    Returns how many seam points were blended."""
    px = _img_px(img)
    h, w = px.shape[:2]
    P1, P2 = _seam_pairs(o, w)
    if P1 is None:
        return 0
    c1, c2 = _bilinear(px[..., :3], P1), _bilinear(px[..., :3], P2)
    mean = (c1 + c2) / 2
    acc = np.zeros((h, w, 3), dtype=np.float64)
    wsum = np.zeros((h, w), dtype=np.float64)
    for P, D in ((P1, mean - c1), (P2, mean - c2)):
        cx, cy = P[:, 0].astype(np.int64), P[:, 1].astype(np.int64)
        for dy in range(-radius, radius + 1):
            for dx in range(-radius, radius + 1):
                wt = 1.0 - (dx * dx + dy * dy) ** 0.5 / (radius + 1)
                if wt <= 0:
                    continue
                x, y = np.clip(cx + dx, 0, w - 1), np.clip(cy + dy, 0, h - 1)
                np.add.at(acc, (y, x), D * wt)
                np.add.at(wsum, (y, x), wt)
    px[..., :3] = np.clip(px[..., :3] + (acc / np.maximum(wsum, 1.0)[..., None]).astype(np.float32), 0.0, 1.0)
    img.pixels.foreach_set(px.ravel())
    if img.filepath_raw:
        img.save()
    return int(len(P1))


def _load_painted(path, tex, colour=True):
    """A painted map (PNG, usual image orientation) as Blender pixels at tex x tex (RGBA float, Blender row order)."""
    im = bpy.data.images.load(path, check_existing=False)
    if not colour:
        im.colorspace_settings.name = "Non-Color"
    if tuple(im.size) != (tex, tex):
        im.scale(tex, tex)
    px = np.empty(tex * tex * 4, dtype=np.float32); im.pixels.foreach_get(px)
    bpy.data.images.remove(im)
    return px


def run_paint_prep(target, out_obj):
    """The approved UV mesh as one triangulated OBJ (world positions, Y up, its UVs) for Hunyuan3D 2.1 Paint; nothing is changed."""
    reset()
    import_glb(target)
    parts = [o for o in bpy.data.objects if o.type == "MESH"]
    if not parts:
        raise RuntimeError("the target holds no mesh")
    if any(not o.data.uv_layers for o in parts):
        raise RuntimeError("the target has a part without UVs: run the UV stage first")
    copies = []
    for o in parts:
        c = o.copy(); c.data = o.data.copy(); c.parent = None; c.matrix_world = o.matrix_world.copy(); _link(c); copies.append(c)
    _select_only(copies, copies[0])
    if len(copies) > 1:
        bpy.ops.object.join()
    j = bpy.context.view_layer.objects.active
    j.data.materials.clear()
    _select_only([j], j)
    bpy.ops.wm.obj_export(filepath=out_obj, export_selected_objects=True, export_uv=True, export_normals=False, export_materials=False,
                          export_triangulated_mesh=True, forward_axis="NEGATIVE_Z", up_axis="Y", apply_modifiers=False)
    emit({"mode": "paint_prep", "parts": len(parts), "faces": len(j.data.polygons), "vertices": len(j.data.vertices), "obj": out_obj})


def run_texture_bake(src, target, out_dir, cfg_path):
    """The pipeline's texture stage, mesh-first: bake the source's colour, surface detail (normal) and PBR channels onto the approved
    mesh's own UVs. The target's geometry and UVs are never changed: the bake runs on a joined copy, and the finished material is put on
    the untouched parts, then checked (positions and UVs compared). cfg: {"tex", "normal", "colors": source | picture, "picture"}."""
    import time
    t0 = time.time()
    cfg = json.load(open(cfg_path, encoding="utf-8"))
    tex = int(cfg.get("tex") or 2048)
    os.makedirs(os.path.join(out_dir, "textures"), exist_ok=True)
    reset()
    import_glb(src)
    hp = _one_object()
    hp.name = "texture_source"
    before_objs = set(bpy.data.objects)
    import_glb(target)
    parts = [o for o in bpy.data.objects if o not in before_objs and o.type == "MESH"]
    if not parts:
        raise RuntimeError("the target holds no mesh")
    if any(not o.data.uv_layers for o in parts):
        raise RuntimeError("the target has a part without UVs: run the UV stage first")
    keep = {o.name: (np.array([v.co[:] for v in o.data.vertices]),
                     np.array([d.uv[:] for d in o.data.uv_layers.active.data])) for o in parts}
    rep = {"mode": "texture_bake", "texture_size": tex, "parts": len(parts)}
    # the source in the target's frame: a target made before the Retopo placement fix (23 Nov 2026) sits on the origin
    smn, smx = bbox([hp]); tmn, tmx = bbox(parts)
    ssz, tsz = (smx - smn), (tmx - tmn)
    off = ((tmn + tmx) / 2 - (smn + smx) / 2)
    if off.length > 0.01 * tsz.length and max(abs(a - b) for a, b in zip(ssz, tsz)) < 0.05 * tsz.length:
        hp.location += Vector((off.x, off.y, off.z if abs(off.z) > 1e-9 else 0.0))
        bpy.context.view_layer.update()
        rep["aligned_source_by_bounds_m"] = [round(off.x, 4), round(off.y, 4), round(off.z, 4)]
        warnings.append(f"the source was {off.length * 1000:.0f} mm away from the target; aligned by their bounds")
    # where the colour comes from. A shape-only generator (Hunyuan3D 2.0 multi-view) gives a mesh without any colour: baking "its own
    # colours" then gives a grey texture that every map check passes (found by regression Test B, 23 Nov 2026: Delta E 35 in all views)
    own = "none"
    for s in hp.material_slots:
        mt = s.material
        if mt and mt.use_nodes and any(n.type == "TEX_IMAGE" and n.image for n in mt.node_tree.nodes):
            own = "texture"
    if own == "none" and getattr(hp.data, "color_attributes", None) and len(hp.data.color_attributes):
        own = "vertex colours"
    if own == "none":
        # plain material colours count when they carry colour: a hue, or several materials that differ. One neutral grey / white material
        # is glTF's default on a shape-only mesh, not colour (the ranger's Hunyuan3D mesh: counted as coloured, baked grey again)
        cols = []
        for s in hp.material_slots:
            mt = s.material
            bsdf = next((n for n in mt.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None) if mt and mt.use_nodes else None
            if bsdf and not bsdf.inputs["Base Color"].is_linked:
                cols.append(tuple(bsdf.inputs["Base Color"].default_value[:3]))
        hued = any(max(c) - min(c) > 0.05 for c in cols)
        differ = any(max(abs(a - b) for a, b in zip(c, cols[0])) > 0.05 for c in cols[1:])
        if hued or differ:
            own = "material colours"
    rep["source_colours"] = own
    want = cfg.get("colors") or "auto"
    views = {k: p for k, p in (cfg.get("views") or {}).items() if p and os.path.isfile(p)}
    if want == "auto":
        want = "source" if own != "none" else "views" if len(views) >= 2 else "picture" if cfg.get("picture") else "source"
    colours_from = "the generated model's own colours" if own != "none" else "none"
    if want == "views" and views:
        spec = os.path.join(out_dir, "views_spec.json")
        json.dump({"views": views}, open(spec, "w", encoding="utf-8"))
        try:
            rep["views_projection"] = project_views(hp, spec)
            colours_from = f"the reference views projected ({', '.join(sorted(views))})"
        except Exception as e:  # noqa
            rep["views_projection"] = {"skipped": str(e)}
    elif want == "picture" and cfg.get("picture") and os.path.isfile(cfg["picture"]):
        try:
            rep["picture_projection"] = project_reference(hp, cfg["picture"], "on")
            colours_from = "the reference picture projected"
        except Exception as e:  # noqa
            rep["picture_projection"] = {"skipped": str(e)}
    rep["colours_from"] = colours_from
    # bake onto a joined copy (one shared UV layout, one pass, so the bake margin never paints over another part's islands)
    copies = []
    for o in parts:
        c = o.copy(); c.data = o.data.copy(); _link(c); copies.append(c)
    _select_only(copies, copies[0])
    if len(copies) > 1:
        bpy.ops.object.join()
    tgt = bpy.context.view_layer.objects.active
    tgt.name = "bake_target"
    tgt.data.materials.clear()
    mn, mx = bbox([tgt])
    size = (mx - mn).length
    device = _gpu_bake_device()
    sc = bpy.context.scene
    sc.cycles.samples = 4
    bk = sc.render.bake
    bk.use_selected_to_active = True
    bk.cage_extrusion = size * 0.015
    bk.max_ray_distance = size * 0.05
    bk.margin = 16
    mat = bpy.data.materials.new("pipeline_texture"); mat.use_nodes = True
    tgt.data.materials.append(mat)
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    base_img = bpy.data.images.new("base_color", tex, tex, alpha=False)
    base = nt.nodes.new("ShaderNodeTexImage"); base.image = base_img
    _select_only([hp, tgt], tgt)
    nt.nodes.active = base
    tb = time.time()
    painted = cfg.get("painted") or {}
    if painted:
        # Hunyuan3D 2.1 Paint made the colour on these UVs already: no bake from the source (its normal map and occlusion still come
        # from the source below)
        base_img.pixels.foreach_set(_load_painted(painted["albedo"], tex, True))
        colours_from = painted.get("label") or "painted"
        rep["colours_from"] = colours_from
    else:
        bake_base_colour(hp, bk.cage_extrusion, 16)
    textures = []
    bp = os.path.join(out_dir, "textures", "base_color.png")
    base_img.filepath_raw = bp; base_img.file_format = "PNG"; base_img.save()
    nt.links.new(base.outputs["Color"], bsdf.inputs["Base Color"])
    textures.append({"file": "textures/base_color.png", "role": "base_color", "size": [tex, tex]})
    nimg = None
    if cfg.get("normal", True):
        nimg = bpy.data.images.new("normal", tex, tex, alpha=False)
        nimg.colorspace_settings.name = "Non-Color"
        nn = nt.nodes.new("ShaderNodeTexImage"); nn.image = nimg
        nt.nodes.active = nn
        bpy.ops.object.bake(type="NORMAL", normal_space="TANGENT", use_selected_to_active=True, cage_extrusion=bk.cage_extrusion, margin=16)
        npx = np.empty(tex * tex * 4, dtype=np.float32); nimg.pixels.foreach_get(npx); npx = npx.reshape(-1, 4)
        nv = npx[:, :3] * 2.0 - 1.0
        back = nv[:, 2] < 0.0
        if back.any():
            nv[back] = -nv[back]; npx[:, :3] = nv * 0.5 + 0.5; nimg.pixels.foreach_set(npx.ravel())
        rep["normal_map_turned_around"] = round(float(back.mean()), 4)
        npath = os.path.join(out_dir, "textures", "normal.png")
        nimg.filepath_raw = npath; nimg.file_format = "PNG"; nimg.save()
        nm = nt.nodes.new("ShaderNodeNormalMap")
        nt.links.new(nn.outputs["Color"], nm.inputs["Color"]); nt.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])
        textures.append({"file": "textures/normal.png", "role": "normal", "size": [tex, tex]})
    pbr = bake_pbr_channels(hp, nt, tex, out_dir, bk.cage_extrusion)
    rep["pbr"] = {ch: ("map" if "image" in v else v.get("constant")) for ch, v in pbr.items()}
    ovr = {}
    if painted:
        for ch in ("roughness", "metallic"):
            if painted.get(ch) and os.path.isfile(painted[ch]):
                ovr[ch] = _load_painted(painted[ch], tex, False)[0::4].copy()
                rep["pbr"][ch] = "painted"
    for e in wire_pbr(nt, bsdf, pbr, tex, out_dir, ovr, "separate map, painted by Hunyuan3D 2.1 Paint" if ovr else None):
        textures.append({"file": e["file"], "role": "+".join(e.get("roles") or []) or "orm", "size": e.get("size")})
    rep["bake"] = {"device": device, "seconds": round(time.time() - tb, 1)}
    # texture fixing (redesign Batch 5, #63): seam blend on the colour, then push-pull padding of every map's empty space
    if cfg.get("fix", True):
        tf = time.time()
        fix = {}
        try:
            if cfg.get("seam_blend"):
                # off by default. Measured on the rock chest at 4096: seams were already continuous at full resolution (p95 colour
                # difference 0.017); the 0.135 of the 512 px check came from the downscale mixing in empty texels and neighbouring
                # islands (cause 1, fixed by the padding below). The blend made the full-resolution p95 slightly worse (0.022).
                fix["seams_before_full_res"] = _seam_mismatch(tgt, base_img, tex)
                radius = int(cfg.get("seam_radius") or max(6, round(6 * tex / 1024)))
                fix["seam_radius_texels"] = radius
                fix["seam_points_blended"] = seam_blend(tgt, base_img, radius)
            valid = _uv_valid_mask(tgt, tex)
            padded = {}
            for n in nt.nodes:
                if n.type == "TEX_IMAGE" and n.image and tuple(n.image.size) == (tex, tex):
                    padded[os.path.basename(n.image.filepath_raw) or n.image.name] = pad_image(n.image, valid, normal=(n.image == nimg))
            tdir = os.path.join(out_dir, "textures")
            for f in sorted(os.listdir(tdir)):                 # the separate channel files (occlusion, roughness, metallic) too
                if f.endswith(".png") and f not in padded:
                    im = bpy.data.images.load(os.path.join(tdir, f), check_existing=True)
                    if tuple(im.size) == (tex, tex):
                        padded[f] = pad_image(im, valid, normal="normal" in f)
            mimg = bpy.data.images.new("uv_mask", tex, tex, alpha=False)
            mp = np.repeat(valid.astype(np.float32)[..., None], 4, axis=2); mp[..., 3] = 1.0
            mimg.pixels.foreach_set(mp.ravel()); mimg.filepath_raw = os.path.join(out_dir, "uv_mask.png"); mimg.file_format = "PNG"; mimg.save()
            fix["padded_share"] = round(float(1.0 - valid.mean()), 4)
            fix["padded_maps"] = sorted(padded)
        except Exception as e:  # noqa
            fix["error"] = f"{type(e).__name__}: {e}"
            warnings.append("texture fixing failed: " + fix["error"])
        fix["seconds"] = round(time.time() - tf, 1)
        rep["fix"] = fix
    # checks on the baked maps (on the joined copy: same UVs as the parts)
    try:
        rep["map_checks"] = uv_texture_checks(tgt, base_img, nimg, map_res=tex)
    except Exception as e:  # noqa
        rep["map_checks"] = {"verdict": "skipped", "reasons": [str(e)]}
    try:
        rep["seams"] = _seam_mismatch(tgt, base_img)
        rep["seams_full_res"] = _seam_mismatch(tgt, base_img, tex)
    except Exception as e:  # noqa
        rep["seams"] = {"skipped": str(e)}
    bpy.data.objects.remove(tgt, do_unlink=True)
    bpy.data.objects.remove(hp, do_unlink=True)
    # the finished material on the untouched parts
    for o in parts:
        o.data.materials.clear()
        o.data.materials.append(mat)
    unchanged = all(np.array_equal(keep[o.name][0], np.array([v.co[:] for v in o.data.vertices])) and
                    np.array_equal(keep[o.name][1], np.array([d.uv[:] for d in o.data.uv_layers.active.data])) for o in parts)
    rep["geometry_and_uvs_unchanged"] = bool(unchanged)
    renders = {}
    for view in SIDE_VIEWS:
        try:
            cam = _render_side(parts, view, os.path.join(out_dir, f"render_{view}.png"))
            bpy.data.objects.remove(cam, do_unlink=True)
            renders[view] = f"render_{view}.png"
        except Exception as e:  # noqa
            warnings.append(f"render {view} failed: {e}")
    rep["renders"] = renders
    roots = [x for x in bpy.data.objects if x.type != "MESH" and any(c in parts for c in x.children_recursive)]
    _select_only(parts + roots, parts[0])
    bpy.ops.export_scene.gltf(filepath=os.path.join(out_dir, "textured.glb"), export_format="GLB", use_selection=True)
    rep.update({"textures": textures, "warnings": warnings, "seconds": round(time.time() - t0, 1)})
    emit(rep)


def run_render_side(src, out_png, view, res):
    """One textured side picture of a model (for a region edit), with the camera written next to it as JSON."""
    reset()
    import_glb(src)
    objs = meshes()
    cam = _render_side(objs, view, out_png, int(res))
    info = {"view": view, "location": list(cam.location), "rotation": list(cam.rotation_euler), "ortho_scale": cam.data.ortho_scale,
            "res": int(res)}
    json.dump(info, open(out_png + ".json", "w", encoding="utf-8"))
    emit({"png": out_png, "camera": info})


def run_project_edit(textured, edited_png, mask_png, out_dir, cfg_path):
    """Put an edited side picture back onto the base-colour map, only where the mask is set and the surface is visible from that side
    (the camera of run_render_side, recreated from the same bounds). Every other texel, map, the geometry and the UVs stay as they were."""
    cfg = json.load(open(cfg_path, encoding="utf-8"))
    view, res = cfg["view"], int(cfg.get("res") or 768)
    os.makedirs(os.path.join(out_dir, "textures"), exist_ok=True)
    reset()
    import_glb(textured)
    parts = meshes()
    cam = _side_camera(parts, view, res)
    bpy.context.view_layer.update()
    from bpy_extras.object_utils import world_to_camera_view
    from mathutils.bvhtree import BVHTree
    dg = bpy.context.evaluated_depsgraph_get()
    mat = parts[0].material_slots[0].material if parts[0].material_slots else None
    node = next((n for n in mat.node_tree.nodes if n.type == "TEX_IMAGE" and n.image and n.image.name.lower().startswith("base")), None) if mat else None
    if node is None:
        node = next((n for n in mat.node_tree.nodes if n.type == "TEX_IMAGE" and n.image), None) if mat else None
    if node is None:
        raise RuntimeError("the textured model has no base-colour map")
    img = node.image
    W, H = img.size
    tex = np.empty(W * H * 4, dtype=np.float32); img.pixels.foreach_get(tex); tex = tex.reshape(H, W, 4)
    ed = bpy.data.images.load(edited_png); ew, eh = ed.size
    epx = np.empty(ew * eh * 4, dtype=np.float32); ed.pixels.foreach_get(epx); epx = epx.reshape(eh, ew, 4)
    mk = bpy.data.images.load(mask_png); mw_, mh_ = mk.size
    mpx = np.empty(mw_ * mh_ * 4, dtype=np.float32); mk.pixels.foreach_get(mpx); mpx = mpx.reshape(mh_, mw_, 4)[..., 0]
    tree_objs = []
    verts, polys = [], []
    for o in parts:
        base_i = len(verts)
        verts += [o.matrix_world @ v.co for v in o.data.vertices]
        polys += [[base_i + i for i in p.vertices] for p in o.data.polygons]
    tree = BVHTree.FromPolygons(verts, polys)
    changed = 0
    sc = bpy.context.scene
    camloc = cam.location.copy()
    fwd = (cam.rotation_euler.to_matrix() @ Vector((0.0, 0.0, -1.0))).normalized()
    used_y, used_x = [], []
    for o in parts:
        iy, ix, pos, fc = _texel_positions(o, W)
        if not len(iy):
            continue
        used_y.append(np.asarray(iy)); used_x.append(np.asarray(ix))
        for k in range(len(iy)):
            p = Vector(pos[k])
            c = world_to_camera_view(sc, cam, p)
            if not (0 <= c.x < 1 and 0 <= c.y < 1):
                continue
            mx_, my_ = int(c.x * mw_), int(c.y * mh_)
            wgt = float(mpx[min(my_, mh_ - 1), min(mx_, mw_ - 1)])
            if wgt < 0.02:
                continue
            # visible from this side: the ray from in front of the point toward it (orthographic: along the view direction) hits it first
            start = p - fwd * ((p - camloc).dot(fwd))
            hit = tree.ray_cast(start, fwd, (p - start).length * 1.01 + 1e-4)
            if hit[0] is None or (hit[0] - p).length > 1e-3 * max(1e-6, (cam.data.ortho_scale or 1.0)) * 5:
                continue
            ex, ey = int(c.x * ew), int(c.y * eh)
            col = epx[min(ey, eh - 1), min(ex, ew - 1), :3]
            tex[iy[k], ix[k], :3] = tex[iy[k], ix[k], :3] * (1 - wgt) + col * wgt
            changed += 1
    img.pixels.foreach_set(tex.ravel())
    unbaked = None
    if used_y:                    # the edited map measured again the way the bake's map check does (used texels left black)
        uy, ux = np.concatenate(used_y), np.concatenate(used_x)
        lum = tex[uy, ux, :3] @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
        unbaked = round(float((lum < 0.004).mean()), 4)
    path = os.path.join(out_dir, "textures", "base_color.png")
    img.filepath_raw = path; img.file_format = "PNG"; img.save()
    # an image imported from a GLB is packed, and the exporter writes the packed bytes, not the edited pixels: put the saved map in
    new = bpy.data.images.load(path)
    new.name = img.name + "_edited"
    for mt in bpy.data.materials:
        if mt.use_nodes:
            for n in mt.node_tree.nodes:
                if n.type == "TEX_IMAGE" and n.image == img:
                    n.image = new
    _select_only(parts + [x for x in bpy.data.objects if x.type != "MESH"], parts[0])
    bpy.ops.export_scene.gltf(filepath=os.path.join(out_dir, "textured.glb"), export_format="GLB", use_selection=True)
    emit({"mode": "project_edit", "view": view, "texels_changed": changed, "texture_size": [W, H], "unbaked_colour_area": unbaked,
          "warnings": warnings})

try:
    if mode == "process":
        run_process(argv[1], argv[2])
    elif mode == "verify":
        run_verify(argv[1])
    elif mode == "retopo":
        run_retopo(argv[1], argv[2], int(argv[3]), int(argv[4]), int(argv[5]), float(argv[6]), argv[7] == "1", argv[8] if len(argv) > 8 and argv[8] != "-" else None,
                   argv[9] if len(argv) > 9 else "auto", argv[10] if len(argv) > 10 and argv[10] != "-" else None,
                   argv[11] if len(argv) > 11 else "model", argv[12] if len(argv) > 12 else "auto")
    elif mode == "edit":
        run_edit(argv[1], argv[2], argv[3], argv[4])
    elif mode == "selftest":
        run_selftest(argv[1])
    elif mode == "selftest_colour":
        run_selftest_colour(argv[1])
    elif mode == "selftest_components":
        run_selftest_components(argv[1])
    elif mode == "export_pack":
        run_export_pack(argv[1])
    elif mode == "assemble":
        run_assemble(argv[1], argv[2])
    elif mode == "carve":
        run_carve(argv[1], argv[2], argv[3])
    elif mode == "retopo_geometry":
        run_retopo(argv[1], argv[2], int(argv[3]), 1024, int(argv[4]), float(argv[5]), False, None, "off", None, "model", "off",
                   geometry_only=True, topology=argv[6] if len(argv) > 6 else "quad")
    elif mode == "uv_unwrap":
        run_uv(argv[1], argv[2], argv[3])
    elif mode == "combine_parts":
        run_combine_parts(argv[1], argv[2])
    elif mode == "views_preview":                 # diagnosis: the source with the reference views projected, before any bake
        reset(); import_glb(argv[1]); _hp = _one_object()
        _r = project_views(_hp, argv[2])
        activate_base_colour_nodes([_hp])
        for _v in ("front", "back", "left", "right"):
            _render_side([_hp], _v, os.path.join(argv[3], f"proj_{_v}.png"))
        emit(_r)
    elif mode == "segment_body":
        run_segment_body(argv[1], argv[2], argv[3])
    elif mode == "pipeline_export":
        run_pipeline_export(argv[1])
    elif mode == "texture_bake":
        run_texture_bake(argv[1], argv[2], argv[3], argv[4])
    elif mode == "paint_prep":
        run_paint_prep(argv[1], argv[2])
    elif mode == "render_side":
        run_render_side(argv[1], argv[2], argv[3], argv[4] if len(argv) > 4 else 768)
    elif mode == "project_edit":
        run_project_edit(argv[1], argv[2], argv[3], argv[4], argv[5])
    elif mode == "segment":
        run_segment(argv[1], argv[2], argv[3])
    elif mode == "parts_edit":
        run_parts_edit(argv[1], argv[2], argv[3])
    elif mode == "silhouettes":
        run_silhouettes(argv[1], argv[2], int(argv[3]) if len(argv) > 3 else 512, float(argv[4]) if len(argv) > 4 else 0.0,
                        int(argv[5]) if len(argv) > 5 else 0)
    elif mode == "wire":
        run_wire(argv[1], argv[2], argv[3] if len(argv) > 3 else 1024, argv[4] if len(argv) > 4 else "wire")
    else:
        raise RuntimeError(f"unknown mode {mode}")
except Exception as e:
    emit({"error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()[-1500:]})
    sys.exit(1)
