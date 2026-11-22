"""The orchestrator's whole life cycle with a scripted provider (no GPU): understand -> plan -> execute -> verify (independent QA) ->
correct -> deliver, approvals, persistence, resume after a restart, tool validation, memory and retrieval."""
import asyncio
import json

import pytest


@pytest.fixture
def mem_settings(monkeypatch):
    from app import config as C
    store = {"core": {"auto_resume": True}, "ai_manager": {}, "internet": False, "code_prefs": {}}
    monkeypatch.setattr(C, "get_settings", lambda: dict(store))
    monkeypatch.setattr(C, "save_settings", lambda patch: store.update(patch) or dict(store))
    return store


class Fake:
    """A provider whose replies come from a script: script(model, messages, tools) -> reply dict {"text", "calls"}."""
    kind, local, base_url, name = "fake", True, "fake://", "Fake"

    def __init__(self, pid, script):
        self.id, self.script, self.seen = pid, script, []

    def public(self):
        return {"id": self.id, "name": self.name, "kind": self.kind, "local": True, "url": ""}

    async def health(self):
        return {"ok": True}

    async def loaded(self):
        return []

    async def chat(self, model, messages, tools=None, options=None):
        self.seen.append((model, [dict(m) for m in messages], [t["function"]["name"] for t in tools or []]))
        r = self.script(model, messages, tools)
        if r.get("text"):
            yield {"type": "token", "text": r["text"]}
        if r.get("calls"):
            yield {"type": "tool_calls", "calls": [{"id": f"c{i}", "name": n, "arguments": a} for i, (n, a) in enumerate(r["calls"])]}
        yield {"type": "done", "stats": {"prompt_tokens": 10, "completion_tokens": 5}}


def _models():
    def M(key, pb):
        pid, mid = key.split("/")
        return {"key": key, "provider": pid, "id": mid, "caps": ["tools", "thinking", "vision"], "param_b": pb, "moe": False, "bench": None,
                "gpu_ctx_max": None, "vram_need_gb": None, "enabled": True, "embedding": False}
    return [M("fake/exec", 30), M("fake/check", 20)]


@pytest.fixture
def fake(monkeypatch, mem_settings):
    from app.core import providers as P, registry, orchestrator as O
    models = _models()

    async def refresh(max_age=15.0):
        return {"models": models, "providers": {}, "errors": {}}
    monkeypatch.setattr(registry, "refresh", refresh)
    monkeypatch.setattr(O, "_slots", asyncio.Semaphore(1))

    def install(script):
        p = Fake("fake", script)
        P.EXTRA["fake"] = p
        return p
    yield install
    P.EXTRA.pop("fake", None)


def last_user(messages):
    return next(m["content"] for m in reversed(messages) if m["role"] == "user")


def run_task(request, options, answer: str | None = None, seen: list | None = None):
    """answer: what the 'user' says to every approval the task asks for (None: there must be none)."""
    from app.core import orchestrator as O, store

    async def go():
        t = store.create_task(request, options)
        runner = asyncio.create_task(O.run(t["id"]))
        while not runner.done():
            for a in store.pending_approvals(t["id"]):
                assert answer, f"unexpected approval: {a['kind']} {a['detail']}"
                if seen is not None:
                    seen.append(a)
                O.decide(a["id"], answer)
            await asyncio.sleep(0.02)
        await runner
        return t["id"]
    return asyncio.run(go())


def test_simple_question(fake):
    from app.core import store

    def script(model, msgs, tools):
        sysm = msgs[0]["content"]
        if "Read the user's request" in sysm:
            return {"text": json.dumps({"complexity": "simple", "agent": "main", "requirements": ["say what 2+2 is"], "summary": "arithmetic"})}
        return {"text": "2 + 2 = 4."}
    fake(script)
    tid = run_task("What is 2+2?", {})
    t = store.get_task(tid)
    assert t["status"] == "done" and t["result"]["answer"] == "2 + 2 = 4." and t["result"]["verification"] == "unverified"
    types = [e["type"] for e in store.events(tid)]
    for want in ("understood", "context", "plan", "model", "step", "result"):
        assert want in types, want
    st = store.steps(tid)
    assert len(st) == 1 and st[0]["agent"] == "main" and st[0]["evidence"]["model"] == "fake/exec"


