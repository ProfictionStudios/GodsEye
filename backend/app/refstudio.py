"""3D Reference Studio: a project-based pipeline from a prompt and/or reference pictures to a 3D model.

  1. Reference image   - one clean picture of the whole object (MiniMax H3 text-to-image, or H3 edit of an uploaded picture,
                          or the uploaded picture itself), checked by Demon (vision).
  2. All sides         - six views (front, back, left, right, top, bottom) drawn by H3 edit FROM THE ACCEPTED PICTURE with one
                          seed, so every view starts from the same object; Demon scores each view against that picture.
  3. Split parts       - Demon (vision) lists the physical components with boxes; one queued task per part draws that part alone
                          (H3 edit of the accepted picture), and Demon checks it shows only that part, complete.
  4. 3D model          - the approved views go to the existing 3D pipeline (Pixal3D multi-view needs front/left/back/right;
                          top and bottom are reference only), and each approved part can be built as its own mesh.

Every step is a normal job (kind "refstudio") in the shared queue, so the Task Manager shows its progress, log, cancel and retry.
A project is a folder <outputs>/reference-studio/<id>/ with project.json and its pictures (every picture is also an asset).
"""
from __future__ import annotations

import base64
import io
import json
import random
import re
import shutil
import threading
import time
from pathlib import Path

import httpx
from PIL import Image

from . import quality_modes
from . import comfy, config as C, db, jobs, routing, views3d

ROOT = C.OUTPUTS / "reference-studio"
VIEWS6 = ("front", "back", "left", "right", "top", "bottom")
ORBIT = views3d.ORDER          # the four views Pixal3D multi-view uses
_KEEP_TOP = ("Keep exactly the same object: same shape, proportions, colours, materials and every detail. The whole object visible "
             "and centred, plain light grey studio background, soft even light, no shadow.")
VIEW_PROMPTS = {**views3d.PROMPTS,
                # first try ("show it from directly above") came back as another front view: say what must and must not be visible
                "top": "Bird's-eye view of this {obj}: the camera is directly overhead, looking straight DOWN at it (plan view). We see the top "
                       "surfaces of the {obj}; its front face is NOT visible, only its top edge. The front of the {obj} points to the BOTTOM edge "
                       "of the image. " + _KEEP_TOP,
                "bottom": "View of this {obj} from directly underneath: the camera is below it looking straight UP at its underside (the base "
                          "seen from below). The front of the {obj} points to the TOP edge of the image. " + _KEEP_TOP}
ANGLES = {"front": "straight front view at eye level", "three-quarter": "three-quarter front view", "side": "side view at eye level, 90 degrees"}
STAGES = {
    "main": ["Prompt design (Demon)", "Reference image (Davency)", "Picture check (Demon)"],
    "views": ["Draw views (Davency)", "Consistency check (Demon)"],
    "parts": ["Find parts (Demon)", "Queue part pictures"],
    "part": ["Part picture (Davency)", "Part check (Demon)"],
    "part_edit": ["Edit the part picture (Davency)", "Part check (Demon)"],
    "compare": ["Model outlines and facing (3D Engine)", "Cut out the views (Davency)", "Measure the overlap"],
    "assemble": ["Find the parts in the views (Demon)", "Place parts and pack the atlas (3D Engine)", "Verify"],
}
_lock = threading.Lock()


# ------------------------------------------------------------------ project files
def _dir(pid: str) -> Path:
    if not re.fullmatch(r"[a-z0-9]{6,40}", pid or ""):
        raise KeyError("bad project id")
    return ROOT / pid


def load(pid: str) -> dict:
    f = _dir(pid) / "project.json"
    if not f.is_file():
        raise KeyError("project not found")
    return json.loads(f.read_text(encoding="utf-8"))


def _save(d: dict):
    d["updated"] = time.time()
    f = _dir(d["id"]) / "project.json"
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=2), encoding="utf-8")
    tmp.replace(f)


def update(pid: str, fn) -> dict:
    """Load, change (fn mutates the dict) and save under one lock: jobs and the API both write projects."""
    with _lock:
        d = load(pid)
        fn(d)
        _save(d)
        return d


def log(d: dict, text: str):
    d.setdefault("history", []).append({"time": time.time(), "text": text})
    d["history"] = d["history"][-200:]


def create(fields: dict) -> dict:
    pid = db.uid()
    (ROOT / pid / "images").mkdir(parents=True, exist_ok=True)
    d = {"id": pid, "name": (fields.get("name") or fields.get("prompt") or "New object").strip()[:60], "created": time.time(),
         "seed": random.randint(0, 2**40), "main": {"versions": [], "current": None, "accepted": False},
         "views": {v: {"versions": [], "current": None, "approved": False, "status": "empty"} for v in VIEWS6},
         "parts": {"status": "empty", "items": []}, "models": [], "history": []}
    d.update(_fields(fields))
    with _lock:
        _save(d)
    return d


def _fields(f: dict) -> dict:
    out = {}
    for k in ("name", "prompt", "category", "style", "materials", "details"):
        if k in f and f[k] is not None:
            out[k] = str(f[k]).strip()[:1500]
    if f.get("angle") in ANGLES:
        out["angle"] = f["angle"]
    if "refs" in f:
        refs = [a for a in (f.get("refs") or []) if isinstance(a, str) and db.get_asset(a)]
        out["refs"] = refs[:6]
    return out


def set_fields(pid: str, f: dict) -> dict:
    return update(pid, lambda d: d.update(_fields(f)))


def projects() -> list[dict]:
    out = []
    for f in ROOT.glob("*/project.json"):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        m = d["main"]
        cur = m["versions"][m["current"]] if m.get("current") is not None and m["versions"] else None
        out.append({"id": d["id"], "name": d.get("name"), "updated": d.get("updated"), "thumb": cur and cur["asset_id"],
                    "views": sum(1 for v in d["views"].values() if v.get("current") is not None), "parts": len(d["parts"]["items"])})
    return sorted(out, key=lambda x: -(x["updated"] or 0))


def current(slot: dict) -> dict | None:
    return slot["versions"][slot["current"]] if slot.get("current") is not None and slot.get("versions") else None


def asset_path(aid: str) -> str:
    a = db.get_asset(aid)
    if not a or not Path(a["path"]).is_file():
        raise RuntimeError("a picture of this project is no longer available")
    return a["path"]


# ------------------------------------------------------------------ public view (what the page shows)
def public(d: dict) -> dict:
    """The project plus live job states for every running step."""
    # queue position of each queued job (the shared queue is first in, first out)
    queued = [x["id"] for x in sorted(jobs._jobs.values(), key=lambda x: x["created"]) if x["status"] == "queued"]

    def job_state(jid):
        if not jid:
            return None
        j = jobs._jobs.get(jid) or db.get_job(jid)
        if not j:
            return None
        st = {"id": jid, "status": j["status"], "progress": j.get("progress"), "message": j.get("message"), "error": j.get("error")}
        if j["status"] == "queued" and jid in queued:
            st["position"] = queued.index(jid) + 1
        return st
    out = json.loads(json.dumps(d))
    out["main"]["job"] = job_state(d["main"].get("job"))
    for v in out["views"].values():
        v["job"] = job_state(v.get("job"))
    out["parts"]["job"] = job_state(d["parts"].get("job"))
    for it in out["parts"]["items"]:
        it["job"] = job_state(it.get("job"))
    # a task cancelled or failed while still queued never ran, so its picture slot still says queued: show the task's end state
    for s in [*out["views"].values(), out["parts"], *out["parts"]["items"]]:
        js = s.get("job")
        if js and js["status"] in ("error", "cancelled") and s.get("status") in ("queued", "waiting", "running", "checking"):
            s["status"], s["error"] = js["status"], js.get("error")
    for c in out.get("comparisons", {}).values():
        c["job"] = job_state(c.get("job"))
        if c["job"] and c["job"]["status"] in ("error", "cancelled") and c.get("status") in ("queued", "running"):
            c["status"], c["error"] = c["job"]["status"], c["job"].get("error")
    out["models"] = model_results(d)
    for m in out["models"]:
        m["job"] = job_state(m.get("job"))
    out["ready_for_3d"] = {"orbit_approved": [v for v in ORBIT if d["views"][v].get("approved")],
                           "accepted": d["main"].get("accepted")}
    return out


# ------------------------------------------------------------------ starting steps (each one a job)
async def start(pid: str, op: str, **kw) -> dict:
    d = load(pid)
    if op == "main":
        if not (d.get("prompt") or d.get("refs")):
            raise ValueError("Write what to make, or add a reference picture")
    elif op in ("views", "parts", "part", "part_edit"):
        if not d["main"].get("accepted"):
            raise ValueError("Accept a reference picture first")
    if op in ("part", "part_edit"):
        if not any(it["id"] == kw.get("part") for it in d["parts"]["items"]):
            raise ValueError("unknown part")
    if op == "part_edit":
        it = next(i for i in d["parts"]["items"] if i["id"] == kw.get("part"))
        if not current(it):
            raise ValueError("that part has no picture to edit yet")
        if len(str(kw.get("request") or "").strip()) < 3:
            raise ValueError("describe the change")
    params = {"project": pid, "op": op, "_stages": STAGES[op], **kw, "prompt": d.get("prompt") or d.get("name") or ""}
    j = jobs.new_job("refstudio", params)
    _attach(j, "queued")
    await jobs.enqueue(j)
    return j


