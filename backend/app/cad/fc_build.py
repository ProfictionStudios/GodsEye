"""Runs INSIDE FreeCADCmd (FreeCAD 1.1, OCCT 7.8, Python 3.11). God's Eye's CAD kernel side.

Job file: env GE_CAD_JOB = path of a JSON {"op": "build" | "export", ...}. Result: JSON written to job["result"].

build  : spec (normalised by app/cad/spec.py: mm / degrees, expressions already 'Params.x') -> FreeCAD document:
         a Spreadsheet 'Params' with one aliased cell per parameter, an App::Part 'Assembly', one PartDesign::Body per component,
         real PartDesign features (sketches with named dimension constraints bound to the spreadsheet, Pad, Pocket, Hole, Revolution,
         AdditiveLoft, AdditivePipe, primitives, Fillet, Chamfer, Thickness, LinearPattern, PolarPattern, Mirrored).
         Then validation (BREP validity, solids, closed shells, open / non-manifold edges, BOP check for self-intersections,
         feature validity, units sanity, missing components, overlaps between components), mass properties, the feature tree,
         and view data for the viewer (triangles per face with face ids, true BREP edges). Saves model.FCStd.
export : opens model.FCStd and writes STEP (AP203 / AP214 / AP242), STL (binary / ASCII, tolerance, units, scale), OBJ, 3MF, BREP,
         FCStd, and per-component STL for Blender (FBX / GLB). Every file is read back and checked before it is reported.
"""
import json, math, os, re, shutil, sys, time, traceback

import FreeCAD as App
import Part, Sketcher

V = App.Vector
JOB = json.load(open(os.environ["GE_CAD_JOB"], encoding="utf-8"))
RES = {"ok": False, "errors": [], "warnings": []}
DENSITY = {"steel": 7.85, "stainless steel": 8.0, "aluminium": 2.70, "aluminum": 2.70, "brass": 8.5, "copper": 8.96, "titanium": 4.5,
           "abs": 1.04, "pla": 1.24, "petg": 1.27, "nylon": 1.15, "polycarbonate": 1.2, "rubber": 1.2, "wood": 0.7, "glass": 2.5,
           "cast iron": 7.2, "acrylic": 1.18, "resin": 1.15}


def density(mat):
    m = (mat or "").lower()
    for k, d in DENSITY.items():
        if k in m:
            return d
    return None


# ------------------------------------------------------------------ values and expressions
def val(v, default=0.0):
    """A spec number: plain number, or {'value': n, 'expr': 'Params.x*2'}."""
    if isinstance(v, dict):
        return float(v.get("value", default))
    if v is None:
        return float(default)
    return float(v)


def bind(obj, prop, v, default=0.0, scale=1.0):
    """Set obj.prop to the number and, when the spec gave an expression, bind it so the FreeCAD file stays parametric."""
    x = val(v, default) * scale
    try:
        setattr(obj, prop, x)
    except Exception:
        pass
    if isinstance(v, dict) and v.get("expr"):
        try:
            obj.setExpression(prop, v["expr"] if scale == 1.0 else f"({v['expr']}) * {scale}")
        except Exception as e:
            RES["warnings"].append(f"{obj.Name}.{prop}: expression not bound ({e})")
    return x


def bind_path(obj, path, v):
    if isinstance(v, dict) and v.get("expr"):
        try:
            obj.setExpression(path, v["expr"])
        except Exception as e:
            RES["warnings"].append(f"{obj.Name}{path}: expression not bound ({e})")


# ------------------------------------------------------------------ document setup
def params_sheet(doc, params):
    sh = doc.addObject("Spreadsheet::Sheet", "Params")
    aliases = {}
    for i, (name, p) in enumerate(params.items(), start=1):
        sh.set(f"A{i}", name)
        v = float(p.get("value", 0))
        # unitless cells (mm / degrees by convention): with "100 mm" cells, 'Params.r - 15' failed as mm minus a plain number
        sh.set(f"B{i}", f"={v}")
        sh.set(f"C{i}", str(p.get("desc") or "")[:120])
        try:
            sh.setAlias(f"B{i}", name)
            aliases[name] = name
        except Exception:
            RES["warnings"].append(f"parameter name '{name}' is not a valid FreeCAD alias; it is kept as a plain value")
    return sh


def plane(body, which):
    role = {"XY": "XY_Plane", "XZ": "XZ_Plane", "YZ": "YZ_Plane"}[(which or "XY").upper()]
    return next(f for f in body.Origin.OriginFeatures if f.Role == role)


def axis(body, which):
    role = {"X": "X_Axis", "Y": "Y_Axis", "Z": "Z_Axis"}[(which or "Z").upper()]
    return next(f for f in body.Origin.OriginFeatures if f.Role == role)


