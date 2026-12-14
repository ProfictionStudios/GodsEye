"""/api/pipeline: asset projects, stage runs, versions, approvals (docs/pipeline/GODSEYE_PIPELINE_ARCHITECTURE.md)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from ..projectmemory import memory
from . import compare, context, geometry, newmodel, providers, runner, states as S, store, tripo  # noqa: F401  tripo / compare register job kinds
from .stages import CATEGORIES, INPUT_MODES, STAGES, TARGETS, workflow

router = APIRouter()
router.include_router(newmodel.router)     # New Model workspace + per-workspace agents (redesign Batch 2)
router.include_router(geometry.router)     # Geometry workspace: operations and the automatic preset (redesign Batch 3)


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
    variants: int = 1          # mesh stages: this many independent runs (each a version to compare)


class SubjectsReq(BaseModel):
    asset_id: str


class TripoReq(BaseModel):
    enabled: bool | None = None
    key: str | None = None
    remove_key: bool = False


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
    from .. import jobs
    import json as _json
    for v in vs:                                    # the newest deterministic validation travels with each version
        vals = [x for x in store.validations(v["id"]) if x["kind"] == "deterministic"]
        v["validation"] = {k: vals[-1][k] for k in ("passed", "checks", "created")} if vals else None
        if vals and (vals[-1].get("summary") or "").startswith("{"):
            try:
                v["validation"]["report"] = _json.loads(vals[-1]["summary"])     # the full inspection measurements
            except ValueError:
                pass
        v["current"] = cur.get(v["group"]) == v["id"]
        refs = [x for x in store.validations(v["id"]) if x["kind"] == "reference"]
        if refs:                                    # the newest comparison with the reference pictures (a report, never a gate)
            v["compare"] = {"checks": refs[-1]["checks"], "created": refs[-1]["created"]}
    insp = {}
    for r in runs:                                  # inspections are recorded on the inspected version
        if r["stage"] == "inspect" and r.get("inputs"):
            insp[r["inputs"][0]] = r["id"]
    out = []
    for w in workflow(p["spec"] or {}):
        st = STAGES[w["stage"]]
        mine = [r for r in runs if r["stage"] == st.key]
        last = dict(mine[-1]) if mine else None
        if last and last.get("job_id") and last["state"] in S.ACTIVE:
            j = jobs._jobs.get(last["job_id"]) or {}
            last["job"] = {k: j.get(k) for k in ("id", "status", "progress", "message", "stage", "stages")} if j else None
        _, problems = store.resolve_inputs(pid, st.key)
        every = providers.REGISTRY[st.key]
        lst = [pp for pp in every if not pp.editor]       # edit tools (parts, texture regions) run from a version, not as the stage's run
        av = lst[0].available()
        out.append({**w, "description": st.description, "makes": st.output, "needs": st.needs, "takes": st.takes,
                    "latest_run": last, "runs": [{k: r[k] for k in ("id", "state", "label", "attempt", "provider", "created", "error", "outputs")}
                                                 for r in mine[-8:]],
                    "versions": [v for v in vs if v["kind"] == st.output] if st.output else [],
                    "ready": not problems and any(pp.available()["ok"] for pp in lst),
                    "blocked_by": problems + ([] if any(pp.available()["ok"] for pp in lst) else [av["reason"]]),
                    "providers": [pp.describe() for pp in every]})
    return {"project": p, "current": cur, "stages": out, "inspected": insp, "events": memory.events(pid, 40)}


@router.post("/api/pipeline/projects/{pid}/spec")
async def pipeline_spec(pid: str, force: bool = False):
    _need(pid)
    try:
        return await context.make_spec(pid, force)
    except Exception as e:  # noqa
        raise HTTPException(503, f"the agent could not write the spec: {type(e).__name__}: {e}")


@router.get("/api/pipeline/projects/{pid}/context/{stage}")
def pipeline_context(pid: str, stage: str):
    _need(pid)
    if stage not in STAGES:
        raise HTTPException(404, "unknown stage")
    pkg = context.compile_stage(pid, stage)
    return {k: v for k, v in pkg.items() if k != "text"} | {"chars": len(pkg["text"])}


@router.post("/api/pipeline/projects/{pid}/stages/{stage}/run")
async def pipeline_run(pid: str, stage: str, b: RunReq):
    """One run, or with variants > 1 (mesh stages only) several independent runs whose versions can be compared: {"runs": [...]}."""
    _need(pid)
    n = max(1, min(4, int(b.variants or 1)))
    if n > 1 and stage not in ("hd_mesh", "prod_mesh"):
        raise HTTPException(400, "variants are for the mesh generation stages only")
    try:
        runs = [await runner.start(pid, stage, provider=b.provider, inputs=b.inputs, override=b.override,
                                   settings={**b.settings, **({"variant": k + 1, "variants": n} if n > 1 else {})}) for k in range(n)]
    except KeyError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return runs[0] if n == 1 else {"runs": runs}


@router.get("/api/pipeline/projects/{pid}/repair-plan")
def pipeline_repair_plan(pid: str):
    """What the Repair stage would do to the newest mesh, from its newest inspection (no inspection yet: say so)."""
    from . import validators
    p = _need(pid)
    v = store.newest(pid, "geometry")
    if not v:
        return {"version": None, "plan": [], "unrepairable": [], "note": "no mesh yet"}
    rep = validators.last_report(v["id"])
    if not rep:
        return {"version": {"id": v["id"], "kind": v["kind"], "number": v["number"]}, "plan": [], "unrepairable": [],
                "note": "this mesh has no inspection yet: run Inspect first"}
    target = (p["spec"] or {}).get("target") or "general"
    return {"version": {"id": v["id"], "kind": v["kind"], "number": v["number"]}, "plan": validators.repair_plan(rep, target),
            "unrepairable": validators.unrepairable(rep), "note": ""}


class PartsEdit(BaseModel):
    ops: list[dict]


@router.post("/api/pipeline/versions/{vid}/parts-edit")
async def pipeline_parts_edit(vid: str, b: PartsEdit):
    """Rename, merge, delete, cap or split parts of a parts version: the result is a new parts version (the old one is kept)."""
    v = store.version(vid)
    if not v or v["kind"] != "parts":
        raise HTTPException(404, "parts version not found")
    allowed = {"rename", "merge", "delete", "cap", "split_loose"}
    bad = [o.get("op") for o in b.ops if o.get("op") not in allowed]
    if bad or not b.ops:
        raise HTTPException(400, f"operations must be among {sorted(allowed)}")
    return await runner.start(v["project_id"], "segment", provider="blender_parts_edit", inputs=[vid], settings={"ops": b.ops})


class TextureEdit(BaseModel):
    view: str = "front"
    box: list[float]
    prompt: str
    feather: int | None = None
    seed: int | None = None


@router.post("/api/pipeline/versions/{vid}/texture-edit")
async def pipeline_texture_edit(vid: str, b: TextureEdit):
    """Region edit of a texture version: MiniMax H3 edits the boxed area of one side picture, and the result is written back into the
    base-colour map inside the box where the surface is visible from that side. The result is a new texture version (the old one is
    kept); the geometry and UV versions it was made for must still be approved and current."""
    v = store.version(vid)
    if not v or v["kind"] != "texture_set":
        raise HTTPException(404, "texture version not found")
    st = {k: x for k, x in b.model_dump().items() if x is not None}
    try:
        providers.LocalTextureEdit.check_settings(st)
    except ValueError as e:
        raise HTTPException(400, str(e))
    made_for = [i for i in (v.get("inputs") or []) if (store.version(i) or {}).get("group") in ("geometry", "uv")]
    return await runner.start(v["project_id"], "texture", provider="texture_region_edit", inputs=[vid, *made_for], settings=st)


def _rig_input(pid: str) -> dict:
    geo = store.current(pid, "geometry")
    if not geo:
        raise HTTPException(409, "no approved mesh yet")
    tex = store.current(pid, "texture")
    return tex if tex and not tex["stale"] and geo["id"] in (tex.get("inputs") or []) else geo


@router.post("/api/pipeline/projects/{pid}/rig-check")
async def pipeline_rig_check(pid: str):
    """Can the current mesh get an automatic humanoid rig? Front-silhouette landmarks (legs apart, arms out, neck), T / A pose, symmetry,
    facing. Measures only; nothing is stored as a version."""
    import asyncio
    _need(pid)
    v = _rig_input(pid)
    r = await asyncio.to_thread(providers._anim_blender, "rigcheck", store.file_path(v, "mesh"), [], 600)
    if not r.get("ok"):
        raise HTTPException(422, r.get("error") or "the rig check did not run")
    memory.update_state(pid, pipeline_rig_check={**{k: r.get(k) for k in ("riggable", "type", "pose", "reasons", "warnings", "symmetry",
                                                                           "facing", "legs_apart")}, "version": v["id"]})
    return {**r, "version": {"id": v["id"], "kind": v["kind"], "number": v["number"]}}


@router.post("/api/pipeline/projects/{pid}/mesh2motion")
async def pipeline_mesh2motion(pid: str):
    """Rig by hand: the current (textured) mesh becomes a Mesh2Motion character in the Anim Studio; the answer has the page to open.
    After rigging and exporting there, the rig stage's "mesh2motion_import" provider takes the character's version back."""
    import asyncio

    from ..anim import characters as CH
    p = _need(pid)
    v = _rig_input(pid)
    ch = await asyncio.to_thread(CH.create, f"{p['name']} ({v['kind']} v{v['number']})", store.file_path(v, "mesh"), f"asset pipeline {pid}")
    link = {"character": ch["id"], "version": v["id"], "url": f"/mesh2motion/?ge_char={ch['id']}&ge_file=original"}
    memory.update_state(pid, pipeline_m2m=link)
    memory.event(pid, "stage", f"{v['kind']} v{v['number']} sent to Mesh2Motion as character {ch['id']} (rig it there, then import)")
    return link


@router.post("/api/pipeline/versions/{vid}/compare")
async def pipeline_compare(vid: str):
    """Compare a mesh version with the approved reference pictures (outline at real size and flat colours per view), as a job. The result
    is recorded as a "reference" validation of the version: a report for the user, never a gate."""
    try:
        return jobs_public(await compare.start(vid))
    except ValueError as e:
        raise HTTPException(400, str(e))


def jobs_public(j: dict) -> dict:
    from .. import jobs
    return jobs.public(j)


@router.post("/api/pipeline/subjects")
async def pipeline_subjects(b: SubjectsReq):
    """Separate subjects in an uploaded picture (largest first, boxes in pixels) so the user can pick which one to build."""
    from .. import db
    a = db.get_asset(b.asset_id)
    if not a:
        raise HTTPException(404, "picture not found")
    found = await providers.detect_subjects(a["path"], f"pick_{b.asset_id}")
    return {**found, "asset_id": b.asset_id, "url": f"/api/assets/{b.asset_id}/file"}


@router.get("/api/pipeline/tripo")
def pipeline_tripo():
    from . import tripo
    return tripo.status()


@router.post("/api/pipeline/tripo")
def pipeline_tripo_set(b: TripoReq):
    """Switch the optional Tripo provider on or off and save / remove its API key (DPAPI). The key is never sent back."""
    from . import tripo
    try:
        return tripo.configure(b.enabled, b.key, b.remove_key)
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
