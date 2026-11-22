"""The orchestrator: one task's whole life cycle, persisted step by step.

UNDERSTAND   the main model reads the request: complexity, the agent it needs, and the explicit requirements (testable statements)
INVESTIGATE  memory + retrieval (decisions, notes, preferences, indexed files, earlier chats) and the repository map
PLAN         simple requests get one step; complex ones get a plan from the reasoning agent (steps, agents, acceptance, dependencies)
EXECUTE      each step runs on its agent (runtime.run_agent) with the outputs of the steps it depends on
OBSERVE      tool results, changed files, verification output and the model used are stored as the step's evidence
VERIFY       objective checks first (build / tests / Unity compile / 3D reports), then the QA agent on a different model when possible
CORRECT      a step that fails QA runs again with the defects (2 attempts), else it is marked failed and its dependants are skipped
DELIVER      a final QA of the whole request against its requirements, then a report: done, evidence, not done

Persistence: core_tasks / core_steps / core_events / core_tool_calls / core_approvals. Pause, cancel, resume and retry work at any time;
a backend restart marks running tasks 'interrupted' and they resume from their last checkpoint (auto-resume once by default).
A task is 'done' only when its final check passed or nothing could check it (then 'unverified' is said); otherwise 'incomplete'.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from pathlib import Path

from .. import config as C
from . import agents as A, memory, providers as P, roles, runtime as R, store

TASKS: dict[str, asyncio.Task] = {}
CONTROL: dict[str, dict] = {}
SUBS: dict[str, list[asyncio.Queue]] = {}
WAITERS: dict[str, asyncio.Event] = {}
_slots = asyncio.Semaphore(1)            # one agent task at a time on this GPU (Settings: core.max_tasks)
MAX_STEPS = 8
FINAL = ("done", "incomplete", "failed", "cancelled")


# ------------------------------------------------------------------ events
async def emit(task_id: str, type_: str, data: dict | None = None, step_id: str | None = None):
    data = data or {}
    if type_ in ("token", "thinking"):     # streamed text: live only (the step output keeps the final text)
        n = 0
    else:
        n = store.add_event(task_id, type_, data, step_id)
    ev = {"n": n, "task_id": task_id, "step_id": step_id, "ts": time.time(), "type": type_, "data": data}
    for q in SUBS.get(task_id, []):
        q.put_nowait(ev)


async def subscribe(task_id: str, after: int = 0):
    q: asyncio.Queue = asyncio.Queue()
    SUBS.setdefault(task_id, []).append(q)
    try:
        last = after
        for ev in store.events(task_id, after):
            last = ev["n"]
            yield ev
        t = store.get_task(task_id)
        if t and t["status"] in FINAL + ("paused", "interrupted") and task_id not in TASKS:
            yield {"n": last, "type": "end", "data": {"status": t["status"]}}
            return
        while True:
            try:
                ev = await asyncio.wait_for(q.get(), 15)
            except asyncio.TimeoutError:
                yield {"n": last, "type": "ping", "data": {}}
                continue
            if ev["n"] and ev["n"] <= last:
                continue
            last = ev["n"] or last
            yield ev
            if ev["type"] == "status" and ev["data"].get("status") in FINAL + ("paused", "interrupted"):
                yield {"n": last, "type": "end", "data": ev["data"]}
                return
    finally:
        SUBS[task_id].remove(q)


# ------------------------------------------------------------------ control
def _control(task_id: str):
    c = CONTROL.get(task_id) or {}
    if c.get("cancel"):
        raise R.Cancelled()
    if c.get("pause"):
        raise R.Paused()


async def _set(task_id: str, **kw):
    store.update_task(task_id, **kw)
    if "status" in kw or "phase" in kw:
        t = store.get_task(task_id)
        await emit(task_id, "status", {"status": t["status"], "phase": t["phase"]})


def _approver(task_id: str, step_id_ref: dict):
    async def approve(kind: str, detail: str, args: dict, always_key: str | None, danger: bool) -> str:
        a = store.add_approval(task_id, step_id_ref.get("id"), kind, detail, args, always_key)
        ev = asyncio.Event()
        WAITERS[a["id"]] = ev
        prev = (store.get_task(task_id) or {}).get("phase")
        await _set(task_id, status="waiting")
        await emit(task_id, "approval", {"id": a["id"], "kind": kind, "detail": detail, "args": {k: str(v)[:400] for k, v in (args or {}).items()},
                                         "always": always_key, "danger": danger}, step_id_ref.get("id"))
        limit = float(P.core_settings().get("approval_timeout_min") or 30) * 60
        t_ask = time.time()
        timed_out = False
        try:
            while not ev.is_set():
                try:
                    await asyncio.wait_for(ev.wait(), 2)
                except asyncio.TimeoutError:
                    c = CONTROL.get(task_id) or {}
                    if c.get("cancel"):
                        store.decide_approval(a["id"], "deny")
                        raise R.Cancelled()
                    if c.get("pause"):          # Pause works while a question is open; it is asked again on Resume
                        store.decide_approval(a["id"], "expired")
                        raise R.Paused()
                    if time.time() - t_ask > limit:   # nobody answered: refuse, so the task (and the queue behind it) moves on
                        store.decide_approval(a["id"], "deny")
                        timed_out = True
                        break
        finally:
            WAITERS.pop(a["id"], None)
        if timed_out:
            await emit(task_id, "warning", {"text": f"no answer to '{detail[:120]}' within {int(limit // 60)} minutes: treated as refused"},
                       step_id_ref.get("id"))
        d = (store.get_approval(a["id"]) or {}).get("status") or "deny"
        await emit(task_id, "approval_done", {"id": a["id"], "decision": d}, step_id_ref.get("id"))
        await _set(task_id, status="running", phase=prev)
        return d if d in ("once", "always", "deny") else "deny"
    return approve


def decide(approval_id: str, decision: str) -> bool:
    if decision not in ("once", "always", "deny"):
        return False
    a = store.get_approval(approval_id)
    if not a or a["status"] != "pending":
        return False
    store.decide_approval(approval_id, decision)
    ev = WAITERS.get(approval_id)
    if ev:
        ev.set()
    return True


# ------------------------------------------------------------------ UNDERSTAND
UNDERSTAND = """Read the user's request for an AI agent system and answer with JSON only:
{"complexity": "simple" | "complex",
 "agent": "main" | "reasoning" | "coding" | "research" | "vision" | "threed",
 "requirements": ["each explicit thing the user asked for, as a short testable statement"],
 "summary": "one sentence: what the user wants"}
