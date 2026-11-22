"""Providers: who does a stage's work. One small interface per stage; the runner never switches provider on its own.

available() says whether the provider can run here and, if not, why. run() either returns outputs at once or the id of a God's Eye
job (long GPU or cloud work runs as an ordinary job in the queue; the runner collects its result when the job ends, also after a
restart). A stage without a provider yet has an Unbuilt one that blocks honestly instead of showing a result.
"""
from __future__ import annotations

import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from .. import db
from . import store, validators
from .stages import STAGES

VIEWS = ("front", "left", "back", "right", "top", "bottom")
MODEL_VIEWS = ("front", "left", "back", "right")     # what the installed multi-view models (and Tripo multiview) accept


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


# ------------------------------------------------------------------ reference pictures
async def detect_subjects(path: str, tag: str) -> dict:
    """Separate subjects in a picture, largest first, with the picture's size (BiRefNet mask when Davency is up, else the background
    colour)."""
    from PIL import Image

    from .. import comfy, services, subjects
    mask = None
    try:
        if (await services.comfy_status(deep=False))["state"] == "connected":
            [mask] = await comfy.foreground_masks([comfy.stage_input(path)], tag)
    except Exception:  # noqa  the background colour is used instead
        mask = None
    found = subjects.find_subjects(path, mask)
    with Image.open(path) as im:
        found["width"], found["height"] = im.size
    return found


class LocalReference(Provider):
    """Copies the picture(s) in as untouchable originals and builds the picture the generator gets: one subject per picture.

    settings: asset_id (one picture) or views {front: asset_id, left: ..., back, right, top, bottom} (front required);
    isolate = auto | off; subject = which subject of the front picture to build (1 = largest); subjects = {view: n} for other views.
    """
    key, stage, title = "local_reference", "reference", "Reference picture (local: BiRefNet / background colour)"

    async def run(self, ctx: RunContext) -> Result:
        from .. import subjects
        st = ctx.settings
        views = dict(st.get("views") or {})
        if st.get("asset_id"):
            views.setdefault("front", st["asset_id"])
        if not views.get("front"):
            raise ValueError("settings need asset_id (one picture) or views with a front picture")
        bad = [v for v in views if v not in VIEWS]
        if bad:
            raise ValueError(f"unknown view name(s): {', '.join(bad)} (use {', '.join(VIEWS)})")
        isolate = st.get("isolate", "auto") != "off"
        want = {"front": int(st.get("subject") or 1), **{k: int(v) for k, v in (st.get("subjects") or {}).items()}}
        files, found_all, chosen, notes = [], {}, {}, []
        tmpd = Path(tempfile.mkdtemp(prefix="ge_ref_"))
        for view in [v for v in VIEWS if v in views]:
            a = db.get_asset(views[view])
            if not a or not Path(a["path"]).is_file():
                raise ValueError(f"the {view} picture (asset {views[view]}) does not exist")
            src = a["path"]
            ro, rp = ("original", "picture") if view == "front" else (f"original_{view}", f"view_{view}")
            files.append({"src": src, "role": ro, "name": f"{ro}{Path(src).suffix.lower()}"})
            found = await detect_subjects(src, f"pipe_{ctx.run['id']}_{view}") if isolate else {"count": 1, "subjects": [], "method": "not checked"}
            found_all[view] = found
            k = want.get(view, 1)
            if isolate and found["count"] >= 2 or (isolate and k > 1):
                if not 1 <= k <= found["count"]:
                    raise ValueError(f"the {view} picture has {found['count']} subject(s); subject {k} does not exist")
                out = tmpd / f"{rp}.png"
                subjects.crop_subject(src, found["subjects"][k - 1]["box"], str(out))
                files.append({"src": str(out), "role": rp, "name": f"{rp}.png"})
                chosen[view] = k
                notes.append(f"{view}: subject {k} of {found['count']} cut out ({found['method']})")
            else:
                files.append({"src": src, "role": rp, "name": f"{rp}{Path(src).suffix.lower()}"})
                chosen[view] = 1
        summary = ("; ".join(notes) + ". Originals kept unchanged.") if notes else "The picture(s) are used as uploaded."
        if len(views) > 1:
            sent = [v for v in MODEL_VIEWS if v in views]
            kept = [v for v in views if v not in MODEL_VIEWS]
            summary += f" Views: {', '.join(v for v in VIEWS if v in views)}; a multi-view model receives {', '.join(sent)}" + \
                       (f"; {', '.join(kept)} are stored only (no installed model takes them)" if kept else "") + "."
        return Result(outputs=[Output("reference", files, model=", ".join(sorted({f['method'] for f in found_all.values()})),
                                      settings={"views": views, "isolate": "auto" if isolate else "off", "subjects": found_all,
                                                "chosen": chosen, **({"asset_id": views["front"]} if len(views) == 1 else {})},
                                      summary=summary)])


