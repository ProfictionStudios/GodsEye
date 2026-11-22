"""Whole object first, then components (21 Nov 2026).

The parts route used to generate every component on its own from a cropped picture and assemble the meshes by 2D boxes, guessing a
separate turn and a non-uniform stretch per part (desk fan: base 60 deg, neck 30, motor -15, grille 45 ...), so parts never shared one
orientation or one set of proportions. Here the WHOLE object is generated first (the best-measured route), and that one mesh is cut
into the named components: each keeps exactly the scale, orientation and attachment it has in the object, and all share one texture.

Where each component is: the approved views the model was built from, cut out by BiRefNet (the object's outline) and searched by
Demon for a box per component (the same question the assembly used). The 3D Engine projects every face into each view the way the
six-view comparison frames the model and lets it vote (process.py regroup_components). Runs as a model edit, so it is undoable.
"""
import time
from pathlib import Path

from PIL import Image

from . import comfy, config as C, jobs, refstudio

ORBIT = ("front", "left", "back", "right")
COMP_Q = ("This picture shows a {obj} seen from the {view}. Find each of these components in it: {names}. For every component give the "
          "bounding box around ALL of that component as it is seen in this picture (null if it cannot be seen from this side) and its main "
          "surface colour as it looks in the picture. Reply ONLY JSON: {{\"parts\": [{{\"name\": str (exactly as given), \"bbox_2d\": "
          "[x1, y1, x2, y2] or null, \"colour\": \"#rrggbb\"}}]}} with coordinates normalised 0-1000.")


def view_pictures(out: Path) -> dict:
    """The pictures the model was built from, per view: the approved views kept with a multi-view build (src_<view>.*), else the
    framed panels (<view>.png). Only views that exist are returned."""
    vd = out / "views"
    pics = {}
    for v in ORBIT + ("top",):
        src = next(iter(sorted(vd.glob(f"src_{v}.*"))), None) if vd.is_dir() else None
        if src:
            pics[v] = src
    return pics


async def build_spec(out: Path, names: list[str], obj: str, progress=None) -> dict:
    pics = view_pictures(out)
    if "front" not in pics:
        raise ValueError("this model has no approved views to find its components in (build it from approved views first)")
    if len(names) < 2:
        raise ValueError("give at least two component names")
    await jobs.gpu_prepare("3d")
    staged = {v: comfy.stage_input(str(p)) for v, p in pics.items()}
    masks = dict(zip(staged, await comfy.foreground_masks(list(staged.values()), f"comp_{int(time.time())}")))
    await jobs.gpu_prepare("llm")
    views, cols = {}, {}
    for k, (v, p) in enumerate(pics.items()):
        if progress:
            await progress(k / len(pics), f"Demon is finding the components in the {v} view")
        with Image.open(p) as im:
            W, H = im.size
        with Image.open(masks[v]) as mk:
            mw, mh = mk.size
            bb = mk.convert("L").point(lambda x: 255 if x > 127 else 0).getbbox()
        if not bb:
            continue
        objbox = [bb[0] * W / mw, bb[1] * H / mh, bb[2] * W / mw, bb[3] * H / mh]
        r = await refstudio._vision([str(p)], COMP_Q.format(obj=obj, view=f"{v} ({refstudio.HOW[v]})", names=", ".join(names)))
        found = {}
        low = {n.lower(): n for n in names}
        for x in (r.get("parts") or []):
            if not isinstance(x, dict):
                continue
            n = low.get(str(x.get("name", "")).strip().lower())
            b = x.get("bbox_2d")
            if n and isinstance(b, list) and len(b) == 4 and all(isinstance(t, (int, float)) for t in b):
                found[n] = [b[0] * W / 1000, b[1] * H / 1000, b[2] * W / 1000, b[3] * H / 1000]
            c = str(x.get("colour") or "")
            if n and len(c.lstrip("#")) == 6:
                cols.setdefault(n, []).append(c.lstrip("#"))
        views[v] = {"size": [W, H], "obj": objbox, "boxes": found}
    colours = {}
    for n, cs in cols.items():   # the median colour over the views
        rgb = sorted(cs, key=lambda h: sum(int(h[i:i + 2], 16) for i in (0, 2, 4)))
        colours[n] = "#" + rgb[len(rgb) // 2]
    return {"names": names, "views": views, "colours": colours, "region_colours": region_colours(out),
            "materials": component_materials(out, colours)}


def component_materials(out: Path, colours: dict) -> dict:
    """Each component's material: the reference material (from the model's report, listed by Demon from the picture) closest to the
    component's colour. -> {component: {"material", "metallic" 0/1, "roughness"}}; {} when the model has no material list."""
    import json
    try:
        mats = json.loads((out / "report.json").read_text(encoding="utf-8")).get("reference_materials") or []
    except (OSError, ValueError):
        return {}
    def rgb(h):
        h = str(h or "").lstrip("#")
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4)) if len(h) == 6 else None
    pal = [(m, rgb(m.get("color"))) for m in mats if isinstance(m, dict) and rgb(m.get("color"))]
    out_ = {}
    for comp, col in (colours or {}).items():
        c = rgb(col)
        if not c or not pal:
            continue
        m, _ = min(pal, key=lambda x: sum((a - b) ** 2 for a, b in zip(x[1], c)))
        out_[comp] = {"material": m.get("name"), "metallic": 1.0 if m.get("metallic") else 0.0, "roughness": float(m.get("roughness") or 0.5)}
    return out_


