"""Agent skills in the Agent Skills format used by skills.sh: a folder with a SKILL.md (YAML front matter `name`, `description`,
then instructions) and optional resource files.

- Local skills live in E:\\GodsEye\\skills\\<name>\\. An agent's system prompt lists the enabled skills that match its task (name +
  description only); the agent reads one with the read_skill tool when it needs it. Scripts inside a skill are never run
  automatically: running anything still goes through run_command and its approval.
- Installing from skills.sh (a GitHub repository, e.g. "vercel-labs/skills" + skill name): plan() lists the files and sizes without
  downloading; install(confirm=True) downloads them. A downloaded skill is third-party text, so it starts DISABLED: the user reads
  it in Settings > Agent Skills and turns it on.
"""
from __future__ import annotations

import re
import time
from pathlib import Path

import httpx

from .. import config as C
from . import providers as P

ROOT = C.DATA_ROOT / "skills"
MAX_FILE = 300_000
MAX_SKILL = 3_000_000


def _front(text: str) -> tuple[dict, str]:
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", text, re.S)
    if not m:
        return {}, text
    meta = {}
    for line in m.group(1).splitlines():
        if ":" in line and not line.startswith((" ", "\t")):
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip().strip('"').strip("'")
    return meta, m.group(2)


def _state() -> dict:
    return dict(P.core_settings().get("skills") or {})


def all_skills() -> list[dict]:
    out = []
    st = _state()
    if not ROOT.is_dir():
        return out
    for d in sorted(p for p in ROOT.iterdir() if p.is_dir()):
        f = d / "SKILL.md"
        if not f.is_file():
            continue
        meta, body = _front(f.read_text(encoding="utf-8", errors="replace"))
        s = st.get(d.name) or {}
        out.append({"id": d.name, "name": meta.get("name") or d.name, "description": meta.get("description") or body.strip().split("\n", 1)[0][:200],
                    "enabled": bool(s.get("enabled", s.get("source") is None)), "source": s.get("source"), "installed": s.get("installed"),
                    "files": sorted(str(p.relative_to(d)).replace("\\", "/") for p in d.rglob("*") if p.is_file())[:60]})
    return out


def set_enabled(sid: str, on: bool):
    st = _state()
    st[sid] = {**(st.get(sid) or {}), "enabled": bool(on)}
    P.save_core({"skills": st})


def relevant(text: str, k: int = 5) -> list[dict]:
    """Enabled skills whose name/description share words with the task (cheap keyword overlap, no model call)."""
    words = {w for w in re.findall(r"[a-z0-9]{3,}", (text or "").lower())}
    scored = []
    for s in all_skills():
        if not s["enabled"]:
            continue
        sw = set(re.findall(r"[a-z0-9]{3,}", (s["name"] + " " + s["description"]).lower()))
        n = len(words & sw)
        if n:
            scored.append((n, s))
    return [s for _, s in sorted(scored, key=lambda x: -x[0])[:k]]


def read(sid: str, rel: str = "SKILL.md") -> str:
    d = (ROOT / sid).resolve()
    f = (d / (rel or "SKILL.md")).resolve()
    if ROOT.resolve() not in d.parents or d not in f.parents or not f.is_file():   # only files inside that skill's own folder
        raise FileNotFoundError(f"no file {rel} in skill {sid}")
    s = next((x for x in all_skills() if x["id"] == sid), None)
    if not s or not s["enabled"]:
        raise PermissionError(f"skill {sid} is not enabled")
    return f.read_text(encoding="utf-8", errors="replace")[:MAX_FILE]


# ------------------------------------------------------------------ install from a skills.sh / GitHub repository (with approval)
async def _tree(owner: str, repo: str) -> list[dict]:
    async with httpx.AsyncClient(timeout=30, headers={"Accept": "application/vnd.github+json", "User-Agent": "godseye-local"}) as c:
        r = await c.get(f"https://api.github.com/repos/{owner}/{repo}/git/trees/HEAD", params={"recursive": "1"})
    if r.status_code != 200:
        raise RuntimeError(f"GitHub answered {r.status_code} for {owner}/{repo}")
    return r.json().get("tree") or []


async def plan(repo: str, name: str) -> dict:
    """The files a skill would download (paths and sizes) - nothing is downloaded."""
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo or "") or not re.fullmatch(r"[\w.-]+", name or ""):
        raise ValueError("give the repository as owner/repo and the skill's name")
    owner, rp = repo.split("/")
    tree = await _tree(owner, rp)
    cands = [t["path"][:-len("SKILL.md")] for t in tree if t.get("type") == "blob" and t["path"].endswith(f"{name}/SKILL.md")]
    if not cands:
        raise FileNotFoundError(f"no folder '{name}' with a SKILL.md in {repo}")
    base = sorted(cands, key=len)[0]
    files = [{"path": t["path"][len(base):], "size": t.get("size") or 0, "src": t["path"]} for t in tree if t.get("type") == "blob" and t["path"].startswith(base)]
    total = sum(f["size"] for f in files)
    return {"repo": repo, "name": name, "folder": base.rstrip("/"), "files": files[:200], "bytes": total, "too_big": total > MAX_SKILL or len(files) > 200,
            "target": str(ROOT / name), "exists": (ROOT / name).exists()}


async def install(repo: str, name: str, confirm: bool) -> dict:
    if not confirm:
        raise PermissionError("installing downloads files from GitHub: confirm first")
    pl = await plan(repo, name)
    if pl["too_big"]:
        raise ValueError(f"the skill is too large ({pl['bytes']:,} bytes, {len(pl['files'])} files)")
    owner, rp = repo.split("/")
    dest = ROOT / name
    tmp = ROOT / f".{name}.part"
    if tmp.exists():
        import shutil
        shutil.rmtree(tmp)
    async with httpx.AsyncClient(timeout=60, headers={"User-Agent": "godseye-local"}, follow_redirects=True) as c:
        for f in pl["files"]:
            if f["size"] > MAX_FILE or ".." in f["path"]:
                continue
            r = await c.get(f"https://raw.githubusercontent.com/{owner}/{rp}/HEAD/{f['src']}")
            r.raise_for_status()
            out = (tmp / f["path"]).resolve()
            if tmp.resolve() not in out.parents:
                continue
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(r.content)
    import shutil
    if dest.exists():
        shutil.move(str(dest), str(ROOT / f".{name}.old-{int(time.time())}"))
    tmp.rename(dest)
    st = _state()
    st[name] = {"enabled": False, "source": f"https://github.com/{repo}/tree/HEAD/{pl['folder']}", "installed": time.time()}
    P.save_core({"skills": st})
    return {"installed": name, "files": len(pl["files"]), "bytes": pl["bytes"], "enabled": False,
            "note": "Installed but OFF: read its SKILL.md in Settings > Agent Skills and turn it on if you trust it."}
