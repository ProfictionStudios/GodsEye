"""Deterministic validation: measured values against stated limits, one record per check. No scores.

A check is {"name", "value", "limit", "passed", "gate", "note"}. Gate checks decide pass / fail; the others are reported only.
Geometry is certified only by these measurements (Blender), never by a language model.
"""
from __future__ import annotations

import asyncio
import json
import subprocess
import tempfile
from pathlib import Path

from PIL import Image

from .. import config as C
from .. import subjects
from . import store

MIN_SIDE = 256          # Tripo API: images recommended at least 256 x 256
GOOD_SIDE = 512         # Tripo product docs: recommended minimum 512 x 512
FORMATS = {"PNG", "JPEG", "WEBP"}
HOLLOW_LIMIT = 0.5      # share of sampled walls thinner than 1 % of the model size (docs/pipeline/GODSEYE_HOLE_DIAGNOSIS.md)
SELF_X_LIMIT = 0.05     # share of faces in self-intersecting pairs: crumpled meshes 11.5 %; good ones 0 % to 1.85 % (an assembled fan)


def chk(name: str, value, limit, passed: bool, gate: bool = True, note: str = "") -> dict:
    return {"name": name, "value": value, "limit": limit, "passed": bool(passed), "gate": gate, "note": note}


# ------------------------------------------------------------------ reference pictures
SCALE_TOL = 0.25        # a side view's subject height may differ from the front's by this share (multi-view consistency)
BG_TOL = 60             # summed RGB difference of the background colour between views
LIGHT_TOL = 40          # difference of the subject's mean brightness between views (0-255)


def _picture_checks(path: Path, label: str) -> tuple[list[dict], dict]:
    out, meas = [], {}
    try:
        with Image.open(path) as im:
            fmt, (w, h) = im.format, im.size
    except Exception as e:  # noqa
        return [chk(f"{label}readable picture", f"{type(e).__name__}: {e}", "PNG, JPEG or WebP", False)], meas
    out.append(chk(f"{label}format", fmt, "PNG, JPEG or WebP", fmt in FORMATS))
    out.append(chk(f"{label}shortest side (px)", min(w, h), f">= {MIN_SIDE}", min(w, h) >= MIN_SIDE))
    out.append(chk(f"{label}shortest side, recommended (px)", min(w, h), f">= {GOOD_SIDE}", min(w, h) >= GOOD_SIDE, gate=False,
                   note="" if min(w, h) >= GOOD_SIDE else "small pictures give less detail; 512 px or more is recommended"))
    found = subjects.find_subjects(str(path))
    out.append(chk(f"{label}separate subjects in the picture", found["count"], "exactly 1", found["count"] == 1,
                   note=f"measured with {found['method']}" + ("; image-to-3D builds every subject into one mesh" if found["count"] > 1 else "")))
    if found["subjects"]:
        import numpy as np
        x0, y0, x1, y1 = found["subjects"][0]["box"]
        with Image.open(path) as im:
            a = np.asarray(im.convert("RGB")).astype(np.int16)
        border = np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]])
        meas = {"height_share": (y1 - y0) / h, "aspect": (x1 - x0) / max(1, y1 - y0), "background": np.median(border, axis=0).tolist(),
                "brightness": float(a[y0:y1, x0:x1].mean())}
    return out, meas


def reference_checks(v: dict) -> list[dict]:
    """One picture: format, size, one subject. Several views: the same for each, then whether the set is consistent (scale,
    background, lighting), reported before generation as the brief asks; and which views a model can take."""
    from .providers import MODEL_VIEWS, reference_pictures
    out = [chk("files unchanged since stored (SHA-256)", store.intact(v), "all match", store.intact(v))]
    pics = reference_pictures(v)
    if "front" not in pics or not pics["front"].is_file():
        return out + [chk("front picture present", False, "a picture file", False)]
    meas = {}
    for view, path in pics.items():
        c, m = _picture_checks(path, "" if len(pics) == 1 else f"{view}: ")
        out += c
        meas[view] = m
    if len(pics) > 1:
        f = meas.get("front") or {}
        for view, m in meas.items():
            if view == "front" or not m or not f:
                continue
            if view in ("left", "back", "right"):      # same height as the front when the camera distance matches
                ratio = m["height_share"] / max(1e-6, f["height_share"])
                out.append(chk(f"{view}: subject height vs front", round(ratio, 2), f"{1 - SCALE_TOL:.2f} to {1 + SCALE_TOL:.2f}",
                               abs(ratio - 1) <= SCALE_TOL, gate=False, note="different scale between views gives a distorted model"))
            bg = sum(abs(a - b) for a, b in zip(m["background"], f["background"]))
            out.append(chk(f"{view}: background vs front", round(bg), f"<= {BG_TOL}", bg <= BG_TOL, gate=False,
                           note="mixed backgrounds come back as seams"))
            lt = abs(m["brightness"] - f["brightness"])
            out.append(chk(f"{view}: lighting vs front (mean brightness)", round(lt, 1), f"<= {LIGHT_TOL}", lt <= LIGHT_TOL, gate=False))
        sent = [x for x in MODEL_VIEWS if x in pics]
        kept = [x for x in pics if x not in MODEL_VIEWS]
        out.append(chk("views a multi-view model receives", sent, "front + at least one of left / back / right", len(sent) >= 2, gate=False,
                       note=(f"{', '.join(kept)} stored only: no installed model takes top or bottom views" if kept else "")))
    return out


