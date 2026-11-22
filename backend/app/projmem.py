"""Project memory files: <data>/memory/<folder>/MEMORY.md, one per project folder (like a CLAUDE.md for that folder).

The file is the source of truth for a folder that has project memory enabled. You can edit it by hand; Demon reads it
in every chat inside that folder. Format:

    # <folder name>
    ## Instructions
    free text
    ## Memory
    - one fact per line
"""
import hashlib, re
from pathlib import Path
from . import config as C

HEADER = "<!-- God's Eye project memory. Edit freely: Demon reads this file in every chat inside this folder. -->"


def memory_dir() -> Path:
    d = C.DATA_ROOT / "memory"
    d.mkdir(parents=True, exist_ok=True)
    return d


def safe(name: str) -> str:
    return re.sub(r"[^\w\- ]+", "_", name).strip(" ._")[:60] or "folder"


def new_path(name: str, fid: str) -> Path:
    d = memory_dir() / safe(name)
    if d.exists() and (d / "MEMORY.md").exists():
        d = memory_dir() / f"{safe(name)}_{fid[:4]}"
    d.mkdir(parents=True, exist_ok=True)
    return d / "MEMORY.md"


def h(text: str) -> str:
    return hashlib.sha1(text.strip().lower().encode()).hexdigest()[:12]


def parse(path) -> dict:
    try:
        txt = Path(path).read_text(encoding="utf-8-sig")
    except Exception:
        return {"name": "", "instructions": "", "memories": []}
    name = (re.search(r"^#\s+(.+)$", txt, re.M) or [None, ""])[1].strip()
    m = re.search(r"^##\s+Instructions\s*$(.*?)(?=^##\s|\Z)", txt, re.M | re.S)
    ins = (m.group(1) if m else "").strip()
    m2 = re.search(r"^##\s+Memory\s*$(.*?)(?=^##\s|\Z)", txt, re.M | re.S)
    mems = [ln.strip()[2:].strip() for ln in (m2.group(1) if m2 else "").splitlines() if ln.strip().startswith("- ") and len(ln.strip()) > 4]
    return {"name": name, "instructions": ins, "memories": mems}


def write(path, name: str, instructions: str, memories: list[str]):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    body = f"# {name}\n{HEADER}\n\n## Instructions\n{instructions.strip()}\n\n## Memory\n" + "".join(f"- {m}\n" for m in memories)
    p.write_text(body, encoding="utf-8")


def add_line(path, text: str) -> str | None:
    d = parse(path)
    t = " ".join(text.split())[:500]
    if len(t) < 4 or any(m.lower() == t.lower() for m in d["memories"]):
        return None
    write(path, d["name"], d["instructions"], d["memories"] + [t])
    return t


def remove_line(path, key: str) -> bool:
    d = parse(path)
    keep = [m for m in d["memories"] if h(m) != key]
    if len(keep) == len(d["memories"]):
        return False
    write(path, d["name"], d["instructions"], keep)
    return True


def set_instructions(path, name: str, instructions: str):
    d = parse(path)
    write(path, name or d["name"], instructions, d["memories"])


def write_overall(facts: list[str], interests: list[str]):
    """Human-readable mirror of the overall (all-chats) memory, for reference."""
    d = memory_dir() / "_overall"
    d.mkdir(parents=True, exist_ok=True)
    body = ("# Overall memory\n<!-- Facts God's Eye learned across all chats. Manage them in Settings > Memory. -->\n\n## Facts\n"
            + "".join(f"- {f}\n" for f in facts) + ("\n## Recurring interests\n" + ", ".join(interests) + "\n" if interests else ""))
    (d / "MEMORY.md").write_text(body, encoding="utf-8")
