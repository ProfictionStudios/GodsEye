"""HTTP routes of the AI core: /api/core/*. Mounted by main.py next to the existing routes (nothing existing changes)."""
from __future__ import annotations

import asyncio
import json
import time

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from .. import config as C
from . import agents as A, hardware, llmbench, memory, orchestrator as O, providers as P, registry, roles, store, tools as T

router = APIRouter(prefix="/api/core")
SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


def startup():
    """Called from main.py's lifespan: tables, then interrupted tasks resume (once each)."""
    store.init()
    memory._c()
    resumed = O.recover_after_restart()
    if resumed:
        print(f"[core] resuming {len(resumed)} task(s) interrupted by the restart: {resumed}", flush=True)


# ------------------------------------------------------------------ health
@router.get("/health")
async def health():
    from .. import services
    out = {"time": time.time(), "providers": {}, "ok": True}
    for pid, p in P.all_providers().items():
        out["providers"][pid] = {**p.public(), **(await p.health())}
    try:
        out["services"] = await services.all_status()
    except Exception as e:  # noqa
        out["services"] = {"error": str(e)}
    out["database"] = {"ok": True, "tasks": len(store.list_tasks(1000))}
    out["tasks"] = {"running": [t for t in O.TASKS], "pending_approvals": len(store.pending_approvals())}
    out["ok"] = bool(out["providers"].get("ollama", {}).get("ok"))
    return out


# ------------------------------------------------------------------ providers
@router.get("/providers")
async def providers_list():
    ps = []
    for pid, p in P.all_providers().items():
        ps.append({**p.public(), "health": await p.health()})
    return {"providers": ps, "detected": await P.detect_local(), "local_only": __import__("app.aimanager.providers", fromlist=["x"]).settings()["local_only"]}


class Endpoint(BaseModel):
    name: str
    url: str
    kind: str = "openai"      # openai (llama.cpp, LM Studio, vLLM, ...) | ollama (another machine's Ollama)


@router.post("/providers")
def providers_add(b: Endpoint):
    import re
    if not re.match(r"^https?://", b.url):
        raise HTTPException(400, "the URL must start with http:// or https://")
    pid = re.sub(r"[^a-z0-9]+", "_", b.name.lower()).strip("_")[:24] or "provider"
    cs = P.core_settings()
    key = "ollama_hosts" if b.kind == "ollama" else "endpoints"
    if pid in P.all_providers() and pid not in [e["id"] for e in cs.get(key) or []]:
        pid = f"{pid}_2"
    lst = [e for e in cs.get(key) or [] if e["id"] != pid] + [{"id": pid, "name": b.name.strip(), "url": b.url.rstrip("/")}]
    P.save_core({key: lst})
    registry.invalidate()
    return {"id": pid}


@router.delete("/providers/{pid}")
def providers_remove(pid: str):
    cs = P.core_settings()
    changed = False
    for key in ("ollama_hosts", "endpoints"):
        lst = cs.get(key) or []
        if any(e["id"] == pid for e in lst):
            P.save_core({key: [e for e in lst if e["id"] != pid]})
            changed = True
    if not changed:
        raise HTTPException(404, "only providers added here can be removed here (AI Agent Manager ones are removed there)")
    registry.invalidate()
    return {"ok": True}


# ------------------------------------------------------------------ models, roles, hardware
@router.get("/models")
async def models(refresh: bool = False):
    reg = await registry.refresh(0 if refresh else 15)
    return {**reg, "server": await hardware.ollama_server()}


class ModelPatch(BaseModel):
    key: str
    enabled: bool | None = None
    caps_add: list[str] | None = None
    caps_remove: list[str] | None = None
    note: str | None = None


@router.patch("/models")
def models_patch(b: ModelPatch):
    return registry.set_model(b.key, b.enabled, b.caps_add, b.caps_remove, b.note)


class LoadReq(BaseModel):
    key: str
    ctx: int | None = None


