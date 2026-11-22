"""SQLite persistence: conversations, messages, assets, jobs."""
import json, sqlite3, threading, time, uuid
from pathlib import Path
from .config import DB_PATH
from . import projmem

_local = threading.local()


def conn() -> sqlite3.Connection:
    c = getattr(_local, "c", None)
    if c is None:
        c = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        _local.c = c
    return c


def init():
    c = conn()
    c.executescript(
        """
        CREATE TABLE IF NOT EXISTS conversations(id TEXT PRIMARY KEY, title TEXT, model TEXT, created REAL, updated REAL);
        CREATE TABLE IF NOT EXISTS messages(id TEXT PRIMARY KEY, conversation_id TEXT, role TEXT, content TEXT,
            meta TEXT DEFAULT '{}', created REAL);
        CREATE INDEX IF NOT EXISTS ix_msg_conv ON messages(conversation_id, created);
        CREATE TABLE IF NOT EXISTS assets(id TEXT PRIMARY KEY, kind TEXT, path TEXT, mime TEXT, meta TEXT DEFAULT '{}', created REAL);
        CREATE TABLE IF NOT EXISTS memories(id TEXT PRIMARY KEY, text TEXT, source TEXT, created REAL);
        CREATE TABLE IF NOT EXISTS folders(id TEXT PRIMARY KEY, name TEXT, instructions TEXT DEFAULT '', created REAL, updated REAL);
        CREATE TABLE IF NOT EXISTS activity(id TEXT PRIMARY KEY, ts REAL, kind TEXT, text TEXT, folder_id TEXT, conversation_id TEXT);
        CREATE INDEX IF NOT EXISTS ix_act_ts ON activity(ts);
        CREATE TABLE IF NOT EXISTS code_sessions(id TEXT PRIMARY KEY, root TEXT, title TEXT, messages TEXT, created REAL, updated REAL);
        CREATE INDEX IF NOT EXISTS ix_code_root ON code_sessions(root, updated);
        CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, kind TEXT, status TEXT, params TEXT, result TEXT, error TEXT,
            created REAL, finished REAL);
        """
    )
    # jobs.state: stage, stage list, start time, progress, last message and heartbeat, so a restart restores them (19 Nov 2026: finished
    # tasks lost their duration and last stage after a restart, and a job cut off by a restart said nothing about where it stopped)
    for table, col, typ in (("folders", "project_memory", "INTEGER DEFAULT 0"), ("folders", "md_path", "TEXT"), ("jobs", "state", "TEXT")):
        cols = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
        if col not in cols:
            c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
    try:  # full-text index over every message, so Demon can recall earlier chats quickly
        c.executescript(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS msg_fts USING fts5(content, mid UNINDEXED, cid UNINDEXED, role UNINDEXED);
            CREATE TRIGGER IF NOT EXISTS msg_ai AFTER INSERT ON messages BEGIN
              INSERT INTO msg_fts(content, mid, cid, role) VALUES (new.content, new.id, new.conversation_id, new.role); END;
            CREATE TRIGGER IF NOT EXISTS msg_ad AFTER DELETE ON messages BEGIN DELETE FROM msg_fts WHERE mid = old.id; END;
            CREATE TRIGGER IF NOT EXISTS msg_au AFTER UPDATE OF content ON messages BEGIN
              DELETE FROM msg_fts WHERE mid = old.id;
              INSERT INTO msg_fts(content, mid, cid, role) VALUES (new.content, new.id, new.conversation_id, new.role); END;
            """)
        if c.execute("SELECT COUNT(*) FROM msg_fts").fetchone()[0] == 0:
            c.execute("INSERT INTO msg_fts(content, mid, cid, role) SELECT content, id, conversation_id, role FROM messages WHERE content != ''")
    except sqlite3.Error:
        pass  # FTS5 unavailable: recall falls back to nothing, everything else still works
    for table, col in (("conversations", "folder_id"), ("conversations", "effort INTEGER"), ("memories", "folder_id")):
        col = col.split()[0]
        cols = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
        if col not in cols:
            c.execute(f"ALTER TABLE {table} ADD COLUMN {col} TEXT")
    c.commit()


def uid() -> str:
    return uuid.uuid4().hex[:16]


def row(r):
    return dict(r) if r is not None else None


# conversations
def create_conversation(title="New chat", model="", folder_id=None) -> dict:
    cid, now = uid(), time.time()
    conn().execute("INSERT INTO conversations(id,title,model,created,updated,folder_id) VALUES(?,?,?,?,?,?)", (cid, title, model, now, now, folder_id))
    conn().commit()
    return get_conversation(cid)


def get_conversation(cid):
    return row(conn().execute("SELECT * FROM conversations WHERE id=?", (cid,)).fetchone())


def list_conversations(q: str = ""):
    if q:
        like = f"%{q}%"
        rs = conn().execute(
            """SELECT DISTINCT c.* FROM conversations c LEFT JOIN messages m ON m.conversation_id=c.id
               WHERE c.title LIKE ? OR m.content LIKE ? ORDER BY c.updated DESC LIMIT 200""", (like, like)).fetchall()
    else:
        rs = conn().execute("SELECT * FROM conversations ORDER BY updated DESC LIMIT 500").fetchall()
    return [dict(r) for r in rs]


def update_conversation(cid, **kw):
    kw["updated"] = time.time()
    sets = ",".join(f"{k}=?" for k in kw)
    conn().execute(f"UPDATE conversations SET {sets} WHERE id=?", (*kw.values(), cid))
    conn().commit()


def delete_conversation(cid):
    conn().execute("DELETE FROM messages WHERE conversation_id=?", (cid,))
    conn().execute("DELETE FROM conversations WHERE id=?", (cid,))
    conn().commit()


# messages
def add_message(cid, role, content, meta=None, mid=None) -> dict:
    mid = mid or uid()
    conn().execute("INSERT INTO messages VALUES(?,?,?,?,?,?)",
                   (mid, cid, role, content, json.dumps(meta or {}), time.time()))
    conn().execute("UPDATE conversations SET updated=? WHERE id=?", (time.time(), cid))
    conn().commit()
    return get_message(mid)


def get_message(mid):
    r = row(conn().execute("SELECT * FROM messages WHERE id=?", (mid,)).fetchone())
    if r:
        r["meta"] = json.loads(r["meta"] or "{}")
    return r


def list_messages(cid):
    rs = conn().execute("SELECT * FROM messages WHERE conversation_id=? ORDER BY created, rowid", (cid,)).fetchall()
    out = []
    for r in rs:
        d = dict(r)
        d["meta"] = json.loads(d["meta"] or "{}")
        out.append(d)
    return out


def update_message(mid, content=None, meta=None):
    if content is not None:
        conn().execute("UPDATE messages SET content=? WHERE id=?", (content, mid))
    if meta is not None:
        conn().execute("UPDATE messages SET meta=? WHERE id=?", (json.dumps(meta), mid))
    conn().commit()


def delete_messages_from(cid, mid):
    """Delete message `mid` and everything after it in the conversation."""
    m = get_message(mid)
    if not m:
        return
    conn().execute("DELETE FROM messages WHERE conversation_id=? AND (created>? OR id=?)", (cid, m["created"], mid))
    conn().commit()


# assets
def add_asset(kind, path, mime, meta=None) -> dict:
    aid = uid()
    conn().execute("INSERT INTO assets VALUES(?,?,?,?,?,?)", (aid, kind, str(path), mime, json.dumps(meta or {}), time.time()))
    conn().commit()
    return get_asset(aid)


def get_asset(aid):
    r = row(conn().execute("SELECT * FROM assets WHERE id=?", (aid,)).fetchone())
    if r:
        r["meta"] = json.loads(r["meta"] or "{}")
    return r


def list_assets(kind=None, limit=200):
    if kind:
        rs = conn().execute("SELECT * FROM assets WHERE kind=? ORDER BY created DESC LIMIT ?", (kind, limit)).fetchall()
    else:
        rs = conn().execute("SELECT * FROM assets ORDER BY created DESC LIMIT ?", (limit,)).fetchall()
    out = []
    for r in rs:
        d = dict(r)
        d["meta"] = json.loads(d["meta"] or "{}")
        out.append(d)
    return out


# memories (local long-term notes). folder_id NULL = overall memory; otherwise it belongs to that folder only.
# A folder with project memory enabled keeps its memory in <data>/memory/<folder>/MEMORY.md instead of the database.
def folder_md(fid):
    """Path of the folder's MEMORY.md when project memory is enabled, else None."""
    if not fid:
        return None
    r = conn().execute("SELECT project_memory, md_path FROM folders WHERE id=?", (fid,)).fetchone()
    return r["md_path"] if r and r["project_memory"] and r["md_path"] else None


def _md_items(fid):
    p = folder_md(fid)
    if not p:
        return []
    return [{"id": f"md:{fid}:{projmem.h(t)}", "text": t, "source": "MEMORY.md", "created": 0, "folder_id": fid} for t in projmem.parse(p)["memories"]]


def add_memory(text: str, source: str = "assistant", folder_id: str | None = None) -> dict | None:
    text = " ".join(text.split())[:500]
    if len(text) < 4:
        return None
    p = folder_md(folder_id)
    if p:
        t = projmem.add_line(p, text)
        return {"id": f"md:{folder_id}:{projmem.h(t)}", "text": t, "source": source, "folder_id": folder_id} if t else None
    for m in list_memories(folder_id=folder_id, scope="own"):
        if m["text"].lower() == text.lower():
            return m
    mid = uid()
    conn().execute("INSERT INTO memories(id,text,source,created,folder_id) VALUES(?,?,?,?,?)", (mid, text, source, time.time(), folder_id))
    conn().commit()
    if not folder_id:
        _sync_overall()
    return {"id": mid, "text": text, "source": source, "folder_id": folder_id}


def list_memories(folder_id: str | None = None, scope: str = "global"):
    """scope: global = only overall notes; own = only this folder's; visible = overall + this folder's; all = everything."""
    if scope == "own" and folder_md(folder_id):
        return _md_items(folder_id)
    q, args = "SELECT * FROM memories", ()
    if scope == "global":
        q += " WHERE folder_id IS NULL"
    elif scope == "own":
        q, args = (q + " WHERE folder_id=?", (folder_id,)) if folder_id else (q + " WHERE folder_id IS NULL", ())
    elif scope == "visible":
        q, args = (q + " WHERE folder_id IS NULL OR folder_id=?", (folder_id,)) if folder_id else (q + " WHERE folder_id IS NULL", ())
    out = [dict(r) for r in conn().execute(q + " ORDER BY created DESC LIMIT 1000", args).fetchall()]
    if scope == "visible":
        out += _md_items(folder_id)
    if scope == "all":
        for f in conn().execute("SELECT id FROM folders WHERE project_memory=1").fetchall():
            out += _md_items(f["id"])
    return out


def delete_memory(mid):
    if mid.startswith("md:"):
        _, fid, key = mid.split(":", 2)
        p = folder_md(fid)
        if p:
            projmem.remove_line(p, key)
        return
    conn().execute("DELETE FROM memories WHERE id=?", (mid,))
    conn().commit()
    _sync_overall()


_STOP = {"the", "and", "for", "that", "this", "with", "what", "how", "you", "are", "can", "was", "have", "please", "make", "create",
         "generate", "want", "need", "give", "show", "tell", "about", "from", "into", "some", "just", "like", "would", "could", "your", "will"}


def _words(t: str) -> set:
    import re
    return set(re.findall(r"[a-z0-9']{3,}", t.lower())) - _STOP


def search_memories(query: str, k: int = 5, folder_id: str | None = None, scope: str = "visible"):
    words = _words(query)
    scored = []
    for m in list_memories(folder_id=folder_id, scope=scope):
        s = len(words & _words(m["text"]))
        if m["folder_id"]:
            s += 0.5 if s else 0   # a project's own notes win ties
        if s:
            scored.append((s, m["created"], m))
    scored.sort(key=lambda x: (-x[0], -x[1]))
    return [m for _, _, m in scored[:k]]


def recall(query: str, exclude_cid: str | None = None, folder_id: str | None = None, k: int = 3) -> list[dict]:
    """Earlier exchanges relevant to `query` (full-text search over all past chats). folder_id limits it to one folder's chats."""
    words = sorted(_words(query), key=len, reverse=True)[:8]
    if len(words) < 2:
        return []
    fts = " OR ".join('"%s"' % w.replace('"', "") for w in words)
    sql = ("SELECT f.mid, f.cid, f.role, f.content FROM msg_fts f JOIN conversations c ON c.id = f.cid "
           "WHERE msg_fts MATCH ? AND f.cid != ? " + ("AND c.folder_id = ? " if folder_id else "") + "ORDER BY rank LIMIT 40")
    args = [fts, exclude_cid or ""] + ([folder_id] if folder_id else [])
    try:
        rows = conn().execute(sql, args).fetchall()
    except sqlite3.Error:
        return []
    need = 2 if len(words) >= 3 else 1
    out, seen = [], set()
    for r in rows:
        if r["cid"] in seen or len(_words(r["content"]) & set(words)) < need:
            continue
        seen.add(r["cid"])
        msgs = list_messages(r["cid"])
        i = next((i for i, m in enumerate(msgs) if m["id"] == r["mid"]), None)
        if i is None:
            continue
        if r["role"] == "user":
            q = msgs[i]["content"]
            a = next((m["content"] for m in msgs[i + 1:] if m["role"] == "assistant" and m["content"]), "")
        else:
            a = msgs[i]["content"]
            q = next((m["content"] for m in reversed(msgs[:i]) if m["role"] == "user"), "")
        t = get_conversation(r["cid"])
        out.append({"cid": r["cid"], "title": t["title"] if t else "", "question": q[:240], "answer": a[:500]})
        if len(out) >= k:
            break
    return out


def interests(k: int = 6) -> list[str]:
    """Topics the user keeps coming back to, from their own recent requests (no model needed)."""
    from collections import Counter
    rows = conn().execute("SELECT text FROM activity WHERE kind IN ('chat','image','video','model3d','prompt3d','edit') ORDER BY ts DESC LIMIT 400").fetchall()
    c = Counter(w for r in rows for w in _words(r["text"] or "") if len(w) > 3)
    return [w for w, n in c.most_common(k) if n >= 3]


def style_note() -> str:
    """One line describing how the user usually phrases requests."""
    rows = conn().execute("SELECT text FROM activity WHERE kind IN ('chat','image','video','model3d','prompt3d','edit') ORDER BY ts DESC LIMIT 100").fetchall()
    lens = sorted(len((r["text"] or "").split()) for r in rows if r["text"])
    if len(lens) < 8:
        return ""
    med = lens[len(lens) // 2]
    return "short, direct requests" if med <= 8 else "medium-length requests" if med <= 25 else "long, detailed requests"


def _sync_overall():
    try:
        projmem.write_overall([m["text"] for m in list_memories(scope="global")], interests())
    except Exception:
        pass


# folders (projects)
def create_folder(name: str, instructions: str = "", project_memory: bool = False) -> dict:
    fid, now = uid(), time.time()
    name = name.strip()[:80] or "New folder"
    conn().execute("INSERT INTO folders(id,name,instructions,created,updated) VALUES(?,?,?,?,?)", (fid, name, instructions, now, now))
    conn().commit()
    if project_memory:
        set_project_memory(fid, True)
    return get_folder(fid)


def get_folder(fid):
    f = row(conn().execute("SELECT * FROM folders WHERE id=?", (fid,)).fetchone())
    if f and f.get("project_memory") and f.get("md_path"):
        f["instructions"] = projmem.parse(f["md_path"])["instructions"]
    return f


def list_folders():
    rs = conn().execute("""SELECT f.*, (SELECT COUNT(*) FROM conversations c WHERE c.folder_id=f.id) AS chats,
                           (SELECT COUNT(*) FROM memories m WHERE m.folder_id=f.id) AS memories
                           FROM folders f ORDER BY f.name COLLATE NOCASE""").fetchall()
    out = []
    for r in rs:
        d = dict(r)
        if d.get("project_memory") and d.get("md_path"):
            d["memories"] = len(projmem.parse(d["md_path"])["memories"])
        out.append(d)
    return out


def update_folder(fid, **kw):
    f = get_folder(fid)
    if f and f.get("project_memory") and f.get("md_path"):
        if "instructions" in kw:
            projmem.set_instructions(f["md_path"], kw.get("name") or f["name"], kw["instructions"])
        elif "name" in kw:
            projmem.set_instructions(f["md_path"], kw["name"], f["instructions"])
    kw["updated"] = time.time()
    conn().execute(f"UPDATE folders SET {','.join(f'{k}=?' for k in kw)} WHERE id=?", (*kw.values(), fid))
    conn().commit()


def set_project_memory(fid: str, on: bool):
    """Enable: create <data>/memory/<folder>/MEMORY.md from the folder's instructions + notes. Disable: move the file's content back to the database (file is kept)."""
    f = get_folder(fid)
    if not f:
        return
    if on and not folder_md(fid):
        path = f.get("md_path") or str(projmem.new_path(f["name"], fid))
        notes = [m["text"] for m in list_memories(folder_id=fid, scope="own")]
        if Path(path).exists():
            d = projmem.parse(path)   # re-enabling: keep what is in the file
            notes = d["memories"] + [n for n in notes if n not in d["memories"]]
            ins = d["instructions"] or f["instructions"]
        else:
            ins = f["instructions"]
        projmem.write(path, f["name"], ins, notes)
        conn().execute("DELETE FROM memories WHERE folder_id=?", (fid,))
        conn().execute("UPDATE folders SET project_memory=1, md_path=?, instructions=? WHERE id=?", (str(path), ins, fid))
    elif not on and folder_md(fid):
        d = projmem.parse(folder_md(fid))
        conn().execute("UPDATE folders SET project_memory=0, instructions=? WHERE id=?", (d["instructions"], fid))
        for t in d["memories"]:
            conn().execute("INSERT INTO memories(id,text,source,created,folder_id) VALUES(?,?,?,?,?)", (uid(), t, "MEMORY.md", time.time(), fid))
    conn().commit()


def delete_folder(fid, delete_chats: bool = False):
    """Removes the folder and its database memories. Chats are kept (moved out) unless delete_chats is true. A MEMORY.md file is left on disk."""
    if delete_chats:
        for r in conn().execute("SELECT id FROM conversations WHERE folder_id=?", (fid,)).fetchall():
            delete_conversation(r["id"])
    else:
        conn().execute("UPDATE conversations SET folder_id=NULL WHERE folder_id=?", (fid,))
    conn().execute("DELETE FROM memories WHERE folder_id=?", (fid,))
    conn().execute("DELETE FROM folders WHERE id=?", (fid,))
    conn().commit()


# Code tab sessions (the chat you had with Demon or an agent about one project folder)
def save_code_session(root: str, sid: str | None, messages: list) -> str:
    now = time.time()
    first = next((m.get("text", "") for m in messages if m.get("role") == "user"), "")
    title = (" ".join(first.split())[:48] or "Session")
    if sid and conn().execute("SELECT 1 FROM code_sessions WHERE id=?", (sid,)).fetchone():
        conn().execute("UPDATE code_sessions SET messages=?, title=?, updated=? WHERE id=?", (json.dumps(messages), title, now, sid))
    else:
        sid = uid()
        conn().execute("INSERT INTO code_sessions VALUES(?,?,?,?,?,?)", (sid, root, title, json.dumps(messages), now, now))
    conn().commit()
    return sid


def get_code_session(sid=None, root=None):
    if sid:
        r = conn().execute("SELECT * FROM code_sessions WHERE id=?", (sid,)).fetchone()
    else:
        r = conn().execute("SELECT * FROM code_sessions WHERE root=? ORDER BY updated DESC LIMIT 1", (root,)).fetchone()
    if not r:
        return None
    d = dict(r)
    d["messages"] = json.loads(d["messages"] or "[]")
    return d


def list_code_sessions(root: str):
    return [dict(r) for r in conn().execute("SELECT id, title, updated FROM code_sessions WHERE root=? ORDER BY updated DESC LIMIT 50", (root,)).fetchall()]


def delete_code_session(sid):
    conn().execute("DELETE FROM code_sessions WHERE id=?", (sid,))
    conn().commit()


# activity log (what you do in God's Eye; used for the learning summary, never leaves this PC)
def log_activity(kind: str, text: str = "", folder_id=None, conversation_id=None):
    conn().execute("INSERT INTO activity VALUES(?,?,?,?,?,?)", (uid(), time.time(), kind, (text or "")[:400], folder_id, conversation_id))
    conn().commit()


def list_activity(limit=100):
    return [dict(r) for r in conn().execute("SELECT * FROM activity ORDER BY ts DESC LIMIT ?", (limit,)).fetchall()]


def activity_stats():
    r = conn().execute("SELECT kind, COUNT(*) n FROM activity GROUP BY kind").fetchall()
    return {x["kind"]: x["n"] for x in r}


# jobs
JOB_STATE_KEYS = ("stage", "stages", "started", "progress", "message", "last_event", "phase", "comfy_prompts")


def save_job(job: dict):
    state = {k: job.get(k) for k in JOB_STATE_KEYS if job.get(k) is not None}
    conn().execute(
        "INSERT OR REPLACE INTO jobs(id, kind, status, params, result, error, created, finished, state) VALUES(?,?,?,?,?,?,?,?,?)",
        (job["id"], job["kind"], job["status"], json.dumps(job.get("params", {})), json.dumps(job.get("result")),
         job.get("error"), job["created"], job.get("finished"), json.dumps(state)))
    conn().commit()


def _job_row(r) -> dict:
    d = dict(r)
    d["params"] = json.loads(d["params"] or "{}")
    d["result"] = json.loads(d["result"]) if d["result"] else None
    for k, v in json.loads(d.pop("state", None) or "{}").items():
        d.setdefault(k, v)
    return d


def list_jobs(limit=50):
    rs = conn().execute("SELECT * FROM jobs ORDER BY created DESC LIMIT ?", (limit,)).fetchall()
    return [_job_row(r) for r in rs]


def get_job(jid: str) -> dict | None:
    r = conn().execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
    return _job_row(r) if r else None