def _attach(j: dict, status: str):
    """Point the project's picture slots at this task (also when the Task Manager retries a studio task: a new task id)."""
    p = j["params"]
    op = p["op"]

    def mark(x):
        if op == "main":
            x["main"]["job"] = j["id"]
        elif op == "views":
            for v in p.get("views") or VIEWS6:
                if not (p.get("only_missing") and x["views"][v].get("current") is not None):
                    x["views"][v]["job"], x["views"][v]["status"], x["views"][v]["error"] = j["id"], status, None
        elif op == "parts":
            x["parts"]["job"], x["parts"]["status"], x["parts"]["error"] = j["id"], status, None
        elif op in ("part", "part_edit"):
            for it in x["parts"]["items"]:
                if it["id"] == p.get("part"):
                    it["job"], it["status"], it["error"] = j["id"], status, None
        if status == "queued":
            log(x, f"queued: {op}" + (f" ({', '.join(p['views'])})" if p.get("views") else "") + (f" ({p['part']})" if p.get("part") else ""))
    update(p["project"], mark)


async def run(j: dict):
    p = j["params"]
    op = p["op"]
    fn = {"main": _run_main, "views": _run_views, "parts": _run_parts, "part": _run_part, "part_edit": _run_part_edit, "compare": _run_compare,
          "assemble": _run_assemble}[op]
    try:
        if op not in ("compare", "assemble"):
            _attach(j, "waiting" if op == "views" else "running")
        await fn(j, p["project"])
    except (jobs.JobCancelled, comfy.Cancelled):
        _mark_failed(p, "cancelled", "Cancelled")
        raise
    except Exception as e:
        _mark_failed(p, "error", str(e) or type(e).__name__)
        raise


def _mark_failed(p: dict, status: str, err: str):
    def f(d):
        if p["op"] == "views":
            for v in p.get("views") or VIEWS6:
                if d["views"][v].get("status") in ("queued", "waiting", "running"):
                    d["views"][v]["status"], d["views"][v]["error"] = status, err
        elif p["op"] == "parts":
            d["parts"]["status"], d["parts"]["error"] = status, err
        elif p["op"] == "part":
            for it in d["parts"]["items"]:
                if it["id"] == p.get("part"):
                    it["status"], it["error"] = status, err
        elif p["op"] == "compare":
            d.setdefault("comparisons", {}).setdefault(p.get("model"), {}).update(status=status, error=err)
        log(d, f"{p['op']} {status}: {err}")
    try:
        update(p["project"], f)
    except KeyError:
        pass


# ------------------------------------------------------------------ helpers
async def _draw(j: dict, pid: str, engine: str, prompt: str, src: str | None, tag: str, lo: float, hi: float, label: str,
                seed: int, extra: dict | None = None) -> dict:
    """One Davency picture into the project folder, registered as an asset. Returns a version record."""
    img_name = comfy.stage_input(src) if src else None

    async def prog(frac, msg):
        await jobs.emit(j, progress=None if frac is None else lo + (hi - lo) * frac, message=f"{label}: {msg}")
    params = {"prompt": prompt, "aspect": "1:1", "count": 1, "enhance": False, **(extra or {})}
    t0 = time.time()
    try:
        res = await comfy.run_workflow(engine, params, seed, img_name, tag, prog, cancelled=lambda: j["cancel"])
    except comfy.ComfyError as e:
        if not e.oom:
            raise
        await jobs.emit(j, message="GPU out of memory - freeing VRAM and retrying once")
        from . import services
        await services.comfy_free()
        res = await comfy.run_workflow(engine, params, seed, img_name, tag + "r", prog, cancelled=lambda: j["cancel"])
    f = next((x for x in res["files"] if x["path"].lower().endswith((".png", ".jpg", ".jpeg", ".webp"))), None)
    if not f:
        raise RuntimeError("Davency finished but returned no picture")
    dst = _dir(pid) / "images" / f"{tag}{Path(f['path']).suffix}"
    shutil.copyfile(f["path"], dst)
    with Image.open(dst) as im:
        w, h = im.size
    a = db.add_asset("image", dst, jobs.mime_of(str(dst)), {"prompt": prompt, "seed": seed, "engine": comfy.ENGINE_NAMES.get(engine, engine),
                                                             "width": w, "height": h, "for": "reference-studio", "project": pid})
    return {"asset_id": a["id"], "prompt": prompt, "seed": seed, "engine": comfy.ENGINE_NAMES.get(engine, engine), "time": time.time(),
            "seconds": round(time.time() - t0), "width": w, "height": h}


async def _vision(images: list[str], prompt: str, max_side: int = 1024, num_predict: int = 1500, think: bool = False) -> dict:
    """Ask the local vision model (Settings > Models > Image understanding) for a JSON answer about one or more pictures."""
    model = await routing.pick_name("vision")
    await routing.make_room(model)
    b64 = []
    for path in images:
        with Image.open(path) as im:
            im = im.convert("RGB")
            im.thumbnail((max_side, max_side))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=90)
        b64.append(base64.b64encode(buf.getvalue()).decode())
    async with httpx.AsyncClient(timeout=900 if think else 300) as c:
        r = await c.post(f"{C.OLLAMA_URL}/api/chat", json={
            "model": model, "stream": False, "think": bool(think), "format": "json", "keep_alive": "5m",
            "options": {"temperature": 0.1, "num_ctx": await routing.reuse_ctx(model, jobs.HELPER_CTX), "num_predict": num_predict},
            "messages": [{"role": "user", "content": prompt, "images": b64}]})
    if r.status_code != 200:
        raise RuntimeError(f"{model}: HTTP {r.status_code} {r.text[:200]}")
    txt = r.json()["message"]["content"]
    try:
        out = json.loads(txt)
    except Exception:
        try:
            out = json.loads(txt[:txt.rfind("}") + 1])   # cut-off answers: keep the complete part
        except Exception:
            raise RuntimeError(f"{model} gave no readable answer")
    out["_model"] = model
    return out


def _media(vers: list[dict], label: str) -> list[dict]:
    """A step's pictures as task outputs (the Task Manager lists them)."""
    return [{"type": "image", "asset_id": v["asset_id"], "url": f"/api/assets/{v['asset_id']}/file", "name": label} for v in vers]


def _describe(d: dict) -> str:
    bits = [d.get("prompt") or d.get("name") or ""]
    for k, label in (("category", "Category"), ("style", "Style"), ("materials", "Materials"), ("details", "Design details")):
        if d.get(k):
            bits.append(f"{label}: {d[k]}")
    return ". ".join(b.strip().rstrip(".") for b in bits if b and b.strip())


