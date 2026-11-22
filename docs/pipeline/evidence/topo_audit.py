"""Topology audit of a GLB (Blender headless). argv after --: in.glb out.json"""
import sys, json
import bpy, bmesh

a = sys.argv[sys.argv.index("--") + 1:]
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=a[0])
res = {"file": a[0], "objects": []}
for o in [o for o in bpy.context.scene.objects if o.type == "MESH"]:
    bm = bmesh.new(); bm.from_mesh(o.data)
    nv0 = len(bm.verts)
    boundary = sum(1 for e in bm.edges if len(e.link_faces) == 1)
    nonman = sum(1 for e in bm.edges if len(e.link_faces) > 2)
    wire = sum(1 for e in bm.edges if len(e.link_faces) == 0)
    # winding: a manifold edge used in the same direction by both faces = inconsistent orientation
    incons = 0
    for e in bm.edges:
        if len(e.link_faces) == 2:
            dirs = []
            for f in e.link_faces:
                for l in f.loops:
                    if l.edge == e:
                        dirs.append(l.vert == e.verts[0])
            if len(dirs) == 2 and dirs[0] == dirs[1]:
                incons += 1
    degenerate = sum(1 for f in bm.faces if f.calc_area() < 1e-12)
    # duplicate vertices (same position): merge by a tiny distance on a copy
    bm2 = bm.copy()
    bmesh.ops.remove_doubles(bm2, verts=bm2.verts, dist=1e-6)
    dup = nv0 - len(bm2.verts)
    b2_boundary = sum(1 for e in bm2.edges if len(e.link_faces) == 1)
    bm2.free()
    # connected pieces
    seen, pieces = set(), []
    for v in bm.verts:
        if v.index in seen:
            continue
        stack, n = [v], 0
        seen.add(v.index)
        while stack:
            x = stack.pop(); n += 1
            for e in x.link_edges:
                y = e.other_vert(x)
                if y.index not in seen:
                    seen.add(y.index); stack.append(y)
        pieces.append(n)
    pieces.sort(reverse=True)
    vol = bm.calc_volume(signed=True)
    res["objects"].append({"name": o.name, "verts": nv0, "faces": len(bm.faces), "edges": len(bm.edges), "boundary_edges": boundary,
                           "non_manifold_edges": nonman, "wire_edges": wire, "inconsistent_winding_edges": incons, "degenerate_faces": degenerate,
                           "duplicate_vertices": dup, "boundary_edges_after_merging_duplicates": b2_boundary,
                           "pieces": len(pieces), "largest_pieces_verts": pieces[:6], "signed_volume": round(vol, 6)})
    bm.free()
json.dump(res, open(a[1], "w"), indent=1)
