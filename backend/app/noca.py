"""NVIDIA NOCA (github.com/NVIDIA/NOCA, Apache-2.0, v0.0.2): a computer-use agent that plans, then clicks, types and runs commands on
a SEPARATE Ubuntu desktop (never this PC's own desktop). Set up on 23 Dec 2026 (D:\\GodsEyeTools\\noca\\scripts):
  - WSL distro "noca" (Ubuntu 26.04, user noca): Docker, NOCA's gateway (OpenShell) and model router (127.0.0.1:8090, user services)
  - sandbox "godseye": the agent runs in it, isolated (Landlock, seccomp, egress allowlist); tool calls that change the target wait
    for the user's approval
  - models: the router sends both NOCA roles (planning, general / screenshots) to Ollama's qwen3.8:27b on this PC, with NOCA's
    compatibility settings for it (0-1000 click grid, JSON repair, simplified planner schema; gemma4 failed NOCA's planner schema
    three times), through the ollama-bridge user service (WSL runs in NAT mode without localhost forwarding: with it, WSL's own
    seccomp filter breaks OpenShell's sandbox)
  - target: the Hyper-V VM "noca-target" (Ubuntu 24.04 desktop, installed unattended), registered with `noca vm add` at
    172.17.0.1:2222 (bridges in WSL; not 127.0.0.1, which inside the sandbox's own network namespace is the sandbox itself)
First real task, 24 Dec 2026: "describe the desktop" completed (plan, screenshot, image analysis, self-check), matching the VM.
The VM is started on demand (the user's choice, 24 Dec 2026): God's Eye starts it with Hyper-V when a task starts (the user's
account is in "Hyper-V Administrators"), starts NOCA's controllers on it (they do not start at boot), and shuts it down after
IDLE_STOP seconds without a NOCA call if God's Eye started it. The bridges find the VM's IP from its static MAC (Hyper-V's Default
Switch changes its address range at every Windows start).
God's Eye talks to it through `wsl.exe -d noca` (a bash script on stdin: the task text never goes through Windows command-line
quoting). WSL stops a distro about 45 s after its last process; while NOCA is in use God's Eye keeps it awake with one idle process,
ended after IDLE_STOP seconds without a NOCA call. Approvals are the user's: God's Eye never pre-approves tools.
"""
from __future__ import annotations

import json
import re
import secrets
import shlex
import subprocess
import threading
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from . import config as C

DISTRO = "noca"
SANDBOX = "godseye"
VM = "noca-target"
SETUP_DIR = Path(r"D:\GodsEyeTools\noca")
IDLE_STOP = 15 * 60
NO_WINDOW = 0x08000000
PRE = 'export PATH="$HOME/.local/bin:$PATH" DOCKER_HOST="unix:///var/run/docker.sock"\n'
TASK_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{2,63}$")
_lock = threading.Lock()
_keep: subprocess.Popen | None = None
_last_use = 0.0
_vm_started_by_us = False


class NocaError(RuntimeError):
    pass


def _store() -> Path:
    d = C.DATA_ROOT / "noca"
    d.mkdir(parents=True, exist_ok=True)
    return d / "tasks.json"


