"""Storage management: where God's Eye keeps its data, how much it uses, size limit, cache pruning and safe deletes."""
import json, os, shutil, sqlite3, time
from pathlib import Path
from . import config as C, db


class StorageFull(RuntimeError):
    pass


def _size(p: Path) -> int:
    if p.is_file():
        try:
            return p.stat().st_size
        except OSError:
            return 0
    total = 0
    for root, _, files in os.walk(p):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def usage() -> dict:
    parts = {
        "images": _size(C.IMAGES), "videos": _size(C.VIDEOS), "models3d": _size(C.MODELS3D),
        "uploads": _size(C.UPLOADS), "database": _size(C.DB_PATH.parent), "cache": _size(C.CACHE_DIR), "exports": _size(C.EXPORTS),
        "projects": _size(C.DATA_ROOT / "projects"),   # project memory (chats and All Sides): pictures + projects.db
    }
    total = sum(parts.values())
    lim = C.storage_limit_gb()
    try:
        du = shutil.disk_usage(C.DATA_ROOT.anchor or str(C.DATA_ROOT))
        disk = {"free": du.free, "total": du.total}
    except Exception:
        disk = {"free": 0, "total": 0}
    return {"root": str(C.DATA_ROOT), "parts": parts, "total": total, "limit_gb": lim,
            "limit_bytes": int(lim * 2**30), "over": bool(lim and total >= lim * 2**30), "disk": disk}


_usage_cache = {"t": 0.0, "u": None}
USAGE_CACHE_S = 120   # walking the data folder took 6.3 s (19 Nov 2026) and ran before EVERY job, so each Generate waited for it


def check_space(min_free_gb: float = 2.0):
    """Raise StorageFull before starting media jobs when over the user's limit or the disk is nearly full.
    The folder total is reused for USAGE_CACHE_S seconds; the drive's free space is read fresh every time."""
    import shutil
    now = time.time()
    if _usage_cache["u"] is None or now - _usage_cache["t"] > USAGE_CACHE_S:
        _usage_cache.update(u=usage(), t=now)
    u = dict(_usage_cache["u"])
    try:
        du = shutil.disk_usage(u["root"])
        u["disk"] = {**u.get("disk", {}), "total": du.total, "free": du.free}
    except OSError:
        pass
    if u["over"]:
        raise StorageFull(f"Storage limit reached ({u['total'] / 2**30:.1f} of {u['limit_gb']:g} GB used in {u['root']}). "
                          "Delete some images, videos or 3D models, or raise the limit in Settings > Performance & storage.")
    if u["disk"]["total"] and u["disk"]["free"] < min_free_gb * 2**30:
        raise StorageFull(f"Only {u['disk']['free'] / 2**30:.1f} GB free on the drive holding {u['root']}.")


# ---------------------------------------------------------------- cache
def prune_cache(max_age_hours: float = 24, include_comfy_inputs: bool = True) -> dict:
    """Remove temporary files: God's Eye cache and the staged ge_* inputs it copied into ComfyUI's input folder."""
    cutoff = time.time() - max_age_hours * 3600
    freed = n = 0
    dirs = [C.CACHE_DIR]
    for d in dirs:
        for f in d.rglob("*") if d.exists() else []:
            try:
                if f.is_file() and f.stat().st_mtime < cutoff:
                    freed += f.stat().st_size; f.unlink(); n += 1
            except OSError:
                pass
    if include_comfy_inputs and C.COMFY_IN.exists():
        for f in C.COMFY_IN.glob("ge_*"):
            try:
                if f.is_file() and f.stat().st_mtime < cutoff:
                    freed += f.stat().st_size; f.unlink(); n += 1
            except OSError:
                pass
    return {"files": n, "freed": freed}


# ---------------------------------------------------------------- moving the data root
def move_root(new_root: str) -> dict:
    """Move all God's Eye data to another folder and rewrite stored paths. The caller must restart the backend afterwards."""
    new = Path(new_root).expanduser()
    old = C.DATA_ROOT
    if not new.is_absolute():
        raise ValueError("Enter a full path such as E:\\GodsEye")
    if new.resolve() == old.resolve():
        return {"moved": False, "root": str(old)}
    if str(new.resolve()).lower().startswith(str(old.resolve()).lower() + os.sep) or str(old.resolve()).lower().startswith(str(new.resolve()).lower() + os.sep):
        raise ValueError("The new folder cannot be inside the old one (or the other way round).")
    new.mkdir(parents=True, exist_ok=True)
    if any(new.iterdir()):
        raise ValueError("The new folder is not empty. Choose an empty folder.")
    need = _size(old)
    if shutil.disk_usage(new.anchor or str(new)).free < need + 2**30:
        raise ValueError("Not enough free space on the target drive.")
    # close our DB connection (WAL checkpoint) before copying
    try:
        c = db.conn(); c.execute("PRAGMA wal_checkpoint(TRUNCATE)"); c.close(); db._local.c = None
    except Exception:
        pass
    for item in old.iterdir():
        shutil.move(str(item), str(new / item.name))
    # rewrite absolute paths stored in the database
    o, n = str(old), str(new)
    con = sqlite3.connect(new / "database" / "godseye.db")
    changed = 0
    esc = lambda x: x.replace("\\", "\\\\")
    for table, col in (("assets", "path"), ("assets", "meta"), ("messages", "meta"), ("jobs", "params"), ("jobs", "result")):
        for rid, v in con.execute(f"select rowid,{col} from {table}").fetchall():
            if v and (o in v or esc(o) in v):
                con.execute(f"update {table} set {col}=? where rowid=?", (v.replace(esc(o), esc(n)).replace(o, n), rid)); changed += 1
    con.commit(); con.close()
    C.save_storage(data_root=str(new))
    try:
        old.rmdir()
    except OSError:
        pass
    return {"moved": True, "root": str(new), "rows": changed, "restart": True}


