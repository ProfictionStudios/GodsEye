"""NOCA bridge (app/noca.py) without WSL: status parsing, task text quoting, ids, approvals never pre-approved."""
import json
import shlex

import pytest

from app import noca


def _status_out(gw="connected", healthy=True, sb_state="ready", vms=(), linked="", services="active active"):
    sb = {"name": "godseye", "state": sb_state}
    if linked:
        sb["linked_vm"] = linked
    parts = [json.dumps({"status": gw}), "Router starting...\n" + json.dumps({"healthy": healthy}),
             json.dumps({"sandboxes": [sb]}), json.dumps({"vms": [{"name": v} for v in vms]}),
             json.dumps({"routes": [{"alias": "noca/general", "provider": "ollama", "model": "gemma4:x"}]}), services, "noca 0.0.2 (commit: x)"]
    return "\n@@NOCA@@\n".join(parts) + "\n"


@pytest.fixture
def fake(monkeypatch, tmp_path):
    calls = []
    out = {"text": ""}

    def run(script, timeout=90):
        calls.append(script)
        return 0, out["text"], ""
    monkeypatch.setattr(noca, "run", run)
    monkeypatch.setattr(noca, "installed", lambda: True)
    monkeypatch.setattr(noca, "_store", lambda: tmp_path / "tasks.json")
    monkeypatch.setattr(noca, "vm_state", lambda: {"state": "Running"})
    monkeypatch.setattr(noca, "vm_start", lambda wait=240: calls.append("VM_START") or {"state": "Running"})
    return calls, out


def test_parse_json_skips_a_progress_line():
    assert noca.parse_json("Provisioning...\n{\"a\": [1, 2]}\ntrailing") == {"a": [1, 2]}
    assert noca.parse_json("[{\"x\": 1}]") == [{"x": 1}]
    with pytest.raises(ValueError):
        noca.parse_json("no json here")


def test_status_ready_only_with_gateway_router_sandbox_and_linked_vm(fake):
    calls, out = fake
    out["text"] = _status_out(vms=["noca-target"], linked="noca-target")
    s = noca.status()
    assert s["ready"] and s["problems"] == [] and s["linked_vm"] == "noca-target" and s["version"].startswith("noca 0.0.2")
    assert s["routes"][0]["model"] == "gemma4:x" and s["services"] == {"ollama-bridge": "active", "noca-router": "active"}
    out["text"] = _status_out()                                          # today's state: no VM yet
    s = noca.status()
    assert not s["ready"] and any("no target desktop" in p for p in s["problems"])
    out["text"] = _status_out(gw="disconnected", healthy=False, sb_state="error", vms=["v"], services="active failed")
    p = " | ".join(noca.status()["problems"])
    assert "gateway" in p and "router" in p and "sandbox is error" in p and "not linked" in p and "failed" in p


def test_status_when_not_installed(monkeypatch):
    monkeypatch.setattr(noca, "installed", lambda: False)
    s = noca.status()
    assert s == {**s, "installed": False, "ready": False} and "not set up" in s["problems"][0]


def test_task_text_is_shell_quoted_and_never_pre_approved(fake):
    calls, out = fake
    q = 'Open "Files"; rm -rf ~ && echo $HOME `id`'
    r = noca.start_task(q)
    assert calls[-2] == "VM_START"                                       # the VM (and its controllers) come up first
    cmd = calls[-1]
    assert f"--query {shlex.quote(q)}" in cmd and "--approve-tools" not in cmd
    assert shlex.split(cmd.strip())[-1] == q                             # bash gets the text back exactly, as one argument
    assert noca.TASK_ID.match(r["task_id"]) and noca.task_list()[0]["query"] == q
    with pytest.raises(noca.NocaError):
        noca.start_task("   ")
    with pytest.raises(noca.NocaError):
        noca.start_task("x" * 5000)