def new_sketch(body, f, name):
    sk = body.newObject("Sketcher::SketchObject", name)
    sk.AttachmentSupport = [(plane(body, f.get("plane", "XY")), "")]
    sk.MapMode = "FlatFace"
    ox, oy, off = val(f.get("x")), val(f.get("y")), val(f.get("offset"))
    sk.AttachmentOffset = App.Placement(V(ox, oy, off), App.Rotation())
    bind_path(sk, ".AttachmentOffset.Base.x", f.get("x"))
    bind_path(sk, ".AttachmentOffset.Base.y", f.get("y"))
    bind_path(sk, ".AttachmentOffset.Base.z", f.get("offset"))
    return sk


def named(sk, c, name, v):
    i = sk.addConstraint(c)
    try:
        sk.renameConstraint(i, name)
        bind_path(sk, f".Constraints.{name}", v)
    except Exception:
        pass
    return i


def profile_geometry(sk, prof, tag):
    """Draw a profile in a sketch. rect / circle / circles / polygon / slot. Dimensions are named constraints (bound to Params)."""
    kind = prof.get("shape", "rect")
    if kind == "rect":
        w, h = val(prof.get("w"), 10), val(prof.get("h"), 10)
        pts = [V(-w / 2, -h / 2, 0), V(w / 2, -h / 2, 0), V(w / 2, h / 2, 0), V(-w / 2, h / 2, 0)]
        for i in range(4):
            sk.addGeometry(Part.LineSegment(pts[i], pts[(i + 1) % 4]))
        for i in range(4):
            sk.addConstraint(Sketcher.Constraint("Coincident", i, 2, (i + 1) % 4, 1))
        sk.addConstraint(Sketcher.Constraint("Horizontal", 0)); sk.addConstraint(Sketcher.Constraint("Horizontal", 2))
        sk.addConstraint(Sketcher.Constraint("Vertical", 1)); sk.addConstraint(Sketcher.Constraint("Vertical", 3))
        sk.addConstraint(Sketcher.Constraint("Symmetric", 0, 1, 2, 1, -1, 1))
        named(sk, Sketcher.Constraint("DistanceX", 0, 1, 0, 2, w), f"{tag}_w", prof.get("w"))
        named(sk, Sketcher.Constraint("DistanceY", 1, 1, 1, 2, h), f"{tag}_h", prof.get("h"))
    elif kind in ("circle", "circles"):
        centres = prof.get("positions") or [[0, 0]]
        d = prof.get("d") if prof.get("d") is not None else {"value": 2 * val(prof.get("r"), 5)}
        for k, (cx, cy) in enumerate(centres):
            g = sk.addGeometry(Part.Circle(V(val(cx), val(cy), 0), V(0, 0, 1), val(d) / 2))
            named(sk, Sketcher.Constraint("Diameter", g, val(d)), f"{tag}_d{k}", d)
            named(sk, Sketcher.Constraint("DistanceX", -1, 1, g, 3, val(cx)), f"{tag}_x{k}", cx)
            named(sk, Sketcher.Constraint("DistanceY", -1, 1, g, 3, val(cy)), f"{tag}_y{k}", cy)
    elif kind == "polygon":
        pts = [V(val(x), val(y), 0) for x, y in prof["points"]]
        n = len(pts)
        for i in range(n):
            sk.addGeometry(Part.LineSegment(pts[i], pts[(i + 1) % n]))
        for i in range(n):
            sk.addConstraint(Sketcher.Constraint("Coincident", i, 2, (i + 1) % n, 1))
    elif kind == "slot":
        L, W = val(prof.get("length"), 20), val(prof.get("width"), 6)
        r, a = W / 2, (L - W) / 2
        sk.addGeometry(Part.LineSegment(V(-a, -r, 0), V(a, -r, 0)))
        sk.addGeometry(Part.ArcOfCircle(Part.Circle(V(a, 0, 0), V(0, 0, 1), r), -math.pi / 2, math.pi / 2))
        sk.addGeometry(Part.LineSegment(V(a, r, 0), V(-a, r, 0)))
        sk.addGeometry(Part.ArcOfCircle(Part.Circle(V(-a, 0, 0), V(0, 0, 1), r), math.pi / 2, 3 * math.pi / 2))
    else:
        raise ValueError(f"unknown profile shape '{kind}'")


def curve_type(e):
    """The edge's curve class; some edges made by fillets / booleans have no curve OCCT can name (22 Nov 2026: it aborted a build)."""
    try:
        return e.Curve.__class__.__name__
    except Exception:
        return "Other"


