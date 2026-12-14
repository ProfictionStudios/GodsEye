"""New Model workspace (redesign Batch 2): one request from the simple Reference + Configuration screen to a pipeline project with an
untextured model on the way.

What really happens on Generate:
1. a pipeline asset project is created from the configuration;
2. the reference stage stores the picture(s) as untouchable originals and checks them (resolution, one subject per picture);
3. ONLY if every reference check passed, that reference version is approved: pressing Generate with these pictures is the user's
   approval of them, and the approval note says so. A failing reference stops here and the reason is returned;
4. in the background: the workspace's AI agent writes the asset spec from the pictures and prompt (a failure is recorded, generation
   still starts), then the chosen generation model starts. The HD mesh is kept exactly as the generator made it.

Textures are never generated here: the Textures step does that after the geometry is reviewed. textures:
  off        (default) TRELLIS.2 still paints its colours; they stay in the HD mesh as the Textures step's best colour source (every
             side), and the model is shown untextured.
  geometry   TRELLIS.2 without its texture branch (comfy.geometry_only): about 2 min 46 s faster on the 3090 (measured on the chest);
             the Textures step then starts from the reference pictures.
  generator  the model opens with TRELLIS.2's own colours (a draft).
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..projectmemory import memory
from . import agent as AG, providers, runner, states as S, store
from .stages import CATEGORIES, TARGETS

router = APIRouter()

# what each generation model really does here (only real settings; the UI shows nothing a backend ignores)
GENERATORS = {
    "local_single": {"provider": "local_hd", "views": "single", "name": "TRELLIS.2 + Pixal3D", "where": "local",
                     "modes": ["image", "text"], "pictures": "one picture", "colours": True, "view_resolution": False, "poly_target": False,
                     "time": "about 6 to 8 minutes on the RTX 3090",
                     "note": "Returns its own colours with the mesh; they are kept as a colour source for the Textures step."},
    "local_multi": {"provider": "local_hd", "views": "multi", "name": "Hunyuan3D 2.0 multi-view", "where": "local",
                    "modes": ["multi", "image", "text"], "pictures": "front, plus left, back, right if you have them", "colours": False,
                    "view_resolution": True, "poly_target": False, "time": "about 8 to 12 minutes on the RTX 3090",
                    "note": "Shape only. Views you do not upload are drawn by MiniMax H3 from the front picture (1.0 MP by default)."},
    "tripo_hd": {"provider": "tripo_hd", "views": "auto", "name": "Tripo H3.1 HD", "where": "cloud", "modes": ["image", "multi", "text"],
                 "pictures": "front, plus other views if you have them", "colours": False, "view_resolution": False, "poly_target": False,
                 "time": "a few minutes (Tripo's servers)", "note": "Cloud: sends your pictures to Tripo and uses Tripo credits. Untextured."},
    "tripo_smart": {"provider": "tripo_smart", "views": "auto", "name": "Tripo P2 Smart Mesh", "where": "cloud", "modes": ["image", "multi", "text"],
                    "pictures": "front, plus other views if you have them", "colours": False, "view_resolution": False, "poly_target": True,
                    "time": "a few minutes (Tripo's servers)",
                    "note": "Cloud: a production mesh with a polygon target (quads up to 25,000 or triangles up to 50,000). Uses Tripo credits."},
}
STAGE_OF = {"local_hd": "hd_mesh", "tripo_hd": "hd_mesh", "tripo_smart": "prod_mesh"}
PICTURE_TASK = ("Write ONE prompt for a text-to-image model that will draw the reference picture for a 3D model of the object described "
                "below. The picture must show the single object alone, whole and uncropped, centred, in a three-quarter front view, on a plain "
                "light grey background, with soft even studio light and no strong cast shadows, so its true colours and shape are clear. "
                "Keep every detail the description asks for; add nothing it does not. Keys: prompt (string), notes (array of short strings).")


def _available(key: str) -> dict:
    g = GENERATORS[key]
    stage = STAGE_OF[g["provider"]]
    p = next((x for x in providers.REGISTRY[stage] if x.key == g["provider"]), None)
    if not p:
        return {"ok": False, "reason": "not registered"}
    return p.available()


class NewModelReq(BaseModel):
    name: str
    prompt: str = ""                       # the description (text mode) or an optional hint
    views: dict[str, str]                  # {front: asset_id, left?, back?, right?}
    generator: str = "local_single"
    mode: str = "image"                    # image | multi | text
    textures: str = "off"                  # off (colours kept as a source) | geometry (no texture branch) | generator (show the colours)
    agent: str | None = None               # this workspace's agent (stored as the model3d choice)
    category: str = "prop"
    target: str = "general"
    topology: str = "auto"                 # for the later Geometry step (and Tripo Smart Mesh)
    poly_budget: int | None = None
    isolate: str = "auto"
    variants: int = 1                      # independent runs to compare (1-4)
    view_mp: float | None = None           # multi-view: resolution of the views MiniMax H3 draws for missing sides (default 1.0 MP)


class PromptReq(BaseModel):
    description: str
    agent: str | None = None


class AgentSet(BaseModel):
    agent: str


@router.get("/api/pipeline/agents")
async def agents_list():
    return {"workspaces": AG.WORKSPACES, "choices": AG.choices(), "agents": await AG.available()}


@router.post("/api/pipeline/agents/{workspace}")
def agents_set(workspace: str, b: AgentSet):
    try:
        return {"choices": AG.set_choice(workspace, b.agent)}
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.get("/api/pipeline/gallery")
def gallery():
    """The main 3D screen: pipeline projects (newest first) with a thumbnail and where they stand, and every reference picture."""
    from .stages import STAGES
    projects, refs = [], []
    for p in store.projects():
        pid = p["id"]
        vs = store.versions(pid)
        thumb = None
        for v in reversed([x for x in vs if x["kind"] not in ("reference",)]):
            if any(f["role"] == "preview" for f in v["files"]):
                thumb = f"/api/pipeline/versions/{v['id']}/file/preview"
                break
        rv = [v for v in vs if v["kind"] == "reference"]
        if not thumb and rv:
            thumb = f"/api/pipeline/versions/{rv[-1]['id']}/file/picture"
        runs = store.runs(pid)
        status = "no runs yet"
        if runs:
            last = runs[-1]
            status = f"{STAGES[last['stage']].title}: {S.LABELS.get(last['state'], last['state'])}"
        nm = (p.get("state") or {}).get("new_model") or {}
        projects.append({"id": pid, "name": p["name"], "updated": p.get("updated") or p.get("created") or 0, "thumb": thumb, "status": status,
                         "generator": GENERATORS.get(nm.get("generator") or "", {}).get("name"), "textures": nm.get("textures")})
        for v in rv:
            for f in v["files"]:
                if f["role"] == "picture" or f["role"].startswith("view_"):
                    refs.append({"project_id": pid, "project": p["name"], "version_id": v["id"], "view": "front" if f["role"] == "picture" else f["role"][5:],
                                 "url": f"/api/pipeline/versions/{v['id']}/file/{f['role']}", "created": v["created"]})
    projects.sort(key=lambda x: -x["updated"])
    refs.sort(key=lambda x: -x["created"])
    return {"projects": projects, "references": refs}


@router.get("/api/pipeline/new-model/options")
async def options():
    gens = []
    for k, g in GENERATORS.items():
        av = _available(k)
        gens.append({"key": k, **g, "available": av["ok"], "reason": av.get("reason", "")})
    return {"generators": gens, "agent": AG.choice("model3d"), "agents": await AG.available(), "categories": CATEGORIES, "targets": TARGETS}


@router.post("/api/pipeline/new-model/picture-prompt")
async def picture_prompt(b: PromptReq):
    """Text-to-3D, step 1: the workspace's agent turns the description into a reference-picture prompt (the user can edit it)."""
    if len(b.description.strip()) < 3:
        raise HTTPException(400, "describe the object first")
    aid = b.agent or AG.choice("model3d")
    try:
        res = await AG.ask_json(aid, f"{PICTURE_TASK}\n\nDescription: {b.description.strip()}")
    except AG.AgentError as e:
        raise HTTPException(502, f"the agent could not write the prompt: {e}")
    except Exception as e:  # noqa
        raise HTTPException(502, f"the agent could not write the prompt: {type(e).__name__}: {e}")
    prompt = str((res["answer"] or {}).get("prompt") or "").strip()
    if not prompt:
        raise HTTPException(502, f"{res['name']} answered without a prompt: {str(res['answer'])[:300]}")
    return {"prompt": prompt, "notes": (res["answer"] or {}).get("notes") or [], "agent": aid, "model": res["model"], "note": res.get("note", "")}