simple = one agent can do it in one go (a question, an explanation, one focused change). complex = several distinct steps or specialists.
agent: coding for changing/building/debugging code; reasoning for hard analysis, design or planning without changes; research for gathering
information from the web or documents; vision for describing or comparing images; threed for 3D models, Blender or Unity assets; main for
anything else, including questions about God's Eye itself, its installed models, this PC's hardware or its 3D library (main has those tools).
Requirements are only what the user actually asked for, not your ideas. Keep every constraint they stated (versions, files, "do not ...")."""


async def understand(task: dict) -> dict:
    opts = task["options"]
    req = task["request"]
    images = bool(opts.get("images"))
    try:
        d = await roles.pick("main")
        prov = P.get(d["provider"])
        text = ""
        async for ev in prov.chat(d["model"], [{"role": "system", "content": UNDERSTAND},
                                               {"role": "user", "content": req[:12000] + ("\n(The user attached images.)" if images else "")
                                                + ("\n(A project folder is open: " + opts["root"] + ")" if opts.get("root") else "")}],
                                  None, {"num_ctx": 16384, "temperature": 0, "think": False, "format": "json", "max_tokens": 1200}):
            if ev["type"] == "token":
                text += ev["text"]
            elif ev["type"] == "error":
                raise RuntimeError(ev["error"])
        u = json.loads(text)
        u["model"] = d["key"]
    except Exception as e:  # noqa: a rule-based reading instead, and it says so
        u = {"complexity": "complex" if len(req) > 400 else "simple", "agent": "coding" if opts.get("root") else "main",
             "requirements": [req[:300]], "summary": req[:160], "fallback": f"{type(e).__name__}: {e}"[:200]}
    if u.get("agent") not in A.AGENTS or u.get("agent") == "qa":
        u["agent"] = "main"
    if images and u["agent"] in ("main",):
        u["agent"] = "vision"
    if opts.get("agent") and opts["agent"] != "auto" and opts["agent"] in A.AGENTS:
        u["agent"], u["chosen_by_user"] = opts["agent"], True
    if opts.get("plan") == "always":
        u["complexity"] = "complex"
    if opts.get("plan") == "never":
        u["complexity"] = "simple"
    u["requirements"] = [str(r)[:300] for r in (u.get("requirements") or [])][:15] or [req[:300]]
    return u


# ------------------------------------------------------------------ PLAN
PLAN_PROMPT = """Make an execution plan for this request. First look at what you need (files, memory) with your tools, then answer with one
```json block:
{"steps": [{"title": "...", "agent": "coding|reasoning|research|vision|threed|main", "goal": "what this step must do, self-contained",
            "acceptance": "how to check it is done (tests pass, file X contains Y, ...)", "depends_on": [indexes of earlier steps]}],
 "risks": ["..."]}
At most {max} steps; fewer is better. Each step is done by one agent without seeing the others' conversations, so put everything it needs in
its goal. Steps that change code go to the coding agent; checking is done separately, so do not add review-only steps.

Request:
{req}

Requirements:
{reqs}"""


def _valid_plan(p: dict | None) -> list[dict]:
    steps = []
    for i, s in enumerate((p or {}).get("steps") or []):
        if not isinstance(s, dict) or not s.get("goal"):
            continue
        ag = s.get("agent") if s.get("agent") in A.AGENTS and s.get("agent") != "qa" else "main"
        deps = [int(x) for x in (s.get("depends_on") or []) if isinstance(x, (int, float, str)) and str(x).isdigit() and int(x) < i]
        steps.append({"title": str(s.get("title") or s["goal"])[:120], "agent": ag, "goal": str(s["goal"])[:4000],
                      "acceptance": str(s.get("acceptance") or "")[:1500], "depends": deps})
    return steps[:MAX_STEPS]


# ------------------------------------------------------------------ the run
async def run(task_id: str):
    CONTROL.setdefault(task_id, {})        # before waiting for the slot, so Cancel / Pause of a queued task is not lost
    async with _slots:
        try:
            _control(task_id)               # cancelled or paused while it waited for its turn
            await _run(task_id)
        except R.Paused:
            await _set(task_id, status="paused")
        except R.Cancelled:
            for s in store.steps(task_id):
                if s["status"] in ("running", "pending", "paused", "interrupted"):
                    store.update_step(s["id"], status="cancelled")
            await _set(task_id, status="cancelled", finished=time.time())
        except Exception as e:  # noqa: a failure is reported with its error, never silently 'done'
            import traceback
            await emit(task_id, "error", {"error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()[-3000:]})
            await _set(task_id, status="failed", error=f"{type(e).__name__}: {e}"[:1000], finished=time.time())
        finally:
            CONTROL.pop(task_id, None)
            TASKS.pop(task_id, None)


def _root(task: dict) -> Path | None:
    r = task["options"].get("root")
    if not r:
        return None
    from .. import workspace
    return workspace.check_root(r)


async def _images(task: dict) -> list[str]:
    out = []
    from .. import db
    from ..projectmemory import compiler
    for aid in task["options"].get("images") or []:
        a = db.get_asset(aid)
        if a and Path(a["path"]).is_file():
            out.append(compiler.b64(a["path"])[0])
    return out


async def _run(task_id: str):
    task = store.get_task(task_id)
    opts = task["options"]
    root = _root(task)
    policy = {"edit": bool(opts.get("edit")), "web": bool(opts.get("web", C.get_settings().get("internet"))), "cmds": bool(opts.get("cmds", True))}
    if root:
        prefs = (C.get_settings().get("code_prefs") or {}).get(str(root).lower()) or {}
        policy["edit"] = policy["edit"] or bool(prefs.get("edit"))
        allow = prefs.get("allow") or {}
    else:
        allow = {}
    effort = int(opts.get("effort", 2))
    images = await _images(task)
    await _set(task_id, status="running")
    # ---------------- UNDERSTAND
    u = task.get("requirements") and task.get("plan") and {"requirements": task["requirements"], **(task["plan"].get("understanding") or {})}
    if not u:
        await _set(task_id, phase="understand")
        u = await understand(task)
        store.update_task(task_id, requirements=u["requirements"])
        await emit(task_id, "understood", u)
    reqs = u["requirements"]
    # ---------------- INVESTIGATE
    ctx_text = (task.get("context") or {}).get("text") if task.get("context") else None
    if ctx_text is None:
        await _set(task_id, phase="investigate")
        ctx_text, hits = await memory.context_pack(task["request"], str(root) if root else None)
        store.update_task(task_id, context={"text": ctx_text, "sources": [{"kind": h["kind"], "source": h["source"], "line": h.get("line")} for h in hits]})
        await emit(task_id, "context", {"sources": [{"kind": h["kind"], "source": h["source"], "line": h.get("line")} for h in hits], "chars": len(ctx_text)})
    mem_block = ("Relevant memory and project context (retrieved for this task; may be outdated, check before relying on it):\n" + ctx_text) if ctx_text else ""
    step_ref: dict = {"id": None}
    approve = _approver(task_id, step_ref)

    async def ev(type_, data):
        await emit(task_id, type_, data, step_ref.get("id"))

    # ---------------- PLAN
    steps = store.steps(task_id)
    if not steps:
        await _set(task_id, phase="plan")
        if u.get("complexity") == "complex":
            spec = A.AGENTS["reasoning"]
            r = await R.run_agent(spec, PLAN_PROMPT.replace("{max}", str(MAX_STEPS)).replace("{req}", task["request"][:8000]).replace("{reqs}", "\n".join("- " + x for x in reqs)),
                                  task_id=task_id, step_id=None, root=root, policy={**policy, "edit": False}, approve=approve, emit=ev, control=lambda: _control(task_id),
                                  extra_context=mem_block, requirements=reqs, effort=effort, max_rounds=8)
            plan = _valid_plan(R.parse_json_block(r["text"]))
            if not plan:
                await emit(task_id, "warning", {"text": "the plan could not be read; running the request as one step"})
            store.update_task(task_id, plan={"understanding": u, "steps": plan, "planner": r["model"], "risks": (R.parse_json_block(r["text"]) or {}).get("risks")})
        else:
            plan = []
            store.update_task(task_id, plan={"understanding": u, "steps": [], "planner": None})
        if not plan:
            plan = [{"title": u.get("summary") or task["title"], "agent": u["agent"], "goal": task["request"], "acceptance": "; ".join(reqs), "depends": []}]
        for i, s in enumerate(plan):
            store.add_step(task_id, i, s["title"], s["agent"], s["goal"], s["acceptance"], s["depends"])
        steps = store.steps(task_id)
        await emit(task_id, "plan", {"steps": [{"idx": s["idx"], "title": s["title"], "agent": s["agent"], "acceptance": s["acceptance"], "depends": s["depends"]} for s in steps],
                                     "complexity": u.get("complexity")})
    # ---------------- EXECUTE / OBSERVE / VERIFY / CORRECT
    task = store.get_task(task_id)     # with the plan and its understanding (QA rules depend on the complexity)
    qa_on = bool(opts.get("verify", True))
    for s in steps:
        s = store.get_step(s["id"])
        if s["status"] in ("done", "failed", "skipped"):
            continue
        dep_states = {d["idx"]: d for d in store.steps(task_id)}
        if any(dep_states.get(d, {}).get("status") != "done" for d in s["depends"]):
            store.update_step(s["id"], status="skipped", output="skipped: a step it depends on did not finish")
            await emit(task_id, "step", {"idx": s["idx"], "status": "skipped"}, s["id"])
            continue
        step_ref["id"] = s["id"]
        await _set(task_id, phase=f"execute:{s['idx']}")
        await _run_step(task, s, root, policy, allow, approve, ev, effort, images, mem_block, reqs, qa_on)
    # ---------------- DELIVER
    step_ref["id"] = None
    await _deliver(task_id, root, policy, allow, approve, ev, effort, reqs, qa_on, u)


def _deps_text(task_id: str, s: dict) -> str:
    out = []
    for d in store.steps(task_id):
        if d["idx"] in s["depends"] and d.get("output"):
            out.append(f"Result of step {d['idx'] + 1} ({d['title']}, {d['agent']} agent):\n{d['output'][-3500:]}")
    return "\n\n".join(out)


async def _run_step(task, s, root, policy, allow, approve, ev, effort, images, mem_block, reqs, qa_on):
    task_id = task["id"]
    spec = A.AGENTS[s["agent"]]
    opts = task["options"]
    attempts = int(s.get("attempts") or 0)
    resume = (s.get("checkpoint") or {}).get("messages") if s["status"] in ("interrupted", "paused", "running") and not (s.get("checkpoint") or {}).get("final") else None
    feedback = ""
    prev = s.get("evidence") or {}
    all_changed, undos = list(prev.get("changed_all") or prev.get("changed") or []), list(prev.get("undo_all") or [])
    while True:
        attempts += 1
        store.update_step(s["id"], status="running", attempts=attempts, started=s.get("started") or time.time(), verdict=None)
        await emit(task_id, "step", {"idx": s["idx"], "status": "running", "agent": spec.id, "attempt": attempts, "title": s["title"]}, s["id"])
        goal = (f"Step {s['idx'] + 1}: {s['title']}\n\n{s['goal']}" + (f"\n\nAcceptance: {s['acceptance']}" if s["acceptance"] else "")
                + (f"\n\nThe overall request was:\n{task['request'][:4000]}" if s["goal"].strip() != task["request"].strip() else "")
                + (f"\n\nA quality check of your previous attempt found problems; fix them:\n{feedback}" if feedback else ""))
        extra = "\n\n".join(x for x in (mem_block, _deps_text(task_id, s)) if x)

        def checkpoint(msgs, info, sid=s["id"]):
            store.update_step(sid, checkpoint={"messages": msgs, **info})

        async def delegate(agent_id: str, sub: str, parent=spec.id):
            sp = A.AGENTS.get(agent_id)
            if not sp or agent_id == parent:
                return {"ok": False, "text": f"no such agent: {agent_id}"}
            await ev("delegate", {"from": parent, "to": agent_id, "task": sub[:500]})
            rr = await R.run_agent(sp, sub, task_id=task_id, step_id=s["id"], root=root, policy=policy, approve=approve, emit=ev,
                                   control=lambda: _control(task_id), extra_context=mem_block, images=images, requirements=reqs, effort=effort,
                                   allow=allow, mcp_ids=opts.get("mcp"))
            return {"ok": rr["ok"], "text": rr["text"] + (f"\n\nFiles changed: {', '.join(rr['changed'])}" if rr["changed"] else "")
                    + (f"\nVerification: {'passed' if rr['verified'] else 'FAILED' if rr['verified'] is False else 'not run'}" if rr["changed"] else ""),
                    "summary": f"{len(rr['changed'])} files changed" if rr["changed"] else "answered"}
        r = await R.run_agent(spec, goal, task_id=task_id, step_id=s["id"], root=root, policy=policy, approve=approve, emit=ev,
                              control=lambda: _control(task_id), model_override=opts.get("model") if spec.id in (opts.get("model_for") or [spec.id]) else None,
                              extra_context=extra, images=images, requirements=reqs, resume_messages=resume, checkpoint=checkpoint, effort=effort,
                              allow=allow, mcp_ids=opts.get("mcp"), delegate=delegate if spec.id == "main" else None)
        resume = None
        policy.update(r.get("policy") or {})
        for k, v in (r.get("allow") or {}).items():
            allow[k] = v
        all_changed += [f for f in r["changed"] if f not in all_changed]
        if r.get("undo") and r["undo"] not in undos:
            undos.append(r["undo"])
        evidence = {"model": r["model"], "reason": r["decision"].get("reason"), "changed": r["changed"], "changed_all": all_changed, "verified": r["verified"],
                    "verify_output": (r["verify_output"] or "")[-3000:], "rounds": r["rounds"], "stats": r["stats"], "stopped": r["stopped"],
                    "undo": undos[-1] if undos else None, "undo_all": undos, "attempt": attempts, "diffs": [d[-3000:] for d in r["diffs"][-8:]]}
        store.update_step(s["id"], model=r["model"], output=r["text"] or r.get("error") or "", evidence=evidence)
        if not r["ok"] and r["stopped"] == "error":
            store.update_step(s["id"], status="failed", finished=time.time())
            await emit(task_id, "step", {"idx": s["idx"], "status": "failed", "error": r.get("error")}, s["id"])
            return
        verdict = None
        objective_fail = r["changed"] and r["verified"] is False
        if qa_on and (feedback or _needs_qa(task, spec, r)):   # a correction attempt is always checked again
            await _set(task_id, phase=f"verify:{s['idx']}")
            verdict = await qa_review(task, s, r, root, policy, allow, approve, ev, effort, reqs)
            store.update_step(s["id"], verdict=verdict)
            await emit(task_id, "verdict", {"idx": s["idx"], **{k: verdict.get(k) for k in ("verdict", "defects", "missing", "model", "self_review")}}, s["id"])
        bad = objective_fail or (verdict and verdict.get("verdict") == "fail")
        if bad and attempts < 2:
            await _set(task_id, phase=f"correct:{s['idx']}")
            feedback = ("Verification of your changes FAILED:\n" + (r["verify_output"] or "")[-3000:] + "\n") if objective_fail else ""
            if verdict:
                feedback += "\n".join(f"- defect: {d}" for d in verdict.get("defects") or []) + "\n" + "\n".join(f"- missing: {m}" for m in verdict.get("missing") or [])
            await emit(task_id, "correct", {"idx": s["idx"], "feedback": feedback[:2000]}, s["id"])
            continue
        status = "failed" if bad else "done"
        store.update_step(s["id"], status=status, finished=time.time())
        await emit(task_id, "step", {"idx": s["idx"], "status": status, "verdict": (verdict or {}).get("verdict"), "verified": r["verified"]}, s["id"])
        return


GAVE_UP = re.compile(r"\b(could not|couldn't|was unable to|am unable to|cannot (find|determine|access)|no (information|data|results?) (was |were )?found|"
                     r"found no (information|data)|did not find|not able to)\b", re.I)


def _needs_qa(task, spec, r) -> bool:
    if spec.id in ("coding", "threed") and (r["changed"] or spec.id == "threed"):
        return True
    if GAVE_UP.search(r.get("text") or ""):   # an answer that says it could not do the job is never 'done' unchecked
        return True
    if r.get("stats", {}).get("calls"):       # an answer built from tool results is checked against them by another model
        return True
    return (task.get("plan") or {}).get("understanding", {}).get("complexity") == "complex" and spec.id != "vision" or bool(task["options"].get("verify_all"))


QA_GOAL = """Check this work. Do not trust its description: read the files it changed, look at the diffs, run the project's verification
where it exists, and check each requirement yourself. For an answer (not code), check its facts with your own tools: a claim the tools do
not support, or a guess presented as a fact, is a defect.

The step: {title}
Goal: {goal}
Acceptance: {acceptance}

User's requirements:
{reqs}

The agent's report:
{report}

Files it changed: {changed}
Verification it ran: {verify}
Diffs (may be shortened):
{diffs}

Answer with the ```json verdict block described in your instructions. "pass" only when every requirement of this step is met and you
checked it; "partial" when some are; "fail" when the main goal is not met or something is broken."""


async def qa_review(task, s, r, root, policy, allow, approve, ev, effort, reqs) -> dict:
    spec = A.AGENTS["qa"]
    goal = QA_GOAL.format(title=s["title"], goal=s["goal"][:3000], acceptance=s["acceptance"] or "(none given)", reqs="\n".join("- " + x for x in reqs),
                          report=(r["text"] or "")[-5000:], changed=", ".join(r["changed"]) or "none",
                          verify=("passed" if r["verified"] else "FAILED" if r["verified"] is False else "not run") + (f"\n{(r['verify_output'] or '')[-2000:]}" if r["verify_output"] else ""),
                          diffs="\n\n".join(r["diffs"])[-7000:] or "(none)")
    q = await R.run_agent(spec, goal, task_id=task["id"], step_id=s["id"], root=root, policy={**policy, "edit": False}, approve=approve, emit=ev,
                          control=lambda: _control(task["id"]), avoid_same_as=r["model"], requirements=reqs, effort=effort, allow=allow, max_rounds=8)
    v = R.parse_json_block(q["text"]) or {}
    verdict = str(v.get("verdict") or "").lower()
    if verdict not in ("pass", "partial", "fail"):
        verdict = "unclear"
    return {"verdict": verdict, "requirements": v.get("requirements") or [], "defects": [str(x)[:500] for x in v.get("defects") or []][:12],
            "missing": [str(x)[:500] for x in v.get("missing") or []][:12], "checked": v.get("checked") or [], "model": q["model"],
            "self_review": bool(q["decision"].get("self_review")), "reason": q["decision"].get("reason"), "raw": q["text"][-3000:] if verdict == "unclear" else None}


FINAL_QA = """Check whether this whole task met the user's request. Check each requirement against the evidence (read files, run the
verification if code changed); do not trust the reports alone.