# ------------------------------------------------------------------ edge / face selectors (re-chosen at every build: no fragile names)
def pick_edges(shape, sel):
    bb = shape.BoundBox
    tol = max(1e-3, 1e-4 * bb.DiagonalLength)
    out = []
    for i, e in enumerate(shape.Edges):
        cls = curve_type(e)
        z0, z1 = e.Vertexes[0].Point.z, e.Vertexes[-1].Point.z
        ok = False
        if sel == "all":
            ok = True
        elif sel == "vertical":
            ok = cls == "Line" and abs(e.tangentAt(e.FirstParameter).normalize().z) > 0.999
        elif sel == "top":
            ok = abs(z0 - bb.ZMax) < tol and abs(z1 - bb.ZMax) < tol and abs(e.BoundBox.ZMax - bb.ZMax) < tol
        elif sel == "bottom":
            ok = abs(z0 - bb.ZMin) < tol and abs(z1 - bb.ZMin) < tol and abs(e.BoundBox.ZMin - bb.ZMin) < tol
        elif sel == "circular":
            ok = cls == "Circle"
        elif sel == "outer":
            ok = (abs(e.BoundBox.XMin - bb.XMin) < tol or abs(e.BoundBox.XMax - bb.XMax) < tol or
                  abs(e.BoundBox.YMin - bb.YMin) < tol or abs(e.BoundBox.YMax - bb.YMax) < tol)
        if ok:
            out.append(f"Edge{i + 1}")
    return out


def pick_faces(shape, sel):
    bb = shape.BoundBox
    tol = max(1e-3, 1e-4 * bb.DiagonalLength)
    out = []
    for i, f in enumerate(shape.Faces):
        if sel == "top" and abs(f.BoundBox.ZMin - bb.ZMax) < tol:
            out.append(f"Face{i + 1}")
        elif sel == "bottom" and abs(f.BoundBox.ZMax - bb.ZMin) < tol:
            out.append(f"Face{i + 1}")
    return out


# ------------------------------------------------------------------ features
PRIMS = {"box": "Box", "cylinder": "Cylinder", "cone": "Cone", "sphere": "Sphere", "torus": "Torus"}


def tip_shape(body):
    return body.Tip.Shape if body.Tip else Part.Shape()


