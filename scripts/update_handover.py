"""Write E:\\AI\\GodsEye\\HANDOVER.md: everything a new Claude session (another account, another day) needs to continue God's Eye.

Run by a Claude Code "Stop" hook after every turn (user settings), and by hand: python scripts/update_handover.py
Hook input (JSON on stdin) gives cwd and transcript_path. The script does nothing unless the session works in E:\\AI or below, so the
user-level hook costs other projects one quick exit. It never fails loudly: a hook must not get in the way of the session.

What goes in, all read live (nothing is guessed):
- the latest requests from the user and the latest result (Claude's last message), from the session transcript;
- git: branch, last commits, uncommitted files;
- the backend: running and queued jobs, the newest pipeline projects with where they stand;
- the redesign progress table, the session handoff's next step, the newest open issues (from docs/pipeline);
- where things are, how to verify, and the standing rules.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(r"E:\AI\GodsEye")
OUT = ROOT / "HANDOVER.md"
DOCS = ROOT / "docs" / "pipeline"
API = "http://127.0.0.1:8700"
WATCH = Path(r"E:\AI")            # sessions working here (or below) keep the handover current


def hook_input() -> dict:
    if sys.stdin is None or sys.stdin.isatty():
        return {}
    try:
        raw = sys.stdin.read().lstrip("﻿")          # PowerShell 5.1 can put a byte-order mark in front
        return json.loads(raw) if raw.strip() else {}
    except Exception:  # noqa: a hook never fails because of its input
        return {}


def in_scope(cwd: str | None) -> bool:
    if not cwd:
        return True                                  # run by hand
    try:
        return Path(cwd).resolve().is_relative_to(WATCH)
    except Exception:  # noqa
        return False


def sh(*args: str, timeout: float = 5) -> str:
    try:
        r = subprocess.run(list(args), cwd=ROOT, capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace",
                           creationflags=0x08000000 if os.name == "nt" else 0)
        return r.stdout.rstrip()                          # keep the leading space of `git status --short` lines
    except Exception as e:  # noqa
        return f"(could not run {args[0]}: {type(e).__name__})"


def api(path: str, timeout: float = 2.0):
    try:
        with urllib.request.urlopen(API + path, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:  # noqa: the backend may be stopped; the handover says so
        return None


def tail_records(path: str, max_bytes: int = 4_000_000) -> list[dict]:
    """The transcript's last records (it can be ~100 MB: read only the end)."""
    out = []
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - max_bytes))
            data = f.read().decode("utf-8", "replace")
    except Exception:  # noqa
        return out
    for line in data.splitlines()[1:] if len(data) >= max_bytes else data.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    return out


NOISE = re.compile(r"^\s*(<|\[SYSTEM NOTIFICATION|Caveat:)", re.I)


def conversation(transcript: str | None) -> tuple[list[tuple[str, str]], tuple[str, str] | None]:
    """The user's latest requests [(time, text)] and Claude's latest message (time, text)."""
    if not transcript:
        return [], None
    users, last = [], None
    for d in tail_records(transcript):
        t = d.get("type")
        a = d.get("attachment") or {}
        if t == "attachment" and a.get("type") == "queued_command" and (a.get("origin") or {}).get("kind") == "human" and a.get("prompt"):
            # a message the user sent while Claude was working (absorbed into the running turn)
            users.append(((d.get("timestamp") or "")[:16].replace("T", " "), str(a["prompt"]).strip() + "  *(sent mid-turn)*"))
            continue
        if t not in ("user", "assistant") or d.get("isSidechain"):
            continue
        c = (d.get("message") or {}).get("content")
        if isinstance(c, str):
            text = c
        elif isinstance(c, list):
            text = "\n".join(x.get("text", "") for x in c if isinstance(x, dict) and x.get("type") == "text")
        else:
            text = ""
        text = text.strip()
        if not text:
            continue
        ts = (d.get("timestamp") or "")[:16].replace("T", " ")
        if t == "user":
            if not NOISE.match(text):
                users.append((ts, text))
        else:
            last = (ts, text)
    return users[-4:], last


def section(path: Path, start: str, stop_at: str = "\n## ", max_lines: int = 60) -> str:
    try:
        t = path.read_text(encoding="utf-8")
    except Exception:  # noqa
        return f"({path.name} not found)"
    i = t.find(start)
    if i < 0:
        return f"({start!r} not found in {path.name})"
    j = t.find(stop_at, i + len(start))
    body = t[i:j if j > 0 else None].strip()
    lines = body.splitlines()
    return "\n".join(lines[:max_lines]) + ("\n…" if len(lines) > max_lines else "")


def table_rows(path: Path, n: int) -> str:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except Exception:  # noqa
        return f"({path.name} not found)"
    head = [l for l in lines if l.startswith("| #") or l.startswith("|---")][:2]
    rows = [l for l in lines if re.match(r"^\| \d+ \|", l)][:n]
    cut = [r if len(r) < 420 else r[:417] + "… |" for r in rows]
    return "\n".join(head + cut)


def clip(s: str, n: int) -> str:
    s = s.strip()
    return s if len(s) <= n else s[:n].rstrip() + " …"


