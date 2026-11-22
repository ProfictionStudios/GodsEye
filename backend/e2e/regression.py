"""End-to-end regression against the RUNNING God's Eye (http://127.0.0.1:8700), with the real Demon / Davency / 3D Engine / Blender / Unity.

It changes nothing permanently: an edit it applies is undone again, a Blender window it opens is closed again, and an install into a
Unity project (only with --unity-project, use a throwaway project) is removed again.

    backend\\.venv\\Scripts\\python.exe backend\\e2e\\regression.py [--model m5test_single] [--unity-project <throwaway project>] [--no-blender] [--no-unity]
"""
import argparse, io, json, sys, tarfile, time
from pathlib import Path
import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
B = "http://127.0.0.1:8700"
c = httpx.Client(timeout=900)
results: list[tuple[str, str, str, float]] = []


def step(name):
    def wrap(fn):
        def run(*a, **kw):
            t0 = time.time()
            try:
                r = fn(*a, **kw)
                status, detail = ("SKIP", r[5:]) if isinstance(r, str) and r.startswith("SKIP:") else ("PASS", r or "")
            except AssertionError as e:
                status, detail = "FAIL", str(e)
            except Exception as e:  # noqa
                status, detail = "FAIL", f"{type(e).__name__}: {e}"
            results.append((name, status, str(detail)[:300], round(time.time() - t0, 1)))
            print(f"[{status}] {name} ({time.time() - t0:.1f}s) {str(detail)[:300]}", flush=True)
        return run
    return wrap


def get(path, **kw):
    r = c.get(B + path, **kw)
    assert r.status_code == 200, f"GET {path}: HTTP {r.status_code} {r.text[:200]}"
    return r


def post(path, body=None):
    r = c.post(B + path, json=body or {})
    assert r.status_code == 200, f"POST {path}: HTTP {r.status_code} {r.text[:200]}"
    return r.json()


def wait_job(jid, limit=900):
    t0 = time.time()
    while time.time() - t0 < limit:
        j = get(f"/api/jobs/{jid}").json()
        if j["status"] in ("done", "error", "cancelled"):
            return j
        time.sleep(2)
    raise TimeoutError(f"job {jid} still running after {limit} s")


@step("services connected (Demon, Davency, 3D Engine)")
def services():
    s = get("/api/status").json()
    bad = [k for k in ("ollama", "comfyui", "blender") if s[k]["state"] != "connected"]
    assert not bad, f"not connected: {bad}"
    return f"{len(s['ollama'].get('models') or [])} Demon models"


@step("every page's data loads")
def pages():
    assert "<div id=\"root\"" in get("/").text or "id=root" in get("/").text, "index.html not served"
    for p in ("/api/conversations", "/api/folders", "/api/tasks", "/api/3d/models", "/api/models/routing", "/api/integrations",
              "/api/code/mcp", "/api/system/live", "/api/storage", "/api/memory", "/api/settings", "/api/agents"):
        get(p)
    return "12 endpoints"


@step("integrations: built-ins checked, MCP tools discovered live")
def integrations(no_blender):
    d = get("/api/integrations").json()
    states = {b["id"]: b["state"] for b in d["builtin"]}
    assert {"ollama", "comfyui", "engine3d", "blender", "unity", "git", "terminal", "files"} <= set(states), states
    blender = next((s for s in d["mcp"] if s["kind"] == "blender"), None)
    if not blender or no_blender:
        return f"states {states}; no Blender MCP server to list"
    r = post(f"/api/integrations/mcp/{blender['id']}/tools")
    assert r.get("tools"), f"Blender MCP server listed no tools: {r.get('error')}"
    return f"{states}; Blender MCP: {len(r['tools'])} tools in {r['seconds']} s"


@step("3D model: game-ready files and parts")
def model_files(m):
    d = get(f"/api/3d/{m}").json()
    f = d["files"]
    missing = [k for k in ("glb", "fbx", "obj", "stl", "blend", "unity_fbx", "lod1", "lod2", "collision", "edges", "uv_edges") if k not in f]
    assert not missing, f"missing files: {missing}"
    parts = d["retopo"]["parts"]
    assert len(parts) >= 2, "model has no parts"
    return f"{len(parts)} parts, {d['verify']['triangles']:,} triangles"


@step("3D editor: apply an edit, then undo it")
def edit_undo(m):
    d = get(f"/api/3d/{m}").json()
    p0 = d["retopo"]["parts"][0]
    j = wait_job(post(f"/api/3d/{m}/edit", {"rename": {p0["name"]: "e2e probe"}, "transforms": {p0["name"]: {"position": [p0["pivot"][0], p0["pivot"][1] + 0.01, p0["pivot"][2]]}}})["id"])
    assert j["status"] == "done", j.get("error")
    names = [p["name"] for p in get(f"/api/3d/{m}").json()["retopo"]["parts"]]
    assert "e2e_probe" in names, names
    j2 = wait_job(post(f"/api/3d/{m}/undo")["id"])
    assert j2["status"] == "done", j2.get("error")
    back = [p["name"] for p in get(f"/api/3d/{m}").json()["retopo"]["parts"]]
    assert p0["name"] in back and "e2e_probe" not in back, back
    log = get(f"/api/tasks/{j['id']}").json()["log"]
    assert log and log[-1]["message"] == "done", log[-3:]
    return f"renamed + moved {p0['name']} and back; task log {len(log)} lines"


