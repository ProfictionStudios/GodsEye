"""CAD Studio routes: /api/cad/*."""
from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import kernel as K, projects as PR, service as SV, spec as S

router = APIRouter(prefix="/api/cad")


def _proj(pid: str) -> dict:
    try:
        return PR.load(pid)
    except (FileNotFoundError, ValueError) as e:
        raise HTTPException(404, str(e))


def _err(e: Exception):
    raise HTTPException(400, f"{type(e).__name__}: {e}" if not isinstance(e, (S.SpecError, ValueError)) else str(e))


@router.get("/status")
def status():
    return K.status()


@router.get("/projects")
def projects():
    return {"projects": PR.list_projects()}


@router.post("/projects")
async def create(prompt: str = Form(""), name: str = Form(""), units: str = Form("mm"), agent: str = Form("auto"),
                 compile: bool = Form(True), files: list[UploadFile] = File(default=[])):
    if not prompt.strip() and not files:
        raise HTTPException(400, "describe the object or upload a reference image")
    with tempfile.TemporaryDirectory(prefix="ge_cadup_") as d:
        paths = []
        for i, f in enumerate(files[:8]):
            if not (f.content_type or "").startswith("image/"):
                raise HTTPException(400, f"{f.filename}: only images are accepted as references")
            p = Path(d) / f"up{i}{Path(f.filename or 'x.png').suffix or '.png'}"
            p.write_bytes(await f.read())
            paths.append(p)
        proj = PR.create(name, prompt.strip(), paths, units if units in S.UNITS else "mm", agent)
    if compile:
        try:
            dr = await SV.compile_spec(proj["prompt"] or "Recreate the object in the reference images.", PR.ref_paths(proj), agent, proj["units"])
            proj["draft"] = dr
            PR.save(proj)
            PR.remember(proj, "decision", "design specification drafted by " + dr["agent"], {"questions": dr["questions"], "estimated": dr["estimated"]})
        except Exception as e:  # noqa: the project exists; the user can retry or write the spec by hand
            proj["draft"] = {"error": f"{type(e).__name__}: {e}"[:600]}
            PR.save(proj)
    return proj


@router.get("/projects/{pid}")
def get(pid: str):
    p = _proj(pid)
    cur = None
    if p.get("current"):
        vd = PR.version_dir(p, p["current"])
        cur = {"n": p["current"], "spec": json.loads((vd / "spec.json").read_text(encoding="utf-8")),
               "result": json.loads((vd / "result.json").read_text(encoding="utf-8"))}
    return {**p, "current_version": cur}


@router.get("/projects/{pid}/versions/{n}")
def version(pid: str, n: int):
    p = _proj(pid)
    vd = PR.version_dir(p, n)
    if not (vd / "spec.json").is_file():
        raise HTTPException(404, "no such version")
    return {"n": n, "spec": json.loads((vd / "spec.json").read_text(encoding="utf-8")),
            "result": json.loads((vd / "result.json").read_text(encoding="utf-8")) if (vd / "result.json").is_file() else None}


@router.get("/projects/{pid}/versions/{n}/view")
def view(pid: str, n: int):
    p = _proj(pid)
    f = PR.version_dir(p, n) / "view.json"
    if not f.is_file():
        raise HTTPException(404, "no view for this version")
    return FileResponse(f, media_type="application/json")


@router.get("/projects/{pid}/refs/{name}")
def ref(pid: str, name: str):
    p = _proj(pid)
    if name not in (p.get("images") or []):
        raise HTTPException(404, "no such image")
    return FileResponse(PR._dir(pid) / "refs" / name)


class Compile(BaseModel):
    prompt: str | None = None
    agent: str | None = None


@router.post("/projects/{pid}/compile")
async def recompile(pid: str, b: Compile):
    p = _proj(pid)
    if b.prompt is not None:
        p["prompt"] = b.prompt
    if b.agent:
        p["agent"] = b.agent
    try:
        p["draft"] = await SV.compile_spec(p["prompt"], PR.ref_paths(p), p.get("agent") or "auto", p.get("units", "mm"))
    except Exception as e:  # noqa
        p["draft"] = {"error": f"{type(e).__name__}: {e}"[:600]}
    PR.save(p)
    return p


class Draft(BaseModel):
    spec: dict


@router.put("/projects/{pid}/draft")
def put_draft(pid: str, b: Draft):
    p = _proj(pid)
    try:
        sp = S.normalise(b.spec)
    except S.SpecError as e:
        raise HTTPException(400, str(e))
    p["draft"] = {**(p.get("draft") or {}), "spec": sp, "edited_by_user": True}
    PR.save(p)
    return p


class Gen(BaseModel):
    spec: dict | None = None
    note: str = "generated from the specification"


@router.post("/projects/{pid}/generate")
async def gen(pid: str, b: Gen):
    p = _proj(pid)
    sp = b.spec or (p.get("draft") or {}).get("spec")
    if not sp:
        raise HTTPException(400, "no specification to build")
    try:
        return await asyncio.to_thread(SV.generate, p, sp, b.note, "user")
    except Exception as e:  # noqa
        _err(e)


class Params(BaseModel):
    values: dict[str, float]
    units: str = "mm"


@router.post("/projects/{pid}/params")
async def params(pid: str, b: Params):
    p = _proj(pid)
    try:
        return await asyncio.to_thread(SV.change_params, p, b.values, b.units)
    except Exception as e:  # noqa
        _err(e)


class Edit(BaseModel):
    instruction: str
    agent: str | None = None
    version: int | None = None


@router.post("/projects/{pid}/edit")
async def edit(pid: str, b: Edit):
    p = _proj(pid)
    try:
        return await SV.edit(p, b.instruction, b.agent or p.get("agent") or "auto", b.version)
    except Exception as e:  # noqa
        _err(e)


class Restore(BaseModel):
    n: int


@router.post("/projects/{pid}/restore")
def restore(pid: str, b: Restore):
    p = _proj(pid)
    v = next((x for x in p["versions"] if x["n"] == b.n), None)
    if not v or v.get("errors") or not v.get("closed_solids"):
        raise HTTPException(400, "only a version whose components are all valid closed solids can become current")
    p["current"] = b.n
    PR.save(p)
    PR.remember(p, "restore", f"back to v{b.n}")
    return p


@router.post("/projects/{pid}/export")
async def export(pid: str, settings: dict):
    p = _proj(pid)
    try:
        return await asyncio.to_thread(SV.export, p, settings)
    except Exception as e:  # noqa
        _err(e)


@router.get("/projects/{pid}/exports/{stamp}/{name}")
def export_file(pid: str, stamp: str, name: str):
    p = _proj(pid)
    f = (PR._dir(pid) / "exports" / stamp / name).resolve()
    if PR._dir(pid).resolve() not in f.parents or not f.is_file():
        raise HTTPException(404, "no such file")
    return FileResponse(f, filename=name)


@router.post("/projects/{pid}/reveal")
def reveal(pid: str):
    import subprocess
    p = _proj(pid)
    subprocess.Popen(["explorer", str(PR._dir(pid))])
    return {"ok": True}


@router.delete("/projects/{pid}")
def remove(pid: str):
    _proj(pid)
    PR.delete(pid)
    return {"ok": True}
