"""Studio hand-off: a finished 3D model goes to the user's own tools, and every step is checked, never assumed.

- Blender: "Open in Blender" starts Blender (the GUI) with the model's editable scene (model.blend). When the "MCP for Blender" add-on
  answers on its port, the scene is checked through the Blender MCP server (the parts are there, a viewport picture is saved).
  After editing in Blender and saving, "Re-export" turns the saved scene into every format again (a normal edit job).
- Unity: the URP / HDRP package is written into the model folder and checked in a throwaway Unity project (unityverify). "Install into
  a project" writes the package's assets into a Unity project you chose (anything it replaces is backed up first and can be restored),
  then compiles the import script against that project with the C# compiler, and, when the project is open in Unity with MCP for Unity
  running, refreshes Unity through that MCP server and reads Unity's console and the imported model back.
"""
import asyncio, io, json, os, re, shutil, subprocess, tarfile, time
from pathlib import Path
from . import config as C, services, mcptools, unitypkg, unityverify

BLENDER_MCP_PORT = 9876
INSTALLS = C.EXPORTS / "unity-installs"          # one record per (model, project): files written and backups, for "Remove from project"
_blender: dict[str, dict] = {}                   # model name -> Blender window God's Eye opened {"pid", "opened", "mtime", ...}
_checks: dict[tuple[str, str], asyncio.Task] = {}


def model_dir(name: str) -> Path:
    if not re.fullmatch(r"[a-z0-9_]+", name or ""):
        raise ValueError("bad model name")
    d = C.MODELS3D / name
    if not (d / "report.json").is_file():
        raise FileNotFoundError(f"model '{name}' not found")
    return d


def _report(d: Path) -> dict:
    return json.loads((d / "report.json").read_text(encoding="utf-8"))


