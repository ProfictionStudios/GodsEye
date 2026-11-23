"""Stage context compiler and Qwen ("Demon") calls for the asset pipeline.

Every request is built from the database for one stage only: the stage, the asset spec, the stage's input versions (pictures attached
as real image inputs, meshes named with their measurements, never pasted), the previous stage's summary, the inputs' validation
results, pinned instructions and the required output. Chat history, other projects and older versions are never sent.

Qwen plans, writes the asset spec and summarises a stage. It never certifies geometry: only Blender measurements pass a gate.
"""
from __future__ import annotations

import json

import httpx

from .. import config as C
from .. import routing
from ..projectmemory import memory, tokens
from ..projectmemory.compiler import b64
from . import store
from .stages import STAGES, workflow

ROUTE = "vision"          # the same model that reads reference pictures for 3D (one load serves both)
MAX_PICTURES = 3
RULES = ["Geometry is certified only by the measured checks listed here; do not claim a mesh is watertight or clean without them.",
         "Approved versions are never changed; every change is a new version.",
         "Say when information is missing instead of guessing."]


def _validation_block(v: dict) -> dict:
    vals = [x for x in store.validations(v["id"]) if x["kind"] == "deterministic"]
    if not vals:
        return {"measured": False}
    last = vals[-1]
    return {"passed": last["passed"],
            "checks": [{"name": c["name"], "value": c["value"], "limit": c["limit"], "passed": c["passed"]} for c in last["checks"]]}


def _previous(pid: str, stage: str) -> dict | None:
    """The summary of the newest approved version made by the workflow stage before this one."""
    sp = store.spec(pid) or {}
    keys = [w["stage"] for w in workflow(sp)]
    if stage not in keys:
        return None
    for k in reversed(keys[:keys.index(stage)]):
        out = STAGES[k].output
        if not out:
            continue
        vs = [v for v in store.versions(pid, kind=out) if v["approved"]]
        if vs:
            v = vs[-1]
            return {"stage": k, "version": f"{v['kind']} v{v['number']}", "summary": v["summary"]}
    return None


def compile_stage(pid: str, stage: str, inputs: list[str] | None = None, model: str = "") -> dict:
    """The context package for one stage. 'text' is what the model reads; 'attachments' are the pictures sent as images."""
    st = STAGES[stage]
    sp = store.spec(pid) or {}
    vin, problems = store.resolve_inputs(pid, stage, inputs)
    ins, pics = [], []
    for v in vin:
        ins.append({"version": f"{v['kind']} v{v['number']}", "id": v["id"], "approved": v["approved"], "summary": v["summary"],
                    "files": [{"role": f["role"], "name": f["name"], "sha256": f["sha256"][:16]} for f in v["files"]],
                    "validation": _validation_block(v)})
        pic = store.file_path(v, "picture")
        if pic and len(pics) < MAX_PICTURES:
            pics.append(str(pic))
    spec_view = {k: sp.get(k) for k in ("name", "category", "input_mode", "target", "topology", "poly_budget", "texture", "segmentation", "rig")}
    if sp.get("spec"):
        spec_view["details"] = sp["spec"]
    pkg = {
        "stage": {"key": st.key, "title": st.title, "does": st.description, "makes": st.output or "a measurement report"},
        "spec": spec_view,
        "inputs": ins,
        "blocked_by": problems,
        "previous_stage": _previous(pid, stage),
        "constraints": RULES + [i["text"] for i in memory.instructions(pid)],
        "workflow": [w["stage"] for w in workflow(sp)],
    }
    text = json.dumps(pkg, ensure_ascii=False, indent=1)
    n, exact = tokens.count(text, model) if model else (max(1, round(len(text) / 3.6)), False)
    return {**pkg, "attachments": pics, "text": text, "tokens": n, "tokens_exact": exact,
            "excluded": ["chat history", "other projects", "older versions not used as inputs", "mesh and texture file contents"]}


