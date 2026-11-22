"""Code tab backend: pick a project folder, browse and read it, summarise it, and build prompts about it.

Everything here is read-only except save_doc(), which only writes one well-known markdown file (DEMON.md) when you ask.
Paths are always resolved against a folder you opened yourself and can never leave it.
"""
import os, re
from collections import Counter
from pathlib import Path
from . import config as C, db

IGNORE_DIRS = {".git", "node_modules", ".venv", "venv", "env", "__pycache__", "dist", "build", ".next", ".nuxt", ".idea", ".vscode", "target", "bin", "obj",
               "Library", "Temp", "Logs", "UserSettings", ".gradle", "site-packages", ".mypy_cache", ".pytest_cache", "coverage", ".cache", ".turbo", ".svn"}
TEXT_EXT = {".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".json", ".md", ".txt", ".html", ".css", ".scss", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".xml",
            ".cs", ".java", ".kt", ".go", ".rs", ".c", ".h", ".cpp", ".hpp", ".cc", ".swift", ".rb", ".php", ".sh", ".ps1", ".bat", ".sql", ".gd", ".lua", ".shader",
            ".cginc", ".hlsl", ".glsl", ".vue", ".svelte", ".gradle", ".properties", ".csproj", ".sln", ".asmdef", ".unity", ".prefab", ".env", ".gitignore", ".dockerfile"}
LANG = {".py": "Python", ".js": "JavaScript", ".jsx": "JavaScript (React)", ".ts": "TypeScript", ".tsx": "TypeScript (React)", ".cs": "C#", ".java": "Java", ".kt": "Kotlin",
        ".go": "Go", ".rs": "Rust", ".c": "C", ".cpp": "C++", ".h": "C/C++ header", ".swift": "Swift", ".rb": "Ruby", ".php": "PHP", ".gd": "GDScript", ".lua": "Lua",
        ".shader": "Shader", ".hlsl": "HLSL", ".glsl": "GLSL", ".html": "HTML", ".css": "CSS", ".scss": "SCSS", ".vue": "Vue", ".svelte": "Svelte", ".sql": "SQL"}
KEY_NAMES = ["DEMON.md", "README.md", "README", "README.txt", "package.json", "pyproject.toml", "requirements.txt", "setup.py", "Cargo.toml", "go.mod", "pom.xml",
             "build.gradle", "Makefile", "docker-compose.yml", "Dockerfile", "tsconfig.json", "vite.config.ts", "vite.config.js", "manifest.json", ".env.example",
             "main.py", "app.py", "index.ts", "index.js", "main.ts", "main.js", "main.rs", "main.go", "Program.cs", "ProjectSettings/ProjectVersion.txt", "Packages/manifest.json"]
DOC_NAMES = {"DEMON.md"}   # Demon's own project file, written by the local generator
MAX_FILE = 400_000


def _blocked(p: Path) -> bool:
    s = str(p.resolve()).lower().rstrip("\\")
    if len(p.resolve().parts) <= 1:
        return True   # a whole drive
    bad = [os.environ.get("WINDIR", r"C:\Windows"), os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
           os.environ.get("ProgramData", r"C:\ProgramData")]
    return any(s == b.lower() or s.startswith(b.lower() + "\\") for b in bad)


def recent() -> list[str]:
    return [r for r in (C.get_settings().get("code_recent") or []) if Path(r).is_dir()]


def open_root(path: str) -> dict:
    p = Path(path.strip().strip('"')).expanduser()
    if not p.is_absolute():
        raise ValueError("Enter a full folder path such as E:\\Projects\\MyGame")
    if not p.is_dir():
        raise ValueError("That folder does not exist.")
    if _blocked(p):
        raise ValueError("Choose a project folder, not a drive or a system folder.")
    p = p.resolve()
    rec = [str(p)] + [r for r in recent() if r.lower() != str(p).lower()]
    C.save_settings({"code_recent": rec[:10], "code_last": str(p)})
    return {"root": str(p), "name": p.name or str(p)}


def check_root(root: str) -> Path:
    p = Path(root).resolve()
    if str(p).lower() not in [r.lower() for r in recent()] or not p.is_dir():
        raise PermissionError("Open this folder in the Code tab first.")
    return p


def safe(root: Path, rel: str) -> Path:
    t = (root / rel).resolve()
    if t != root and root not in t.parents:
        raise PermissionError("Path is outside the project folder.")
    return t


def is_text(p: Path) -> bool:
    if p.suffix.lower() in TEXT_EXT or p.name.lower() in ("dockerfile", "makefile", "license", "readme"):
        return True
    try:
        with open(p, "rb") as f:
            return b"\0" not in f.read(2048)
    except OSError:
        return False