# ------------------------------------------------------------------ meshes
def inspect_file(path: str | Path, timeout: int = 900) -> dict:
    """Run backend/blender/inspect_mesh.py on a mesh file and return its measurements."""
    from ..services import find_blender
    b = find_blender()
    if not b:
        raise RuntimeError("3D Engine (Blender) is not installed")
    with tempfile.TemporaryDirectory(prefix="ge_inspect_") as d:
        out = Path(d) / "r.json"
        subprocess.run([b["exe"], "-b", "--factory-startup", "--python", str(C.BLENDER_SCRIPT.parent / "inspect_mesh.py"), "--", str(path),
                        str(out)], capture_output=True, timeout=timeout, creationflags=0x08000000)
        r = json.loads(out.read_text(encoding="utf-8")) if out.is_file() else {"ok": False, "error": "the inspection wrote no result"}
    if not r.get("ok"):
        raise RuntimeError(r.get("error") or "inspection failed")
    return r


async def inspect(path: str | Path) -> dict:
    return await asyncio.to_thread(inspect_file, path)


def repair_file(src: str | Path, out: str | Path, ops: list[str], options: dict | None = None, timeout: int = 1800) -> dict:
    """Run backend/blender/repair_mesh.py: the input file is only read; the repaired mesh is written to out."""
    from ..services import find_blender
    b = find_blender()
    if not b:
        raise RuntimeError("3D Engine (Blender) is not installed")
    with tempfile.TemporaryDirectory(prefix="ge_repair_") as d:
        cfg, rp = Path(d) / "ops.json", Path(d) / "r.json"
        cfg.write_text(json.dumps({"ops": ops, **(options or {})}), encoding="utf-8")
        subprocess.run([b["exe"], "-b", "--factory-startup", "--python", str(C.BLENDER_SCRIPT.parent / "repair_mesh.py"), "--", str(src), str(out),
                        str(cfg), str(rp)], capture_output=True, timeout=timeout, creationflags=0x08000000)
        r = json.loads(rp.read_text(encoding="utf-8")) if rp.is_file() else {"ok": False, "error": "the repair wrote no report"}
    if not r.get("ok"):
        raise RuntimeError(r.get("error") or "repair failed")
    return r


def optimise_file(src: str | Path, out: str | Path, cfg: dict, timeout: int = 3600) -> dict:
    """Run backend/blender/optimise_mesh.py (clean-up and simplification; never retopology). The input file is only read."""
    from ..services import find_blender
    b = find_blender()
    if not b:
        raise RuntimeError("3D Engine (Blender) is not installed")
    with tempfile.TemporaryDirectory(prefix="ge_opt_") as d:
        cp, rp = Path(d) / "cfg.json", Path(d) / "r.json"
        cp.write_text(json.dumps(cfg), encoding="utf-8")
        subprocess.run([b["exe"], "-b", "--factory-startup", "--python", str(C.BLENDER_SCRIPT.parent / "optimise_mesh.py"), "--", str(src), str(out),
                        str(cp), str(rp)], capture_output=True, timeout=timeout, creationflags=0x08000000)
        r = json.loads(rp.read_text(encoding="utf-8")) if rp.is_file() else {"ok": False, "error": "the optimisation wrote no report"}
    if not r.get("ok"):
        raise RuntimeError(r.get("error") or "optimisation failed")
    return r


