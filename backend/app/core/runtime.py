"""Agent runtime: one provider-independent tool loop for every agent.

Per round: check pause/cancel -> compress the window if it nears the model's context -> one streamed call (serialised per inference
host) -> run the tool calls (validated, permission-checked, logged) -> checkpoint the messages. Out-of-memory errors are recovered
(unload, smaller context, retry once); connection errors are retried with backoff. A model that describes a change without making it
is told so once; a writing agent cannot finish while its changes fail the project's own verification (3 runs max, then it must report
the failure).
"""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

from . import agents as A, hardware, memory, providers as P, registry, roles, tools as T


class Paused(Exception):
    pass


class Cancelled(Exception):
    pass


def _compact_for_checkpoint(msgs: list[dict]) -> list[dict]:
    """Messages kept so a step can resume mid-way: newest 60, long tool outputs shortened, images dropped (re-added on resume)."""
    out = []
    for m in msgs[:2] + msgs[2:][-58:]:
        c = dict(m)
        c.pop("images", None)
        if c.get("role") == "tool" and len(c.get("content") or "") > 6000:
            c["content"] = c["content"][:3000] + "\n[â€¦shortened in the checkpointâ€¦]\n" + c["content"][-2500:]
        out.append(c)
    return out


async def choose_model(spec: A.AgentSpec, override: str | None = None, avoid_same_as: str | None = None) -> dict:
    if override:
        m = await registry.get(override)
        if not m:
            raise roles.RoleError(f"{override} is not available (not installed, or its provider is not reachable).")
        miss = [c for c in roles.ROLES[spec.role]["needs"] if c not in m["caps"]]
        if miss:
            raise roles.RoleError(f"{override} cannot serve the {spec.name}: it has no {', '.join(roles.CAP_WORD.get(x, x) for x in miss)}.")
        return {"role": spec.role, "key": m["key"], "provider": m["provider"], "model": m["id"], "reason": "chosen for this task",
                "evidence": "chosen", "self_review": bool(avoid_same_as and avoid_same_as == m["key"]), "alternatives": []}
    return await roles.pick(spec.role, avoid_same_as=avoid_same_as)