@step("Unity packages (URP, HDRP) download")
def unity_packages(m):
    out = []
    for pl in ("urp", "hdrp"):
        data = get(f"/api/3d/{m}/unity/{pl}.unitypackage").content
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as t:
            paths = [t.extractfile(x).read().decode().strip() for x in t.getmembers() if x.name.endswith("/pathname")]
        assert f"Assets/GodsEye/{m}/{m}.fbx" in paths, paths[:5]
        out.append(f"{pl.upper()} {len(data) / 2**20:.1f} MB, {len(paths)} assets")
    return "; ".join(out)


@step("Unity: headless import check URP + HDRP")
def unity_check(m):
    for pl in ("urp", "hdrp"):
        post(f"/api/3d/{m}/unity-check", {"pipeline": pl})
    t0 = time.time()
    while get(f"/api/3d/{m}").json().get("unity_check_running") and time.time() - t0 < 1800:
        time.sleep(4)
    d = get(f"/api/3d/{m}").json()
    out = []
    for pl in ("urp", "hdrp"):
        v = d["unity_checks"][pl]["verdict"]
        assert d["unity_checks"][pl]["checked"] > t0 - 5, f"{pl}: no new result"
        assert v["verdict"] == "ok", f"{pl}: {v}"
        assert not v.get("warnings"), f"{pl} Unity warnings: {v['warnings']}"
        out.append(f"{pl.upper()} ok ({d['unity_checks'][pl].get('editor')})")
    return "; ".join(out)


@step("Blender: open, check through MCP, close")
def blender(m):
    r = post(f"/api/3d/{m}/blender/open")
    assert r.get("opened"), r
    if not r.get("verified"):
        return f"SKIP: opened but not checked: {r.get('note')}"
    from app import mcptools
    srv = next(s for s in mcptools.discover() if mcptools.kind_of(s) == "blender")
    try:
        mcptools.server(srv["id"]).call("execute_blender_code", {"code": "import bpy\nbpy.app.timers.register(lambda: bpy.ops.wm.quit_blender(), first_interval=1.0)\nprint('closing')"}, 60)
    finally:
        mcptools.stop(srv["id"])
    return f"Blender loaded {len(r['scene']['parts'])} parts from {Path(r['scene']['file']).name}; picture {r.get('picture')}; closed again"


@step("Unity project: install (live MCP check when open), then remove")
def unity_install(m, proj):
    if not proj:
        return "SKIP: no --unity-project given"
    r = post(f"/api/3d/{m}/unity/install", {"project": proj})
    u = r.get("unity") or {}
    assert r["files_ok"], r
    assert r["ok"], f"install checks failed: compile={r['compile']} unity={ {k: u.get(k) for k in ('imported', 'lod_group', 'errors', 'warnings', 'note')} }"
    rm = post(f"/api/3d/{m}/unity/uninstall", {"project": proj})
    return (f"{r['written']} written, compile {r['compile'].get('ok')}, Unity {'checked through MCP: imported, LOD Group ' + str(u.get('lod_group')) if u.get('checked') else u.get('note')}; "
            f"removed {rm['removed']} files, restored {rm['restored']}")


@step("task manager: retry refuses finished tasks")
def tasks():
    t = get("/api/tasks").json()
    done = next((x for x in t["recent"] if x["status"] == "done"), None)
    assert done, "no finished task"
    r = c.post(f"{B}/api/jobs/{done['id']}/retry")
    assert r.status_code == 409, r.status_code
    return f"{len(t['recent'])} recent tasks, models listed: {sorted({m for x in t['recent'] for m in (x.get('models') or [])})[:4]}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="m5test_single")
    ap.add_argument("--unity-project")
    ap.add_argument("--no-blender", action="store_true")
    ap.add_argument("--no-unity", action="store_true")
    a = ap.parse_args()
    services(); pages(); integrations(a.no_blender); model_files(a.model); edit_undo(a.model); unity_packages(a.model)
    if not a.no_unity:
        unity_check(a.model)
        unity_install(a.model, a.unity_project)
    if not a.no_blender:
        blender(a.model)
    tasks()
    fails = [r for r in results if r[1] == "FAIL"]
    print(f"\n{len(results)} steps: {sum(r[1] == 'PASS' for r in results)} passed, {len(fails)} failed, {sum(r[1] == 'SKIP' for r in results)} skipped")
    out = Path(__file__).with_name("last_run.json")
    out.write_text(json.dumps({"time": time.time(), "args": vars(a), "results": results}, indent=1), encoding="utf-8")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