def optimise_checks(opt: dict, before: dict | None, after: dict | None) -> list[dict]:
    """An optimised mesh against its input. Measured both ways on sampled surface points: input -> result finds lost parts and holes,
    result -> input finds spikes. Limits are shares of the object's size, so they mean the same for a ring and for a building. A voxel
    remesh may move the surface more (twice the limit), but never lose parts silently."""
    size_mm = (opt.get("size_m") or 1) * 1000
    voxel = "voxel_remesh" in (opt.get("ops") or [])
    io, oi = opt.get("input_to_result_mm") or {}, opt.get("result_to_input_mm") or {}
    kept_lim = (0.01 if voxel else 0.005) * size_mm
    db_, da = opt.get("dimensions_before_m") or [], opt.get("dimensions_after_m") or []
    dim = max((abs(a - b) for a, b in zip(da, db_)), default=0) * 1000
    tgt, tris = opt.get("target_triangles"), opt.get("triangles_after")
    out = [
        chk("surface kept (input -> result, p95, mm)", io.get("p95"), f"<= {kept_lim:.2f} ({'1%' if voxel else '0.5%'} of the size)",
            (io.get("p95") or 0) <= kept_lim),
        chk("parts lost (input surface farther than 1% of the size)", opt.get("surface_lost_share"), "<= 0.002",
            (opt.get("surface_lost_share") or 0) <= 0.002, note="thin features or pieces that the simplification removed"),
        chk("spikes (result -> input, max, mm)", oi.get("max"), f"<= {0.02 * size_mm:.2f} (2% of the size)", (oi.get("max") or 0) <= 0.02 * size_mm),
        chk("size kept (largest side change, mm)", round(dim, 3), f"<= {0.01 * size_mm:.2f} (1% of the size)", dim <= 0.01 * size_mm),
        chk("triangles against the target", f"{opt.get('triangles_before'):,} -> {tris:,}" if tris is not None else None,
            f"target {tgt:,}" if tgt else "no target", True if not tgt else tris <= tgt * 1.05, gate=False,
            note=f"{(opt.get('reduction') or 0):.0%} fewer" + ("" if not tgt or tris <= tgt * 1.05 else "; above the target: the shape needed more")),
    ]
    if before and after:      # the same inspection on both: open edges and non-manifold edges after merging the generator's seam splits
        out += [chk("open edges not more than before", f"{before.get('boundary_edges')} -> {after.get('boundary_edges')}", "<= before",
                    (after.get("boundary_edges") or 0) <= (before.get("boundary_edges") or 0)),
                chk("non-manifold edges not more than before", f"{before.get('non_manifold_edges')} -> {after.get('non_manifold_edges')}", "<= before",
                    (after.get("non_manifold_edges") or 0) <= (before.get("non_manifold_edges") or 0)),
                chk("pieces", f"{before.get('components')} -> {after.get('components')}", "reported", True, gate=False)]
    for s in opt.get("steps") or []:
        if s.get("warning"):
            out.append(chk(f"{s['op']} warning", s["warning"], "reported", True, gate=False))
    return out


def last_report(version_id: str) -> dict | None:
    """The newest inspection report recorded for a mesh version (validation summary JSON)."""
    for v in reversed(store.validations(version_id)):
        if v["kind"] == "deterministic" and (v.get("summary") or "").startswith("{"):
            try:
                return json.loads(v["summary"])
            except ValueError:
                continue
    return None


FRAGMENT_SHARE = 0.01   # a connected piece under this share of the faces is a fragment
SMALL_HOLE = 64         # holes up to this many edges are filled by fill_holes; larger openings need quick_cap or a decision


def repair_plan(rep: dict, target: str = "general") -> list[dict]:
    """The repair operations an inspection report calls for, each with the measurement that asks for it. Decided from numbers,
    never by a language model. Empty = nothing a deterministic repair can improve."""
    plan = []
    comps = rep.get("largest_components") or []
    total = sum(c["faces"] for c in comps) or rep.get("faces") or 1
    lim = max(8, FRAGMENT_SHARE * total)
    small = [c for c in comps if c["faces"] < lim]
    unlisted = max(0, (rep.get("components") or 0) - len(comps))          # pieces after the 12 largest are smaller than the 12th
    n_small = len(small) + (unlisted if comps and comps[-1]["faces"] < lim else 0)
    w = rep.get("walls") or {}
    if rep.get("degenerate_faces"):
        plan.append({"op": "remove_degenerate", "reason": f"{rep['degenerate_faces']} zero-area faces"})
    if rep.get("non_manifold_edges"):
        plan.append({"op": "fix_non_manifold", "reason": f"{rep['non_manifold_edges']} edges shared by 3 or more faces"})
    if (rep.get("components") or 0) > 1 and n_small:
        plan.append({"op": "remove_fragments", "reason": f"{n_small} piece(s) under {FRAGMENT_SHARE:.0%} of the faces"})
    if rep.get("boundary_edges") or rep.get("non_manifold_edges"):
        op = "quick_cap" if target == "print" else "fill_holes"
        plan.append({"op": op, "reason": f"{rep.get('boundary_edges', 0)} open edges" + (" (a 3D print needs a closed solid: every hole "
                     "is capped)" if op == "quick_cap" else f" (holes up to {SMALL_HOLE} edges are filled; larger openings are reported)")})
    if rep.get("inconsistent_winding_edges"):
        plan.append({"op": "fix_normals", "reason": f"{rep['inconsistent_winding_edges']} edges between faces facing opposite ways"})
    if w.get("hollow_skin"):
        plan.append({"op": "thicken_skin", "reason": f"hollow skin: {w.get('thin_share', 0):.0%} of walls under 1% of the size around a "
                                                     f"closed cavity (enclosure {w.get('enclosure_median')})"})
    if plan:
        plan.insert(0, {"op": "merge_seams", "reason": "join the vertices the generator split along UV seams, so holes and edges are real"})
    return plan


