"""God's Eye studio tools for the Code agent: Demon can build a game-ready 3D asset with God's Eye's own pipeline, wait for it with real
progress, read what was made, check it in Unity, open it in Blender, and install it into the Unity project that is open in the Code tab.

Starting a 3D job (it takes the GPU for several minutes) and writing into the project need the user's approval in the Code tab."""
import asyncio, json, re, shutil, time
from pathlib import Path
from . import config as C, db, jobs, studio


def _fn(name, desc, props, req):
    return {"type": "function", "function": {"name": name, "description": desc, "parameters": {"type": "object", "properties": props, "required": req}}}


TOOLS = [
    _fn("studio_create_3d_model",
        "Build a game-ready 3D asset with God's Eye's own pipeline (Demon reference prompt -> Davency picture -> TRELLIS.2 / Pixal3D mesh -> "
        "3D Engine quad rebuild with named parts, PBR texture bake, LODs, collision, GLB/FBX/OBJ/Unity FBX). Takes 6-10 minutes of GPU time; the "
        "user approves first. Returns a job id: then call studio_wait.",
        {"description": {"type": "string", "description": "what to build, e.g. 'an abandoned military helicopter, rusty, broken rotor'"},
         "image_path": {"type": "string", "description": "optional: a reference picture inside the project (relative path) to build from instead"},
         "polygon_budget": {"type": "string", "enum": ["low", "medium", "high", "ultra"], "description": "low 2k, medium 6k, high 15k, ultra 30k quad faces"},
         "texture_size": {"type": "integer", "enum": [1024, 2048, 4096]},
         "unity": {"type": "string", "enum": ["none", "auto", "urp", "hdrp"], "description": "also write the Unity package and check it in Unity (default auto)"},
         "open_in_blender": {"type": "boolean"}}, ["description"]),
    _fn("studio_wait", "Wait for a God's Eye job (from studio_create_3d_model) and report its real result: model name, parts, triangles, quality checks, "
        "Unity check verdict, Blender check, or the error.", {"job_id": {"type": "string"}, "max_seconds": {"type": "integer"}}, ["job_id"]),
    _fn("studio_models", "List the 3D models in God's Eye's library (newest first) with triangles, parts and whether they are game-ready.", {}, []),
    _fn("studio_model_info", "Details of one library model: parts (name, material, triangles, pivot), size in metres, LODs, collision, files, quality and Unity checks.",
        {"name": {"type": "string"}}, ["name"]),
    _fn("studio_unity_check", "Import a model's Unity package into a throwaway Unity project (headless, never the user's) and return what Unity made of it.",
        {"name": {"type": "string"}, "pipeline": {"type": "string", "enum": ["urp", "hdrp"]}}, ["name"]),
    _fn("studio_unity_install", "Install a library model into THIS Unity project (Assets/GodsEye/<name>: FBX with LODs and colliders, Lit material, textures, "
        "import script). The user approves first; files it replaces are backed up. Then the import script is compiled against the project.",
        {"name": {"type": "string"}}, ["name"]),
    _fn("studio_open_in_blender", "Open a library model's editable scene in Blender for the user, checked through the Blender MCP server.",
        {"name": {"type": "string"}}, ["name"]),
]
NAMES = {t["function"]["name"] for t in TOOLS}
NEEDS_APPROVAL = {"studio_create_3d_model": "start a 3D generation job", "studio_unity_install": "install a 3D model into this project"}
WANTS = re.compile(r"\b(3d|model|mesh|asset|prop|blender|fbx|glb|lod|collider|texture|character|vehicle|weapon|furniture|helicopter)\b", re.I)


def wanted(prompt: str, unity: bool) -> bool:
    """Offer the studio tools in Unity projects and when the request is about 3D assets (they cost context otherwise)."""
    return unity or bool(WANTS.search(prompt or ""))


def _model_summary(name: str) -> dict:
    d = studio.model_dir(name)
    rep = json.loads((d / "report.json").read_text(encoding="utf-8"))
    rt = rep.get("retopo") or {}
    parts = [{"name": p["name"], "display": p.get("display"), "material": p.get("material"), "triangles": p.get("triangles"), "pivot": p.get("pivot")}
             for p in rt.get("parts") or []]
    return {"name": name, "folder": str(d), "triangles": (rep.get("verify") or {}).get("triangles"), "parts": parts,
            "dimensions_m": rt.get("dimensions_m"), "lods": [x.get("triangles") for x in rt.get("lods") or []],
            "collision_pieces": (rt.get("collision") or {}).get("pieces"), "files": sorted((rt.get("exports") or {}).values()),
            "geometry": (rep.get("geometry") or {}).get("verdict"), "similarity": {k: (rep.get("similarity") or {}).get(k) for k in ("shape", "colours")},
            "uv_checks": ((rt.get("uv_checks") or {}).get("verdict")), "unity_checks": {k: (v.get("verdict") or {}).get("verdict") for k, v in (rep.get("unity_checks") or {}).items()},
            "unity_installs": list((rep.get("unity_installs") or {}).keys()), "delivered": rep.get("delivered")}


def approval_detail(name: str, args: dict, root: Path) -> str:
    if name == "studio_create_3d_model":
        return (f"Start a God's Eye 3D job: “{str(args.get('description', ''))[:160]}” (budget {args.get('polygon_budget') or 'medium'}, "
                f"{args.get('texture_size') or 2048} px textures; uses the GPU for about 8 minutes)")
    plan = studio.plan_install(str(args.get("name")), str(root))
    rep = plan["replace"]
    return (f"Install {args.get('name')} into {root.name}: write {len(plan['files'])} files under Assets/GodsEye ({plan['pipeline'].upper()})"
            + (f"; replaces {len(rep)} existing file(s), backed up first: {', '.join(rep[:4])}" if rep else "; no existing file is replaced"))


