"""Persistent state of agent tasks (in God's Eye's SQLite database): tasks, steps, events, tool calls, approvals, checkpoints.
Everything a task needs to continue after a restart, a context limit or a failure is here, so a task resumes instead of restarting."""
from __future__ import annotations

import json
import time
import uuid

from .. import db

STATUSES = ("queued", "running", "paused", "waiting", "done", "failed", "cancelled", "interrupted")
_ready = {"db": None}


def _c():
    c = db.conn()
    if _ready["db"] is not c:
        init(c)
        _ready["db"] = c
    return c


def init(c=None):
    c = c or db.conn()
    c.executescript("""
        CREATE TABLE IF NOT EXISTS core_tasks(id TEXT PRIMARY KEY, title TEXT, request TEXT, status TEXT, phase TEXT, options TEXT DEFAULT '{}',
            plan TEXT, requirements TEXT, context TEXT, result TEXT, error TEXT, conversation_id TEXT, root TEXT, parent_id TEXT,
            created REAL, updated REAL, finished REAL);
        CREATE INDEX IF NOT EXISTS ix_core_tasks_upd ON core_tasks(updated);
        CREATE TABLE IF NOT EXISTS core_steps(id TEXT PRIMARY KEY, task_id TEXT, idx INTEGER, title TEXT, agent TEXT, goal TEXT, acceptance TEXT,
            depends TEXT DEFAULT '[]', status TEXT, attempts INTEGER DEFAULT 0, model TEXT, output TEXT, evidence TEXT DEFAULT '{}',
            verdict TEXT, checkpoint TEXT, started REAL, finished REAL);
        CREATE INDEX IF NOT EXISTS ix_core_steps_task ON core_steps(task_id, idx);
        CREATE TABLE IF NOT EXISTS core_events(n INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT, step_id TEXT, ts REAL, type TEXT, data TEXT);
        CREATE INDEX IF NOT EXISTS ix_core_events_task ON core_events(task_id, n);
        CREATE TABLE IF NOT EXISTS core_tool_calls(id TEXT PRIMARY KEY, task_id TEXT, step_id TEXT, agent TEXT, ts REAL, tool TEXT, args TEXT,
            permission TEXT, decision TEXT, ok INTEGER, summary TEXT, seconds REAL, output TEXT, attempts INTEGER DEFAULT 1);
        CREATE INDEX IF NOT EXISTS ix_core_tc_task ON core_tool_calls(task_id, ts);
        CREATE TABLE IF NOT EXISTS core_approvals(id TEXT PRIMARY KEY, task_id TEXT, step_id TEXT, kind TEXT, detail TEXT, args TEXT,
            always_key TEXT, status TEXT, created REAL, decided REAL);
    """)
    c.commit()


def _j(x):
    return json.dumps(x, ensure_ascii=False, default=str) if x is not None else None


def _u(s, default=None):
    if s is None:
        return default
    try:
        return json.loads(s)
    except (TypeError, ValueError):
        return default


def uid() -> str:
    return uuid.uuid4().hex[:16]


