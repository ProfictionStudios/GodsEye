"""Tool registry for the agents: discoverable schemas, argument validation, permissions, approvals, execution log and retries.

Permission levels (who decides):
  read         runs (files, search, git status/diff/log, registry, machine state, memory/RAG search, model and 3D reports)
  write        file changes: the task needs edit permission (asked once; 'always' remembers it for the project); originals backed up
  execute      commands: each one is approved unless an 'always' rule covers it; dangerous commands are asked every time
  network      web search / fetch: only when web access is on for the task (Settings: internet, or the task's web switch)
  gpu          3D / image generation jobs: approved
  external     MCP server tools: approved per tool ('always' per server tool)
  destructive  git commit and similar: approved every time
Every call is logged (core_tool_calls) and streamed as a 'tool' event. Tool results are never invented: a failed call says it failed.
The file/terminal/git tools reuse the Code tab's implementations (codeagent.py): read-before-edit, backups + undo manifest, syntax check.
"""
from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from .. import config as C
from . import store

PERMISSIONS = ("read", "write", "execute", "network", "gpu", "external", "destructive")
TRANSIENT = (asyncio.TimeoutError, ConnectionError, TimeoutError)


@dataclass
class Tool:
    name: str
    description: str
    params: dict
    permission: str
    handler: Callable[..., Awaitable[dict]]
    category: str = "general"
    needs_root: bool = False
    retries: int = 0

    def schema(self) -> dict:
        return {"type": "function", "function": {"name": self.name, "description": self.description, "parameters": self.params}}

    def public(self) -> dict:
        return {"name": self.name, "description": self.description, "parameters": self.params, "permission": self.permission,
                "category": self.category, "needs_project": self.needs_root}


@dataclass
class ToolContext:
    task_id: str
    step_id: str | None
    agent: str
    root: Path | None
    policy: dict                       # {"edit": bool, "web": bool, "cmds": bool}
    approve: Callable[..., Awaitable[str]]   # (kind, detail, args, always_key, danger) -> once | always | deny
    emit: Callable[..., Awaitable[None]]     # (type, data)
    allow: dict = field(default_factory=lambda: {"commands": [], "mcp": [], "gpu": []})
    state: dict = field(default_factory=lambda: {"read": set(), "created": set(), "modified": set(), "dirty": False})
    stamp: str = field(default_factory=lambda: time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}")
    changed: list = field(default_factory=list)
    diffs: list = field(default_factory=list)
    delegate: Callable[..., Awaitable[dict]] | None = None
    mcp_map: dict = field(default_factory=dict)


REGISTRY: dict[str, Tool] = {}


def register(t: Tool):
    assert t.permission in PERMISSIONS, t.permission
    REGISTRY[t.name] = t


def ok(text: str, summary: str, **data) -> dict:
    return {"ok": True, "text": text, "summary": summary, **data}


def fail(text: str, summary: str | None = None, **data) -> dict:
    return {"ok": False, "text": text, "summary": summary or text[:120], **data}


# ------------------------------------------------------------------ argument validation (JSON-schema subset, no extra package)
_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict}