def listdir(root: Path, rel: str = "") -> list[dict]:
    d = safe(root, rel)
    out = []
    try:
        for e in os.scandir(d):
            if e.is_dir() and e.name in IGNORE_DIRS:
                continue
            if e.name.startswith(".") and e.name not in (".env.example", ".gitignore"):
                continue
            out.append({"name": e.name, "dir": e.is_dir(), "size": 0 if e.is_dir() else e.stat().st_size, "rel": str(Path(rel) / e.name).replace("\\", "/")})
    except OSError as ex:
        raise PermissionError(str(ex))
    out.sort(key=lambda x: (not x["dir"], x["name"].lower()))
    return out


def read_file(root: Path, rel: str) -> dict:
    p = safe(root, rel)
    if not p.is_file():
        raise FileNotFoundError("not a file")
    size = p.stat().st_size
    if not is_text(p):
        return {"rel": rel, "binary": True, "size": size, "text": ""}
    with open(p, "rb") as f:
        raw = f.read(MAX_FILE)
    return {"rel": rel, "binary": False, "size": size, "truncated": size > MAX_FILE, "text": raw.decode("utf-8", "replace")}


def walk(root: Path, max_files: int = 4000):
    n = 0
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in IGNORE_DIRS and not d.startswith(".")]
        for f in fns:
            n += 1
            if n > max_files:
                return
            yield Path(dp) / f


def scan(root: Path) -> dict:
    ext, total, size, truncated = Counter(), 0, 0, False
    files = []
    for i, f in enumerate(walk(root)):
        total += 1
        try:
            size += f.stat().st_size
        except OSError:
            pass
        ext[f.suffix.lower() or f.name] += 1
        files.append(f)
    truncated = total >= 4000
    langs = Counter()
    for e, n in ext.items():
        if e in LANG:
            langs[LANG[e]] += n
    key = [k for k in KEY_NAMES if (root / k).is_file()]
    return {"root": str(root), "name": root.name, "files": total, "bytes": size, "truncated": truncated,
            "languages": langs.most_common(6), "extensions": ext.most_common(10), "key_files": key,
            "has_demon_md": (root / "DEMON.md").is_file(), "has_git": (root / ".git").exists()}


def tree_text(root: Path, depth: int = 3, limit: int = 220) -> str:
    lines = []

    def rec(d: Path, level: int):
        if len(lines) >= limit or level > depth:
            return
        try:
            entries = sorted(os.scandir(d), key=lambda e: (not e.is_dir(), e.name.lower()))
        except OSError:
            return
        for e in entries:
            if len(lines) >= limit:
                lines.append("  " * level + "…")
                return
            if e.is_dir():
                if e.name in IGNORE_DIRS or e.name.startswith("."):
                    continue
                lines.append("  " * level + e.name + "/")
                rec(Path(e.path), level + 1)
            else:
                lines.append("  " * level + e.name)

    rec(root, 0)
    return "\n".join(lines)


def key_files_text(root: Path, budget: int = 22000, per: int = 4000, skip_demon: bool = False) -> str:
    out, used = [], 0
    for k in KEY_NAMES:
        if k == "DEMON.md" and skip_demon:
            continue
        p = root / k
        if p.is_file() and used < budget:
            try:
                t = p.read_text(encoding="utf-8", errors="replace")[:per]
            except OSError:
                continue
            out.append(f"--- {k} ---\n{t}")
            used += len(t)
    for csp in list(root.glob("*.csproj"))[:2] + list(root.glob("*.sln"))[:1]:
        if used < budget:
            t = csp.read_text(encoding="utf-8", errors="replace")[:2000]
            out.append(f"--- {csp.name} ---\n{t}")
            used += len(t)
    return "\n\n".join(out) or "(no standard project files found)"


def doc_context(root: Path) -> str:
    s = scan(root)
    stats = ", ".join(f"{n} {l}" for l, n in s["languages"]) or "no recognised source files"
    return (f"FOLDER NAME: {root.name}\nFILES: {s['files']}{'+' if s['truncated'] else ''}; LANGUAGES: {stats}\n\n"
            f"FILE TREE:\n{tree_text(root)}\n\nKEY FILES:\n{key_files_text(root, skip_demon=True)}")


def find_relevant(root: Path, question: str, k: int = 4) -> list[dict]:
    """Files whose names or contents best match the question (simple keyword scoring, no index needed)."""
    words = [w for w in db._words(question) if len(w) > 2][:8]
    if not words:
        return []
    scored = []
    for i, f in enumerate(walk(root, 1500)):
        if f.suffix.lower() not in TEXT_EXT:
            continue
        try:
            if f.stat().st_size > 200_000:
                continue
            t = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        low, name = t.lower(), f.name.lower()
        score = sum(low.count(w) for w in words) + 5 * sum(1 for w in words if w in name)
        if score:
            scored.append((score, f, t))
    scored.sort(key=lambda x: -x[0])
    out = []
    for score, f, t in scored[:k]:
        lines = t.splitlines()
        hits = [i for i, l in enumerate(lines) if any(w in l.lower() for w in words)][:3]
        snippet = "\n".join("\n".join(lines[max(0, h - 12): h + 18]) for h in hits)[:3500] or t[:2500]
        out.append({"rel": str(f.relative_to(root)).replace("\\", "/"), "snippet": snippet})
    return out