# ------------------------------------------------------------------ tasks
def create_task(request: str, options: dict | None = None, title: str | None = None, conversation_id: str | None = None,
                root: str | None = None, parent_id: str | None = None) -> dict:
    tid, now = uid(), time.time()
    title = title or " ".join(request.split())[:80] or "Task"
    _c().execute("INSERT INTO core_tasks(id,title,request,status,phase,options,conversation_id,root,parent_id,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                 (tid, title, request, "queued", "queued", _j(options or {}), conversation_id, root, parent_id, now, now))
    _c().commit()
    return get_task(tid)


def _task_row(r) -> dict | None:
    if r is None:
        return None
    d = dict(r)
    for k, dv in (("options", {}), ("plan", None), ("requirements", None), ("context", None), ("result", None)):
        d[k] = _u(d.get(k), dv)
    return d


def get_task(tid: str) -> dict | None:
    return _task_row(_c().execute("SELECT * FROM core_tasks WHERE id=?", (tid,)).fetchone())


def list_tasks(limit: int = 100, status: str | None = None, conversation_id: str | None = None) -> list[dict]:
    q, a = "SELECT * FROM core_tasks", []
    w = []
    if status:
        w.append("status=?"), a.append(status)
    if conversation_id:
        w.append("conversation_id=?"), a.append(conversation_id)
    if w:
        q += " WHERE " + " AND ".join(w)
    q += " ORDER BY updated DESC LIMIT ?"
    a.append(limit)
    return [_task_row(r) for r in _c().execute(q, a).fetchall()]


def update_task(tid: str, **kw):
    if not kw:
        return
    kw["updated"] = time.time()
    cols, vals = [], []
    for k, v in kw.items():
        cols.append(f"{k}=?")
        vals.append(_j(v) if k in ("options", "plan", "requirements", "context", "result") else v)
    _c().execute(f"UPDATE core_tasks SET {', '.join(cols)} WHERE id=?", (*vals, tid))
    _c().commit()


def delete_task(tid: str):
    c = _c()
    for t in ("core_steps", "core_events", "core_tool_calls", "core_approvals"):
        c.execute(f"DELETE FROM {t} WHERE task_id=?", (tid,))
    c.execute("DELETE FROM core_tasks WHERE id=?", (tid,))
    c.commit()


def mark_interrupted() -> list[str]:
    """At startup: tasks that were running when the backend stopped are 'interrupted' (resumable), never silently 'running'."""
    c = _c()
    ids = [r[0] for r in c.execute("SELECT id FROM core_tasks WHERE status IN ('running','waiting','queued')").fetchall()]
    for tid in ids:
        c.execute("UPDATE core_tasks SET status='interrupted', phase=phase, updated=? WHERE id=?", (time.time(), tid))
        c.execute("UPDATE core_steps SET status='interrupted' WHERE task_id=? AND status='running'", (tid,))
        c.execute("UPDATE core_approvals SET status='expired', decided=? WHERE task_id=? AND status='pending'", (time.time(), tid))
    c.commit()
    return ids


# ------------------------------------------------------------------ steps
def add_step(task_id: str, idx: int, title: str, agent: str, goal: str, acceptance: str = "", depends: list[int] | None = None) -> dict:
    sid = uid()
    _c().execute("INSERT INTO core_steps(id,task_id,idx,title,agent,goal,acceptance,depends,status) VALUES(?,?,?,?,?,?,?,?,?)",
                 (sid, task_id, idx, title, agent, goal, acceptance, _j(depends or []), "pending"))
    _c().commit()
    return get_step(sid)


def _step_row(r) -> dict | None:
    if r is None:
        return None
    d = dict(r)
    d["depends"] = _u(d.get("depends"), [])
    d["evidence"] = _u(d.get("evidence"), {})
    d["verdict"] = _u(d.get("verdict"), None)
    d["checkpoint"] = _u(d.get("checkpoint"), None)
    return d


def get_step(sid: str) -> dict | None:
    return _step_row(_c().execute("SELECT * FROM core_steps WHERE id=?", (sid,)).fetchone())


def steps(task_id: str) -> list[dict]:
    return [_step_row(r) for r in _c().execute("SELECT * FROM core_steps WHERE task_id=? ORDER BY idx", (task_id,)).fetchall()]


def update_step(sid: str, **kw):
    if not kw:
        return
    cols, vals = [], []
    for k, v in kw.items():
        cols.append(f"{k}=?")
        vals.append(_j(v) if k in ("depends", "evidence", "verdict", "checkpoint") else v)
    _c().execute(f"UPDATE core_steps SET {', '.join(cols)} WHERE id=?", (*vals, sid))
    _c().commit()


def clear_steps(task_id: str):
    _c().execute("DELETE FROM core_steps WHERE task_id=?", (task_id,))
    _c().commit()


# ------------------------------------------------------------------ events
def add_event(task_id: str, type_: str, data: dict | None = None, step_id: str | None = None) -> int:
    cur = _c().execute("INSERT INTO core_events(task_id,step_id,ts,type,data) VALUES(?,?,?,?,?)", (task_id, step_id, time.time(), type_, _j(data or {})))
    _c().commit()
    log({"kind": "event", "task": task_id, "step": step_id, "type": type_, "data": data or {}})
    return cur.lastrowid


# ------------------------------------------------------------------ structured log (JSON lines, one object per event; rotated at 20 MB)
def _log_path():
    from .. import config as C
    return C.DATA_ROOT / "logs" / "core.jsonl"


def log(obj: dict):
    try:
        p = _log_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists() and p.stat().st_size > 20 * 2**20:
            old = p.with_suffix(".jsonl.1")
            if old.exists():
                old.unlink()
            p.rename(old)
        line = json.dumps({"ts": round(time.time(), 3), **obj}, ensure_ascii=False, default=str)
        with open(p, "a", encoding="utf-8") as f:
            f.write(line[:20000] + "\n")
    except OSError:
        pass   # logging never stops a task


def events(task_id: str, after: int = 0, limit: int = 2000) -> list[dict]:
    rows = _c().execute("SELECT * FROM core_events WHERE task_id=? AND n>? ORDER BY n LIMIT ?", (task_id, after, limit)).fetchall()
    return [{"n": r["n"], "task_id": r["task_id"], "step_id": r["step_id"], "ts": r["ts"], "type": r["type"], "data": _u(r["data"], {})} for r in rows]


# ------------------------------------------------------------------ tool calls (execution log)
def log_tool(task_id: str, step_id: str | None, agent: str, tool: str, args: dict, permission: str, decision: str, ok: bool,
             summary: str, seconds: float, output: str, attempts: int = 1) -> str:
    tid = uid()
    a = _j(args)
    _c().execute("INSERT INTO core_tool_calls VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 (tid, task_id, step_id, agent, time.time(), tool, a[:4000] if a else a, permission, decision, int(bool(ok)), summary[:500],
                  round(seconds, 3), (output or "")[:4000], attempts))
    _c().commit()
    log({"kind": "tool", "task": task_id, "step": step_id, "agent": agent, "tool": tool, "permission": permission, "decision": decision,
         "ok": bool(ok), "summary": summary[:300], "seconds": round(seconds, 3), "attempts": attempts})
    return tid


