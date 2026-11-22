"""ProjectMemoryManager: one permanent project per chat and per All Sides workspace.

What a project remembers (all on disk, in projects.db and the project's folder): original uploads, every generated or corrected
picture with its prompt, model, settings, seed and parent, the slots' current / approved versions, pinned instructions, decisions,
corrections, summaries made when a chat outgrew its context, and the workflow state. Every change is written when it happens
(SQLite transaction + project.json snapshot), so there is no unsaved state to lose. A project is gone only when it is deleted.
"""
import json
import shutil
import time
import zipfile
from pathlib import Path

from .. import config as C, db
from . import projectdb as P
from . import refimages, versions

IMPORTANT = {"generation", "correction", "approve", "unapprove", "decision", "stage", "restore", "replace", "instruction", "summary",
             "saved", "model", "error"}


# ------------------------------------------------------------------ projects
def create(name: str, kind: str, conversation_id: str | None = None, state: dict | None = None, settings: dict | None = None) -> dict:
    pid = P.new_id()
    with P.tx() as c:
        c.execute("INSERT INTO projects(id,name,kind,conversation_id,created,updated,state,settings) VALUES(?,?,?,?,?,?,?,?)",
                  (pid, (name or "Untitled project").strip()[:80], kind, conversation_id, P.now(), P.now(), P.dumps(state or {}),
                   P.dumps(settings or {})))
    P.project_dir(pid).joinpath("images").mkdir(parents=True, exist_ok=True)
    event(pid, "stage", f"project created ({kind})")
    return get(pid)


def get(pid: str) -> dict | None:
    return P.q1("SELECT * FROM projects WHERE id=?", (pid,))


def require(pid: str) -> dict:
    p = get(pid)
    if not p:
        raise KeyError("project not found")
    return p


def projects(kind: str | None = None) -> list[dict]:
    rows = P.q("SELECT * FROM projects" + (" WHERE kind=?" if kind else "") + " ORDER BY updated DESC", (kind,) if kind else ())
    for r in rows:
        r["images"] = P.conn().execute("SELECT COUNT(*) FROM images WHERE project_id=?", (r["id"],)).fetchone()[0]
    return rows


def for_conversation(cid: str, create_missing: bool = True) -> dict | None:
    p = P.q1("SELECT * FROM projects WHERE conversation_id=?", (cid,))
    if p or not create_missing:
        return p
    conv = db.get_conversation(cid) or {}
    try:
        return create(conv.get("title") or "Chat", "chat", cid)
    except Exception:   # created at the same moment by another request (unique index on conversation_id)
        return P.q1("SELECT * FROM projects WHERE conversation_id=?", (cid,))


def update_state(pid: str, **kw) -> dict:
    with P.tx() as c:
        cur = json.loads(c.execute("SELECT state FROM projects WHERE id=?", (pid,)).fetchone()[0] or "{}")
        cur.update(kw)
        c.execute("UPDATE projects SET state=?, updated=? WHERE id=?", (P.dumps(cur), P.now(), pid))
    return cur


def update_settings(pid: str, settings: dict) -> dict:
    with P.tx() as c:
        cur = json.loads(c.execute("SELECT settings FROM projects WHERE id=?", (pid,)).fetchone()[0] or "{}")
        cur.update(settings)
        c.execute("UPDATE projects SET settings=?, updated=? WHERE id=?", (P.dumps(cur), P.now(), pid))
    return cur


def rename(pid: str, name: str):
    with P.tx() as c:
        c.execute("UPDATE projects SET name=?, updated=? WHERE id=?", (name.strip()[:80] or "Untitled project", P.now(), pid))


# ------------------------------------------------------------------ history
def event(pid: str, kind: str, text: str, data: dict | None = None):
    with P.tx() as c:
        c.execute("INSERT INTO events(project_id,ts,kind,text,data) VALUES(?,?,?,?,?)", (pid, P.now(), kind, text[:4000], P.dumps(data or {})))
        c.execute("UPDATE projects SET updated=? WHERE id=?", (P.now(), pid))
    if kind in IMPORTANT:
        snapshot(pid)