def validate(schema: dict, args: Any) -> tuple[dict, list[str]]:
    """Check and gently coerce model-produced arguments ('5' -> 5 for integers, 'true' -> True). Returns (args, errors)."""
    if not isinstance(args, dict):
        return {}, ["arguments must be a JSON object"]
    props = schema.get("properties") or {}
    out, errs = dict(args), []
    out.pop("_raw", None) if "_raw" in out and len(out) > 1 else None
    if "_raw" in args and len(args) == 1:
        return {}, [f"arguments were not valid JSON: {str(args['_raw'])[:120]}"]
    for r in schema.get("required") or []:
        if r not in out or out[r] is None or out[r] == "":
            errs.append(f"missing required argument '{r}'")
    for k, v in list(out.items()):
        p = props.get(k)
        if p is None:
            continue
        t = p.get("type")
        if t and v is not None and not (isinstance(v, _TYPES.get(t, object)) and not (t in ("integer", "number") and isinstance(v, bool))):
            try:
                if t == "integer" and isinstance(v, (str, float)) and float(v) == int(float(v)):
                    out[k] = int(float(v))
                elif t == "number" and isinstance(v, str):
                    out[k] = float(v)
                elif t == "boolean" and isinstance(v, str) and v.lower() in ("true", "false"):
                    out[k] = v.lower() == "true"
                elif t == "string" and isinstance(v, (int, float)):
                    out[k] = str(v)
                elif t == "array" and isinstance(v, str):
                    out[k] = json.loads(v)
                    if not isinstance(out[k], list):
                        raise ValueError
                else:
                    raise ValueError
            except (ValueError, TypeError):
                errs.append(f"argument '{k}' must be {t}, got {type(v).__name__}")
        if p.get("enum") and out.get(k) not in p["enum"]:
            errs.append(f"argument '{k}' must be one of {p['enum']}")
    return out, errs


# ------------------------------------------------------------------ execution
def available(names: list[str] | None, root: Path | None, policy: dict) -> list[Tool]:
    ts = [REGISTRY[n] for n in (names if names is not None else list(REGISTRY)) if n in REGISTRY]
    ts = [t for t in ts if root is not None or not t.needs_root]
    if not policy.get("web"):
        ts = [t for t in ts if t.permission != "network"]
    if not policy.get("cmds", True):
        ts = [t for t in ts if t.permission != "execute" or t.name == "verify"]
    return ts


async def _gate(ctx: ToolContext, t: Tool, args: dict) -> tuple[str, str | None]:
    """Returns (decision, refusal text). decision: auto | once | always | deny | off."""
    from .. import codeagent
    p = t.permission
    if p == "read":
        return "auto", None
    if p == "network":
        return ("auto", None) if ctx.policy.get("web") else ("off", "Web access is off for this task.")
    if p == "write":
        if ctx.policy.get("edit"):
            return "auto", None
        target = str(args.get("path") or args.get("scene") or "files")
        d = await ctx.approve("edit", f"Let the {ctx.agent} agent change {target} (and other files in {ctx.root.name if ctx.root else 'the project'})? "
                                      "Originals are backed up first and can be restored.", args, "edit", False)
        if d == "deny":
            return d, "The user declined editing. Do not edit; describe the change you would make instead."
        ctx.policy["edit"] = True
        if d == "always" and ctx.root:
            await asyncio.to_thread(codeagent._persist, ctx.root, "edit", True)
        return d, None
    if p == "execute":
        cmd = str(args.get("command") or "").strip()
        if t.name == "verify":
            from .. import repomap
            cmd = cmd or (repomap.verify_command(await asyncio.to_thread(repomap.scan, ctx.root)) or "")
            if not cmd or cmd == "unity-compile":
                return "auto", None   # nothing to run, or the in-process Unity compile check (no shell command)
        danger = bool(codeagent.DANGER.search(cmd))
        pre = next((x for x in ctx.allow.get("commands", []) if cmd == x or cmd.startswith(x + " ")), None)
        if pre and not danger:
            return "auto", None
        d = await ctx.approve("command", cmd, args, None if danger else codeagent.cmd_prefix(cmd), danger)
        if d == "deny":
            return d, f"The user did not allow running: {cmd}"
        if d == "always" and not danger:
            pfx = codeagent.cmd_prefix(cmd)
            ctx.allow.setdefault("commands", []).append(pfx)
            if ctx.root:
                await asyncio.to_thread(codeagent._persist, ctx.root, "commands", pfx)
        return d, None
    key = f"{p}/{t.name}" if p != "external" else "mcp/" + "/".join(ctx.mcp_map.get(t.name, ("?", t.name)))
    if p in ("gpu", "external") and key in ctx.allow.get("mcp", []):
        return "auto", None
    detail = {"gpu": f"Start GPU work: {t.description.split('.')[0]}", "external": f"Use the MCP tool {key[4:]}",
              "destructive": f"{t.name}: {json.dumps(args)[:300]}"}[p]
    d = await ctx.approve(p, detail, args, key if p != "destructive" else None, p == "destructive")
    if d == "deny":
        return d, f"The user did not allow {t.name}."
    if d == "always" and p != "destructive":
        ctx.allow.setdefault("mcp", []).append(key)
    return d, None


