"""Optional Tripo cloud provider (API v3, docs/pipeline/GODSEYE_TRIPO_RESEARCH.md). Off by default; God's Eye never needs it.

- The API key is DPAPI-encrypted in the secret store (name "tripo_api_key"); it is never returned to the browser or written to a log.
- Refused in local-only mode, and when switched off in Settings (pipeline.tripo_enabled).
- Runs as a God's Eye job (kind "tripo3d"), so it shows in the Task Manager and survives a restart: the remote task id is saved in
  the job's params before polling, and a retry polls the same task instead of paying for a new one.
- Mesh-first: texture and PBR are switched off in every request (the texture stage is separate).
- Output URLs expire 5 minutes after success, so the files are downloaded at once and kept locally.

Requests as documented (developers.tripo3d.com, read 22 Nov 2026): POST /files (multipart "file") -> data.file_token;
POST /generation/image-to-model {"input": <file_token>, "model": ...}; POST /generation/multiview-to-model {"inputs": [{"front": token},
...]}; GET /tasks/{id} -> data.status (queued, running, success, failed, cancelled; legacy banned, expired), progress, output.model_url,
output.rendered_image_url, credits_consumed, error_code, error_message.
"""
from __future__ import annotations

import asyncio
import time
from pathlib import Path

import httpx

from .. import config as C, db, jobs
from ..aimanager import secretstore

BASE = "https://openapi.tripo3d.com/v3"
SECRET = "tripo_api_key"
HD_MODEL = "v3.1-20260211"
SMART_MODEL = "P2-20260801"
POLL_S = 2.0
TIMEOUT_S = 1800
TERMINAL_BAD = {"failed", "cancelled", "banned", "expired"}
STAGES = ["Upload pictures (Tripo)", "Generate (Tripo cloud)", "Download result"]
TRANSPORT: httpx.AsyncBaseTransport | None = None     # tests put a fake transport here; nothing is ever sent to Tripo from tests


def status() -> dict:
    from ..aimanager import providers as P
    enabled = bool((C.get_settings().get("pipeline") or {}).get("tripo_enabled"))
    has_key = secretstore.has(SECRET)
    local_only = bool(P.settings()["local_only"])
    reason = ("local-only mode is on (Settings > AI Agent Manager), so no cloud provider runs" if local_only else
              "the Tripo provider is switched off (it is off by default)" if not enabled else
              "no Tripo API key is saved" if not has_key else "")
    return {"enabled": enabled, "has_key": has_key, "local_only": local_only, "available": not reason, "reason": reason}


def configure(enabled: bool | None = None, key: str | None = None, remove_key: bool = False) -> dict:
    if key:
        secretstore.save(SECRET, key)
    if remove_key:
        secretstore.delete(SECRET)
    if enabled is not None:
        cur = dict(C.get_settings().get("pipeline") or {})
        cur["tripo_enabled"] = bool(enabled)
        C.save_settings({"pipeline": cur})
    return status()


class TripoError(RuntimeError):
    pass


def _client() -> httpx.AsyncClient:
    key = secretstore.get(SECRET)
    if not key:
        raise TripoError("no Tripo API key is saved")
    return httpx.AsyncClient(base_url=BASE, headers={"Authorization": f"Bearer {key}"}, timeout=120, transport=TRANSPORT)


async def _call(c: httpx.AsyncClient, method: str, url: str, **kw) -> dict:
    """One API call with the documented retry rule: back off on 429 / 5xx (up to 5 times), never retry other 4xx."""
    delay = 2.0
    for attempt in range(6):
        r = await c.request(method, url, **kw)
        if r.status_code == 429 or r.status_code >= 500:
            if attempt == 5:
                break
            await asyncio.sleep(float(r.headers.get("Retry-After") or delay))
            delay = min(delay * 2, 30)
            continue
        try:
            body = r.json()
        except ValueError:
            raise TripoError(f"Tripo answered HTTP {r.status_code} without JSON")
        if r.status_code >= 400 or body.get("code", 0) != 0:
            raise TripoError(f"Tripo error {body.get('code')} (HTTP {r.status_code}): {body.get('message') or ''} {body.get('suggestion') or ''}".strip())
        return body.get("data") or {}
    raise TripoError(f"Tripo kept answering HTTP {r.status_code} after 5 retries")