async def start(root: Path, args: dict) -> tuple[str, str]:
    desc = str(args.get("description") or "").strip()
    if len(desc) < 3:
        return "Describe what to build.", "studio: no description"
    unity = str(args.get("unity") or "auto")
    deliver = {}
    if unity != "none":
        deliver["unity"] = unity if unity in ("auto", "urp", "hdrp") else "auto"   # installing into the project is its own approved step
    if args.get("open_in_blender"):
        deliver["blender"] = True
    common = {"budget": args.get("polygon_budget") or "medium", "tex": int(args.get("texture_size") or 2048), "deliver": deliver, "source": "code agent"}
    img = str(args.get("image_path") or "").strip()
    if img:
        f = (root / img).resolve()
        if root.resolve() not in f.parents or not f.is_file() or f.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
            return f"{img} is not a picture inside the project.", "studio: bad image path"
        dst = C.UPLOADS / f"{db.uid()}{f.suffix.lower()}"
        shutil.copyfile(f, dst)
        a = db.add_asset("upload", dst, jobs.mime_of(str(dst)), {"name": f.name, "from": "code agent"})
        j = jobs.new_job("model3d", {"asset_id": a["id"], "prompt": desc, **common})
    else:
        j = jobs.new_job("prompt3d", {"prompt": desc, "candidates": 1, **common})
    await jobs.enqueue(j)
    return (f"Started God's Eye job {j['id']} ({j['kind']}): stages {' -> '.join(j['stages'])}. Call studio_wait with this job id.",
            f"started 3D job {j['id']}")


def result_text(j: dict) -> str:
    if j["status"] != "done":
        return f"Job {j['id']} {j['status']}: {j.get('error') or j.get('message')}"
    m = (j.get("result") or {}).get("model") or {}
    name = m.get("name")
    try:
        s = _model_summary(name)
    except (FileNotFoundError, ValueError):
        s = {"name": name}
    return f"Job {j['id']} done. Model '{name}':\n" + json.dumps(s, indent=1)[:6000]


async def wait(job_id: str, max_seconds: int):
    """Async generator: ('progress', text) while the job runs, then ('done', text)."""
    j = jobs._jobs.get(job_id)
    if not j:
        d = db.get_job(job_id)
        yield ("done", f"Job {job_id} is not running in this session" + (f" (it ended: {d['status']} {d.get('error') or ''})" if d else " (unknown id)"))
        return
    end = time.time() + max(10, min(1800, int(max_seconds or 900)))
    last = None
    while j["status"] in ("queued", "running") and time.time() < end:
        msg = f"{j['stages'][j['stage']] if j['stage'] < len(j['stages']) else ''}: {j.get('message')} ({round((j.get('progress') or 0) * 100)}%)"
        if msg != last:
            last = msg
            yield ("progress", msg)
        await asyncio.sleep(2)
    if j["status"] in ("queued", "running"):
        yield ("done", f"Job {job_id} is still {j['status']} after {max_seconds} s: {j.get('message')}. Call studio_wait again to keep waiting.")
        return
    yield ("done", result_text(j))


async def run_tool(root: Path, name: str, args: dict) -> tuple[str, str]:
    """Every studio tool except studio_wait (which streams progress)."""
    try:
        if name == "studio_create_3d_model":
            return await start(root, args)
        if name == "studio_models":
            rows = []
            for d in sorted((p for p in C.MODELS3D.iterdir() if (p / "report.json").is_file()), key=lambda p: p.stat().st_mtime, reverse=True)[:30]:
                rep = json.loads((d / "report.json").read_text(encoding="utf-8"))
                rt = rep.get("retopo") or {}
                rows.append(f"{d.name}: {(rep.get('verify') or {}).get('triangles')} triangles, {len(rt.get('parts') or [])} parts, "
                            f"{'game-ready' if rt else 'high-poly only'}, {', '.join(p.get('display') or p['name'] for p in (rt.get('parts') or [])[:6])}")
            return "\n".join(rows) or "The library is empty.", f"listed {len(rows)} models"
        if name == "studio_model_info":
            return json.dumps(_model_summary(str(args.get("name"))), indent=1)[:8000], f"read model {args.get('name')}"
        if name == "studio_unity_check":
            nm = str(args.get("name"))
            pipe = args.get("pipeline") or studio.pick_pipeline("auto")
            res = await studio.unity_check(nm, pipe)
            v = res.get("verdict") or {}
            return (f"Unity {pipe.upper()} check of {nm}: {v.get('verdict')}" + (f" - {'; '.join(v.get('reasons') or [])}" if v.get("reasons") else "")
                    + f"\nnotes: {'; '.join(v.get('notes') or [])}"), f"Unity check {nm}: {v.get('verdict')}"
        if name == "studio_unity_install":
            nm = str(args.get("name"))
            res = await studio.install_unity(nm, str(root))
            return json.dumps({k: v for k, v in res.items()}, indent=1)[:6000], (f"installed {nm} into {root.name}: " + ("ok" if res.get("ok") else "check failed"))
        if name == "studio_open_in_blender":
            nm = str(args.get("name"))
            res = await studio.open_in_blender(nm)
            return json.dumps(res, indent=1)[:4000], ("opened in Blender, scene checked through MCP" if res.get("verified") else "opened in Blender (not checked)"
                                                       if res.get("opened") else "Blender did not open")
    except (FileNotFoundError, ValueError, RuntimeError) as e:
        return f"{type(e).__name__}: {e}", f"{name} failed"
    return "Unknown studio tool.", ""