async def run_agent(spec: A.AgentSpec, goal: str, *, task_id: str, step_id: str | None, root: Path | None, policy: dict, approve, emit,
                    control=None, model_override: str | None = None, avoid_same_as: str | None = None, extra_context: str = "",
                    images: list[str] | None = None, requirements: list[str] | None = None, resume_messages: list[dict] | None = None,
                    checkpoint=None, effort: int = 2, allow: dict | None = None, mcp_ids: list[str] | None = None, delegate=None,
                    max_rounds: int | None = None) -> dict:
    """Returns {"ok", "text", "model", "decision", "rounds", "changed", "diffs", "verified", "verify_output", "stats", "stopped", "messages"}."""
    from .. import codeagent, repomap
    t0 = time.time()
    decision = await choose_model(spec, model_override, avoid_same_as)
    mk = decision["key"]
    await emit("model", {"agent": spec.id, **{k: decision.get(k) for k in ("key", "reason", "evidence", "self_review", "fits_gpu", "score")}})
    minfo = await registry.get(mk) or {"id": decision["model"], "provider": decision["provider"], "key": mk}
    prov = P.get(decision["provider"])
    # ---- tools for this agent
    pol = dict(policy)
    avail = T.available(spec.tools, root, pol)
    extra_tools, mcp_map = [], {}
    if spec.mcp and mcp_ids:
        extra_tools, mapping, errs = await asyncio.to_thread(T.mcp_tools, mcp_ids)
        mcp_map = {k: v for k, v in mapping.items()}
        for e in errs:
            await emit("warning", {"agent": spec.id, "text": "MCP: " + e})
    names = [t.name for t in avail] + [t.name for t in extra_tools]
    local_reg = {t.name: t for t in extra_tools}
    schemas = [t.schema() for t in avail] + [t.schema() for t in extra_tools]
    tctx = T.ToolContext(task_id=task_id, step_id=step_id, agent=spec.id, root=root, policy=pol, approve=approve, emit=emit,
                         allow={"commands": list((allow or {}).get("commands") or []), "mcp": list((allow or {}).get("mcp") or [])},
                         delegate=delegate, mcp_map=mcp_map)
    # ---- prompt
    summary, unity_rules = "", ""
    if root and spec.id in ("coding", "reasoning", "qa", "main"):
        try:
            rm = await asyncio.to_thread(repomap.scan, root)
            summary = repomap.summary(rm)
            if rm.get("unity"):
                unity_rules = codeagent._unity_rules(rm["unity"])
        except Exception:  # noqa: no map, the agent can still list and read files
            pass
    try:   # skills (E:\GodsEye\skills) that match this task: listed by name and description, read on demand with read_skill
        from . import skills as SK
        rel_sk = SK.relevant(goal)
    except Exception:  # noqa
        rel_sk = []
    if rel_sk:
        sk_tool = T.REGISTRY["read_skill"]
        if "read_skill" not in names:
            names.append("read_skill")
            schemas.append(sk_tool.schema())
    sysmsg = A.system_prompt(spec, root, summary, unity_rules, requirements, names)
    if rel_sk:
        sysmsg += "\n\nSkills you can use (read one with read_skill before following it):\n" + "\n".join(f"- {s['id']}: {s['description'][:300]}" for s in rel_sk)
    if resume_messages:
        msgs = [dict(m) for m in resume_messages]
        msgs[0] = {"role": "system", "content": sysmsg}
        msgs.append({"role": "user", "content": "(The task was interrupted and is resuming here. Continue from where you stopped; check the state of "
                                                "files you changed before changing them again.)"})
        await emit("resumed", {"agent": spec.id, "messages": len(msgs)})
    else:
        first = {"role": "user", "content": (extra_context + "\n\n" if extra_context else "") + goal}
        if images and "vision" in (minfo.get("caps") or []):
            first["images"] = list(images)
        msgs = [{"role": "system", "content": sysmsg}, first]
    # ---- context window: the role's size, grown to fit what is actually being sent (a long document, a resumed step) plus room to work
    need = memory.estimate_tokens(msgs) + int(len(json.dumps(schemas)) / 3.6)
    want_ctx = max(8192, roles.ROLES[spec.role]["ctx"] if effort >= 2 else 16384, int(need * 1.4) + 8192)
    if minfo.get("max_ctx"):
        want_ctx = min(want_ctx, int(minfo["max_ctx"]))
    want_ctx = (want_ctx + 1023) // 1024 * 1024
    prep = await hardware.prepare(decision["provider"], minfo, want_ctx)
    ctx_tokens = prep["ctx"]
    if need > ctx_tokens * 0.9:
        await emit("warning", {"agent": spec.id, "text": f"the request is about {need:,} tokens but only {ctx_tokens:,} fit in memory now; older parts are compressed"})
    if prep["notes"] or prep.get("plan"):
        await emit("hardware", {"agent": spec.id, "ctx": ctx_tokens, "need": need, "notes": prep["notes"], "plan": prep.get("plan")})
    think = spec.think if spec.think is not None else effort >= 3
    opts = {"num_ctx": ctx_tokens, "temperature": 0.1 if spec.write else 0.2, "think": bool(think and "thinking" in (minfo.get("caps") or []))}
    totals = {"prompt_tokens": 0, "completion_tokens": 0, "calls": 0}
    text, nudged, asked_answer, verify_runs, verified, verify_out, stopped = "", False, False, 0, None, "", None
    rounds_max = max_rounds or spec.max_rounds
    oom_retried = False
    rnd = 0
    while rnd < rounds_max:
        rnd += 1
        if control:
            control()
        if memory.estimate_tokens(msgs) > ctx_tokens * 0.72:
            msgs, rep = await memory.compress(msgs, prov, decision["model"], options={"num_ctx": ctx_tokens})
            await emit("compressed", {"agent": spec.id, **rep, "ctx": ctx_tokens})
        text, thinking, calls, err, oom, stats = "", 0, [], None, False, {}
        async with hardware.lock_for(decision["provider"]):
            for attempt in range(3):
                async for ev in prov.chat(decision["model"], msgs, schemas if rnd < rounds_max else None, opts):
                    if ev["type"] == "token":
                        text += ev["text"]
                        await emit("token", {"agent": spec.id, "text": ev["text"]})
                    elif ev["type"] == "thinking":
                        thinking += len(ev["text"])
                        await emit("thinking", {"agent": spec.id, "text": ev["text"]})
                    elif ev["type"] == "tool_calls":
                        calls += ev["calls"]
                    elif ev["type"] == "done":
                        stats = ev["stats"]
                    elif ev["type"] == "error":
                        err, oom = ev["error"], ev.get("oom", False)
                if not err or oom or "answered 4" in err:
                    break
                await emit("retry", {"agent": spec.id, "error": err[:300], "attempt": attempt + 1})
                await asyncio.sleep(2 * (attempt + 1))
                text, calls = "", []
        totals["prompt_tokens"] += int(stats.get("prompt_tokens") or 0)
        totals["completion_tokens"] += int(stats.get("completion_tokens") or 0)
        if stats:
            await emit("usage", {"agent": spec.id, "prompt_tokens": stats.get("prompt_tokens"), "completion_tokens": stats.get("completion_tokens"),
                                 "tokens_per_s": stats.get("tokens_per_s"), "ctx": ctx_tokens, "model": mk})
        if err:
            if oom and not oom_retried:
                oom_retried = True
                ctx_tokens, note = await hardware.recover_oom(decision["provider"], minfo, ctx_tokens)
                opts["num_ctx"] = ctx_tokens
                await emit("oom", {"agent": spec.id, "text": note})
                rnd -= 1
                continue
            return {"ok": False, "text": text, "error": err, "model": mk, "decision": decision, "rounds": rnd, "changed": tctx.changed,
                    "diffs": tctx.diffs, "verified": verified, "verify_output": verify_out, "stats": {**totals, "seconds": round(time.time() - t0, 1)},
                    "stopped": "error", "messages": _compact_for_checkpoint(msgs)}
        if calls:
            msgs.append({"role": "assistant", "content": text, "tool_calls": calls})
            for c in calls:
                totals["calls"] += 1
                if control:
                    control()
                if c["name"] in local_reg:   # MCP tools of this run
                    T.REGISTRY[c["name"]] = local_reg[c["name"]]
                try:
                    res = await T.execute(tctx, c["name"], c.get("arguments"))
                finally:
                    if c["name"] in local_reg:
                        T.REGISTRY.pop(c["name"], None)
                if c["name"] in ("verify", "unity_compile") and "verified" in res:
                    verified, verify_out = res.get("verified"), res.get("output") or res.get("text", "")[-4000:]
                    verify_runs += 1
                msgs.append({"role": "tool", "name": c["name"], "tool_call_id": c["id"], "content": (res.get("text") or "")[:20000]})
            if checkpoint:
                checkpoint(_compact_for_checkpoint(msgs), {"changed": tctx.changed, "stamp": tctx.stamp})
            continue
        # ---- no tool calls: the agent wants to finish
        if not text.strip() and not asked_answer:
            asked_answer = True
            opts["think"] = False
            msgs.append({"role": "user", "content": "Write your final answer now as normal text (not inside your reasoning)."})
            continue
        if spec.write and not tctx.changed and codeagent.CLAIM.search(text) and not nudged:
            nudged = True
            await emit("nudge", {"agent": spec.id, "text": "the reply described a change but no file was changed"})
            msgs += [{"role": "assistant", "content": text},
                     {"role": "user", "content": "You described a change but called no editing tool, so nothing changed. Make the change now with the tools, "
                                                 "or say clearly that you did not change anything."}]
            continue
        if spec.verify_after_write and tctx.changed and tctx.state.get("dirty") and verify_runs < 3 and root:
            vname = "unity_compile" if codeagent.is_unity(root) else "verify"
            await emit("auto_verify", {"agent": spec.id, "tool": vname})
            res = await T.execute(tctx, vname, {})
            verify_runs += 1
            if "verified" in res:
                verified, verify_out = res.get("verified"), res.get("output") or res.get("text", "")[-4000:]
            tctx.state["dirty"] = False
            if res.get("verified") is False:
                msgs += [{"role": "assistant", "content": text},
                         {"role": "user", "content": f"Verification FAILED (run {verify_runs} of 3). Real output:\n{(res.get('text') or '')[-6000:]}\n\n"
                                                     + ("Fix the errors your changes caused (read the files first), then stop; it is verified again."
                                                        if verify_runs < 3 else "Do not change more files. Write the final answer: what you changed, that "
                                                        "verification FAILED with these errors, and what is left to fix.")}]
                if verify_runs < 3:
                    tctx.state["dirty"] = True
                continue
            if res.get("verified") is True:
                msgs += [{"role": "assistant", "content": text}, {"role": "user", "content": f"Verification passed ({res.get('summary')}). "
                                                                                              "Now give your final answer including that result."}]
                continue
        stopped = "finished"
        break
    else:
        stopped = "max_rounds"
    msgs.append({"role": "assistant", "content": text})
    if checkpoint:
        checkpoint(_compact_for_checkpoint(msgs), {"changed": tctx.changed, "stamp": tctx.stamp, "final": True})
    return {"ok": stopped == "finished", "text": text.strip(), "model": mk, "decision": decision, "rounds": rnd, "changed": tctx.changed, "diffs": tctx.diffs,
            "verified": verified, "verify_output": verify_out, "stats": {**totals, "seconds": round(time.time() - t0, 1)}, "stopped": stopped,
            "undo": tctx.stamp if tctx.changed else None, "messages": _compact_for_checkpoint(msgs), "policy": pol, "allow": tctx.allow}


def parse_json_block(text: str) -> dict | None:
    """The last ```json block (or the last {...} object) of a reply."""
    import re
    blocks = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text or "", re.S)
    cands = blocks[::-1] or []
    if not cands:
        m = re.search(r"(\{.*\})", text or "", re.S)
        cands = [m.group(1)] if m else []
    for c in cands:
        try:
            return json.loads(c)
        except ValueError:
            continue
    return None