async def run_job(j: dict):
    """Job runner (kind "tripo3d"). params: pictures {view: path}, model, options, tripo_task (the checkpoint; no leading underscore,
    because jobs.retry keeps only plain params)."""
    p = j["params"]
    out = C.CACHE_DIR / "tripo" / j["id"]
    out.mkdir(parents=True, exist_ok=True)
    async with _client() as c:
        task = p.get("tripo_task")
        if not task:
            await jobs.emit(j, stage=0, progress=0.02, message="Uploading the picture(s) to Tripo")
            tokens = {}
            for view, path in (p.get("pictures") or {}).items():
                with open(path, "rb") as f:
                    d = await _call(c, "POST", "/files", files={"file": (Path(path).name, f, jobs.mime_of(path))})
                tokens[view] = d["file_token"]
            body = {"model": p["model"], "texture": False, "pbr": False, **(p.get("options") or {})}
            if len(tokens) > 1:
                body["inputs"] = [{v: t} for v, t in tokens.items()]
                d = await _call(c, "POST", "/generation/multiview-to-model", json=body)
            else:
                body["input"] = tokens.get("front") or next(iter(tokens.values()))
                d = await _call(c, "POST", "/generation/image-to-model", json=body)
            task = d["task_id"]
            p["tripo_task"], p["tripo_request"] = task, {k: v for k, v in body.items() if k not in ("input", "inputs")}
            db.save_job(j)                                       # checkpoint: a retry polls this task instead of paying again
            jobs.log_line(j, f"Tripo task {task} created ({p['model']}, views {', '.join(tokens)})")
        else:
            jobs.log_line(j, f"Continuing Tripo task {task} (no new request, no new credits)")
        t0 = time.time()
        while True:
            jobs.check(j)
            d = await _call(c, "GET", f"/tasks/{task}")
            st = d.get("status")
            if st == "success":
                break
            if st in TERMINAL_BAD:
                raise TripoError(f"Tripo task {task} {st}: {d.get('error_code') or ''} {d.get('error_message') or ''}".strip())
            await jobs.emit(j, stage=1, progress=0.05 + 0.85 * (float(d.get("progress") or 0) / 100), message=f"Tripo: {st} {d.get('progress') or 0}%")
            if time.time() - t0 > TIMEOUT_S:
                raise TripoError(f"Tripo task {task} did not finish within {TIMEOUT_S // 60} minutes (it is still {st}); retry polls it again")
            await asyncio.sleep(POLL_S)
        await jobs.emit(j, stage=2, progress=0.92, message="Downloading the result (Tripo links expire after 5 minutes)")
        o = d.get("output") or {}
        files = {}
        for role, url in (("mesh", o.get("model_url")), ("preview", o.get("rendered_image_url"))):
            if not url:
                continue
            ext = Path(httpx.URL(url).path).suffix or (".glb" if role == "mesh" else ".png")
            async with httpx.AsyncClient(timeout=300, transport=TRANSPORT) as dl:
                r = await dl.get(url)
                r.raise_for_status()
            f = out / f"{role}{ext}"
            f.write_bytes(r.content)
            files[role] = str(f)
        if "mesh" not in files:
            raise TripoError(f"Tripo task {task} succeeded but returned no model_url")
    await jobs.finish(j, "done", result={"tripo": {"task_id": task, "model": p["model"], "credits_consumed": d.get("credits_consumed"),
                                                  "request": p.get("tripo_request")}, "files": files})