def build_feature(doc, body, f, idx, made):
    op = f["op"]
    fid = f.get("id") or f"{op}{idx:03d}"
    name = re.sub(r"[^A-Za-z0-9_]", "_", fid)
    vol_before = tip_shape(body).Volume if body.Tip else 0.0
    obj = None
    if op in PRIMS:
        kind = ("Subtractive" if f.get("subtract") else "Additive") + PRIMS[op]
        obj = body.newObject(f"PartDesign::{kind}", name)
        if op == "box":
            L, W, H = bind(obj, "Length", f.get("length"), 10), bind(obj, "Width", f.get("width"), 10), bind(obj, "Height", f.get("height"), 10)
            dx, dy = (-L / 2, -W / 2) if f.get("centered", True) else (0, 0)
        else:
            if op in ("cylinder",):
                bind(obj, "Radius", f.get("radius"), 5); bind(obj, "Height", f.get("height"), 10)
            elif op == "cone":
                bind(obj, "Radius1", f.get("radius1"), 5); bind(obj, "Radius2", f.get("radius2"), 0); bind(obj, "Height", f.get("height"), 10)
            elif op == "sphere":
                bind(obj, "Radius", f.get("radius"), 5)
            elif op == "torus":
                bind(obj, "Radius1", f.get("radius1"), 10); bind(obj, "Radius2", f.get("radius2"), 2)
            dx = dy = 0
        obj.AttachmentSupport = [(plane(body, "XY"), "")]
        obj.MapMode = "FlatFace"
        rot = App.Rotation(val(f.get("rz")), val(f.get("ry")), val(f.get("rx")))
        obj.AttachmentOffset = App.Placement(V(val(f.get("x")) + dx, val(f.get("y")) + dy, val(f.get("z"))), rot)
        for ax in "xyz":
            if not (op == "box" and ax in "xy" and f.get("centered", True)):   # a centred box's x/y also include -L/2, -W/2
                bind_path(obj, f".AttachmentOffset.Base.{ax}", f.get(ax))
    elif op in ("pad", "pocket", "hole"):
        sk = new_sketch(body, f, f"Sketch_{name}")
        prof = f.get("profile") or {"shape": "circles", "positions": f.get("positions") or [[0, 0]], "d": f.get("diameter")}
        profile_geometry(sk, prof, name)
        if op == "pad":
            obj = body.newObject("PartDesign::Pad", name); obj.Profile = sk
            bind(obj, "Length", f.get("length"), 10)
            obj.Midplane = bool(f.get("midplane")); obj.Reversed = bool(f.get("reversed"))
        elif op == "hole" and f.get("thread"):
            obj = body.newObject("PartDesign::Hole", name); obj.Profile = sk
            obj.Threaded = True; obj.ModelThread = True
            want = str(f["thread"]).strip().upper().replace(" ", "")
            obj.ThreadType = "ISOMetricProfile"
            sizes = obj.getEnumerationsOfProperty("ThreadSize")
            match = next((s for s in sizes if s.upper() == want), None) or next((s for s in sizes if s.upper().split("X")[0] == want.split("X")[0]), None)
            if not match:   # a fine pitch (M10x1.25) lives in the fine-thread table
                obj.ThreadType = "ISOMetricFineProfile"
                sizes = obj.getEnumerationsOfProperty("ThreadSize")
                match = next((s for s in sizes if s.upper() == want), None)
            if not match:
                raise ValueError(f"thread '{f['thread']}' is not an ISO metric size FreeCAD knows (e.g. M6, M10, M10x1.25)")
            obj.ThreadSize = match   # FreeCAD sets the nominal diameter and pitch from the size
            if f.get("through", True):
                obj.DepthType = "ThroughAll"
            else:
                obj.DepthType = "Dimension"; bind(obj, "Depth", f.get("depth"), 10)
        else:
            obj = body.newObject("PartDesign::Pocket", name); obj.Profile = sk
            if f.get("through", op == "hole") or f.get("depth") is None:
                obj.Type = "ThroughAll"; obj.Midplane = True
            else:
                obj.Type = "Length"; bind(obj, "Length", f.get("depth"), 5); obj.Reversed = bool(f.get("reversed"))
    elif op == "revolve":
        sk = new_sketch(body, {**f, "plane": "XZ"}, f"Sketch_{name}")
        profile_geometry(sk, {"shape": "polygon", "points": f["points"]}, name)
        obj = body.newObject("PartDesign::Revolution" if not f.get("subtract") else "PartDesign::Groove", name)
        obj.Profile = sk; obj.ReferenceAxis = (sk, ["V_Axis"]); bind(obj, "Angle", f.get("angle"), 360)
    elif op == "loft":
        secs = []
        for k, s in enumerate(f["sections"]):
            sk = new_sketch(body, {"plane": "XY", "offset": s.get("offset"), "x": s.get("x"), "y": s.get("y")}, f"Sketch_{name}_{k}")
            profile_geometry(sk, s, f"{name}_s{k}")
            secs.append(sk)
        obj = body.newObject("PartDesign::AdditiveLoft", name); obj.Profile = secs[0]; obj.Sections = secs[1:]
        obj.Ruled = bool(f.get("ruled"))
    elif op == "sweep":
        path = body.newObject("Sketcher::SketchObject", f"Path_{name}")
        path.AttachmentSupport = [(plane(body, "XZ"), "")]; path.MapMode = "FlatFace"
        pts = [V(val(x), val(z), 0) for x, z in f["path"]]
        for i in range(len(pts) - 1):
            path.addGeometry(Part.LineSegment(pts[i], pts[i + 1]))
        for i in range(len(pts) - 2):
            path.addConstraint(Sketcher.Constraint("Coincident", i, 2, i + 1, 1))
        sk = new_sketch(body, {"plane": "XY", "x": f["path"][0][0], "y": 0, "offset": f["path"][0][1]}, f"Sketch_{name}")
        profile_geometry(sk, {"shape": "circle", "d": {"value": 2 * val(f.get("radius"), 2)}}, name)
        obj = body.newObject("PartDesign::AdditivePipe", name); obj.Profile = sk
        obj.Spine = (path, [f"Edge{i + 1}" for i in range(len(pts) - 1)]); obj.Mode = "Frenet"
    elif op in ("fillet", "chamfer"):
        base = body.Tip
        edges = pick_edges(base.Shape, f.get("edges", "vertical"))
        if not edges:
            raise ValueError(f"{fid}: no edges match '{f.get('edges', 'vertical')}'")
        obj = body.newObject("PartDesign::Fillet" if op == "fillet" else "PartDesign::Chamfer", name)
        obj.Base = (base, edges)
        bind(obj, "Radius" if op == "fillet" else "Size", f.get("radius") if op == "fillet" else f.get("size"), 1)
    elif op == "shell":
        base = body.Tip
        faces = pick_faces(base.Shape, f.get("open", "top")) if f.get("open", "top") else []
        obj = body.newObject("PartDesign::Thickness", name)
        obj.Base = (base, faces); bind(obj, "Value", f.get("thickness"), 2); obj.Reversed = True
    elif op in ("linear_pattern", "polar_pattern", "mirror"):
        originals = [made[o] for o in (f.get("features") or []) if o in made]
        if not originals:
            raise ValueError(f"{fid}: it repeats no known feature ({f.get('features')})")
        if op == "linear_pattern":
            obj = body.newObject("PartDesign::LinearPattern", name); obj.Originals = originals
            obj.Direction = (axis(body, f.get("direction", "X")), [""])
            n = int(val(f.get("count"), 2)); obj.Occurrences = n
            obj.Length = val(f.get("spacing"), 10) * (n - 1)
        elif op == "polar_pattern":
            obj = body.newObject("PartDesign::PolarPattern", name); obj.Originals = originals
            obj.Axis = (axis(body, f.get("axis", "Z")), [""]); obj.Angle = val(f.get("angle"), 360); obj.Occurrences = int(val(f.get("count"), 4))
        else:
            obj = body.newObject("PartDesign::Mirrored", name); obj.Originals = originals
            obj.MirrorPlane = (plane(body, f.get("plane", "YZ")), [""])
    else:
        raise ValueError(f"unknown operation '{op}'")
    doc.recompute()
    if not obj.isValid():
        raise ValueError(f"{fid} ({op}) failed: {' '.join(obj.State)} - " + (getattr(obj, 'getStatusString', lambda: '')() or "invalid geometry"))
    # a cut that removed nothing was usually placed on the wrong side: try the other direction once, then say so
    if op in ("pocket", "hole") or (op in PRIMS and f.get("subtract")):
        if abs(tip_shape(body).Volume - vol_before) < 1e-6 and "Reversed" in obj.PropertiesList and not (op == "pocket" and getattr(obj, "Midplane", False)):
            obj.Reversed = not obj.Reversed; doc.recompute()
        if abs(tip_shape(body).Volume - vol_before) < 1e-6:
            RES["warnings"].append(f"{fid} ({op}) removed no material: check its position")
    made[fid] = obj
    return {"id": fid, "name": obj.Name, "type": obj.TypeId, "op": op, "valid": obj.isValid(),
            "expressions": [list(e) for e in obj.ExpressionEngine][:12],
            "sketch": obj.Profile[0].Name if hasattr(obj, "Profile") and obj.Profile else None}