def unrepairable(rep: dict) -> list[str]:
    """Defects no deterministic repair fixes: say so instead of pretending."""
    out = []
    sx = (rep.get("self_intersections") or {}).get("share") or 0
    if sx > SELF_X_LIMIT:
        if (rep.get("walls") or {}).get("hollow_skin"):
            out.append(f"{sx:.1%} of faces cross each other: thickening the skin rebuilds the whole surface, which removed such crossings "
                       "on the rock (11.6% -> 0.1%); the result is measured again")
        else:
            out.append(f"{sx:.1%} of faces cross each other (a crumpled surface): regenerate the mesh, or rebuild it from the generator's source")
    return out


def repair_checks(before: dict, after: dict, repair: dict) -> list[dict]:
    """A repair is kept only if it made the measured problems no worse and did not move the surface more than it had to. A repair that
    fails these is never made current: the input stays the current mesh (the rollback)."""
    skin = "thicken_skin" in (repair.get("ops") or [])
    size = repair.get("size_m") or after.get("size_m") or 1
    grow = max((s.get("thickened_mm") or 0) for s in repair.get("steps") or [{}]) / 1000 if skin else 0
    sx_b = (before.get("self_intersections") or {}).get("share") or 0
    sx_a = (after.get("self_intersections") or {}).get("share") or 0
    db_, da = before.get("dimensions_m") or [0, 0, 0], after.get("dimensions_m") or [0, 0, 0]
    dim = max(abs(a - b) for a, b in zip(da, db_)) if db_ and da else 0
    dev = ((repair.get("deviation_mm") or {}).get("p95") or 0) / 1000
    dev_lim = grow * 1.2 + 0.005 * size if skin else 0.01 * size
    fixed = []
    for k, label in (("boundary_edges", "open edges"), ("non_manifold_edges", "non-manifold edges"), ("degenerate_faces", "degenerate faces"),
                     ("inconsistent_winding_edges", "inconsistent winding"), ("components", "pieces")):
        if (after.get(k) or 0) < (before.get(k) or 0):
            fixed.append(f"{label} {before.get(k)} -> {after.get(k)}")
    if skin and (before.get("walls") or {}).get("hollow_skin") and not (after.get("walls") or {}).get("hollow_skin"):
        fixed.append("hollow skin -> closed thick shell")
    return [
        chk("open edges not more than before", f"{before.get('boundary_edges')} -> {after.get('boundary_edges')}", "<= before",
            (after.get("boundary_edges") or 0) <= (before.get("boundary_edges") or 0)),
        chk("non-manifold edges not more than before", f"{before.get('non_manifold_edges')} -> {after.get('non_manifold_edges')}", "<= before",
            (after.get("non_manifold_edges") or 0) <= (before.get("non_manifold_edges") or 0)),
        chk("self-intersections not more than before", f"{sx_b:.4f} -> {sx_a:.4f}", "<= before + 0.001", sx_a <= sx_b + 0.001),
        chk("size kept (largest side change, m)", round(dim, 4), f"<= {round(grow * 2.2 + 0.03 * size, 4)}", dim <= grow * 2.2 + 0.03 * size),
        chk("surface moved (p95, m)", round(dev, 5), f"<= {round(dev_lim, 5)}", dev <= dev_lim,
            note="the thickened skin grows outward by design" if skin else ""),
        chk("measured improvement", "; ".join(fixed) or "none", "at least one", bool(fixed)),
    ]