async def _poll(c: httpx.AsyncClient, j: dict, task: str, lo: float, hi: float) -> dict:
    t0 = time.time()
    while True:
        jobs.check(j)
        d = await _call(c, "GET", f"/tasks/{task}")
        st = d.get("status")
        if st == "success":
            return d
        if st in TERMINAL_BAD:
            raise TripoError(f"Tripo task {task} {st}: {d.get('error_code') or ''} {d.get('error_message') or ''}".strip())
        await jobs.emit(j, progress=lo + (hi - lo) * (float(d.get("progress") or 0) / 100), message=f"Tripo: {st} {d.get('progress') or 0}%")
        if time.time() - t0 > TIMEOUT_S:
            raise TripoError(f"Tripo task {task} did not finish within {TIMEOUT_S // 60} minutes (it is still {st}); retry polls it again")
        await asyncio.sleep(POLL_S)


async def _download(url: str, stem: Path, default_ext: str) -> Path:
    ext = Path(httpx.URL(url).path).suffix or default_ext
    async with httpx.AsyncClient(timeout=300, transport=TRANSPORT) as dl:
        r = await dl.get(url)
        r.raise_for_status()
    f = stem.with_suffix(ext)
    f.write_bytes(r.content)
    return f


async def texture_task(j: dict, mesh: Path, body: dict, prompt: str, picture: Path | None, out: Path, resume: str | None = None) -> dict:
    """Texture an uploaded mesh with Tripo (POST /v3/models/texture; docs read 23 Nov 2026): upload the mesh (POST /files, field "file"),
    give its file_token as "input", and texture_prompt = {"text": ...} or {"image": {"file_token": ...}} (the reference picture, uploaded
    the same way). The task id is saved in the job's params (tripo_task) before polling, so a retry polls the same task (resume) instead
    of paying for a new one. Returns {"mesh": local path of Tripo's textured model, "tripo": {...}}. Tripo's mesh is used only as the
    colour source of a bake onto the approved UVs."""
    out.mkdir(parents=True, exist_ok=True)
    async with _client() as c:
        task = resume
        if not task:
            await jobs.emit(j, progress=0.03, message="Uploading the mesh to Tripo (remote processing, uses Tripo credits)")
            with open(mesh, "rb") as f:
                d = await _call(c, "POST", "/files", files={"file": (Path(mesh).name, f, "model/gltf-binary")})
            req = {**body, "input": d["file_token"]}
            if prompt:
                req["texture_prompt"] = {"text": prompt}
            else:
                with open(picture, "rb") as f:
                    d = await _call(c, "POST", "/files", files={"file": (Path(picture).name, f, jobs.mime_of(str(picture)))})
                req["texture_prompt"] = {"image": {"file_token": d["file_token"]}}
            d = await _call(c, "POST", "/models/texture", json=req)
            task = d["task_id"]
            j["params"]["tripo_task"] = task
            j["params"]["tripo_request"] = {k: v for k, v in req.items() if k != "input"}
            db.save_job(j)                                       # checkpoint: a retry polls this task instead of paying again
            jobs.log_line(j, f"Tripo texture task {task} created ({body.get('model')}, {body.get('texture_quality')}, "
                             f"{'prompt' if prompt else 'reference picture'})")
        else:
            jobs.log_line(j, f"Continuing Tripo texture task {task} (no new request, no new credits)")
        d = await _poll(c, j, task, 0.1, 0.75)
    await jobs.emit(j, progress=0.78, message="Downloading Tripo's textured model (its links expire after 5 minutes)")
    o = d.get("output") or {}
    if not o.get("model_url"):
        raise TripoError(f"Tripo texture task {task} succeeded but returned no model_url")
    got = await _download(o["model_url"], out / "tripo_textured", ".glb")
    if o.get("rendered_image_url"):
        try:
            await _download(o["rendered_image_url"], out / "tripo_preview", ".png")
        except httpx.HTTPError:
            pass
    return {"mesh": str(got), "tripo": {"task_id": task, "model": body.get("model"), "credits_consumed": d.get("credits_consumed"),
                                        "request": j["params"].get("tripo_request")}}


def _checkpoint(j: dict, task: str, what: str, request: dict):
    j["params"]["tripo_task"] = task
    j["params"]["tripo_request"] = request
    db.save_job(j)                                           # a retry polls this task instead of paying again
    jobs.log_line(j, f"Tripo {what} task {task} created")


