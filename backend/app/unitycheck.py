"""Real C# compile check for Unity projects, without opening or locking the Unity Editor.

Unity writes a .csproj for every assembly (Assembly-CSharp, Assembly-CSharp-Editor, asmdef assemblies). This reads the one that owns each
changed script, then runs the Roslyn compiler from the installed .NET SDK with exactly that project's sources, defines, language version,
references and source generators. Assemblies it depends on are taken from Library/ScriptAssemblies (what Unity itself last compiled).
Output goes to a temporary folder; nothing is written into the project.
"""
import json, re, shutil, subprocess, tempfile, time
import xml.etree.ElementTree as ET
from pathlib import Path

MS = "{http://schemas.microsoft.com/developer/msbuild/2003}"
ERR = re.compile(r"^(?P<file>.+?)\((?P<line>\d+),(?P<col>\d+)\): (?P<kind>error|warning) (?P<code>CS\d+): (?P<msg>.*)$")


def csc() -> Path | None:
    roots = [Path(r"C:\Program Files\dotnet\sdk")]
    best = None
    for r in roots:
        for d in sorted(r.glob("*"), key=lambda p: [int(x) if x.isdigit() else 0 for x in re.split(r"[.\-]", p.name)], reverse=True) if r.is_dir() else []:
            c = d / "Roslyn" / "bincore" / "csc.dll"
            if c.is_file():
                return c
    return best


def _items(root_el, tag):
    return root_el.iter(MS + tag) if root_el.tag.startswith(MS) else root_el.iter(tag)


def parse_csproj(p: Path) -> dict:
    x = ET.parse(p).getroot()
    pref = MS if x.tag.startswith(MS) else ""
    def text(tag):
        e = next(x.iter(pref + tag), None)
        return (e.text or "").strip() if e is not None and e.text else ""
    base = p.parent
    comp = [str((base / e.get("Include")).resolve()) for e in _items(x, "Compile") if e.get("Include")]
    refs = []
    for e in _items(x, "Reference"):
        h = next(e.iter(pref + "HintPath"), None)
        if h is not None and h.text:
            refs.append(str((base / h.text.strip()).resolve()))
    projrefs = []
    for e in _items(x, "ProjectReference"):
        n = next(e.iter(pref + "Name"), None)
        projrefs.append((n.text.strip() if n is not None and n.text else Path(e.get("Include", "")).stem))
    analyzers = [str((base / e.get("Include")).resolve()) for e in _items(x, "Analyzer") if e.get("Include")]
    return {"name": text("AssemblyName") or p.stem, "compile": comp, "refs": refs, "projrefs": projrefs, "analyzers": analyzers,
            "defines": text("DefineConstants"), "lang": text("LangVersion") or "9.0", "unsafe": text("AllowUnsafeBlocks").lower() == "true",
            "nowarn": text("NoWarn")}


def owner(root: Path, rel: str, projects: dict[str, dict]) -> str:
    """Which assembly a script belongs to: the .csproj that lists it, else the nearest .asmdef, else Assembly-CSharp(-Editor)."""
    full = str((root / rel).resolve()).lower()
    for name, pr in projects.items():
        if any(c.lower() == full for c in pr["compile"]):
            return name
    d = (root / rel).parent
    while d != root and root in d.parents:
        for a in d.glob("*.asmdef"):
            try:
                n = json.loads(a.read_text(encoding="utf-8")).get("name")
                if n:
                    return n
            except (OSError, ValueError):
                pass
        d = d.parent
    return "Assembly-CSharp-Editor" if "/editor/" in "/" + rel.replace("\\", "/").lower() else "Assembly-CSharp"