# ------------------------------------------------------------------ 1) the reference picture
async def _run_main(j: dict, pid: str):
    d = load(pid)
    p = j["params"]
    use_upload = p.get("use_upload")
    refs = d.get("refs") or []
    update(pid, lambda x: log(x, "drawing the reference picture" if not use_upload else "using the uploaded picture"))
    if use_upload:
        if not refs:
            raise ValueError("No uploaded picture to use")
        a = db.get_asset(refs[0])
        ver = {"asset_id": refs[0], "prompt": "(your uploaded picture)", "engine": "uploaded", "time": time.time(), "seed": None,
               "width": (a["meta"] or {}).get("width"), "height": (a["meta"] or {}).get("height")}
    else:
        text = _describe(d)
        angle = ANGLES.get(d.get("angle") or "three-quarter", ANGLES["three-quarter"])
        notes = []
        # extra reference pictures (2nd and later) are described by Demon; their details go into the prompt
        if len(refs) > 1:
            await jobs.emit(j, stage=0, progress=0.03, message="Demon is reading your other reference pictures")
            await jobs.gpu_prepare("llm")
            for aid in refs[1:]:
                jobs.check(j)
                try:
                    an = await jobs.analyse_image(asset_path(aid), text)
                    if not an.get("skipped"):
                        notes.append(", ".join(x for x in [an.get("object_type"), an.get("materials") if isinstance(an.get("materials"), str) else
                                                           ", ".join(an.get("materials") or [])] + list(an.get("important_details") or [])[:5] if x))
                except Exception as e:
                    notes.append("")
                    update(pid, lambda x, e=e: log(x, f"could not read a reference picture: {e}"))
        if text and notes:
            text += ". Also follow these details from the other reference pictures: " + "; ".join(n for n in notes if n)
        await jobs.emit(j, stage=0, progress=0.06, message="Demon is writing the picture prompt")
        await jobs.gpu_prepare("llm")
        jobs.check(j)
        view = "front" if d.get("angle") == "front" else "three-quarter"
        design = await jobs.design_prompt(text or "the object in the reference picture", view)
        prompt = design["prompt"]
        if d.get("angle") == "side":
            prompt += ", seen exactly from the side at eye level"
        await jobs.emit(j, stage=0, progress=0.1, message=f"Prompt written by {design['by']}" + (f" ({design['why']})" if design.get("why") else ""))
        await jobs.ensure_comfy(j)
        if refs:   # picture + words: H3 edit of the first reference picture
            engine = comfy.pick("edit")
            miss = comfy.missing(engine)
            if miss:
                raise RuntimeError("Missing Davency model files: " + ", ".join(m["file"] for m in miss))
            await jobs.gpu_prepare("h3_image" if engine == "edit_h3" else "edit")
            edit_prompt = ("Turn this into a clean reference picture of ONE object for 3D modelling: " + prompt +
                           f". Show the complete object, {angle}, nothing cut off, plain light grey studio background, soft even light, no shadow.")
            ver = await _draw(j, pid, engine, edit_prompt, asset_path(refs[0]), f"main_{int(time.time())}", 0.12, 0.8,
                              "Drawing the reference picture", d["seed"] + len(d["main"]["versions"]))
        else:
            engine = comfy.pick("t2i")
            miss = comfy.missing(engine)
            if miss:
                raise RuntimeError("Missing Davency model files: " + ", ".join(m["file"] for m in miss))
            await jobs.gpu_prepare("h3_image" if engine == "t2i_h3" else "t2i")
            ver = await _draw(j, pid, engine, prompt, None, f"main_{int(time.time())}", 0.12, 0.8, "Drawing the reference picture",
                              d["seed"] + len(d["main"]["versions"]))
        ver["design_by"] = design["by"]
    # check the picture (one whole object, plain background, not cropped)
    await jobs.emit(j, stage=2, progress=0.85, message="Demon is checking the picture (one whole object, nothing cut off, plain background)")
    await jobs.gpu_prepare("llm")
    jobs.check(j)
    try:
        an = await jobs.analyse_image(asset_path(ver["asset_id"]), _describe(d))
    except Exception as e:
        an = {"skipped": f"{type(e).__name__}: {e}"}
    ver["check"] = {"problems": jobs.reference_problems(an), "view": an.get("view"), "object": an.get("object_type"),
                    "skipped": an.get("skipped"), "model": an.get("model")}

    def save(x):
        x["main"]["versions"].append(ver)
        x["main"]["current"] = len(x["main"]["versions"]) - 1
        x["main"]["accepted"] = False
        x["main"]["object"] = an.get("object_type") or x["main"].get("object")
        log(x, f"reference picture {len(x['main']['versions'])} ready" + (f" (check: {'; '.join(ver['check']['problems'])})" if ver["check"]["problems"] else ""))
    update(pid, save)
    await jobs.finish(j, "done", result={"project": pid, "picture": ver, "media": _media([ver], "reference picture")})


# ------------------------------------------------------------------ 2) the six views
# The camera direction is asked for WITHOUT saying which one is expected: asked "is this the top view?", the model said yes to a
# front view in testing. Its answer is compared with the expected direction here.
CONSIST_Q = ("Picture 1 is a reference object. Picture 2 shows an object, possibly the same one from another side. "
             "Reply ONLY JSON: {\"same_object\": true|false (is it the same object, not a different design?), \"score\": 1-10 (10 = same design, "
             "proportions, parts, colours and materials; judge only what can be seen from picture 2's side), "
             "\"camera\": one of \"front\", \"back\", \"left side\", \"right side\", \"top\", \"bottom\", \"three-quarter\" (where is picture 2's camera "
             "relative to the object: top = looking straight down at its top, bottom = looking up at its underside), "
             "\"differences\": [short strings]}")
CAMERA_OK = {"front": ("front",), "back": ("back",), "left": ("left side", "left"), "right": ("right side", "right"), "top": ("top",), "bottom": ("bottom",)}
HOW = {"front": "the front faces the camera", "back": "seen from behind", "left": "the object's left side, its front pointing to image-left",
       "right": "the object's right side, its front pointing to image-right", "top": "seen from directly above", "bottom": "seen from directly below"}


async def _run_views(j: dict, pid: str):
    p = j["params"]
    d = load(pid)
    main = current(d["main"])
    if not main or not d["main"].get("accepted"):
        raise ValueError("Accept a reference picture first")
    todo = [v for v in (p.get("views") or VIEWS6) if not (p.get("only_missing") and d["views"][v].get("current") is not None)]
    if not todo:
        await jobs.finish(j, "done", result={"project": pid, "views": [], "note": "every view already exists"})
        return
    engine = comfy.pick("edit")
    miss = comfy.missing(engine)
    if miss:
        raise RuntimeError("Missing Davency model files: " + ", ".join(m["file"] for m in miss))
    await jobs.emit(j, stage=0, progress=0.02, message="Preparing GPU for drawing the views")
    await jobs.ensure_comfy(j)
    await jobs.gpu_prepare("h3_image" if engine == "edit_h3" else "edit")
    src = asset_path(main["asset_id"])
    done, failed = {}, {}
    span = 0.8 / len(todo)
    for k, v in enumerate(todo):
        jobs.check(j)
        update(pid, lambda x, v=v: x["views"][v].update(status="running", error=None))
        try:
            # one seed for every view of the project, so all views start from the same noise as well as the same picture
            obj = d["main"].get("object") or d.get("name") or "object"
            ver = await _draw(j, pid, engine, VIEW_PROMPTS[v].replace("{obj}", obj), src, f"view_{v}_{int(time.time())}", 0.03 + k * span, 0.03 + (k + 1) * span,
                              f"Drawing the {v} view ({k + 1}/{len(todo)})", d["seed"] + 101 + len(d["views"][v]["versions"]), {"mp": 1.0})
            done[v] = ver

            def save(x, v=v, ver=ver):
                s = x["views"][v]
                s["versions"].append(ver)
                s["current"], s["approved"], s["status"] = len(s["versions"]) - 1, False, "checking"
            update(pid, save)
        except (jobs.JobCancelled, comfy.Cancelled):
            raise
        except Exception as e:
            failed[v] = str(e) or type(e).__name__
            update(pid, lambda x, v=v: x["views"][v].update(status="error", error=failed[v]))
    # consistency check: does each view show the same object as the accepted picture?
    if done:
        await jobs.emit(j, stage=1, progress=0.85, message="Demon is comparing every view with the reference picture")
        await jobs.gpu_prepare("llm")
        for v, ver in done.items():
            jobs.check(j)
            try:
                c = await _vision([src, asset_path(ver["asset_id"])], CONSIST_Q, 768, 400)
                cam = str(c.get("camera") or "").lower().strip()
                chk = {"score": c.get("score"), "same_object": c.get("same_object"), "camera": cam or None,
                       # top / bottom: in testing the model called a correct top view "back" and a wrong one "top", so its
                       # direction is kept as a note there and not turned into a pass / fail
                       "right_view": (cam in CAMERA_OK[v]) if cam and v in ORBIT else None, "differences": (c.get("differences") or [])[:6], "model": c.get("_model")}
            except Exception as e:
                chk = {"skipped": f"{type(e).__name__}: {e}"}

            def save(x, v=v, chk=chk, aid=ver["asset_id"]):
                s = x["views"][v]
                for vv in s["versions"]:
                    if vv["asset_id"] == aid:
                        vv["check"] = chk
                s["status"] = "done"
            update(pid, save)
    update(pid, lambda x: log(x, f"views drawn: {', '.join(done) or 'none'}" + (f"; failed: {', '.join(failed)}" if failed else "")))
    if failed and not done:
        raise RuntimeError("; ".join(f"{v}: {e}" for v, e in failed.items()))
    await jobs.finish(j, "done", result={"project": pid, "views": list(done), "failed": failed,
                                         "media": [m for v, ver in done.items() for m in _media([ver], f"{v} view")]})


# ------------------------------------------------------------------ 3) parts
PARTS_Q = ("This picture shows {obj}. List its separate physical components: the parts a 3D artist would model as separate meshes "
           "(for example body, cockpit, rotor, wheels, doors, lid, handle, engine). Include small mechanical parts only if they are clearly "
           "visible. At most 14 parts. For each part give a bounding box around ALL of it in this picture. Reply ONLY JSON: "
           "{{\"object\": str, \"parts\": [{{\"name\": str (1-3 lowercase words), \"bbox_2d\": [x1, y1, x2, y2], \"moving\": true|false "
           "(true if it would be animated or interact separately, e.g. rotor, door, wheel)}}]}} with coordinates normalised 0-1000.")
PART_PROMPT = ("Show ONLY the {name} of this {obj}, as a separate component taken off the {obj}: the complete {name} with nothing missing, "
               "the same shape, proportions, colours, materials and wear as in the picture, in the same orientation as in the picture. "
               "Nothing else from the {obj}: no other parts. Centred, the whole part visible, plain light grey studio background, soft even "
               "light, no shadow.")
PART_Q = ("The picture should show ONLY the {name} of a {obj}, complete, as one separate component on a plain background. Reply ONLY JSON: "
          "{{\"only_that_part\": true|false (false if other parts of the {obj} or the whole {obj} are shown), \"complete\": true|false, "
          "\"is_a_{slug}\": true|false, \"issues\": [short strings]}}")


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (s or "").lower()).strip("_")[:40] or "part"