def reference_pictures(ref: dict) -> dict[str, Path]:
    """{view: picture path} of a reference version (front first)."""
    out = {}
    for f in ref.get("files") or []:
        if f["role"] == "picture":
            out["front"] = store.file_path(ref, "picture")
        elif f["role"].startswith("view_"):
            out[f["role"][5:]] = store.file_path(ref, f["role"])
    return out


# ------------------------------------------------------------------ HD mesh (local)
class LocalHDMesh(Provider):
    """The installed image-to-3D generator, as a God's Eye job in Generate only mode: the generator's mesh is kept exactly as made.
    settings: views = auto | single | multi. A multi-view reference sends its front, left, back and right pictures."""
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
        pics = reference_pictures(ref)
        mode = ctx.settings.get("views", "auto")
        other = {v: p for v, p in pics.items() if v in ("left", "back", "right")}
        multi = mode == "multi" or (mode == "auto" and bool(other))

        def asset(p: Path):
            return db.add_asset("upload", p, jobs.mime_of(str(p)), {"name": p.name, "pipeline_version": ref["id"]})["id"]
        params = {"asset_id": asset(pics["front"]), "name": jobs.slug(f"{ctx.project['name']}_hd"), "raw_only": True, "retopo": False,
                  "smooth": 0, "views": "multi" if multi else "single", "isolate": "off", "pipeline_run": ctx.run["id"]}
        if multi and other:
            params["view_assets"] = {v: asset(p) for v, p in other.items()}
        j = jobs.new_job("model3d", params)
        await jobs.enqueue(j)
        return Result(job_id=j["id"], note=("multi-view: " + ", ".join(["front", *other]) + " sent") if multi else "single view")

    async def collect(self, ctx: RunContext, job: dict) -> Result:
        model = ((job.get("result") or {}).get("model")) or {}
        d = Path(model.get("dir") or "")
        src = d / "source" / "comfyui_original.glb"
        if not src.is_file():
            raise RuntimeError(f"job {job['id']} finished but its generated mesh is missing ({src})")
        files = [{"src": str(src), "role": "mesh", "name": "hd_mesh.glb"}]
        if (d / "preview.png").is_file():
            files.append({"src": str(d / "preview.png"), "role": "preview", "name": "preview.png"})
        vi = model.get("views") or {}
        engine = vi.get("engine") or "trellis2_pixal3d"
        sent = ["front", *sorted((job.get("params") or {}).get("view_assets") or {})]
        return Result(outputs=[Output("hd_mesh", files, model=engine,
                                      settings={"job": job["id"], "library_model": model.get("name"), "mode": model.get("mode"),
                                                "views_sent": sent if model.get("mode") == "multi-view" else ["front"],
                                                "views_drawn_by_job": vi.get("generated") or [], "variant": ctx.settings.get("variant")},
                                      summary=f"Generated by {engine} (job {job['id']}, {model.get('mode') or 'single-view'}); kept exactly "
                                              "as the generator made it.")])