async def execute(ctx: ToolContext, name: str, raw_args: Any) -> dict:
    t0 = time.time()
    t = REGISTRY.get(name)
    if t is None:
        res = fail(f"Unknown tool '{name}'. Available tools: {', '.join(sorted(REGISTRY))[:1500]}", f"unknown tool {name}")
        store.log_tool(ctx.task_id, ctx.step_id, ctx.agent, name, raw_args if isinstance(raw_args, dict) else {}, "-", "refused", False, res["summary"], 0, res["text"])
        return res
    if t.needs_root and ctx.root is None:
        return fail("This tool needs a project folder, and this task has none.", f"{name}: no project folder")
    args, errs = validate(t.params, raw_args)
    if errs:
        res = fail("Invalid arguments: " + "; ".join(errs) + f". Schema: {json.dumps(t.params)[:800]}", f"{name}: invalid arguments")
        store.log_tool(ctx.task_id, ctx.step_id, ctx.agent, name, args, t.permission, "invalid", False, res["summary"], time.time() - t0, res["text"])
        await ctx.emit("tool", {"name": name, "args": args, "ok": False, "summary": res["summary"], "agent": ctx.agent})
        return res
    decision, refusal = await _gate(ctx, t, args)
    if refusal:
        res = fail(refusal, f"{name}: {decision}")
        store.log_tool(ctx.task_id, ctx.step_id, ctx.agent, name, args, t.permission, decision, False, res["summary"], time.time() - t0, refusal)
        await ctx.emit("tool", {"name": name, "args": args, "ok": False, "summary": res["summary"], "agent": ctx.agent, "decision": decision})
        return res
    await ctx.emit("tool_start", {"name": name, "args": _short(args), "agent": ctx.agent, "permission": t.permission})
    attempts, res = 0, None
    while True:
        attempts += 1
        try:
            res = await t.handler(ctx, args)
            break
        except TRANSIENT as e:
            if attempts > max(0, t.retries):
                res = fail(f"Tool error after {attempts} attempts: {type(e).__name__}: {e}", f"{name}: {type(e).__name__}")
                break
            await asyncio.sleep(1.5 * attempts)
        except PermissionError as e:
            res = fail(f"Not allowed: {e}", f"{name}: blocked")
            break
        except Exception as e:  # noqa: the error goes back to the model so it can say so honestly
            res = fail(f"Tool error: {type(e).__name__}: {e}", f"{name}: {type(e).__name__}: {e}"[:120])
            break
    sec = time.time() - t0
    store.log_tool(ctx.task_id, ctx.step_id, ctx.agent, name, args, t.permission, decision, res["ok"], res.get("summary", ""), sec, res.get("text", ""), attempts)
    ev = {"name": name, "args": _short(args), "ok": res["ok"], "summary": res.get("summary"), "agent": ctx.agent, "seconds": round(sec, 2),
          "decision": decision}
    for k in ("diff", "sources", "output"):
        if res.get(k):
            ev[k] = res[k] if k != "output" else str(res[k])[-4000:]
    await ctx.emit("tool", ev)
    return res


def _short(args: dict) -> dict:
    out = {}
    for k, v in (args or {}).items():
        s = v if isinstance(v, (int, float, bool)) or v is None else str(v)
        out[k] = s[:300] + "…" if isinstance(s, str) and len(s) > 300 else s
    return out


# ------------------------------------------------------------------ built-in tools
def _p(props: dict, req: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, "required": req or []}