async def rig_task(j: dict, mesh: Path, opts: dict, out: Path, resume: str | None = None) -> dict:
    """Rig an uploaded mesh with Tripo (docs read 23 Nov 2026): POST /v3/animations/rig-check {"input": file_token} -> output.riggable,
    output.rig_type (free in the docs' example); then POST /v3/animations/rig {"input", "model", "rig_type", "spec", "out_format": "glb"}
    -> output.model_url. Only the rig task is checkpointed (rig-check costs nothing). opts: model, spec, rig_type (default: rig-check's)."""
    out.mkdir(parents=True, exist_ok=True)
    check = None
    async with _client() as c:
        task = resume
        if not task:
            await jobs.emit(j, progress=0.03, message="Uploading the model to Tripo (remote processing, uses Tripo credits)")
            with open(mesh, "rb") as f:
                tok = (await _call(c, "POST", "/files", files={"file": (Path(mesh).name, f, "model/gltf-binary")}))["file_token"]
            ct = (await _call(c, "POST", "/animations/rig-check", json={"input": tok}))["task_id"]
            check = (await _poll(c, j, ct, 0.05, 0.2)).get("output") or {}
            if not check.get("riggable"):
                raise TripoError(f"Tripo's rig check says this model cannot be rigged (rig type {check.get('rig_type')})")
            req = {"input": tok, "model": opts.get("model") or "v3.0-20260909", "rig_type": opts.get("rig_type") or check.get("rig_type") or "biped",
                   "out_format": "glb"}
            if req["rig_type"] == "biped":
                req["spec"] = opts.get("spec") or "mixamo"
            task = (await _call(c, "POST", "/animations/rig", json=req))["task_id"]
            _checkpoint(j, task, "rig", {k: v for k, v in req.items() if k != "input"} | {"rig_check": check, "rig_check_task": ct})
        else:
            jobs.log_line(j, f"Continuing Tripo rig task {task} (no new request, no new credits)")
        d = await _poll(c, j, task, 0.25, 0.7)
    url = (d.get("output") or {}).get("model_url")
    if not url:
        raise TripoError(f"Tripo rig task {task} succeeded but returned no model_url")
    got = await _download(url, out / "tripo_rigged", ".glb")
    req = j["params"].get("tripo_request") or {}
    return {"mesh": str(got), "tripo": {"task_id": task, "model": req.get("model"), "rig_type": req.get("rig_type"), "spec": req.get("spec"),
                                        "rig_check": req.get("rig_check"), "credits_consumed": d.get("credits_consumed")}}


async def retarget_task(j: dict, rig_task_id: str, body: dict, out: Path, resume: str | None = None) -> dict:
    """Tripo animation presets onto a Tripo rig task: POST /v3/animations/retarget {"input": rig task id, "animations": [<= 5 presets],
    "out_format", "animate_in_place"} -> output.model_url (docs read 23 Nov 2026; only a Tripo rig task is accepted as input)."""
    out.mkdir(parents=True, exist_ok=True)
    async with _client() as c:
        task = resume
        if not task:
            await jobs.emit(j, progress=0.05, message=f"Tripo retarget: {', '.join(body.get('animations') or [])} (uses Tripo credits)")
            req = {"input": rig_task_id, **body}
            task = (await _call(c, "POST", "/animations/retarget", json=req))["task_id"]
            _checkpoint(j, task, "retarget", req)
        d = await _poll(c, j, task, 0.1, 0.7)
    url = (d.get("output") or {}).get("model_url")
    if not url:
        raise TripoError(f"Tripo retarget task {task} succeeded but returned no model_url")
    got = await _download(url, out / "tripo_animated", ".glb")
    return {"mesh": str(got), "tripo": {"task_id": task, "rig_task": rig_task_id, "animations": body.get("animations"),
                                        "credits_consumed": d.get("credits_consumed")}}


jobs.EXTRA_RUNNERS["tripo3d"] = run_job