def events(pid: str, limit: int = 300, kinds: tuple | None = None) -> list[dict]:
    sql = "SELECT * FROM events WHERE project_id=?" + (f" AND kind IN ({','.join('?' * len(kinds))})" if kinds else "") + " ORDER BY id DESC LIMIT ?"
    return P.q(sql, (pid, *(kinds or ()), limit))


# ------------------------------------------------------------------ pinned instructions (never dropped from a request)
def add_instruction(pid: str, text: str, source: str = "user") -> dict | None:
    t = " ".join((text or "").split())[:600]
    if len(t) < 3 or any(i["text"].lower() == t.lower() for i in instructions(pid)):
        return None
    iid = P.new_id()
    with P.tx() as c:
        c.execute("INSERT INTO instructions(id,project_id,text,source,created) VALUES(?,?,?,?,?)", (iid, pid, t, source, P.now()))
    event(pid, "instruction", f"pinned: {t}", {"id": iid, "source": source})
    return P.q1("SELECT * FROM instructions WHERE id=?", (iid,))


def remove_instruction(pid: str, iid: str) -> bool:
    with P.tx() as c:
        n = c.execute("DELETE FROM instructions WHERE id=? AND project_id=?", (iid, pid)).rowcount
    if n:
        event(pid, "instruction", "unpinned an instruction", {"id": iid})
    return bool(n)


def instructions(pid: str) -> list[dict]:
    return P.q("SELECT * FROM instructions WHERE project_id=? ORDER BY created", (pid,))


# ------------------------------------------------------------------ summaries (context compaction)
def add_summary(pid: str, upto: str, upto_ts: float, text: str, tokens: int, model: str) -> dict:
    sid = P.new_id()
    with P.tx() as c:
        c.execute("INSERT INTO summaries(id,project_id,upto,upto_ts,text,tokens,model,created) VALUES(?,?,?,?,?,?,?,?)",
                  (sid, pid, upto, upto_ts, text, tokens, model, P.now()))
    event(pid, "summary", f"conversation up to {time.strftime('%d %b %H:%M', time.localtime(upto_ts))} summarised ({tokens:,} tokens)", {"id": sid})
    return P.q1("SELECT * FROM summaries WHERE id=?", (sid,))


def latest_summary(pid: str) -> dict | None:
    return P.q1("SELECT * FROM summaries WHERE project_id=? ORDER BY upto_ts DESC LIMIT 1", (pid,))


# ------------------------------------------------------------------ pictures
def images(pid: str, role: str | None = None, slot: str | None = None) -> list[dict]:
    sql, args = "SELECT * FROM images WHERE project_id=?", [pid]
    if role:
        sql, args = sql + " AND role=?", args + [role]
    if slot:
        sql, args = sql + " AND slot=?", args + [slot]
    return P.q(sql + " ORDER BY created", args)


def originals(pid: str) -> list[dict]:
    return images(pid, role="original")


def slots(pid: str) -> dict[str, dict]:
    return {s["slot"]: s for s in P.q("SELECT * FROM slots WHERE project_id=?", (pid,))}


def latest_generated(pid: str) -> dict | None:
    return P.q1("SELECT * FROM images WHERE project_id=? AND role!='original' ORDER BY created DESC LIMIT 1", (pid,))


def latest_accepted(pid: str) -> dict | None:
    """The newest picture the user approved (any slot)."""
    return P.q1("SELECT i.* FROM slots s JOIN images i ON i.id=s.approved_id WHERE s.project_id=? ORDER BY s.updated DESC LIMIT 1", (pid,))


def approved(pid: str) -> list[dict]:
    return P.q("SELECT i.* FROM slots s JOIN images i ON i.id=s.approved_id WHERE s.project_id=? ORDER BY i.slot", (pid,))


def add_original(pid: str, src_path: str, asset_id: str | None = None, prompt: str = "") -> dict:
    img = refimages.store_file(pid, src_path, role="original", slot="original", version=versions.next_version(pid, "original"),
                               user_prompt=prompt, model="user upload", asset_id=asset_id, register_asset=not asset_id)
    if not versions.slot(pid, "original")["current_id"]:
        versions.set_slot(pid, "original", current_id=img["id"], approved_id=img["id"], status="approved")
    event(pid, "upload", f"original reference stored: {Path(img['path']).name} ({img['width']}x{img['height']}, sha256 {img['sha256'][:12]})",
          {"image": img["id"]})
    return img