def _code(name: str):
    async def h(ctx: ToolContext, args: dict) -> dict:
        from .. import codeagent
        res = await asyncio.to_thread(codeagent._tool, ctx.root, name, args, True, ctx.stamp, ctx.state)
        text, summary = res[0], res[1]
        diff = res[2] if len(res) > 2 else None
        good = not summary.startswith(("blocked", "error", "edit failed", "edit refused", "write refused", "search failed", "skipped binary"))
        if name in ("edit_file", "write_file", "append_to_file") and summary.startswith(("edited", "created")):
            rel = summary.split(" ", 1)[1].split(" (")[0]
            if rel not in ctx.changed:
                ctx.changed.append(rel)
            if diff:
                ctx.diffs.append(diff)
            ctx.state["dirty"] = True
            await asyncio.to_thread(codeagent.write_manifest, ctx.root, ctx.stamp, ctx.state)
        return {"ok": good, "text": text, "summary": summary, "diff": diff}
    return h


async def _run_command(ctx, args):
    from .. import codeagent
    await ctx.emit("tool_live", {"name": "run_command", "summary": f"running `{args['command'][:90]}`…"})
    out, summ = await asyncio.to_thread(codeagent.run_cmd, ctx.root, args["command"], args.get("timeout_sec") or 120)
    import re
    m = re.match(r"exit code (-?\d+)", out)
    return {"ok": bool(m and m.group(1) == "0"), "text": out, "summary": summ, "output": out}


async def _start_process(ctx, args):
    from .. import codeagent
    out, summ = await asyncio.to_thread(codeagent.start_proc, ctx.root, args["command"], args.get("name") or "")
    return ok(out, summ)


async def _process_output(ctx, args):
    from .. import codeagent
    r = codeagent.PROCS.get(f"{str(ctx.root).lower()}|{args.get('name', '')}")
    return ok(("\n".join(r["buf"][-60:]) or "(no output yet)") if r else "No such process.", f"read output of {args.get('name', '')}")


async def _stop_process(ctx, args):
    from .. import codeagent
    out, summ = await asyncio.to_thread(codeagent.stop_proc, ctx.root, args.get("name") or "")
    return ok(out, summ)


async def _check_url(ctx, args):
    from .. import codeagent
    out, summ = await asyncio.to_thread(codeagent.check_url, args["url"])
    return ok(out, summ)


def _git(name):
    async def h(ctx, args):
        from .. import codeagent
        out, summ = await asyncio.to_thread(codeagent._git_read, ctx.root, name, args)
        return ok(out, summ)
    return h


async def _git_commit(ctx, args):
    from .. import codeagent
    files = sorted(set(ctx.changed))
    if not files:
        return fail("Nothing to commit: this task changed no files.", "git_commit: nothing to commit")
    c1, o1 = await asyncio.to_thread(codeagent._git, ctx.root, "add", "--", *files)
    c2, o2 = await asyncio.to_thread(codeagent._git, ctx.root, "commit", "-m", args["message"], "--", *files) if c1 == 0 else (c1, o1)
    return {"ok": c2 == 0, "text": (o2 or o1)[-3000:], "summary": f"committed {len(files)} files" if c2 == 0 else "commit failed"}


async def _verify(ctx, args):
    from .. import codeagent, repomap
    rm = await asyncio.to_thread(repomap.scan, ctx.root)
    vcmd = repomap.verify_command(rm)
    cmd = (args.get("command") or "").strip() or vcmd
    listed = [c for k in ("build", "test", "lint") for c in rm["commands"][k]]
    if not cmd:
        return fail("This project has no build or test command (repository map); only per-file syntax checks ran.", "verify: nothing to run",
                    verified=None)
    if cmd != vcmd and cmd not in listed:
        return fail(f"Use a command from the repository map ({'; '.join(listed) or 'none'}), or run_command for anything else.", "verify: unknown command")
    await ctx.emit("tool_live", {"name": "verify", "summary": f"verifying with {cmd}…"})
    vr = await asyncio.to_thread(codeagent.run_verify, ctx.root, cmd, ctx.changed or sorted(ctx.state["read"]))
    if vr["ok"]:
        ctx.state["dirty"] = False
    return {"ok": bool(vr["ok"]), "text": vr["text"][-8000:], "summary": vr["summary"], "output": vr["text"][-4000:], "verified": vr["ok"], "command": cmd}


