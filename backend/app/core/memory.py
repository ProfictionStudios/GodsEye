"""Memory and retrieval for the agents.

- Short-term: the task's own state (core_tasks / core_steps checkpoints) and the agent's message window, compressed when it nears the
  model's context limit (compress()). The task's requirements are kept outside the window and re-sent every round, so compression
  never drops them.
- Long-term (user): the existing God's Eye memories table (Settings > Memory shows and edits it). Agents save there only with the
  user's approval.
- Project memory: decisions, architecture notes and results per project folder (core_notes), editable in the Memory page.
- Retrieval: project files, docs, decisions and notes chunked into core_chunks with an FTS5 index (BM25 ranking). When an embedding
  model is installed (role "embedding"), chunks also get vectors and search fuses BM25 and cosine ranks (reciprocal rank fusion).
  Earlier conversations come from the existing message index (db.recall).
Only the passages that match are sent to a model; a repository is never pasted whole.
"""
from __future__ import annotations

import array
import asyncio
import hashlib
import math
import re
import time
from pathlib import Path

from .. import db

TEXT_EXT = {".py", ".pyi", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".cs", ".java", ".kt", ".go", ".rs", ".c", ".h", ".cpp", ".cc", ".hpp",
            ".hlsl", ".shader", ".cginc", ".compute", ".glsl", ".uss", ".uxml", ".html", ".css", ".scss", ".vue", ".svelte", ".lua", ".gd",
            ".md", ".txt", ".rst", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".asmdef", ".xml", ".ps1", ".bat", ".sh"}
DOC_EXT = {".md", ".txt", ".rst"}
SKIP = {".git", ".hg", ".svn", "node_modules", "library", "temp", "obj", "logs", "usersettings", "build", "builds", "dist", ".venv", "venv",
        "env", "__pycache__", ".pytest_cache", ".idea", ".vs", ".vscode", "packages", "bin", "out", ".next", "coverage", "graphify-out"}
MAX_FILE = 400_000
CHUNK_LINES, OVERLAP = 60, 10
_ready = {"db": None}


def _c():
    c = db.conn()
    if _ready["db"] is not c:
        c.executescript("""
            CREATE TABLE IF NOT EXISTS core_notes(id TEXT PRIMARY KEY, scope TEXT, root TEXT, kind TEXT, text TEXT, source TEXT, task_id TEXT,
                created REAL, updated REAL);
            CREATE TABLE IF NOT EXISTS core_chunks(id INTEGER PRIMARY KEY AUTOINCREMENT, root TEXT, kind TEXT, source TEXT, line INTEGER, text TEXT,
                fhash TEXT, emb BLOB, emb_model TEXT);
            CREATE INDEX IF NOT EXISTS ix_core_chunks_src ON core_chunks(root, source);
            CREATE TABLE IF NOT EXISTS core_index(root TEXT PRIMARY KEY, files INTEGER, chunks INTEGER, embedded INTEGER, emb_model TEXT,
                seconds REAL, updated REAL);
        """)
        try:
            c.executescript("""
                CREATE VIRTUAL TABLE IF NOT EXISTS core_chunks_fts USING fts5(text, source, cid UNINDEXED, tokenize='porter unicode61');
                CREATE VIRTUAL TABLE IF NOT EXISTS core_notes_fts USING fts5(text, nid UNINDEXED, tokenize='porter unicode61');
            """)
        except Exception:  # noqa: FTS5 missing: search falls back to word overlap
            pass
        c.commit()
        _ready["db"] = c
    return c


def _norm_root(root: str | None) -> str | None:
    return str(Path(root).resolve()).lower() if root else None


def fts_query(text: str) -> str:
    """A safe FTS5 query: words of 2+ letters, OR-ed, each quoted (no syntax errors from user text)."""
    words = [w for w in re.findall(r"[A-Za-z0-9_]{2,}", text or "") if w.lower() not in db._STOP][:24]
    parts = []
    for w in words:
        parts.append(f'"{w}"')
        if "_" in w or re.search(r"[a-z][A-Z]", w):   # snake_case / camelCase: also the pieces
            parts += [f'"{p}"' for p in re.split(r"_|(?<=[a-z])(?=[A-Z])", w) if len(p) > 2]
    return " OR ".join(dict.fromkeys(parts))