Request:
{req}

Requirements:
{reqs}

What the steps did:
{steps}

Answer with the ```json verdict block described in your instructions."""


async def _deliver(task_id, root, policy, allow, approve, ev, effort, reqs, qa_on, u):
    await _set(task_id, phase="deliver")
    task = store.get_task(task_id)
    steps = store.steps(task_id)
    for s in steps:   # files changed over every attempt of the step, not only the last one
        if s.get("evidence"):
            s["evidence"]["changed"] = s["evidence"].get("changed_all") or s["evidence"].get("changed") or []
    lines = []
    for s in steps:
        e = s.get("evidence") or {}
        lines.append(f"Step {s['idx'] + 1} [{s['status']}] {s['title']} ({s['agent']} agent, {e.get('model') or '?'})"
                     + (f"\n  files changed: {', '.join(e['changed'])}" if e.get("changed") else "")
                     + (f"\n  verification: {'passed' if e.get('verified') else 'FAILED' if e.get('verified') is False else 'not run'}" if e.get("changed") else "")
                     + (f"\n  QA: {s['verdict']['verdict']} ({s['verdict'].get('model')})" if s.get("verdict") else "")
                     + f"\n  report: {(s.get('output') or '')[-1500:]}")
    single = len(steps) == 1
    final_verdict = steps[0].get("verdict") if single else None
    if qa_on and not single:
        await _set(task_id, phase="verify:final")
        spec = A.AGENTS["qa"]
        q = await R.run_agent(spec, FINAL_QA.format(req=task["request"][:6000], reqs="\n".join("- " + x for x in reqs), steps="\n\n".join(lines)[-14000:]),
                              task_id=task_id, step_id=None, root=root, policy={**policy, "edit": False}, approve=approve, emit=ev,
                              control=lambda: _control(task_id), avoid_same_as=(steps[-1].get("evidence") or {}).get("model"), requirements=reqs,
                              effort=effort, allow=allow, max_rounds=8)
        v = R.parse_json_block(q["text"]) or {}
        final_verdict = {"verdict": str(v.get("verdict") or "unclear").lower(), "requirements": v.get("requirements") or [], "defects": v.get("defects") or [],
                         "missing": v.get("missing") or [], "model": q["model"], "self_review": bool(q["decision"].get("self_review"))}
        await emit(task_id, "verdict", {"idx": None, **final_verdict})
    # the answer: one step -> its own output; several -> the main agent writes the report from the step results
    if single:
        answer = steps[0].get("output") or ""
    else:
        d = await roles.pick("main")
        prov = P.get(d["provider"])
        answer = ""
        prompt = ("Write the final report for the user from these step results. Sections: ## Result (the answer or outcome), ## What was done "
                  "(per step, with files changed), ## Evidence (verification and quality checks exactly as reported, including failures), "
                  "## Not done / open issues. Do not claim anything the results do not show.\n\nRequest:\n" + task["request"][:4000]
                  + "\n\nStep results:\n" + "\n\n".join(lines)[-16000:]
                  + (f"\n\nFinal quality check ({final_verdict.get('model')}): {final_verdict.get('verdict')}; defects: {final_verdict.get('defects')}; "
                     f"missing: {final_verdict.get('missing')}" if final_verdict else ""))
        async for e in prov.chat(d["model"], [{"role": "user", "content": prompt}], None, {"num_ctx": 32768, "temperature": 0.2, "think": False}):
            if e["type"] == "token":
                answer += e["text"]
                await ev("answer_token", {"text": e["text"]})
    failed = [s for s in steps if s["status"] in ("failed", "skipped")]
    vv = (final_verdict or {}).get("verdict")
    if failed or vv in ("fail", "partial"):
        status = "incomplete"
    else:
        status = "done"
    verification = vv if vv in ("pass", "partial", "fail") else ("unverified" if not final_verdict else "unclear")
    result = {"answer": answer.strip(), "verification": verification, "final_verdict": final_verdict,
              "steps": [{"idx": s["idx"], "title": s["title"], "agent": s["agent"], "status": s["status"], "model": (s.get("evidence") or {}).get("model"),
                         "changed": (s.get("evidence") or {}).get("changed"), "verified": (s.get("evidence") or {}).get("verified"),
                         "qa": (s.get("verdict") or {}).get("verdict"), "undo": (s.get("evidence") or {}).get("undo")} for s in steps],
              "seconds": round(time.time() - task["created"], 1)}
    store.update_task(task_id, result=result)
    await emit(task_id, "result", result)
    await _set(task_id, status=status, phase="finished", finished=time.time())
    if root and any((s.get("evidence") or {}).get("changed") for s in steps):   # project memory: what this task changed and how it ended
        try:
            memory.save_note(f"Task '{task['title']}': {verification}; changed " + ", ".join(sorted({f for s in steps for f in (s.get('evidence') or {}).get('changed') or []}))[:600],
                             scope="project", root=str(root), source="orchestrator", task_id=task_id, kind="result")
        except Exception:  # noqa
            pass


# ------------------------------------------------------------------ public API
def submit(request: str, options: dict | None = None, title: str | None = None) -> dict:
    o = dict(options or {})
    t = store.create_task(request, o, title, o.get("conversation_id"), o.get("root"))
    start(t["id"])
    return t


def start(task_id: str):
    """Must be called on the event loop (async routes, startup). 22 Nov 2026: a sync route ran this in a worker thread, where there is
    no loop: Resume set the task to 'queued' and then failed, leaving it queued with nothing running it."""
    if task_id in TASKS and not TASKS[task_id].done():
        return
    TASKS[task_id] = asyncio.get_running_loop().create_task(run(task_id))


def pause(task_id: str) -> bool:
    if task_id not in TASKS:
        return False
    CONTROL.setdefault(task_id, {})["pause"] = True
    return True


def cancel(task_id: str) -> bool:
    t = store.get_task(task_id)
    if not t:
        return False
    if task_id in TASKS:
        CONTROL.setdefault(task_id, {})["cancel"] = True
        for a in store.pending_approvals(task_id):
            decide(a["id"], "deny")
    elif t["status"] not in FINAL:
        store.update_task(task_id, status="cancelled", finished=time.time())
    return True


def resume(task_id: str) -> bool:
    t = store.get_task(task_id)
    if not t or t["status"] not in ("paused", "interrupted", "failed", "incomplete"):
        return False
    asyncio.get_running_loop()             # raises before anything changes when called off the event loop
    if t["status"] in ("failed", "incomplete"):    # retry: the failed and skipped steps run again, finished ones are kept
        for s in store.steps(task_id):
            if s["status"] in ("failed", "skipped", "cancelled"):
                store.update_step(s["id"], status="pending", attempts=0, checkpoint=None, verdict=None)
    CONTROL.pop(task_id, None)             # an old Pause flag must not stop the resumed run at once
    store.update_task(task_id, status="queued", error=None, finished=None)
    start(task_id)
    return True


def recover_after_restart() -> list[str]:
    """Startup: mark tasks that were running as interrupted, then resume them (once per task, unless turned off)."""
    ids = store.mark_interrupted()
    auto = P.core_settings().get("auto_resume", True)
    out = []
    for tid in ids:
        t = store.get_task(tid)
        n = int((t["options"] or {}).get("_auto_resumed") or 0)
        store.add_event(tid, "interrupted", {"reason": "the God's Eye backend restarted while this task ran"})
        if auto and n < 1:
            o = dict(t["options"])
            o["_auto_resumed"] = n + 1
            store.update_task(tid, options=o)
            resume(tid)
            out.append(tid)
    return out
