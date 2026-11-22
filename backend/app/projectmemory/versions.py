"""ImageVersionManager: every picture in a slot is a numbered version. A new version links to the one it was made from (parent)
and to every picture that was attached to the request (sources), so any version can be traced back to the original upload.
Old versions are never deleted; restoring one only moves the slot's 'current' pointer."""
from . import projectdb as P
from . import refimages


def next_version(pid: str, slot: str) -> int:
    r = P.conn().execute("SELECT COALESCE(MAX(version), 0) FROM images WHERE project_id=? AND slot=?", (pid, slot)).fetchone()
    return int(r[0]) + 1


def slot(pid: str, name: str) -> dict:
    s = P.q1("SELECT * FROM slots WHERE project_id=? AND slot=?", (pid, name))
    return s or {"project_id": pid, "slot": name, "current_id": None, "approved_id": None, "status": "empty", "note": "", "updated": None}


def set_slot(pid: str, name: str, **kw):
    s = {**slot(pid, name), **kw, "updated": P.now()}
    with P.tx() as c:
        c.execute("INSERT INTO slots(project_id,slot,current_id,approved_id,status,note,updated) VALUES(?,?,?,?,?,?,?) "
                  "ON CONFLICT(project_id,slot) DO UPDATE SET current_id=excluded.current_id, approved_id=excluded.approved_id, "
                  "status=excluded.status, note=excluded.note, updated=excluded.updated",
                  (pid, name, s["current_id"], s["approved_id"], s["status"], s["note"] or "", s["updated"]))
        c.execute("UPDATE projects SET updated=? WHERE id=?", (P.now(), pid))


def add(pid: str, slot_name: str, data: bytes, *, role: str = "view", make_current: bool = True, status: str = "generated",
        note: str = "", **kw) -> dict:
    """Store a new version of a slot. The previous current version becomes its parent unless a parent is given."""
    cur = slot(pid, slot_name)
    kw.setdefault("parent_id", cur["current_id"])
    img = refimages.store(pid, data, role=role, slot=slot_name, version=next_version(pid, slot_name), **kw)
    if make_current:
        set_slot(pid, slot_name, current_id=img["id"], status=status, note=note)
    return img


def versions(pid: str, slot_name: str) -> list[dict]:
    return P.q("SELECT * FROM images WHERE project_id=? AND slot=? ORDER BY version", (pid, slot_name))


def restore(pid: str, slot_name: str, iid: str) -> dict:
    img = refimages.get(iid)
    if not img or img["project_id"] != pid or img["slot"] != slot_name:
        raise ValueError("That version does not belong to this view")
    s = slot(pid, slot_name)
    set_slot(pid, slot_name, current_id=iid, status="approved" if s["approved_id"] == iid else "generated", note="")
    return img


def lineage(iid: str) -> list[dict]:
    """The chain from this picture back to the first picture of its line (parent links), newest first."""
    out, seen = [], set()
    while iid and iid not in seen:
        seen.add(iid)
        img = refimages.get(iid)
        if not img:
            break
        out.append(img)
        iid = img["parent_id"]
    return out


def set_checks(iid: str, checks: dict):
    """Store the result of the picture checks on a version (merged with what is there)."""
    img = refimages.get(iid)
    if not img:
        return
    with P.tx() as c:
        c.execute("UPDATE images SET checks=? WHERE id=?", (P.dumps({**(img["checks"] or {}), **checks}), iid))