@router.post("/models/load")
async def models_load(b: LoadReq):
    from .. import jobs
    pid, mid = P.split_key(b.key)
    p = P.get(pid)
    if p.kind != "ollama":
        raise HTTPException(400, "only Ollama models are loaded on demand here")
    if pid == "ollama" and jobs._current.get("job"):
        raise HTTPException(409, f"a {jobs._current['job']['kind']} job is using the GPU; load the model when it finishes")
    m = await registry.get(b.key)
    if not m:
        raise HTTPException(404, "model not found")
    prep = await hardware.prepare(pid, m, int(b.ctx or 8192))
    r = await p.load(mid, prep["ctx"])
    if not r["ok"] and r.get("oom"):
        new, note = await hardware.recover_oom(pid, m, prep["ctx"])
        r = {**(await p.load(mid, new)), "note": note}
    registry.invalidate()
    return {**r, "prepare": prep, "diagnose": await hardware.diagnose(pid, mid)}


@router.post("/models/unload")
async def models_unload(b: LoadReq):
    pid, mid = P.split_key(b.key)
    r = await P.get(pid).unload(mid)
    registry.invalidate()
    return r


@router.get("/roles")
async def roles_table():
    return {"roles": await roles.table()}


class RolePin(BaseModel):
    role: str
    key: str | None = None


@router.put("/roles")
async def roles_set(b: RolePin):
    if b.role not in roles.ROLES:
        raise HTTPException(404, "unknown role")
    roles.set_pin(b.role, b.key)
    try:
        return await roles.pick(b.role)
    except roles.RoleError as e:
        return {"error": str(e)}


@router.get("/hardware")
async def hw():
    return {**await hardware.snapshot(), "ollama_server": await hardware.ollama_server()}


# ------------------------------------------------------------------ benchmarks
@router.get("/benchmarks")
def bench_list():
    runs = []
    if registry.BENCH_DIR.is_dir():
        for d in sorted((x for x in registry.BENCH_DIR.iterdir() if x.is_dir()), reverse=True)[:30]:
            try:
                r = json.loads((d / "result.json").read_text(encoding="utf-8"))
                runs.append({"id": d.name, "started": r.get("started"), "finished": r.get("finished"),
                             "models": {k: v.get("scores") or {"error": v.get("error")} for k, v in (r.get("models") or {}).items()}})
            except (OSError, ValueError):
                pass
    return {"latest": registry.benchmarks(), "runs": runs}


@router.get("/benchmarks/{rid}")
def bench_get(rid: str):
    f = registry.BENCH_DIR / rid / "result.json"
    if not f.is_file() or ".." in rid:
        raise HTTPException(404, "no such run")
    return json.loads(f.read_text(encoding="utf-8"))


class BenchReq(BaseModel):
    models: list[str] = []


@router.post("/benchmarks")
async def bench_start(b: BenchReq):
    from .. import jobs
    j = llmbench.start(b.models)
    await jobs.enqueue(j)
    return {"job_id": j["id"]}


# ------------------------------------------------------------------ agents and tools
@router.get("/agents")
def agents_list():
    return {"agents": [a.public() for a in A.AGENTS.values()], "roles": roles.ROLES}


@router.get("/tools")
def tools_list():
    from .. import mcptools
    try:
        servers = [{"id": s["id"], "name": s.get("name"), "transport": s.get("transport"), "source": s.get("source")} for s in mcptools.discover()]
    except Exception:  # noqa
        servers = []
    return {"tools": [t.public() for t in T.REGISTRY.values()], "mcp_servers": servers, "permissions": T.PERMISSIONS}


# ------------------------------------------------------------------ tasks
class TaskIn(BaseModel):
    request: str
    options: dict = {}
    title: str | None = None


@router.post("/tasks")
async def task_create(b: TaskIn):
    if not b.request.strip():
        raise HTTPException(400, "empty request")
    o = dict(b.options or {})
    if o.get("root"):
        from .. import workspace
        try:
            o["root"] = str(workspace.check_root(o["root"]))
        except Exception as e:  # noqa
            raise HTTPException(400, f"project folder: {e}")
    t = O.submit(b.request.strip(), o, b.title)
    return t