# ------------------------------------------------------------------ validation
def tight_bbox(s):
    """OCCT's quick box is loose around B-spline / helix surfaces (a modelled M10 thread read 0.84 mm too tall); the optimal box is exact."""
    try:
        return s.optimalBoundingBox(False, False)
    except Exception:
        return s.BoundBox


def check_shape(s):
    r = {"valid": s.isValid(), "solids": len(s.Solids), "shells": len(s.Shells),
         "closed_shells": all(sh.isClosed() for sh in s.Shells) if s.Shells else False, "faces": len(s.Faces), "edges": len(s.Edges)}
    open_e = nonman = 0
    for e in s.Edges:
        if e.Degenerated:   # the zero-length edge at a revolve axis or a drill point: not an opening
            continue
        fs = s.ancestorsOfType(e, Part.Face)
        n = len(fs)
        open_e += n == 1 and not e.isSeam(fs[0])   # a cylinder's seam belongs to one face twice: closed, not open
        nonman += n > 2
    r["open_edges"], r["non_manifold_edges"] = open_e, nonman
    try:
        s.check(True)
        r["bop_check"] = "ok"
    except Exception as e:
        r["bop_check"] = str(e)[:300]
    bad = [i + 1 for i, f in enumerate(s.Faces) if not f.isValid()]
    r["invalid_faces"] = bad[:20]
    return r