async def _run_parts(j: dict, pid: str):
    d = load(pid)
    main = current(d["main"])
    src = asset_path(main["asset_id"])
    obj = d["main"].get("object") or d.get("name") or "object"
    update(pid, lambda x: x["parts"].update(status="running", error=None))
    await jobs.emit(j, stage=0, progress=0.05, message=f"Demon is finding the separate parts of the {obj}")
    await jobs.gpu_prepare("llm")
    jobs.check(j)
    r = await _vision([src], PARTS_Q.format(obj=f"a {obj}"))
    raw = [x for x in (r.get("parts") or []) if isinstance(x, dict) and x.get("name")]
    if not raw:
        raise RuntimeError(f"{r.get('_model')} found no parts in the picture")
    with Image.open(src) as im:
        im = im.convert("RGB")
        W, H = im.size
        items, seen = [], set()
        for x in raw[:14]:
            pid_ = _slug(x["name"])
            n = 2
            while pid_ in seen:
                pid_ = f"{_slug(x['name'])}_{n}"
                n += 1
            seen.add(pid_)
            bb = x.get("bbox_2d") or []
            box = None
            if len(bb) == 4 and all(isinstance(v, (int, float)) for v in bb):
                x1, y1, x2, y2 = (max(0, min(1000, float(v))) for v in bb)
                if x2 - x1 > 5 and y2 - y1 > 5:
                    box = [round(x1), round(y1), round(x2), round(y2)]
            crop_aid = None
            if box:   # the part's area cut from the reference picture (shown as its thumbnail until its own picture exists)
                c = im.crop((box[0] * W / 1000, box[1] * H / 1000, box[2] * W / 1000, box[3] * H / 1000))
                cf = _dir(pid) / "images" / f"crop_{pid_}_{int(time.time())}.png"
                c.save(cf)
                crop_aid = db.add_asset("image", cf, "image/png", {"for": "reference-studio", "project": pid, "crop": pid_})["id"]
            items.append({"id": pid_, "name": str(x["name"]).strip()[:40], "bbox": box, "moving": bool(x.get("moving")), "crop": crop_aid,
                          "versions": [], "current": None, "approved": False, "status": "waiting", "error": None})
    obj_name = r.get("object") or obj

    def save(x):
        x["parts"].update(status="done", items=items, object=obj_name, found_by=r.get("_model"), found=time.time())
        log(x, f"found {len(items)} parts: {', '.join(i['name'] for i in items)}")
    update(pid, save)
    # the part-picture queue: one task per part, so each one can be watched, cancelled and retried on its own
    await jobs.emit(j, stage=1, progress=0.9, message=f"Queueing {len(items)} part pictures")
    queued = []
    if j["params"].get("draw", True):
        for it in items:
            q = await start(pid, "part", part=it["id"])
            queued.append(q["id"])
    await jobs.finish(j, "done", result={"project": pid, "parts": [i["name"] for i in items], "queued": queued})


async def _run_part(j: dict, pid: str):
    p = j["params"]
    d = load(pid)
    it = next(x for x in d["parts"]["items"] if x["id"] == p["part"])
    obj = d["parts"].get("object") or d["main"].get("object") or "object"
    src = asset_path(current(d["main"])["asset_id"])
    engine = comfy.pick("edit")
    miss = comfy.missing(engine)
    if miss:
        raise RuntimeError("Missing Davency model files: " + ", ".join(m["file"] for m in miss))
    others = [i["name"] for i in d["parts"]["items"] if i["id"] != it["id"]]
    update(pid, lambda x: [i.update(status="running", error=None) for i in x["parts"]["items"] if i["id"] == it["id"]])
    # Input: the part's own area cut from the reference picture (Demon's box). Given the whole picture, H3 edit drew the whole object
    # again for 5 of 7 fan parts in testing; given the area it has far less of the rest to copy. Parts added by hand have no box.
    inp = _part_input(pid, src, it) if it.get("bbox") else src
    prompt = (PART_CROP_PROMPT if it.get("bbox") else PART_PROMPT).format(name=it["name"], obj=obj, others=", ".join(others[:10]) or "other parts")
    await jobs.emit(j, stage=0, progress=0.03, message=f"Preparing GPU for the {it['name']} picture")
    await jobs.ensure_comfy(j)
    tries, made = 2, []
    for t in range(tries):
        jobs.check(j)
        await jobs.gpu_prepare("h3_image" if engine == "edit_h3" else "edit")
        lo, hi = (0.05, 0.42) if t == 0 else (0.5, 0.85)
        ver = await _draw(j, pid, engine, prompt, inp, f"part_{it['id']}_{int(time.time())}", lo, hi,
                          f"Drawing the {it['name']}" + (" again (the first picture showed more than the part)" if t else ""),
                          d["seed"] + 301 + (len(it["versions"]) + t) * 7 + len(it["id"]), {"mp": quality_modes.get("h3_mp")})
        await jobs.emit(j, stage=1, progress=hi + 0.03, message=f"Demon is checking the {it['name']} picture")
        await jobs.gpu_prepare("llm")
        try:
            c = await _vision([asset_path(ver["asset_id"])], PART_Q.format(name=it["name"], obj=obj, slug=_slug(it["name"])), 768, 400)
            is_it = next((v for k, v in c.items() if k.startswith("is_a_")), None)
            ver["check"] = {"only_that_part": c.get("only_that_part"), "complete": c.get("complete"), "is_that_part": is_it,
                            "issues": (c.get("issues") or [])[:5], "model": c.get("_model")}
        except Exception as e:
            ver["check"] = {"skipped": f"{type(e).__name__}: {e}"}
        ver["input"] = "part area" if it.get("bbox") else "whole picture"
        made.append(ver)
        ck = ver["check"]
        if ck.get("skipped") or (ck.get("only_that_part") is not False and ck.get("is_that_part") is not False):
            break
    good = [v for v in made if v["check"].get("only_that_part") is not False and v["check"].get("is_that_part") is not False]
    pick = made.index(good[0]) if good else len(made) - 1

    def passed(v):
        ck = v.get("check") or {}
        return ck.get("only_that_part") is not False and ck.get("is_that_part") is not False

    def save(x):
        for i in x["parts"]["items"]:
            if i["id"] == it["id"]:
                base = len(i["versions"])
                prev = i.get("current")
                keep_prev = not good and prev is not None and prev < base and passed(i["versions"][prev])
                i["versions"].extend(made)
                # (19 Nov 2026: two failed head redraws replaced a good head picture as the current version)
                i["current"], i["approved"], i["status"], i["error"] = (prev if keep_prev else base + pick), False, "done", None
        log(x, f"part picture ready: {it['name']}" + ("" if good else " (Demon: still shows more than the part - regenerate or remove it)"))
    update(pid, save)
    await jobs.finish(j, "done", result={"project": pid, "part": it["id"], "pictures": made, "passed_check": bool(good),
                                         "media": _media(made, it["name"])})


async def _run_part_edit(j: dict, pid: str):
    """Edit the part's current picture with H3 (the picture itself is <Picture 1>), check it like any part picture, keep it as a new
    version. The new version only becomes current if it passes the check."""
    p = j["params"]
    d = load(pid)
    it = next(x for x in d["parts"]["items"] if x["id"] == p["part"])
    obj = d["parts"].get("object") or d["main"].get("object") or "object"
    cur = current(it)
    engine = comfy.pick("edit")
    update(pid, lambda x: [i.update(status="running", error=None) for i in x["parts"]["items"] if i["id"] == it["id"]])
    prompt = (f"<Picture 1> shows the {it['name']} of a {obj} as one separate component. Edit it: {p['request'].strip()}. Keep everything else "
              f"exactly the same: the same shape, proportions, colours, materials, lighting, framing and plain light grey background.")
    await jobs.ensure_comfy(j)
    await jobs.gpu_prepare("h3_image" if engine == "edit_h3" else "edit")
    ver = await _draw(j, pid, engine, prompt, asset_path(cur["asset_id"]), f"partedit_{it['id']}_{int(time.time())}", 0.05, 0.6,
                      f"Editing the {it['name']} picture", d["seed"] + 911 + len(it["versions"]) * 7, {"mp": quality_modes.get("h3_mp")})
    await jobs.emit(j, stage=1, progress=0.65, message=f"Demon is checking the edited {it['name']} picture")
    await jobs.gpu_prepare("llm")
    try:
        c = await _vision([asset_path(ver["asset_id"])], PART_Q.format(name=it["name"], obj=obj, slug=_slug(it["name"])), 768, 400)
        is_it = next((v for k, v in c.items() if k.startswith("is_a_")), None)
        ver["check"] = {"only_that_part": c.get("only_that_part"), "complete": c.get("complete"), "is_that_part": is_it,
                        "issues": (c.get("issues") or [])[:5], "model": c.get("_model")}
    except Exception as e:
        ver["check"] = {"skipped": f"{type(e).__name__}: {e}"}
    ver["input"] = f"edit of version {it['current']}: {p['request'].strip()}"
    ok = ver["check"].get("only_that_part") is not False and ver["check"].get("is_that_part") is not False

    def save(x):
        for i in x["parts"]["items"]:
            if i["id"] == it["id"]:
                i["versions"].append(ver)
                if ok:
                    i["current"], i["approved"] = len(i["versions"]) - 1, False
                i["status"], i["error"] = "done", None
        log(x, f"part picture edited: {it['name']} ({p['request'].strip()})" + ("" if ok else " - the edit failed the check, the earlier picture stays"))
    update(pid, save)
    await jobs.finish(j, "done", result={"project": pid, "part": it["id"], "pictures": [ver], "passed_check": ok, "media": _media([ver], it["name"])})