class LibraryImport(Provider):
    """An existing mesh from the 3D library as an HD-mesh version (to inspect and repair meshes made before the pipeline).
    settings: library_model (folder name), which = source (the generator's original) | game (the game mesh). Only library models,
    never an arbitrary file path. The stage normally needs an approved reference; importing without one is recorded as an override."""
    key, stage, title = "library_import", "hd_mesh", "Import a mesh from the 3D library"

    async def run(self, ctx: RunContext) -> Result:
        from .. import config as C
        name = str(ctx.settings.get("library_model") or "")
        d = C.MODELS3D / name
        if not name or "/" in name or "\\" in name or name.startswith(".") or not d.is_dir():
            raise ValueError("settings.library_model must name a model folder in the 3D library")
        which = ctx.settings.get("which", "source")
        f = d / "source" / "comfyui_original.glb" if which == "source" else d / "model.glb"
        if not f.is_file():
            raise ValueError(f"{name} has no {which} mesh ({f.name})")
        files = [{"src": str(f), "role": "mesh", "name": f"{name}_{which}.glb"}]
        if (d / "preview.png").is_file():
            files.append({"src": str(d / "preview.png"), "role": "preview", "name": "preview.png"})
        return Result(outputs=[Output("hd_mesh", files, model=f"library: {name} ({which})", settings={"library_model": name, "which": which},
                                      summary=f"Imported from the 3D library: {name}, {'the generator original' if which == 'source' else 'the game mesh'}.")])


# ------------------------------------------------------------------ Tripo (optional cloud)
class TripoMesh(Provider):
    """Tripo API v3 as an optional provider: H3.1 for the HD mesh stage, P2 (Smart Mesh, quads or triangles with a face budget) for
    the production mesh stage. Off by default, refused in local-only mode, never chosen unless the user picks it."""
    local = False

    def __init__(self, stage: str, model: str):
        self.stage, self.model = stage, model
        self.key = f"tripo_{'hd' if stage == 'hd_mesh' else 'smart'}"
        self.title = f"Tripo {'H3.1 HD Model' if stage == 'hd_mesh' else 'P2 Smart Mesh'} (cloud, uses Tripo credits)"

    def available(self) -> dict:
        from . import tripo
        s = tripo.status()
        reason = s["reason"]
        if reason and self.stage == "prod_mesh":
            reason = "no local Smart Mesh generator is installed, and the optional Tripo provider cannot run: " + reason
        return {"ok": s["available"], "reason": reason}

    def options(self, ctx: RunContext) -> dict:
        if self.stage != "prod_mesh":
            return {}
        quad = (ctx.spec.get("topology") or "auto") == "quad"
        o = {"quad": quad}
        budget = ctx.settings.get("face_limit") or ctx.spec.get("poly_budget")
        if budget:
            o["face_limit"] = max(48, min(25000 if quad else 50000, int(budget)))   # P2 limits (docs, 22 Nov 2026)
        return o

    async def run(self, ctx: RunContext) -> Result:
        from .. import jobs
        from . import tripo
        if ctx.settings.get("_retry_job"):
            old = db.get_job(ctx.settings["_retry_job"])
            if old and old.get("status") in ("error", "cancelled", "interrupted"):
                j = jobs.retry(old["id"])            # polls the same Tripo task when it was created (no second charge)
                await jobs.enqueue(j)
                return Result(job_id=j["id"], note=f"retry of job {old['id']}")
        pics = {v: str(p) for v, p in reference_pictures(ctx.inputs[0]).items() if v in MODEL_VIEWS}
        if ctx.settings.get("views") == "single":
            pics = {"front": pics["front"]}
        j = jobs.new_job("tripo3d", {"pictures": pics, "model": self.model, "options": self.options(ctx), "pipeline_run": ctx.run["id"],
                                     "_stages": tripo.STAGES})
        await jobs.enqueue(j)
        return Result(job_id=j["id"], note=f"Tripo {self.model}, views {', '.join(pics)}")

    async def collect(self, ctx: RunContext, job: dict) -> Result:
        res = job.get("result") or {}
        f, t = res.get("files") or {}, res.get("tripo") or {}
        if not f.get("mesh") or not Path(f["mesh"]).is_file():
            raise RuntimeError(f"job {job['id']} finished but the downloaded Tripo mesh is missing")
        ext = Path(f["mesh"]).suffix
        files = [{"src": f["mesh"], "role": "mesh", "name": f"{self.stage}{ext}"}]
        if f.get("preview") and Path(f["preview"]).is_file():
            files.append({"src": f["preview"], "role": "preview", "name": "preview" + Path(f["preview"]).suffix})
        kind = "hd_mesh" if self.stage == "hd_mesh" else "prod_mesh"
        return Result(outputs=[Output(kind, files, model=f"tripo {t.get('model')}",
                                      settings={"job": job["id"], "tripo_task": t.get("task_id"), "credits_consumed": t.get("credits_consumed"),
                                                "request": t.get("request")},
                                      summary=f"Generated by Tripo {t.get('model')} (task {t.get('task_id')}, {t.get('credits_consumed')} credits); "
                                              "untextured (the texture stage is separate).")])