@router.get("/tasks")
def task_list(limit: int = 60, conversation_id: str | None = None):
    rows = store.list_tasks(limit, conversation_id=conversation_id)
    return {"tasks": [{k: t[k] for k in ("id", "title", "status", "phase", "created", "updated", "finished", "root", "conversation_id")}
                      | {"verification": (t.get("result") or {}).get("verification"), "running": t["id"] in O.TASKS} for t in rows]}


@router.get("/tasks/{tid}")
def task_get(tid: str):
    t = store.get_task(tid)
    if not t:
        raise HTTPException(404, "no such task")
    st = store.steps(tid)
    for s in st:
        if s.get("checkpoint"):
            s["checkpoint"] = {"messages": len(s["checkpoint"].get("messages") or []), "final": s["checkpoint"].get("final")}
    return {**t, "steps": st, "approvals": store.pending_approvals(tid), "tool_calls": store.tool_calls(tid), "running": tid in O.TASKS}


@router.get("/tasks/{tid}/events")
async def task_events(tid: str, after: int = 0):
    if not store.get_task(tid):
        raise HTTPException(404, "no such task")

    async def gen():
        async for ev in O.subscribe(tid, after):
            yield f"data: {json.dumps(ev, default=str)}\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream", headers=SSE_HEADERS)


@router.post("/tasks/{tid}/{action}")
async def task_action(tid: str, action: str):   # async: resume starts the task on the event loop
    fn = {"pause": O.pause, "resume": O.resume, "retry": O.resume, "cancel": O.cancel}.get(action)
    if not fn:
        raise HTTPException(404, "unknown action")
    if not fn(tid):
        raise HTTPException(409, f"cannot {action} this task in its current state")
    return {"ok": True, "task": store.get_task(tid)["status"]}


@router.post("/tasks/{tid}/steps/{idx}/undo")
def task_undo(tid: str, idx: int):
    from .. import codeagent, workspace
    t = store.get_task(tid)
    s = next((x for x in store.steps(tid) if x["idx"] == idx), None) if t else None
    ev = (s or {}).get("evidence") or {}
    stamps = ev.get("undo_all") or ([ev["undo"]] if ev.get("undo") else [])
    if not stamps or not t.get("root"):
        raise HTTPException(404, "this step changed no files")
    root = workspace.check_root(t["root"])
    results = [codeagent.restore(root, st) for st in reversed(stamps)]   # newest attempt first, back to the original files
    store.add_event(tid, "undo", {"idx": idx, "restored": results}, s["id"])
    return {"restored": results}


@router.delete("/tasks/{tid}")
def task_delete(tid: str):
    if tid in O.TASKS:
        raise HTTPException(409, "the task is running; cancel it first")
    store.delete_task(tid)
    return {"ok": True}


class Decision(BaseModel):
    decision: str


@router.post("/approvals/{aid}")
def approval(aid: str, b: Decision):
    if not O.decide(aid, b.decision):
        raise HTTPException(409, "this approval is no longer pending")
    return {"ok": True}


@router.get("/approvals")
def approvals_pending():
    return {"approvals": store.pending_approvals()}


# ------------------------------------------------------------------ dependencies (Settings > Dependencies)
@router.get("/deps")
async def deps_list():
    from .. import deps
    return await asyncio.to_thread(deps.catalog)