def tool_calls(task_id: str | None = None, limit: int = 500) -> list[dict]:
    if task_id:
        rows = _c().execute("SELECT * FROM core_tool_calls WHERE task_id=? ORDER BY ts LIMIT ?", (task_id, limit)).fetchall()
    else:
        rows = _c().execute("SELECT * FROM core_tool_calls ORDER BY ts DESC LIMIT ?", (limit,)).fetchall()
    return [{**dict(r), "args": _u(r["args"], {}), "ok": bool(r["ok"])} for r in rows]


# ------------------------------------------------------------------ approvals
def add_approval(task_id: str, step_id: str | None, kind: str, detail: str, args: dict | None, always_key: str | None) -> dict:
    aid = uid()
    _c().execute("INSERT INTO core_approvals VALUES(?,?,?,?,?,?,?,?,?,?)",
                 (aid, task_id, step_id, kind, detail, _j(args or {}), always_key, "pending", time.time(), None))
    _c().commit()
    return get_approval(aid)


def get_approval(aid: str) -> dict | None:
    r = _c().execute("SELECT * FROM core_approvals WHERE id=?", (aid,)).fetchone()
    return {**dict(r), "args": _u(r["args"], {})} if r else None


def decide_approval(aid: str, decision: str):
    _c().execute("UPDATE core_approvals SET status=?, decided=? WHERE id=?", (decision, time.time(), aid))
    _c().commit()


def pending_approvals(task_id: str | None = None) -> list[dict]:
    q = "SELECT * FROM core_approvals WHERE status='pending'" + (" AND task_id=?" if task_id else "") + " ORDER BY created"
    return [{**dict(r), "args": _u(r["args"], {})} for r in _c().execute(q, (task_id,) if task_id else ()).fetchall()]