# ------------------------------------------------------------------ repair
class LocalRepair(Provider):
    """Deterministic repairs in the 3D Engine (backend/blender/repair_mesh.py) on the newest mesh. settings: ops = "auto" (from the
    newest inspection of the input: validators.repair_plan) or a list; max_hole_edges, fragment_share, skin_voxels. The result is a new
    version measured against its input; the runner keeps it out of use when it is worse (repair_checks)."""
    key, stage, title = "blender_repair", "repair", "3D Engine repair (Blender, deterministic)"

    def available(self) -> dict:
        from ..services import find_blender
        return {"ok": bool(find_blender()), "reason": "" if find_blender() else "3D Engine (Blender) is not installed"}

    async def run(self, ctx: RunContext) -> Result:
        import asyncio
        v = ctx.inputs[0]
        path = store.file_path(v, "mesh")
        if not path:
            raise ValueError(f"{v['kind']} v{v['number']} has no mesh file")
        before = validators.last_report(v["id"]) or await validators.inspect(path)
        target = ctx.spec.get("target") or "general"
        want = ctx.settings.get("ops") or "auto"
        plan = validators.repair_plan(before, target)
        ops = [p["op"] for p in plan] if want == "auto" else list(want)
        if not ops:
            raise ValueError("the newest inspection found nothing a deterministic repair can improve"
                             + ("; " + "; ".join(validators.unrepairable(before)) if validators.unrepairable(before) else ""))
        out = Path(tempfile.mkdtemp(prefix="ge_rep_")) / "repaired.glb"
        opts = {k: ctx.settings[k] for k in ("max_hole_edges", "fragment_share", "skin_voxels") if k in ctx.settings}
        rep = await asyncio.to_thread(validators.repair_file, path, out, ops, opts)
        steps = "; ".join(f"{s['op']}: " + ", ".join(f"{k} {val}" for k, val in s.items() if k not in ("op", "after")) for s in rep["steps"])
        return Result(outputs=[Output("repaired_mesh", [{"src": str(out), "role": "mesh", "name": "repaired.glb"}], model="3D Engine repair",
                                      settings={"ops": ops, "plan": plan if want == "auto" else None, "options": opts, "repair": rep,
                                                "before": {k: before.get(k) for k in ("boundary_edges", "non_manifold_edges", "components",
                                                                                     "self_intersections", "walls", "dimensions_m")}},
                                      parent_id=v["id"],
                                      summary=f"Repaired {v['kind']} v{v['number']}: {steps}. Surface moved p95 "
                                              f"{(rep.get('deviation_mm') or {}).get('p95')} mm.")])


# ------------------------------------------------------------------ inspection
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
for _p in (LocalReference(), LocalHDMesh(), TripoMesh("hd_mesh", "v3.1-20260211"), TripoMesh("prod_mesh", "P2-20260801"), BlenderInspect(),
           LocalRepair(), LibraryImport()):
    REGISTRY[_p.stage].append(_p)
for _k, _lst in REGISTRY.items():
    if not _lst:
        _lst.append(Unbuilt(_k))


def get(stage: str, key: str | None = None) -> Provider:
    """The named provider, or the stage's default (the first listed: local before cloud). Never a substitute: an unknown name is an
    error, and an unavailable provider blocks the run instead of handing it to another one."""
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