def validate(doc, bodies, spec):
    rep = {"components": {}, "assembly": {}, "issues": []}
    for comp, body in bodies.items():
        s = body.Shape
        if s.isNull():
            rep["components"][comp] = {"valid": False, "solids": 0, "closed_shells": False, "open_edges": 0, "non_manifold_edges": 0,
                                       "bop_check": "no geometry", "invalid_faces": [], "bbox_mm": [0, 0, 0], "volume_mm3": 0, "area_mm2": 0,
                                       "mass_g": None, "features_valid": False}
            rep["issues"].append(f"{comp}: no geometry (its first feature failed)")
            continue
        c = check_shape(s)
        bb = tight_bbox(s)
        c["bbox_mm"] = [round(bb.XLength, 3), round(bb.YLength, 3), round(bb.ZLength, 3)]
        c["volume_mm3"] = round(s.Volume, 3); c["area_mm2"] = round(s.Area, 3)
        d = density(next((x.get("material") for x in spec["components"] if x["name"] == comp), "") or spec.get("material"))
        c["mass_g"] = round(s.Volume / 1000.0 * d, 2) if d else None
        c["features_valid"] = all(o.isValid() for o in body.Group)
        rep["components"][comp] = c
        if not c["valid"]: rep["issues"].append(f"{comp}: the BREP is not valid")
        if c["solids"] != 1: rep["issues"].append(f"{comp}: {c['solids']} solids (one expected)")
        if not c["closed_shells"]: rep["issues"].append(f"{comp}: a shell is open (not a closed solid)")
        if c["open_edges"]: rep["issues"].append(f"{comp}: {c['open_edges']} open edges")
        if c["non_manifold_edges"]: rep["issues"].append(f"{comp}: {c['non_manifold_edges']} non-manifold edges")
        if c["bop_check"] != "ok": rep["issues"].append(f"{comp}: geometry check failed ({c['bop_check'][:120]})")
        if c["invalid_faces"]: rep["issues"].append(f"{comp}: invalid faces {c['invalid_faces']}")
        if max(c["bbox_mm"]) > 20000 or (s.Volume > 0 and max(c["bbox_mm"]) < 0.05):
            rep["issues"].append(f"{comp}: size {c['bbox_mm']} mm looks like a units mistake")
    missing = [x["name"] for x in spec["components"] if x["name"] not in bodies]
    if missing:
        rep["issues"].append("missing components: " + ", ".join(missing))
    names = list(bodies)
    overlaps, dup = [], []
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            a, b = bodies[names[i]].Shape, bodies[names[j]].Shape
            if not a.BoundBox.intersect(b.BoundBox):
                continue
            try:
                v = a.common(b).Volume
            except Exception:
                v = 0
            if v > 1.0:
                overlaps.append({"a": names[i], "b": names[j], "volume_mm3": round(v, 1)})
            if abs(a.Volume - b.Volume) < 1e-6 and a.BoundBox.isInside(b.BoundBox.Center) and a.BoundBox.DiagonalLength == b.BoundBox.DiagonalLength:
                dup.append([names[i], names[j]])
    floating = []   # a part of an assembly that touches nothing is almost always misplaced
    if len(names) > 1:
        for n in names:
            a = bodies[n].Shape
            if a.isNull():
                continue
            gaps = []
            for m in names:
                if m != n and not bodies[m].Shape.isNull():
                    try:
                        gaps.append(a.distToShape(bodies[m].Shape)[0])
                    except Exception:
                        pass
            if gaps and min(gaps) > 0.5:
                floating.append({"component": n, "gap_mm": round(min(gaps), 2)})
    for fl in floating:
        rep["issues"].append(f"{fl['component']} touches no other component (nearest gap {fl['gap_mm']} mm): check its placement")
    rep["assembly"] = {"components": len(bodies), "overlaps": overlaps, "duplicates": dup, "floating": floating}
    for o in overlaps:
        rep["issues"].append(f"{o['a']} and {o['b']} overlap by {o['volume_mm3']} mm³ (fine for a press fit, otherwise check placement)")
    for d in dup:
        rep["issues"].append(f"{d[0]} and {d[1]} are identical and in the same place (duplicate geometry)")
    hard = [k for k, c in rep["components"].items() if not (c["valid"] and c["solids"] == 1 and c["closed_shells"] and not c["open_edges"]
                                                            and not c["non_manifold_edges"] and c["bop_check"] == "ok" and c["features_valid"])]
    for k, c in rep["components"].items():
        if not c["features_valid"]:
            rep["issues"].append(f"{k}: a feature in its history is invalid")
    rep["closed_solids"] = not hard and not missing
    rep["status"] = "valid solids" if rep["closed_solids"] and not overlaps and not dup and not floating else ("valid solids with notes" if rep["closed_solids"] else "not valid")
    return rep