def _tasks() -> dict:
    try:
        return json.loads(_store().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_task(tid: str, rec: dict) -> None:
    with _lock:
        t = _tasks()
        t[tid] = {**t.get(tid, {}), **rec}
        _store().write_text(json.dumps(t, indent=1), encoding="utf-8")


def installed() -> bool:
    """The WSL distro exists (wsl.exe -l -q answers in UTF-16)."""
    try:
        p = subprocess.run(["wsl.exe", "-l", "-q"], capture_output=True, timeout=20, creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return False
    names = p.stdout.decode("utf-16-le", "replace").replace("\x00", "").split()
    return DISTRO in names


def run(script: str, timeout: int = 90) -> tuple[int, str, str]:
    """One bash script in the noca distro, fed on stdin. Returns (exit code, stdout, stderr)."""
    keep_awake()
    try:
        # bytes, not text: in text mode Windows turns "\n" into "\r\n" and bash then sees "$'\r'" commands
        p = subprocess.run(["wsl.exe", "-d", DISTRO, "--exec", "bash", "-s"], input=(PRE + script).replace("\r\n", "\n").encode("utf-8"),
                           capture_output=True, timeout=timeout, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired as e:
        raise NocaError(f"NOCA did not answer within {timeout} s") from e
    except OSError as e:
        raise NocaError(f"WSL could not be started: {e}") from e
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def parse_json(out: str):
    """The JSON document in a command's output (NOCA may print a progress line first)."""
    starts = [i for i in (out.find("{"), out.find("[")) if i >= 0]
    if not starts:
        raise ValueError("no JSON in the output")
    return json.JSONDecoder().raw_decode(out[min(starts):])[0]


def noca_json(args: str, timeout: int = 90):
    rc, out, err = run(f"noca {args} -o json\n", timeout)
    if rc != 0:
        raise NocaError(_clean(err or out) or f"noca {args.split()[0]} failed ({rc})")
    try:
        return parse_json(out)
    except ValueError:
        raise NocaError(_clean(out or err) or "NOCA gave no JSON answer")


def _clean(s: str) -> str:
    s = re.sub(r"\x1b\[[0-9;]*m", "", s or "")
    lines = [ln.strip(" │╰─▶×") for ln in s.strip().splitlines() if ln.strip()]
    return " ".join(lines)[-600:]


# ------------------------------------------------------------------ the VM (Hyper-V)
def _ps(cmd: str, timeout: int = 60) -> tuple[int, str]:
    p = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout, creationflags=NO_WINDOW)
    return p.returncode, (p.stdout + p.stderr).strip()


def vm_state() -> dict:
    """{"state": "Running" | "Off" | ..., "error": "..."}; without the Hyper-V Administrators group in effect Get-VM is refused."""
    try:
        rc, out = _ps(f"(Get-VM -Name '{VM}' -ErrorAction Stop).State", 30)
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"state": None, "error": str(e)}
    if rc == 0 and out:
        return {"state": out.splitlines()[-1].strip()}
    if "permission" in out.lower():
        return {"state": None, "error": "God's Eye may not manage the VM yet: sign out of Windows and back in once "
                                       "(your account was added to Hyper-V Administrators on 24 Dec 2026)"}
    return {"state": None, "error": _clean(out) or "Hyper-V did not answer"}


def vm_start(wait: int = 240) -> dict:
    """Start the VM if it is off, wait until NOCA reaches it over SSH, then make sure NOCA's controllers run on it."""
    global _vm_started_by_us
    st = vm_state()
    if st.get("error"):
        # Hyper-V cannot be asked (group not in effect yet): go on if the VM answers anyway (started by hand or still running)
        rc, out, err = run(f"noca vm test {VM} >/dev/null 2>&1 && echo SSH_OK\n", 60)
        if "SSH_OK" not in out:
            raise NocaError(f"the VM is not reachable and God's Eye cannot start it: {st['error']}")
        st = {"state": "Running"}
    if st.get("state") not in ("Running",):
        rc, out = _ps(f"Start-VM -Name '{VM}' -ErrorAction Stop", 120)
        if rc != 0:
            raise NocaError(f"Hyper-V could not start the VM: {_clean(out)}")
        _vm_started_by_us = True
    end = time.time() + wait
    while True:
        rc, out, err = run(f"noca vm test {VM} >/dev/null 2>&1 && echo SSH_OK\n", 60)
        if "SSH_OK" in out:
            break
        if time.time() > end:
            raise NocaError("the VM did not answer over SSH in time (it may still be starting; try again in a minute)")
        time.sleep(8)
    svc = noca_json(f"vm services status {VM}", 90)
    if not all(s.get("ready") for s in (svc.get("services") or [{}])):
        rc, out, err = run(f"noca vm services start {VM} >/dev/null 2>&1; noca vm services status {VM} -o json\n", 180)
        svc = _part(out)
    return {"state": "Running", "services": svc.get("services") if isinstance(svc, dict) else None,
            "started_by_god_s_eye": _vm_started_by_us}


def vm_stop() -> dict:
    global _vm_started_by_us
    rc, out = _ps(f"Stop-VM -Name '{VM}' -ErrorAction Stop", 180)   # a clean shutdown through Hyper-V's integration services
    if rc != 0:
        raise NocaError(f"Hyper-V could not shut the VM down: {_clean(out)}")
    _vm_started_by_us = False
    return {"state": "Off"}


# ------------------------------------------------------------------ keeping WSL awake while NOCA is used
def keep_awake() -> None:
    global _keep, _last_use
    _last_use = time.time()
    with _lock:
        if _keep is None or _keep.poll() is not None:
            try:
                _keep = subprocess.Popen(["wsl.exe", "-d", DISTRO, "--exec", "sleep", "infinity"], stdin=subprocess.DEVNULL,
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
            except OSError:
                _keep = None


def _running_tasks() -> list[str]:
    return [k for k, v in _tasks().items() if not v.get("finished")]


def _idle_watch() -> None:
    global _keep
    while True:
        time.sleep(60)
        idle = False
        with _lock:
            idle = time.time() - _last_use > IDLE_STOP
            if _keep is not None and _keep.poll() is None and idle:
                _keep.terminate()          # the only process God's Eye started for this; WSL then stops the distro when idle
                _keep = None
        if idle and _vm_started_by_us and not _running_tasks():
            try:
                vm_stop()                  # only a VM God's Eye started, after IDLE_STOP without any NOCA call
            except Exception:  # noqa
                pass


threading.Thread(target=_idle_watch, daemon=True, name="noca-idle").start()


# ------------------------------------------------------------------ status
STATUS_SCRIPT = """
# WSL may have just started: the gateway needs a few seconds, the sandbox about 20 s more
for i in $(seq 1 20); do noca gateway status -o json 2>/dev/null | grep -q '"status": "connected"' && break; sleep 2; done
for i in $(seq 1 15); do noca sandbox list -o json 2>/dev/null | grep -q '"state": "ready"' && break; sleep 2; done
noca gateway status -o json 2>&1; echo '@@NOCA@@'
noca router status -o json 2>&1; echo '@@NOCA@@'
noca sandbox list -o json 2>&1; echo '@@NOCA@@'
noca vm list -o json 2>&1; echo '@@NOCA@@'
noca router route list -o json 2>&1; echo '@@NOCA@@'
systemctl --user is-active ollama-bridge noca-router 2>&1 | tr '\\n' ' '; echo '@@NOCA@@'
noca version 2>&1 | head -1
"""


def _part(s: str):
    try:
        return parse_json(s)
    except ValueError:
        return {"error": _clean(s)}


def status() -> dict:
    if not installed():
        return {"installed": False, "ready": False, "setup_dir": str(SETUP_DIR),
                "problems": ["NOCA is not set up on this PC (WSL distro 'noca' missing)"]}
    rc, out, err = run(STATUS_SCRIPT, 120)
    parts = (out + "@@NOCA@@" * 7).split("@@NOCA@@")
    gw, router, sbl, vms, routes = (_part(parts[i]) for i in range(5))
    services = parts[5].split()
    version = parts[6].strip()
    vm = vm_state()
    sb = next((s for s in (sbl.get("sandboxes") or []) if s.get("name") == SANDBOX), None) if isinstance(sbl, dict) else None
    linked = (sb or {}).get("linked_vm") or (sb or {}).get("vm") or ""
    vm_list = vms.get("vms") if isinstance(vms, dict) else []
    route_list = routes.get("routes") if isinstance(routes, dict) else routes if isinstance(routes, list) else []
    problems = []
    if not (isinstance(gw, dict) and gw.get("status") == "connected"):
        problems.append("NOCA's gateway is not connected")
    if not (isinstance(router, dict) and router.get("healthy")):
        problems.append("NOCA's model router is not running")
    if not sb:
        problems.append(f"the sandbox '{SANDBOX}' does not exist")
    elif sb.get("state") != "ready":
        problems.append(f"the sandbox is {sb.get('state')} (it is ready about 20 s after WSL starts)")
    if not vm_list:
        problems.append("no target desktop registered yet (the Ubuntu VM: noca vm add)")
    elif not linked:
        problems.append("the sandbox is not linked to the target desktop yet")
    if services[:2] != ["active", "active"]:
        problems.append("the Ollama bridge or router service is not active: " + " ".join(services))
    notes = []
    if vm.get("error"):
        notes.append(vm["error"])
    elif vm.get("state") != "Running":
        notes.append(f"the VM is {(vm.get('state') or 'unknown').lower()}: it starts with the next task (about 1-2 minutes)")
    return {"installed": True, "ready": not problems, "problems": problems, "notes": notes, "vm": vm, "version": version,
            "gateway": gw, "router": router, "sandbox": sb, "vms": vm_list, "linked_vm": linked, "routes": route_list,
            "services": dict(zip(["ollama-bridge", "noca-router"], services[:2])), "setup_dir": str(SETUP_DIR)}


# ------------------------------------------------------------------ tasks
def _tid(tid: str) -> str:
    if not TASK_ID.match(tid or ""):
        raise NocaError("invalid task id")
    return tid


def start_task(query: str) -> dict:
    query = (query or "").strip()
    if not query:
        raise NocaError("say what NOCA should do")
    if len(query) > 4000:
        raise NocaError("the task text is too long (4000 characters at most)")
    vm_start()      # the VM and NOCA's controllers on it (on demand)
    tid = time.strftime("ge-%Y%m%d-%H%M%S-") + secrets.token_hex(2)
    # never --approve-tools: every action that changes the target waits for the user's approval in God's Eye
    rc, out, err = run(f"noca task start {SANDBOX} --task-id {tid} --query {shlex.quote(query)}\n", 180)
    if rc != 0:
        # seen 24 Dec 2026: the start answered "unsupported_schema" although the task had started; it counts if NOCA knows it
        st = _part(run(f"noca task status {SANDBOX} --task-id {tid} -o json 2>&1\n", 60)[1])
        if not (isinstance(st, dict) and (st.get("state") or st.get("status")) and "error" not in st):
            raise NocaError(_clean(err or out) or "NOCA could not start the task")
        out = f"started (NOCA also said: {_clean(err or out)})"
    _save_task(tid, {"query": query, "created": time.time()})
    return {"task_id": tid, "started": True, "message": _clean(out)}


def summarize_event(e: dict) -> str:
    """One readable line for an event (the raw event stays available)."""
    d = e.get("data") or {}
    kind = d.get("event") or e.get("kind") or e.get("type") or ""
    if d.get("event") == "model_response":
        bits = []
        for p in (d.get("response") or {}).get("parts") or []:
            if p.get("tool_name"):
                bits.append(f"-> {p['tool_name']} {json.dumps(p.get('args'))[:160] if not isinstance(p.get('args'), str) else p['args'][:160]}")
            elif p.get("content") and not bits:
                bits.append(str(p["content"]).replace("\n", " ")[:220])
        return f"{d.get('phase') or 'model'}: " + " ".join(bits)
    if d.get("event") == "model_request":
        return f"{d.get('phase') or 'model'}: asking the model"
    if d.get("event") in ("tool_started", "tool_finished", "tool_error"):
        a = d.get("arguments")
        return f"{d['event'].replace('_', ' ')}: {d.get('tool') or ''} {json.dumps(a)[:120] if a else ''}{' ' + str(d.get('error')) if d.get('error') else ''}".strip()
    if d.get("error"):
        return f"{kind}: {d.get('error')}"
    if e.get("kind") == "request_queued":
        return f"waiting for you: {d.get('kind') or 'request'}"
    if e.get("kind") == "progress":
        cp = d.get("checkpoint") or {}
        return f"progress: step {cp.get('attempted', '?')}"
    return kind


def task_state(tid: str, after: int = 0) -> dict:
    tid = _tid(tid)
    q = shlex.quote
    script = (f"noca task status {SANDBOX} --task-id {q(tid)} -o json 2>&1; echo '@@NOCA@@'\n"
              f"noca task events {SANDBOX} --task-id {q(tid)} --after {int(after)} -o json 2>&1; echo '@@NOCA@@'\n"
              f"noca task feedback list {SANDBOX} --task-id {q(tid)} -o json 2>&1\n")
    rc, out, err = run(script, 120)
    parts = (out + "@@NOCA@@" * 3).split("@@NOCA@@")
    st, ev, fb = (_part(parts[i]) for i in range(3))
    events = ev.get("events") if isinstance(ev, dict) else ev if isinstance(ev, list) else []
    pending = fb.get("requests") or fb.get("feedback") or fb.get("items") if isinstance(fb, dict) else fb if isinstance(fb, list) else []
    state = (st.get("state") or st.get("status")) if isinstance(st, dict) else None
    res = None
    if state in ("completed", "succeeded", "failed", "stopped", "cancelled"):
        try:
            res = noca_json(f"task result {SANDBOX} --task-id {q(tid)}", 60)
        except NocaError as e:
            res = {"error": str(e)}
        _save_task(tid, {"state": state, "finished": time.time()})
    answer = None
    if isinstance(res, dict):
        fin = res.get("final") or {}
        answer = (fin.get("conclusion") or fin.get("answer") or fin.get("summary")) if isinstance(fin, dict) else str(fin)
    for e in events or []:
        if isinstance(e, dict):
            e["summary"] = summarize_event(e)
    for r in pending or []:
        if isinstance(r, dict):
            pl = r.get("payload") or {}
            r["question"] = r.get("question") or pl.get("question") or pl.get("message") or pl.get("summary")
            r["tool"] = r.get("tool") or pl.get("tool") or pl.get("tool_name")
            r["arguments"] = r.get("arguments") or pl.get("arguments") or pl.get("args")
    return {"task_id": tid, "state": state, "status": st, "events": events or [], "pending": pending or [], "result": res,
            "answer": answer, "query": _tasks().get(tid, {}).get("query")}


def respond(tid: str, request_id: str, decision: str | None = None, message: str | None = None) -> dict:
    tid = _tid(tid)
    if not re.match(r"^[A-Za-z0-9_.:-]{1,128}$", request_id or ""):
        raise NocaError("invalid request id")
    if decision not in (None, "approve", "deny"):
        raise NocaError("decision must be approve or deny")
    if not decision and not (message or "").strip():
        raise NocaError("give a decision or an answer")
    arg = f"--decision {decision}" if decision else f"--message {shlex.quote(message.strip())}"
    rc, out, err = run(f"noca task respond {SANDBOX} --task-id {shlex.quote(tid)} --request-id {shlex.quote(request_id)} {arg}\n", 90)
    if rc != 0:
        raise NocaError(_clean(err or out) or "NOCA did not take the answer")
    # a task waiting for an answer resumes when started again without a query (NOCA quickstart)
    run(f"noca task start {SANDBOX} --task-id {shlex.quote(tid)} >/dev/null 2>&1 || true\n", 120)
    return {"ok": True, "message": _clean(out)}


def stop_task(tid: str) -> dict:
    tid = _tid(tid)
    rc, out, err = run(f"noca task stop {SANDBOX} --task-id {shlex.quote(tid)}\n", 90)
    if rc != 0:
        raise NocaError(_clean(err or out) or "NOCA could not stop the task")
    _save_task(tid, {"state": "stopped", "finished": time.time()})
    return {"ok": True}


def task_list() -> list[dict]:
    return sorted(({"task_id": k, **v} for k, v in _tasks().items()), key=lambda r: -r.get("created", 0))


# ------------------------------------------------------------------ API
router = APIRouter(prefix="/api/noca")


class TaskIn(BaseModel):
    query: str


class RespondIn(BaseModel):
    request_id: str
    decision: str | None = None
    message: str | None = None


def _call(fn, *a, **k):
    try:
        return fn(*a, **k)
    except NocaError as e:
        raise HTTPException(400, str(e))


@router.get("/status")
def api_status():
    return _call(status)


@router.post("/vm/start")
def api_vm_start():
    return _call(vm_start)


@router.post("/vm/stop")
def api_vm_stop():
    return _call(vm_stop)


@router.get("/tasks")
def api_tasks():
    return {"tasks": task_list()}


@router.post("/tasks")
def api_start(body: TaskIn):
    return _call(start_task, body.query)


@router.get("/tasks/{tid}")
def api_task(tid: str, after: int = 0):
    return _call(task_state, tid, after)


@router.post("/tasks/{tid}/respond")
def api_respond(tid: str, body: RespondIn):
    return _call(respond, tid, body.request_id, body.decision, body.message)


@router.post("/tasks/{tid}/stop")
def api_stop(tid: str):
    return _call(stop_task, tid)
