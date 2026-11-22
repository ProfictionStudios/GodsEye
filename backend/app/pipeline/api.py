"""/api/pipeline: asset projects, stage runs, versions, approvals (docs/pipeline/GODSEYE_PIPELINE_ARCHITECTURE.md)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from ..projectmemory import memory
from . import context, providers, runner, states as S, store
from .stages import CATEGORIES, INPUT_MODES, STAGES, TARGETS, workflow

router = APIRouter()


class NewProject(BaseModel):
    name: str
    category: str = "prop"
    input_mode: str = "image"
    target: str = "general"
    topology: str = "auto"
    poly_budget: int | None = None
    texture: str = "pbr"
    segmentation: bool = False
    rig: bool = False


class RunReq(BaseModel):
    provider: str | None = None
    inputs: list[str] | None = None
    settings: dict = {}
    override: bool = False


class Note(BaseModel):
    note: str = ""


def _need(pid: str) -> dict:
    p = store.project(pid)
    if not p:
        raise HTTPException(404, "asset project not found")
    return p


@router.get("/api/pipeline/stages")
def pipeline_stages():
    return {"stages": [{"key": s.key, "title": s.title, "description": s.description, "makes": s.output, "needs": s.needs, "takes": s.takes,
                        "batch": s.batch} for s in STAGES.values()],
            "providers": providers.listing(), "states": S.LABELS, "categories": CATEGORIES, "targets": TARGETS, "input_modes": INPUT_MODES}


@router.get("/api/pipeline/projects")
def pipeline_projects():
    return store.projects()


@router.post("/api/pipeline/projects")
def pipeline_create(b: NewProject):
    if b.category not in CATEGORIES or b.target not in TARGETS or b.input_mode not in INPUT_MODES:
        raise HTTPException(400, f"category must be one of {CATEGORIES}, target one of {TARGETS}, input_mode one of {INPUT_MODES}")
    if b.topology not in ("auto", "quad", "triangle"):
        raise HTTPException(400, "topology must be auto, quad or triangle")
    return store.create_project(b.name, category=b.category, input_mode=b.input_mode, target=b.target, topology=b.topology,
                                poly_budget=b.poly_budget, texture=b.texture, segmentation=b.segmentation, rig=b.rig)


@router.get("/api/pipeline/projects/{pid}")
def pipeline_project(pid: str):
    p = _need(pid)
    runs = store.runs(pid)
    vs = store.versions(pid)
    cur = (p.get("state") or {}).get("pipeline_current", {})
    out = []
    for w in workflow(p["spec"] or {}):
        st = STAGES[w["stage"]]
        mine = [r for r in runs if r["stage"] == st.key]
        _, problems = store.resolve_inputs(pid, st.key)
        prov = providers.get(st.key)
        av = prov.available()
        out.append({**w, "description": st.description, "makes": st.output, "latest_run": mine[-1] if mine else None, "runs": len(mine),
                    "versions": [v for v in vs if v["kind"] == st.output] if st.output else [],
                    "ready": not problems and av["ok"], "blocked_by": problems + ([] if av["ok"] else [av["reason"]]),
                    "provider": prov.describe()})
    return {"project": p, "current": cur, "stages": out, "events": memory.events(pid, 40)}


@router.post("/api/pipeline/projects/{pid}/spec")
async def pipeline_spec(pid: str, force: bool = False):
    _need(pid)
    try:
        return await context.make_spec(pid, force)
    except Exception as e:  # noqa
        raise HTTPException(503, f"Demon could not write the spec: {type(e).__name__}: {e}")


@router.get("/api/pipeline/projects/{pid}/context/{stage}")
def pipeline_context(pid: str, stage: str):
    _need(pid)
    if stage not in STAGES:
        raise HTTPException(404, "unknown stage")
    pkg = context.compile_stage(pid, stage)
    return {k: v for k, v in pkg.items() if k != "text"} | {"chars": len(pkg["text"])}


@router.post("/api/pipeline/projects/{pid}/stages/{stage}/run")
async def pipeline_run(pid: str, stage: str, b: RunReq):
    _need(pid)
    try:
        return await runner.start(pid, stage, provider=b.provider, inputs=b.inputs, settings=b.settings, override=b.override)
    except KeyError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.get("/api/pipeline/runs/{rid}")
def pipeline_run_get(rid: str):
    r = store.run(rid)
    if not r:
        raise HTTPException(404, "run not found")
    return r


@router.post("/api/pipeline/runs/{rid}/retry")
async def pipeline_retry(rid: str):
    try:
        return await runner.retry(rid)
    except KeyError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(409, str(e))


@router.get("/api/pipeline/versions/{vid}")
def pipeline_version(vid: str):
    v = store.version(vid)
    if not v:
        raise HTTPException(404, "version not found")
    return {**v, "intact": store.intact(v), "validations": store.validations(vid),
            "lineage": [{"id": x["id"], "kind": x["kind"], "number": x["number"]} for x in store.lineage(vid)]}


@router.get("/api/pipeline/versions/{vid}/file/{role}")
def pipeline_version_file(vid: str, role: str):
    v = store.version(vid)
    p = store.file_path(v, role) if v else None
    if not p or not p.is_file():
        raise HTTPException(404, "file not found")
    return FileResponse(p)


@router.post("/api/pipeline/versions/{vid}/approve")
def pipeline_approve(vid: str, b: Note):
    try:
        return runner.approve(vid, b.note)
    except KeyError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(409, str(e))


@router.post("/api/pipeline/versions/{vid}/reject")
def pipeline_reject(vid: str, b: Note):
    try:
        return runner.reject(vid, b.note)
    except KeyError as e:
        raise HTTPException(404, str(e))