# ---------------------------------------------------------------- deletes
def _inside(p: Path, root: Path) -> bool:
    try:
        p.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _strip_media(match) -> int:
    """Remove media entries from message meta where match(media_dict) is true. Returns number of entries removed."""
    removed = 0
    con = db.conn()
    for r in con.execute("select id, meta from messages where meta like '%\"media\"%'").fetchall():
        try:
            meta = json.loads(r["meta"] or "{}")
        except Exception:
            continue
        media = meta.get("media") or []
        keep = [m for m in media if not match(m)]
        if len(keep) != len(media):
            removed += len(media) - len(keep)
            meta["media"] = keep
            meta.setdefault("deleted_media", 0)
            meta["deleted_media"] += len(media) - len(keep)
            con.execute("update messages set meta=? where id=?", (json.dumps(meta), r["id"]))
    con.commit()
    return removed


def delete_asset(aid: str) -> dict:
    a = db.get_asset(aid)
    if not a:
        raise KeyError("asset not found")
    p = Path(a["path"])
    freed = 0
    if a["kind"] == "model3d":
        return delete_model3d(p.parent.name, via="asset delete")
    if p.is_file() and any(_inside(p, r) for r in (C.IMAGES, C.VIDEOS, C.UPLOADS)):
        freed = p.stat().st_size
        p.unlink()
    db.conn().execute("delete from assets where id=?", (aid,)); db.conn().commit()
    refs = _strip_media(lambda m: m.get("asset_id") == aid)
    return {"ok": True, "freed": freed, "message_refs": refs}


class ModelInUse(RuntimeError):
    """A queued or running job works on this model: deleting it now would leave the job writing into a removed folder."""


def model_usage(name: str) -> list[dict]:
    """Where a 3D model is used: Reference Studio projects (as a part, reference, view or assembled model), All Sides projects, and
    assembled models built from it. Shown before a delete, and written into the deletion log."""
    out = []
    try:
        from . import refstudio
        for pr in refstudio.projects():
            try:
                d = refstudio.load(pr["id"])
            except Exception:  # noqa
                continue
            for m in refstudio.model_results(d):
                if m.get("name") == name:
                    out.append({"kind": "Reference Studio", "project": pr["id"], "project_name": d.get("name"),
                                "as": m.get("label") or m.get("source"), "job": m.get("job") if isinstance(m.get("job"), str) else None})
    except Exception:  # noqa
        pass
    try:
        from .projectmemory import memory
        from .allsides import reconstruction
        for pr in memory.projects("allsides"):
            try:
                for m in reconstruction.results(pr["id"]):
                    if m.get("model_name") == name:
                        out.append({"kind": "All Sides", "project": pr["id"], "project_name": pr.get("name"), "as": "3D model from the views",
                                    "job": m.get("job")})
            except Exception:  # noqa
                continue
    except Exception:  # noqa
        pass
    for rep in C.MODELS3D.glob("*/report.json"):
        if rep.parent.name == name:
            continue
        try:
            parts = (json.loads(rep.read_text(encoding="utf-8")) or {}).get("parts_from") or {}
        except (OSError, ValueError):
            continue
        for part, src in parts.items():
            if src == name:
                out.append({"kind": "Assembled model", "project": None, "project_name": rep.parent.name, "as": f"part '{part}'", "job": None})
    return out


def _deletion_log(line: dict):
    try:
        f = C.DATA_ROOT / "logs" / "deletions.log"
        f.parent.mkdir(parents=True, exist_ok=True)
        with open(f, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"time": time.strftime("%Y-%m-%d %H:%M:%S"), **line}, default=str) + "\n")
    except OSError:
        pass


def delete_model3d(name: str, via: str = "api") -> dict:
    d = C.MODELS3D / name
    if not _inside(d, C.MODELS3D) or d.resolve() == C.MODELS3D.resolve() or name.startswith("."):
        raise ValueError("bad model name")
    from . import jobs
    busy = [j for j in jobs._jobs.values() if j["status"] in ("queued", "running") and (j.get("params") or {}).get("name") == name
            and j["kind"] in ("retopo3d", "edit3d")]
    if busy:
        raise ModelInUse(f"{name} is being {'rebuilt' if busy[0]['kind'] == 'retopo3d' else 'edited'} by task {busy[0]['id']} "
                         f"({busy[0]['status']}): cancel it or wait for it before deleting the model")
    used = model_usage(name)
    freed = _size(d) if d.exists() else 0
    glb = str(d / "model.glb")
    ids = [r["id"] for r in db.conn().execute("select id from assets where path=? or path like ?", (glb, str(d) + "\\%")).fetchall()]
    for i in ids:
        db.conn().execute("delete from assets where id=?", (i,))
    db.conn().commit()
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)
    refs = _strip_media(lambda m: m.get("type") == "model3d" and (m.get("asset_id") in ids or str(m.get("dir", "")).lower() == str(d).lower()))
    # 19 Nov 2026: the desk fan's eight models were deleted and nothing recorded when, from where, or which projects used them
    _deletion_log({"model": name, "via": via, "freed_mb": round(freed / 2**20, 1), "asset_ids": ids,
                   "used_by": [f"{u['kind']} '{u.get('project_name')}' ({u['as']})" for u in used]})
    return {"ok": True, "freed": freed, "message_refs": refs, "was_used_by": used}