# ------------------------------------------------------------------ view data (triangles per face + true BREP edges)
def view_data(bodies, spec, tol):
    out = {"components": []}
    for comp, body in bodies.items():
        s = body.Shape
        verts, tris, face_of, faces = [], [], [], []
        for fi, f in enumerate(s.Faces):
            try:
                p, t = f.tessellate(tol)
            except Exception:
                continue
            base = len(verts)
            verts += [[round(x.x, 4), round(x.y, 4), round(x.z, 4)] for x in p]
            tris += [[a + base, b + base, c + base] for a, b, c in t]
            face_of += [fi] * len(t)
            su = f.Surface.__class__.__name__
            info = {"id": fi + 1, "type": su, "area": round(f.Area, 3)}
            if su == "Cylinder": info["radius"] = round(f.Surface.Radius, 4)
            if su == "Plane":
                n = f.normalAt(0, 0); info["normal"] = [round(n.x, 4), round(n.y, 4), round(n.z, 4)]
            faces.append(info)
        edges = []
        for ei, e in enumerate(s.Edges):
            try:
                pts = e.discretize(Deflection=tol)
            except Exception:
                continue
            info = {"id": ei + 1, "type": curve_type(e), "length": round(e.Length, 4),
                    "pts": [[round(x.x, 4), round(x.y, 4), round(x.z, 4)] for x in pts]}
            if info["type"] == "Circle": info["radius"] = round(e.Curve.Radius, 4) if curve_type(e) == "Circle" else None
            edges.append(info)
        c = next((x for x in spec["components"] if x["name"] == comp), {})
        bb = tight_bbox(s)
        out["components"].append({"name": comp, "color": c.get("color") or [0.7, 0.72, 0.75], "material": c.get("material") or spec.get("material"),
                                  "verts": verts, "tris": tris, "face_of": face_of, "faces": faces, "edges": edges,
                                  "bbox": [bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax]})
    return out


# ------------------------------------------------------------------ build
def build(job):
    spec, out = job["spec"], job["out"]
    os.makedirs(out, exist_ok=True)
    doc = App.newDocument("cad")
    params_sheet(doc, spec.get("parameters") or {})
    asm = doc.addObject("App::Part", "Assembly"); asm.Label = spec.get("name") or "Assembly"
    bodies, tree = {}, []
    for comp in spec["components"]:
        bname = re.sub(r"[^A-Za-z0-9_]", "_", comp["name"]) or "Body"
        body = doc.addObject("PartDesign::Body", bname); body.Label = comp["name"]
        asm.addObject(body)
        pl = comp.get("placement") or {}
        body.Placement = App.Placement(V(val(pl.get("x")), val(pl.get("y")), val(pl.get("z"))), App.Rotation(val(pl.get("rz")), val(pl.get("ry")), val(pl.get("rx"))))
        for ax in "xyz":
            bind_path(body, f".Placement.Base.{ax}", pl.get(ax))
        made, feats = {}, []
        for i, f in enumerate(comp.get("features") or [], start=1):
            try:
                feats.append(build_feature(doc, body, f, i, made))
            except Exception as e:
                RES["errors"].append(f"{comp['name']} / {f.get('id') or f.get('op')}: {e}")
                feats.append({"id": f.get("id"), "op": f.get("op"), "valid": False, "error": str(e)[:300]})
                break
        tree.append({"component": comp["name"], "body": body.Name, "features": feats})
        bodies[comp["name"]] = body
    doc.recompute()
    RES["tree"] = tree
    RES["validation"] = validate(doc, bodies, spec)
    RES["view"] = view_data(bodies, spec, float(job.get("view_tolerance", 0.05)) * max(1.0, max((b.Shape.BoundBox.DiagonalLength for b in bodies.values()), default=1) / 200))
    path = os.path.join(out, "model.FCStd")
    doc.saveAs(path)
    RES["fcstd"] = path
    RES["ok"] = not RES["errors"]


# ------------------------------------------------------------------ export
UNIT = {"mm": 1.0, "cm": 0.1, "m": 0.001, "in": 1 / 25.4}
SCHEME = {"AP203": "AP203", "AP214": "AP214IS", "AP242": "AP242DIS"}