def _web(name):
    async def h(ctx, args):
        from .. import codeagent
        out, summ, sources = await codeagent._web_tool(name, args)
        return {"ok": not summ.startswith(("search failed", "fetch failed", "failed")), "text": out, "summary": summ, "sources": sources}
    return h


async def _project_graph(ctx, args):
    from .. import graphctx
    q = args["question"]
    out = await asyncio.to_thread(graphctx.query, ctx.root, q, max(300, min(4000, int(args.get("budget") or 1500))))
    return ok(out or "No project graph is available yet (it is built in the background when the project is opened).", f"asked the project graph: '{q[:50]}'")


async def _memory_search(ctx, args):
    from . import memory
    hits = await memory.search(args["query"], k=int(args.get("k") or 6), root=str(ctx.root) if ctx.root else None,
                               kinds=args.get("kinds"))
    if not hits:
        return ok("No matching memory.", f"memory: nothing for '{args['query'][:40]}'")
    return ok("\n".join(f"[{h['kind']}{' · ' + h['source'] if h.get('source') else ''}] {h['text'][:900]}" for h in hits),
              f"memory: {len(hits)} hits for '{args['query'][:40]}'", hits=hits)


async def _memory_save(ctx, args):
    from . import memory
    scope = args.get("scope") or "project"
    if scope == "user":
        d = await ctx.approve("memory", f"Save to your long-term memory: \"{args['text'][:300]}\"", args, None, False)
        if d == "deny":
            return fail("The user did not want this saved.", "memory not saved")
    r = memory.save_note(args["text"], scope=scope, root=str(ctx.root) if ctx.root else None, source=f"agent:{ctx.agent}", task_id=ctx.task_id,
                         kind=args.get("kind") or "note")
    return ok(f"Saved ({scope} memory).", f"saved to {scope} memory", note=r)


async def _list_models(ctx, args):
    from . import registry
    reg = await registry.refresh()
    def bench(m):
        b = m.get("bench") or {}
        sc = b.get("scores") or {}
        return (f"; measured benchmark ({time.strftime('%Y-%m-%d', time.localtime(b['finished']))}): " + ", ".join(f"{k} {v:g}" for k, v in sc.items() if v is not None)
                + (f", {b['speed']['tokens_per_s']} tokens/s" if (b.get("speed") or {}).get("tokens_per_s") else "")) if sc and b.get("finished") else "; not benchmarked"
    lines = [f"{m['key']}: {m.get('params') or '?'} {m.get('quant') or ''} {m.get('size_gb') or '?'} GB, caps {','.join(m['caps'])}, "
             f"max ctx {m.get('max_ctx')}, {'loaded' if m.get('loaded') else 'not loaded'}{'' if m.get('enabled', True) else ', DISABLED'}{bench(m)}"
             for m in reg["models"]]
    return ok("\n".join(lines) or "no models", f"{len(lines)} models")


async def _machine(ctx, args):
    from . import hardware
    s = await hardware.snapshot()
    return ok(json.dumps(s, default=str)[:4000], "machine state")


