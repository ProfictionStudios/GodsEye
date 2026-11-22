"""Providers: who does a stage's work. One small interface per stage; the runner never switches provider on its own.

available() says whether the provider can run here and, if not, why. run() either returns outputs at once or the id of a God's Eye
job (long GPU work runs as an ordinary job in the queue; the runner collects its result when the job ends, also after a restart).
A stage without a local provider yet has an Unbuilt one that blocks honestly instead of showing a result.
"""
from __future__ import annotations

import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from .. import db
from . import store, validators
from .stages import STAGES


@dataclass
class Output:
    kind: str
    files: list[dict]
    model: str = ""
    settings: dict = field(default_factory=dict)
    prompt: str = ""
    summary: str = ""
    parent_id: str | None = None


@dataclass
class Result:
    outputs: list[Output] = field(default_factory=list)
    job_id: str | None = None
    report: dict | None = None      # a measurement report about the input (inspection)
    note: str = ""


@dataclass
class RunContext:
    project: dict
    spec: dict
    run: dict
    inputs: list[dict]
    settings: dict


class Provider:
    key = ""
    stage = ""
    title = ""
    local = True

    def available(self) -> dict:
        return {"ok": True, "reason": ""}

    def describe(self) -> dict:
        a = self.available()
        return {"key": self.key, "stage": self.stage, "title": self.title, "local": self.local, "available": a["ok"], "reason": a["reason"]}

    async def run(self, ctx: RunContext) -> Result:
        raise NotImplementedError

    async def collect(self, ctx: RunContext, job: dict) -> Result:
        raise RuntimeError(f"{self.title} does not run as a job")


class Unbuilt(Provider):
    def __init__(self, stage: str):
        self.stage, self.key = stage, f"unbuilt_{stage}"
        self.title = f"{STAGES[stage].title} (not built yet)"

    def available(self) -> dict:
        return {"ok": False, "reason": f"no provider for {STAGES[self.stage].title} yet: it is built in Batch {STAGES[self.stage].batch} "
                                       "(docs/pipeline/GODSEYE_PIPELINE_ARCHITECTURE.md)"}


class LocalReference(Provider):
    """Copies the picture in as an untouchable original and builds the picture the generator gets: one subject, the largest one,
    when the picture holds several separate subjects (settings: asset_id, isolate = auto | off)."""
    key, stage, title = "local_reference", "reference", "Reference picture (local: BiRefNet / background colour)"

    async def run(self, ctx: RunContext) -> Result:
        from .. import comfy, services, subjects
        aid = ctx.settings.get("asset_id")
        a = db.get_asset(aid) if aid else None
        if not a or not Path(a["path"]).is_file():
            raise ValueError("settings.asset_id must name an uploaded or generated picture that still exists")
        src = a["path"]
        files = [{"src": src, "role": "original", "name": "original" + Path(src).suffix.lower()}]
        isolate = ctx.settings.get("isolate", "auto") != "off"
        found, mask = {"count": 1, "subjects": [], "method": "not checked"}, None
        if isolate:
            try:
                if (await services.comfy_status(deep=False))["state"] == "connected":
                    [mask] = await comfy.foreground_masks([comfy.stage_input(src)], f"pipe_{ctx.run['id']}")
            except Exception:  # noqa  the background colour is used instead
                mask = None
            found = subjects.find_subjects(src, mask)
        if isolate and found["count"] >= 2:
            tmp = Path(tempfile.mkdtemp(prefix="ge_ref_")) / "picture.png"
            subjects.crop_subject(src, found["subjects"][0]["box"], str(tmp))
            files.append({"src": str(tmp), "role": "picture", "name": "picture.png"})
            summary = (f"The picture held {found['count']} separate subjects ({found['method']}); the largest "
                       f"({found['subjects'][0]['share']:.0%} of the subject area) was cut out. The original is kept unchanged.")
        else:
            files.append({"src": src, "role": "picture", "name": "picture" + Path(src).suffix.lower()})
            summary = "The picture is used as uploaded" + ("" if isolate else " (subject isolation switched off)") + "."
        return Result(outputs=[Output("reference", files, model=found["method"],
                                      settings={"asset_id": aid, "isolate": "auto" if isolate else "off", "subjects": found}, summary=summary)])