def compile_check(root: Path, changed: list[str], timeout: int = 240) -> dict:
    """{'ok', 'errors': [...], 'warnings': n, 'assemblies': [...], 'seconds', 'text'}; ok=None when the check cannot run here."""
    t0 = time.time()
    cs = [c for c in changed if c.lower().endswith(".cs")]
    if not cs:
        return {"ok": True, "skipped": "no C# scripts changed", "errors": [], "assemblies": [], "seconds": 0, "text": "No C# scripts changed."}
    compiler = csc()
    dotnet = shutil.which("dotnet")
    if not compiler or not dotnet:
        return {"ok": None, "skipped": "the .NET SDK (dotnet) is not installed, so C# cannot be compiled outside Unity", "errors": [], "assemblies": [], "seconds": 0,
                "text": "Compile check unavailable: install the .NET SDK."}
    projects = {}
    for p in root.glob("*.csproj"):
        try:
            pr = parse_csproj(p)
            projects[pr["name"]] = pr
        except ET.ParseError:
            pass
    if not projects:
        return {"ok": None, "skipped": "Unity has not generated .csproj files yet (open the project once, or Preferences > External Tools > Regenerate project files)",
                "errors": [], "assemblies": [], "seconds": 0, "text": "Compile check unavailable: no .csproj files."}
    wanted: dict[str, list[str]] = {}
    for rel in cs:
        wanted.setdefault(owner(root, rel, projects), []).append(rel)
    lib = root / "Library" / "ScriptAssemblies"
    out_dir = Path(tempfile.mkdtemp(prefix="ge_unity_"))
    built: dict[str, Path] = {}
    errors, warnings, done = [], 0, []
    # dependency order: an assembly we compile now is referenced by later ones through its fresh output
    order = sorted(wanted, key=lambda n: 0 if n == "Assembly-CSharp" else 1 if n == "Assembly-CSharp-Editor" else 0)
    try:
        for name in order:
            pr = projects.get(name)
            if not pr:
                errors.append({"file": wanted[name][0], "line": 0, "code": "-", "msg": f"Unity has no project file for assembly '{name}' yet; regenerate project files in Unity."})
                continue
            srcs = [c for c in pr["compile"] if Path(c).is_file()]
            for rel in wanted[name]:   # new scripts Unity has not added to the .csproj yet
                f = str((root / rel).resolve())
                if Path(f).is_file() and f.lower() not in {s.lower() for s in srcs}:
                    srcs.append(f)
            refs = list(pr["refs"])
            for dep in pr["projrefs"]:
                if dep in built:
                    refs.append(str(built[dep]))
                elif (lib / f"{dep}.dll").is_file():
                    refs.append(str(lib / f"{dep}.dll"))
            outp = out_dir / f"{name}.dll"
            rsp = out_dir / f"{name}.rsp"
            lines = ["-nologo", "-noconfig", "-nostdlib+", "-target:library", f"-out:\"{outp}\"", f"-langversion:{pr['lang']}", "-deterministic", "-debug-",
                     f"-define:{pr['defines']}", "-nowarn:" + ",".join(x for x in (pr["nowarn"] + ";0169;CS0618").replace(";", ",").split(",") if x), "-warn:1"]
            if pr["unsafe"]:
                lines.append("-unsafe")
            lines += [f"-r:\"{r}\"" for r in refs if Path(r).is_file()]
            lines += [f"-analyzer:\"{a}\"" for a in pr["analyzers"] if Path(a).is_file() and "Microsoft.Unity.Analyzers" not in a]
            lines += [f"\"{s}\"" for s in srcs]
            rsp.write_text("\n".join(lines), encoding="utf-8")
            r = subprocess.run([dotnet, str(compiler), f"@{rsp}"], capture_output=True, text=True, timeout=timeout, creationflags=0x08000000)
            for l in (r.stdout + r.stderr).splitlines():
                m = ERR.match(l.strip())
                if not m:
                    continue
                if m["kind"] == "warning":
                    warnings += 1
                    continue
                f = m["file"]
                try:
                    f = str(Path(f).resolve().relative_to(root)).replace("\\", "/")
                except ValueError:
                    pass
                errors.append({"file": f, "line": int(m["line"]), "code": m["code"], "msg": m["msg"]})
            if r.returncode == 0 and outp.is_file():
                built[name] = outp
            elif not any(e for e in errors) and r.returncode:
                errors.append({"file": "-", "line": 0, "code": "-", "msg": (r.stdout + r.stderr).strip()[-600:] or f"compiler exit {r.returncode}"})
            done.append({"assembly": name, "sources": len(srcs), "ok": r.returncode == 0})
    finally:
        shutil.rmtree(out_dir, ignore_errors=True)
    secs = round(time.time() - t0, 1)
    if errors:
        text = f"C# compile check FAILED ({len(errors)} errors) in " + ", ".join(d["assembly"] for d in done) + ":\n" + \
               "\n".join(f"{e['file']}:{e['line']}: {e['code']}: {e['msg']}" for e in errors[:25])
    else:
        text = "C# compile check passed: " + ", ".join(f"{d['assembly']} ({d['sources']} files)" for d in done) + f", {warnings} warnings, {secs}s."
    return {"ok": not errors, "errors": errors, "warnings": warnings, "assemblies": done, "seconds": secs, "text": text}