def test_coding_task_independent_qa_and_correction(fake, project, mem_settings, agent):
    from app.core import store
    mem_settings["code_recent"] = [str(project)]   # agents only reach folders opened in the Code tab
    (project / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    qa_calls = {"n": 0}

    def script(model, msgs, tools):
        sysm = msgs[0]["content"]
        if "Read the user's request" in sysm:
            return {"text": json.dumps({"complexity": "simple", "agent": "coding", "requirements": ["add() returns a + b"], "summary": "fix add"})}
        if "Quality assurance" in sysm:
            assert model == "check"                                   # never the model that did the work
            qa_calls["n"] += 1
            if qa_calls["n"] == 1:
                return {"text": '```json\n{"verdict": "fail", "defects": ["the docstring is missing"], "missing": []}\n```'}
            return {"text": '```json\n{"verdict": "pass", "requirements": [{"text": "add() returns a + b", "met": true, "evidence": "read calc.py"}]}\n```'}
        tool_msgs = [m for m in msgs if m["role"] == "tool"]
        if not tool_msgs:
            return {"calls": [("read_file", {"path": "calc.py"})]}
        if len(tool_msgs) == 1:
            return {"calls": [("edit_file", {"path": "calc.py", "old_text": "    return a - b", "new_text": '    """Sum."""\n    return a + b'})]}
        return {"text": "Changed calc.py: add() now returns a + b."}
    p = fake(script)
    asked = []
    tid = run_task("Fix add() in calc.py so it adds.", {"root": str(project), "edit": True}, answer="once", seen=asked)
    t = store.get_task(tid)
    s = store.steps(tid)[0]
    assert all(a["kind"] == "command" for a in asked)    # edit was allowed up front; only the project's verify command was asked
    assert (project / "calc.py").read_text(encoding="utf-8").count("return a + b") == 1
    assert s["attempts"] == 2 and s["status"] == "done" and s["verdict"]["verdict"] == "pass" and not s["verdict"]["self_review"]
    assert t["status"] == "done" and t["result"]["verification"] == "pass"
    second = [x for x in p.seen if "Quality assurance" not in x[1][0]["content"] and "the docstring is missing" in last_user(x[1][:2])]
    assert second, "the second attempt must receive the QA defects"
    calls = store.tool_calls(tid)
    assert any(c["tool"] == "edit_file" and c["ok"] for c in calls) and s["evidence"]["undo"]


def test_edit_needs_approval_and_deny_is_respected(fake, project, mem_settings, agent):
    from app.core import orchestrator as O, store
    mem_settings["code_recent"] = [str(project)]
    (project / "a.txt").write_text("one\n", encoding="utf-8")

    def script(model, msgs, tools):
        sysm = msgs[0]["content"]
        if "Read the user's request" in sysm:
            return {"text": json.dumps({"complexity": "simple", "agent": "coding", "requirements": ["change a.txt"]})}
        if "Quality assurance" in sysm:
            return {"text": '```json\n{"verdict": "fail", "defects": ["nothing changed"]}\n```'}
        tm = [m for m in msgs if m["role"] == "tool"]
        if not tm:
            return {"calls": [("read_file", {"path": "a.txt"})]}
        if len(tm) == 1:
            return {"calls": [("write_file", {"path": "a.txt", "content": "two\n"})]}
        return {"text": "I could not change a.txt because editing was declined."}
    fake(script)

    async def go():
        t = store.create_task("Change a.txt to two", {"root": str(project), "edit": False, "verify": False})
        runner = asyncio.create_task(O.run(t["id"]))
        for _ in range(200):
            pend = store.pending_approvals(t["id"])
            if pend:
                assert pend[0]["kind"] == "edit"
                assert O.decide(pend[0]["id"], "deny")
                break
            await asyncio.sleep(0.02)
        await runner
        return t["id"]
    tid = asyncio.run(go())
    assert (project / "a.txt").read_text(encoding="utf-8") == "one\n"
    assert any(c["tool"] == "write_file" and c["decision"] == "deny" for c in store.tool_calls(tid))
    assert [e for e in store.events(tid) if e["type"] == "approval"]


def test_complex_task_plan_dependencies_and_final_check(fake):
    from app.core import store

    def script(model, msgs, tools):
        sysm, u = msgs[0]["content"], last_user(msgs)
        if "Read the user's request" in sysm:
            return {"text": json.dumps({"complexity": "complex", "agent": "main", "requirements": ["compare A and B", "recommend one"]})}
        if "Make an execution plan" in u:
            return {"text": '```json\n{"steps": [{"title": "Research A and B", "agent": "research", "goal": "Find facts on A and B", "acceptance": "facts with sources"},'
                            '{"title": "Recommend", "agent": "reasoning", "goal": "Recommend A or B", "acceptance": "a recommendation", "depends_on": [0]}]}\n```'}
        if "Quality assurance" in sysm:
            return {"text": '```json\n{"verdict": "pass"}\n```'}
        if "Write the final report" in u:
            return {"text": "## Result\nUse A."}
        if "Step 2" in u:
            assert "A is faster" in u          # the result of the step it depends on is passed on
            return {"text": "Recommend A because it is faster."}
        return {"text": "A is faster; B is cheaper. Sources: doc.md"}
    fake(script)
    tid = run_task("Compare A and B and recommend one.", {})
    t = store.get_task(tid)
    st = store.steps(tid)
    assert [s["agent"] for s in st] == ["research", "reasoning"] and st[1]["depends"] == [0]
    assert all(s["status"] == "done" for s in st)
    assert t["result"]["answer"].startswith("## Result") and t["result"]["final_verdict"]["verdict"] == "pass" and t["status"] == "done"


def test_failed_step_skips_dependants_and_task_is_incomplete(fake):
    from app.core import store

    def script(model, msgs, tools):
        sysm, u = msgs[0]["content"], last_user(msgs)
        if "Read the user's request" in sysm:
            return {"text": json.dumps({"complexity": "complex", "agent": "main", "requirements": ["x"]})}
        if "Make an execution plan" in u:
            return {"text": '```json\n{"steps": [{"title": "one", "agent": "main", "goal": "g1"}, {"title": "two", "agent": "main", "goal": "g2", "depends_on": [0]}]}\n```'}
        if "Quality assurance" in sysm:
            return {"text": '```json\n{"verdict": "fail", "defects": ["wrong"]}\n```'}
        if "Write the final report" in u:
            return {"text": "## Result\nNot done."}
        return {"text": "attempt"}
    fake(script)
    tid = run_task("Do x in two steps", {})
    st = store.steps(tid)
    assert st[0]["status"] == "failed" and st[0]["attempts"] == 2 and st[1]["status"] == "skipped"
    assert store.get_task(tid)["status"] == "incomplete"


def test_restart_resumes_from_checkpoint(fake):
    from app.core import orchestrator as O, store

    def script(model, msgs, tools):
        if any("interrupted and is resuming" in (m.get("content") or "") for m in msgs):
            assert any("FOUND-IT" in (m.get("content") or "") for m in msgs)   # the checkpointed work is still there
            return {"text": "Finished after the restart."}
        raise AssertionError("must resume, not start over: " + last_user(msgs)[:80])
    fake(script)
    t = store.create_task("long job", {"verify": False})
    store.update_task(t["id"], status="running", requirements=["finish"], plan={"understanding": {"complexity": "simple", "agent": "main"}, "steps": []},
                      context={"text": "", "sources": []})
    s = store.add_step(t["id"], 0, "long job", "main", "long job", "")
    store.update_step(s["id"], status="running", attempts=1, checkpoint={"messages": [
        {"role": "system", "content": "old"}, {"role": "user", "content": "long job"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c0", "name": "memory_search", "arguments": {"query": "x"}}]},
        {"role": "tool", "name": "memory_search", "tool_call_id": "c0", "content": "FOUND-IT"}]})

    async def go():
        ids = O.recover_after_restart()
        assert ids == [t["id"]]
        while O.TASKS:
            await asyncio.sleep(0.02)
    asyncio.run(go())
    tt = store.get_task(t["id"])
    assert tt["status"] == "done" and tt["result"]["answer"] == "Finished after the restart."
    assert [e for e in store.events(t["id"]) if e["type"] == "interrupted"]


def _asking_script(project_file="a.txt"):
    def script(model, msgs, tools):
        sysm = msgs[0]["content"]
        if "Read the user's request" in sysm:
            return {"text": json.dumps({"complexity": "simple", "agent": "coding", "requirements": ["run the tests"]})}
        if any("interrupted and is resuming" in (m.get("content") or "") for m in msgs) or any(m["role"] == "tool" for m in msgs):
            return {"text": "Done: ran the tests."}
        return {"calls": [("run_command", {"command": "python -m unittest"})]}
    return script


def test_pause_while_a_question_is_open_then_resume(fake, project, mem_settings):
    from app.core import orchestrator as O, store
    mem_settings["code_recent"] = [str(project)]
    fake(_asking_script())

    async def go():
        t = store.create_task("Run the tests", {"root": str(project), "verify": False})
        O.start(t["id"])
        for _ in range(300):
            if store.pending_approvals(t["id"]):
                break
            await asyncio.sleep(0.02)
        assert store.pending_approvals(t["id"]), "the command must ask first"
        assert O.pause(t["id"])
        while t["id"] in O.TASKS:
            await asyncio.sleep(0.05)
        assert store.get_task(t["id"])["status"] == "paused" and not store.pending_approvals(t["id"])
        assert O.resume(t["id"])                       # on the event loop: works
        for _ in range(300):
            p = store.pending_approvals(t["id"])
            if p:
                O.decide(p[0]["id"], "once")           # asked again after Resume
                break
            await asyncio.sleep(0.02)
        while t["id"] in O.TASKS:
            await asyncio.sleep(0.05)
        return t["id"]
    tid = asyncio.run(go())
    assert store.get_task(tid)["status"] == "done"


def test_resume_off_the_event_loop_changes_nothing(fake, mem_settings):
    from app.core import orchestrator as O, store
    t = store.create_task("x", {})
    store.update_task(t["id"], status="paused")
    with pytest.raises(RuntimeError):
        O.resume(t["id"])                              # no running loop (a sync route): must not leave the task 'queued'
    assert store.get_task(t["id"])["status"] == "paused"


def test_cancel_of_a_queued_task_is_kept_and_unanswered_questions_time_out(fake, project, mem_settings):
    from app.core import orchestrator as O, store
    mem_settings["code_recent"] = [str(project)]
    mem_settings["core"]["approval_timeout_min"] = 0.02            # 1.2 s
    fake(_asking_script())

    async def go():
        a = store.create_task("Run the tests", {"root": str(project), "verify": False})
        b = store.create_task("Run the tests again", {"root": str(project), "verify": False})
        O.start(a["id"])
        await asyncio.sleep(0.1)
        O.start(b["id"])                               # waits for the slot
        await asyncio.sleep(0.1)
        assert O.cancel(b["id"])
        while a["id"] in O.TASKS or b["id"] in O.TASKS:
            await asyncio.sleep(0.05)
        return a["id"], b["id"]
    a, b = asyncio.run(go())
    assert store.get_task(b)["status"] == "cancelled" and not store.tool_calls(b)
    ta = store.get_task(a)
    assert ta["status"] == "done"                      # the unanswered question was refused after the timeout and the task went on
    assert any(c["tool"] == "run_command" and c["decision"] == "deny" for c in store.tool_calls(a))
    assert any(e["type"] == "warning" and "within" in e["data"]["text"] for e in store.events(a))


def test_unknown_tool_and_bad_arguments_are_reported_not_run(fake, project):
    from app.core import tools as T

    async def go():
        async def emit(*a):
            pass

        async def approve(*a):
            return "deny"
        ctx = T.ToolContext("t", None, "coding", project, {"edit": True, "web": False}, approve, emit)
        r1 = await T.execute(ctx, "rm_rf_everything", {})
        r2 = await T.execute(ctx, "read_file", {"start_line": "x"})
        r3 = await T.execute(ctx, "web_search", {"query": "x"})
        return r1, r2, r3
    r1, r2, r3 = asyncio.run(go())
    assert not r1["ok"] and "Unknown tool" in r1["text"]
    assert not r2["ok"] and "missing required argument 'path'" in r2["text"] and "start_line" in r2["text"]
    assert not r3["ok"] and "Web access is off" in r3["text"]


def test_validate_coerces_model_arguments():
    from app.core.tools import validate
    sch = {"type": "object", "properties": {"n": {"type": "integer"}, "f": {"type": "number"}, "b": {"type": "boolean"}, "l": {"type": "array"},
                                            "e": {"type": "string", "enum": ["a", "b"]}}, "required": ["n"]}
    a, e = validate(sch, {"n": "5", "f": "1.5", "b": "true", "l": "[1, 2]", "e": "a"})
    assert not e and a == {"n": 5, "f": 1.5, "b": True, "l": [1, 2], "e": "a"}
    _, e = validate(sch, {"n": 1, "e": "c"})
    assert e and "one of" in e[0]
    _, e = validate(sch, {"_raw": "{broken"})
    assert e and "not valid JSON" in e[0]


def test_memory_notes_index_and_search(fake, project, tmp_path):
    from app.core import memory
    (project / "src").mkdir()
    (project / "src" / "player.cs").write_text("public class PlayerController {\n  void Jump() { velocity.y = jumpForce; }\n}\n", encoding="utf-8")
    (project / "README.md").write_text("# Game\n\nThe jump uses jumpForce from the inspector.\n", encoding="utf-8")
    (project / "node_modules").mkdir()
    (project / "node_modules" / "x.js").write_text("jumpForce", encoding="utf-8")
    r = memory.index_project(str(project))
    assert r["files"] == 2 and r["chunks"] >= 2
    memory.save_note("We decided to keep jumpForce at 7 for the demo.", root=str(project), kind="decision")
    hits = asyncio.run(memory.search("where is jumpForce used in PlayerController", root=str(project), kinds=["file", "doc", "decision"]))
    srcs = [h["source"] for h in hits]
    assert "src/player.cs" in srcs and "README.md" in srcs and any(h["kind"] == "decision" for h in hits)
    assert not any("node_modules" in s for s in srcs)
    again = memory.index_project(str(project))          # unchanged files are not re-chunked
    assert again["new_chunks"] == 0
    (project / "README.md").unlink()
    assert memory.index_project(str(project))["removed_files"] == 1
    q = memory.fts_query('drop table; "x" OR y')     # every word quoted: user text cannot break the FTS5 syntax
    assert q.startswith('"drop" OR "table"') and all(p.startswith('"') and p.endswith('"') for p in q.split(" OR "))
    asyncio.run(memory.search('weird ) syntax " NEAR( * -', root=str(project)))


def test_compression_keeps_newest_messages_and_tool_pairs(fake):
    from app.core import memory, providers as P

    def script(model, msgs, tools):
        return {"text": "- read a.py\n- changed b.py"}
    p = fake(script)
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "goal"}]
    for i in range(12):
        msgs += [{"role": "assistant", "content": "", "tool_calls": [{"id": f"c{i}", "name": "read_file", "arguments": {}}]},
                 {"role": "tool", "name": "read_file", "tool_call_id": f"c{i}", "content": "x" * 1000}]
    out, rep = asyncio.run(memory.compress(msgs, p, "exec", keep_recent=4))
    assert rep["compressed"] > 0 and out[0]["content"] == "s" and out[1]["content"] == "goal" and "changed b.py" in out[2]["content"]
    assert out[3]["role"] == "assistant" and out[-1]["role"] == "tool"     # never starts with an orphan tool result
