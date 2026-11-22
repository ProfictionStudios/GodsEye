"""Repository map: what a project is and how it is built and tested, worked out from its own files before the agent edits anything.

Nothing here guesses: a command is listed only when the file that defines it exists (package.json scripts, pyproject/pytest config,
*.sln/*.csproj, Cargo.toml, go.mod, CMakeLists.txt, a Unity ProjectVersion.txt). Results are cached per folder until one of those
files changes.
"""
import json, re, shutil, subprocess
from collections import Counter
from pathlib import Path
from . import workspace

KEY_FILES = ["package.json", "pyproject.toml", "requirements.txt", "setup.py", "setup.cfg", "pytest.ini", "tox.ini", "Cargo.toml", "go.mod",
             "CMakeLists.txt", "Makefile", "pom.xml", "build.gradle", "ProjectSettings/ProjectVersion.txt", "Packages/manifest.json", "tsconfig.json"]
_cache: dict[str, tuple[tuple, dict]] = {}


def _git(root: Path, *args, timeout=10) -> str | None:
    if not shutil.which("git"):
        return None
    try:
        r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=timeout, creationflags=0x08000000)
        return r.stdout if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def git_info(root: Path) -> dict | None:
    top = _git(root, "rev-parse", "--show-toplevel")
    if not top:
        return None
    branch = (_git(root, "rev-parse", "--abbrev-ref", "HEAD") or "").strip()
    status = _git(root, "status", "--porcelain") or ""
    return {"root": top.strip(), "branch": branch, "dirty": len([l for l in status.splitlines() if l.strip()])}


def _stamp(root: Path) -> tuple:
    out = []
    for k in KEY_FILES:
        p = root / k
        try:
            out.append((k, p.stat().st_mtime))
        except OSError:
            pass
    return tuple(out)


def _pm(root: Path) -> str:
    """npm / pnpm / yarn / bun, by the lock file that is actually there."""
    for lock, pm in (("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"), ("bun.lockb", "bun"), ("bun.lock", "bun")):
        if (root / lock).exists():
            return pm
    return "npm"


def _python(root: Path) -> str:
    for v in (".venv", "venv", "env"):
        p = root / v / "Scripts" / "python.exe"
        if p.exists():
            return f"& '{p}'"
    return "python"


def unity_info(root: Path) -> dict | None:
    pv = root / "ProjectSettings" / "ProjectVersion.txt"
    if not pv.is_file():
        return None
    m = re.search(r"m_EditorVersion:\s*(\S+)", pv.read_text(encoding="utf-8", errors="replace"))
    info = {"version": m.group(1) if m else "unknown", "packages": {}, "render_pipeline": "Built-in", "input": "unknown", "csproj": None}
    try:
        deps = json.loads((root / "Packages" / "manifest.json").read_text(encoding="utf-8")).get("dependencies", {})
        info["packages"] = {k: v for k, v in deps.items() if not k.startswith("com.unity.modules.")}
        if "com.unity.render-pipelines.high-definition" in deps:
            info["render_pipeline"] = "HDRP"
        elif "com.unity.render-pipelines.universal" in deps:
            info["render_pipeline"] = "URP"
    except (OSError, ValueError):
        pass
    cs = root / "Assembly-CSharp.csproj"
    if cs.is_file():   # the compiler's own defines say which input handling is active
        info["csproj"] = cs.name
        d = re.search(r"<DefineConstants>(.*?)</DefineConstants>", cs.read_text(encoding="utf-8", errors="replace"), re.S)
        defs = set((d.group(1) if d else "").split(";"))
        new, old = "ENABLE_INPUT_SYSTEM" in defs, "ENABLE_LEGACY_INPUT_MANAGER" in defs
        info["input"] = "both" if new and old else "Input System package (new)" if new else "Input Manager (old)" if old else "unknown"
    return info