async def _after_reference(pid: str, stage: str, provider: str, settings: dict, variants: int, agent_id: str):
    """Background: spec by the agent (best effort, recorded), then the generation run(s). Sequential, so a local agent and the 3D
    generator never hold the GPU at the same time."""
    from . import context
    try:
        res = await context.make_spec(pid, force=True, agent_id=agent_id)
        memory.event(pid, "decision", f"New Model: spec written by {res.get('model')}")
    except Exception as e:  # noqa: the spec helps later stages; generation does not need it
        memory.event(pid, "error", f"New Model: the agent ({agent_id}) could not write the spec: {type(e).__name__}: {e}. Generation continues.")
    try:
        for k in range(variants):
            await runner.start(pid, stage, provider=provider,
                               settings={**settings, **({"variant": k + 1, "variants": variants} if variants > 1 else {})})
    except Exception as e:  # noqa
        memory.event(pid, "error", f"New Model: the generation could not start: {type(e).__name__}: {e}")


@router.post("/api/pipeline/new-model")
async def new_model(b: NewModelReq):
    if b.generator not in GENERATORS:
        raise HTTPException(400, f"generator must be one of {', '.join(GENERATORS)}")
    g = GENERATORS[b.generator]
    if b.mode not in g["modes"]:
        raise HTTPException(400, f"{g['name']} does not do {b.mode} (it does {', '.join(g['modes'])})")
    if b.category not in CATEGORIES or b.target not in TARGETS:
        raise HTTPException(400, f"category must be one of {CATEGORIES}; target one of {TARGETS}")
    if b.topology not in ("auto", "quad", "triangle"):
        raise HTTPException(400, "topology must be auto, quad or triangle")
    if not b.views.get("front"):
        raise HTTPException(400, "a front picture is needed (upload one, or make one from the description first)")
    if b.textures not in ("off", "geometry", "generator"):
        raise HTTPException(400, "textures must be off, geometry or generator")
    if b.textures != "off" and not g["colours"]:
        raise HTTPException(400, f"{g['name']} makes no colours of its own; textures come from the Textures step")
    av = _available(b.generator)
    if not av["ok"]:
        raise HTTPException(409, f"{g['name']} cannot run: {av.get('reason')} (no other model is used without your choice)")
    agent_id = b.agent or AG.choice("model3d")
    if b.agent:
        AG.set_choice("model3d", b.agent)
    known = {a["id"]: a for a in await AG.available()}
    if agent_id not in known or known[agent_id]["status"] != "ok":
        why = known.get(agent_id, {}).get("reason") or "not available"
        raise HTTPException(409, f"the agent {agent_id} cannot run: {why}. Choose another agent (none is switched for you).")
    name = (b.name or "").strip() or "new model"
    input_mode = "text" if b.mode == "text" else "multi_image" if len([v for v in b.views.values() if v]) > 1 else "image"
    p = store.create_project(name, category=b.category, input_mode=input_mode, target=b.target, topology=b.topology,
                             poly_budget=b.poly_budget, texture="pbr", segmentation=False, rig=False)
    pid = p["id"]
    memory.update_state(pid, new_model={"generator": b.generator, "mode": b.mode, "textures": b.textures, "agent": agent_id,
                                        "prompt": b.prompt, "view_mp": b.view_mp, "variants": b.variants})
    memory.event(pid, "decision", f"New Model: {g['name']} ({g['where']}), mode {b.mode}, textures {b.textures}, agent {agent_id}"
                 + (f"; description: {b.prompt[:200]}" if b.prompt else ""))
    views = {k: v for k, v in b.views.items() if v}
    ref = await runner.start(pid, "reference", settings={"views": views, "isolate": "auto" if b.isolate != "off" else "off"})
    if ref["state"] != S.WAITING or not ref.get("outputs"):
        return {"project": store.project(pid), "reference_run": ref, "started": False,
                "stopped": ref.get("error") or "; ".join(h["note"] for h in ref.get("history", [])[-2:]) or ref["state"]}
    runner.approve(ref["outputs"][0], "approved from New Model: the user pressed Generate with these pictures (every reference check passed)")
    stage = STAGE_OF[g["provider"]]
    settings: dict = {"views": g["views"] if b.mode != "multi" else "multi"}
    if b.view_mp and g["view_resolution"]:
        settings["view_mp"] = float(b.view_mp)
    if b.textures == "geometry":
        settings["geometry_only"] = True
    if stage == "prod_mesh" and b.poly_budget:
        settings["face_limit"] = int(b.poly_budget)
    variants = max(1, min(4, int(b.variants or 1)))
    asyncio.get_running_loop().create_task(_after_reference(pid, stage, g["provider"], settings, variants, agent_id))
    return {"project": store.project(pid), "reference_run": store.run(ref["id"]), "started": True, "stage": stage,
            "generator": g["name"], "agent": agent_id}