def retopo_checks(rt: dict) -> list[dict]:
    """A retopologized mesh against its source: the rebuild route's own limits (process.py OUTLINE_MIN 85 %, SURFACE_LOST_MAX 3 %),
    no spikes outside the source's bounds, size kept, and the face budget. For parts, the worst part counts."""
    out = [chk("outline kept (worst view, worst part)", round(rt.get("outline_min_all", 0), 3), ">= 0.85", rt.get("outline_min_all", 0) >= 0.85,
               note="share of the source's silhouette from front, side and top that the new mesh covers"),
           chk("surface lost (thin features gone)", round(rt.get("surface_lost_max") or 0, 4), "<= 0.03", (rt.get("surface_lost_max") or 0) <= 0.03,
               note="source surface points farther than 2.5 voxels from the new mesh"),
           chk("surface outside the source's bounds (spikes)", round(rt.get("spikes_max") or 0, 4), "<= 0.002", (rt.get("spikes_max") or 0) <= 0.002)]
    if "holes_max" in rt:                         # measured since Batch 10 (older versions have no such value)
        out.append(chk("see-through holes (worst view)", rt["holes_max"], "<= 0.003", rt["holes_max"] <= 0.003,
                       note="source outline the new mesh no longer covers although it surrounds it: holes through a thin sheet (a cape)"))
    faces, budget = rt.get("faces_total") or rt.get("faces") or 0, rt.get("budget") or 0
    if budget:
        out.append(chk("faces against the budget", f"{faces:,} / {budget:,}", "<= 1.3 x budget", faces <= 1.3 * budget,
                       note="a voxel rebuild after a failed quad remesh can exceed the budget"))
    if rt.get("topology") == "quad":
        qr = rt.get("quad_ratio")
        out.append(chk("quad share", qr if qr is not None else "per part", ">= 0.9 (quads asked for)",
                       qr is None or qr >= 0.9, gate=False, note="" if qr is None or qr >= 0.9 else "the quad remesh failed; triangles instead"))
    b, a = rt.get("dimensions_before_m"), rt.get("dimensions_after_m")
    if b and a:
        dmax = max(abs(x - y) for x, y in zip(a, b)) / max(max(b), 1e-9)
        out.append(chk("size kept (largest side change)", round(dmax, 4), "<= 0.03 of the size", dmax <= 0.03))
    return out


def uv_checks(uv: dict) -> list[dict]:
    """UV layout: geometry untouched, nothing outside 0..1, no overlap (Smart UV Project should never overlap), and what the layout gives
    a texture (coverage, stretch, density spread) reported."""
    s = uv.get("stretch_p05_p50_p95") or [0, 0, 0]
    return [chk("geometry unchanged by the unwrap", bool(uv.get("geometry_unchanged")), "unchanged", bool(uv.get("geometry_unchanged"))),
            chk("UVs outside 0..1", uv.get("outside_share"), "<= 0.001", (uv.get("outside_share") or 0) <= 0.001),
            chk("overlapping UV area", uv.get("overlap_share"), "<= 0.01", (uv.get("overlap_share") or 0) <= 0.01,
                note="share of the covered texture pixels used by two or more faces"),
            chk("texture space used (coverage)", uv.get("coverage"), ">= 0.5 recommended", (uv.get("coverage") or 0) >= 0.5, gate=False),
            chk("area stretch p05 / p50 / p95 (1 = none)", s, "p95 <= 2", s[2] <= 2.0, gate=False),
            chk("texel density spread (p95 / p05)", uv.get("density_spread"), "<= 2", (uv.get("density_spread") or 0) <= 2.0, gate=False),
            chk("islands", uv.get("islands"), "reported", True, gate=False)]


def texture_checks(t: dict) -> list[dict]:
    """A texture set baked onto approved geometry and UVs: the mesh and UVs untouched (Test E), the maps there, nothing left unbaked,
    normal map valid, and the seams' colour jump reported. The look itself is judged by the user from the four renders."""
    mc = t.get("map_checks") or {}
    roles = {x.get("role") for x in t.get("textures") or []}
    se = t.get("seams") or {}
    unb, inv = mc.get("unbaked_colour_area"), mc.get("invalid_normal_texels")
    cf = t.get("colours_from", "the generated model's own colours")          # reports made before Batch 10 have no such key
    out = [chk("geometry and UVs unchanged by texturing", bool(t.get("geometry_and_uvs_unchanged")), "unchanged",
               bool(t.get("geometry_and_uvs_unchanged"))),
           chk("colour source", cf, "the model's own colours or the reference", cf != "none",
               note="a shape-only mesh (no texture, no vertex colours) baked without the reference pictures would be grey"),
           chk("base colour map", "base_color" in roles, "present", "base_color" in roles),
           # not measured is not a pass: a skipped map check fails the gate instead of hiding an empty map
           chk("colour left unbaked (bake rays missed the source)", "not measured" if unb is None else unb, "<= 0.02",
               unb is not None and unb <= 0.02, note="share of the used texels left black; a surface painted pure black counts too")]
    if "normal" in roles:
        out.append(chk("invalid normal-map texels", "not measured" if inv is None else inv, "<= 0.02", inv is not None and inv <= 0.02))
    else:
        out.append(chk("normal map", "not made (switched off)", "reported", True, gate=False))
    out += [chk("PBR channels", t.get("pbr"), "reported", True, gate=False,
                note="'map' = baked from the source; a number = the source had one value everywhere"),
            chk("colour jump across UV seams (mean / p95, 0-1)",
                [se.get("mean_difference"), se.get("p95_difference")] if "mean_difference" in se else "not measured", "mean <= 0.05",
                (se.get("mean_difference") or 0) <= 0.05, gate=False,
                note=se.get("skipped") or f"{se.get('seam_edges', 0)} seam edges sampled"),
            chk("texture size (px)", t.get("texture_size"), "reported", True, gate=False)]
    if t.get("aligned_source_by_bounds_m"):
        out.append(chk("source aligned to the mesh by bounds (m)", t["aligned_source_by_bounds_m"], "reported", True, gate=False,
                       note="the approved mesh sat away from its source; the source was moved, the mesh was not"))
    return out


