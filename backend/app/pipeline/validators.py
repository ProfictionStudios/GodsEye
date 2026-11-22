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


def chk(name: str, value, limit, passed: bool, gate: bool = True, note: str = "") -> dict:
    return {"name": name, "value": value, "limit": limit, "passed": bool(passed), "gate": gate, "note": note}


# ------------------------------------------------------------------ reference pictures
def reference_checks(v: dict) -> list[dict]:
    pic = store.file_path(v, "picture")
    out = [chk("files unchanged since stored (SHA-256)", store.intact(v), "all match", store.intact(v))]
    if not pic or not pic.is_file():
        return out + [chk("picture present", False, "a picture file", False)]
    try:
        with Image.open(pic) as im:
            fmt, (w, h) = im.format, im.size
    except Exception as e:  # noqa
        return out + [chk("readable picture", f"{type(e).__name__}: {e}", "PNG, JPEG or WebP", False)]
    out.append(chk("format", fmt, "PNG, JPEG or WebP", fmt in FORMATS))
    out.append(chk("shortest side (px)", min(w, h), f">= {MIN_SIDE}", min(w, h) >= MIN_SIDE))
    out.append(chk("shortest side, recommended (px)", min(w, h), f">= {GOOD_SIDE}", min(w, h) >= GOOD_SIDE, gate=False,
                   note="" if min(w, h) >= GOOD_SIDE else "small pictures give less detail; 512 px or more is recommended"))
    found = subjects.find_subjects(str(pic))
    out.append(chk("separate subjects in the picture", found["count"], "exactly 1", found["count"] == 1,
                   note=f"measured with {found['method']}" + ("; image-to-3D builds every subject into one mesh" if found["count"] > 1 else "")))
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
        chk("hollow skin (share of walls under 1% of size)", w.get("thin_share"), f"< {HOLLOW_LIMIT:.0%}",
            (w.get("thin_share") or 0) < HOLLOW_LIMIT,
            note=f"walls p10/p50/p90 {w.get('wall_mm_p10_p50_p90')} mm" + ("; a hollow skin breaks voxel and quad rebuilds. Build one "
                                                                         "subject per picture" if w.get("hollow_skin") else "")),
        chk("open edges (after merging seam duplicates)", rep.get("boundary_edges", 0), "0" if printing else "reported",
            rep.get("boundary_edges", 0) == 0, gate=printing),
        chk("non-manifold edges", rep.get("non_manifold_edges", 0), "0" if printing else "reported", rep.get("non_manifold_edges", 0) == 0,
            gate=printing),
        chk("inconsistently wound edges", rep.get("inconsistent_winding_edges", 0), "reported", rep.get("inconsistent_winding_edges", 0) == 0,
            gate=False),
        chk("degenerate faces", rep.get("degenerate_faces", 0), "reported", rep.get("degenerate_faces", 0) == 0, gate=False),
        chk("connected components", rep.get("components", 0), "reported", True, gate=False,
            note=f"{rep.get('components_closed', 0)} closed"),
        chk("signed volume (m3)", rep.get("signed_volume_m3"), "reported", True, gate=False),
    ]