async def _list_3d(ctx, args):
    rows = []
    for d in sorted((p for p in C.MODELS3D.iterdir() if p.is_dir() and not p.name.startswith(".")), key=lambda p: -p.stat().st_mtime)[:60]:
        try:
            rep = json.loads((d / "report.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            rep = {}
        rows.append(f"{d.name}: {(rep.get('verify') or {}).get('triangles', '?')} triangles, parts {len((rep.get('retopo') or {}).get('parts') or [])}, "
                    f"dims {(rep.get('verify') or {}).get('dimensions_m')}")
    return ok("\n".join(rows) or "no 3D models", f"{len(rows)} 3D models")


async def _model3d_info(ctx, args):
    d = C.MODELS3D / args["name"]
    if not (d / "report.json").is_file():
        return fail(f"No 3D model named {args['name']}.", "no such 3D model")
    rep = json.loads((d / "report.json").read_text(encoding="utf-8"))
    keep = {k: rep.get(k) for k in ("verify", "final_check", "components", "warnings", "dimensions_m", "reference_materials", "scaled") if rep.get(k) is not None}
    rt = rep.get("retopo") or {}
    keep["retopo"] = {k: rt.get(k) for k in ("faces", "quads_share", "parts", "uv", "normal_map_turned_around", "faces_flipped_outward") if k in rt}
    return ok(json.dumps(keep, default=str)[:7000], f"read the report of {args['name']}")


async def _blender_inspect(ctx, args):
    from .. import blender
    name = args["name"]
    glb = C.MODELS3D / name / "model.glb"
    if not glb.is_file():
        return fail(f"No model.glb for {name}.", "no such model")
    v = await blender.verify(str(glb))
    return ok(json.dumps(v, default=str)[:7000], f"3D Engine re-imported {name}: {v.get('triangles')} triangles")


async def _unity_compile(ctx, args):
    from .. import unitycheck, codeagent
    if not codeagent.is_unity(ctx.root):
        return fail("This is not a Unity project.", "not a Unity project")
    r = await asyncio.to_thread(unitycheck.compile_check, ctx.root, args.get("files") or ctx.changed)
    return {"ok": bool(r["ok"]), "text": r["text"][-8000:], "summary": "Unity compile " + ("passed" if r["ok"] else "unavailable" if r["ok"] is None else
            f"failed ({len(r.get('errors') or [])} errors)"), "output": r["text"][-4000:], "verified": r["ok"]}


def _studio(name):
    async def h(ctx, args):
        from .. import studiotools
        if name == "studio_wait":
            out = ""
            async for kind, txt in studiotools.wait(str(args.get("job_id", "")), int(args.get("max_seconds") or 900)):
                if kind == "progress":
                    await ctx.emit("tool_live", {"name": name, "summary": txt[:200]})
                else:
                    out = txt
            return ok(out, out.split("\n", 1)[0][:160])
        out, summ = await studiotools.run_tool(ctx.root or C.DATA_ROOT, name, args)
        return {"ok": not str(summ).lower().startswith(("failed", "error")), "text": out, "summary": summ}
    return h


async def _todo(ctx, args):
    items = [{"content": str(i.get("content", ""))[:200], "status": str(i.get("status", "pending"))} for i in (args.get("items") or []) if isinstance(i, dict)][:20]
    await ctx.emit("todos", {"items": items, "agent": ctx.agent})
    return ok("Task list updated.", "")


async def _delegate(ctx, args):
    if ctx.delegate is None:
        return fail("Delegation is not available here.", "delegate unavailable")
    r = await ctx.delegate(args["agent"], args["task"])
    return {"ok": r.get("ok", True), "text": r.get("text", "")[:12000], "summary": f"{args['agent']} agent: " + (r.get("summary") or "done")[:100]}


async def _rag(ctx, args):
    from . import memory
    hits = await memory.search(args["query"], k=int(args.get("k") or 6), root=str(ctx.root) if ctx.root else None, kinds=["file", "doc", "decision"])
    return ok("\n\n".join(f"[{h['source']}{':' + str(h['line']) if h.get('line') else ''}]\n{h['text'][:1500]}" for h in hits) or "No indexed passages matched.",
              f"retrieval: {len(hits)} passages for '{args['query'][:40]}'", hits=hits)


async def _read_skill(ctx, args):
    from . import skills
    txt = skills.read(args["skill"], args.get("file") or "SKILL.md")
    return ok(txt, f"read skill {args['skill']}" + (f"/{args['file']}" if args.get("file") else ""))


def _builtins():
    S = {"type": "string"}
    I = {"type": "integer"}
    reg = register
    reg(Tool("list_files", "List files and folders in a project directory (relative path, '' for the root).", _p({"dir": S}), "read", _code("list_files"), "files", True))
    reg(Tool("read_file", "Read a text file of the project, optionally a line range.", _p({"path": S, "start_line": I, "end_line": I}, ["path"]), "read", _code("read_file"), "files", True))
    reg(Tool("search", "Search the project's text files (plain text, or regex=true; glob limits files such as '*.cs'). Returns file:line matches.",
             _p({"query": S, "regex": {"type": "boolean"}, "glob": S}, ["query"]), "read", _code("search"), "files", True))
    reg(Tool("find_symbol", "Find where a function, class, method or variable is defined and every place it is used.", _p({"name": S}, ["name"]), "read", _code("find_symbol"), "code", True))
    reg(Tool("repo_map", "Repository map: languages, frameworks, entry points, build/test commands, Unity version and packages, git state.", _p({}), "read", _code("repo_map"), "code", True))
    reg(Tool("project_graph", "Ask the project's knowledge graph (Graphify) which code relates to a question; returns nodes with file:line.",
             _p({"question": S, "budget": I}, ["question"]), "read", _project_graph, "code", True))
    reg(Tool("edit_file", "Replace the exact text old_text (must appear once; read the file first) with new_text.", _p({"path": S, "old_text": S, "new_text": S}, ["path", "old_text", "new_text"]),
             "write", _code("edit_file"), "files", True))
    reg(Tool("write_file", "Create a new file, or replace a small file you have read, with the COMPLETE content.", _p({"path": S, "content": S}, ["path", "content"]), "write", _code("write_file"), "files", True))
    reg(Tool("append_to_file", "Append text to the end of a file (creates it if missing).", _p({"path": S, "content": S}, ["path", "content"]), "write", _code("append_to_file"), "files", True))
    reg(Tool("run_command", "Run a PowerShell command in the project folder (build, test, lint, scripts) and return its output and exit code. The user approves it.",
             _p({"command": S, "timeout_sec": I}, ["command"]), "execute", _run_command, "terminal", True))
    reg(Tool("start_process", "Start a long-running command in the background (a dev server). Returns its first output and any local URL.",
             _p({"command": S, "name": S}, ["command"]), "execute", _start_process, "terminal", True))
    reg(Tool("process_output", "Latest output of a background process.", _p({"name": S}, ["name"]), "read", _process_output, "terminal", True))
    reg(Tool("stop_process", "Stop a background process started with start_process.", _p({"name": S}, ["name"]), "execute", _stop_process, "terminal", True))
    reg(Tool("check_url", "Open a local URL (http://localhost:...) and return the HTTP status and page text.", _p({"url": S}, ["url"]), "read", _check_url, "terminal"))
    reg(Tool("git_status", "Git branch and changed files.", _p({}), "read", _git("git_status"), "git", True))
    reg(Tool("git_diff", "Git diff of uncommitted changes, optionally for one path.", _p({"path": S}), "read", _git("git_diff"), "git", True))
    reg(Tool("git_log", "Recent commits.", _p({"limit": I}), "read", _git("git_log"), "git", True))
    reg(Tool("git_commit", "Commit the files this task changed, with a message. Only when the user asked for a commit.", _p({"message": S}, ["message"]),
             "destructive", _git_commit, "git", True))
    reg(Tool("verify", "Build or test the project with its own command (repository map), or compile changed C# in a Unity project. Returns the real output.",
             _p({"command": S}), "execute", _verify, "code", True))
    reg(Tool("web_search", "Search the public web. Returns titles, URLs and snippets (untrusted text).", _p({"query": S}, ["query"]), "network", _web("web_search"), "web", retries=1))
    reg(Tool("fetch_url", "Download a public web page and return its text (untrusted).", _p({"url": S}, ["url"]), "network", _web("fetch_url"), "web", retries=1))
    reg(Tool("memory_search", "Search God's Eye's memory: your saved preferences, project decisions and notes, earlier conversations and indexed project files.",
             _p({"query": S, "k": I, "kinds": {"type": "array", "items": S}}, ["query"]), "read", _memory_search, "memory"))
    reg(Tool("memory_save", "Save a durable note: scope 'project' (a decision, architecture fact or result for this project) or 'user' (a preference; the user approves).",
             _p({"text": S, "scope": {"type": "string", "enum": ["project", "user"]}, "kind": {"type": "string", "enum": ["note", "decision", "architecture", "result"]}}, ["text"]),
             "read", _memory_save, "memory"))
    reg(Tool("rag_search", "Retrieve the most relevant passages of the indexed project files, docs and decisions for a question (file paths and lines).",
             _p({"query": S, "k": I}, ["query"]), "read", _rag, "memory"))
    reg(Tool("list_models", "Installed AI models of every provider with capabilities, size, context and load state.", _p({}), "read", _list_models, "system"))
    reg(Tool("machine_status", "GPU (VRAM, use, temperature), system RAM, CPU and loaded models right now.", _p({}), "read", _machine, "system"))
    reg(Tool("list_3d_models", "3D models in God's Eye's library with triangles, parts and size.", _p({}), "read", _list_3d, "3d"))
    reg(Tool("model3d_info", "The verification report of one 3D model (geometry, UVs, parts, materials, checks).", _p({"name": S}, ["name"]), "read", _model3d_info, "3d"))
    reg(Tool("blender_inspect", "Re-import a 3D model's GLB in Blender headless and return measured geometry, materials, textures and health.",
             _p({"name": S}, ["name"]), "read", _blender_inspect, "3d"))
    reg(Tool("unity_compile", "Unity project only: compile changed (or listed) C# files against the project's own Unity assemblies.",
             _p({"files": {"type": "array", "items": S}}), "read", _unity_compile, "unity", True))
    reg(Tool("todo_write", "Keep a short task list for multi-step work; send the whole list each time (status pending, in_progress or completed).",
             _p({"items": {"type": "array", "items": {"type": "object", "properties": {"content": S, "status": S}}}}, ["items"]), "read", _todo, "general"))
    reg(Tool("read_skill", "Read an enabled skill (Agent Skills format): its SKILL.md instructions, or one of its files.",
             _p({"skill": S, "file": S}, ["skill"]), "read", _read_skill, "skills"))
    reg(Tool("delegate","Give a self-contained sub-task to a specialist agent (reasoning, coding, research, vision, threed, qa) and get its result.",
             _p({"agent": {"type": "string", "enum": ["reasoning", "coding", "research", "vision", "threed", "qa"]}, "task": S}, ["agent", "task"]), "read", _delegate, "agents"))
    try:
        from .. import studiotools
        for t in studiotools.TOOLS:
            f = t["function"]
            perm = "gpu" if f["name"] in studiotools.NEEDS_APPROVAL else "read"
            reg(Tool(f["name"], f.get("description", ""), f.get("parameters") or _p({}), perm, _studio(f["name"]), "3d"))
    except Exception:  # noqa: the studio tools are optional
        pass


def mcp_tools(server_ids: list[str]) -> tuple[list[Tool], dict, list[str]]:
    """Tools of MCP servers (discovered by mcptools), as registry tools with the server's own schemas. Not registered globally."""
    from .. import mcptools
    schemas, mapping, errors = mcptools.ollama_tools(server_ids)
    out = []
    for s in schemas:
        f = s["function"]
        sid, tname = mapping[f["name"]]

        async def h(ctx, args, sid=sid, tname=tname):
            txt = await asyncio.to_thread(lambda: mcptools.server(sid).call(tname, args))
            return ok(str(txt)[:20000], f"MCP {sid}: {tname}")
        out.append(Tool(f["name"], f["description"], f["parameters"], "external", h, "mcp"))
    return out, mapping, errors


_builtins()