def rig_checks(r: dict) -> list[dict]:
    """A rig counts as passed only after measured joint deformation (architecture §4, Batch 8): the 6-pose test must have run on the
    humanoid bones and passed every pose, the skin must cover every vertex with at most 4 normalised influences, the bones a retarget
    needs must be recognised, and the mesh must be the approved geometry."""
    sk = (r.get("analysis") or {}).get("skin") or {}
    dfm = r.get("deformation") or {}
    tests = [t for t in dfm.get("tests") or [] if "ok" in t]
    failed = [f"{t['test']}: {'; '.join(t.get('problems') or [])}" for t in tests if not t.get("ok")]
    vols = [abs(t["volume_change"]) for t in tests if t.get("volume_change") is not None]
    miss = r.get("missing_roles") or []
    gm = r.get("geometry_match") or {}
    out = [chk("mesh unchanged by rigging" if "rest_deviation_m" in r else "same mesh as the approved geometry (triangles, size)",
               r.get("rest_deviation_m") if "rest_deviation_m" in r else gm.get("triangles"), "unchanged", bool(r.get("geometry_unchanged"))),
           chk("joint deformation test (poses passed / run)", f"{dfm.get('passed', 0)}/{len(tests)}", "all of at least 5", len(tests) >= 5 and not failed,
               note="; ".join(failed) if failed else "arm raise, elbow, knee, leg raise, spine twist, head turn: tearing, collapse, wrong influence"),
           chk("skin covers every vertex", sk.get("coverage"), ">= 0.999", (sk.get("coverage") or 0) >= 0.999),
           chk("vertices with more than 4 influences", sk.get("more_than_4_influences"), "0", sk.get("more_than_4_influences") == 0,
               note="game engines skin with at most 4"),
           chk("weights not normalised", sk.get("not_normalised"), "0", sk.get("not_normalised") == 0),
           chk("bones a retarget needs (hips, thighs, shins, upper arms, forearms)", "all found" if not miss else "missing: " + ", ".join(miss),
               "all found", not miss),
           chk("largest volume change in a test pose", round(max(vols), 4) if vols else "not measured", "reported", True, gate=False),
           chk("bones", r.get("bones"), "reported", True, gate=False),
           chk("rest pose", ((r.get("analysis") or {}).get("pose") or {}).get("type"), "reported", True, gate=False)]
    w = r.get("weights") or {}
    if w.get("nearest_bone_share") is not None:
        out.append(chk("vertices weighted by nearest bone (bone heat left them empty)", w.get("nearest_bone_share"), "reported", True, gate=False))
    return out


def animation_checks(a: dict) -> list[dict]:
    """A clip on the approved rig, measured over its frames (first limits, Batch 8): the skeleton really moves, the skin does not tear or
    collapse at any sampled frame, the body does not sink into the floor, and the mesh is the rig's."""
    sm = a.get("same_mesh_as_rig") or {}
    return [chk("same mesh as the rig (triangles, size)", sm.get("triangles"), "unchanged", bool(sm.get("same"))),
            chk("frames", a.get("frames"), ">= 2", (a.get("frames") or 0) >= 2),
            chk("bones that move", a.get("moving_bones"), ">= 3", (a.get("moving_bones") or 0) >= 3),
            chk("edges stretched over 2x (worst sampled frame)", a.get("stretched_share_max"), "<= 0.002", (a.get("stretched_share_max") or 0) <= 0.002),
            chk("edges squashed under 0.35x (worst sampled frame)", a.get("squashed_share_max"), "<= 0.004", (a.get("squashed_share_max") or 0) <= 0.004),
            chk("lowest point below the floor (share of height)", a.get("below_floor_share"), "<= 0.02", (a.get("below_floor_share") or 0) <= 0.02),
            chk("length (s)", a.get("seconds"), "reported", True, gate=False),
            chk("root travel (m)", a.get("root_travel_m"), "reported", True, gate=False),
            chk("highest lowest point (m; feet off the floor)", a.get("highest_lowest_point_m"), "reported", True, gate=False)]