def file_of(pid: str, iid: str) -> Path:
    img = refimages.get(iid)
    if not img or img["project_id"] != pid:
        raise KeyError("image not found")
    return Path(img["path"])


# ------------------------------------------------------------------ save / export / delete
def snapshot(pid: str) -> Path | None:
    """project.json in the project folder: a readable copy of everything in the database for this project."""
    p = get(pid)
    if not p:
        return None
    base = P.project_dir(pid)
    data = {"project": p, "slots": slots(pid),
            "images": [{**i, "file": Path(i["path"]).relative_to(base).as_posix() if Path(i["path"]).is_relative_to(base) else i["path"]}
                       for i in images(pid)],
            "instructions": instructions(pid), "summaries": P.q("SELECT * FROM summaries WHERE project_id=? ORDER BY upto_ts", (pid,)),
            "events": list(reversed(events(pid, 2000))), "saved": P.now()}
    path = base / "project.json"
    P.write_atomic(path, json.dumps(data, indent=1, ensure_ascii=False, default=str).encode("utf-8"))
    return path


def save(pid: str) -> dict:
    require(pid)
    event(pid, "saved", "project saved")
    bad = [i["id"] for i in images(pid) if not refimages.intact(i)]
    return {"saved": True, "snapshot": str(P.project_dir(pid) / "project.json"), "images": len(images(pid)), "damaged_images": bad}


def export(pid: str) -> Path:
    p = require(pid)
    snapshot(pid)
    out = C.EXPORTS / "projects"
    out.mkdir(parents=True, exist_ok=True)
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in p["name"])[:40] or "project"
    zp = out / f"{safe}_{pid}.zip"
    tmp = zp.with_suffix(".tmp")
    base = P.project_dir(pid)
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(base / "project.json", "project.json")
        for i in images(pid):
            f = Path(i["path"])
            if f.is_file():
                z.write(f, "images/" + f.name)
        if p.get("conversation_id"):
            msgs = [{k: m[k] for k in ("role", "content", "created")} | {"meta": {k: v for k, v in m["meta"].items() if k != "thinking"}}
                    for m in db.list_messages(p["conversation_id"])]
            z.writestr("conversation.json", json.dumps(msgs, indent=1, ensure_ascii=False, default=str))
    tmp.replace(zp)
    event(pid, "export", f"exported to {zp}")
    return zp


def delete(pid: str, delete_conversation: bool = False) -> dict:
    """Removes the project's rows, its folder (pictures, project.json) and the asset entries made for its pictures.
    With delete_conversation the linked chat (messages) is deleted too. Returns what was removed."""
    p = require(pid)
    imgs = images(pid)
    own_assets = [i["asset_id"] for i in imgs if i["asset_id"] and (db.get_asset(i["asset_id"]) or {}).get("meta", {}).get("project") == pid]
    with P.tx() as c:
        rows = {t: c.execute(f"DELETE FROM {t} WHERE project_id=?", (pid,)).rowcount for t in ("images", "slots", "events", "instructions", "summaries")}
        rows["projects"] = c.execute("DELETE FROM projects WHERE id=?", (pid,)).rowcount
    files = 0
    base = P.project_dir(pid)
    if base.exists():
        for f in base.rglob("*"):
            if f.is_file():
                refimages.unlink(f)   # also clears the read-only flag of originals
                files += 1
        shutil.rmtree(base, ignore_errors=True)
    if own_assets:
        c = db.conn()
        c.execute(f"DELETE FROM assets WHERE id IN ({','.join('?' * len(own_assets))})", own_assets)
        c.commit()
    conv = False
    if delete_conversation and p.get("conversation_id") and db.get_conversation(p["conversation_id"]):
        db.delete_conversation(p["conversation_id"])
        conv = True
    return {"deleted": pid, "name": p["name"], "rows": rows, "files_removed": files, "folder_removed": not base.exists(),
            "asset_entries_removed": len(own_assets), "conversation_deleted": conv}