def save_doc(root: Path, name: str, text: str, overwrite: bool) -> dict:
    if name not in DOC_NAMES:
        raise ValueError("Only DEMON.md can be written here.")
    p = root / name
    if p.exists() and not overwrite:
        raise FileExistsError(f"{name} already exists in this folder.")
    p.write_text(text, encoding="utf-8")
    return {"path": str(p), "bytes": len(text.encode("utf-8"))}


def last_root() -> str | None:
    last = C.get_settings().get("code_last") or ""
    return last if last and Path(last).is_dir() and last.lower() in [r.lower() for r in recent()] else None


def _add_to_section(txt: str, heading: str, line: str, keep: int) -> str:
    """Append a bullet to a '## heading' section of a markdown file, keeping only the newest `keep` bullets there."""
    lines = txt.split("\n")
    try:
        i = next(k for k, l in enumerate(lines) if l.strip() == heading)
    except StopIteration:
        if lines and lines[-1].strip():
            lines.append("")
        return "\n".join(lines + [heading, line]) + "\n"
    j = next((k for k in range(i + 1, len(lines)) if lines[k].startswith("## ")), len(lines))
    body = lines[i + 1:j]
    bullets = [l for l in body if l.startswith("- ")]
    other = [l for l in body if not l.startswith("- ") and l.strip()]
    bullets = (bullets + [line])[-keep:]
    new = [heading] + other + bullets + [""]
    return "\n".join(lines[:i] + new + lines[j:]).rstrip("\n") + "\n"


def _one_line(text: str, n: int = 170) -> str:
    t = re.sub(r"[#*`>_]+", "", " ".join((text or "").split()))
    sents = [x.strip() for x in re.split(r"(?<=[.!?])\s+", t) if x.strip()]
    verbs = re.compile(r"\b(I'?ve|I have|added|fixed|updated|created|changed|removed|renamed|implemented|replaced|now)\b", re.I)
    i = next((k for k, x in enumerate(sents) if verbs.search(x) and not re.match(r"(?i)(I'?ll|I will|let me|first)", x)), 0)
    out = sents[i] if sents else ""
    if len(out) < 40 and i + 1 < len(sents):   # "Fixed." alone says nothing: add the next sentence
        out = out + " " + sents[i + 1]
    return out[:n].strip()


MD_HEADER = "<!-- Project notes kept by Demon (God's Eye). Edit freely: Demon reads this file and adds to it after every change. -->"


def update_md(root: Path, agent: str, prompt: str, changed: list[str] | None, final: str | None, edit: bool, create: bool = True) -> str | None:
    """Keep DEMON.md current after every turn: 'Recent changes' gets one line per change, 'Session log' one line per turn.
    Creates DEMON.md on the first change when create is True. Returns the file path when it was written."""
    import time as _t
    p = root / "DEMON.md"
    if not p.is_file():
        if not (create and changed):
            return None
        p.write_text(f"# {root.name}\n{MD_HEADER}\n\n## Recent changes\n\n## Session log\n", encoding="utf-8")
    txt = p.read_text(encoding="utf-8", errors="replace")
    stamp = _t.strftime("%Y-%m-%d %H:%M")
    if changed:
        what = _one_line(final or "") or "Changed files"
        txt = _add_to_section(txt, "## Recent changes", f"- {stamp}: {what} ({', '.join(changed[:6])})", keep=30)
    did = ("edited " + ", ".join(changed[:6])) if changed else ("edits allowed, none made" if edit else "read-only")
    txt = _add_to_section(txt, "## Session log", f"- {stamp} | {agent} | \"{' '.join(prompt.split())[:120]}\" | {did}", keep=50)
    p.write_text(txt, encoding="utf-8")
    return str(p)


def log_session(root: Path, agent: str, prompt: str, changed: list[str] | None, edit: bool, final: str | None = None, create: bool = False):
    return update_md(root, agent, prompt, changed, final, edit, create)


def add_summary_to_md(root: Path, summary: str, create: bool = True) -> str | None:
    """Store a compacted conversation summary in DEMON.md so it survives as long-term project memory."""
    import time as _t
    p = root / "DEMON.md"
    if not p.is_file():
        if not create:
            return None
        p.write_text(f"# {root.name}\n{MD_HEADER}\n\n## Recent changes\n\n## Session log\n", encoding="utf-8")
    one = " ".join(re.sub(r"[#*`]+", "", summary).split())[:700]
    txt = _add_to_section(p.read_text(encoding="utf-8", errors="replace"), "## Session summaries", f"- {_t.strftime('%Y-%m-%d %H:%M')}: {one}", keep=10)
    p.write_text(txt, encoding="utf-8")
    return str(p)