# what each format can carry back (Blender 5.3's importers and exporters): materials, texture maps (all / at least the base colour),
# skeleton and skin, clips. STL is geometry only; OBJ has no skeleton; an OBJ / FBX material has no slot for glTF's packed ORM map.
CARRIES = {"glb": ("materials", "maps_all", "skeleton", "clips"), "gltf": ("materials", "maps_all", "skeleton", "clips"),
           "fbx": ("materials", "maps_base", "skeleton", "clips"), "obj": ("materials", "maps_base"), "stl": (),
           "usd": ("materials", "maps_all", "skeleton", "clips"), "blend": ("materials", "maps_all", "skeleton", "clips")}


def _compare(src: dict, got: dict, fmt: str) -> list[str]:
    """Differences that matter for this format between the source scene and the re-imported file (empty = it matches)."""
    if got.get("error"):
        return [f"could not be read back: {got['error']}"]
    diff = []
    if got.get("triangles") != src.get("triangles"):
        diff.append(f"triangles {got.get('triangles'):,} instead of {src.get('triangles'):,}")
    a, b = src.get("size_m") or [0, 0, 0], got.get("size_m") or [0, 0, 0]
    rel = max((abs(x - y) / max(abs(x), 1e-9) for x, y in zip(a, b)), default=1.0)
    if rel > 0.01:
        diff.append(f"size {b} m instead of {a} m ({rel:.1%} off)")
    can = CARRIES.get(fmt, ())
    if "materials" in can and (got.get("materials") or 0) < (src.get("materials") or 0):
        diff.append(f"{got.get('materials')} material(s) instead of {src.get('materials')}")
    if "maps_all" in can and (got.get("images") or 0) < (src.get("images") or 0):
        diff.append(f"{got.get('images')} texture map(s) instead of {src.get('images')}")
    if "maps_base" in can and src.get("images") and not got.get("images"):
        diff.append("no texture map came back")
    if "skeleton" in can and src.get("bones"):
        if got.get("bones") != src.get("bones") or sorted(got.get("bone_names") or []) != sorted(src.get("bone_names") or []):
            diff.append(f"{got.get('bones')} bones instead of {src.get('bones')} (or other names)")
        if (got.get("skinned_meshes") or 0) < (src.get("skinned_meshes") or 0):
            diff.append(f"{got.get('skinned_meshes')} skinned mesh(es) instead of {src.get('skinned_meshes')}")
    if "clips" in can and src.get("clips"):
        fs, fg = sorted(c["frames"] for c in src["clips"]), sorted(c["frames"] for c in got.get("clips") or [])
        if len(fg) != len(fs) or any(abs(x - y) > 1 for x, y in zip(fs, fg)):
            diff.append(f"clips {fg} frames instead of {fs}")
    return diff


def export_checks(e: dict) -> list[dict]:
    """Test G (Batch 9): every exported file imported again and compared with the asset it was written from: triangles, size, materials,
    texture maps, skeleton and skin, clips, as far as the format can carry them. An engine package adds its headless engine check."""
    b = e.get("blender") or {}
    src = b.get("source") or {}
    out = []
    if not e.get("formats") and not e.get("engine_summary"):
        out.append(chk("files exported", "none", "at least one", False))
    for fmt in e.get("formats") or []:
        if fmt in (b.get("errors") or {}):
            out.append(chk(f"{fmt.upper()} written", b["errors"][fmt], "written", False))
            continue
        got = (b.get("reimport") or {}).get(fmt)
        if got is None:
            out.append(chk(f"{fmt.upper()} read back", "not measured", "measured", False))
            continue
        diff = _compare(src, got, fmt)
        carried = ["triangles", "size"] + [x for x in ("materials", "skeleton", "clips") if x in CARRIES.get(fmt, ()) and
                                           (x != "skeleton" or src.get("bones")) and (x != "clips" or src.get("clips"))]
        out.append(chk(f"{fmt.upper()} read back matches the asset", "; ".join(diff) if diff else "same " + ", ".join(carried),
                       "same", not diff, note=f"{got.get('triangles', 0):,} triangles, {got.get('materials', 0)} material(s), "
                                              f"{got.get('images', 0)}/{src.get('images', 0)} maps, {got.get('bones', 0)} bones, "
                                              f"{len(got.get('clips') or [])} clip(s)" if not got.get("error") else ""))
        if src.get("images") and got.get("images") is not None and got.get("images") != src.get("images") and "maps_base" in CARRIES.get(fmt, ()):
            out.append(chk(f"{fmt.upper()} texture maps", f"{got.get('images')}/{src.get('images')}", "reported", True, gate=False,
                           note=f"{fmt.upper()} materials have no slot for glTF's packed occlusion / roughness / metallic map"))
    es = e.get("engine_summary")
    if es:
        probs = (es.get("validation") or {}).get("problems") or []
        out.append(chk(f"engine package ({es.get('target_name')}) and its import check", es.get("status"), "passed or files checked", not probs,
                       note="; ".join(probs[:4]) if probs else ""))
    for w in b.get("warnings") or []:
        out.append(chk("export note", w, "reported", True, gate=False))
    return out