def scan(root: Path) -> dict:
    key = str(root).lower()
    st = _stamp(root)
    hit = _cache.get(key)
    if hit and hit[0] == st:
        return {**hit[1], "git": git_info(root)}
    langs, n, tests, entries = Counter(), 0, [], []
    for f in workspace.walk(root, 6000):
        n += 1
        ext = f.suffix.lower()
        if ext in workspace.LANG:
            langs[workspace.LANG[ext]] += 1
        rel = str(f.relative_to(root)).replace("\\", "/")
        low = f.name.lower()
        if re.match(r"(test_.*\.py|.*_test\.py|.*\.(test|spec)\.[jt]sx?|.*tests?\.cs)$", low) or "/tests/" in f"/{rel.lower()}":
            if ext in (".py", ".js", ".ts", ".tsx", ".jsx", ".cs", ".go", ".rs") and len(tests) < 400:
                tests.append(rel)
        if low in ("main.py", "app.py", "manage.py", "program.cs", "main.go", "main.rs", "index.html", "server.js", "index.js", "index.ts", "main.ts", "main.tsx", "main.cpp"):
            entries.append(rel)
    frameworks, cmds = [], {"build": [], "test": [], "lint": [], "run": []}
    # ---- JavaScript / TypeScript
    pj = root / "package.json"
    if pj.is_file():
        try:
            p = json.loads(pj.read_text(encoding="utf-8"))
        except ValueError:
            p = {}
        deps = {**(p.get("dependencies") or {}), **(p.get("devDependencies") or {})}
        for name, label in (("react", "React"), ("vue", "Vue"), ("svelte", "Svelte"), ("next", "Next.js"), ("vite", "Vite"), ("express", "Express"),
                            ("electron", "Electron"), ("three", "three.js"), ("typescript", "TypeScript"), ("tailwindcss", "Tailwind"), ("jest", "Jest"), ("vitest", "Vitest")):
            if name in deps:
                frameworks.append(f"{label} {deps[name]}")
        pm = _pm(root)
        scripts = p.get("scripts") or {}
        for s in scripts:
            run = f"{pm} test" if s == "test" and pm != "bun" else f"{pm} run {s}"
            if s in ("build", "typecheck", "type-check", "tsc", "check"):
                cmds["build"].append(run)
            elif s.startswith("test"):
                cmds["test"].append(run)
            elif s.startswith("lint"):
                cmds["lint"].append(run)
            elif s in ("dev", "start", "serve", "preview"):
                cmds["run"].append(run)
        if p.get("main"):
            entries.append(p["main"])
    # ---- Python
    py = _python(root)
    pyproj = root / "pyproject.toml"
    reqs = "".join((root / f).read_text(encoding="utf-8", errors="replace") for f in ("requirements.txt", "requirements-dev.txt") if (root / f).is_file())
    pyproj_text = pyproj.read_text(encoding="utf-8", errors="replace") if pyproj.is_file() else ""
    if langs.get("Python"):
        for name, label in (("fastapi", "FastAPI"), ("django", "Django"), ("flask", "Flask"), ("torch", "PyTorch"), ("pytest", "pytest")):
            if re.search(rf"\b{name}\b", reqs + pyproj_text, re.I):
                frameworks.append(label)
        pytest_cfg = (root / "pytest.ini").exists() or "[tool.pytest" in pyproj_text or re.search(r"\bpytest\b", reqs, re.I)
        py_tests = [t for t in tests if t.endswith(".py")]
        if py_tests and pytest_cfg:
            cmds["test"].append(f"{py} -m pytest -q")
        elif py_tests:
            # unittest only recurses into packages; a plain tests/ folder needs -s (python -m keeps the project root importable)
            d = next((x for x in ("tests", "test") if (root / x).is_dir() and not (root / x / "__init__.py").exists()
                      and any(t.startswith(x + "/") for t in py_tests)), None)
            cmds["test"].append(f"{py} -m unittest discover -s {d} -q" if d else f"{py} -m unittest discover -q")
        cmds["build"].append(f"{py} -m compileall -q .")
    # ---- .NET (not Unity: Unity builds through the editor or the compile check below)
    unity = unity_info(root)
    if not unity:
        slns = list(root.glob("*.sln")) + list(root.glob("*.slnx"))
        projs = list(root.glob("*.csproj")) + list(root.glob("*/*.csproj"))
        if slns or projs:
            frameworks.append(".NET")
            target = f'"{(slns or projs)[0].name}"' if slns or len(projs) == 1 else ""
            cmds["build"].append(f"dotnet build {target}".strip())
            if any(re.search(r"tests?\.csproj$", x.name, re.I) for x in projs):
                cmds["test"].append(f"dotnet test {target}".strip())
    else:
        frameworks.append(f"Unity {unity['version']} ({unity['render_pipeline']})")
        if unity["csproj"]:
            cmds["build"].append("unity-compile (built in: compiles the changed scripts against this project's Unity assemblies, nothing is written to the project)")
    # ---- others
    if (root / "Cargo.toml").exists():
        frameworks.append("Rust (cargo)"); cmds["build"].append("cargo build"); cmds["test"].append("cargo test")
    if (root / "go.mod").exists():
        frameworks.append("Go"); cmds["build"].append("go build ./..."); cmds["test"].append("go test ./...")
    if (root / "CMakeLists.txt").exists():
        frameworks.append("CMake"); cmds["build"].append("cmake -S . -B build && cmake --build build")
    res = {"root": str(root), "files": n, "languages": langs.most_common(8), "frameworks": frameworks, "entry_points": sorted(set(entries))[:12],
           "tests": {"count": len(tests), "sample": tests[:8]}, "commands": cmds, "unity": unity}
    _cache[key] = (st, res)
    return {**res, "git": git_info(root)}


def verify_command(m: dict) -> str | None:
    """The one command the agent runs to verify its changes: tests when the project has them, else its build/type check."""
    c = m["commands"]
    if m.get("unity") and m["unity"].get("csproj"):
        return "unity-compile"
    return (c["test"] or c["build"] or [None])[0]


def summary(m: dict) -> str:
    """Compact text for the agent's system prompt."""
    c = m["commands"]
    lines = [f"Repository map ({m['files']} files): languages " + ", ".join(f"{l} ({n})" for l, n in m["languages"]) + "."]
    if m["frameworks"]:
        lines.append("Frameworks: " + ", ".join(m["frameworks"]) + ".")
    if m["entry_points"]:
        lines.append("Entry points: " + ", ".join(m["entry_points"]) + ".")
    for k in ("build", "test", "lint", "run"):
        if c[k]:
            lines.append(f"{k.capitalize()} commands (from the project's own files): " + "; ".join(c[k]))
    lines.append(f"Tests found: {m['tests']['count']}" + (f" (e.g. {', '.join(m['tests']['sample'][:4])})" if m["tests"]["count"] else " (none)") + ".")
    v = verify_command(m)
    lines.append(f"After changing code, the app verifies with: {v}." if v else "No build or test command was found, so only per-file syntax checks run.")
    u = m.get("unity")
    if u:
        pk = ", ".join(f"{k}@{v}" for k, v in list(u["packages"].items())[:14])
        lines.append(f"Unity {u['version']}, render pipeline {u['render_pipeline']}, input: {u['input']}. Packages: {pk}.")
    g = m.get("git")
    lines.append(f"Git: branch {g['branch']}, {g['dirty']} changed files." if g else "Git: not a git repository (file backups are the only undo).")
    return "\n".join(lines)