@router.get("/install-info")
def install_info():
    """Where this God's Eye is installed (used by GodsEye-Setup.exe and GodsEye.exe to find an existing installation)."""
    import subprocess
    import sys
    from .. import config as C
    try:
        ver = subprocess.run(["git", "-C", str(C.ROOT), "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=10,
                             creationflags=0x08000000).stdout.strip() or None
    except Exception:  # noqa
        ver = None
    return {"root": str(C.ROOT), "data_root": str(C.DATA_ROOT), "python": sys.executable, "version": ver,
            "frontend_built": (C.ROOT / "frontend" / "dist" / "index.html").is_file()}


class DepReq(BaseModel):
    id: str
    confirm: bool = False


@router.post("/deps/install")
async def deps_install(b: DepReq):
    from .. import deps
    try:
        return deps.start(b.id, b.confirm)
    except (PermissionError, KeyError) as e:
        raise HTTPException(400, str(e))


@router.post("/deps/cancel")
def deps_cancel(b: DepReq):
    from .. import deps
    return {"ok": deps.cancel(b.id)}


@router.post("/deps/run-installer")
def deps_run_installer(b: DepReq):
    """Starts an installer God's Eye downloaded from the vendor (ComfyUI Desktop); the installer asks the user itself."""
    import os
    from .. import deps
    j = deps.JOBS.get(b.id) or {}
    p = j.get("installer")
    if not p or not os.path.isfile(p) or not b.confirm:
        raise HTTPException(400, "download it first")
    os.startfile(p)
    return {"ok": True, "path": p}


# ------------------------------------------------------------------ skills (Agent Skills format, e.g. from skills.sh)
@router.get("/skills")
def skills_list():
    from . import skills
    return {"skills": skills.all_skills(), "folder": str(skills.ROOT)}


@router.get("/skills/{sid}")
def skills_view(sid: str):
    from . import skills
    f = (skills.ROOT / sid / "SKILL.md").resolve()
    if skills.ROOT.resolve() not in f.parents or not f.is_file():
        raise HTTPException(404, "no such skill")
    return {"id": sid, "text": f.read_text(encoding="utf-8", errors="replace")[:200_000]}


class SkillOn(BaseModel):
    on: bool


@router.post("/skills/{sid}/enable")
def skills_enable(sid: str, b: SkillOn):
    from . import skills
    if not any(s["id"] == sid for s in skills.all_skills()):
        raise HTTPException(404, "no such skill")
    skills.set_enabled(sid, b.on)
    return {"ok": True}


class SkillSrc(BaseModel):
    repo: str
    name: str
    confirm: bool = False


@router.post("/skills/plan")
async def skills_plan(b: SkillSrc):
    from . import skills
    try:
        return await skills.plan(b.repo, b.name)
    except (ValueError, FileNotFoundError, RuntimeError) as e:
        raise HTTPException(400, str(e))


@router.post("/skills/install")
async def skills_install(b: SkillSrc):
    from . import skills
    try:
        return await skills.install(b.repo, b.name, b.confirm)
    except (ValueError, FileNotFoundError, RuntimeError, PermissionError) as e:
        raise HTTPException(400, str(e))


# ------------------------------------------------------------------ remote access (off by default; managed only from this PC)
@router.get("/remote")
def remote_status():
    from . import remote
    return {"enabled": remote.enabled(), "note": "Other machines also need the backend listening on the network (start-godseye.ps1 -Remote) "
                                                "and a Windows Firewall rule for port 8700; God's Eye does not change either."}


class RemoteSet(BaseModel):
    enabled: bool


@router.post("/remote")
def remote_set(b: RemoteSet):
    from . import remote
    if b.enabled:
        tok = remote.enable()
        return {"enabled": True, "token": tok, "note": "Copy this token now: it is stored encrypted and not shown again. Turning remote access "
                                                       "off and on creates a new one."}
    remote.disable()
    return {"enabled": False}


@router.get("/remote/login")
def remote_login_page():
    from fastapi.responses import HTMLResponse
    return HTMLResponse("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>God's Eye sign-in</title>"
                        "<body style='font-family:system-ui;background:#111;color:#eee;display:grid;place-items:center;height:100vh;margin:0'>"
                        "<form method=post action='/api/core/remote/login' style='display:grid;gap:8px;width:min(360px,90vw)'><b>God's Eye</b>"
                        "<input name=token type=password placeholder='Access token' required style='padding:8px'><button style='padding:8px'>Sign in</button></form>")


@router.post("/remote/login")
async def remote_login(request: __import__("fastapi").Request):
    from fastapi.responses import JSONResponse, RedirectResponse
    from . import remote
    tok = None
    ct = request.headers.get("content-type", "")
    if "json" in ct:
        tok = (await request.json()).get("token")
    else:
        body = (await request.body()).decode("utf-8", "replace")
        from urllib.parse import parse_qs
        tok = (parse_qs(body).get("token") or [None])[0]
    if not remote.token_ok(tok):
        await asyncio.sleep(1.0)   # slows guessing; the token is 256 random bits anyway
        return JSONResponse({"detail": "wrong token or remote access is off"}, status_code=401)
    r = RedirectResponse("/", status_code=303)
    r.set_cookie(remote.COOKIE, tok, httponly=True, samesite="strict", max_age=30 * 86400)
    return r


# ------------------------------------------------------------------ conversations: branching and export (chat history is never deleted by these)
class BranchIn(BaseModel):
    message_id: str


@router.post("/conversations/{cid}/branch")
def conversation_branch(cid: str, b: BranchIn):
    """A new conversation with every message up to and including message_id (attachments and metadata kept)."""
    from .. import db
    conv = db.get_conversation(cid)
    if not conv:
        raise HTTPException(404, "no such conversation")
    msgs = db.list_messages(cid)
    idx = next((i for i, m in enumerate(msgs) if m["id"] == b.message_id), None)
    if idx is None:
        raise HTTPException(404, "no such message in this conversation")
    new = db.create_conversation(title=("Branch: " + (conv.get("title") or "chat"))[:60], model=conv.get("model") or "", folder_id=conv.get("folder_id"))
    for m in msgs[:idx + 1]:
        db.add_message(new["id"], m["role"], m["content"], {**(m.get("meta") or {}), "branched_from": {"conversation": cid, "message": m["id"]}})
    return {"id": new["id"], "messages": idx + 1}


@router.get("/conversations/{cid}/export.md")
def conversation_export(cid: str):
    from fastapi.responses import Response
    from .. import db
    conv = db.get_conversation(cid)
    if not conv:
        raise HTTPException(404, "no such conversation")
    lines = [f"# {conv.get('title') or 'Chat'}", ""]
    for m in db.list_messages(cid):
        meta = m.get("meta") or {}
        who = "You" if m["role"] == "user" else f"Assistant ({meta.get('model') or ', '.join(a.get('name', '') for a in meta.get('agents') or []) or 'Demon'})"
        lines += [f"## {who} · {time.strftime('%Y-%m-%d %H:%M', time.localtime(m['created']))}", "", m["content"] or (f"_{meta.get('error')}_" if meta.get("error") else ""), ""]
    name = "".join(c if c.isalnum() or c in "-_ " else "_" for c in (conv.get("title") or "chat"))[:50].strip() or "chat"
    return Response("\n".join(lines), media_type="text/markdown; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{name}.md"'})


# ------------------------------------------------------------------ memory and retrieval
@router.get("/memory")
def memory_get(root: str | None = None):
    from .. import db
    return {"notes": memory.notes(root), "user": db.list_memories(None, "global"), "index": memory.index_status(root)}


class NoteIn(BaseModel):
    text: str
    scope: str = "project"
    root: str | None = None
    kind: str = "note"


@router.post("/memory/notes")
def memory_add(b: NoteIn):
    try:
        return memory.save_note(b.text, b.scope, b.root, "user", None, b.kind)
    except ValueError as e:
        raise HTTPException(400, str(e))


class NoteEdit(BaseModel):
    text: str


@router.patch("/memory/notes/{nid}")
def memory_edit(nid: str, b: NoteEdit):
    if not memory.update_note(nid, b.text):
        raise HTTPException(404, "no such note")
    return {"ok": True}


@router.delete("/memory/notes/{nid}")
def memory_del(nid: str):
    if not memory.delete_note(nid):
        raise HTTPException(404, "no such note")
    return {"ok": True}


@router.get("/memory/search")
async def memory_search(q: str, root: str | None = None, k: int = 8):
    return {"hits": await memory.search(q, k, root)}


class IndexReq(BaseModel):
    root: str


@router.post("/index")
async def index_build(b: IndexReq):
    from .. import workspace
    try:
        root = workspace.check_root(b.root)
    except Exception as e:  # noqa
        raise HTTPException(400, str(e))
    r = await asyncio.to_thread(memory.index_project, str(root))
    r["embeddings"] = await memory.embed_pending(str(root))
    return r


@router.get("/index")
def index_get(root: str | None = None):
    return {"index": memory.index_status(root)}