class LocalHDMesh(Provider):
    """The installed image-to-3D generator, as a God's Eye job in Generate only mode: the generator's mesh is kept exactly as made.
    settings: views = auto | single | multi."""
    key, stage, title = "local_hd", "hd_mesh", "Davency image-to-3D (TRELLIS.2 + Pixal3D; Hunyuan3D 2.0 multi-view)"

    def available(self) -> dict:
        from .. import comfy
        miss = comfy.missing("3d")
        return {"ok": not miss, "reason": "missing model files: " + ", ".join(m["file"] for m in miss) if miss else ""}

    async def run(self, ctx: RunContext) -> Result:
        from .. import jobs
        if ctx.settings.get("_retry_job"):
            old = db.get_job(ctx.settings["_retry_job"])
            if old and old.get("status") in ("error", "cancelled", "interrupted"):
                j = jobs.retry(old["id"])            # continues from the job's checkpoint (no new generation when the mesh exists)
                await jobs.enqueue(j)
                return Result(job_id=j["id"], note=f"retry of job {old['id']}")
        ref = ctx.inputs[0]
        pic = store.file_path(ref, "picture")
        a = db.add_asset("upload", pic, jobs.mime_of(str(pic)), {"name": pic.name, "pipeline_version": ref["id"]})
        name = jobs.slug(f"{ctx.project['name']}_hd")
        j = jobs.new_job("model3d", {"asset_id": a["id"], "name": name, "raw_only": True, "retopo": False, "smooth": 0,
                                     "views": ctx.settings.get("views", "auto"), "isolate": "off", "pipeline_run": ctx.run["id"]})
        await jobs.enqueue(j)
        return Result(job_id=j["id"])

    async def collect(self, ctx: RunContext, job: dict) -> Result:
        model = ((job.get("result") or {}).get("model")) or {}
        d = Path(model.get("dir") or "")
        src = d / "source" / "comfyui_original.glb"
        if not src.is_file():
            raise RuntimeError(f"job {job['id']} finished but its generated mesh is missing ({src})")
        files = [{"src": str(src), "role": "mesh", "name": "hd_mesh.glb"}]
        if (d / "preview.png").is_file():
            files.append({"src": str(d / "preview.png"), "role": "preview", "name": "preview.png"})
        engine = ((model.get("views") or {}).get("engine")) or "trellis2_pixal3d"
        return Result(outputs=[Output("hd_mesh", files, model=engine,
                                      settings={"job": job["id"], "library_model": model.get("name"), "mode": model.get("mode"),
                                                "views": ctx.settings.get("views", "auto")},
                                      summary=f"Generated by {engine} (job {job['id']}); kept exactly as the generator made it.")])


class BlenderInspect(Provider):
    """Measures the input mesh (backend/blender/inspect_mesh.py); the result is a validation of that version, not a new version."""
    key, stage, title = "blender_inspect", "inspect", "3D Engine inspection (Blender, deterministic)"

    def available(self) -> dict:
        from ..services import find_blender
        return {"ok": bool(find_blender()), "reason": "" if find_blender() else "3D Engine (Blender) is not installed"}

    async def run(self, ctx: RunContext) -> Result:
        v = ctx.inputs[0]
        path = store.file_path(v, "mesh")
        if not path:
            raise ValueError(f"{v['kind']} v{v['number']} has no mesh file")
        return Result(report=await validators.inspect(path))


REGISTRY: dict[str, list[Provider]] = {k: [] for k in STAGES}
for _p in (LocalReference(), LocalHDMesh(), BlenderInspect()):
    REGISTRY[_p.stage].append(_p)
for _k, _lst in REGISTRY.items():
    if not _lst:
        _lst.append(Unbuilt(_k))


def get(stage: str, key: str | None = None) -> Provider:
    """The named provider, or the stage's default (the first listed). Never a substitute: an unknown name is an error."""
    lst = REGISTRY.get(stage)
    if lst is None:
        raise KeyError(f"unknown stage {stage}")
    if key is None:
        return lst[0]
    for p in lst:
        if p.key == key:
            return p
    raise KeyError(f"no provider '{key}' for stage {stage} (available: {', '.join(p.key for p in lst)})")


def listing() -> list[dict]:
    return [{"stage": k, "title": STAGES[k].title, "providers": [p.describe() for p in lst]} for k, lst in REGISTRY.items()]
