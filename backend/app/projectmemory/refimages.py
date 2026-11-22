"""ReferenceImageManager: stores every picture a project uses (uploads, generated views, corrections) as its own file.

An original upload is copied into the project, hashed (sha256), measured and made read-only; nothing ever writes to it again.
The same picture added twice to the same slot is stored once (same hash), so it is never attached to a request twice.
"""
import hashlib
import io
import os
import stat
from pathlib import Path

from PIL import Image

from .. import db
from . import projectdb as P

EXT = {"PNG": ".png", "JPEG": ".jpg", "WEBP": ".webp", "BMP": ".bmp", "GIF": ".gif"}


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def inspect(data: bytes) -> dict:
    """Fails on anything that is not a readable picture."""
    with Image.open(io.BytesIO(data)) as im:
        im.verify()
    with Image.open(io.BytesIO(data)) as im:
        return {"width": im.width, "height": im.height, "format": im.format or "PNG", "mode": im.mode}


def store(pid: str, data: bytes, *, role: str, slot: str, version: int, prompt: str = "", user_prompt: str = "", model: str = "",
          settings: dict | None = None, seed: int | None = None, parent_id: str | None = None, sources: list | None = None,
          job_id: str | None = None, checks: dict | None = None, register_asset: bool = True, asset_id: str | None = None) -> dict:
    """Write the file and its row in one go. Returns the image row. role: original | view | correction | upload | generated."""
    info = inspect(data)
    digest = hashlib.sha256(data).hexdigest()
    same = P.q1("SELECT * FROM images WHERE project_id=? AND slot=? AND sha256=?", (pid, slot, digest))
    if same:
        return same
    d = P.project_dir(pid) / "images"
    path = d / f"{slot}_v{version}_{digest[:10]}{EXT.get(info['format'], '.png')}"
    P.write_atomic(path, data)
    if role == "original":
        os.chmod(path, stat.S_IREAD | stat.S_IRGRP | stat.S_IROTH)   # read-only: the original is never modified
    if register_asset and not asset_id:   # an asset id lets the existing viewers, the 3D pipeline and the Task Manager open the file
        asset_id = db.add_asset("image", path, "image/" + info["format"].lower().replace("jpg", "jpeg"),
                                {"for": "project-memory", "project": pid, "slot": slot, "version": version, "width": info["width"],
                                 "height": info["height"], "prompt": user_prompt or prompt, "engine": model, "seed": seed})["id"]
    iid = P.new_id()
    try:
        with P.tx() as c:
            c.execute("INSERT INTO images(id,project_id,role,slot,version,parent_id,sources,path,sha256,width,height,bytes,prompt,user_prompt,"
                      "model,settings,seed,asset_id,job_id,checks,created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (iid, pid, role, slot, version, parent_id, P.dumps(sources or []), str(path), digest, info["width"], info["height"],
                       len(data), prompt, user_prompt, model, P.dumps(settings or {}), seed, asset_id, job_id, P.dumps(checks or {}), P.now()))
            c.execute("UPDATE projects SET updated=? WHERE id=?", (P.now(), pid))
    except BaseException:
        unlink(path)
        raise
    return P.q1("SELECT * FROM images WHERE id=?", (iid,))


def store_file(pid: str, src, **kw) -> dict:
    return store(pid, Path(src).read_bytes(), **kw)


def get(iid: str) -> dict | None:
    return P.q1("SELECT * FROM images WHERE id=?", (iid,))


def by_asset(pid: str, asset_id: str) -> dict | None:
    return P.q1("SELECT * FROM images WHERE project_id=? AND asset_id=? ORDER BY created LIMIT 1", (pid, asset_id))


def unlink(path):
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        Path(path).unlink()
    except FileNotFoundError:
        pass


def intact(img: dict) -> bool:
    """The file still exists and still has the hash recorded when it was stored."""
    p = Path(img["path"])
    return p.is_file() and sha256_file(p) == img["sha256"]