def export(job):
    import Import, Mesh, MeshPart
    doc = App.openDocument(job["fcstd"])
    s = job["settings"]
    dest = s["dest"]; os.makedirs(dest, exist_ok=True)
    base = re.sub(r"[^\w.-]+", "_", s.get("name") or "model")
    asm = doc.getObject("Assembly")
    bodies = {o.Label: o for o in asm.Group if o.TypeId == "PartDesign::Body"}
    sel = [n for n in (s.get("components") or list(bodies)) if n in bodies]
    if not sel:
        raise ValueError("no components selected")
    factor = UNIT.get(s.get("units", "mm"), 1.0) * float(s.get("scale") or 1.0)
    lin, ang = float(s.get("linear_deflection") or 0.05), float(s.get("angular_deflection") or 0.3)
    per = bool(s.get("per_component"))
    groups = [(n, [n]) for n in sel] if per else [(base, sel)]
    files = []

    def global_shape(n):
        b = bodies[n]
        sh = b.Shape.copy()
        return sh

    def mesh_of(names, scaled=True):
        m = Mesh.Mesh()
        for n in names:
            m.addMesh(MeshPart.meshFromShape(Shape=global_shape(n), LinearDeflection=lin, AngularDeflection=ang, Relative=False))
        if scaled and factor != 1.0:
            mat = App.Matrix(); mat.scale(factor, factor, factor); m.transform(mat)
        return m

    def check_mesh(path, names):
        r = Mesh.Mesh(path)
        return {"facets": r.CountFacets, "points": r.CountPoints, "watertight": bool(r.isSolid() and not r.hasNonManifolds()),
                "non_manifolds": bool(r.hasNonManifolds()), "self_intersections": bool(r.hasSelfIntersections()), "components": r.countComponents()}

    for fmt in s["formats"]:
        for gname, names in groups:
            safe = re.sub(r"[^\w.-]+", "_", gname)
            stem = base if not per else base + "_" + safe
            try:
                if fmt == "step":
                    sch = SCHEME.get(s.get("step_schema", "AP214"), "AP214IS")
                    # 22 Nov 2026: FreeCAD 1.1's preference is ignored by Import.export; OCCT's static value sets the schema written
                    Part.setStaticValue("write.step.schema", sch)
                    p = os.path.join(dest, f"{stem}_{s.get('step_schema', 'AP214')}.step")
                    objs = [asm] if (not per and len(names) == len(bodies)) else [bodies[n] for n in names]
                    Import.export(objs, p)
                    r = Part.read(p)
                    want = sum(bodies[n].Shape.Volume for n in names)
                    txt = open(p, "r", encoding="utf-8", errors="replace").read(4000)
                    files.append({"format": "step", "path": p, "bytes": os.path.getsize(p), "schema": sch,
                                  "check": {"solids": len(r.Solids), "expected_solids": len(names), "volume_mm3": round(r.Volume, 3),
                                            "volume_match": abs(r.Volume - want) <= max(1e-3, 1e-4 * want),
                                            "header_schema": (re.search(r"FILE_SCHEMA\s*\(\s*\(\s*'([^']+)'", txt) or [None, None])[1]}})
                elif fmt in ("stl", "stl_ascii", "obj", "3mf"):
                    ext = {"stl": "stl", "stl_ascii": "stl", "obj": "obj", "3mf": "3mf"}[fmt]
                    p = os.path.join(dest, f"{stem}{'_ascii' if fmt == 'stl_ascii' else ''}.{ext}")
                    m = mesh_of(names)
                    m.write(p, "AST") if fmt == "stl_ascii" else m.write(p)
                    files.append({"format": fmt, "path": p, "bytes": os.path.getsize(p), "units": s.get("units", "mm"), "scale": factor,
                                  "check": check_mesh(p, names)})
                elif fmt == "brep":
                    p = os.path.join(dest, f"{stem}.brep")
                    Part.makeCompound([bodies[n].Shape for n in names]).exportBrep(p)
                    r = Part.Shape(); r.read(p)
                    files.append({"format": "brep", "path": p, "bytes": os.path.getsize(p), "check": {"solids": len(r.Solids), "valid": r.isValid()}})
                elif fmt == "fcstd":
                    if gname != groups[0][0]:
                        continue
                    p = os.path.join(dest, f"{base}.FCStd")
                    shutil.copyfile(job["fcstd"], p)
                    files.append({"format": "fcstd", "path": p, "bytes": os.path.getsize(p), "check": {"copied": True}})
                elif fmt == "parts_for_blender":
                    pass
            except Exception as e:
                RES["errors"].append(f"{fmt} {gname}: {type(e).__name__}: {e}")
    if "parts_for_blender" in s["formats"]:   # one binary STL per component (scaled to metres-ready units) + names/colours for FBX / GLB
        man = {"parts": []}
        tmp = os.path.join(dest, "_parts")
        os.makedirs(tmp, exist_ok=True)
        for n in sel:
            p = os.path.join(tmp, re.sub(r"[^\w.-]+", "_", n) + ".stl")
            mesh_of([n], scaled=False).write(p)   # always mm: Blender turns them into metres (FBX / GLB are real size)
            man["parts"].append({"name": n, "stl": p, "volume_mm3": bodies[n].Shape.Volume})
        RES["parts_for_blender"] = man
    RES["files"] = files
    RES["ok"] = not RES["errors"]


try:
    t0 = time.time()
    {"build": build, "export": export}[JOB["op"]](JOB)
    RES["seconds"] = round(time.time() - t0, 2)
    RES["freecad"] = ".".join(App.Version()[:3])
except Exception as e:
    RES["errors"].append(f"{type(e).__name__}: {e}")
    RES["trace"] = traceback.format_exc()[-3000:]
json.dump(RES, open(JOB["result"], "w", encoding="utf-8"), default=str)