PART_CROP_PROMPT = ("This picture is cut out of a photo of a {obj} and shows its {name}, possibly with pieces of other parts at the edges. "
                    "Redraw it as the {name} ALONE: one separate, complete component, with any hidden or cut-off areas of the {name} completed, "
                    "the same shape, proportions, colours, materials and wear, in the same orientation. Remove every other part of the {obj} "
                    "({others}). Centred, the whole {name} visible with margin, plain light grey studio background, soft even light, no shadow.")


def _part_input(pid: str, src: str, it: dict) -> str:
    """The part's box (plus 12% margin) from the reference picture, centred on a light grey square: the edit model's input."""
    with Image.open(src) as im:
        im = im.convert("RGB")
        W, H = im.size
        x1, y1, x2, y2 = (it["bbox"][0] * W / 1000, it["bbox"][1] * H / 1000, it["bbox"][2] * W / 1000, it["bbox"][3] * H / 1000)
        mx, my = (x2 - x1) * 0.12, (y2 - y1) * 0.12
        c = im.crop((max(0, x1 - mx), max(0, y1 - my), min(W, x2 + mx), min(H, y2 + my)))
    S = 1024
    s = S * 0.8 / max(c.size)
    c = c.resize((max(1, round(c.width * s)), max(1, round(c.height * s))), Image.LANCZOS)
    # canvas in the picture's own background colour (median of the crop's border), so no visible rectangle is left for the model to copy
    px = c.load()
    border = [px[x, 0] for x in range(c.width)] + [px[x, c.height - 1] for x in range(c.width)] + \
             [px[0, y] for y in range(c.height)] + [px[c.width - 1, y] for y in range(c.height)]
    bg = tuple(sorted(p[k] for p in border)[len(border) // 2] for k in range(3))
    canvas = Image.new("RGB", (S, S), bg)
    canvas.paste(c, ((S - c.width) // 2, (S - c.height) // 2))
    f = _dir(pid) / "images" / f"partin_{it['id']}_{int(time.time())}.png"
    canvas.save(f)
    return str(f)


# ------------------------------------------------------------------ comparison: the built model against the view pictures
def _mask_box(img: Image.Image, H: int) -> Image.Image:
    """Binary mask cropped to the object and scaled to height H (keeps its own width/height ratio)."""
    m = img.convert("L").point(lambda v: 255 if v > 127 else 0)
    box = m.getbbox()
    if not box:
        raise ValueError("empty outline")
    m = m.crop(box)
    return m.resize((max(1, round(m.width * H / m.height)), H), Image.NEAREST)


def overlap(model_mask: Image.Image, ref_mask: Image.Image, H: int = 480) -> tuple[float, Image.Image]:
    """IoU of two outlines after both are cropped and scaled to the same height (the views are framed by height), and a difference
    picture: white = both, red = only the reference picture, blue = only the model."""
    a, b = _mask_box(model_mask, H), _mask_box(ref_mask, H)
    W = max(a.width, b.width) + 20
    ca, cb = Image.new("L", (W, H), 0), Image.new("L", (W, H), 0)
    ca.paste(a, ((W - a.width) // 2, 0))
    cb.paste(b, ((W - b.width) // 2, 0))
    from PIL import ImageChops
    both = ImageChops.multiply(ca, cb)                       # 255 only where both are 255
    either = ImageChops.lighter(ca, cb)
    n_both, n_either = both.histogram()[255], either.histogram()[255]
    iou = n_both / n_either if n_either else 0.0
    only_ref = ImageChops.subtract(cb, ca)
    only_model = ImageChops.subtract(ca, cb)
    diff = Image.merge("RGB", (ImageChops.lighter(both.point(lambda v: 220 if v else 0), only_ref),
                               both.point(lambda v: 220 if v else 0),
                               ImageChops.lighter(both.point(lambda v: 220 if v else 0), only_model)))
    return iou, diff


PASS_SCORE, PASS_VIEW = 60, 45    # outline match a model needs overall and in each side view to count as passed


def overlap_framed(model_mask: Image.Image, frame: list, ref_mask: Image.Image, view: str, H: int = 480) -> tuple[float, Image.Image]:
    """IoU at the model's REAL size. The model outline is cropped to the model's whole bounding box as projected into this view
    (`frame`, from the silhouette renderer), not to its own outline: a missing or misplaced part then shows as missing instead of the
    remaining piece being stretched to fill the frame (on 19 Nov 2026 two leftover fragments scored 67% that way).
    Side views are scaled by height and aligned at the bottom centre; top / bottom views by width, centred."""
    from PIL import ImageChops
    m = model_mask.convert("L").point(lambda v: 255 if v > 127 else 0)
    r = ref_mask.convert("L").point(lambda v: 255 if v > 127 else 0)
    rb = r.getbbox()
    if not rb:
        raise ValueError("empty reference outline")
    x0, y0, x1, y1 = (int(round(v)) for v in frame)
    m = m.crop((x0, y0, max(x1, x0 + 1), max(y1, y0 + 1)))
    r = r.crop(rb)
    flat = view in ("top", "bottom")
    if flat:   # scale by width
        sm, sr = H / max(1, m.width), H / max(1, r.width)
    else:      # scale by height
        sm, sr = H / max(1, m.height), H / max(1, r.height)
    m = m.resize((max(1, round(m.width * sm)), max(1, round(m.height * sm))), Image.NEAREST)
    r = r.resize((max(1, round(r.width * sr)), max(1, round(r.height * sr))), Image.NEAREST)
    W, Hc = max(m.width, r.width) + 20, max(m.height, r.height) + 20
    ca, cb = Image.new("L", (W, Hc), 0), Image.new("L", (W, Hc), 0)
    for canvas, im in ((ca, m), (cb, r)):
        canvas.paste(im, ((W - im.width) // 2, (Hc - im.height) // 2 if flat else Hc - 10 - im.height))
    both = ImageChops.multiply(ca, cb)
    either = ImageChops.lighter(ca, cb)
    n_both, n_either = both.histogram()[255], either.histogram()[255]
    iou = n_both / n_either if n_either else 0.0
    grey = both.point(lambda v: 220 if v else 0)
    diff = Image.merge("RGB", (ImageChops.lighter(grey, ImageChops.subtract(cb, ca)), grey, ImageChops.lighter(grey, ImageChops.subtract(ca, cb))))
    return iou, diff


def verdict(score, views: dict) -> dict:
    side = [r.get("iou") for v, r in views.items() if v in ORBIT and r.get("iou") is not None]
    weak = [v for v, r in views.items() if v in ORBIT and (r.get("iou") or 0) * 100 < PASS_VIEW]
    ok = score is not None and score >= PASS_SCORE and not weak and len(side) == len(ORBIT)
    return {"status": "passed" if ok else "needs improvement", "pass_score": PASS_SCORE, "pass_view": PASS_VIEW, "weak_views": weak}


async def start_compare(pid: str, model: str) -> dict:
    d = load(pid)
    if not any(current(d["views"][v]) for v in VIEWS6):
        raise ValueError("Draw the views first: the model is compared with them")
    if not (C.MODELS3D / model / "model.glb").is_file():
        raise ValueError("that model has no model.glb")
    try:
        j = jobs.new_job("refstudio", {"project": pid, "op": "compare", "model": model, "_stages": STAGES["compare"], "prompt": f"compare {model}"})
    except jobs.DuplicateJob as e:
        return e.job          # that comparison is already queued or running
    update(pid, lambda x: (x.setdefault("comparisons", {}).update({model: {"job": j["id"], "status": "queued"}}), log(x, f"queued: compare {model}")))
    await jobs.enqueue(j)
    return j


async def _run_compare(j: dict, pid: str):
    from . import blender
    model = j["params"]["model"]
    d = load(pid)
    out = _dir(pid) / "compare" / jobs.slug(model)
    out.mkdir(parents=True, exist_ok=True)
    update(pid, lambda x: x.setdefault("comparisons", {}).setdefault(model, {}).update(job=j["id"], status="running", error=None))
    glb = str(C.MODELS3D / model / "model.glb")
    views = [v for v in VIEWS6 if current(d["views"][v])]
    await jobs.emit(j, stage=1, progress=0.05, message=f"Cutting out the {len(views)} view pictures (BiRefNet)")
    await jobs.ensure_comfy(j)
    jobs.check(j)
    names = [comfy.stage_input(asset_path(current(d["views"][v])["asset_id"])) for v in views]
    masks = dict(zip(views, await comfy.foreground_masks(names, f"cmp_{int(time.time())}")))
    # which way does the model face? Its front is wherever the generator put it (a model built from a three-quarter picture faces
    # that picture's camera), so try 24 turns and keep the one whose outlines match the four side views best
    yaw, turns = 0.0, {}
    orbit = [v for v in ORBIT if v in masks]
    if orbit:
        await jobs.emit(j, stage=0, progress=0.3, message="3D Engine: finding which way the model faces (24 turns)")
        scan = (await blender.silhouettes(glb, str(out / "scan"), 256, scan=24))["scan"]
        refs = {v: Image.open(masks[v]) for v in orbit}
        shift = {"front": 0, "left": -90, "back": 180, "right": 90}   # camera turned by +x = model turned by -x
        angles = sorted(float(a) for a in scan)
        for a in angles:
            ious = []
            for v in orbit:
                b = (a + shift[v]) % 360
                key = min(scan, key=lambda s: min(abs(float(s) - b), 360 - abs(float(s) - b)))
                with Image.open(scan[key]) as sm:
                    try:
                        ious.append(overlap(sm, refs[v], 240)[0])
                    except ValueError:
                        ious.append(0.0)
            turns[a] = sum(ious) / len(ious)
        for r in refs.values():
            r.close()
        yaw = max(turns, key=turns.get)
    jobs.check(j)
    await jobs.emit(j, stage=0, progress=0.6, message=f"3D Engine: rendering the model's outline from six sides (turned {yaw:.0f} degrees)")
    shot = await blender.silhouettes(glb, str(out), 512, yaw=yaw)
    sil, frames = shot["silhouettes"], shot.get("frames") or {}
    await jobs.emit(j, stage=2, progress=0.85, message="Measuring the overlap of every view at the model's real size")
    res = {}
    for v, mpath in masks.items():
        try:
            with Image.open(sil[v]) as sm, Image.open(mpath) as rm:
                iou, diff = overlap_framed(sm, frames[v], rm, v) if v in frames else overlap(sm, rm)
            f = out / f"diff_{v}.png"
            diff.save(f)
            a = db.add_asset("image", f, "image/png", {"for": "reference-studio", "project": pid, "compare": model, "view": v})
            res[v] = {"iou": round(iou, 3), "diff": a["id"], "approved_view": bool(d["views"][v].get("approved"))}
        except Exception as e:
            res[v] = {"error": f"{type(e).__name__}: {e}"}
    scored = [r["iou"] for r in res.values() if "iou" in r]
    score = round(100 * sum(scored) / len(scored)) if scored else None

    def save(x):
        x.setdefault("comparisons", {})[model] = {"job": j["id"], "status": "done", "time": time.time(), "views": res, "score": score,
                                                  "verdict": verdict(score, res), "method": "framed" if frames else "outline-box",
                                                  "yaw": yaw, "yaw_scores": {str(round(a)): round(s, 3) for a, s in turns.items()}}
        log(x, (f"compared {model} with the views: outline match {score}%" + (f" (the model faces {yaw:.0f} degrees off its front)" if yaw else ""))
            if score is not None else f"compared {model}: no view could be measured")
    update(pid, save)
    # "model_name", not "model": the Task Manager reads "model" keys as the AI models a task used
    await jobs.finish(j, "done", result={"project": pid, "model_name": model, "score": score, "views": res})


# ------------------------------------------------------------------ assembly: separately built part meshes -> one model
BOXES_Q = ("This picture shows a {obj} seen from the {view}. Find each of these parts in it: {names}. For every part give the bounding box "
           "around ALL of that part as it is seen in this picture, or null if it cannot be seen from this side. Reply ONLY JSON: "
           "{{\"parts\": [{{\"name\": str (exactly as given), \"bbox_2d\": [x1, y1, x2, y2] or null}}]}} with coordinates normalised 0-1000.")
YAW_FROM_ANGLE = {"front": 0.0, "three-quarter": 45.0, "side": 90.0}


def part_meshes(d: dict) -> dict:
    """part id -> the newest finished part model built for it (name)."""
    out = {}
    for m in d.get("models", []):
        if not str(m.get("source", "")).startswith("part:"):
            continue
        j = jobs._jobs.get(m["job"]) or db.get_job(m["job"])
        mod = ((j or {}).get("result") or {}).get("model") or {}
        if (j or {}).get("status") == "done" and isinstance(mod, dict) and mod.get("name") and (C.MODELS3D / mod["name"] / "model.blend").is_file():
            out[m["source"][5:]] = mod["name"]
    return out


async def start_part_meshes(pid: str, opts: dict) -> list[dict]:
    """Build a mesh for every approved part that has none yet (one 3D task each)."""
    d = load(pid)
    have = part_meshes(d)
    running = {m["source"][5:] for m in d.get("models", []) if str(m.get("source", "")).startswith("part:")
               and (jobs._jobs.get(m["job"]) or {}).get("status") in ("queued", "running")}
    todo = [i for i in d["parts"]["items"] if i.get("approved") and i["id"] not in have and i["id"] not in running]
    if not todo:
        raise ValueError("every approved part already has a mesh (or one is being built)" if any(i.get("approved") for i in d["parts"]["items"])
                         else "Approve part pictures first")
    # adaptive density: one face budget for the whole character, shared by the parts' size in the picture (min 800 faces each)
    total = {"fast": 8000, "high": 24000, "ultra": 60000}[quality_modes.current()] if not opts.get("faces") else int(opts["faces"])
    area = {i["id"]: max(1.0, (i["bbox"][2] - i["bbox"][0]) * (i["bbox"][3] - i["bbox"][1])) if i.get("bbox") else 0.0 for i in d["parts"]["items"]}
    tot_area = sum(area.values()) or 1.0
    return [await start_model(pid, f"part:{i['id']}", {**opts, "parts": "off", "faces": max(800, int(total * area[i["id"]] / tot_area))}) for i in todo]


async def start_assemble(pid: str, opts: dict) -> dict:
    d = load(pid)
    meshes = part_meshes(d)
    if len(meshes) < 2:
        raise ValueError("Build at least two part meshes first")
    if not (d["views"]["front"].get("approved") and current(d["views"]["front"])):
        raise ValueError("Approve the front view first: parts are placed by where they are in the front and right views")
    params = {"project": pid, "op": "assemble", "atlas": int(opts.get("atlas") or quality_modes.get("atlas")), "stretch": bool(opts.get("stretch", True)),
              "_stages": STAGES["assemble"], "prompt": f"assemble {d.get('name')}"}
    j = jobs.new_job("refstudio", params)
    update(pid, lambda x: (x.setdefault("models", []).append({"job": j["id"], "source": "assembly", "label": f"assembled from {len(meshes)} parts",
                                                               "time": time.time()}), log(x, f"queued: assemble {len(meshes)} part meshes")))
    await jobs.enqueue(j)
    return j


def part_box(f: list, fsize: tuple, fobj: tuple, r: list | None = None, rsize: tuple | None = None, robj: tuple | None = None) -> list:
    """A part's 3D box [x0, x1, y0, y1, z0, z1, depth_guessed] in object-height units (model front facing -Y, z up from the bottom,
    x/y centred on the object) from its 2D boxes (0-1000) in the front view and, if found, the right view.
    fobj / robj: the whole object's pixel box (x0, y0, x1, y1) in each view; fsize / rsize: the pictures' pixel sizes."""
    fw, fh = fsize
    fx0, fy0, fx1, fy1 = fobj
    Hf, cxf = fy1 - fy0, (fx0 + fx1) / 2
    # front view: image right is the object's left (+X); image down is -Z
    x0, x1 = (f[0] * fw / 1000 - cxf) / Hf, (f[2] * fw / 1000 - cxf) / Hf
    z0, z1 = (fy1 - f[3] * fh / 1000) / Hf, (fy1 - f[1] * fh / 1000) / Hf
    if r and rsize and robj:
        rw, rh = rsize
        rx0, ry0, rx1, ry1 = robj
        Hr, cxr = ry1 - ry0, (rx0 + rx1) / 2
        # right view: the camera is at the object's right (-X) and its front (-Y) points to image-right, so image x grows toward -Y
        y0, y1 = -(r[2] * rw / 1000 - cxr) / Hr, -(r[0] * rw / 1000 - cxr) / Hr
        rz0, rz1 = (ry1 - r[3] * rh / 1000) / Hr, (ry1 - r[1] * rh / 1000) / Hr
        return [x0, x1, y0, y1, max(0.0, (z0 + rz0) / 2), (z1 + rz1) / 2, False]
    w = x1 - x0
    return [x0, x1, -w / 2, w / 2, max(0.0, z0), z1, True]


def _obj_box(mask_path: str) -> tuple:
    with Image.open(mask_path) as m:
        b = m.convert("L").point(lambda v: 255 if v > 127 else 0).getbbox()
        W, H = m.size
    if not b:
        raise RuntimeError("no object found in a view picture")
    return b, (W, H)


async def _run_assemble(j: dict, pid: str):
    try:
        return await _assemble(j, pid)
    except BaseException as e:
        jobs.park_failed(j, "cancelled" if isinstance(e, (jobs.JobCancelled, comfy.Cancelled)) else "failed")
        raise


async def _assemble(j: dict, pid: str):
    from . import blender
    p = j["params"]
    if not any(m.get("job") == j["id"] for m in load(pid).get("models", [])):   # a retried assembly is a new task: list it too
        update(pid, lambda x: x.setdefault("models", []).append({"job": j["id"], "source": "assembly", "label": "assembled (retry)", "time": time.time()}))
    d = load(pid)
    meshes = part_meshes(d)
    items = [i for i in d["parts"]["items"] if i["id"] in meshes]
    obj = d["parts"].get("object") or d["main"].get("object") or d.get("name") or "object"
    views = {v: current(d["views"][v]) for v in ("front", "right") if d["views"][v].get("approved") and current(d["views"][v])}
    # 1) the object's outline in each view (its bounding box is the unit everything is measured in)
    await jobs.emit(j, stage=0, progress=0.03, message="Cutting out the front and right views (BiRefNet)")
    await jobs.ensure_comfy(j)
    names = [comfy.stage_input(asset_path(v["asset_id"])) for v in views.values()]
    masks = dict(zip(views, await comfy.foreground_masks(names, f"asm_{int(time.time())}")))
    # 2) where is each part in each view
    await jobs.gpu_prepare("llm")
    found = {}
    for k, v in enumerate(views):
        jobs.check(j)
        await jobs.emit(j, stage=0, progress=0.08 + 0.12 * k, message=f"Demon is finding the parts in the {v} view")
        r = await _vision([asset_path(views[v]["asset_id"])], BOXES_Q.format(obj=obj, view=f"{v} ({HOW[v]})", names=", ".join(i["name"] for i in items)))
        found[v] = {str(x.get("name", "")).strip().lower(): x.get("bbox_2d") for x in (r.get("parts") or []) if isinstance(x, dict)}
    boxes, notes = {}, []
    with Image.open(asset_path(views["front"]["asset_id"])) as im:
        fw, fh = im.size
    (fx0, fy0, fx1, fy1), (mw, mh) = _obj_box(masks["front"])
    sx, sy = fw / mw, fh / mh                               # mask and picture can differ in size
    fx0, fx1, fy0, fy1 = fx0 * sx, fx1 * sx, fy0 * sy, fy1 * sy
    right = None                                            # (x0, y0, x1, y1, width, height) of the object in the right view
    if "right" in masks:
        with Image.open(asset_path(views["right"]["asset_id"])) as im:
            rw, rh = im.size
        (rx0, ry0, rx1, ry1), (mw2, mh2) = _obj_box(masks["right"])
        right = (rx0 * rw / mw2, ry0 * rh / mh2, rx1 * rw / mw2, ry1 * rh / mh2, rw, rh)
    def bb(view, name):
        b = found.get(view, {}).get(name.lower())
        return b if isinstance(b, list) and len(b) == 4 and all(isinstance(x, (int, float)) for x in b) else None
    main_is_front = current(d["main"]) and current(d["views"]["front"]) and current(d["main"])["asset_id"] == current(d["views"]["front"])["asset_id"]
    for it in items:
        f = bb("front", it["name"])
        if not f and main_is_front and it.get("bbox"):
            # the parts were cut from this very front view: its own detection box IS a front-view box. (Demon did not find the
            # "bald head" in a front view where hair covers it, 19 Nov 2026, and the head was left out of the assembly.)
            f = list(it["bbox"])
            notes.append(f"{it['name']}: not found by Demon in the front view; placed by the box it was cut out with (same picture)")
        if not f:
            notes.append(f"{it['name']}: not found in the front view, left out")
            continue
        r = bb("right", it["name"]) if right else None
        boxes[it["id"]] = part_box(f, (fw, fh), (fx0, fy0, fx1, fy1), r, right[4:] if r else None, right[:4] if r else None)
        if not r:
            notes.append(f"{it['name']}: not found in the right view, its depth comes from its own mesh, centred")
    # a left/right pair has the same depth: when one side was found in the right view and the other was not, the other copies it
    # (19 Nov 2026: the left eyeball's depth was guessed as its box centre and it sat inside the head, while the right one, measured,
    # sat on the face)
    by_name = {it["name"].lower(): it["id"] for it in items if it["id"] in boxes}
    for it in items:
        b = boxes.get(it["id"])
        if not b or not b[6]:
            continue
        n = it["name"].lower()
        twin = " ".join({"left": "right", "right": "left"}.get(w, w) for w in n.split()) if ("left" in n.split() or "right" in n.split()) else None
        tb = boxes.get(by_name.get(twin)) if twin else None
        if tb and not tb[6]:
            boxes[it["id"]] = [b[0], b[1], tb[2], tb[3], b[4], b[5], False]
            notes = [x for x in notes if not x.startswith(it["name"] + ": not found in the right view")]
            notes.append(f"{it['name']}: not found in the right view; depth taken from its twin '{twin}' (measured)")
    if len(boxes) < 2:
        raise RuntimeError("Demon found fewer than two of the parts in the front view: " + "; ".join(notes))
    # 3) which way the part meshes face: they were built from pictures drawn at the reference picture's angle
    cmp_yaw = None
    for m in model_results(d):
        if m.get("source") == "reference" and m.get("name") and (d.get("comparisons") or {}).get(m["name"], {}).get("yaw") is not None:
            cmp_yaw = d["comparisons"][m["name"]]["yaw"]
    base = cmp_yaw if cmp_yaw is not None else YAW_FROM_ANGLE.get(d.get("angle") or "three-quarter", 45.0)
    yaw_note = (f"part meshes turned {base:.0f} degrees: the facing found when the reference-picture model was compared" if cmp_yaw is not None else
                f"part meshes turned {base:.0f} degrees from the reference picture's camera angle setting (compare a reference-picture model first for a measured value)")
    height = None
    for m in model_results(d):
        if m.get("source") in ("reference", "views") and m.get("name"):
            try:
                rep = json.loads((C.MODELS3D / m["name"] / "report.json").read_text(encoding="utf-8"))
                height = ((rep.get("retopo") or {}).get("dimensions_m") or [None] * 3)[2] or height
            except Exception:
                pass
    spec = {"name": jobs.slug(d.get("name") or "model") + "_assembled", "height_m": height or 1.0, "atlas": p.get("atlas", 2048),
            "stretch": p.get("stretch", True),
            "parts": [{"name": it["name"], "label": "", "dir": str(C.MODELS3D / meshes[it["id"]]), "box": boxes[it["id"]][:6],
                       "depth_guessed": boxes[it["id"]][6], "moving": it.get("moving"),
                       "yaw": [base, base - 15, base + 15]} for it in items if it["id"] in boxes]}
    out = jobs.staging_root() / j["id"] / jobs.free_model_name(spec["name"])
    out.mkdir(parents=True, exist_ok=True)
    j["_build_dir"] = str(out)
    jobs.log_line(j, f"Assembling in the staging folder {out}")
    spec["name"] = out.name
    jobs.check(j)
    await jobs.emit(j, stage=1, progress=0.3, message=f"3D Engine: placing {len(spec['parts'])} parts, closing gaps, packing one texture atlas")
    rep = await blender.assemble(spec, str(out))
    await jobs.emit(j, stage=2, progress=0.9, message="3D Engine: re-importing the exported GLB to verify it")
    ver = await blender.verify(str(out / "model.glb"))
    probs = jobs.final_check(out, ver, None)   # the same strict check as every other build (finite, not collapsed, thumbnail, GLB)
    if ver["vertices"] <= 0:
        raise RuntimeError("Verification failed: the assembled GLB has no geometry")
    if probs:   # until 19 Nov 2026 a failed assembly was still registered and reported done
        jobs._mark_failed(out, probs)
        raise RuntimeError("The assembled model failed its final check (kept in " + str(jobs.failed_root() / j["id"] / out.name) + "): "
                           + "; ".join(probs))
    shutil.copyfile(asset_path(current(d["main"])["asset_id"]), out / ("reference" + Path(asset_path(current(d["main"])["asset_id"])).suffix))
    meta = {"name": out.name, "dir": str(out), "mode": "assembled", "verify": ver, "textures": rep.get("textures", []), "retopo": rep,
            "final_check": {"ok": not probs, "problems": probs, "time": time.time()},
            "topology": rep.get("topology"), "report": {"warnings": rep.get("warnings", [])}, "assembly": rep.get("assembly"),
            "assembly_notes": notes + [yaw_note] + ([] if height else ["height not known (no whole model built yet): 1 m used"]),
            "parts_from": {it["name"]: meshes[it["id"]] for it in items if it["id"] in boxes}, "studio_project": pid,
            "options": {"budget": "assembled", "tex": p.get("atlas", 2048), "parts": "assembled"}}
    out, meta = jobs.promote(j, out, meta)
    a = db.add_asset("model3d", out / "model.glb", "model/gltf-binary", {"name": out.name, "dir": str(out), "triangles": ver["triangles"]})
    jobs.log_line(j, f"Model registered: {out.name} (asset {a['id']})")
    update(pid, lambda x: log(x, f"assembled {out.name}: {len(spec['parts'])} parts, {ver['triangles']:,} triangles" + (f" ({'; '.join(notes)})" if notes else "")))
    await jobs.finish(j, "done", result={"project": pid, "model": {**meta, "asset_id": a["id"], "url": f"/api/assets/{a['id']}/file"},
                                         "media": [{"type": "model3d", "asset_id": a["id"], "url": f"/api/assets/{a['id']}/file", "name": out.name}]})
    try:   # measure it against the views straight away (a separate task in the queue)
        await start_compare(pid, out.name)
    except Exception as e:
        update(pid, lambda x: log(x, f"comparison not started: {e}"))


# ------------------------------------------------------------------ choices made on the page
def choose(pid: str, slot: str, key: str | None, version: int | None = None, approved: bool | None = None) -> dict:
    """Pick which version of a picture is current, and accept/approve it. slot: main | view | part."""
    def f(d):
        s = d["main"] if slot == "main" else d["views"][key] if slot == "view" else next(i for i in d["parts"]["items"] if i["id"] == key)
        if version is not None:
            if not 0 <= version < len(s["versions"]):
                raise ValueError("no such version")
            s["current"] = version
            if slot == "main":
                s["accepted"] = False
            else:
                s["approved"] = False
        if approved is not None:
            if s.get("current") is None:
                raise ValueError("nothing to approve yet")
            s["accepted" if slot == "main" else "approved"] = bool(approved)
            log(d, f"{'accepted' if approved else 'un-approved'} {slot}{' ' + key if key else ''}")
    if slot == "view" and key not in VIEWS6:
        raise KeyError("unknown view")
    return update(pid, f)


def remove_part(pid: str, part: str) -> dict:
    def f(d):
        d["parts"]["items"] = [i for i in d["parts"]["items"] if i["id"] != part]
        log(d, f"removed part {part} from the list")
    return update(pid, f)


def rename_part(pid: str, part: str, name: str) -> dict:
    """Change what a part is called (its pictures are kept; the next redraw uses the new name)."""
    name = name.strip()[:40]
    if not name:
        raise ValueError("give the part a name")

    def f(d):
        it = next(i for i in d["parts"]["items"] if i["id"] == part)
        if it["name"] != name:
            log(d, f"renamed part {it['name']} to {name}")
            it["name"] = name
    return update(pid, f)


def add_part(pid: str, name: str) -> dict:
    name = name.strip()[:40]
    if not name:
        raise ValueError("give the part a name")

    def f(d):
        ids = {i["id"] for i in d["parts"]["items"]}
        pid_ = _slug(name)
        n = 2
        while pid_ in ids:
            pid_ = f"{_slug(name)}_{n}"
            n += 1
        d["parts"]["items"].append({"id": pid_, "name": name, "bbox": None, "moving": False, "crop": None, "versions": [], "current": None,
                                    "approved": False, "status": "waiting", "error": None, "added_by_user": True})
        log(d, f"added part {name}")
    return update(pid, f)


# ------------------------------------------------------------------ 4) 3D (the existing pipeline)
async def start_model(pid: str, source: str, opts: dict) -> dict:
    """source: 'views' (Pixal3D multi-view from the approved front/left/back/right), 'reference' (TRELLIS.2 from the accepted picture)
    or 'part:<id>' (one approved part picture on its own). Starts a normal 3D job and records it in the project."""
    d = load(pid)
    main = current(d["main"])
    if not main or not d["main"].get("accepted"):
        raise ValueError("Accept a reference picture first")
    base = dict(faces=opts.get("faces"), budget=opts.get("budget") or quality_modes.get("budget"), tex=int(opts.get("tex") or quality_modes.get("tex")), parts=opts.get("parts", "auto"), retopo=True,
                deliver=opts.get("deliver") or {})
    name = jobs.slug(d.get("name") or "model")
    if source == "views":
        approved = {v: current(d["views"][v])["asset_id"] for v in ORBIT if d["views"][v].get("approved") and current(d["views"][v])}
        if len(approved) < 4:
            raise ValueError("Approve the front, left, back and right views first (multi-view 3D needs all four)")
        if comfy.missing("3d_mv"):
            raise ValueError("Multi-view 3D needs the Pixal3D multi-view model, which is not installed")
        params = {**base, "asset_id": approved["front"], "views": "multi", "view_assets": approved, "name": name, "prompt": d.get("prompt") or name}
        label = "from the 4 approved views"
    elif source == "reference":
        params = {**base, "asset_id": main["asset_id"], "views": "single", "name": name, "prompt": d.get("prompt") or name}
        label = "from the reference picture"
    elif source.startswith("part:"):
        it = next((i for i in d["parts"]["items"] if i["id"] == source[5:]), None)
        if not it or not current(it):
            raise ValueError("that part has no picture yet")
        if not it.get("approved"):
            raise ValueError("Approve the part picture first")
        obj = d["parts"].get("object") or "object"
        params = {**base, "asset_id": current(it)["asset_id"], "views": "single", "name": f"{name}_{it['id']}", "parts": "off",
                  "prompt": f"the {it['name']} of a {obj}"}
        label = f"part: {it['name']}"
    else:
        raise ValueError("unknown source")
    params["studio_project"] = pid
    j = jobs.new_job("model3d", params)

    def f(x):
        x["models"].append({"job": j["id"], "source": source, "label": label, "time": time.time()})
        log(x, f"3D model queued ({label}): task {j['id']}")
    update(pid, f)
    await jobs.enqueue(j)
    return j


def model_results(d: dict) -> list[dict]:
    """The finished 3D models of a project (name + numbers), read from the job results."""
    out = []
    for m in d.get("models", []):
        j = jobs._jobs.get(m["job"]) or db.get_job(m["job"])
        mod = ((j or {}).get("result") or {}).get("model") or {}
        row = {**m, "status": (j or {}).get("status"), "name": mod.get("name"), "triangles": (mod.get("verify") or {}).get("triangles"),
               "similarity": mod.get("similarity"), "error": (j or {}).get("error"), "phase": (j or {}).get("phase")}
        if row["status"] == "done" and row["name"] and not (C.MODELS3D / row["name"] / "model.glb").is_file():
            # 19 Nov 2026: the desk fan's models were deleted from the library and this page still said "done" / "mesh ready"
            raw = jobs.find_raw(j) if (j or {}).get("kind") == "model3d" else None
            row["status"], row["deleted"], row["recoverable"] = "deleted", True, bool(raw)
            row["error"] = (f"The files of {row['name']} were deleted from the 3D library. "
                            + ("Recover rebuilds it from the mesh Davency generated (nothing is generated again)." if raw else
                               "Its generated mesh is gone too, so it has to be built again." if (j or {}).get("kind") == "model3d" else
                               "Assemble the parts again to remake it."))
        out.append(row)
    # a name rebuilt later (after a delete the next build reuses it): only the newest entry is that model, earlier ones are history
    newest = {r["name"]: i for i, r in enumerate(out) if r["status"] == "done" and r.get("name")}
    for i, r in enumerate(out):
        if r["status"] == "done" and r.get("name") and newest[r["name"]] != i:
            r["status"], r["replaced"] = "replaced", True
            r["error"] = f"{r['name']} was built again later (task {(out[newest[r['name']]].get('job') or '')}); this entry is the earlier build"
    return out


def _build_finished(j: dict):
    """History line when a 3D build of a project ends (until 19 Nov 2026 only its start was written, so the history said 'started')."""
    p = j.get("params") or {}
    pid = p.get("studio_project")
    if j.get("kind") != "model3d" or not pid:
        return
    mod = (j.get("result") or {}).get("model") if isinstance((j.get("result") or {}).get("model"), dict) else {}
    if j["status"] == "done":
        text = f"3D model finished: {mod.get('name')}, {((mod.get('verify') or {}).get('triangles') or 0):,} triangles (task {j['id']})"
    elif j["status"] == "cancelled":
        text = f"3D model cancelled: {p.get('name')} (task {j['id']})"
    else:
        text = f"3D model failed: {p.get('name')}: {(j.get('error') or '')[:240]} (task {j['id']})"
    try:
        update(pid, lambda x: log(x, text))
    except KeyError:
        pass


def _recovering(old: dict, new: dict):
    pid = (old.get("params") or {}).get("studio_project")
    if not pid:
        return

    def f(x):
        for m in x.get("models", []):
            if m.get("job") == old["id"]:
                m["job"], m["recovered_from"] = new["id"], old["id"]
        log(x, f"recovery queued: {(new.get('params') or {}).get('name')} is rebuilt from its generated mesh (task {new['id']}, was {old['id']})")
    try:
        update(pid, f)
    except KeyError:
        pass


jobs.ON_FINISH.append(_build_finished)
jobs.ON_RECOVER.append(_recovering)
jobs.EXTRA_RUNNERS["refstudio"] = run