def region_colours(out: Path) -> dict:
    """The model's current parts (connected regions of one material) and their colours, from its report."""
    import json
    try:
        r = json.loads((out / "report.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    parts = (r.get("retopo") or {}).get("parts") or []
    return {p.get("name"): p.get("colour") for p in parts if isinstance(p, dict) and p.get("name") and p.get("colour")}


async def split(model: str, names: list[str], obj: str, progress=None) -> dict:
    out = C.MODELS3D / model
    if not (out / "model.blend").is_file():
        raise ValueError(f"{model} has no model.blend")
    spec = await build_spec(out, names, obj, progress)
    await jobs.gpu_prepare("3d")
    rep = await jobs.apply_edits(out, {"components": spec})
    return {"spec": spec, "report": rep}


# ------------------------------------------------------------------ as a queued job (kind "components3d")
STAGES = ["Find the components in the views (BiRefNet + Demon)", "Split the model into components (3D Engine)", "Verification & export"]


async def run(j: dict):
    import json
    from . import blender
    p = j["params"]
    out = C.MODELS3D / p["name"]
    if not (out / "report.json").is_file():
        raise RuntimeError("That 3D model no longer exists")

    async def prog(frac, msg):
        await jobs.emit(j, status="running", stage=0, progress=0.05 + 0.4 * frac, message=msg)
    await jobs.emit(j, status="running", stage=0, progress=0.02, message="Cutting out the approved views (BiRefNet)")
    await jobs.ensure_comfy(j)
    spec = await build_spec(out, list(p["names"]), p.get("object") or out.name, prog)
    jobs.check(j)
    await jobs.emit(j, stage=1, progress=0.5, message=f"3D Engine: cutting the model into {len(p['names'])} components")
    await jobs.gpu_prepare("3d")
    rep = await jobs.apply_edits(out, {"components": spec})   # keeps the previous model.blend + report in history/ (undoable)
    jobs.check(j)
    await jobs.emit(j, stage=2, progress=0.85, message="3D Engine: re-importing the exported GLB to verify it")
    ver = await blender.verify(str(out / "model.glb"))
    meta = json.loads((out / "report.json").read_text(encoding="utf-8"))
    probs = jobs.final_check(out, ver, (meta.get("retopo") or {}).get("dimensions_m"))
    if probs:
        jobs._mark_failed(out, probs)
        raise RuntimeError("The model failed its final check after the split (undo restores it): " + "; ".join(probs))
    rt = meta.setdefault("retopo", {})
    for k in jobs.EDIT_KEYS:
        if k in rep:
            rt[k] = rep[k]
    c = rep.get("components") or {}
    meta["components"] = {"time": time.time(), "names": list(p["names"]), "found": [x["display"] for x in c.get("components") or []],
                          "not_separate": c.get("missing") or [], "boxes_3d": c.get("boxes_3d"), "views_used": c.get("views_used"),
                          "colours": spec.get("colours"), "method": "whole object first, cut into components by the approved views "
                          "(3D boxes from the views + each face's texture colour)"}
    rt["edit_log"] = (rt.get("edit_log") or [])[-29:] + [{"time": time.time(), "what": "; ".join(rep.get("edits_applied") or [])}]
    meta["verify"] = ver
    (out / "report.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    jobs.log_line(j, "Components: " + ", ".join(meta["components"]["found"])
                  + (f"; not separate geometry: {', '.join(meta['components']['not_separate'])}" if meta["components"]["not_separate"] else ""))
    await jobs.finish(j, "done", result={"model": {"name": out.name, "verify": ver, "components": meta["components"]["found"],
                                                   "not_separate": meta["components"]["not_separate"]}})


async def start(name: str, names: list[str], obj: str = "") -> dict:
    out = C.MODELS3D / name
    if not (out / "model.blend").is_file():
        raise ValueError(f"{name} has no editable scene (model.blend)")
    if "front" not in view_pictures(out):
        raise ValueError(f"{name} was not built from approved views, so there is nothing to find its components in")
    names = [n.strip() for n in names if n and n.strip()]
    if len(names) < 2:
        raise ValueError("give at least two component names")
    j = jobs.new_job("components3d", {"name": name, "names": names[:24], "object": obj[:200], "_stages": STAGES,
                                      "prompt": f"split {name} into components"})
    await jobs.enqueue(j)
    return j


jobs.EXTRA_RUNNERS["components3d"] = run
