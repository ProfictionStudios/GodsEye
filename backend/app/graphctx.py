"""Project knowledge graphs (Graphify) for Demon: a compact, relevant slice of a project instead of a huge raw context.

How it works:
- The project's code files are mirrored into <data>/cache/graphify/<id>/src (only code, never Library/, node_modules/, .git/ ...),
  because `graphify update <path>` writes its graph into <path>/graphify-out and God's Eye never writes into your project folders.
- `graphify update` extracts the code structure (files, classes, functions, calls, imports) with no LLM, so building is local and fast.
- `graphify query "<question>" --budget N` returns the nodes most related to a request, with file:line, capped at N tokens.
The Code agent gets that slice at the start of each request and a project_graph tool to ask more; it then reads the exact files.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from . import config as C

BASE = C.DATA_ROOT / "cache" / "graphify"
CODE_EXT = {".py", ".pyi", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".cs", ".java", ".kt", ".go", ".rs", ".c", ".h", ".cpp", ".cc", ".hpp", ".hh",
            ".m", ".mm", ".swift", ".rb", ".php", ".lua", ".gd", ".dart", ".scala", ".sh", ".ps1", ".vue", ".svelte", ".shader", ".hlsl", ".glsl",
            ".compute", ".cginc", ".sql", ".r", ".jl", ".zig", ".ex", ".exs", ".erl", ".hs", ".ml", ".fs", ".clj"}
SKIP_DIRS = {".git", ".hg", ".svn", "node_modules", "library", "temp", "obj", "logs", "usersettings", "build", "builds", "dist", ".venv", "venv", "env",
             "__pycache__", ".next", ".nuxt", ".cache", "graphify-out", ".idea", ".vs", ".vscode", "bin", "packagecache", "target", ".gradle", "coverage"}
MAX_FILES = 20000
MAX_FILE_BYTES = 1_500_000
_lock = threading.Lock()
_building: dict[str, dict] = {}


def enabled() -> bool:
    return C.get_settings().get("graphify_context", True) is not False


def _exe() -> str | None:
    p = shutil.which("graphify")
    if p:
        return p
    f = Path.home() / ".local" / "bin" / "graphify.exe"
    return str(f) if f.is_file() else None


def _id(root: Path) -> str:
    return hashlib.sha1(str(Path(root).resolve()).lower().encode("utf-8")).hexdigest()[:16]


def _dir(root: Path) -> Path:
    return BASE / _id(root)


def graph_file(root: Path) -> Path:
    return _dir(root) / "src" / "graphify-out" / "graph.json"


def info(root: Path) -> dict:
    d = _dir(root)
    meta = {}
    try:
        meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    g = graph_file(root)
    b = _building.get(_id(root))
    return {"root": str(root), "graph": str(g) if g.is_file() else None, "built": meta.get("built"), "files": meta.get("files"),
            "nodes": meta.get("nodes"), "edges": meta.get("edges"), "seconds": meta.get("seconds"), "error": meta.get("error"),
            "building": bool(b and b.get("running")), "installed": bool(_exe()), "enabled": enabled()}


def _walk(root: Path):
    n = 0
    for dp, dns, fns in os.walk(root):
        dns[:] = [x for x in dns if x.lower() not in SKIP_DIRS and not x.startswith(".")]
        for fn in fns:
            if Path(fn).suffix.lower() in CODE_EXT:
                p = Path(dp) / fn
                try:
                    st = p.stat()
                except OSError:
                    continue
                if st.st_size <= MAX_FILE_BYTES:
                    yield p, st
                    n += 1
                    if n >= MAX_FILES:
                        return


def _mirror(root: Path, src: Path) -> dict:
    """Copy new / changed code files into the mirror and remove the ones that disappeared. Returns counts."""
    src.mkdir(parents=True, exist_ok=True)
    seen, copied = set(), 0
    for p, st in _walk(root):
        rel = p.relative_to(root)
        dest = src / rel
        seen.add(str(rel).lower())
        try:
            dst = dest.stat()
            if dst.st_size == st.st_size and int(dst.st_mtime) == int(st.st_mtime):
                continue
        except OSError:
            pass
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, dest)
        copied += 1
    removed = 0
    for dp, dns, fns in os.walk(src):
        dns[:] = [x for x in dns if x != "graphify-out"]
        for fn in fns:
            q = Path(dp) / fn
            if str(q.relative_to(src)).lower() not in seen:
                q.unlink(missing_ok=True)
                removed += 1
    return {"files": len(seen), "copied": copied, "removed": removed}


def build(root: str | Path) -> dict:
    """Mirror the project's code and (re)build its graph. Blocking; call it in a thread."""
    root = Path(root)
    if not root.is_dir():
        raise ValueError("not a folder")
    exe = _exe()
    if not exe:
        raise RuntimeError("Graphify is not installed (the graphify command was not found)")
    gid = _id(root)
    with _lock:
        if (_building.get(gid) or {}).get("running"):
            return info(root)
        _building[gid] = {"running": True, "started": time.time()}
    d = _dir(root)
    t0 = time.time()
    meta = {"root": str(root), "built": None}
    try:
        m = _mirror(root, d / "src")
        meta.update(files=m["files"])
        if not m["files"]:
            raise RuntimeError("no code files found in this folder")
        p = subprocess.run([exe, "update", str(d / "src"), "--force"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=1800, cwd=str(d), creationflags=0x08000000)
        g = graph_file(root)
        if not g.is_file():
            raise RuntimeError("Graphify wrote no graph: " + (p.stdout + p.stderr)[-400:])
        data = json.loads(g.read_text(encoding="utf-8"))
        meta.update(built=time.time(), nodes=len(data.get("nodes") or []), edges=len(data.get("links") or data.get("edges") or []),
                    seconds=round(time.time() - t0, 1), error=None, copied=m["copied"], removed=m["removed"])
    except Exception as e:  # noqa
        meta.update(error=f"{type(e).__name__}: {e}"[:400], seconds=round(time.time() - t0, 1))
    finally:
        d.mkdir(parents=True, exist_ok=True)
        old = {}
        try:
            old = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        if meta.get("error") and old.get("built"):
            meta.update({k: old[k] for k in ("built", "nodes", "edges") if k in old})   # the previous graph stays usable
        (d / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
        _building[gid] = {"running": False}
    return info(root)


def ensure(root: str | Path, max_age: float = 600) -> dict:
    """Start a background (re)build when there is no graph yet or it is older than max_age seconds; never blocks."""
    root = Path(root)
    i = info(root)
    if not i["enabled"] or not i["installed"] or i["building"]:
        return i
    if not i["built"] or time.time() - i["built"] > max_age:
        threading.Thread(target=build, args=(root,), daemon=True).start()
        i["building"] = True
    return i


_NOISE = re.compile(r"^\[!\].*$|^Graph: .*$", re.M)


def query(root: str | Path, question: str, budget: int = 1200) -> str | None:
    """The graph's most relevant nodes for a question (file:line), capped at about `budget` tokens. None when there is no graph."""
    root = Path(root)
    g = graph_file(root)
    exe = _exe()
    if not (enabled() and exe and g.is_file()):
        return None
    q = re.sub(r"\s+", " ", question or "").strip()[:400]
    if not q:
        return None
    try:
        p = subprocess.run([exe, "query", q, "--budget", str(int(budget)), "--graph", str(g)], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=60, cwd=str(_dir(root)), creationflags=0x08000000)
    except (OSError, subprocess.TimeoutExpired):
        return None
    out = _NOISE.sub("", p.stdout or "").strip()
    if not out or "No graph found" in out:
        return None
    # node sources are relative to the mirror, which has the project's own layout: say so once
    return out.replace("src=", "file=")


def all_graphs() -> list[dict]:
    out = []
    if BASE.is_dir():
        for d in BASE.iterdir():
            try:
                meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
                out.append(info(Path(meta["root"])))
            except (OSError, ValueError, KeyError):
                continue
    return sorted(out, key=lambda x: x.get("built") or 0, reverse=True)


def remove(root: str | Path) -> bool:
    d = _dir(Path(root))
    if d.is_dir():
        shutil.rmtree(d, ignore_errors=True)
        return True
    return False