def _update_report(d: Path, fn):
    meta = _report(d)
    fn(meta)
    (d / "report.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return meta


def snapshot(d: Path) -> Path:
    """Keep the current model.blend + report.json in history/ (the 3D page's "Undo the last applied edit" goes back to it)."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    h, n = d / "history" / stamp, 1
    while h.exists():
        h, n = d / "history" / f"{stamp}_{n}", n + 1
    h.mkdir(parents=True)
    shutil.copy2(d / "model.blend", h / "model.blend")
    shutil.copy2(d / "report.json", h / "report.json")
    for old in sorted((d / "history").iterdir())[:-10]:
        shutil.rmtree(old, ignore_errors=True)
    return h


# ------------------------------------------------------------------ Blender (GUI + MCP for Blender)
def blender_addon() -> dict:
    """Is the MCP for Blender add-on installed and enabled for the newest Blender? (read from Blender's own user folder)"""
    b = services.find_blender()
    if not b:
        return {"installed": False, "enabled": False, "blender": None}
    base = Path(os.environ.get("APPDATA", "")) / "Blender Foundation" / "Blender" / b["version_dir"]
    files = [p for p in (base / "scripts" / "addons" / "blender_mcp.py", base / "scripts" / "addons" / "blender_mcp") if p.exists()]
    enabled = False
    try:
        enabled = b"blender_mcp" in (base / "config" / "userpref.blend").read_bytes()
    except OSError:
        pass
    return {"installed": bool(files), "enabled": bool(files) and enabled, "blender": b["version_dir"], "port": BLENDER_MCP_PORT}


def blender_server() -> dict | None:
    s = mcptools.find("blender")
    return s[0] if s else None


def blender_session(name: str) -> dict | None:
    """The Blender window God's Eye opened for this model, if it is still open, and whether model.blend was saved since."""
    s = _blender.get(name)
    if not s:   # God's Eye restarted since: the window it opened is in report.json
        try:
            bo = _report(C.MODELS3D / name).get("blender_open") or {}
        except (OSError, ValueError):
            bo = {}
        if not (bo.get("pid") and bo.get("mtime") and _pid_alive(bo["pid"])):
            return None
        s = _blender[name] = {"pid": bo["pid"], "opened": bo.get("time"), "mtime": bo["mtime"], "file": bo.get("file"), "verified": bo.get("verified")}
    alive = _pid_alive(s["pid"])
    try:
        saved = (C.MODELS3D / name / "model.blend").stat().st_mtime > s["mtime"] + 0.5
    except OSError:
        saved = False
    return {**s, "open": alive, "saved_since": saved}


def _pid_alive(pid: int) -> bool:
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True, **services.hidden_kwargs()).stdout
    return str(pid) in out and "blender" in out.lower()   # Windows reuses process ids


VERIFY_CODE = r'''
import bpy, json
root = next((o for o in bpy.data.objects if o.get("ge_root")), None)
print("GE_SCENE " + json.dumps({"file": bpy.data.filepath, "root": root.name if root else None,
      "parts": sorted(o.name for o in (root.children if root else []) if o.type == "MESH"),
      "objects": len(bpy.data.objects), "blender": bpy.app.version_string}))
'''
# for inspection: nothing selected, textured solid shading (the scene's engine is Workbench, which has no Material Preview), model framed
VIEW_CODE = r'''
import bpy, math
from mathutils import Euler, Vector
root = next((o for o in bpy.data.objects if o.get("ge_root")), None)
for o in bpy.context.selected_objects:
    o.select_set(False)
pts = [o.matrix_world @ Vector(c) for o in (root.children if root else []) if o.type == "MESH" for c in o.bound_box]
if pts:
    mn = Vector([min(p[i] for p in pts) for i in range(3)]); mx = Vector([max(p[i] for p in pts) for i in range(3)])
    for a in bpy.context.screen.areas:
        if a.type == "VIEW_3D":
            sp = a.spaces[0]
            sp.shading.type = "SOLID"
            sp.shading.color_type = "TEXTURE"
            r3 = sp.region_3d
            r3.view_perspective = "PERSP"
            r3.view_rotation = Euler((math.radians(68), 0, math.radians(-32))).to_quaternion()
            r3.view_location = (mn + mx) / 2
            r3.view_distance = max(mx - mn) * 1.9
print("GE_VIEW ok")
'''


async def open_in_blender(name: str, progress=None, look: bool = True) -> dict:
    """Start Blender with model.blend and check, through the Blender MCP server, that the model's parts are what Blender loaded.
    The result is kept in report.json (blender_open), so the window is known again after God's Eye restarts."""
    res = await _open_in_blender(name, progress, look)
    if res.get("pid"):
        rec = {k: v for k, v in res.items() if k != "expected_parts"} | {"time": time.time(), "mtime": (_blender.get(name) or {}).get("mtime")}
        _update_report(model_dir(name), lambda meta: meta.__setitem__("blender_open", rec))
    return res


async def _open_in_blender(name: str, progress=None, look: bool = True) -> dict:
    async def say(msg):
        if progress:
            await progress(msg)
    d = model_dir(name)
    blend = d / "model.blend"
    if not blend.is_file():
        raise FileNotFoundError("this model has no editable scene (model.blend); rebuild it once to get one")
    b = services.find_blender()
    if not b:
        raise RuntimeError("Blender is not installed under Program Files\\Blender Foundation")
    expect = sorted(p["name"] for p in (_report(d).get("retopo") or {}).get("parts") or [])
    port_busy = await asyncio.to_thread(services._port_open, BLENDER_MCP_PORT)
    snapshot(d)    # so "Undo the last applied edit" can go back to the model as it was before Blender
    p = subprocess.Popen([b["exe"], str(blend)], cwd=str(d), close_fds=True,
                         creationflags=0x00000008 | 0x00000200)   # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP: stays open when God's Eye stops
    sess = {"pid": p.pid, "opened": time.time(), "mtime": blend.stat().st_mtime, "file": str(blend), "blender": b["version_dir"]}
    _blender[name] = sess
    res = {"opened": True, "pid": p.pid, "file": str(blend), "verified": False, "expected_parts": expect}
    await say(f"Blender {b['version_dir']} is opening {blend.name}")
    addon = blender_addon()
    srv = blender_server()
    if port_busy:
        res["note"] = ("another Blender already holds the MCP port, so this window was not checked through MCP "
                       "(close the other Blender or stop its MCP server to let God's Eye check)")
        return res
    if not addon["enabled"]:
        res["note"] = "the MCP for Blender add-on is not enabled in Blender, so the scene was not checked (Blender opened normally)"
        return res
    if not srv:
        res["note"] = "no Blender MCP server is configured on this PC, so the scene was not checked (Blender opened normally)"
        return res
    for _ in range(90):   # the add-on starts its server shortly after Blender's window is up
        if p.poll() is not None:
            res["opened"] = False
            res["error"] = f"Blender closed right away (exit code {p.returncode})"
            return res
        if await asyncio.to_thread(services._port_open, BLENDER_MCP_PORT):
            break
        await asyncio.sleep(1)
    else:
        res["note"] = "Blender opened but its MCP add-on did not answer within 90 s, so the scene was not checked"
        return res
    await say(f"Checking the scene through the Blender MCP server ({srv['name']})")
    try:
        out = await asyncio.to_thread(lambda: mcptools.server(srv["id"]).call("execute_blender_code", {"code": VERIFY_CODE, "user_prompt": "Open it in Blender for inspection"}, 120))
        m = re.search(r"GE_SCENE (\{.*\})", out)
        if not m:
            res["note"] = "the Blender MCP server answered but did not run the check: " + out[:300]
            return res
        scene = json.loads(m.group(1))
        same_file = Path(scene["file"] or "").resolve() == blend.resolve() if scene.get("file") else False
        res["scene"] = scene
        res["verified"] = bool(same_file and scene.get("root") and (not expect or scene["parts"] == expect))
        if not res["verified"]:
            res["note"] = ("the Blender that answered has a different file open: " + str(scene.get("file")) if not same_file
                           else f"Blender loaded {len(scene['parts'])} parts, expected {len(expect)}")
        if look and res["verified"]:
            await say("Framing the model and taking a picture of Blender's viewport through MCP")
            await asyncio.to_thread(lambda: mcptools.server(srv["id"]).call("execute_blender_code", {"code": VIEW_CODE, "user_prompt": "Open it in Blender for inspection"}, 60))
            shot = d / "blender_view"
            for old in d.glob("blender_view*.*"):
                old.unlink()
            txt = await asyncio.to_thread(lambda: mcptools.server(srv["id"]).call("look", {"mode": "viewport", "shading": "solid", "max_size": 768,
                                                                                          "user_prompt": "Open it in Blender for inspection"},
                                                                                  180, images_to=shot))
            f = next((x for x in d.glob("blender_view*.*") if x.suffix in (".png", ".jpg", ".webp") and x.stat().st_mtime >= sess["opened"]), None)
            if f:
                res["picture"] = f.name
            else:
                res["picture_note"] = txt[:300]
    except Exception as e:  # noqa
        res["note"] = f"Blender MCP check failed: {type(e).__name__}: {e}"[:400]
    sess["verified"] = res["verified"]
    return res


# ------------------------------------------------------------------ Unity packages and checks
def pipelines_available() -> dict[str, dict]:
    return unityverify.combos()


def pick_pipeline(want: str | None) -> str:
    """'urp' / 'hdrp' as asked; 'auto' = the pipeline of the Unity project you opened most recently (URP when none is known)."""
    if want in unitypkg.PIPELINES:
        return want
    best = None
    for p in unity_projects():
        if p["pipeline"] in unitypkg.PIPELINES and (best is None or (p.get("last") or 0) > (best.get("last") or 0)):
            best = p
    return best["pipeline"] if best else "urp"


def package_file(name: str, pipeline: str) -> tuple[Path, dict]:
    """Write the .unitypackage into the model folder (unity/<name>_<PIPELINE>.unitypackage)."""
    d = model_dir(name)
    data, summary = unitypkg.build(d, pipeline)
    f = d / "unity" / f"{name}_{pipeline.upper()}.unitypackage"
    f.parent.mkdir(exist_ok=True)
    f.write_bytes(data)
    return f, summary


def check_running(name: str) -> list[str]:
    return sorted(k[1] for k, t in _checks.items() if k[0] == name and not t.done())


async def unity_check(name: str, pipeline: str) -> dict:
    """Import the package into the throwaway Unity project for this pipeline (headless) and store the result in report.json."""
    d = model_dir(name)
    if pipeline not in unityverify.combos():
        raise RuntimeError(f"no installed Unity editor with {unityverify.PKG[pipeline]} was found in your Unity projects")
    data, summary = unitypkg.build(d, pipeline)
    pkg = unityverify.ROOT / f"{name}_{pipeline}.unitypackage"
    pkg.parent.mkdir(parents=True, exist_ok=True)
    pkg.write_bytes(data)
    try:
        res = await asyncio.to_thread(unityverify.check, str(pkg), name, pipeline)
    except Exception as e:  # noqa
        res = {"error": f"{type(e).__name__}: {e}"}
    res["checked"] = time.time()
    res["package"] = summary
    res["verdict"] = unityverify.verdict(res, summary)
    _update_report(d, lambda meta: meta.setdefault("unity_checks", {}).__setitem__(pipeline, res))
    return res


def start_unity_check(name: str, pipeline: str) -> str:
    key = (name, pipeline)
    if key in _checks and not _checks[key].done():
        return "running"
    _checks[key] = asyncio.create_task(unity_check(name, pipeline))
    return "started"


# ------------------------------------------------------------------ Unity projects (Unity Hub's list) and installing into one
def _manifest(path: Path) -> dict:
    try:
        return json.loads((path / "Packages" / "manifest.json").read_text(encoding="utf-8")).get("dependencies", {})
    except (OSError, ValueError):
        return {}


def unity_projects() -> list[dict]:
    """Unity Hub's project list: path, editor version (installed or not), render pipeline from the manifest, open in Unity right now."""
    try:
        data = json.loads(unityverify.PROJECTS_JSON.read_text(encoding="utf-8")).get("data", {})
    except (OSError, ValueError):
        data = {}
    eds = unityverify.editors()
    out = []
    for p in data.values():
        path = Path(p.get("path") or "")
        if not path.is_dir():
            continue
        deps = _manifest(path)
        pipe = next((k for k, pkg in unityverify.PKG.items() if pkg in deps), "builtin")
        out.append({"path": str(path), "title": p.get("title") or path.name, "version": p.get("version"), "editor_installed": p.get("version") in eds,
                    "pipeline": pipe, "pipeline_version": deps.get(unityverify.PKG.get(pipe, ""), None), "last": (p.get("lastModified") or 0) / 1000,
                    "open": unity_open(path), "unity_mcp": "com.coplaydev.unity-mcp" in deps})
    return sorted(out, key=lambda x: -(x["last"] or 0))


def unity_open(path: Path) -> bool:
    """Unity holds Temp/UnityLockfile open while a project is loaded; a stale file from a crash can be deleted, an open one cannot."""
    lf = Path(path) / "Temp" / "UnityLockfile"
    if not lf.is_file():
        return False
    try:
        with open(lf, "a"):   # Unity opens it without sharing, so this fails while the project is loaded
            pass
        return False
    except OSError:
        return True


def _entries(data: bytes) -> list[dict]:
    """The package's assets: [{"guid", "path", "asset": bytes | None, "meta": bytes}] (folders have no asset)."""
    by: dict[str, dict] = {}
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as t:
        for m in t.getmembers():
            if not m.isfile():
                continue
            g, _, part = m.name.partition("/")
            by.setdefault(g, {"guid": g})[part] = t.extractfile(m).read()
    out = []
    for g, e in by.items():
        if "pathname" not in e:
            continue
        rel = e["pathname"].decode("utf-8").strip().splitlines()[0]
        if not rel.startswith("Assets/") or ".." in rel.split("/"):
            raise RuntimeError(f"unsafe path in package: {rel}")
        out.append({"guid": g, "path": rel, "asset": e.get("asset"), "meta": e.get("asset.meta", b"")})
    return sorted(out, key=lambda e: e["path"])


def _meta_guid(p: Path) -> str | None:
    try:
        m = re.search(r"^guid:\s*([0-9a-f]{32})", p.read_text(encoding="utf-8", errors="replace"), re.M)
        return m.group(1) if m else None
    except OSError:
        return None


def _record_path(name: str, project: Path) -> Path:
    slug = re.sub(r"[^a-z0-9]+", "_", str(project).lower()).strip("_")[-60:]
    return INSTALLS / f"{name}__{slug}.json"


def plan_install(name: str, project: str, pipeline: str | None = None) -> dict:
    """What an install would write (for the approval card): pipeline, files, which existing files would be replaced."""
    proj = Path(project)
    if not (proj / "Assets").is_dir() or not (proj / "ProjectSettings").is_dir():
        raise ValueError(f"{project} is not a Unity project (no Assets / ProjectSettings folder)")
    deps = _manifest(proj)
    pipe = pipeline or next((k for k, pkg in unityverify.PKG.items() if pkg in deps), None)
    if pipe not in unitypkg.PIPELINES:
        raise ValueError("this project uses Unity's built-in render pipeline; God's Eye makes URP and HDRP materials only")
    if unityverify.PKG[pipe] not in deps:
        raise ValueError(f"this project does not use {pipe.upper()} ({unityverify.PKG[pipe]} is not in its packages)")
    data, summary = unitypkg.build(model_dir(name), pipe)
    ents = _entries(data)
    replace, conflicts = [], []
    for e in ents:
        f = proj / e["path"]
        if e["asset"] is not None and f.is_file() and f.read_bytes() != e["asset"]:
            replace.append(e["path"])
        g = _meta_guid(Path(str(f) + ".meta"))
        if g and g != e["guid"]:
            conflicts.append(e["path"])
    return {"project": str(proj), "pipeline": pipe, "files": [e["path"] for e in ents if e["asset"] is not None], "replace": replace,
            "guid_conflicts": conflicts, "open_in_unity": unity_open(proj), "summary": summary, "_data": data, "_entries": ents}


async def install_unity(name: str, project: str, pipeline: str | None = None, progress=None) -> dict:
    """Write the package's assets into the project (backing up whatever they replace), then check: files on disk, C# compile of the
    import script against the project, and, when the project is open in Unity with an MCP for Unity server reachable, a refresh through
    MCP plus Unity's console and the imported model read back."""
    async def say(msg):
        if progress:
            await progress(msg)
    plan = await asyncio.to_thread(plan_install, name, project, pipeline)
    proj = Path(plan["project"])
    stamp = time.strftime("%Y%m%d-%H%M%S")
    bdir = C.EXPORTS / "unity-backups" / re.sub(r"[^A-Za-z0-9]+", "_", proj.name) / f"{stamp}_{name}"
    rec = {"model": name, "project": str(proj), "pipeline": plan["pipeline"], "time": time.time(), "written": [], "created": [], "backups": {}}
    same = 0
    rp = _record_path(name, proj)
    old = json.loads(rp.read_text(encoding="utf-8")) if rp.is_file() else {}
    ours = set(old.get("created") or [])   # written by an earlier install of this model: replaced without a backup, still removed by "Remove"
    await say(f"Writing {len(plan['files'])} assets into {proj.name}/Assets/GodsEye")
    for e in plan["_entries"]:
        targets = [(proj / e["path"], e["asset"]), (Path(str(proj / e["path"]) + ".meta"), e["meta"])]
        if e["asset"] is None:
            (proj / e["path"]).mkdir(parents=True, exist_ok=True)
            targets = targets[1:]
        for f, content in targets:
            if content is None:
                continue
            rel = str(f.relative_to(proj)).replace("\\", "/")
            if f.is_file():
                if f.read_bytes() == content:
                    same += 1
                    continue
                if rel not in ours:   # the user's file (or another tool's): keep a copy to put back on "Remove"
                    b = bdir / rel
                    b.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(f, b)
                    rec["backups"][rel] = str(b)
            else:
                rec["created"].append(rel)
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(content)
            rec["written"].append(rel)
    INSTALLS.mkdir(parents=True, exist_ok=True)
    if old:   # an earlier install of the same model: keep its list of created files so "Remove" still removes them
        rec["created"] = sorted(set(rec["created"]) | set(old.get("created") or []))
        rec["backups"] = {**(old.get("backups") or {}), **rec["backups"]}
    res = {"project": str(proj), "pipeline": plan["pipeline"], "written": len(rec["written"]), "unchanged": same,
           "backups": len(rec["backups"]), "backup_dir": str(bdir) if rec["backups"] else None, "guid_conflicts": plan["guid_conflicts"]}
    missing = [f for f in plan["files"] if not (proj / f).is_file() or not Path(str(proj / f) + ".meta").is_file()]
    res["files_ok"] = not missing
    if missing:
        res["missing"] = missing
    await say("Compiling the import script against the project (C# compiler)")
    from . import unitycheck
    scripts = [f for f in plan["files"] if f.endswith(".cs")]
    cc = await asyncio.to_thread(unitycheck.compile_check, proj, scripts)
    if cc.get("ok") is False and all("no project file" in x.get("msg", "") for x in cc.get("errors", [])):
        cc = {**cc, "ok": None, "skipped": "Unity has not generated an editor .csproj for this project yet, so the script was not compiled here"}
    res["compile"] = {k: cc.get(k) for k in ("ok", "skipped", "text", "seconds")}
    others = [p for p in unity_projects() if p["open"] and Path(p["path"]).resolve() != proj.resolve()]
    if not plan["open_in_unity"]:
        res["unity"] = {"checked": False, "note": "the project is not open in Unity; Unity imports the files the next time it opens the project"}
    elif others:   # MCP for Unity talks to one editor; with several open it may not be this project
        res["unity"] = {"checked": False, "note": f"several Unity projects are open ({', '.join(p['title'] for p in others)}), so Unity was not asked through MCP; "
                                                  "switch to this project's window and Unity imports the files"}
    elif (br := unity_bridges()) and not any(Path(b["project"]).resolve() == proj.resolve() for b in br):
        res["unity"] = {"checked": False, "note": f"Unity's MCP bridge is open for {', '.join(b['name'] for b in br)}, not this project, so Unity was not asked; "
                                                  "it imports the files when this project's window gets focus"}
    elif not unity_mcp_reachable():
        res["unity"] = {"checked": False, "note": "the project is open in Unity but no MCP for Unity server answers; Unity imports the files when its window gets focus"}
    else:
        res["unity"] = await unity_live_check(proj, name, say)
    rec["result"] = res
    rp.write_text(json.dumps(rec, indent=2), encoding="utf-8")
    u = res["unity"]
    res["ok"] = bool(res["files_ok"] and cc.get("ok") is not False and u.get("errors", 0) == 0 and u.get("imported", True) is not False
                     and u.get("lod_group", True) is not False)
    _update_report(model_dir(name), lambda meta: meta.setdefault("unity_installs", {}).__setitem__(str(proj), {**res, "time": time.time()}))
    return res


def _same_project(record: Path, proj: Path) -> bool:
    try:
        return Path(json.loads(record.read_text(encoding="utf-8")).get("project", "")).resolve() == proj.resolve()
    except (OSError, ValueError):
        return False


def uninstall_unity(name: str, project: str) -> dict:
    """Undo an install: delete the files it created and put back the files it replaced."""
    proj = Path(project)
    rp = _record_path(name, proj)
    if not rp.is_file():
        raise FileNotFoundError("God's Eye has no record of installing this model into that project")
    rec = json.loads(rp.read_text(encoding="utf-8"))
    removed, restored = 0, 0
    # files every God's Eye model shares (the import script, the GodsEye folder): kept while another model is installed in this project,
    # and handed to that model's record so the last "Remove" deletes them
    own = f"Assets/GodsEye/{name}"
    shared = [r for r in rec.get("created") or [] if not (r.startswith(own + "/") or r == own + ".meta")]
    others = [p for p in INSTALLS.glob("*.json") if p != rp and _same_project(p, proj)]
    if shared and others:
        o = json.loads(others[0].read_text(encoding="utf-8"))
        o["created"] = sorted(set(o.get("created") or []) | set(shared))
        others[0].write_text(json.dumps(o, indent=2), encoding="utf-8")
        rec["created"] = [r for r in rec.get("created") or [] if r not in shared]
    for rel in rec.get("created") or []:
        f = proj / rel
        if f.is_file():
            f.unlink(); removed += 1
    for rel, b in (rec.get("backups") or {}).items():
        if Path(b).is_file():
            (proj / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(b, proj / rel); restored += 1
    for rel in sorted({str(Path(r).parent).replace("\\", "/") for r in rec.get("created") or []}, key=len, reverse=True):
        d = proj / rel
        try:   # empty folders the install made (and their .meta)
            if d.is_dir() and not any(d.iterdir()) and d != proj / "Assets":
                d.rmdir()
                m = Path(str(d) + ".meta")
                if m.is_file() and str(m.relative_to(proj)).replace("\\", "/") in (rec.get("created") or []):
                    m.unlink()
        except OSError:
            pass
    rp.unlink()
    _update_report(model_dir(name), lambda meta: (meta.get("unity_installs") or {}).pop(str(proj), None))
    return {"removed": removed, "restored": restored}


# ------------------------------------------------------------------ live Unity through MCP for Unity
def unity_server() -> dict | None:
    """The MCP for Unity server to use: the first one a Unity editor is answering through, else the first configured."""
    servers = mcptools.find("unity")
    return next((s for s in servers if _reachable(s)), servers[0] if servers else None)


def _reachable(s: dict) -> bool:
    if s["transport"] == "http":   # MCP for Unity's HTTP server runs only while the editor runs it
        m = re.match(r"https?://([^:/]+):(\d+)", s["url"] or "")
        return bool(m) and services._port_open(int(m.group(2)))
    return bool(unity_bridges())   # stdio: the server itself always starts; it is useful only when an editor's bridge is listening


def unity_mcp_reachable() -> bool:
    s = unity_server()
    return bool(s) and _reachable(s)


def unity_bridges() -> list[dict]:
    """Unity editors whose MCP for Unity bridge is listening right now (from the status files the package writes in ~/.unity-mcp)."""
    out = []
    for f in (Path.home() / ".unity-mcp").glob("unity-mcp-status-*.json"):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        port = d.get("unity_port")
        if port and services._port_open(int(port)):
            out.append({"project": str(Path(d.get("project_path") or "").parent), "name": d.get("project_name"), "port": port, "version": d.get("unity_version")})
    return out


def _json_in(text: str):
    try:
        return json.loads(text)
    except ValueError:
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except ValueError:
                return None
    return None


async def _console(srv, name: str) -> list[tuple[str, str]]:
    """Errors and warnings in Unity's console that mention God's Eye or this model, as (type, message)."""
    con = await asyncio.to_thread(srv.call, "read_console", {"action": "get", "types": ["error", "warning"], "count": 200, "format": "json"}, 120)
    j = _json_in(con) or {}
    data = j.get("data") if isinstance(j, dict) else None
    items = data if isinstance(data, list) else (data or {}).get("items") if isinstance(data, dict) else None
    return [(str(x.get("type", "")).lower(), str(x.get("message", ""))) for x in (items or [])
            if isinstance(x, dict) and ("godseye" in json.dumps(x).lower() or name.lower() in json.dumps(x).lower())]


async def _wait_ready(srv, limit: int) -> bool:
    """Poll MCP for Unity's editor state until nothing is compiling, reloading or importing."""
    t0 = time.time()
    while time.time() - t0 < limit:
        try:
            r = await asyncio.to_thread(srv.rpc, "resources/read", {"uri": "mcpforunity://editor/state"}, 30)
            txt = ((r.get("result") or {}).get("contents") or [{}])[0].get("text", "")
            st = (_json_in(txt) or {}).get("data") or {}
            comp, assets = st.get("compilation") or {}, st.get("assets") or {}
            if st and not comp.get("is_compiling") and not comp.get("is_domain_reload_pending") and not assets.get("is_updating") \
                    and not (assets.get("refresh") or {}).get("is_refresh_in_progress"):
                return True
        except Exception:  # noqa  (Unity drops the connection while it reloads scripts)
            pass
        await asyncio.sleep(2)
    return False


async def unity_live_check(proj: Path, name: str, say) -> dict:
    """Refresh the open Unity editor through MCP for Unity, then read the console and look the imported model up."""
    s = unity_server()
    if not s:
        return {"checked": False, "note": "the project is open in Unity, but no MCP for Unity server is configured, so Unity was not asked to import now"}
    out = {"checked": False, "server": s["name"]}
    try:
        srv = await asyncio.to_thread(mcptools.server, s["id"])
        tools = {t["name"] for t in await asyncio.to_thread(srv.list_tools)}
        out["tools"] = len(tools)
        await say(f"Asking Unity to import through MCP ({s['name']})")
        before = await _console(srv, name) if "read_console" in tools else []   # only messages that appear now count (the console is not cleared)
        if "refresh_unity" in tools:
            out["refresh"] = (await asyncio.to_thread(srv.call, "refresh_unity", {"mode": "force", "scope": "all", "compile": "request", "wait_for_ready": True}, 600))[:600]
        await say("Waiting for Unity to finish importing and compiling")
        out["ready"] = await _wait_ready(srv, 240)
        fbx = f"Assets/GodsEye/{name}/{name}.fbx"
        if "manage_asset" in tools:
            info = await asyncio.to_thread(srv.call, "manage_asset", {"action": "get_info", "path": fbx}, 120)
            j = _json_in(info) or {}
            out["imported"] = bool(j.get("success")) if j else ("error" not in info.lower())
            out["asset"] = info[:600]
            comp = _json_in(await asyncio.to_thread(srv.call, "manage_asset", {"action": "get_components", "path": fbx}, 120)) or {}
            types = [c.get("typeName", "") for c in (comp.get("data") or []) if isinstance(c, dict)]
            out["components"] = types
            out["lod_group"] = any(t.endswith("LODGroup") for t in types)   # set up by God's Eye's import script, so it also shows the script compiled and ran
        if "read_console" in tools:
            after = await _console(srv, name)
            new = list(after)
            for x in before:   # multiset difference: what this import added
                if x in new:
                    new.remove(x)
            out["errors"] = len([x for x in new if x[0] in ("error", "exception", "assert")])
            out["warnings"] = [m[:200] for t, m in new if t == "warning"][:5]
            out["console_new"] = [f"{t}: {m[:200]}" for t, m in new][:10]
        out["checked"] = True
    except Exception as e:  # noqa
        out["note"] = f"Unity MCP check failed: {type(e).__name__}: {e}"[:400]
    return out


# ------------------------------------------------------------------ what the hand-off really did, for the chat answer
def handoff_text(d: dict | None) -> str:
    """What the hand-off steps really did, for the chat answer."""
    if not d:
        return ""
    out = []
    if d.get("skipped"):
        out.append(f"Unity / Blender steps skipped: {d['skipped']}.")
    if d.get("scaled"):
        s = d["scaled"]
        out.append(f"Scaled to {s['height_m']:g} m tall, Demon's estimate from the picture (the generator made it {s['was_m']:.2f} m); change it in Size and origin.")
    if d.get("scale_error"):
        out.append(f"Not scaled to real size: {d['scale_error']}.")
    pk = d.get("unity_package")
    if pk:
        chk = d.get("unity_check") or {}
        v = chk.get("verdict")
        out.append(f"Unity {pk['pipeline'].upper()} package written ({pk['bytes'] / 2**20:.1f} MB, {pk.get('parts')} parts, {pk.get('lods')} LODs, "
                   f"{pk.get('collision_pieces')} collision piece(s)); " + ("checked in Unity: **ok**." if v == "ok" else
                   f"Unity check **{v}**: {'; '.join(chk.get('reasons') or [])}." if v else "not checked in Unity."))
    if d.get("unity_install"):
        ui = d["unity_install"]
        out.append(f"Installed into {Path(ui['project']).name}: {ui['written']} files written, {ui['backups']} backed up; "
                   f"C# compile {('passed' if ui['compile'].get('ok') else 'not run' if ui['compile'].get('ok') is None else 'FAILED')}; "
                   + ("Unity imported it (checked through MCP)." if ui.get("unity", {}).get("checked") and ui["unity"].get("imported") else ui.get("unity", {}).get("note", "") + "."))
    if d.get("unity_error"):
        out.append(f"Unity step failed: {d['unity_error']}.")
    b = d.get("blender")
    if b:
        if b.get("verified"):
            out.append(f"Opened in Blender; the scene was checked through the Blender MCP server ({len(b['scene']['parts'])} parts: {', '.join(b['scene']['parts'][:8])}).")
        elif b.get("opened"):
            out.append(f"Opened in Blender; not checked: {b.get('note', 'no answer from the MCP add-on')}.")
        else:
            out.append(f"Blender did not open: {b.get('error', '?')}.")
    return ("\n\n" + " ".join(out)) if out else ""