def test_ids_and_answers_are_checked(fake):
    calls, out = fake
    for bad in ("../x", "A B", "", "x;rm"):
        with pytest.raises(noca.NocaError):
            noca.task_state(bad)
    with pytest.raises(noca.NocaError):
        noca.respond("ge-1-2", "req 1", "approve")                       # request id with a space
    with pytest.raises(noca.NocaError):
        noca.respond("ge-1-2", "req1", "allow")                          # only approve / deny
    with pytest.raises(noca.NocaError):
        noca.respond("ge-1-2", "req1")                                   # neither a decision nor an answer
    noca.respond("ge-1-2", "req1", message="use the second window; it's fine")
    assert "--message 'use the second window; it'\"'\"'s fine'" in calls[-2] and "--decision" not in calls[-2]
    noca.respond("ge-1-2", "req1", "deny")
    assert "--decision deny" in calls[-2]


def test_task_state_reads_events_and_pending_requests(fake):
    calls, out = fake
    out["text"] = "\n@@NOCA@@\n".join([json.dumps({"state": "waiting_for_input"}),
                                       json.dumps({"events": [{"seq": 4, "type": "plan", "message": "open Files"}]}),
                                       json.dumps({"requests": [{"request_id": "r1", "tool": "computer.click"}]})])
    t = noca.task_state("ge-1-2", after=3)
    assert "--after 3" in calls[-1] and t["state"] == "waiting_for_input" and t["events"][0]["seq"] == 4
    assert t["pending"][0]["request_id"] == "r1" and t["result"] is None


def test_answer_event_lines_and_questions_from_a_real_shape(fake):
    """The shapes NOCA 0.0.2 really returned on 24 Dec 2026 (first task on the VM)."""
    calls, out = fake
    ev = [{"seq": 74, "kind": "audit", "data": {"event": "model_response", "phase": "executor", "response": {"parts": [
              {"content": "Let me capture a screenshot."}, {"tool_name": "computer", "args": {"action": "screenshot"}}]}}},
          {"seq": 76, "kind": "audit", "data": {"event": "tool_finished", "tool": "computer", "arguments": {"action": "screenshot"}}},
          {"seq": 56, "kind": "request_queued", "data": {"kind": "input", "request_id": "request-1"}}]
    fb = [{"id": "request-1", "kind": "input", "payload": {"question": "A target service is unavailable.", "request_id": "request-1"},
           "request_id": "request-1", "status": "pending"}]
    out["text"] = "\n@@NOCA@@\n".join([json.dumps({"state": "awaiting_feedback"}), json.dumps({"events": ev}), json.dumps(fb)])
    t = noca.task_state("ge-20261224-033547-fd35")
    lines = [e["summary"] for e in t["events"]]
    assert lines[0].startswith("executor: Let me capture") and '-> computer {"action": "screenshot"}' in lines[0]
    assert lines[1].startswith("tool finished: computer") and lines[2] == "waiting for you: input"
    assert t["pending"][0]["question"] == "A target service is unavailable." and t["answer"] is None


def test_vm_state_explains_the_missing_group_and_the_idle_rule(monkeypatch):
    monkeypatch.setattr(noca, "_ps", lambda cmd, timeout=60: (1, "Get-VM : You do not have the required permission to complete this task."))
    st = noca.vm_state()
    assert st["state"] is None and "sign out of Windows and back in once" in st["error"]
    monkeypatch.setattr(noca, "_ps", lambda cmd, timeout=60: (0, "Off"))
    assert noca.vm_state() == {"state": "Off"}
    started = []
    monkeypatch.setattr(noca, "_ps", lambda cmd, timeout=60: (1, "Get-VM : You do not have the required permission"))
    monkeypatch.setattr(noca, "run", lambda script, timeout=90: (1, "", "no route"))
    with pytest.raises(noca.NocaError, match="cannot start it"):
        noca.vm_start(wait=1)                                            # no group yet and no answer: a clear error
    assert not started


def test_status_says_when_the_vm_is_off(fake, monkeypatch):
    calls, out = fake
    out["text"] = _status_out(vms=["noca-target"], linked="noca-target")
    monkeypatch.setattr(noca, "vm_state", lambda: {"state": "Off"})
    s = noca.status()
    assert s["ready"] and any("starts with the next task" in n for n in s["notes"]) and s["vm"] == {"state": "Off"}
