"""Sequential generation queue, GPU hand-off between Demon and Davency, and the image / 3D pipelines."""
import asyncio, base64, io, json, random, re, shutil, time, traceback
from datetime import date
from pathlib import Path
import httpx
from PIL import Image
from . import quality_modes
from . import config as C, db, services, comfy, blender, store, routing, views3d

_jobs: dict[str, dict] = {}
_subs: dict[str, list[asyncio.Queue]] = {}
_queue: asyncio.Queue | None = None
_gpu_family = {"v": None}
_last_vram = {"t": 0, "v": None}
_enqueued: set = set()     # ids queued or running: one job is never put in the queue twice
_current = {"job": None}   # the job the worker runs now: Davency prompts and 3D Engine processes are recorded on it


class DuplicateJob(Exception):
    """The same reconstruction request is already queued or running, so no second copy is started (.job is the existing task)."""

    def __init__(self, job: dict):
        self.job = job
        super().__init__(f"This exact request is already {job['status']} as task {job['id']} ({job.get('message') or job['status']}); "
                         "no second copy was started.")


# One set of states for every 3D task, shown on every page. Derived from the job's real stage and its last message; never estimated.
PHASES = ("Queued", "Initialising", "Loading references", "Preparing reconstruction", "Generating geometry", "Extracting mesh",
          "Generating textures", "Assembling model", "Optimising mesh", "Exporting", "Validating", "Completed", "Failed", "Cancelled")
THREE_D_KINDS = {"model3d", "prompt3d", "retopo3d", "edit3d", "components3d"}
THREE_D_OPS = {"assemble", "compare"}
_STAGE_PHASE = (   # (words in the stage name, phase); first match wins
    (("image analysis", "prompt design", "reference image", "find the parts"), "Loading references"),
    (("3d generation",), "Generating geometry"),
    (("mesh processing",), "Extracting mesh"),
    (("game-ready quads", "texture bake"), "Optimising mesh"),
    (("place parts", "atlas"), "Assembling model"),
    (("apply edits",), "Exporting"),
    (("unity", "open in blender"), "Exporting"),
    (("verif", "outline", "overlap", "cut out the views", "compare six"), "Validating"),
)
_MSG_PHASE = (     # a message that says more than its stage does
    (("preparing gpu", "submitting", "queued in comfyui", "moge:", "cutting out the four views"), "Preparing reconstruction"),
    (("drawing the ",), "Preparing reconstruction"),
    (("carving the mesh", "geometry check"), "Extracting mesh"),
    (("naming the parts",), "Optimising mesh"),
    (("re-importing", "final check", "comparing the model", "match with the reference"), "Validating"),
    (("unity", "package", "opening the model in blender", "installing into", "scaling to real size"), "Exporting"),
)


def phase(j: dict) -> str:
    st = j.get("status")
    if st == "queued":
        return "Queued"
    if st == "done":
        return "Completed"
    if st == "cancelled":
        return "Cancelled"
    if st in ("error", "interrupted"):
        return "Failed"
    p = j.get("params") or {}
    stages = j.get("stages") or []
    i = j.get("stage") or 0
    stage = (stages[i] if 0 <= i < len(stages) else "").lower()
    msg = (j.get("message") or "").lower()
    if msg in ("", "starting", "queued") or msg.startswith("waiting in god's eye queue") or msg.startswith("queue paused"):
        return "Initialising"
    if not (j.get("kind") in THREE_D_KINDS or p.get("op") in THREE_D_OPS):
        return "Running"
    for words, ph in _MSG_PHASE:
        if any(w in msg for w in words):
            return ph
    for words, ph in _STAGE_PHASE:
        if any(w in stage for w in words):
            return ph
    return "Initialising" if i == 0 and not j.get("progress") else "Running"


DEDUPE_VOLATILE = {"message_id", "conversation_id", "retry_of", "recover_of", "_resume", "_analysis", "_ref_item", "_stages"}


def request_key(kind: str, params: dict) -> str | None:
    """Same kind + same request = a duplicate of a reconstruction step (chat requests are each their own message, so never)."""
    if params.get("message_id"):
        return None
    if not (kind in THREE_D_KINDS or (kind in ("refstudio", "allsides") and params.get("op") in THREE_D_OPS)):
        return None
    return kind + ":" + json.dumps({k: v for k, v in params.items() if k not in DEDUPE_VOLATILE}, sort_keys=True, default=str)


_sha_cache: dict = {}


def file_sha(path) -> str | None:
    import hashlib
    try:
        f = Path(path)
        key = (str(f), f.stat().st_mtime, f.stat().st_size)
    except OSError:
        return None
    if key not in _sha_cache:
        h = hashlib.sha256()
        with open(f, "rb") as fh:
            for b in iter(lambda: fh.read(1 << 20), b""):
                h.update(b)
        _sha_cache[key] = h.hexdigest()
    return _sha_cache[key]


def describe_request(kind: str, p: dict) -> str:
    """The 'Job created' log line: what was asked and exactly which pictures go in (file + sha256)."""
    bits = [kind + (f"/{p['op']}" if p.get("op") else "")]
    for k in ("name", "model", "part", "project", "studio_project", "allsides_project", "views", "budget", "faces", "tex", "atlas"):
        if p.get(k) not in (None, ""):
            bits.append(f"{k}={p[k]}")
    if kind in THREE_D_KINDS or p.get("op") in THREE_D_OPS:
        bits.append(f"quality mode={quality_modes.current()}")

    def pic(aid):
        a = db.get_asset(aid) if aid else None
        if not a:
            return f"{aid} (no such picture)"
        f = Path(a["path"])
        return f"{f.name} sha256 {(file_sha(f) or '')[:16]}" if f.is_file() else f"{f.name} (file missing)"
    if p.get("asset_id"):
        bits.append("reference picture: " + pic(p["asset_id"]))
    va = p.get("view_assets") or {}
    for v, a in va.items():
        bits.append(f"{v} view -> 3D generation: {pic(a)}")
    for v, a in (p.get("carve_views") or {}).items():
        if v not in va:
            bits.append(f"{v} view -> carving and checking only: {pic(a)}")
    for k in ("retry_of", "recover_of"):
        if p.get(k):
            bits.append(f"{k.replace('_', ' ')} {p[k]}")
    if (p.get("_resume") or {}).get("raw"):
        bits.append("continues from the generated mesh " + str(p["_resume"]["raw"]))
    return "; ".join(bits)


def machine_snapshot(j: dict | None = None) -> str:
    """Process information written into a failed job's log."""
    import os
    from . import sysmon
    bits = [f"backend pid {os.getpid()}"]
    try:
        g = services.gpu_info() or {}
        if g.get("available"):
            bits.append(f"GPU {g.get('util')}% VRAM {g.get('used_mb')}/{g.get('total_mb')} MB {g.get('temp')} C")
    except Exception as e:  # noqa
        bits.append(f"GPU unreadable ({type(e).__name__})")
    try:
        r = sysmon.ram()
        bits.append(f"RAM {r.get('used_gb')}/{r.get('total_gb')} GB")
        bits.append(f"CPU {sysmon.cpu_percent()}%")
    except Exception:  # noqa
        pass
    bits.append(f"3D Engine processes of this backend: {sorted(blender.RUNNING) or 'none'}")
    if j is not None:
        bits.append(f"Davency prompts of this job: {', '.join((j.get('comfy_prompts') or [])[-4:]) or 'none'}")
    return ", ".join(bits)
DEFAULT_SMOOTH = 2  # surface smoothing level applied in Blender: 0 off, 1 light, 2 medium, 3 strong
STAGES_VID = ["Prepare GPU", "Generate video (Davency)", "Save video"]
STAGES_3D = ["Image analysis (Demon)", "3D generation (Davency)", "Mesh processing (3D Engine)", "Game-ready quads + texture bake (3D Engine)", "Verification & export"]
STAGES_RT = ["Game-ready quads + texture bake (3D Engine)", "Verification & export"]
STAGES_ED = ["Apply edits and export (3D Engine)", "Verification"]
STAGES_IMG = ["Prepare GPU", "Generate (Davency)", "Save outputs"]
STAGE_UNITY = "Unity package + import check (Unity)"
STAGE_BLENDER = "Open in Blender (checked through MCP)"


def slug(s: str, default="model") -> str:
    s = re.sub(r"[^a-z0-9]+", "_", (s or "").lower()).strip("_")[:40]
    return s or default


def mime_of(p: str) -> str:
    return {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".glb": "model/gltf-binary",
            ".mp4": "video/mp4", ".webm": "video/webm"}.get(Path(p).suffix.lower(), "application/octet-stream")


# ------------------------------------------------------------------ job plumbing
class JobCancelled(Exception):
    pass


def check(j: dict):
    """Stop at a safe point when the user cancelled this job."""
    if j.get("cancel"):
        raise JobCancelled()


def new_job(kind: str, params: dict) -> dict:
    store.check_space()  # raises StorageFull when over the storage limit / disk almost full
    stages = list(params.get("_stages") or {"model3d": STAGES_3D, "prompt3d": STAGES_P3D, "video": STAGES_VID, "retopo3d": STAGES_RT, "edit3d": STAGES_ED}.get(kind, STAGES_IMG))
    dl = params.get("deliver") or {}
    if kind in ("model3d", "prompt3d") and dl.get("unity"):
        stages.append(STAGE_UNITY)
    if kind in ("model3d", "prompt3d") and dl.get("blender"):
        stages.append(STAGE_BLENDER)
    key = request_key(kind, params)
    if key:
        dup = next((x for x in _jobs.values() if x["status"] in ("queued", "running") and x.get("_key") == key), None)
        if dup:
            log_line(dup, "Duplicate request refused: the same build was asked for again while this one is " + dup["status"])
            raise DuplicateJob(dup)
    j = {"id": db.uid(), "kind": kind, "status": "queued", "stage": 0, "stages": stages,
         "progress": 0.0, "message": "Queued", "params": params, "result": None, "error": None, "created": time.time(),
         "finished": None, "events": [], "cancel": False, "_key": key, "phase": "Queued"}
    _jobs[j["id"]] = j
    db.save_job(j)
    try:
        log_line(j, "Job created: " + describe_request(kind, params))
    except Exception as e:  # noqa: a log line never stops a job
        log_line(j, f"Job created ({kind}); inputs not readable: {type(e).__name__}: {e}")
    return j


RETRY_DROP = {"prompt3d": ("asset_id", "design")}
PAUSED = {"v": False}      # Pause: the running task finishes, queued ones wait until Resume
EXTRA_RUNNERS: dict = {}   # other modules register job kinds here (kind -> async runner(j)), e.g. the 3D Reference Studio
ON_DONE: list = []         # other modules' follow-ups for a finished job: fn(job) -> coroutine | None (e.g. All Sides compares a new model)
ON_FINISH: list = []       # fn(job) for every end (done, failed, cancelled): e.g. the studio history line


def retry(jid: str) -> dict:
    """Run a failed or cancelled job again with the same request (a new job; the old one stays in the history)."""
    old = _jobs.get(jid) or db.get_job(jid)
    if not old:
        raise KeyError("job not found")
    if old["status"] not in ("error", "cancelled", "interrupted"):
        raise ValueError(f"only failed or cancelled tasks can be retried (this one is {old['status']})")
    params = {k: v for k, v in (old.get("params") or {}).items() if (not k.startswith("_") or k in ("_stages", "_resume")) and k not in RETRY_DROP.get(old["kind"], ())}
    params["retry_of"] = jid
    ck = params.get("_resume") or {}
    if ck and not (ck.get("raw") and Path(ck["raw"]).is_file()) and old["kind"] == "model3d":
        found = find_raw(old)
        if found:
            ck = params["_resume"] = {**ck, "raw": found["path"], "found_by": found["how"]}
    if ck.get("raw") and Path(ck["raw"]).is_file() and ck.get("analysis") is not None:
        params["_analysis"] = ck["analysis"]     # the picture analysis is part of the checkpoint too
    else:
        params.pop("_resume", None)
    return new_job(old["kind"], params)


ON_RECOVER: list = []   # fn(old_job, new_job): a studio points its model entry at the recovery job


def find_raw(job: dict) -> dict | None:
    """Where the mesh Davency generated for a 3D build still is: the job's checkpoint copy, the Davency output the job recorded,
    Davency's output for the job's tag, or (jobs from before checkpoints existed) the Davency output whose name carries the time
    the job logged 'Submitting ... workflow' (the tag is taken a few seconds before the submit)."""
    import datetime as _dt
    p = job.get("params") or {}
    ck = p.get("_resume") or {}
    for key, how in (("raw", "the job's checkpoint copy"), ("comfy_raw", "the Davency output the job recorded")):
        if ck.get(key) and Path(ck[key]).is_file():
            return {"path": str(ck[key]), "how": how}
    root = C.COMFY_OUT / "3d" / "godseye"
    if ck.get("tag"):
        hits = sorted(root.glob(f"{ck['tag']}_*.glb"))
        if hits:
            return {"path": str(hits[-1]), "how": f"Davency's output for the job's tag {ck['tag']}"}
    sub = next((l["time"] for l in read_log(job["id"]) if "Submitting" in l["message"] and "workflow" in l["message"]), None)
    if not sub or not root.is_dir():
        return None
    created = _dt.datetime.fromtimestamp(job["created"])
    try:
        st = _dt.datetime.combine(created.date(), _dt.time.fromisoformat(sub)).timestamp()
    except ValueError:
        return None
    if st < job["created"] - 60:   # the submit happened after midnight
        st += 86400
    cands = []
    for f in root.glob("m3d_*_00001.glb"):
        m = re.match(r"m3d_(\d+)_", f.name)
        if m and -15 <= int(m.group(1)) - st <= 2:
            cands.append((abs(int(m.group(1)) - st), f))
    if not cands:
        return None
    cands.sort()
    if len(cands) > 1 and cands[1][0] - cands[0][0] < 2:
        return None   # two outputs fit equally well: refuse rather than guess
    dt_s, f = cands[0]
    return {"path": str(f), "how": f"Davency's output {f.name}, matched to the job's logged submit time {sub} ({dt_s:.0f} s apart)"}


