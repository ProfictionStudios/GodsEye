"""Geometry workspace (redesign Batch 3): what each geometry operation is and where it runs, and the optional automatic preset.

Manual (the default): the user ticks operations and runs one stage at a time; every output is a version that waits for the user's
approval. Automatic (only when the user switches it on and presses Start): the chosen steps run in order, and a step's output is
approved only when every gate passed - the user's Start is that approval, and each approval note says so. The chain stops at the first
step that fails, is blocked or makes nothing, and says why. Repair runs only when the newest inspection asks for it.
"""
from __future__ import annotations

import asyncio
import time

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..projectmemory import memory
from . import providers, runner, states as S, store, validators

router = APIRouter()

AUTO_STEPS = ("inspect", "repair", "optimise", "retopo", "uv")
OPS = [  # every checkbox of the workspace: the stage that really does it, and what it does
    {"key": "validate", "stage": "inspect", "label": "Mesh validation, hole detection, pieces",
     "does": "Measures open edges (holes), non-manifold edges, pieces, self-intersections, wall thickness and size. Changes nothing."},
    {"key": "repair", "stage": "repair", "label": "Mesh repair",
     "does": "Fills small holes, fixes non-manifold edges and inconsistent winding, removes fragments: only what the inspection found."},
    {"key": "merge_by_distance", "stage": "optimise", "label": "Remove duplicate geometry (merge by distance)",
     "does": "Merges vertices closer than the tolerance and deletes duplicated faces."},
    {"key": "remove_degenerate", "stage": "optimise", "label": "Remove degenerate faces", "does": "Dissolves zero-area faces and zero-length edges."},
    {"key": "remove_loose", "stage": "optimise", "label": "Remove loose pieces",
     "does": "Deletes loose vertices and edges, and pieces under 0.2% of the faces (never the largest)."},
    {"key": "recalc_normals", "stage": "optimise", "label": "Normal correction", "does": "Makes every face point outward."},
    {"key": "limited_dissolve", "stage": "optimise", "label": "Limited dissolve",
     "does": "Merges faces lying flat within the angle, keeping UV seams and material borders."},
    {"key": "planar", "stage": "optimise", "label": "Planar simplification",
     "does": "Blender's planar decimation: big savings on flat hard-surface props, little on organic shapes."},
    {"key": "decimate", "stage": "optimise", "label": "Decimation to a polygon target",
     "does": "Collapse decimation to the preset's triangle target. Keeps the shape, not the edge flow. Not retopology."},
    {"key": "voxel_remesh", "stage": "optimise", "label": "Voxel remesh (only when needed)",
     "does": "Rebuilds a closed surface. Closes holes and joins pieces, but loses features thinner than about 2 voxels and drops colours."},
    {"key": "retopo", "stage": "retopo", "label": "Retopology", "does": "Rebuilds the mesh as clean quads (QuadriFlow) or triangles with a budget."},
    {"key": "uv", "stage": "uv", "label": "UV generation", "does": "Unwraps the mesh into one 0..1 layout; the geometry is not changed."},
]


class AutoReq(BaseModel):
    steps: list[str]
    optimise: dict = {}            # LocalOptimise settings: ops, preset or target_tris, merge_mm, dissolve_deg, planar_deg, voxel_mm
    retopo: dict = {}
    uv: dict = {}


@router.get("/api/pipeline/geometry/options")
def options():
    return {"ops": OPS, "presets": providers.OPTIMISE_PRESETS, "cleanup": providers.CLEANUP_OPS, "auto_steps": AUTO_STEPS}


def _state(pid: str) -> dict:
    return ((store.project(pid) or {}).get("state") or {}).get("geometry_auto") or {}


def _set(pid: str, **kw):
    cur = _state(pid)
    cur.update(kw, updated=time.time())
    memory.update_state(pid, geometry_auto=cur)


async def _wait(rid: str, timeout: float = 4 * 3600) -> dict:
    t0 = time.time()
    while True:
        r = store.run(rid)
        if not r or r["state"] not in S.ACTIVE or time.time() - t0 > timeout:
            return r
        await asyncio.sleep(2)


async def _chain(pid: str, b: AutoReq):
    note = "approved by the automatic geometry preset you started (every gate passed)"
    done = []
    try:
        for step in b.steps:
            _set(pid, status="running", step=step, done=done)
            if step == "repair":
                cur = store.newest(pid, "geometry")
                rep = validators.last_report(cur["id"]) if cur else None
                plan = validators.repair_plan(rep or {}, ((store.spec(pid) or {}).get("target")) or "general") if rep else []
                if not plan:
                    memory.event(pid, "decision", "Automatic geometry: repair skipped (the newest inspection found nothing to repair)")
                    done.append({"step": step, "result": "skipped: nothing to repair"})
                    continue
            settings = {"optimise": b.optimise, "retopo": b.retopo, "uv": b.uv}.get(step, {})
            r = await runner.start(pid, step, settings=dict(settings))
            r = await _wait(r["id"])
            if step == "inspect":
                if r["state"] != S.PASSED:
                    raise RuntimeError(f"inspection {r['state'].lower()}: {r.get('error') or ''}")
                done.append({"step": step, "result": "measured", "run": r["id"]})
                continue
            if r["state"] == S.WAITING and r.get("outputs"):
                runner.approve(r["outputs"][0], note)
                v = store.version(r["outputs"][0])
                done.append({"step": step, "result": f"{v['kind']} v{v['number']} approved", "run": r["id"], "version": v["id"]})
                continue
            why = r.get("error") or "; ".join(h["note"] for h in (r.get("history") or [])[-2:]) or r["state"]
            raise RuntimeError(f"{step} stopped ({r['state']}): {why}")
        _set(pid, status="done", step=None, done=done, error="")
        memory.event(pid, "stage", "Automatic geometry finished: " + "; ".join(f"{d['step']}: {d['result']}" for d in done))
    except Exception as e:  # noqa: the chain stops and says why; what was approved stays approved
        _set(pid, status="stopped", done=done, error=str(e)[:600])
        memory.event(pid, "error", f"Automatic geometry stopped at {_state(pid).get('step')}: {e}")


@router.post("/api/pipeline/projects/{pid}/geometry/auto")
async def auto(pid: str, b: AutoReq):
    if not store.project(pid):
        raise HTTPException(404, "asset project not found")
    bad = [s for s in b.steps if s not in AUTO_STEPS]
    if bad or not b.steps:
        raise HTTPException(400, f"steps must be some of {', '.join(AUTO_STEPS)}")
    st = _state(pid)
    if st.get("status") == "running" and time.time() - (st.get("updated") or 0) < 4 * 3600:
        raise HTTPException(409, "an automatic geometry preset is already running for this project")
    if "optimise" in b.steps:
        try:
            providers.LocalOptimise.config(b.optimise)
        except ValueError as e:
            raise HTTPException(400, str(e))
    steps = [s for s in AUTO_STEPS if s in b.steps]           # the safe order, whatever order was sent
    _set(pid, status="running", steps=steps, step=steps[0], done=[], error="", started=time.time())
    memory.event(pid, "decision", f"Automatic geometry started by the user: {', '.join(steps)}")
    asyncio.get_running_loop().create_task(_chain(pid, AutoReq(steps=steps, optimise=b.optimise, retopo=b.retopo, uv=b.uv)))
    return {"started": True, "steps": steps}
