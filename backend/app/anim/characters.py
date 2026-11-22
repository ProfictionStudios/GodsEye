"""Shared characters for Mesh2Motion Studio and RGB Mocap Studio: E:\\GodsEye\\characters\\<id>\\
  character.json   name, source, original file, versions, current version, motions, history
  original.<ext>   the imported model, never modified
  vNNN.glb         every rigged / animated / retargeted / mocap result is a new version (recoverable; nothing is overwritten)
  motions\\         captured or generated motion data (JSON joint tracks), mocap source videos
Each version is analysed in Blender (skeleton, skin, animations, pose type) and can be deformation-tested."""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path

from .. import config as C

ROOT = C.DATA_ROOT / "characters"
HERE = Path(__file__).parent
_BLENDER_SLOTS = threading.Semaphore(2)   # at most two headless Blender runs at once (analyses, tests, retargets, exports); others wait their turn


def _dir(cid: str) -> Path:
    if not cid or any(c in cid for c in "/\\.:"):
        raise ValueError("bad character id")
    return ROOT / cid


def load(cid: str) -> dict:
    f = _dir(cid) / "character.json"
    if not f.is_file():
        raise FileNotFoundError(f"no character {cid}")
    return json.loads(f.read_text(encoding="utf-8"))


def save(ch: dict) -> dict:
    ch["updated"] = time.time()
    d = _dir(ch["id"])
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "character.json.tmp"
    tmp.write_text(json.dumps(ch, indent=1), encoding="utf-8")
    tmp.replace(d / "character.json")
    return ch


def list_all() -> list[dict]:
    out = []
    if ROOT.is_dir():
        for d in sorted(ROOT.iterdir(), reverse=True):
            try:
                c = json.loads((d / "character.json").read_text(encoding="utf-8"))
                cur = next((v for v in c["versions"] if v["n"] == c.get("current")), None)
                out.append({"id": c["id"], "name": c["name"], "updated": c.get("updated"), "versions": len(c["versions"]), "current": c.get("current"),
                            "rigged": (cur or c.get("original_analysis") or {}).get("analysis", {}).get("rigged") if cur else (c.get("original_analysis") or {}).get("rigged"),
                            "motions": len(c.get("motions") or [])})
            except (OSError, ValueError, KeyError):
                pass
    return out


def run_blender(mode: str, path: Path, timeout: int = 600, extra: list[str] | None = None, script: str = "blender_rig.py") -> dict:
    from .. import services
    b = services.find_blender()
    if not b:
        return {"ok": False, "error": "Blender is not installed"}
    with tempfile.TemporaryDirectory(prefix="ge_rig_") as d:
        out = Path(d) / "r.json"
        try:
            with _BLENDER_SLOTS:
              subprocess.run([b["exe"], "-b", "--factory-startup", "--python", str(HERE / script), "--", mode, str(path), str(out), *(extra or [])],
                           capture_output=True, text=True, timeout=timeout, creationflags=0x08000000, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": f"Blender did not finish within {timeout} s"}
        if not out.is_file():
            return {"ok": False, "error": "Blender stopped without a result"}
        return json.loads(out.read_text(encoding="utf-8"))


def create(name: str, src: Path, source: str) -> dict:
    cid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    d = _dir(cid)
    d.mkdir(parents=True, exist_ok=True)
    ext = src.suffix.lower() or ".glb"
    orig = d / f"original{ext}"
    shutil.copyfile(src, orig)
    ch = {"id": cid, "name": (name or src.stem)[:80], "source": source, "original": orig.name, "created": time.time(), "versions": [], "current": None,
          "motions": [], "history": [{"t": time.time(), "what": f"imported from {source}"}]}
    ch["original_analysis"] = run_blender("analyse", orig)
    return save(ch)


def add_version(cid: str, data: bytes, kind: str, note: str, filename: str = "") -> dict:
    ch = load(cid)
    n = len(ch["versions"]) + 1
    ext = Path(filename).suffix.lower() if filename else ".glb"
    f = _dir(cid) / f"v{n:03d}{ext if ext in ('.glb', '.fbx', '.gltf', '.bvh') else '.glb'}"
    f.write_bytes(data)
    ana = run_blender("analyse", f) if f.suffix in (".glb", ".fbx", ".gltf") else {}
    ver = {"n": n, "file": f.name, "kind": kind, "note": note[:300], "created": time.time(), "bytes": len(data), "source_file": filename, "analysis": ana}
    ch["versions"].append(ver)
    if ana.get("ok") is not False:
        ch["current"] = n
    ch["history"].append({"t": time.time(), "what": f"v{n} {kind}: {note[:120]}"})
    save(ch)
    try:
        from ..projectmemory import memory as PM
        if not ch.get("memory_project"):
            ch["memory_project"] = PM.create(ch["name"], "character", state={"character": cid})["id"]
            save(ch)
        PM.event(ch["memory_project"], "generation", f"v{n} {kind}: {note[:200]}", {"file": f.name})
    except Exception:  # noqa
        pass
    return ver


def convert_pose(cid: str, which: str, target: str) -> dict:
    """T-pose / A-pose conversion of a rigged version, saved as a new version (the source version is unchanged)."""
    src = file_of(cid, which)
    with tempfile.TemporaryDirectory(prefix="ge_pose_") as d:
        dst = Path(d) / "posed.glb"
        r = run_blender("topose", src, extra=[target, str(dst)])
        if not r.get("ok") or not dst.is_file():
            return {"ok": False, "error": r.get("error") or "conversion failed"}
        note = f"{target.upper()}-pose from {which} (arms were {r['before']['type']}, {r['before']['deg']} deg; now {r['after']['deg']} deg)"
        if r.get("dropped_animations"):
            note += f"; animations made for the old rest pose removed: {', '.join(r['dropped_animations'])[:120]}"
        ver = add_version(cid, dst.read_bytes(), f"{target.upper()}-pose", note, "posed.glb")
    return {"ok": True, "version": ver, "conversion": r}


def file_of(cid: str, which: str) -> Path:
    ch = load(cid)
    if which == "original":
        return _dir(cid) / ch["original"]
    n = ch["current"] if which == "current" else int(which.lstrip("v"))
    v = next((x for x in ch["versions"] if x["n"] == n), None)
    if not v:
        raise FileNotFoundError("no such version")
    return _dir(cid) / v["file"]


def delete(cid: str):
    shutil.rmtree(_dir(cid))