def recover(jid: str) -> dict:
    """Rebuild a finished 3D model whose files were deleted (or a failed build) from the mesh Davency already generated: the
    same request and name, no new generation. Returns the new job (not yet queued)."""
    old = _jobs.get(jid) or db.get_job(jid)
    if not old:
        raise KeyError("job not found")
    if old["kind"] != "model3d":
        raise ValueError("only 3D model builds can be recovered from their generated mesh")
    if old["status"] in ("queued", "running"):
        raise ValueError(f"this build is still {old['status']}")
    p = old.get("params") or {}
    mod = (old.get("result") or {}).get("model") if isinstance((old.get("result") or {}).get("model"), dict) else {}
    name = mod.get("name") or p.get("name")
    if old["status"] == "done" and name and (C.MODELS3D / name / "model.glb").is_file():
        raise ValueError(f"{name} is still in the library: use Rebuild to change it")
    raw = find_raw(old)
    if not raw:
        raise ValueError("the mesh Davency generated for this build is no longer on disk: it has to be generated again")
    ck = dict(p.get("_resume") or {})
    if p.get("views") == "multi":
        vdir = Path(ck["model_dir"]) / "views" if ck.get("model_dir") else None
        if not (ck.get("views_info") and vdir and vdir.is_dir()):
            raise ValueError("a multi-view build needs its framed view pictures to be rebuilt faithfully, and they are gone with the "
                             "model folder: build it again from the approved views")
    ck.update(raw=raw["path"], found_by=raw["how"], multi=p.get("views") == "multi")
    ck.setdefault("tag", f"m3d_recover_{int(time.time())}")
    ck.setdefault("analysis", mod.get("analysis"))
    params = {k: v for k, v in p.items() if not k.startswith("_") or k == "_stages"}
    params.update(retry_of=jid, recover_of=jid, name=name or p.get("name"), _resume=ck)
    if ck.get("analysis") is not None:
        params["_analysis"] = ck["analysis"]
    j = new_job("model3d", params)
    log_line(j, f"Recovery of {jid}: rebuilding from {raw['path']} ({raw['how']}); nothing is generated again")
    for hook in ON_RECOVER:
        try:
            hook(old, j)
        except Exception as e:  # noqa
            log_line(j, f"studio update failed: {type(e).__name__}: {e}")
    return j


def public(j: dict) -> dict:
    return {k: v for k, v in j.items() if k not in ("events", "cancel") and not k.startswith("_")}


def log_block(j: dict, title: str, text: str):
    """A multi-line text (a traceback) as one log line per line."""
    log_line(j, title)
    for ln in (text or "").rstrip().splitlines()[-60:]:
        log_line(j, "    | " + ln)


LOG_DIR = C.DATA_ROOT / "logs" / "jobs"


def log_line(j: dict, text: str):
    """Execution log of a task, one line per step, kept on disk (<data>/logs/jobs/<id>.log) so it survives restarts."""
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        st = j["stages"][j["stage"]] if 0 <= j.get("stage", 0) < len(j.get("stages") or []) else ""
        text = str(text).replace("\r", "").replace("\n", " | ")   # one line per entry (an error with a line break split it)
        with open(LOG_DIR / f"{j['id']}.log", "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%H:%M:%S')}\t{st}\t{text}\n")
    except OSError:
        pass


def read_log(jid: str) -> list[dict]:
    try:
        lines = (LOG_DIR / f"{jid}.log").read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for l in lines[-400:]:
        t, _, rest = l.partition("\t")
        st, _, msg = rest.partition("\t")
        out.append({"time": t, "stage": st, "message": msg})
    return out


async def emit(j: dict, **kw):
    j["last_event"] = time.time()   # heartbeat: the Machine panel shows how long ago a running job last reported progress
    before = j.get("message")
    for k in ("status", "stage", "progress", "message", "result", "error"):
        if k in kw and kw[k] is not None:
            j[k] = kw[k]
    if j.get("message") and j.get("message") != before:
        log_line(j, j["message"])
    j["phase"] = phase(j)
    now = time.time()
    if (j.get("stage"), j["phase"], j.get("status")) != j.get("_saved") or now - j.get("_saved_t", 0) > 20:
        j["_saved"], j["_saved_t"] = (j.get("stage"), j["phase"], j.get("status")), now
        try:
            db.save_job(j)
        except Exception:  # noqa: persisting the state never stops the job
            pass
    if now - _last_vram["t"] > 2:
        _last_vram["v"] = await asyncio.to_thread(services.gpu_info)
        _last_vram["t"] = now
    ev = {"type": "job", "job": public(j), "gpu": _last_vram["v"], "time": now}
    j["events"] = (j["events"] + [ev])[-50:]
    for q in _subs.get(j["id"], []):
        q.put_nowait(ev)


async def subscribe(job_id: str):
    j = _jobs.get(job_id)
    if not j:
        return
    q: asyncio.Queue = asyncio.Queue()
    _subs.setdefault(job_id, []).append(q)
    try:
        yield {"type": "job", "job": public(j), "gpu": _last_vram["v"], "time": time.time()}
        while j["status"] in ("queued", "running"):
            try:
                ev = await asyncio.wait_for(q.get(), timeout=15)
                yield ev
            except asyncio.TimeoutError:
                yield {"type": "ping"}
        while not q.empty():
            yield q.get_nowait()
    finally:
        _subs[job_id].remove(q)


def interrupt_stale():
    """Jobs live in memory, so ones left queued/running by a previous run can never finish: mark them so chats stop waiting."""
    for d in db.list_jobs(1000):
        if d["status"] not in ("queued", "running"):
            continue
        ck = (d.get("params") or {}).get("_resume") or {}
        stages, i = d.get("stages") or [], d.get("stage") or 0
        if d["status"] == "running" or d.get("started"):
            where = f" It stopped during stage {i + 1}/{len(stages)} '{stages[i]}'" if 0 <= i < len(stages) else " It stopped while running"
            if d.get("last_event"):
                where += f" (last report at {time.strftime('%H:%M:%S', time.localtime(d['last_event']))}: {d.get('message') or ''})"
            where += "."
        else:
            where = " It was still waiting in the queue."
        msg = "Interrupted: God's Eye restarted before this job finished." + where
        d["status"], d["finished"], d["phase"] = "error", time.time(), "Failed"
        d["error"] = msg + (" Retry continues from its checkpoint (the generated mesh is reused)." if ck.get("raw") and Path(ck["raw"]).is_file()
                            else " Run it again.")
        db.save_job(d)
        log_line(d, "Job failed: " + d["error"])
        mid = (d.get("params") or {}).get("message_id")
        m = db.get_message(mid) if mid else None
        if m:
            meta = m["meta"]
            meta["job"] = {"id": d["id"], "kind": d["kind"], "status": "error", "error": d["error"]}
            db.update_message(m["id"], meta=meta)


def start_worker():
    global _queue
    _queue = asyncio.Queue()
    asyncio.get_event_loop().create_task(_worker())


async def enqueue(j: dict):
    if j["id"] in _enqueued or j.get("status") != "queued":
        return   # already in the queue (or no longer waiting): never run one request twice
    _enqueued.add(j["id"])
    await _queue.put(j["id"])
    pos = _queue.qsize()
    if pos > 1:
        await emit(j, message=f"Waiting in God's Eye queue (position {pos})")


async def _worker():
    while True:
        jid = await _queue.get()
        j = _jobs[jid]
        if j["status"] != "queued":   # cancelled (or finished) while it waited
            _enqueued.discard(jid)
            continue
        if PAUSED["v"] and not j["cancel"]:
            await emit(j, message="Queue paused - waiting for Resume")
            while PAUSED["v"] and not j["cancel"]:
                await asyncio.sleep(1)
        if j["cancel"]:
            await finish(j, "cancelled", error="Cancelled before it started")
            _enqueued.discard(jid)
            continue
        try:
            _current["job"] = j
            j["started"] = time.time()
            await emit(j, status="running", message="Starting")
            runner = EXTRA_RUNNERS.get(j["kind"]) or {"image": run_image, "model3d": run_model3d, "prompt3d": run_prompt3d, "video": run_video, "retopo3d": run_retopo3d, "edit3d": run_edit3d}[j["kind"]]
            await runner(j)
        except (JobCancelled, comfy.Cancelled):
            await finish(j, "cancelled", error="Cancelled")
        except Exception as e:  # noqa
            traceback.print_exc()
            log_block(j, f"Exception: {type(e).__name__}", traceback.format_exc())
            try:
                log_line(j, "Machine at failure: " + await asyncio.to_thread(machine_snapshot, j))
            except Exception:  # noqa
                pass
            await finish(j, "error", error=str(e) or type(e).__name__)
        finally:
            _current["job"] = None
            _enqueued.discard(jid)


def _on_comfy_submit(pid):
    j = _current["job"]
    if j is not None and pid:
        j["comfy_prompts"] = (j.get("comfy_prompts") or []) + [pid]
        log_line(j, f"Davency prompt {pid} submitted")
        db.save_job(j)


def _on_blender_start(pid, mode):
    j = _current["job"]
    if j is not None:
        log_line(j, f"3D Engine process {pid} started ({mode})")


comfy.ON_SUBMIT.append(_on_comfy_submit)
blender.ON_START.append(_on_blender_start)
_owner_cache = {"t": 0.0, "map": {}}


def _prompt_owners() -> dict:
    """Davency prompt id -> the God's Eye job that submitted it (recent jobs; cached 30 s)."""
    if time.time() - _owner_cache["t"] > 30:
        m = {}
        for d in db.list_jobs(300):
            for pid in d.get("comfy_prompts") or []:
                m[pid] = {"id": d["id"], "status": d["status"], "kind": d["kind"]}
        _owner_cache.update(t=time.time(), map=m)
    m = dict(_owner_cache["map"])
    for j in _jobs.values():
        for pid in j.get("comfy_prompts") or []:
            m[pid] = {"id": j["id"], "status": j["status"], "kind": j["kind"]}
    return m


async def orphans(stop: bool = False, fresh: bool = False) -> dict:
    """GPU work no running God's Eye job owns: Davency prompts God's Eye submitted for a job that has ended (a restart, a crash) and
    God's Eye's own headless 3D Engine processes this backend is not waiting for. Prompts from ComfyUI's own window and the user's
    own Blender are listed as foreign and never touched. stop=True stops the orphans (used at startup, when no job can own them)."""
    from . import sysmon
    running = {j["id"] for j in _jobs.values() if j["status"] == "running"}
    owners = _prompt_owners()
    out = {"davency_prompts": [], "foreign_prompts": [], "blender_workers": [], "errors": [], "checked": time.time()}
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            q = (await c.get(f"{C.COMFY_URL}/queue")).json()
            for state in ("queue_running", "queue_pending"):
                for e in q.get(state) or []:
                    pid = e[1] if len(e) > 1 else None
                    own = owners.get(pid)
                    if not own:
                        out["foreign_prompts"].append({"prompt_id": pid, "state": state.split("_")[1]})
                        continue
                    if own["id"] in running:
                        continue
                    item = {"prompt_id": pid, "state": state.split("_")[1], "job": own["id"], "job_status": own["status"]}
                    if stop:
                        if state == "queue_running":
                            await c.post(f"{C.COMFY_URL}/interrupt", json={"prompt_id": pid})
                        await c.post(f"{C.COMFY_URL}/queue", json={"delete": [pid]})
                        item["stopped"] = True
                        log_line({"id": own["id"], "stages": [], "stage": 0}, f"Davency prompt {pid} stopped: its job had ended ({own['status']}) "
                                                                              "and nothing else owned it")
                    out["davency_prompts"].append(item)
    except Exception as e:  # noqa
        out["errors"].append(f"Davency queue not readable: {type(e).__name__}: {e}"[:200])
    bp = await asyncio.to_thread(sysmon.blender_processes, 10.0, fresh or stop)
    for r in bp.get("processes") or []:
        if not r.get("godseye_worker") or r.get("pid") in blender.RUNNING or r.get("pid") in blender.ENDED:
            continue   # owned now, or ended after the process list was read (20 Nov 2026: a finished verify showed as orphaned)
        item = {"pid": r["pid"], "mode": r.get("mode")}
        if stop:
            try:
                import os, signal
                os.kill(int(r["pid"]), signal.SIGTERM)
                item["stopped"] = True
            except OSError as e:
                item["stop_error"] = str(e)
        out["blender_workers"].append(item)
    if bp.get("error"):
        out["errors"].append("Blender process list: " + bp["error"])
    return out


def model_summary(mod: dict) -> str:
    """One line on what a 3D job built, plus what the hand-off steps really did."""
    from . import studio
    rt = mod.get("retopo") or {}
    parts = rt.get("parts") or []
    line = (f"Built **{mod['name']}**: {(mod.get('verify') or {}).get('triangles', 0):,} triangles"
            + (f", {len(parts)} part{'s' if len(parts) != 1 else ''} ({', '.join(p.get('display') or p['name'] for p in parts[:8])})" if parts else "")
            + (f", {rt['dimensions_m'][2]:.2f} m tall" if rt.get("dimensions_m") else "") + "; textured GLB verified in 3D Engine.")
    return line + studio.handoff_text(mod.get("delivered"))