def build(inp: dict) -> str:
    now = time.strftime("%Y-%m-%d %H:%M")
    users, last = conversation(inp.get("transcript_path"))
    branch = sh("git", "rev-parse", "--abbrev-ref", "HEAD")
    commits = sh("git", "log", "--oneline", "-8")
    status = sh("git", "status", "--short")
    live = api("/api/system/live")
    gal = api("/api/pipeline/gallery", timeout=4.0)
    out = [f"# God's Eye: handover\n",
           f"Written automatically {now} (a Claude Code Stop hook runs `scripts/update_handover.py` after every turn). "
           "**Read this first when you continue in a new session or another account**, then check the real state: files, database, "
           "running jobs. Everything below was read live; nothing is guessed.\n"]

    out.append("## 1. Latest requests and result\n")
    if users:
        for ts, t in users:
            out.append(f"- **User** ({ts} UTC): {clip(t, 600)}")
    else:
        out.append("- (no transcript given: run from a hook to include the conversation)")
    if last:
        out.append(f"\n**Claude's latest message** ({last[0]} UTC):\n")
        out.append("> " + clip(last[1], 3500).replace("\n", "\n> "))
    out.append("")

    out.append("## 2. State right now\n")
    if live:
        j = live.get("jobs") or {}
        act = ", ".join(f"{a.get('kind')} {a.get('id')} ({a.get('status')})" for a in (j.get("active") or [])[:6])
        out.append(f"- **Backend** http://127.0.0.1:8700 is up. Jobs: {j.get('running', 0)} running, {j.get('queued', 0)} queued"
                   + (f": {act}" if act else "") + ".")
    else:
        out.append("- **Backend** is not reachable (stopped or restarting). Start it with `E:\\GodsEye\\Launch GodsEye.bat`.")
    out.append(f"- **Git** branch `{branch}`. Uncommitted: " + (f"\n```\n{status}\n```" if status else "nothing."))
    out.append(f"- **Last commits**\n```\n{commits}\n```")
    if gal and gal.get("projects"):
        out.append("- **Newest pipeline projects** (name, where it stands, id):")
        for p in gal["projects"][:6]:
            out.append(f"  - {p['name']}: {p['status']} (`{p['id']}`)")
    out.append("")

    out.append("## 3. Plan and progress\n")
    out.append("**3D generation redesign** ([progress](docs/pipeline/GODSEYE_REDESIGN_PROGRESS.md), "
               "[audit](docs/pipeline/GODSEYE_REDESIGN_AUDIT.md)):\n")
    out.append(section(DOCS / "GODSEYE_REDESIGN_PROGRESS.md", "| Batch", max_lines=14))
    out.append("\n**Next step** (from [the session handoff](docs/pipeline/GODSEYE_SESSION_HANDOFF.md)):\n")
    out.append(section(DOCS / "GODSEYE_SESSION_HANDOFF.md", "### The 3D generation redesign", stop_at="\n### ", max_lines=40))
    out.append("\n**Newest open issues** ([all](docs/pipeline/GODSEYE_PENDING_ISSUES.md)):\n")
    out.append(table_rows(DOCS / "GODSEYE_PENDING_ISSUES.md", 8))
    out.append("")

    out.append("## 4. Where things are\n")
    out.append("- Code `E:\\AI\\GodsEye` (backend FastAPI `backend/app`, venv `backend/.venv`; frontend React `frontend`; Blender scripts "
               "`backend/blender`). Data `E:\\GodsEye` (projects.db, outputs, logs\\jobs). Full guide `E:\\GodsEye\\GODS-EYE-PROJECT.md`.")
    out.append("- Pipeline docs: `docs/pipeline/` (architecture, state, validation, pending issues, test results, session handoff).")
    out.append("- Big local models on `D:\\GodsEyeTools` (MoMask, PartLLM, P3-SAM). ComfyUI (Davency) `E:\\comfy\\ComfyUI`, port 8188.\n")

    out.append("## 5. Check and test\n")
    out.append("```powershell\ncd E:\\AI\\GodsEye; git log --oneline -5; git status --short\n```")
    out.append("```powershell\nInvoke-RestMethod http://127.0.0.1:8700/api/system/live | Select-Object -ExpandProperty jobs\n```")
    out.append("```powershell\ncd E:\\AI\\GodsEye\\backend; .venv\\Scripts\\python.exe -m pytest tests -q -p no:cacheprovider\n```")
    out.append("```powershell\ncd E:\\AI\\GodsEye\\frontend; npx tsc --noEmit -p .; npm run build\n```\n")

    out.append("## 6. Rules that hold\n")
    out.append("- Commit and push `origin main` after every task, without asking (the user's rule).")
    out.append("- Work in batches; keep the progress file current; finish everything; ask only before big downloads.")
    out.append("- Never download a model without the user's yes. Never fabricate results or scores: say what was measured.")
    out.append("- Approvals are the user's. Automatic approvals only where the user switched them on, labelled as such.")
    out.append("- Restart the backend only when no job is running or queued: start `backend\\restart.ps1` without `-Wait`.")
    out.append("- Patch large files with a script written by the Write tool, never a shell heredoc.\n")
    return "\n".join(out) + "\n"


def main():
    inp = hook_input()
    if not in_scope(inp.get("cwd")):
        return
    text = build(inp)
    tmp = OUT.with_suffix(".md.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, OUT)


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: never break the session; the next turn writes it again
        pass