# ------------------------------------------------------------------ notes (project + user)
def save_note(text: str, scope: str = "project", root: str | None = None, source: str = "user", task_id: str | None = None, kind: str = "note") -> dict:
    text = " ".join((text or "").split())[:2000]
    if not text:
        raise ValueError("empty note")
    if scope == "user":
        m = db.add_memory(text, "assistant" if source.startswith("agent") else "user", None)
        return {"id": (m or {}).get("id"), "scope": "user", "text": text}
    nid, now = db.uid(), time.time()
    c = _c()
    c.execute("INSERT INTO core_notes VALUES(?,?,?,?,?,?,?,?,?)", (nid, "project", _norm_root(root), kind, text, source, task_id, now, now))
    try:
        c.execute("INSERT INTO core_notes_fts(text, nid) VALUES(?,?)", (text, nid))
    except Exception:  # noqa
        pass
    c.commit()
    return {"id": nid, "scope": "project", "root": _norm_root(root), "kind": kind, "text": text, "source": source}


def notes(root: str | None = None, limit: int = 300) -> list[dict]:
    c = _c()
    if root:
        rows = c.execute("SELECT * FROM core_notes WHERE root=? ORDER BY updated DESC LIMIT ?", (_norm_root(root), limit)).fetchall()
    else:
        rows = c.execute("SELECT * FROM core_notes ORDER BY updated DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def update_note(nid: str, text: str) -> bool:
    c = _c()
    n = c.execute("UPDATE core_notes SET text=?, updated=? WHERE id=?", (text[:2000], time.time(), nid)).rowcount
    try:
        c.execute("DELETE FROM core_notes_fts WHERE nid=?", (nid,))
        c.execute("INSERT INTO core_notes_fts(text, nid) VALUES(?,?)", (text[:2000], nid))
    except Exception:  # noqa
        pass
    c.commit()
    return bool(n)


def delete_note(nid: str) -> bool:
    c = _c()
    n = c.execute("DELETE FROM core_notes WHERE id=?", (nid,)).rowcount
    try:
        c.execute("DELETE FROM core_notes_fts WHERE nid=?", (nid,))
    except Exception:  # noqa
        pass
    c.commit()
    return bool(n)


# ------------------------------------------------------------------ project index
def chunk_text(text: str, ext: str) -> list[tuple[int, str]]:
    """(first line, text) pieces: paragraphs/headings for docs, overlapping line windows for code."""
    lines = text.splitlines()
    out = []
    if ext in DOC_EXT:
        start, buf = 1, []
        for i, l in enumerate(lines, 1):
            if (l.startswith("#") and buf) or len("\n".join(buf)) > 2400:
                out.append((start, "\n".join(buf)))
                start, buf = i, []
            buf.append(l)
        if buf:
            out.append((start, "\n".join(buf)))
    else:
        i = 0
        while i < len(lines):
            out.append((i + 1, "\n".join(lines[i:i + CHUNK_LINES])))
            if i + CHUNK_LINES >= len(lines):
                break
            i += CHUNK_LINES - OVERLAP
    return [(n, t) for n, t in out if t.strip()]


def _walk(root: Path, max_files: int = 6000):
    n = 0
    stack = [root]
    while stack and n < max_files:
        d = stack.pop()
        try:
            entries = list(d.iterdir())
        except OSError:
            continue
        for p in entries:
            if p.is_dir():
                if p.name.lower() not in SKIP and not p.name.startswith("."):
                    stack.append(p)
            elif p.suffix.lower() in TEXT_EXT:
                try:
                    if p.stat().st_size <= MAX_FILE:
                        n += 1
                        yield p
                except OSError:
                    pass


def index_project(root: str, progress=None) -> dict:
    """Incremental: files whose size+mtime did not change keep their chunks; deleted files lose theirs."""
    t0 = time.time()
    rp = Path(root).resolve()
    key = _norm_root(root)
    c = _c()
    known = {r["source"]: r["fhash"] for r in c.execute("SELECT DISTINCT source, fhash FROM core_chunks WHERE root=?", (key,)).fetchall()}
    seen, added, files = set(), 0, 0
    for f in _walk(rp):
        rel = str(f.relative_to(rp)).replace("\\", "/")
        st = f.stat()
        fh = hashlib.sha1(f"{st.st_size}:{int(st.st_mtime)}".encode()).hexdigest()[:16]
        seen.add(rel)
        files += 1
        if known.get(rel) == fh:
            continue
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        _drop_source(c, key, rel)
        kind = "doc" if f.suffix.lower() in DOC_EXT else "file"
        for line, piece in chunk_text(text, f.suffix.lower()):
            cur = c.execute("INSERT INTO core_chunks(root,kind,source,line,text,fhash) VALUES(?,?,?,?,?,?)", (key, kind, rel, line, piece, fh))
            try:
                c.execute("INSERT INTO core_chunks_fts(text, source, cid) VALUES(?,?,?)", (piece, rel, cur.lastrowid))
            except Exception:  # noqa
                pass
            added += 1
        if progress and files % 200 == 0:
            progress(files)
    for gone in set(known) - seen:
        _drop_source(c, key, gone)
    total = c.execute("SELECT COUNT(*) FROM core_chunks WHERE root=?", (key,)).fetchone()[0]
    emb = c.execute("SELECT COUNT(*) FROM core_chunks WHERE root=? AND emb IS NOT NULL", (key,)).fetchone()[0]
    c.execute("INSERT OR REPLACE INTO core_index VALUES(?,?,?,?,?,?,?)", (key, files, total, emb, None, round(time.time() - t0, 2), time.time()))
    c.commit()
    return {"root": key, "files": files, "chunks": total, "new_chunks": added, "removed_files": len(set(known) - seen), "embedded": emb,
            "seconds": round(time.time() - t0, 2)}


def _drop_source(c, key: str, rel: str):
    ids = [r[0] for r in c.execute("SELECT id FROM core_chunks WHERE root=? AND source=?", (key, rel)).fetchall()]
    if ids:
        c.execute("DELETE FROM core_chunks WHERE root=? AND source=?", (key, rel))
        try:
            c.executemany("DELETE FROM core_chunks_fts WHERE cid=?", [(i,) for i in ids])
        except Exception:  # noqa
            pass


def index_status(root: str | None = None) -> list[dict]:
    c = _c()
    rows = c.execute("SELECT * FROM core_index" + (" WHERE root=?" if root else ""), (_norm_root(root),) if root else ()).fetchall()
    return [dict(r) for r in rows]


# ------------------------------------------------------------------ embeddings (only when an embedding model is installed)
def _pack(v: list[float]) -> bytes:
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return array.array("f", [x / n for x in v]).tobytes()


def _unpack(b: bytes) -> array.array:
    a = array.array("f")
    a.frombytes(b)
    return a


async def embedder() -> tuple | None:
    from . import roles, providers as P
    try:
        r = await roles.pick("embedding")
    except roles.RoleError:
        return None
    return P.get(r["provider"]), r["model"], r["key"]


async def embed_pending(root: str, batch: int = 32, limit: int = 20000) -> dict:
    e = await embedder()
    if not e:
        return {"embedded": 0, "reason": "no embedding model installed"}
    prov, model, key = e
    c = _c()
    rows = c.execute("SELECT id, text, source FROM core_chunks WHERE root=? AND (emb IS NULL OR emb_model != ?) LIMIT ?", (_norm_root(root), key, limit)).fetchall()
    done = 0
    for i in range(0, len(rows), batch):
        part = rows[i:i + batch]
        vecs = await prov.embed(model, [f"{r['source']}\n{r['text'][:6000]}" for r in part])
        c.executemany("UPDATE core_chunks SET emb=?, emb_model=? WHERE id=?", [(_pack(v), key, r["id"]) for v, r in zip(vecs, part)])
        c.commit()
        done += len(part)
    return {"embedded": done, "model": key}


def _cos(a: array.array, b: array.array) -> float:
    return sum(x * y for x, y in zip(a, b))


# ------------------------------------------------------------------ search
def _bm25_chunks(q: str, root: str | None, kinds: list[str] | None, k: int) -> list[dict]:
    c = _c()
    fq = fts_query(q)
    if not fq:
        return []
    try:
        rows = c.execute("SELECT ch.id, ch.kind, ch.source, ch.line, ch.text, bm25(core_chunks_fts) AS s FROM core_chunks_fts "
                         "JOIN core_chunks ch ON ch.id = core_chunks_fts.cid WHERE core_chunks_fts MATCH ? "
                         + ("AND ch.root = ? " if root else "") + "ORDER BY s LIMIT ?", (fq, *([root] if root else []), k * 4)).fetchall()
    except Exception:  # noqa
        return []
    out = [{"id": f"c{r['id']}", "kind": r["kind"], "source": r["source"], "line": r["line"], "text": r["text"], "bm25": -r["s"]} for r in rows]
    return [h for h in out if not kinds or h["kind"] in kinds][:k * 2]


def _bm25_notes(q: str, root: str | None, k: int) -> list[dict]:
    c = _c()
    fq = fts_query(q)
    if not fq:
        return []
    try:
        rows = c.execute("SELECT n.*, bm25(core_notes_fts) AS s FROM core_notes_fts JOIN core_notes n ON n.id = core_notes_fts.nid "
                         "WHERE core_notes_fts MATCH ? " + ("AND (n.root = ? OR n.root IS NULL) " if root else "") + "ORDER BY s LIMIT ?",
                         (fq, *([root] if root else []), k)).fetchall()
    except Exception:  # noqa
        return []
    return [{"id": f"n{r['id']}", "kind": "decision" if r["kind"] in ("decision", "architecture") else "note", "source": f"project memory ({r['kind']})",
             "text": r["text"], "bm25": -r["s"], "note_id": r["id"]} for r in rows]


async def search(query: str, k: int = 6, root: str | None = None, kinds: list[str] | None = None, conversations: bool = True) -> list[dict]:
    """Hybrid search. kinds: file, doc, decision, note, user, conversation (None = all)."""
    key = _norm_root(root)
    want = set(kinds or ["file", "doc", "decision", "note", "user", "conversation"])
    lists: list[list[dict]] = []
    if want & {"file", "doc"}:
        lists.append(await asyncio.to_thread(_bm25_chunks, query, key, [x for x in ("file", "doc") if x in want], k))
    if want & {"decision", "note"}:
        lists.append([h for h in await asyncio.to_thread(_bm25_notes, query, key, k) if h["kind"] in want])
    if "user" in want:
        lists.append([{"id": f"m{m['id']}", "kind": "user", "source": "your long-term memory", "text": m["text"]}
                      for m in await asyncio.to_thread(db.search_memories, query, k, None, "visible")])
    if "conversation" in want and conversations:
        try:
            rc = await asyncio.to_thread(db.recall, query, None, None, min(k, 4))
            lists.append([{"id": f"r{i}", "kind": "conversation", "source": f"earlier chat: {r['title']}",
                           "text": f"user: {r['question']}\nassistant: {r['answer']}"} for i, r in enumerate(rc)])
        except Exception:  # noqa
            pass
    if want & {"file", "doc"} and key:   # vectors, when the chunks have them
        e = await embedder()
        if e:
            try:
                qv = _unpack(_pack((await e[0].embed(e[1], [query]))[0]))
                rows = _c().execute("SELECT id, kind, source, line, text, emb FROM core_chunks WHERE root=? AND emb IS NOT NULL AND emb_model=?", (key, e[2])).fetchall()
                scored = sorted(((_cos(qv, _unpack(r["emb"])), r) for r in rows), key=lambda x: -x[0])[:k * 2]
                lists.append([{"id": f"c{r['id']}", "kind": r["kind"], "source": r["source"], "line": r["line"], "text": r["text"], "cos": round(s, 3)}
                              for s, r in scored if r["kind"] in want])
            except Exception:  # noqa: retrieval never fails the task
                pass
    fused: dict[str, dict] = {}
    for lst in lists:
        for rank, h in enumerate(lst):
            f = fused.setdefault(h["id"], {**h, "score": 0.0})
            f["score"] += 1.0 / (60 + rank)
            f.update({kk: vv for kk, vv in h.items() if kk in ("cos", "bm25")})
    return sorted(fused.values(), key=lambda h: -h["score"])[:k]


async def context_pack(query: str, root: str | None, budget_chars: int = 9000) -> tuple[str, list[dict]]:
    """The memory block an agent gets at the start of a task: matching decisions/notes, preferences, files and earlier chats."""
    hits = await search(query, k=10, root=root)
    out, used = [], 0
    for h in hits:
        piece = f"[{h['kind']} · {h['source']}{':' + str(h['line']) if h.get('line') else ''}]\n{h['text'][:1800]}"
        if used + len(piece) > budget_chars:
            break
        out.append(piece)
        used += len(piece)
    return "\n\n".join(out), hits


# ------------------------------------------------------------------ context compression (short-term memory)
def estimate_tokens(messages: list[dict]) -> int:
    n = 0
    for m in messages:
        n += len(m.get("content") or "") / 3.6 + 8
        n += sum(len(str(tc.get("arguments"))) / 3.6 for tc in m.get("tool_calls") or [])
        n += 800 * len(m.get("images") or [])
    return int(n)


async def compress(messages: list[dict], provider, model: str, keep_recent: int = 8, options: dict | None = None) -> tuple[list[dict], dict]:
    """Summarise everything between the system/first-user messages and the newest `keep_recent` messages into one note.
    Tool outputs are summarised with the files, results and errors they showed. Returns (messages, report)."""
    if len(messages) <= keep_recent + 2:
        return messages, {"compressed": 0}
    head = [m for m in messages[:2]]
    cut = len(messages) - keep_recent
    while cut < len(messages) and messages[cut]["role"] == "tool":   # never split a tool call from its results
        cut += 1
    middle, tail = messages[2:cut], messages[cut:]
    if not middle:
        return messages, {"compressed": 0}
    convo = "\n\n".join(f"{m['role'].upper()}{' (' + m.get('name', '') + ')' if m['role'] == 'tool' else ''}: "
                        f"{(m.get('content') or '')[:3000]}" + (f"\nTOOL CALLS: {[tc['name'] + str(tc.get('arguments'))[:200] for tc in m['tool_calls']]}" if m.get("tool_calls") else "")
                        for m in middle)
    prompt = ("Summarise this part of an agent's work log so it can replace it. Keep every fact needed to continue: files read (paths, key "
              "contents), files changed and how, commands run and their real results (pass/fail, errors), decisions, and what is still to do. "
              "Do not invent anything. Short bullet points.\n\n" + convo[-60000:])
    text = ""
    async for ev in provider.chat(model, [{"role": "user", "content": prompt}], None, {**(options or {}), "think": False, "temperature": 0, "max_tokens": 1500}):
        if ev["type"] == "token":
            text += ev["text"]
        elif ev["type"] == "error":
            text = ""
            break
    if not text.strip():   # the model could not summarise: keep tool outputs short instead (still no loss of the newest messages)
        text = "\n".join(f"- {m['role']}: {(m.get('content') or '')[:300]}" for m in middle)[-8000:]
    note = {"role": "user", "content": "(Summary of your earlier work in this step, compressed to save context:)\n" + text.strip()}
    return head + [note] + tail, {"compressed": len(middle), "summary_chars": len(text)}