async def finish(j: dict, status: str, result=None, error=None):
    if status == "done":
        mod = (result or {}).get("model") if isinstance((result or {}).get("model"), dict) else None
        reg = mod and mod.get("name") and (C.MODELS3D / mod["name"] / "model.glb").is_file()
        log_line(j, "Job completed" + (f": model {mod['name']} is in the 3D library" if reg else ""))
    elif status == "cancelled":
        log_line(j, "Job cancelled" + (f": {error}" if error and error != "Cancelled" else ""))
    else:
        log_line(j, f"Job failed: {error}")
    j["finished"] = time.time()
    j["status"], j["result"], j["error"] = status, result, error
    if status == "done":
        j["progress"], j["message"] = 1.0, "Done"
    j["phase"] = phase(j)
    db.save_job(j)
    for hook in ON_FINISH:
        try:
            hook(j)
        except Exception as e:   # noqa
            log_line(j, f"finish note failed: {type(e).__name__}: {e}")
    if status == "done":
        for hook in ON_DONE:
            try:
                co = hook(j)
                if co is not None:
                    asyncio.get_running_loop().create_task(co)
            except Exception as e:   # a follow-up never changes the finished job
                log_line(j, f"follow-up failed: {type(e).__name__}: {e}")
    # persist onto the originating chat message so history survives reloads
    p = j["params"]
    if p.get("message_id"):
        m = db.get_message(p["message_id"])
        if m:
            meta = m["meta"]
            meta["job"] = {"id": j["id"], "kind": j["kind"], "status": status, "error": error}
            if result:
                meta.setdefault("media", [])
                meta["media"] = [x for x in meta["media"] if x.get("job_id") != j["id"]]
                for it in result.get("media", []):
                    meta["media"].append({**it, "job_id": j["id"]})
                if result.get("missing"):
                    meta["missing"] = result["missing"]
                if result.get("pictures_sent") is not None:   # what really reached the picture model (prompt compiler check)
                    meta.setdefault("context", {}).update(pictures_sent=result["pictures_sent"], engine=result.get("engine"), job_id=j["id"])
            content = None
            if status == "done":
                if meta.pop("offer", None) and (result or {}).get("model", {}).get("name"):   # started from the chat's offer card: say what was built
                    content = (m.get("content") or "").rstrip() + "\n\n" + model_summary(result["model"])
            db.update_message(m["id"], meta=meta, **({"content": content} if content else {}))
    await emit(j)


# ------------------------------------------------------------------ GPU hand-off
async def gpu_prepare(family: str):
    """Make room before a heavy model loads. Unloads (never kills) the other side's models."""
    prev = _gpu_family["v"]
    heavy = ("t2i", "edit", "3d", "video", "h3_image", "h3_video", "paint")   # h3_image: H3 text-to-image and edit share one loaded model;
    # paint: Hunyuan3D 2.1 Paint, its own process (about 21 GB): Ollama and Davency must both let go of the GPU
    freed = False
    if family in heavy or family == "analysis_done":
        await services.ollama_unload_all()
        freed = True
    if family == "llm" and prev not in (None, "llm"):
        await services.comfy_free()
        freed = True
    elif family in heavy and prev != family:   # also on the first job after a restart: Davency may still hold another model
        await services.comfy_free()
        freed = True
    _gpu_family["v"] = "llm" if family == "llm" else family
    if freed:   # give the driver a moment to release the memory; nothing to wait for when the GPU already belonged to the chat
        await asyncio.sleep(0.5)


async def ensure_comfy(j: dict):
    st = await services.comfy_status(deep=False)
    if st["state"] == "connected":
        return
    await emit(j, message="Davency is not running - starting it")
    await asyncio.to_thread(services.comfy_start)
    for _ in range(60):
        await asyncio.sleep(3)
        if (await services.comfy_status(deep=False))["state"] == "connected":
            return
    raise RuntimeError("Davency did not become reachable on 127.0.0.1:8188 within 3 minutes")


# ------------------------------------------------------------------ image pipeline
def _dims(path: Path):
    try:
        with Image.open(path) as im:
            return im.size
    except Exception:
        return (None, None)


async def run_image(j: dict):
    p = j["params"]
    task = p["mode"]  # t2i | edit
    engine = comfy.pick(task)   # MiniMax H3 when installed (or chosen), else Z-Image Turbo / Qwen-Image-Edit
    miss = comfy.missing(engine)
    if miss:
        return await finish(j, "error", result={"missing": miss}, error="Required Davency model files are not installed")
    await emit(j, stage=0, progress=0.02, message="Preparing GPU (unloading Demon from VRAM)")
    await ensure_comfy(j)
    await gpu_prepare("h3_image" if engine in ("t2i_h3", "edit_h3") else task)
    check(j)

    img_name = None
    if task == "edit":
        ref = db.get_asset(p["asset_id"])
        if not ref or not Path(ref["path"]).is_file():
            raise RuntimeError("The reference image is no longer available")
        img_name = comfy.stage_input(ref["path"])
    sent = []   # every picture really connected to the model, in <Picture n> order (shown in the chat and the Task Manager)
    if task == "edit":
        sent.append({"picture": 1, "asset_id": p["asset_id"], "file": Path(ref["path"]).name, "staged": img_name})
        extra = [a for a in (p.get("picture_assets") or [])[1:] if a != p["asset_id"]]
        if extra and engine == "edit_h3":
            names = []
            for k, aid in enumerate(extra[:4], start=2):
                a = db.get_asset(aid)
                if a and Path(a["path"]).is_file():
                    names.append(comfy.stage_input(a["path"]))
                    sent.append({"picture": len(sent) + 1, "asset_id": aid, "file": Path(a["path"]).name, "staged": names[-1]})
            p = {**p, "extra_images": names}
        elif extra:
            sent.append({"note": f"{comfy.ENGINE_NAMES.get(engine, engine)} takes one picture: {len(extra)} more reference picture(s) were NOT sent"})
    seed = int(p["seed"]) if p.get("seed") not in (None, "", -1) else random.randint(0, 2**40)
    prompts = p.get("prompts")  # one prompt per run (used for multi-angle edits)
    runs = len(prompts) if prompts else (1 if engine == "t2i" else max(1, min(4, int(p.get("count", 1)))))   # Z-Image makes variations in one batch
    out_dir = C.IMAGES / date.today().isoformat()
    out_dir.mkdir(parents=True, exist_ok=True)
    media = []
    for r in range(runs):
        check(j)
        s = seed + r
        tag = f"{task}_{int(time.time())}_{r}"

        async def prog(frac, msg, r=r):
            base = r / runs
            kw = {"stage": 1, "message": msg + (f" (variation {r + 1}/{runs})" if runs > 1 else "")}
            if frac is not None:
                kw["progress"] = 0.08 + 0.84 * (base + frac / runs)
            await emit(j, **kw)

        await emit(j, stage=1, message="Submitting workflow to Davency")
        try:
            rp = {**p, "prompt": prompts[r]} if prompts else p
            res = await comfy.run_workflow(engine, rp, s, img_name, tag, prog, cancelled=lambda: j["cancel"])
        except comfy.ComfyError as e:
            if e.oom:
                await emit(j, message="GPU out of memory - freeing VRAM and retrying once")
                await services.comfy_free()
                await asyncio.sleep(3)
                res = await comfy.run_workflow(engine, rp, s, img_name, tag + "r", prog, cancelled=lambda: j["cancel"])
            else:
                raise
        await emit(j, stage=2, progress=0.93, message="Saving images")
        for f in res["files"]:
            src = Path(f["path"])
            if src.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
                continue
            dst = out_dir / f"{task}_{int(time.time() * 1000)}_{src.name}"
            shutil.copyfile(src, dst)
            w, h = _dims(dst)
            a = db.add_asset("image", dst, mime_of(str(dst)), {"prompt": p["prompt"], "seed": s, "mode": task, "engine": comfy.ENGINE_NAMES.get(engine, engine), "width": w,
                                                                 "height": h, "seconds": res["seconds"], "max": bool(C.get_settings().get("max_mode"))})
            media.append({"type": "image", "asset_id": a["id"], "url": f"/api/assets/{a['id']}/file", "seed": s, "width": w,
                          "height": h, "path": str(dst), "prompt": p["prompt"]})
    if not media:
        raise RuntimeError("Davency finished but returned no image files")
    await finish(j, "done", result={"media": media, "engine": comfy.ENGINE_NAMES.get(engine, engine), "pictures_sent": sent})


# ------------------------------------------------------------------ 3D pipeline
HELPER_CTX = 8192   # one context for prompt writing, candidate scoring and analysis, so one model load serves all three


async def analyse_image(path: str, hint: str) -> dict:
    """Stage 1: local Demon (vision) describes the reference object. Never leaves the machine."""
    try:
        model = await routing.pick_name("vision")   # Image understanding route (Settings > Models)
    except routing.RoutingError as e:
        return {"skipped": str(e)}
    await routing.make_room(model)
    with Image.open(path) as im:
        im = im.convert("RGB")
        im.thumbnail((1024, 1024))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=90)
    b64 = base64.b64encode(buf.getvalue()).decode()
    prompt = ("Analyse the main object in this reference image for 3D reconstruction. Reply with ONLY a JSON object with keys: "
              "object_type, shape, visible_geometry, materials, surface_characteristics, important_details (array of strings), "
              "suggested_name (2-3 lowercase words), "
              "single_object (true if exactly one object is shown, false if several objects, a scene or a person holding it), "
              "whole_object_visible (true if no part of the object is cut off by the image edge or hidden), "
              "plain_background (true if the background is plain and uncluttered), "
              "view (one of: front, three-quarter, side, back, top, other - the camera angle relative to the object's front), "
              "issues (array of short strings: anything that would make a clean 3D model hard, e.g. cropped, cluttered background, "
              "heavy shadow, transparent or reflective parts). " + (f"User hint: {hint}" if hint else ""))
    async with httpx.AsyncClient(timeout=300) as c:
        r = await c.post(f"{C.OLLAMA_URL}/api/chat", json={
            "model": model, "stream": False, "think": False, "format": "json", "keep_alive": "5m",   # gpu_prepare unloads it before Davency runs
            "options": {"temperature": 0.2, "num_ctx": await routing.reuse_ctx(model, HELPER_CTX)},
            "messages": [{"role": "user", "content": prompt, "images": [b64]}]})
        if r.status_code != 200:
            return {"skipped": f"{model}: HTTP {r.status_code} {r.text[:200]}", "model": model}
        txt = r.json()["message"]["content"]
    try:
        d = json.loads(txt)
    except Exception:
        d = {"raw": txt[:800]}
    d["model"] = model
    return d


def staging_root() -> Path:
    return C.MODELS3D / ".staging"     # builds in progress: never listed in the library


def failed_root() -> Path:
    return C.MODELS3D / ".failed"      # builds that failed or were cancelled: kept for inspection, never listed as models


def free_model_name(name: str) -> str:
    """A library name no finished model and no build in progress uses."""
    def taken(n):
        if (C.MODELS3D / n).exists():
            return True
        sr = staging_root()
        return sr.is_dir() and any((d / n).exists() for d in sr.iterdir() if d.is_dir())
    cand, n = name, 2
    while taken(cand):
        cand = f"{name}_{n}"
        n += 1
    return cand


def _swap_paths(obj, old: Path, new: Path):
    """Rewrite every path string inside a report from one folder to another (both separators)."""
    pairs = [(str(old), str(new)), (str(old).replace("\\", "/"), str(new).replace("\\", "/"))]
    if isinstance(obj, str):
        for a, b in pairs:
            obj = obj.replace(a, b)
        return obj
    if isinstance(obj, list):
        return [_swap_paths(x, old, new) for x in obj]
    if isinstance(obj, dict):
        return {k: _swap_paths(v, old, new) for k, v in obj.items()}
    return obj


def promote(j: dict, out: Path, meta: dict) -> tuple[Path, dict]:
    """Final asset promotion: report.json is written atomically inside the staging folder with the final paths, then the whole
    folder is renamed into the library in one step. Until this rename nothing of the build is visible in the library."""
    import os
    final = C.MODELS3D / out.name
    if final.exists():
        raise RuntimeError(f"cannot promote the build: {final} appeared while it was running (nothing was overwritten)")
    meta = _swap_paths(meta, out, final)
    tmp = out / "report.json.tmp"
    tmp.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    os.replace(tmp, out / "report.json")
    os.replace(out, final)
    try:
        out.parent.rmdir()
    except OSError:
        pass
    ck = j["params"].get("_resume")
    if ck:
        j["params"]["_resume"] = _swap_paths(ck, out, final)
    j.pop("_build_dir", None)
    db.save_job(j)
    log_line(j, f"Final check passed; model promoted into the library: {final}")
    return final, meta


def park_failed(j: dict, why: str = "failed"):
    """A build that did not finish: move its staging folder to .failed (kept for inspection and as the checkpoint, never deleted)."""
    import os
    src = j.get("_build_dir")
    if not src or not Path(src).is_dir():
        return None
    src = Path(src)
    dest = failed_root() / j["id"] / src.name
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        os.replace(src, dest)
        try:
            src.parent.rmdir()
        except OSError:
            pass
    except OSError as e:
        log_line(j, f"could not move the unfinished build out of staging: {e}")
        return None
    ck = j["params"].get("_resume")
    if ck:
        j["params"]["_resume"] = _swap_paths(ck, src, dest)
    j.pop("_build_dir", None)
    db.save_job(j)
    log_line(j, f"The unfinished build ({why}) was moved to {dest} for inspection; it is not in the library")
    return dest


async def run_model3d(j: dict, off: int = 0, base: float = 0.0):
    """Staged build: everything is made in .staging/<job>/<name> and only a model that passed its final check is renamed into the
    library (19 Nov 2026: models were built in the library folder itself, so unfinished or failed builds showed up as models)."""
    try:
        return await _build_model3d(j, off, base)
    except BaseException as e:
        park_failed(j, "cancelled" if isinstance(e, (JobCancelled, comfy.Cancelled, asyncio.CancelledError)) else "failed")
        raise


