"""LocalProjectDatabase: project memory metadata in SQLite; the image files live beside it in <data>/projects/<project id>/.

One database file (<data>/projects/projects.db, WAL journal). Every change runs in one transaction (BEGIN IMMEDIATE ... COMMIT,
rolled back on any error), and files are written to a temporary name, flushed to disk and renamed, so a crash never leaves a
half-written picture or a row pointing at a missing file. The database is the source of truth, not a model's context window.
"""
import json
import os
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from .. import config as C

ROOT = C.DATA_ROOT / "projects"
_local = threading.local()
_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, conversation_id TEXT,
    created REAL, updated REAL, state TEXT DEFAULT '{}', settings TEXT DEFAULT '{}');
CREATE UNIQUE INDEX IF NOT EXISTS ux_project_conv ON projects(conversation_id) WHERE conversation_id IS NOT NULL;
CREATE TABLE IF NOT EXISTS images(id TEXT PRIMARY KEY, project_id TEXT NOT NULL, role TEXT NOT NULL, slot TEXT NOT NULL,
    version INTEGER NOT NULL, parent_id TEXT, sources TEXT DEFAULT '[]', path TEXT NOT NULL, sha256 TEXT NOT NULL,
    width INTEGER, height INTEGER, bytes INTEGER, prompt TEXT DEFAULT '', user_prompt TEXT DEFAULT '', model TEXT DEFAULT '',
    settings TEXT DEFAULT '{}', seed INTEGER, asset_id TEXT, job_id TEXT, checks TEXT DEFAULT '{}', created REAL);
CREATE INDEX IF NOT EXISTS ix_images_slot ON images(project_id, slot, version);
CREATE TABLE IF NOT EXISTS slots(project_id TEXT NOT NULL, slot TEXT NOT NULL, current_id TEXT, approved_id TEXT,
    status TEXT DEFAULT 'empty', note TEXT DEFAULT '', updated REAL, PRIMARY KEY(project_id, slot));
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT NOT NULL, ts REAL, kind TEXT, text TEXT,
    data TEXT DEFAULT '{}');
CREATE INDEX IF NOT EXISTS ix_events_project ON events(project_id, id);
CREATE TABLE IF NOT EXISTS instructions(id TEXT PRIMARY KEY, project_id TEXT NOT NULL, text TEXT NOT NULL, source TEXT, created REAL);
CREATE TABLE IF NOT EXISTS summaries(id TEXT PRIMARY KEY, project_id TEXT NOT NULL, upto TEXT, upto_ts REAL, text TEXT,
    tokens INTEGER, model TEXT, created REAL);
"""
JSON_COLS = {"state", "settings", "sources", "checks", "data"}


def db_path() -> Path:
    return ROOT / "projects.db"


def conn() -> sqlite3.Connection:
    """One connection per thread and database file (tests point ROOT somewhere else)."""
    path = str(db_path())
    cache = getattr(_local, "c", None)
    if cache is None or cache[0] != path:
        ROOT.mkdir(parents=True, exist_ok=True)
        c = sqlite3.connect(path, check_same_thread=False, timeout=30, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=FULL")
        c.execute("PRAGMA foreign_keys=ON")
        c.executescript(SCHEMA)
        _local.c = cache = (path, c)
    return cache[1]


@contextmanager
def tx():
    """One write transaction: everything inside commits together or not at all."""
    with _lock:
        c = conn()
        c.execute("BEGIN IMMEDIATE")
        try:
            yield c
            c.execute("COMMIT")
        except BaseException:
            c.execute("ROLLBACK")
            raise


def row(r) -> dict | None:
    if r is None:
        return None
    d = dict(r)
    for k in JSON_COLS & d.keys():
        try:
            d[k] = json.loads(d[k] or ("[]" if k == "sources" else "{}"))
        except (TypeError, ValueError):
            d[k] = [] if k == "sources" else {}
    return d


def q(sql: str, args=()) -> list[dict]:
    return [row(r) for r in conn().execute(sql, args).fetchall()]


def q1(sql: str, args=()) -> dict | None:
    return row(conn().execute(sql, args).fetchone())


def new_id() -> str:
    return uuid.uuid4().hex[:16]


def project_dir(pid: str) -> Path:
    return ROOT / pid


def write_atomic(path: Path, data: bytes):
    """Write to <name>.tmp, flush it to disk, then rename over the target: a reader never sees half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def dumps(v) -> str:
    return json.dumps(v, ensure_ascii=False, default=str)


def now() -> float:
    return time.time()
