"""CAD projects on disk, every version kept: E:\\GodsEye\\cad\\<id>\\
  project.json                 name, prompt, reference images, agent, versions, current version, exports, memory project id
  refs\\                        the uploaded reference images (copies; they stay linked to the project)
  vNNN\\spec.json               the design specification of that version (source of truth)
  vNNN\\model.FCStd             FreeCAD document: parameter spreadsheet, bodies, feature history (opens in FreeCAD)
  vNNN\\result.json             feature tree + validation report      vNNN\\view.json   viewer data
  exports\\<stamp>\\             exported files + export.json (settings and the read-back checks)
A version is 'valid' only when FreeCAD built every feature; a failed rebuild is kept as a failed version and the current version
does not move, so the previous valid model is never lost. Each project is also registered in God's Eye's project memory (kind 'cad')
with its events, so it shows with the other projects and survives switching AI providers (the spec is plain JSON, not tied to a model).
"""
from __future__ import annotations

import json
import shutil
import time
import uuid
from pathlib import Path

from .. import config as C

ROOT = C.DATA_ROOT / "cad"


def _dir(pid: str) -> Path:
    if not pid or "/" in pid or "\\" in pid or ".." in pid:
        raise ValueError("bad project id")
    return ROOT / pid


def load(pid: str) -> dict:
    p = _dir(pid) / "project.json"
    if not p.is_file():
        raise FileNotFoundError(f"no CAD project {pid}")
    return json.loads(p.read_text(encoding="utf-8"))


def save(proj: dict) -> dict:
    proj["updated"] = time.time()
    d = _dir(proj["id"])
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "project.json.tmp"
    tmp.write_text(json.dumps(proj, indent=1), encoding="utf-8")
    tmp.replace(d / "project.json")
    return proj


def create(name: str, prompt: str, images: list[Path], units: str = "mm", agent: str = "auto") -> dict:
    pid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    d = _dir(pid)
    (d / "refs").mkdir(parents=True, exist_ok=True)
    refs = []
    for i, p in enumerate(images):
        dst = d / "refs" / f"ref{i + 1}{Path(p).suffix.lower() or '.png'}"
        shutil.copyfile(p, dst)
        refs.append(dst.name)
    proj = {"id": pid, "name": (name or prompt[:60] or "CAD design").strip()[:80], "prompt": prompt, "images": refs, "units": units, "agent": agent,
            "created": time.time(), "versions": [], "current": None, "exports": [], "draft": None, "memory_project": None}
    try:
        from ..projectmemory import memory as PM
        mp = PM.create(proj["name"], "cad", state={"cad_project": pid})
        proj["memory_project"] = mp["id"]
        PM.event(mp["id"], "instruction", prompt[:2000], {"images": refs})
    except Exception:  # noqa: project memory is a bonus; the CAD project itself is complete without it
        pass
    return save(proj)


def remember(proj: dict, kind: str, text: str, data: dict | None = None):
    if not proj.get("memory_project"):
        return
    try:
        from ..projectmemory import memory as PM
        PM.event(proj["memory_project"], kind, text, data)
    except Exception:  # noqa
        pass


def ref_paths(proj: dict) -> list[Path]:
    return [_dir(proj["id"]) / "refs" / r for r in proj.get("images") or []]


def new_version_dir(proj: dict) -> tuple[int, Path]:
    n = len(proj["versions"]) + 1
    d = _dir(proj["id"]) / f"v{n:03d}"
    d.mkdir(parents=True, exist_ok=True)
    return n, d


def version_dir(proj: dict, n: int) -> Path:
    return _dir(proj["id"]) / f"v{n:03d}"


def list_projects() -> list[dict]:
    out = []
    if ROOT.is_dir():
        for d in sorted(ROOT.iterdir(), reverse=True):
            f = d / "project.json"
            if f.is_file():
                try:
                    p = json.loads(f.read_text(encoding="utf-8"))
                    cur = next((v for v in p["versions"] if v["n"] == p.get("current")), None)
                    out.append({"id": p["id"], "name": p["name"], "updated": p.get("updated"), "versions": len(p["versions"]), "current": p.get("current"),
                                "status": (cur or {}).get("status"), "components": (cur or {}).get("components")})
                except (OSError, ValueError, KeyError):
                    pass
    return out


def delete(pid: str):
    shutil.rmtree(_dir(pid))