async def _build_model3d(j: dict, off: int = 0, base: float = 0.0):
    """Reference image -> Demon analysis -> ComfyUI 3D -> Blender -> verified GLB.
    `off`/`base` shift stage index / progress when this runs as the tail of the prompt->3D pipeline."""
    p = j["params"]

    async def E(stage, progress=None, message=None, **kw):
        await emit(j, stage=stage + off, progress=None if progress is None else base + (1 - base) * progress, message=message, **kw)

    miss = comfy.missing("3d")
    if miss:
        return await finish(j, "error", result={"missing": miss}, error="Required 3D model files are not installed")
    ref = db.get_asset(p["asset_id"])
    if not ref or not Path(ref["path"]).is_file():
        raise RuntimeError("The reference image is no longer available")

    # "Generate only" (22 Nov 2026, user request): the 3D generator's mesh exactly as it came out. No picture analysis, no smoothing,
    # no carving, no quad rebuild or texture bake, no comparison; Blender only checks it and renders the previews.
    raw_only = bool(p.get("raw_only"))
    # ---- Stage: Demon analysis
    if raw_only:
        analysis, problems, ref_mats = {"skipped": "Generate only: no picture analysis"}, [], None
        await E(0, 0.1, "Generate only: the 3D generator's mesh is kept as it comes out (no analysis, smoothing, quad rebuild or bake)",
                result={**(j.get("result") or {}), "analysis": analysis, "reference_problems": problems})
    else:
        if p.get("_analysis") and not p["_analysis"].get("skipped"):
            analysis = p["_analysis"]            # text-to-3D already checked this picture
        else:
            await E(0, 0.02, "Demon is analysing and checking the reference image")
            await gpu_prepare("llm")
            check(j)
            try:
                analysis = await analyse_image(ref["path"], p.get("prompt", ""))
            except Exception as e:
                analysis = {"skipped": f"analysis failed: {type(e).__name__}: {e}"}
        problems = reference_problems(analysis)
        ref = await isolate_subject(j, ref, analysis, E)
        await E(0, 0.08, "Demon is listing the materials in the picture (for metallic and roughness maps)")
        await gpu_prepare("llm")
        ref_mats = await reference_materials(ref["path"], analysis.get("object_type") or p.get("prompt", ""))
        await E(0, 0.1, (f"Analysis complete ({analysis['model']})" if analysis.get("model") and not analysis.get("skipped")
                         else f"Analysis skipped: {analysis.get('skipped')}") + (f" · check: {'; '.join(problems)}" if problems else ""),
                result={**(j.get("result") or {}), "analysis": analysis, "reference_problems": problems})

    # ---- checkpoint: a retried build whose earlier run already generated its mesh continues from that mesh (no new generation)
    ck = p.get("_resume") or {}
    if ck.get("raw") and Path(ck["raw"]).is_file():
        raw = Path(ck["raw"])
        views_info, multi, tag = ck.get("views_info"), bool(ck.get("multi")), ck.get("tag") or f"m3d_{int(time.time())}"
        work = C.CACHE_DIR / "views" / tag
        res = {"seconds": ck.get("comfy_seconds", 0)}
        await E(1, 0.70, f"Continuing from the generated mesh {raw.name} ({ck.get('found_by') or 'checkpoint of ' + str(ck.get('model_dir'))}): "
                         "nothing is generated again")
    else:
        # ---- Stage: ComfyUI image -> 3D (multi-view: draw the missing sides first, then Pixal3D multi-view)
        tag = f"m3d_{int(time.time())}"
        seed = random.randint(0, 2**40)
        want = str(p.get("views", "auto"))
        mv_missing = comfy.missing("3d_mv")
        if want == "multi" and mv_missing:
            raise RuntimeError("Multi-view 3D needs the Pixal3D multi-view model, which is not installed: " + ", ".join(m["file"] for m in mv_missing))
        # Automatic = single view: on the test chest single-view scored shape 8/10, multi-view 4/10 and 2/10 (see docs/UPGRADE-PLAN.md),
        # so multi-view is only used when chosen, until it is proven better
        multi = want == "multi"
        views_info, work = None, C.CACHE_DIR / "views" / tag
        await ensure_comfy(j)
        if multi:
            given = {v: db.get_asset(a)["path"] for v, a in (p.get("view_assets") or {}).items() if v in views3d.ORDER and a and db.get_asset(a)}
            views = {**given}
            if "front" not in views and analysis.get("view") == "front":
                views["front"] = ref["path"]          # the picture already is a straight front view
            todo = [v for v in views3d.ORDER if v not in views]
            if todo:
                await gpu_prepare("h3_image")
                ref_name = comfy.stage_input(ref["path"])
                for k, v in enumerate(todo):
                    check(j)
                    async def vprog(frac, msg, k=k, v=v):
                        await E(1, None if frac is None else 0.12 + 0.28 * (k + frac) / len(todo), f"Drawing the {v} view ({k + 1}/{len(todo)}): {msg}")
                    vr = await comfy.run_workflow("edit_h3", {"prompt": views3d.PROMPTS[v], "enhance": False, "mp": float(p.get("view_mp") or 1.0)}, seed + k, ref_name,
                                                  f"{tag}_{v}", vprog, cancelled=lambda: j["cancel"])
                    views[v] = next(f["path"] for f in vr["files"] if f["path"].lower().endswith((".png", ".jpg", ".webp")))
            await E(1, 0.41, "Cutting out the four views and matching their scale")
            names = [comfy.stage_input(views[v]) for v in views3d.ORDER]
            masks = await comfy.foreground_masks(names, tag)
            views_info = views3d.compose(views, dict(zip(views3d.ORDER, masks)), work)
            views_info["generated"] = todo
            views_info["given"] = sorted(given)
            # proof of what reached the reconstruction: the hash of every view file that went into the Pixal3D picture sheet
            views_info["given_sha256"] = {v: file_sha(given[v]) for v in given}
            views_info["input_sha256"] = {v: file_sha(views[v]) for v in views3d.ORDER}
            log_line(j, "Multi-view input views: " + ", ".join(f"{v} {(views_info['input_sha256'][v] or '')[:16]}"
                                                            + (" (approved picture)" if v in given else " (drawn by this job)") for v in views3d.ORDER))
            # which multi-view model builds it: Settings > 3D Generation Models (Hunyuan3D 2.0 multi-view beat Pixal3D multi-view on the
            # benchmark, 20 Nov 2026: desk fan outline 73% vs 53%, Funko 91% vs 32%)
            from .aimanager import models3d as _m3d
            mv_engine = _m3d.defaults().get("multi") or "pixal3d_mv"
            if mv_engine.startswith("hunyuan") and not all(_m3d._present(f) for f in _m3d.MODELS[mv_engine]["files"]):
                raise RuntimeError(f"The multi-view model chosen in Settings ({_m3d.MODELS[mv_engine]['name']}) is not fully installed")
            views_info["engine"] = mv_engine
            views_info["view_files"] = {v: views[v] for v in views3d.ORDER}
            if mv_engine.startswith("hunyuan"):
                from .aimanager.benchmark import _white
                hy_dir = work / "hunyuan_inputs"
                hy_dir.mkdir(parents=True, exist_ok=True)
                hy_names = {v: comfy.stage_input(_white(views[v], m_, hy_dir / f"{v}.png")) for v, m_ in zip(views3d.ORDER, masks)}
                log_line(j, f"{_m3d.MODELS[mv_engine]['name']}: the four views cut out and centred on white (its own input format)")
            else:
                img_name = comfy.stage_input(views_info["sheet"])
                await E(1, 0.415, "MoGe: measuring the views' field of view for Pixal3D")
                fov = await comfy.estimate_fov(comfy.stage_input(str(work / "views" / "front.png")))
                views_info["fov"] = {"degrees": round(fov, 2) if fov else 20.0, "measured_by": "MoGe 2 on the framed front view" if fov else None,
                                     "note": None if fov else "MoGe not available or failed: the node's default 20 degrees was used"}
                p = {**p, "fov": views_info["fov"]["degrees"]}
        else:
            img_name = comfy.stage_input(ref["path"])
        await E(1, 0.42 if multi else 0.12, "Preparing GPU for 3D generation")
        await gpu_prepare("3d")
        check(j)

        async def prog(frac, msg):
            lo = 0.42 if multi else 0.12
            await E(1, None if frac is None else lo + (0.70 - lo) * frac, msg)

        if multi and str(views_info.get("engine", "")).startswith("hunyuan"):
            mv_engine = views_info["engine"]
            await E(1, 0.45, f"Submitting {_m3d.MODELS[mv_engine]['name']} (front, left, back, right)")
            g = _m3d.hunyuan_graph(mv_engine, hy_names, seed, f"3d/godseye/{tag}")
            t_g = time.time()
            res = {"files": await comfy.run_api(g, timeout=2400), "seconds": 0.0}
            res["seconds"] = round(time.time() - t_g, 1)
            await E(1, 0.70, f"{_m3d.MODELS[mv_engine]['name']} finished in {res['seconds']}s (shape only: colours come from the four views)")
        else:
            await E(1, None, "Submitting the Pixal3D multi-view workflow (4 views)" if multi else "Submitting TRELLIS.2 + Pixal3D workflow")
            res = await comfy.run_workflow("3d_mv" if multi else "3d", {**p, "panel": views3d.PANEL}, seed, img_name, tag, prog, timeout=2400, cancelled=lambda: j["cancel"])
        glbs = [f for f in res["files"] if f["path"].lower().endswith(".glb")]
        if not glbs:
            raise RuntimeError("Davency finished but produced no GLB file")
        raw = Path(glbs[-1]["path"])

    # ---- Stage: Blender
    check(j)
    name = free_model_name(slug(p.get("name") or analysis.get("suggested_name") or "model"))
    out = staging_root() / j["id"] / name
    (out / "source").mkdir(parents=True, exist_ok=True)
    j["_build_dir"] = str(out)
    keep_at = failed_root() / j["id"] / name    # where an unfinished build is kept (moved there if anything fails)
    log_line(j, f"Building in the staging folder {out} (model name {name})")
    shutil.copyfile(raw, out / "source" / "comfyui_original.glb")
    shutil.copyfile(ref["path"], out / ("reference" + Path(ref["path"]).suffix))
    # checkpoint saved with the job: a retry after a crash, a restart or a failed later stage starts from here
    j["params"]["_resume"] = {"raw": str(out / "source" / "comfyui_original.glb"), "model_dir": str(out), "views_info": views_info, "multi": multi,
                              "tag": tag, "comfy_seconds": res.get("seconds", 0), "analysis": analysis, "time": time.time(),
                              "comfy_raw": str(ck.get("comfy_raw") or raw), "found_by": ck.get("found_by")}
    db.save_job(j)
    src_views = work / "views" if (work / "views").is_dir() else (Path(ck["model_dir"]) / "views" if ck.get("model_dir") else None)
    if views_info and src_views and src_views.is_dir():
        shutil.copytree(src_views, out / "views", dirs_exist_ok=True)
        shutil.rmtree(work, ignore_errors=True)
        views_info["sheet"] = "views/sheet.png"
        if str(views_info.get("engine", "")).startswith("hunyuan") and not (out / "views" / "projection.json").is_file():
            # colours for a shape-only model: 3D Engine projects every view from its own side (process.py project_views)
            src_files = {}
            for v, f in (views_info.get("view_files") or {}).items():
                if f and Path(f).is_file():
                    dst = out / "views" / f"src_{v}{Path(f).suffix.lower()}"
                    shutil.copyfile(f, dst)
                    src_files[v] = dst.name
            (out / "views" / "projection.json").write_text(json.dumps({"views": src_files, "yaw": 0.0}, indent=1), encoding="utf-8")
    src_mesh = out / "source" / "comfyui_original.glb"
    carve_rep = None
    hy_engine = bool(views_info and str(views_info.get("engine", "")).startswith("hunyuan"))
    if p.get("carve_views") and hy_engine:
        # measured 21 Nov 2026: Hunyuan3D is already conditioned on the four views (raw Funko outline 91%), and its surface-net mesh has
        # ~17,800 non-manifold edges; carving opened it (76 -> 5,242 open edges, 113 pieces) and the rebuild turned it into a hollow lace
        # (six-view match 59%, Demon "completely broken"). Uncarved, the same mesh rebuilt as clean quads.
        carve_rep = {"skipped": "not carved: Hunyuan3D is built from the views already, and carving opens its surface"}
        views_info["carve"] = carve_rep
    elif p.get("carve_views") and not raw_only:   # All Sides: every approved view (top and bottom too) trims the generated mesh to its outline
        from .allsides import carving
        given_c = {v: db.get_asset(a)["path"] for v, a in p["carve_views"].items() if a and db.get_asset(a)}
        await E(2, 0.71, f"3D Engine: carving the mesh with the {len(given_c)} approved views (visual hull)")
        try:
            carve_rep = await carving.carve(str(src_mesh), given_c, str(out / "source" / "carved_six_views.glb"), C.CACHE_DIR / "carve" / tag)
            if carve_rep.get("removed_area_share", 0) > CARVE_MAX:
                # measured 19 Nov 2026: on a mis-shaped Pixal3D figure carving removed 27% and LOWERED the outline match (41% -> 37%);
                # a mesh that is roughly right only loses fringe noise, so more than CARVE_MAX means views and mesh disagree
                carve_rep["rejected"] = (f"carving would remove {carve_rep['removed_area_share']:.0%} of the surface (limit {CARVE_MAX:.0%}): "
                                         "the views and the generated shape disagree, so the uncarved mesh is used")
                (out / "source" / "carved_six_views.glb").unlink(missing_ok=True)
            else:
                src_mesh = out / "source" / "carved_six_views.glb"
        except Exception as e:  # noqa
            carve_rep = {"error": f"{type(e).__name__}: {e}"[:400]}
        if views_info is not None:
            views_info["carve"] = carve_rep
    await E(2, 0.72, "3D Engine: geometry check and previews (the mesh is kept as generated)" if raw_only else "3D Engine: geometry check, repair and export")
    report = await blender.process(str(src_mesh), str(out), 0 if raw_only else int(p.get("smooth", DEFAULT_SMOOTH)))
    geo = report.get("geometry") or {}
    if geo.get("verdict") == "failed":   # do not hand over a broken mesh as a finished model
        (out / "geometry_check_failed.json").write_text(json.dumps({"geometry": geo, "analysis": analysis, "views": views_info}, indent=2), encoding="utf-8")
        raise RuntimeError("Geometry check failed: " + "; ".join(geo.get("reasons") or ["unusable mesh"]) +
                           f". Nothing was added to the library; the generated files are kept in {keep_at} for inspection. "
                           "Try again with another picture" + (" or with front/side/back pictures." if not multi else "."))
    log_line(j, f"Mesh extracted: {(report.get('after') or {}).get('triangles', '?')} triangles, size {report.get('dimensions_m')} m")
    await E(2, 0.76, "Geometry check: " + geo.get("verdict", "?") + (" (" + "; ".join(geo.get("reasons", [])) + ")" if geo.get("reasons") else "")
            + (f" · removed {', '.join(k.replace('_', ' ') for k, v in geo.get('removed', {}).items() if v)}" if any((geo.get("removed") or {}).values()) else ""))

    if raw_only:   # the model is the generator's own GLB, byte for byte (the previews above come from the checked copy)
        shutil.copyfile(src_mesh, out / "model.glb")
        report["generate_only"] = {"model": "the 3D generator's GLB, unchanged", "source": str(src_mesh.name)}
        log_line(j, "Generate only: model.glb is the 3D generator's output, unchanged")
        await E(3, 0.83, "Generate only: rendering the previews of the unchanged model (no quad rebuild or texture bake)")
        await render_previews(out, j)

    # ---- Stage: game-ready quad mesh + baked textures (the high poly stays next to it as highpoly.glb)
    check(j)
    retopo = None
    if p.get("retopo", True) and not raw_only:
        faces = (int(p["faces"]) if p.get("faces") else blender.POLY_BUDGETS.get(str(p.get("budget") or quality_modes.get("budget")), 6000))
        await E(3, 0.8, f"3D Engine: rebuilding as clean quads (about {faces:,} faces) and baking the textures")
        retopo = await retopo_into(out, faces, int(p.get("tex") or quality_modes.get("tex")), int(p.get("smooth", DEFAULT_SMOOTH)), bool(p.get("normal", True)), str(p.get("colors", "auto")),
                                   ref_mats, str(p.get("parts", "auto")))
        if retopo.get("error"):
            report.setdefault("warnings", []).append("game mesh step failed, kept the high-poly mesh: " + retopo["error"])
            report["game_mesh_rejected"] = {"error": retopo["error"], "fold_check": retopo.get("fold_check")}
            await E(3, 0.86, "Game mesh not used: " + retopo["error"][:200] + ". Keeping the generated high-poly model.")
            retopo = None
            if not (out / "preview.png").is_file():
                await render_previews(out, j)
        else:
            report["textures"] = retopo.get("textures", [])
            await E(3, 0.88, "Demon is naming the parts")
            await gpu_prepare("llm")
            retopo = await name_parts_into(out, retopo, analysis.get("object_type") or p.get("prompt", ""))

    # ---- Stage: verify
    check(j)
    await E(4, 0.92, "3D Engine: re-importing the exported GLB to verify it")
    glb = out / "model.glb"
    if not glb.is_file() or glb.stat().st_size < 1024:
        raise RuntimeError("3D Engine export failed: model.glb was not created")
    ver = await blender.verify(str(glb))
    if ver["vertices"] <= 0:
        raise RuntimeError("Verification failed: exported GLB has no geometry")
    log_line(j, f"GLB export re-imported: {ver.get('triangles', 0):,} triangles, {ver.get('vertices', 0):,} vertices")
    probs = final_check(out, ver, report.get("dimensions_m"))
    if probs:
        _mark_failed(out, probs)
        raise RuntimeError("The finished model failed its final check (files kept in " + str(keep_at) + "): " + "; ".join(probs))
    log_line(j, "Mesh validation passed (finite, not collapsed, size kept); thumbnail preview.png rendered")
    tex = [t for t in report.get("textures", []) if (out / t["file"]).is_file()]
    # ---- quality: does the finished model look like the reference? (a vision model compares a straight-on render with it)
    similarity = None
    front_ref = out / "views" / "front.png" if views_info else next(iter(sorted(out.glob("reference.*"))), None)
    if not raw_only and (out / "preview_front.png").is_file() and front_ref:
        await E(4, 0.95, "Demon is comparing the model with the reference picture")
        await gpu_prepare("llm")
        similarity = await compare_render(str(front_ref), str(out / "preview_front.png"), analysis.get("object_type") or p.get("prompt", ""),
                                          str(out / "preview.png"))
        if similarity.get("shape") is not None:
            await E(4, 0.97, f"Match with the reference: shape {similarity['shape']}/10, colours {similarity.get('colours', '?')}/10")
    meta = {"name": out.name, "dir": str(out), "analysis": analysis, "report": report, "verify": ver, "textures": tex,
            "final_check": {"ok": True, "problems": [], "time": time.time()}, "carve": carve_rep,
            "comfy_seconds": res["seconds"], "reference": ref["id"], "geometry": geo, "views": views_info, "mode": "multi-view" if multi else "single-view",
            "similarity": similarity, "reference_problems": problems, "reference_materials": ref_mats, "generate_only": raw_only,
            "subject_isolation": p.get("_isolation"), "pipeline_run": p.get("pipeline_run")}
    if p.get("design"):
        meta["design"] = p["design"]
    if retopo:
        meta["retopo"] = retopo
        meta["topology"] = retopo.get("topology")
        meta["options"] = {"budget": p.get("budget") or quality_modes.get("budget"), "faces": p.get("faces"), "quality_mode": quality_modes.current(), "tex": int(p.get("tex") or quality_modes.get("tex")), "smooth": int(p.get("smooth", DEFAULT_SMOOTH)),
                           "normal": bool(p.get("normal", True)), "colors": p.get("colors", "auto"), "parts": p.get("parts", "auto")}
    out, meta = promote(j, out, meta)        # the only moment the model appears in the library
    glb = out / "model.glb"
    a = db.add_asset("model3d", glb, "model/gltf-binary", {"name": out.name, "dir": str(out), "triangles": ver["triangles"]})
    log_line(j, f"Model registered: {out.name} (asset {a['id']})")
    item = {"type": "model3d", "asset_id": a["id"], "name": out.name, "url": f"/api/assets/{a['id']}/file",
            "dir": str(out), "triangles": ver["triangles"], "textures": len(tex), "path": str(glb)}
    media = ([p["_ref_item"]] if p.get("_ref_item") else []) + [item]
    scaled = await scale_to_estimate(j, out)
    if scaled:
        meta = json.loads((out / "report.json").read_text(encoding="utf-8"))
    delivered = await deliver(j, out, p.get("deliver") or {})
    if delivered:
        meta = json.loads((out / "report.json").read_text(encoding="utf-8"))
        meta["delivered"] = delivered
        (out / "report.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    await finish(j, "done", result={"media": media, "model": {**meta, "asset_id": a["id"], "url": item["url"]}})



CARVE_MAX = 0.15   # share of the generated surface six-view carving may remove before it is judged inconsistent


def final_check(out: Path, ver: dict, source_dims: list | None) -> list[str]:
    """Strict check before a model is registered or reported done. A triangle count alone proves nothing: on 19 Nov 2026 a 'done'
    model had 96% of its vertices collapsed into one point. Returns the problems (empty = passed)."""
    probs = []
    glb = out / "model.glb"
    if not glb.is_file() or glb.stat().st_size < 1024:
        probs.append("model.glb is missing or empty")
    if (ver or {}).get("triangles", 0) <= 0:
        probs.append("the exported GLB has no triangles")
    h = (ver or {}).get("health") or {}
    if h.get("nonfinite_vertices"):
        probs.append(f"{h['nonfinite_vertices']} vertices have non-finite positions")
    if h.get("degenerate_objects"):
        probs.append("parts with no size (collapsed): " + ", ".join(h["degenerate_objects"]))
    dims = (ver or {}).get("dimensions_m")
    if source_dims and dims:
        tol = 0.15 * max(source_dims)
        if any(abs(a - b) > tol for a, b in zip(dims, source_dims)):
            probs.append(f"the model is {dims} m but the generated mesh was {source_dims} m: geometry was lost")
    if not (out / "preview.png").is_file() or (out / "preview.png").stat().st_size < 1024:
        probs.append("no thumbnail (preview.png) was rendered")
    return probs


def _mark_failed(out: Path, problems: list[str]):
    """Keep the files for inspection, but say in report.json that this model failed its final check."""
    try:
        meta = json.loads((out / "report.json").read_text(encoding="utf-8")) if (out / "report.json").is_file() else {}
    except ValueError:
        meta = {}
    meta["final_check"] = {"ok": False, "problems": problems, "time": time.time()}
    (out / "report.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")

async def scale_to_estimate(j: dict, out: Path) -> dict | None:
    """Real-world size. The generators output an arbitrary scale (Hunyuan3D: everything about 1.97 m tall, a desk fan as tall as a
    person); a game engine needs metres. Use Demon's estimate from the picture (said so in the log, changeable in Size and origin; "Undo the
    last applied edit" goes back to the generator's scale). 22 Nov 2026: applied to every build and rebuild, not only to Unity / Blender
    hand-offs. Runs after the final check (which compares the size with the generated mesh). None when nothing was done."""
    if not (out / "model.blend").is_file() or not (out / "report.json").is_file():
        return None
    meta = json.loads((out / "report.json").read_text(encoding="utf-8"))
    rt = meta.get("retopo") or {}
    est = (rt.get("size_estimate") or {}).get("height_m")
    dims = rt.get("dimensions_m")
    if not (est and dims and dims[2] > 0 and abs(dims[2] - est) / est > 0.1):
        return None
    try:
        await emit(j, message=f"Scaling to real size: {est:g} m tall (Demon's estimate from the picture; the model was {dims[2]:.2f} m)")
        ed = await apply_edits(out, {"height_m": float(est)})
        for k in EDIT_KEYS:
            if k in ed:
                rt[k] = ed[k]
        rt["edit_log"] = (rt.get("edit_log") or [])[-29:] + [{"time": time.time(), "what": f"scaled to Demon's size estimate ({est:g} m tall)"}]
        meta["retopo"] = rt
        meta["verify"] = await blender.verify(str(out / "model.glb"))
        (out / "report.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        log_line(j, f"Scaled to real size: {est:g} m tall (Demon's estimate; was {dims[2]:.2f} m)")
        return {"scaled": {"height_m": est, "was_m": dims[2], "by": (rt.get("size_estimate") or {}).get("model")}}
    except Exception as e:  # noqa
        err = f"{type(e).__name__}: {e}"[:300]
        await emit(j, message="Could not scale to the estimated size: " + err)
        return {"scale_error": err}


async def deliver(j: dict, out: Path, dl: dict) -> dict:
    """After the model is built: the Unity package (+ the headless import check, + an install into a project you chose) and/or open it
    in Blender, each checked. A failed hand-off is reported in the result; it does not undo the model."""
    from . import studio, unityverify
    res: dict = {}
    if not dl or not (dl.get("unity") or dl.get("blender")):
        return res
    if not (out / "model.blend").is_file():
        res["skipped"] = "the hand-off needs the game-ready mesh (the quad rebuild did not run or failed)"
        await emit(j, message="Skipped the Unity / Blender steps: " + res["skipped"])
        return res
    if dl.get("scale", True):
        res.update(await scale_to_estimate(j, out) or {})
    if dl.get("unity"):
        si = j["stages"].index(STAGE_UNITY) if STAGE_UNITY in j["stages"] else j["stage"]
        try:
            pipe = studio.pick_pipeline(str(dl["unity"]))
            await emit(j, stage=si, progress=0.975, message=f"Writing the Unity {pipe.upper()} package")
            f, summary = await asyncio.to_thread(studio.package_file, out.name, pipe)
            res["unity_package"] = {"pipeline": pipe, "file": str(f), "bytes": f.stat().st_size, "parts": summary.get("parts"), "lods": summary.get("lods"),
                                    "collision_pieces": summary.get("collision_pieces")}
            combo = unityverify.combos().get(pipe)
            if combo:
                await emit(j, stage=si, progress=0.98, message=f"Importing the package into a throwaway Unity {combo['editor']} {pipe.upper()} project (headless, never your projects)")
                chk = await studio.unity_check(out.name, pipe)
                res["unity_check"] = {"pipeline": pipe, **chk.get("verdict", {})}
                v = chk.get("verdict", {})
                await emit(j, stage=si, progress=0.985, message=f"Unity check: {v.get('verdict')}" + (f" - {'; '.join(v.get('reasons', [])[:2])}" if v.get("reasons") else ""))
            else:
                res["unity_check"] = {"pipeline": pipe, "verdict": "skipped", "reasons": [f"no installed Unity editor with {unityverify.PKG[pipe]} in your Unity projects"]}
            if dl.get("project"):
                await emit(j, stage=si, progress=0.988, message=f"Installing into {Path(dl['project']).name}")
                res["unity_install"] = await studio.install_unity(out.name, dl["project"], pipe, progress=lambda m: emit(j, message=m))
        except Exception as e:  # noqa
            traceback.print_exc()
            res["unity_error"] = f"{type(e).__name__}: {e}"[:400]
            await emit(j, message="Unity step failed: " + res["unity_error"])
    if dl.get("blender"):
        si = j["stages"].index(STAGE_BLENDER) if STAGE_BLENDER in j["stages"] else j["stage"]
        try:
            await emit(j, stage=si, progress=0.99, message="Opening the model in Blender")
            res["blender"] = await studio.open_in_blender(out.name, progress=lambda m: emit(j, stage=si, message=m))
            b = res["blender"]
            await emit(j, stage=si, progress=0.995, message="Blender: " + ("scene checked through MCP: " + ", ".join(b["scene"]["parts"][:6]) if b.get("verified")
                                                                         else b.get("error") or b.get("note") or "opened"))
        except Exception as e:  # noqa
            traceback.print_exc()
            res["blender"] = {"opened": False, "error": f"{type(e).__name__}: {e}"[:400]}
            await emit(j, message="Blender step failed: " + res["blender"]["error"])
    return res


async def isolate_subject(j: dict, ref: dict, analysis: dict, E) -> dict:
    """Single-view image-to-3D needs one subject per picture. When the vision check says the picture shows several objects or views and
    the picture really holds clearly separate subjects, build the largest one only (a new upload asset; the original stays as it was).
    22 Nov 2026: two views of one rock side by side came back from the generator as one hollow 0.75 mm skin of two rocks.
    p["isolate"] = "off" keeps the whole picture; a multi-view job never isolates."""
    p = j["params"]
    if p.get("isolate", "auto") == "off" or str(p.get("views", "auto")) == "multi" or analysis.get("skipped"):
        return ref
    if p.get("_isolated_asset"):              # a retried job reuses its crop
        a = db.get_asset(p["_isolated_asset"])
        if a and Path(a["path"]).is_file():
            return a
    issues = " ".join(str(x) for x in (analysis.get("issues") or [])).lower()
    if analysis.get("single_object") is not False and "view" not in issues:
        return ref
    from . import subjects
    mask = None
    try:
        if (await services.comfy_status(deep=False))["state"] == "connected":
            [mask] = await comfy.foreground_masks([comfy.stage_input(ref["path"])], f"subj_{j['id']}")
    except Exception:  # noqa  the picture's background colour is used instead
        mask = None
    found = await asyncio.to_thread(subjects.find_subjects, ref["path"], mask)
    j.setdefault("result", {})
    if found["count"] < 2:
        log_line(j, f"Vision check reported several objects or views, but the picture has {found['count']} separate subject(s) "
                    f"({found['method']}): building it as it is")
        return ref
    out = C.UPLOADS / f"{db.uid()}.png"
    await asyncio.to_thread(subjects.crop_subject, ref["path"], found["subjects"][0]["box"], str(out))
    name = (json.loads(ref.get("meta") or "{}") if isinstance(ref.get("meta"), str) else (ref.get("meta") or {})).get("name", "picture")
    a = db.add_asset("upload", out, "image/png", {"name": f"{Path(str(name)).stem}_subject1.png", "isolated_from": ref["id"],
                                                   "subject": 1, "of": found["count"], "box": list(found["subjects"][0]["box"]),
                                                   "method": found["method"]})
    p["_isolated_asset"] = a["id"]
    p["_isolation"] = {"from_asset": ref["id"], "count": found["count"], "shares": [s["share"] for s in found["subjects"]],
                       "method": found["method"], "asset": a["id"]}
    db.save_job(j)
    msg = (f"The picture shows {found['count']} separate subjects ({found['method']}; the vision check said: "
           f"{'; '.join(reference_problems(analysis)) or 'several objects'}). Building the largest one only "
           f"({found['subjects'][0]['share']:.0%} of the subject area); the original picture is kept and the others can be built separately.")
    await E(0, 0.07, msg)   # the progress event also writes the job log
    return a


def reference_problems(a: dict) -> list[str]:
    """Plain-language problems the vision check found in a reference picture (empty when it looks fine or was not checked)."""
    if not a or a.get("skipped"):
        return []
    out = []
    if a.get("single_object") is False:
        out.append("more than one object (or a scene) in the picture")
    if a.get("whole_object_visible") is False:
        out.append("part of the object is cut off or hidden")
    if a.get("plain_background") is False:
        out.append("busy background")
    out += [str(x) for x in (a.get("issues") or [])[:3] if isinstance(x, str) and x.strip()]
    return out


async def compare_render(ref_path: str, render_path: str, what: str, extra: str | None = None) -> dict:
    """Vision model scores how well renders of the finished model match the reference (1-10) and names differences. extra: a second render
    from a three-quarter angle. 22 Nov 2026: with the front render only, a parts-assembled desk fan whose motor housing and grille were
    misplaced looked right; defects the front view hides must count."""
    try:
        model = await routing.pick_name("vision")
    except routing.RoutingError as e:
        return {"skipped": str(e)}
    await routing.make_room(model)
    imgs = []
    paths = [ref_path, render_path] + ([extra] if extra and Path(extra).is_file() else [])
    for pth in paths:
        with Image.open(pth) as im:
            im = im.convert("RGB")
            im.thumbnail((768, 768))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=90)
            imgs.append(base64.b64encode(buf.getvalue()).decode())
    q = ("Image 1 is the reference picture of " + (what or "an object") + ". Image 2 is a render of a 3D model built from it, seen from the front "
         "on a transparent background." + (" Image 3 is the SAME 3D model from a three-quarter angle: use it to find parts that are misplaced, "
                                            "detached, missing or broken even if the front view looks right." if len(paths) > 2 else "")
         + " Judge the 3D model against the reference: shape and proportions (1-10), colours and materials (1-10), "
         "and list the main differences (missing or extra parts, wrong proportions, broken or melted areas). Be strict. Reply ONLY JSON like "
         '{"shape": 7, "colours": 8, "differences": ["..."]}.')
    try:
        async with httpx.AsyncClient(timeout=300) as c:
            r = await c.post(f"{C.OLLAMA_URL}/api/chat", json={
                "model": model, "stream": False, "think": False, "format": "json", "keep_alive": "5m",
                "options": {"temperature": 0, "num_ctx": await routing.reuse_ctx(model, HELPER_CTX)},
                "messages": [{"role": "user", "content": q, "images": imgs}]})
        d = json.loads(r.json()["message"]["content"])
        return {"shape": int(d.get("shape")) if d.get("shape") is not None else None, "colours": int(d.get("colours")) if d.get("colours") is not None else None,
                "differences": [str(x) for x in (d.get("differences") or [])][:6], "model": model, "views_judged": len(paths) - 1}
    except Exception as e:
        return {"skipped": f"comparison failed: {type(e).__name__}"}


# ------------------------------------------------------------------ game-ready rebuild of a 3D model
async def reference_materials(path: str, what: str = "") -> list[dict] | None:
    """The materials visible in the reference picture, for material IDs and PBR values where the generator gives none:
    [{name, color '#rrggbb', metallic true/false, roughness 0-1}], 1-6 entries, or None when the vision model is unavailable."""
    try:
        model = await routing.pick_name("vision")
    except routing.RoutingError:
        return None
    await routing.make_room(model)
    with Image.open(path) as im:
        im = im.convert("RGB")
        im.thumbnail((1024, 1024))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=90)
    q = ("List the distinct surface materials of the main object in this picture" + (f" ({what})" if what else "") + ", ignoring the background. "
         "For each give: name (short, e.g. 'gold trim', 'dark wood planks'), color (its typical colour as #rrggbb, sampled from the picture), "
         "metallic (true only for bare metal such as gold, steel, brass, chrome; false for paint, wood, plastic, fabric, stone, glass), "
         "roughness (0 = mirror polished, 0.3 = glossy, 0.6 = satin, 0.9 = matte). 1 to 6 materials, the largest first. "
         'Reply ONLY JSON like {"materials": [{"name": "...", "color": "#aa8844", "metallic": true, "roughness": 0.35}]}.')
    try:
        async with httpx.AsyncClient(timeout=300) as c:
            r = await c.post(f"{C.OLLAMA_URL}/api/chat", json={
                "model": model, "stream": False, "think": False, "format": "json", "keep_alive": "5m",
                "options": {"temperature": 0, "num_ctx": await routing.reuse_ctx(model, HELPER_CTX)},
                "messages": [{"role": "user", "content": q, "images": [base64.b64encode(buf.getvalue()).decode()]}]})
        items = json.loads(r.json()["message"]["content"]).get("materials") or []
    except Exception:
        return None
    out = []
    for it in items[:6]:
        col = str(it.get("color", "")).strip()
        if isinstance(it, dict) and re.fullmatch(r"#?[0-9a-fA-F]{6}", col):
            out.append({"name": str(it.get("name", "material"))[:40], "color": "#" + col.lstrip("#").lower(),
                        "metallic": bool(it.get("metallic")) if not isinstance(it.get("metallic"), (int, float)) else it["metallic"] >= 0.5,
                        "roughness": round(min(1.0, max(0.05, float(it.get("roughness", 0.6)))), 2)})
    return out or None


async def reference_cutout(out: Path, ref: Path) -> Path:
    """The reference with a BiRefNet alpha (made once, kept as reference_cutout.png), so projecting the picture onto the model never
    paints background or floor shadow onto it. Falls back to the plain picture when Davency is not available."""
    cut = out / "reference_cutout.png"
    if cut.is_file():
        return cut
    try:
        if (await services.comfy_status(deep=False))["state"] != "connected":
            return ref
        [mask] = await comfy.foreground_masks([comfy.stage_input(str(ref))], f"cut_{out.name}")
        with Image.open(ref) as im, Image.open(mask) as mk:
            rgba = im.convert("RGB")
            rgba.putalpha(mk.convert("L").resize(rgba.size))
            rgba.save(cut)
        return cut
    except Exception:
        return ref


# Share of the game mesh's surface folded over against the generated surface (backend/blender/fold_check.py). Measured 22 Nov 2026:
# good game meshes 0.02-2.1 % (chests, desk fan, Funko), the user's crumpled rock (decimation fallback) 20.1 %.
FOLDED_MAX = 0.06


async def fold_check(game_glb: Path, high_glb: Path) -> dict:
    import subprocess
    import tempfile
    from .services import find_blender
    b = find_blender()
    if not b:
        raise RuntimeError("3D Engine is not installed")
    with tempfile.TemporaryDirectory(prefix="ge_fold_") as d:
        outj = Path(d) / "r.json"
        await asyncio.to_thread(subprocess.run, [b["exe"], "-b", "--factory-startup", "--python", str(C.BLENDER_SCRIPT.parent / "fold_check.py"), "--",
                                                 str(game_glb), str(high_glb), str(outj)], capture_output=True, timeout=600, creationflags=0x08000000)
        r = json.loads(outj.read_text(encoding="utf-8")) if outj.is_file() else {"ok": False, "error": "no result"}
    if not r.get("ok"):
        raise RuntimeError(r.get("error") or "fold check failed")
    return r


async def render_previews(out: Path, j: dict | None = None):
    """preview.png (textured) and preview_wire.png of out/model.glb: the quad rebuild renders them, so a model kept as generated
    (Generate only, or a rebuild that failed) gets them here."""
    for png, style in (("preview.png", "textured"), ("preview_wire.png", "wire")):
        try:
            await blender.wire(str(out / "model.glb"), str(out / png), 768, style)
        except Exception as e:  # noqa
            if j:
                log_line(j, f"Preview {png} could not be rendered: {type(e).__name__}: {e}"[:300])


DERIVED = ("lods", "collision", "history", "parts_front.png", "parts_back.png", "parts_sheet.png", "model_unity.fbx", "model.stl", "model.blend",
           "uv_edges.bin", "unity")


async def retopo_into(out: Path, faces: int, tex: int, smooth: int, normal: bool, colors: str, materials: list[dict] | None = None,
                      parts: str = "auto", promote_now: bool = True) -> dict:
    """Rebuild out/model.glb as a clean quad mesh from out/source/comfyui_original.glb. Works in a temporary folder and only
    replaces the model's files when the rebuild succeeded. The previous model.glb is kept as highpoly.glb the first time."""
    src = out / "source" / "carved_six_views.glb"
    if not src.is_file() or (out / "views" / "projection.json").is_file():   # Hunyuan3D builds are never rebuilt from a carved mesh
        src = out / "source" / "comfyui_original.glb"
    if not src.is_file():
        return {"error": "the original mesh (source/comfyui_original.glb) is missing"}
    tmp = out / "_rebuild"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir()
    # colours are projected from the front: the framed front view (multi-view models) lines up with it
    ref = out / "views" / "front.png" if (out / "views" / "front.png").is_file() else next(iter(sorted(out.glob("reference.*"))), None)
    if ref and ref.parent == out:
        ref = await reference_cutout(out, ref)
    if (out / "views" / "projection.json").is_file():   # a shape-only multi-view model: colour it from all four approved views
        ref = out / "views" / "projection.json"
    try:
        rep = await blender.retopo(str(src), str(tmp), faces, tex, smooth, normal, str(ref) if ref else None, colors, materials, out.name, parts)
    except Exception as e:
        shutil.rmtree(tmp, ignore_errors=True)
        return {"error": f"{type(e).__name__}: {e}"}
    # 22 Nov 2026 (user's rock): QuadriFlow failed three times, the decimation fallback + shrinkwrap folded the surface over itself and
    # the game mesh came out crumpled (dark creases, slits) while every edge count said closed. Check it against the generated surface
    # before it replaces anything.
    hi = out / "highpoly.glb" if (out / "highpoly.glb").is_file() else out / "model.glb"
    if (rep.get("walls") or {}).get("thin_shell") and (tmp / "model.glb").is_file():
        # a hollow skin faces every way, so folds cannot be judged against it; the rebuild thickened it first (Batch 4), and the game mesh
        # is checked for faces crossing each other instead (the measure that caught the Batch 1 route: 11.6 % of faces crossing)
        from .pipeline import validators as pv
        try:
            insp = await asyncio.to_thread(pv.inspect_file, tmp / "model.glb")
            sx = (insp.get("self_intersections") or {}).get("share") or 0
            rep["fold_check"] = {"skipped": "hollow skin: judged by crossing faces instead", "self_intersections": insp.get("self_intersections")}
            if sx > pv.SELF_X_LIMIT:
                shutil.rmtree(tmp, ignore_errors=True)
                return {"error": f"the game mesh of the hollow skin came out with {sx:.1%} of its faces crossing each other (limit "
                                 f"{pv.SELF_X_LIMIT:.0%})", "fold_check": rep["fold_check"]}
        except Exception as e:  # noqa
            rep.setdefault("warnings", []).append(f"crossing-face check could not run: {type(e).__name__}: {e}"[:200])
    elif (tmp / "model.glb").is_file() and hi.is_file():
        try:
            fc = await fold_check(tmp / "model.glb", hi)
            rep["fold_check"] = fc
            if fc["folded_share"] > FOLDED_MAX:
                shutil.rmtree(tmp, ignore_errors=True)
                how = ("the quad rebuild failed and its decimation fallback" if any("decimation" in w for w in rep.get("warnings", []))
                       else "the rebuild")
                return {"error": f"the game mesh came out crumpled: {fc['folded_share']:.0%} of its surface is folded over (limit {FOLDED_MAX:.0%}); "
                                 f"{how} could not follow this shape", "fold_check": fc}
        except Exception as e:  # noqa  a check that cannot run is reported, not fatal
            rep.setdefault("warnings", []).append(f"fold check could not run: {type(e).__name__}: {e}"[:200])
    if not promote_now:
        rep["_tmp"] = str(tmp)
        return rep
    swap_in_rebuild(out, tmp, rep)
    return rep


def swap_in_rebuild(out: Path, tmp: Path, rep: dict):
    """Move a checked rebuild from out/_rebuild into the model folder."""
    if (out / "model.glb").is_file() and not (out / "highpoly.glb").exists():
        (out / "model.glb").replace(out / "highpoly.glb")
    (out / "textures").mkdir(exist_ok=True)
    for name in DERIVED:   # files of the previous game mesh (and edits made to it) that the new one may not produce
        f = out / name
        if f.is_dir():
            shutil.rmtree(f, ignore_errors=True)
        elif f.is_file():
            f.unlink()
    for f in tmp.rglob("*"):
        if f.is_file():
            dest = out / f.relative_to(tmp)
            dest.parent.mkdir(parents=True, exist_ok=True)
            f.replace(dest)
    shutil.rmtree(tmp, ignore_errors=True)
    for stray in ("base_color.png", "normal.png"):   # copies the OBJ exporter may leave next to model.obj
        if (out / stray).is_file():
            (out / stray).unlink()
    keep = {Path(t["file"]).name for t in rep.get("textures", [])}
    for f in (out / "textures").glob("*.png"):     # the high poly's maps live inside highpoly.glb; only the game maps stay here
        if f.name not in keep:
            f.unlink()


async def run_retopo3d(j: dict):
    """Rebuild an existing 3D model with new game-mesh options (polygon budget, texture size, normal map, colours)."""
    p = j["params"]
    out = C.MODELS3D / p["name"]
    if not (out / "report.json").is_file():
        raise RuntimeError("That 3D model no longer exists")
    faces = (int(p["faces"]) if p.get("faces") else blender.POLY_BUDGETS.get(str(p.get("budget") or quality_modes.get("budget")), 6000))
    meta = json.loads((out / "report.json").read_text(encoding="utf-8"))
    mats = meta.get("reference_materials")
    ref = next(iter(sorted(out.glob("reference.*"))), None)
    if mats is None and ref:   # models made before materials were listed: ask once and keep the answer with the model
        await emit(j, status="running", stage=0, progress=0.02, message="Demon is listing the materials in the reference picture")
        await gpu_prepare("llm")
        mats = await reference_materials(str(ref), (meta.get("analysis") or {}).get("object_type", ""))
    await gpu_prepare("3d")   # the bake runs on the GPU; no Demon model should sit on it
    await emit(j, status="running", stage=0, progress=0.05, message=f"3D Engine: rebuilding as clean quads (about {faces:,} faces) and baking the textures")
    rep = await retopo_into(out, faces, int(p.get("tex") or quality_modes.get("tex")), int(p.get("smooth", DEFAULT_SMOOTH)), bool(p.get("normal", True)), str(p.get("colors", "auto")), mats,
                            str(p.get("parts", "auto")), promote_now=False)
    if rep.get("error"):
        raise RuntimeError(rep["error"] + " (the current model was not changed)")
    tmp = Path(rep.pop("_tmp"))
    # the new mesh is checked BEFORE it replaces anything (until 19 Nov 2026 a failed rebuild had already overwritten the model)
    await emit(j, stage=1, progress=0.7, message="3D Engine: checking the rebuilt mesh before it replaces the current one")
    tver = await blender.verify(str(tmp / "model.glb")) if (tmp / "model.glb").is_file() else {}
    tprobs = final_check(tmp, tver, ((rep.get("final_geometry") or {}).get("source_dimensions_m")) or rep.get("dimensions_m"))
    if tprobs:
        import os
        dest = failed_root() / j["id"] / (out.name + "_rebuild")
        dest.parent.mkdir(parents=True, exist_ok=True)
        os.replace(tmp, dest)
        raise RuntimeError("The rebuilt mesh failed its check, so the current model was kept unchanged (the failed rebuild is in "
                           f"{dest}): " + "; ".join(tprobs))
    swap_in_rebuild(out, tmp, rep)
    log_line(j, "Rebuilt mesh passed its check and replaced the previous game mesh")
    check(j)
    await emit(j, stage=1, progress=0.78, message="Demon is naming the parts")
    await gpu_prepare("llm")
    rep = await name_parts_into(out, rep, (meta.get("analysis") or {}).get("object_type", ""))
    await emit(j, stage=1, progress=0.85, message="3D Engine: re-importing the exported GLB to verify it")
    ver = await blender.verify(str(out / "model.glb"))
    src_dims = ((rep.get("final_geometry") or {}).get("source_dimensions_m")) or rep.get("dimensions_m")
    probs = final_check(out, ver, src_dims)
    if probs:
        _mark_failed(out, probs)
        raise RuntimeError("The rebuilt model failed its final check: " + "; ".join(probs))
    if ver["vertices"] <= 0:
        raise RuntimeError("Verification failed: the rebuilt GLB has no geometry")
    meta = json.loads((out / "report.json").read_text(encoding="utf-8"))
    meta.update({"final_check": {"ok": True, "problems": [], "time": time.time()}, "retopo": rep, "topology": rep.get("topology"), "verify": ver, "textures": rep.get("textures", []), "reference_materials": mats,
                 "options": {k: p.get(k) for k in ("budget", "tex", "smooth", "normal", "colors", "parts")}})
    (out / "report.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    scaled = await scale_to_estimate(j, out)   # a rebuild starts again from the generator's scale
    if scaled and scaled.get("scaled"):
        ver = json.loads((out / "report.json").read_text(encoding="utf-8")).get("verify") or ver
    await finish(j, "done", result={"model": {"name": out.name, "topology": rep.get("topology"), "verify": ver}})


# ------------------------------------------------------------------ parts: names from the vision model, edits from the 3D page
EDIT_KEYS = ("parts", "part_edges", "uv_edges", "edges", "lods", "collision", "exports", "previews", "parts_sheet", "dimensions_m", "after",
             "glb_bytes", "root", "bbox_blender", "front_vertex_blender")


def parts_sheet_image(out: Path, sheet: dict) -> Image.Image | None:
    """Front and back pictures side by side on grey with every part's number where it is visible (what the vision model reads)."""
    from PIL import ImageDraw, ImageFont
    views = [v for v in (sheet or {}).get("views", []) if (out / v["file"]).is_file()]
    if not views:
        return None
    try:
        font = ImageFont.load_default(size=22)
    except TypeError:
        font = ImageFont.load_default()
    tiles = []
    for v in views:
        with Image.open(out / v["file"]) as im:
            im = im.convert("RGBA")
        bg = Image.new("RGBA", im.size, (64, 64, 64, 255))
        bg.alpha_composite(im)
        d = ImageDraw.Draw(bg)
        for lab in v["labels"]:
            x, y, t = lab["x"], lab["y"], str(lab["part"] + 1)
            d.ellipse([x - 15, y - 15, x + 15, y + 15], fill=(0, 0, 0, 230), outline=(255, 255, 255, 255), width=2)
            d.text((x, y), t, fill=(255, 255, 255, 255), font=font, anchor="mm")
        d.text((12, 10), v["view"], fill=(230, 230, 230, 255), font=font)
        tiles.append(bg)
    sheet_img = Image.new("RGB", (sum(t.width for t in tiles), max(t.height for t in tiles)), (64, 64, 64))
    x = 0
    for t in tiles:
        sheet_img.paste(t.convert("RGB"), (x, 0))
        x += t.width
    return sheet_img


async def name_parts(out: Path, rep: dict, what: str = "") -> dict:
    """Ask the vision model what each part is (from the numbered parts sheet and the reference) and how tall the real object is.
    Returns {"names": {part_object_name: "lid"}, "height_m": 0.6, "model": ...} or {"skipped": reason}."""
    parts = rep.get("parts") or []
    try:
        model = await routing.pick_name("vision")
    except routing.RoutingError as e:
        return {"skipped": str(e)}
    await routing.make_room(model)
    ref = next(iter(sorted(out.glob("reference.*"))), None)
    imgs = []
    if ref:
        with Image.open(ref) as im:
            im = im.convert("RGB")
            im.thumbnail((768, 768))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=90)
            imgs.append(base64.b64encode(buf.getvalue()).decode())
    sheet = parts_sheet_image(out, rep.get("parts_sheet")) if len(parts) > 1 else None
    if sheet is not None:
        sheet.save(out / "parts_sheet.png")
        buf = io.BytesIO()
        sheet.save(buf, "JPEG", quality=90)
        imgs.append(base64.b64encode(buf.getvalue()).decode())
        cols = (rep.get("parts_sheet") or {}).get("colours", [])
        legend = ", ".join(f"{i + 1} = {cols[i] if i < len(cols) else '?'}" for i in range(len(parts)))
        mats = sorted({p.get("material") for p in parts if p.get("material")})
        q = ("Image 1 is the reference picture of " + (what or "an object") + ". Image 2 shows the 3D model built from it, front view on the left and "
             "back view on the right; the model is split into parts, each painted one flat colour and marked with its number: " + legend + ". "
             "Name every numbered part the way a game artist would name it in a scene hierarchy (1 to 3 words, e.g. 'lid', 'front panel', 'lock', "
             "'left handle', 'base'), using the reference to know what it is; parts of one kind get a side or position ('left side panel'). "
             "If two numbers are really pieces of the same component, give them exactly the same name. "
             + (f"Also say which of these materials each part is made of: {', '.join(mats)}. " if mats else "")
             + "Also estimate the real-world height of the whole object in metres. "
             'Reply ONLY JSON like {"parts": {"1": {"name": "lid", "material": "wood planks"}, "2": {"name": "front panel", "material": "wood planks"}}, '
             '"height_m": 0.6}.')
    else:
        q = ("This is a picture of " + (what or "an object") + ". Estimate the real-world height of the object in metres. "
             'Reply ONLY JSON like {"height_m": 0.6}.')
    try:
        async with httpx.AsyncClient(timeout=300) as c:
            r = await c.post(f"{C.OLLAMA_URL}/api/chat", json={
                "model": model, "stream": False, "think": False, "format": "json", "keep_alive": "5m",
                "options": {"temperature": 0, "num_ctx": await routing.reuse_ctx(model, HELPER_CTX)},
                "messages": [{"role": "user", "content": q, "images": imgs}]})
        d = json.loads(r.json()["message"]["content"])
    except Exception as e:
        return {"skipped": f"naming failed: {type(e).__name__}"}
    names, materials = {}, {}
    known = {str(p.get("material")).lower(): p.get("material") for p in parts if p.get("material")}
    for k, v in (d.get("parts") or {}).items():
        try:
            i = int(str(k).strip().lstrip("#")) - 1
        except ValueError:
            continue
        nm = v.get("name") if isinstance(v, dict) else v
        if 0 <= i < len(parts) and isinstance(nm, str) and nm.strip() and len(nm) <= 60:
            names[parts[i]["name"]] = nm.strip()
        mat = v.get("material") if isinstance(v, dict) else None
        if 0 <= i < len(parts) and isinstance(mat, str) and mat.strip().lower() in known:
            materials[parts[i]["name"]] = known[mat.strip().lower()]
    h = d.get("height_m")
    try:
        h = round(float(h), 3) if h is not None and 0.005 <= float(h) <= 500 else None
    except (TypeError, ValueError):
        h = None
    return {"names": names, "materials": materials, "height_m": h, "model": model}


def naming_edits(parts: list[dict], info: dict) -> dict:
    """Edits that write the vision model's answer into the model: parts it named the same are merged where they touch (one component
    the colours split), every part gets its name and (where given) the material it said."""
    groups: dict[str, list[str]] = {}
    for p in parts:   # parts are largest first, so the merged part keeps the largest one's pivot and material
        n = info.get("names", {}).get(p["name"])
        if n:
            groups.setdefault(n.strip().lower(), []).append(p["name"])
    out = {"rename": info.get("names") or {}}
    if info.get("materials"):
        out["materials"] = info["materials"]
    merge = [g for g in groups.values() if len(g) > 1]
    if merge:
        out["merge_touching"] = merge
    return out


async def apply_edits(out: Path, edits: dict, keep_history: bool = True) -> dict:
    """Run the 3D Engine edit mode on out/model.blend in a temporary folder and move the new files in only when it succeeded.
    The previous model.blend + report.json are kept in history/ (the last 10) so an edit can be undone."""
    if not (out / "model.blend").is_file():
        raise RuntimeError("this model has no editable scene yet; rebuild it once (Modify > Rebuild) to get parts")
    hist = None
    if keep_history:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        hist, n = out / "history" / stamp, 1
        while hist.exists():
            hist, n = out / "history" / f"{stamp}_{n}", n + 1
        hist.mkdir(parents=True)
        shutil.copy2(out / "model.blend", hist / "model.blend")
        shutil.copy2(out / "report.json", hist / "report.json")
    tmp = out / "_edit"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        rep = await blender.edit(str(out / "model.blend"), str(tmp), edits, out.name)
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        if hist:
            shutil.rmtree(hist, ignore_errors=True)
        raise
    for f in tmp.rglob("*"):
        if f.is_file():
            dest = out / f.relative_to(tmp)
            dest.parent.mkdir(parents=True, exist_ok=True)
            f.replace(dest)
    shutil.rmtree(tmp, ignore_errors=True)
    for stray in ("base_color.png", "normal.png"):   # copies the OBJ exporter may leave next to model.obj
        if (out / stray).is_file():
            (out / stray).unlink()
    if (out / "history").is_dir():
        for old in sorted((out / "history").iterdir())[:-10]:
            shutil.rmtree(old, ignore_errors=True)
    return rep


async def name_parts_into(out: Path, rep: dict, what: str = "") -> dict:
    """Name the parts with the vision model and write the names into every export (a quick re-export, no re-bake)."""
    info = await name_parts(out, rep, what)
    rep["size_estimate"] = {"height_m": info.get("height_m"), "model": info.get("model")} if info.get("height_m") else None
    if info.get("skipped"):
        rep.setdefault("warnings", []).append("parts were not named: " + info["skipped"])
        return rep
    if info.get("names"):
        try:
            ed = await apply_edits(out, naming_edits(rep.get("parts") or [], info), keep_history=False)
            for k in EDIT_KEYS:
                if k in ed:
                    rep[k] = ed[k]
            merged = [a for a in ed.get("edits_applied", []) if a.startswith("merged")]
            rep.setdefault("actions", []).append(f"Demon named {len(info['names'])} parts from the reference picture ({info.get('model')})"
                                                 + (f"; {'; '.join(merged)}" if merged else ""))
        except Exception as e:
            rep.setdefault("warnings", []).append(f"part names could not be written: {e}")
    return rep


async def run_edit3d(j: dict):
    """Apply edits from the 3D page (rename / move / rotate / scale / pivots / real height / origin), or undo the last applied edit."""
    p = j["params"]
    out = C.MODELS3D / p["name"]
    if not (out / "report.json").is_file():
        raise RuntimeError("That 3D model no longer exists")
    if p.get("undo"):
        hist = sorted(x for x in (out / "history").iterdir() if x.is_dir()) if (out / "history").is_dir() else []
        if not hist:
            raise RuntimeError("there is no earlier version to go back to")
        last = hist[-1]
        await emit(j, status="running", stage=0, progress=0.05, message="Going back to the version before the last edit")
        shutil.copy2(last / "model.blend", out / "model.blend")
        meta = json.loads((last / "report.json").read_text(encoding="utf-8"))
        shutil.rmtree(last, ignore_errors=True)
        rep = await apply_edits(out, {}, keep_history=False)
        msg = "undid the last edit"
    elif p.get("reexport"):
        await emit(j, status="running", stage=0, progress=0.05, message="3D Engine: exporting every format from the scene you saved in Blender")
        rep = await apply_edits(out, {"reexport": True}, keep_history=False)
        meta = json.loads((out / "report.json").read_text(encoding="utf-8"))
        msg = "re-exported the scene saved in Blender" + (f" ({'; '.join(rep['warnings'][:3])})" if rep.get("warnings") else "")
    else:
        await emit(j, status="running", stage=0, progress=0.05, message="3D Engine: applying your edits and exporting every format")
        rep = await apply_edits(out, p.get("edits") or {})
        meta = json.loads((out / "report.json").read_text(encoding="utf-8"))
        msg = "; ".join(rep.get("edits_applied") or []) or "no change"
    check(j)
    await emit(j, stage=1, progress=0.85, message="3D Engine: re-importing the exported GLB to verify it")
    ver = await blender.verify(str(out / "model.glb"))
    if ver["vertices"] <= 0:
        raise RuntimeError("Verification failed: the edited GLB has no geometry")
    rt = meta.setdefault("retopo", {})
    for k in EDIT_KEYS:
        if k in rep:
            rt[k] = rep[k]
    if not p.get("undo"):
        rt["edit_log"] = (rt.get("edit_log") or [])[-29:] + [{"time": time.time(), "what": msg}]
    from . import studio
    if out.name in studio._blender:   # model.blend was rewritten: a Blender window opened earlier now shows an older version
        studio._blender[out.name]["mtime"] = (out / "model.blend").stat().st_mtime
        studio._blender[out.name]["stale"] = not p.get("reexport")
    meta["verify"] = ver
    (out / "report.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    await finish(j, "done", result={"model": {"name": out.name, "verify": ver, "edits": msg}})


# ------------------------------------------------------------------ prompt -> 3D (the "Prompt to 3D Engine model" button)
STAGES_P3D = ["Prompt design (Demon)", "Reference image (Davency)", "Image analysis (Demon)", "3D generation (Davency)",
              "Mesh processing (3D Engine)", "Game-ready quads + texture bake (3D Engine)", "Verification & export"]

VIEW_PHRASE = {"front": "straight front view at eye level (the camera faces the object's front, no top-down angle)",
               "three-quarter": "three-quarter front view"}
DESIGN_SYSTEM = (
    "You write prompts for a text-to-image model whose picture will be converted into a 3D model. Turn the user's instruction into ONE "
    "image prompt (max 90 words) for a SINGLE object: centred, the whole object fully visible with margin, {view}, "
    "plain light-grey seamless studio background, soft even lighting, no cast shadow on the background, no hands, text, props, "
    "or other objects, sharp focus, realistic materials with clear surface detail. Keep every detail the user asked for "
    "(colours, materials, style, parts). Reply with ONLY the prompt text.")
DESIGN_FALLBACK = ("{p}, single object, centred and fully visible, {view}, plain light grey seamless studio background, "
                   "soft even studio lighting, no shadow, sharp focus, highly detailed, realistic materials, product photography")


async def design_prompt(user_prompt: str, view: str = "three-quarter") -> dict:
    """Local Demon rewrites the instruction into a 3D-friendly image prompt; if no model can (or it fails), a fixed template is
    used and the result says so ("by": "template" plus the reason), so it is never mistaken for a model's work."""
    phrase = VIEW_PHRASE.get(view, VIEW_PHRASE["three-quarter"])
    fallback = {"prompt": DESIGN_FALLBACK.format(p=user_prompt.strip().rstrip("."), view=phrase), "by": "template"}
    try:
        model = await routing.pick_name("prompt")   # Prompt writing route
    except routing.RoutingError as e:
        return {**fallback, "why": str(e)}
    await routing.make_room(model)
    try:
        async with httpx.AsyncClient(timeout=240) as c:
            r = await c.post(f"{C.OLLAMA_URL}/api/chat", json={
                "model": model, "stream": False, "think": False, "keep_alive": "5m", "options": {"temperature": 0.4, "num_ctx": await routing.reuse_ctx(model, HELPER_CTX)},
                "messages": [{"role": "system", "content": DESIGN_SYSTEM.format(view=phrase)}, {"role": "user", "content": user_prompt}]})
        txt = r.json()["message"]["content"].strip().strip('"')
        if len(txt) > 20:
            return {"prompt": txt[:700], "by": model}
        return {**fallback, "why": f"{model} returned no usable prompt"}
    except Exception as e:
        return {**fallback, "why": f"{model} failed: {type(e).__name__}"}


async def pick_best(items: list[dict], user_prompt: str) -> tuple[int, list]:
    """Demon (vision) scores each candidate for 3D suitability; returns (best index, scores)."""
    try:
        model = await routing.pick_name("vision")
    except routing.RoutingError:
        return 0, []      # no scoring possible: the first candidate is used and no scores are shown
    await routing.make_room(model)
    scores = []
    for it in items:
        s = 5.0
        try:
            with Image.open(it["path"]) as im:
                im = im.convert("RGB")
                im.thumbnail((768, 768))
                buf = io.BytesIO()
                im.save(buf, "JPEG", quality=88)
            q = ("Rate this image 1-10 as the single reference picture for building a 3D model of: " + user_prompt +
                 ". Penalise cropped or cut-off objects, multiple objects, heavy shadows, busy backgrounds, and missing requested details. "
                 'Reply ONLY JSON like {"score": 7}.')
            async with httpx.AsyncClient(timeout=240) as c:
                r = await c.post(f"{C.OLLAMA_URL}/api/chat", json={
                    "model": model, "stream": False, "think": False, "format": "json", "keep_alive": "5m", "options": {"temperature": 0, "num_ctx": await routing.reuse_ctx(model, HELPER_CTX)},
                    "messages": [{"role": "user", "content": q, "images": [base64.b64encode(buf.getvalue()).decode()]}]})
            s = float(json.loads(r.json()["message"]["content"]).get("score", 5))
        except Exception:
            pass
        scores.append(s)
    best = max(range(len(items)), key=lambda i: scores[i]) if items else 0
    return best, scores


async def run_prompt3d(j: dict):
    p = j["params"]
    user_prompt = p["prompt"].strip()
    img_engine = comfy.pick("t2i")   # MiniMax H3 Image when installed (or chosen in Settings), else Z-Image Turbo
    for t in (img_engine, "3d"):
        miss = comfy.missing(t)
        if miss:
            return await finish(j, "error", result={"missing": miss}, error="Required model files are not installed")
    # ---- 1) Demon designs a 3D-friendly image prompt
    await emit(j, stage=0, progress=0.02, message="Demon is designing an image prompt for clean 3D reconstruction")
    await gpu_prepare("llm")
    check(j)
    multi = str(p.get("views", "auto")) == "multi"   # same rule as run_model3d: multi-view only when chosen
    design = await design_prompt(user_prompt, "front" if multi else "three-quarter")   # multi-view: the picture itself becomes the front view
    await emit(j, stage=0, progress=0.06, message=f"Prompt ready (written by {design['by']})" if design["by"] != "template"
               else f"Prompt ready (fixed template: {design.get('why', 'no model')})", result={"design": design})

    # ---- 2) ComfyUI renders candidate reference image(s)
    await emit(j, stage=1, progress=0.07, message="Preparing GPU for image generation")
    await ensure_comfy(j)
    await gpu_prepare("h3_image" if img_engine == "t2i_h3" else "t2i")
    check(j)
    n = max(1, min(3, int(p.get("candidates", 1))))
    out_dir = C.IMAGES / date.today().isoformat()
    out_dir.mkdir(parents=True, exist_ok=True)
    cands, seed0 = [], random.randint(0, 2**40)
    analysis, retried = None, False
    r = 0
    while r < n:
        async def prog(frac, msg, r=r):
            kw = {"stage": 1, "message": f"{msg} (candidate {r + 1}/{n})" if n > 1 else msg}
            if frac is not None:
                kw["progress"] = 0.07 + 0.13 * (r + frac) / n
            await emit(j, **kw)
        # enhance off: Demon's prompt is already written for 3D (one centred object, plain background); an enhancer would add scenery
        res = await comfy.run_workflow(img_engine, {"prompt": design["prompt"], "aspect": "1:1", "count": 1, "enhance": False}, seed0 + r, None, f"p3d_{int(time.time())}_{r}", prog, cancelled=lambda: j["cancel"])
        f = next((x for x in res["files"] if x["path"].lower().endswith((".png", ".jpg", ".jpeg", ".webp"))), None)
        if not f:
            raise RuntimeError("Davency produced no reference image")
        dst = out_dir / f"t2i_{int(time.time() * 1000)}_{Path(f['path']).name}"
        shutil.copyfile(f["path"], dst)
        w, h = _dims(dst)
        a = db.add_asset("image", dst, mime_of(str(dst)), {"prompt": design["prompt"], "seed": seed0 + r, "mode": "t2i", "engine": img_engine, "width": w, "height": h, "for": "prompt3d"})
        cands.append({"type": "image", "asset_id": a["id"], "url": f"/api/assets/{a['id']}/file", "seed": seed0 + r, "width": w, "height": h,
                      "path": str(dst), "prompt": design["prompt"]})
        r += 1
        if r == n:   # all candidates drawn: pick, then check the picture before it becomes a 3D model
            best, scores = 0, []
            if n > 1:
                await emit(j, stage=1, progress=0.21, message="Demon is choosing the best reference image")
                await gpu_prepare("llm")
                check(j)
                best, scores = await pick_best(cands, user_prompt)
            await emit(j, stage=1, progress=0.215, message="Demon is checking the picture (one whole object, plain background, camera angle)")
            await gpu_prepare("llm")
            analysis = await analyse_image(cands[best]["path"], user_prompt)
            bad = [x for x in reference_problems(analysis) if x.startswith(("more than one", "part of the object"))]
            if bad and not retried:   # one more try with a new seed; the second picture is used either way, its problems are reported
                retried = True
                await emit(j, stage=1, progress=0.215, message=f"Redrawing the picture: {'; '.join(bad)}")
                await gpu_prepare("h3_image" if img_engine == "t2i_h3" else "t2i")
                n += 1
    ref = cands[best]
    await emit(j, stage=1, progress=0.22, message="Reference image ready" + (f" (picked {best + 1} of {n})" if n > 1 else ""),
               result={"design": design, "reference": ref, "candidates": cands, "scores": scores})

    # ---- 3-6) shared tail: analysis -> ComfyUI 3D -> Blender -> verify
    j["params"] = {**p, "asset_id": ref["asset_id"], "design": {**design, "scores": scores, "picked": best, "candidates": n, "redrawn": retried},
                   "_ref_item": ref, "prompt": user_prompt, "_analysis": analysis}
    await run_model3d(j, off=2, base=0.22)

# ------------------------------------------------------------------ video pipeline (Wan 2.2 TI2V 5B)
async def run_video(j: dict):
    p = j["params"]
    engine = comfy.pick("video")   # MiniMax H3 (with sound) when installed, else Wan 2.2 5B
    miss = comfy.missing(engine)
    if miss:
        return await finish(j, "error", result={"missing": miss}, error="Required video model files are not installed")
    await emit(j, stage=0, progress=0.02, message="Preparing GPU (unloading Demon from VRAM)")
    await ensure_comfy(j)
    await gpu_prepare("h3_video" if engine == "video_h3" else "video")
    check(j)
    img_name = None
    if p.get("asset_id"):
        ref = db.get_asset(p["asset_id"])
        if not ref or not Path(ref["path"]).is_file():
            raise RuntimeError("The start image is no longer available")
        img_name = comfy.stage_input(ref["path"])
    seed = int(p["seed"]) if p.get("seed") not in (None, "", -1) else random.randint(0, 2**40)
    tag = f"vid_{int(time.time())}"

    async def prog(frac, msg):
        kw = {"stage": 1, "message": msg}
        if frac is not None:
            kw["progress"] = 0.06 + 0.86 * frac
        await emit(j, **kw)

    await emit(j, stage=1, progress=0.06, message=f"Submitting the {comfy.ENGINE_NAMES.get(engine, engine)} workflow to Davency")
    res = await comfy.run_workflow(engine, p, seed, img_name, tag, prog, timeout=3600, cancelled=lambda: j["cancel"])
    await emit(j, stage=2, progress=0.94, message="Saving video")
    vid = next((f for f in res["files"] if f["path"].lower().endswith((".mp4", ".webm", ".mov", ".mkv"))), None)
    if not vid:
        raise RuntimeError("Davency finished but produced no video file")
    out_dir = C.VIDEOS / date.today().isoformat()
    out_dir.mkdir(parents=True, exist_ok=True)
    src = Path(vid["path"])
    dst = out_dir / f"video_{int(time.time() * 1000)}_{src.name}"
    shutil.copyfile(src, dst)
    w, h = p.get("_size", (None, None))
    frames = p.get("_frames")
    fps = int(p.get("fps", 24))
    meta = {"prompt": p["prompt"], "seed": seed, "mode": "i2v" if img_name else "t2v", "engine": comfy.ENGINE_NAMES.get(engine, engine), "width": w, "height": h, "fps": fps,
            "frames": frames, "duration": round(frames / fps, 1) if frames else None, "seconds": res["seconds"], "max": bool(C.get_settings().get("max_mode"))}
    a = db.add_asset("video", dst, mime_of(str(dst)), meta)
    item = {"type": "video", "asset_id": a["id"], "url": f"/api/assets/{a['id']}/file", "path": str(dst), "seed": seed, "width": w,
            "height": h, "prompt": p["prompt"], "fps": fps, "duration": meta["duration"]}
    await finish(j, "done", result={"media": [item]})