async def ask(pid: str, stage: str, task: str, inputs: list[str] | None = None, num_ctx: int = 8192, agent_id: str | None = None) -> dict:
    """One request for one stage: the compiled context plus the task, answered as JSON. The agent is the stage's workspace choice
    (pipeline/agent.py; 'auto' = local Qwen, exactly as before) unless agent_id names one."""
    from . import agent as AG
    aid = agent_id or AG.choice(AG.workspace_for_stage(stage))
    if aid != "auto":
        pkg = compile_stage(pid, stage, inputs, None)
        imgs = [b64(p)[0] for p in pkg["attachments"]]
        res = await AG.ask_json(aid, f"Project context (JSON):\n{pkg['text']}\n\nTask: {task}", imgs, num_ctx)
        return {"model": res["model"], "agent": aid, "answer": res["answer"], "tokens": pkg["tokens"], "pictures": res["pictures_sent"],
                "note": res.get("note") or ""}
    model = await routing.pick_name(ROUTE)
    await routing.make_room(model)
    pkg = compile_stage(pid, stage, inputs, model)
    imgs = [b64(p)[0] for p in pkg["attachments"]]
    msg = {"role": "user", "content": f"Project context (JSON):\n{pkg['text']}\n\nTask: {task}\nReply with ONLY a JSON object.",
           **({"images": imgs} if imgs else {})}
    async with httpx.AsyncClient(timeout=300) as c:
        r = await c.post(f"{C.OLLAMA_URL}/api/chat", json={"model": model, "stream": False, "think": False, "format": "json", "keep_alive": "5m",
                                                           "options": {"temperature": 0.2, "num_ctx": await routing.reuse_ctx(model, num_ctx)},
                                                           "messages": [msg]})
    if r.status_code != 200:
        raise RuntimeError(f"{model}: HTTP {r.status_code} {r.text[:200]}")
    content = (r.json().get("message") or {}).get("content") or "{}"
    try:
        answer = json.loads(content)
    except ValueError:
        answer = {"raw": content[:2000]}
    return {"model": model, "agent": "auto", "answer": answer, "tokens": pkg["tokens"], "pictures": len(imgs), "note": ""}


SPEC_TASK = ("Write the asset specification for this project from its fields and its reference picture (if attached). Keys: summary "
             "(one sentence), shape (main forms), key_features (array), materials (array), estimated_height_m (number or null), "
             "parts (array of named parts a user may want separate), risks (array: what may make generation hard), "
             "notes_for_generation (array). Describe only what the fields and picture show.")


async def make_spec(pid: str, force: bool = False, agent_id: str | None = None) -> dict:
    """The spec details are written once by Qwen and stored; later stages read them from the database instead of asking again."""
    sp = store.spec(pid)
    if not sp:
        raise KeyError("asset project not found")
    if sp.get("spec") and not force:
        return {"spec": sp, "reused": True}
    stage = "reference" if not store.current(pid, "reference") else "hd_mesh"
    res = await ask(pid, stage, SPEC_TASK, **({"agent_id": agent_id} if agent_id else {}))
    store.set_spec_details(pid, res["answer"], res["model"])
    memory.event(pid, "decision", f"asset spec written by {res['model']}" + (f" ({res['note']})" if res.get("note") else ""),
                 {"tokens": res["tokens"], "agent": res.get("agent"), "pictures": res.get("pictures")})
    return {"spec": store.spec(pid), "reused": False, "model": res["model"], "agent": res.get("agent"), "note": res.get("note") or "",
            "tokens": res["tokens"]}


def deterministic_summary(rid: str) -> str:
    r = store.run(rid)
    parts = []
    for vid in r.get("outputs") or []:
        v = store.version(vid)
        vals = [x for x in store.validations(vid) if x["kind"] == "deterministic"]
        checks = vals[-1]["checks"] if vals else []
        failed = [c["name"] for c in checks if c.get("gate", True) and not c["passed"]]
        noted = [f"{c['name']} {json.dumps(c['value'])}" for c in checks if not c.get("gate", True) and not c["passed"]]
        parts.append(f"{v['kind']} v{v['number']} by {v['provider']} ({v['model'] or 'model not reported'}): "
                     + ("every gate check passed" if vals and vals[-1]["passed"] else f"failed {', '.join(failed) or 'not measured'}")
                     + (f"; reported, not blocking: {'; '.join(noted)}" if noted else "")
                     + (f". {v['summary']}" if v["summary"] and "[measured:" not in v["summary"] else ""))
    return " ".join(parts)


async def summarise_run(rid: str):
    """Short stage summary for later stages: Qwen's when it is available, otherwise the measured facts only. Stored on the version."""
    r = store.run(rid)
    base = deterministic_summary(rid)
    text, model = base, "deterministic"
    try:
        res = await ask(r["project_id"], r["stage"], f"This stage has just produced: {base}\nSummarise in at most three sentences what "
                        "it produced and what its measured checks show, for the next stage. Name every reported finding with its "
                        "number. Do not call the result certified, clean or watertight. Key: summary.")
        s = str((res["answer"] or {}).get("summary") or "").strip()
        if s:
            text, model = f"{s} [measured: {base}]", res["model"]
    except Exception as e:  # noqa  the measured summary stays
        model = f"deterministic (Demon unavailable: {type(e).__name__})"
    for vid in r.get("outputs") or []:
        store.set_version(vid, summary=text[:3000])
    memory.event(r["project_id"], "summary", f"{STAGES[r['stage']].title}: summary written ({model})", {"run": rid})