CAP_HEAVY = 0.25      # a part whose flat caps are more than this share of its surface was a patch of another part's skin


def parts_checks(seg: dict) -> list[dict]:
    """A parts version: the surface kept, every part has faces, and per part whether it is a closed volume (measured, never assumed) and
    how much of it is flat cap (a cap stands in for a surface the generator never made: hair over a head leaves the head open there)."""
    parts = seg.get("parts") or []
    sa = seg.get("surface_area_m2") or {}
    out = [chk("parts", len(parts), ">= 1", len(parts) >= 1)]
    if sa.get("input"):
        diff = abs((sa.get("parts_without_caps") or 0) - sa["input"]) / sa["input"]
        out.append(chk("surface kept (parts without caps vs input)", round(diff, 5), "<= 0.001", diff <= 0.001))
    out.append(chk("every part has faces", min((p.get("faces") or 0) for p in parts) if parts else 0, "> 0",
                   all((p.get("faces") or 0) > 0 for p in parts)))
    for p in parts:
        cap = p.get("cap_area_share") or 0
        state = "closed volume" if p.get("closed") else f"open: {p.get('open_edges', 0)} open, {p.get('non_manifold_edges', 0)} non-manifold edges"
        out.append(chk(f"part {p['name']}", state, "closed volume", bool(p.get("closed")), gate=False,
                       note=(f"{(p.get('area_share') or 0):.1%} of the surface; caps {cap:.0%}"
                             + ("; mostly cap: a patch of another part's skin, its hidden surface was never generated (AI completion needed)"
                                if cap > CAP_HEAVY else ""))))
    return out


def mesh_checks(rep: dict, target: str = "general") -> list[dict]:
    """Checks from an inspection report. Open edges and non-manifold edges block only a 3D-print asset (a watertight solid is required
    there); for other targets they are reported, because an open sheet or a hollow part can be intended."""
    printing = target == "print"
    w = rep.get("walls") or {}
    dims = rep.get("dimensions_m") or [0, 0, 0]
    return [
        chk("triangles", rep.get("game_triangles", 0), "> 0", rep.get("game_triangles", 0) > 0),
        chk("non-finite vertices", rep.get("nonfinite_vertices", 0), "0", rep.get("nonfinite_vertices", 0) == 0),
        chk("size (m)", dims, "every side > 0", all(x > 0 for x in dims)),
        chk("hollow skin (thin walls around a closed cavity)", bool(w.get("hollow_skin")), "no", not w.get("hollow_skin"),
            note=f"{(w.get('thin_share') or 0):.0%} of walls under 1% of size (p10/p50/p90 {w.get('wall_mm_p10_p50_p90')} mm); "
                 f"cavity enclosure {w.get('enclosure_median')} (skin from 0.9)" + ("; a hollow skin breaks voxel and quad rebuilds: repair "
                                                                                   "it (solid from skin) or build one subject per picture"
                                                                                   if w.get("hollow_skin") else "")),
        chk("open edges (after merging seam duplicates)", rep.get("boundary_edges", 0), "0" if printing else "reported",
            rep.get("boundary_edges", 0) == 0, gate=printing),
        chk("non-manifold edges", rep.get("non_manifold_edges", 0), "0" if printing else "reported", rep.get("non_manifold_edges", 0) == 0,
            gate=printing),
        chk("self-intersecting faces (share)", (rep.get("self_intersections") or {}).get("share"), f"<= {SELF_X_LIMIT:.0%}",
            ((rep.get("self_intersections") or {}).get("share") or 0) <= SELF_X_LIMIT,
            note=f"{(rep.get('self_intersections') or {}).get('pairs', 0)} crossing triangle pairs; a crumpled surface has thousands"),
        chk("inconsistently wound edges", rep.get("inconsistent_winding_edges", 0), "reported", rep.get("inconsistent_winding_edges", 0) == 0,
            gate=False),
        chk("degenerate faces", rep.get("degenerate_faces", 0), "reported", rep.get("degenerate_faces", 0) == 0, gate=False),
        chk("connected components", rep.get("components", 0), "reported", True, gate=False,
            note=f"{rep.get('components_closed', 0)} closed"),
        chk("signed volume (m3)", rep.get("signed_volume_m3"), "reported", True, gate=False),
    ]
