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

    editor = False      # True: used by an edit endpoint on a version, never offered as the stage's provider

    def describe(self) -> dict:
        a = self.available()
        return {"key": self.key, "stage": self.stage, "title": self.title, "local": self.local, "available": a["ok"], "reason": a["reason"],
                "editor": self.editor}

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
        if multi and ctx.settings.get("view_mp"):      # resolution of the views MiniMax H3 draws for the missing sides (default 1.0 MP)
            params["view_mp"] = max(0.5, min(4.0, float(ctx.settings["view_mp"])))
        if ctx.settings.get("geometry_only") and not multi:   # TRELLIS.2 without its texture branch (comfy.geometry_only, issue #58)
            params["geometry_only"] = True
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


# ------------------------------------------------------------------ segmentation and part editing
def _parts_files(d: Path) -> list[dict]:
    files = [{"src": str(d / "parts.glb"), "role": "mesh", "name": "parts.glb"}]
    for f, role in (("parts_sheet.png", "preview"), ("parts_front.png", "sheet_front"), ("parts_back.png", "sheet_back")):
        if (d / f).is_file():
            files.append({"src": str(d / f), "role": role, "name": f})
    for p in sorted((d / "parts").glob("*.glb")):
        files.append({"src": str(p), "role": f"part:{p.stem}", "name": f"part_{p.name}"})
    return files


async def name_parts(d: Path, rep: dict, ref_picture: Path | None, what: str) -> dict:
    """Demon names the numbered parts from the colour sheet (front and back) and the reference picture. Best effort: {} when the vision
    model is not available. Names never change geometry; they are written by a rename pass."""
    import base64
    import io
    import json as _json

    import httpx

    from .. import config as C, jobs, routing
    parts = rep.get("parts") or []
    if len(parts) < 2:
        return {"names": {parts[0]["name"]: "body"} if parts else {}, "model": "single part"}
    sheet = jobs.parts_sheet_image(d, rep.get("sheet"))
    if sheet is None:
        return {}
    sheet.save(d / "parts_sheet.png")
    try:
        model = await routing.pick_name("vision")
        await routing.make_room(model)
    except Exception as e:  # noqa
        return {"skipped": str(e)}
    imgs = []
    from PIL import Image
    for im in ([Image.open(ref_picture)] if ref_picture and ref_picture.is_file() else []) + [sheet]:
        im = im.convert("RGB")
        im.thumbnail((900, 900))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=90)
        imgs.append(base64.b64encode(buf.getvalue()).decode())
    cols = (rep.get("sheet") or {}).get("colours", [])
    legend = ", ".join(f"{i + 1} = {cols[i] if i < len(cols) else '?'}" for i in range(len(parts)))
    q = (("Image 1 is the reference picture of " if len(imgs) > 1 else "") + (what or "an object") + ". "
         + ("Image 2" if len(imgs) > 1 else "This image") + " shows its 3D model (front left, back right) cut into parts, each painted one "
         f"flat colour and marked with its number: {legend}. Name every numbered part the way a game artist names it in a scene hierarchy "
         "(1 to 3 words: 'base', 'motor housing', 'front guard', 'left handle'). Reply ONLY JSON like {\"parts\": {\"1\": \"base\", \"2\": \"lid\"}}.")
    try:
        async with httpx.AsyncClient(timeout=300) as c:
            r = await c.post(f"{C.OLLAMA_URL}/api/chat", json={"model": model, "stream": False, "think": False, "format": "json", "keep_alive": "5m",
                                                               "options": {"temperature": 0, "num_ctx": await routing.reuse_ctx(model, 8192)},
                                                               "messages": [{"role": "user", "content": q, "images": imgs}]})
        got = _json.loads(r.json()["message"]["content"]).get("parts") or {}
    except Exception as e:  # noqa
        return {"skipped": f"{type(e).__name__}: {e}"}
    names = {}
    for k, v in got.items():
        try:
            i = int(k) - 1
        except (TypeError, ValueError):
            continue
        if 0 <= i < len(parts) and isinstance(v, str) and v.strip():
            names[parts[i]["name"]] = v.strip()[:40]
    return {"names": names, "model": model}


def _rename_ops(names: dict) -> list[dict]:
    """Rename ops that give each part its name; parts named alike get _2, _3 (a scene needs unique names)."""
    import re
    seen, ops = {}, []
    for part, nm in names.items():
        base = re.sub(r"[^a-z0-9]+", "_", nm.lower()).strip("_")[:40] or "part"
        seen[base] = seen.get(base, 0) + 1
        ops.append({"op": "rename", "part": part, "name": base if seen[base] == 1 else f"{base}_{seen[base]}"})
    # two-step so a new name never collides with an old one still in the file (part_2 -> lid, lid -> ...)
    return [{"op": "rename", "part": o["part"], "name": f"tmp_{i}"} for i, o in enumerate(ops)] + \
           [{"op": "rename", "part": f"tmp_{i}", "name": o["name"]} for i, o in enumerate(ops)]


class LocalSegment(Provider):
    """Cuts the approved mesh into volumes at its necks (backend/blender/process.py run_segment: a voxel watershed of the distance to the
    surface), so each part is a volume, not a patch of skin; thin sheets are their own parts; cut openings are capped flat (a hidden
    surface is not reconstructed) and every part is measured. Demon then names the parts from a numbered colour sheet.
    settings: granularity = simple | balanced | detailed."""
    key, stage, title = "blender_segment", "segment", "3D Engine volume segmentation (deterministic), names by Demon"

    def available(self) -> dict:
        from ..services import find_blender
        return {"ok": bool(find_blender()), "reason": "" if find_blender() else "3D Engine (Blender) is not installed"}

    async def run(self, ctx: RunContext) -> Result:
        import asyncio
        import json as _json

        from .. import blender
        v = ctx.inputs[0]
        mesh = store.file_path(v, "mesh")
        gran = ctx.settings.get("granularity", "balanced")
        if gran not in ("simple", "balanced", "detailed", "character"):
            raise ValueError("granularity must be simple, balanced, detailed or character")
        d = Path(tempfile.mkdtemp(prefix="ge_seg_"))
        cfg = d / "cfg.json"
        cfg.write_text(_json.dumps({"granularity": gran}), encoding="utf-8")
        # character: cut along the skeleton (head, torso, arms, legs: anatomical names, no naming pass needed)
        rep = await asyncio.to_thread(blender._run, ["segment_body" if gran == "character" else "segment", str(mesh), str(d / "a"), str(cfg)], 1800)
        ref = store.current(ctx.project["id"], "reference")
        pic = store.file_path(ref, "picture") if ref else None
        nm = {} if gran == "character" else await name_parts(d / "a", rep, pic, f"{ctx.project['name']} ({ctx.spec.get('category') or 'object'})")
        out_dir, applied = d / "a", None
        if nm.get("names"):
            ops_list = _rename_ops(nm["names"])
            half = len(ops_list) // 2
            final_of = {ops_list[i]["part"]: ops_list[half + i]["name"] for i in range(half)}   # part_3 -> "motor_housing"
            ops = d / "ops.json"
            ops.write_text(_json.dumps({"ops": ops_list}), encoding="utf-8")
            r2 = await asyncio.to_thread(blender._run, ["parts_edit", str(d / "a" / "parts.glb"), str(d / "b"), str(ops)], 900)
            import shutil
            if (d / "a" / "parts_sheet.png").is_file():
                shutil.copyfile(d / "a" / "parts_sheet.png", d / "b" / "parts_sheet.png")
            out_dir, applied = d / "b", r2
            final = {p["name"]: p for p in r2["parts"]}
            for p in rep["parts"]:                       # keep the cut's measures (cap share, area share) under the new names
                new = final_of.get(p["name"], p["name"])
                p["name"] = new
                p.update({k: final.get(new, {}).get(k, p.get(k)) for k in ("faces", "open_edges", "non_manifold_edges", "closed", "volume_m3")})
        seg = {k: rep.get(k) for k in ("granularity", "cue", "faces", "size_m", "grid", "voxel_mm", "volumes", "thin_faces", "surface_area_m2",
                                      "colour_clusters", "seconds", "warnings")}
        seg["parts"] = rep["parts"]
        summary = (f"{len(rep['parts'])} part(s) at {gran} detail by {rep.get('cue')}: "
                   + ", ".join(f"{p['name']} ({p['area_share']:.0%}, {'closed' if p['closed'] else 'open'}"
                               + (f", cap {p['cap_area_share']:.0%}" if p.get("cap_area_share") else "") + ")" for p in rep["parts"][:12])
                   + (f". Names by {nm.get('model')}." if nm.get("names") else f". Not named ({nm.get('skipped') or 'no vision model'}).")
                   + " Caps are flat: a surface hidden under another part is not reconstructed.")
        return Result(outputs=[Output("parts", _parts_files(out_dir), model="3D Engine volume segmentation",
                                      settings={"granularity": gran, "segment": seg, "names": nm.get("names") or {}, "named_by": nm.get("model"),
                                                "rename": bool(applied)},
                                      parent_id=v["id"], summary=summary)])


class LocalPartsEdit(Provider):
    """Edits a parts version into a new one: rename, merge (the caps between merged parts are removed), delete, cap, split_loose.
    Used by POST /api/pipeline/versions/{vid}/parts-edit; not offered as a segmentation provider."""
    key, stage, title, editor = "blender_parts_edit", "segment", "3D Engine part editing", True

    async def run(self, ctx: RunContext) -> Result:
        import asyncio
        import json as _json

        from .. import blender
        v = ctx.inputs[0]
        if v["kind"] != "parts":
            raise ValueError("part editing needs a parts version")
        ops = ctx.settings.get("ops") or []
        if not ops:
            raise ValueError("no part operations given")
        d = Path(tempfile.mkdtemp(prefix="ge_pe_"))
        (d / "ops.json").write_text(_json.dumps({"ops": ops}), encoding="utf-8")
        r = await asyncio.to_thread(blender._run, ["parts_edit", str(store.file_path(v, "mesh")), str(d / "o"), str(d / "ops.json")], 900)
        from .. import jobs
        sheet = jobs.parts_sheet_image(d / "o", r.get("sheet"))
        if sheet is not None:
            sheet.save(d / "o" / "parts_sheet.png")
        import re
        old = {p["name"]: p for p in ((v.get("settings") or {}).get("segment") or {}).get("parts") or []}
        for o in ops:                                    # carry each part's surface share across renames and merges
            if o.get("op") == "rename" and o.get("part") in old:
                old[re.sub(r"[^a-z0-9]+", "_", str(o.get("name") or "").lower()).strip("_") or "part"] = old[o["part"]]
            if o.get("op") == "merge":
                nm = re.sub(r"[^a-z0-9]+", "_", str(o.get("name") or (o.get("parts") or [""])[0]).lower()).strip("_") or "part"
                old[nm] = {"area_share": round(sum((old.get(x) or {}).get("area_share") or 0 for x in o.get("parts") or []), 4)}
        for p in r["parts"]:
            if p["name"] in old:
                p["area_share"] = old[p["name"]].get("area_share")
        seg = {**((v.get("settings") or {}).get("segment") or {}), "parts": r["parts"]}
        return Result(outputs=[Output("parts", _parts_files(d / "o"), model="3D Engine part editing",
                                      settings={"granularity": (v.get("settings") or {}).get("granularity"), "segment": seg, "ops": ops,
                                                "applied": r.get("applied")},
                                      parent_id=v["id"], summary=f"Edited parts v{v['number']}: " + "; ".join(r.get("applied") or []) + ".")])


# ------------------------------------------------------------------ stages that run as queued jobs (Batch 6)
class JobProvider(Provider):
    """Long 3D Engine work as a God's Eye job (kind "pipeline_task"): it shows in the Task Manager, never holds an API request open,
    and a restart settles it like any other job. work() returns the outputs; collect() turns the finished job back into versions."""

    async def run(self, ctx: RunContext) -> Result:
        from .. import jobs
        j = jobs.new_job("pipeline_task", {"pipeline_run": ctx.run["id"], "stage": self.stage, "provider": self.key,
                                           "_stages": [self.title], "prompt": f"{STAGES[self.stage].title} for {ctx.project['name']}"})
        await jobs.enqueue(j)
        return Result(job_id=j["id"])

    async def work(self, ctx: RunContext, job: dict) -> list[Output]:
        raise NotImplementedError

    async def collect(self, ctx: RunContext, job: dict) -> Result:
        outs = ((job.get("result") or {}).get("outputs")) or []
        if not outs:
            raise RuntimeError(f"job {job['id']} finished without outputs")
        return Result(outputs=[Output(**o) for o in outs])


async def run_pipeline_task(j: dict):
    """Job runner for JobProvider stages."""
    from dataclasses import asdict

    from .. import jobs
    from . import runner as _runner
    p = j["params"]
    r = store.run(p["pipeline_run"])
    if not r:
        raise RuntimeError("the pipeline run of this job no longer exists")
    prov = get(p["stage"], p["provider"])
    await jobs.emit(j, status="running", stage=0, progress=0.02, message=f"{prov.title}: starting")
    outs = await prov.work(_runner._ctx(r), j)
    await jobs.finish(j, "done", result={"outputs": [asdict(o) for o in outs]})


def _budget(ctx: RunContext) -> int:
    from .. import blender as bl, quality_modes
    if ctx.settings.get("faces"):
        return max(100, min(200_000, int(ctx.settings["faces"])))
    if ctx.spec.get("poly_budget"):
        return max(100, min(200_000, int(ctx.spec["poly_budget"])))
    return bl.POLY_BUDGETS.get(str(quality_modes.get("budget")), 6000)


# ------------------------------------------------------------------ optimisation (redesign Batch 3)
# polygon presets: targets in triangles. Targets, not promises: the result's real count is measured and shown
OPTIMISE_PRESETS = {"original": None, "high": 500_000, "balanced": 100_000, "optimised": 30_000, "low": 5_000}
OPTIMISE_OPS = ("merge_by_distance", "remove_degenerate", "remove_loose", "recalc_normals", "limited_dissolve", "planar", "decimate", "voxel_remesh")
CLEANUP_OPS = ["merge_by_distance", "remove_degenerate", "remove_loose", "recalc_normals"]


class LocalOptimise(JobProvider):
    """Clean-up and simplification in the 3D Engine (backend/blender/optimise_mesh.py) as one new version, measured against its input
    both ways. settings: ops (list from OPTIMISE_OPS; default the clean-up set, plus decimate when a target is given), preset (a key of
    OPTIMISE_PRESETS) or target_tris, merge_mm, dissolve_deg, planar_deg, voxel_mm, fragment_share. Never retopology; voxel remesh only
    when listed."""
    key, stage, title = "blender_optimise", "optimise", "3D Engine optimise (Blender: clean up, dissolve, decimate)"

    def available(self) -> dict:
        from ..services import find_blender
        return {"ok": bool(find_blender()), "reason": "" if find_blender() else "3D Engine (Blender) is not installed"}

    @staticmethod
    def config(settings: dict) -> dict:
        target = settings.get("target_tris")
        preset = settings.get("preset")
        if preset is not None and preset not in OPTIMISE_PRESETS:
            raise ValueError(f"preset must be one of {', '.join(OPTIMISE_PRESETS)}")
        if target is None and preset:
            target = OPTIMISE_PRESETS[preset]
        ops = list(settings.get("ops") or (CLEANUP_OPS + (["decimate"] if target else [])))
        bad = [o for o in ops if o not in OPTIMISE_OPS]
        if bad:
            raise ValueError(f"unknown operation(s): {', '.join(bad)}")
        if "decimate" in ops and not target:
            raise ValueError("decimate needs a polygon target (target_tris or a preset other than 'original')")
        cfg = {"ops": ops, "target_tris": int(target) if target else None}
        for k, lo, hi in (("merge_mm", 0.0, 50.0), ("dissolve_deg", 0.1, 45.0), ("planar_deg", 0.1, 45.0), ("voxel_mm", 0.05, 200.0),
                          ("fragment_share", 0.0, 0.2)):
            if settings.get(k) is not None:
                cfg[k] = max(lo, min(hi, float(settings[k])))
        if cfg["target_tris"] is not None:
            cfg["target_tris"] = max(100, min(5_000_000, cfg["target_tris"]))
        return cfg

    async def run(self, ctx: RunContext) -> Result:
        self.config(ctx.settings)              # refuse bad settings before a job is queued
        return await super().run(ctx)

    async def work(self, ctx: RunContext, job: dict) -> list[Output]:
        import asyncio
        from .. import jobs
        v = ctx.inputs[0]
        path = store.file_path(v, "mesh")
        if not path:
            raise ValueError(f"{v['kind']} v{v['number']} has no mesh file")
        cfg = self.config(ctx.settings)
        await jobs.emit(job, progress=0.1, message=f"Optimising {v['kind']} v{v['number']}: {', '.join(cfg['ops'])}"
                                                   + (f" (target {cfg['target_tris']:,} triangles)" if cfg["target_tris"] else ""))
        out = Path(tempfile.mkdtemp(prefix="ge_opt_")) / "optimised.glb"
        rep = await asyncio.to_thread(validators.optimise_file, path, out, cfg)
        io = rep.get("input_to_result_mm") or {}
        preset = ctx.settings.get("preset")
        return [Output("optimised_mesh", [{"src": str(out), "role": "mesh", "name": "optimised.glb"}], model="3D Engine optimise",
                       settings={"optimise": rep, "ops": cfg["ops"], "preset": preset, "options": cfg}, parent_id=v["id"],
                       summary=f"Optimised {v['kind']} v{v['number']}: {', '.join(cfg['ops'])}; {rep['triangles_before']:,} -> "
                               f"{rep['triangles_after']:,} triangles" + (f" (target {cfg['target_tris']:,})" if cfg["target_tris"] else "")
                               + f"; surface moved p95 {io.get('p95')} mm, max {io.get('max')} mm.")]


class LocalRetopo(JobProvider):
    """Retopology as its own stage (mesh-first: no UVs, no bake): QuadriFlow quads (or collapse-decimated triangles) to a face budget, with
    hollow skins thickened first, then measured against the source (outline kept per view, surface lost, size). A parts version is
    retopologized part by part (each gets its share of the budget by surface) and joined again. settings: topology = quad | triangle,
    faces (default: the spec's budget, else the quality mode's), smoothing 0-3."""
    key, stage, title = "blender_retopo", "retopo", "3D Engine retopology (QuadriFlow quads or decimated triangles)"

    def available(self) -> dict:
        from ..services import find_blender
        return {"ok": bool(find_blender()), "reason": "" if find_blender() else "3D Engine (Blender) is not installed"}

    async def run(self, ctx: RunContext) -> Result:
        v = ctx.inputs[0]
        if v["kind"] == "prod_mesh" and not ctx.settings.get("force"):
            raise ValueError("this is a Smart Mesh: it already has production topology (Tripo: P-series output is not retopologized). "
                             "Run with force to retopologize it anyway")
        return await super().run(ctx)

    async def work(self, ctx: RunContext, job: dict) -> list[Output]:
        import asyncio
        import json as _json

        from .. import blender, config as C, jobs
        from ..jobs import DEFAULT_SMOOTH
        v = ctx.inputs[0]
        topo = ctx.settings.get("topology") or ("triangle" if ctx.spec.get("topology") == "triangle" else "quad")
        if topo not in ("quad", "triangle"):
            raise ValueError("topology must be quad or triangle")
        faces = _budget(ctx)
        it, kpb = blender.SMOOTH_LEVELS.get(int(ctx.settings.get("smoothing", DEFAULT_SMOOTH)), blender.SMOOTH_LEVELS[0])
        d = C.CACHE_DIR / "pipeline" / job["id"]
        d.mkdir(parents=True, exist_ok=True)
        parts = [(f["role"][5:], store.file_path(v, f["role"])) for f in v["files"] if f["role"].startswith("part:")] if v["kind"] == "parts" else []
        shares = {p["name"]: p.get("area_share") or 0 for p in ((v.get("settings") or {}).get("segment") or {}).get("parts") or []}

        async def one(src, out, n, label, k, total):
            await jobs.emit(job, progress=0.05 + 0.85 * k / max(total, 1), message=f"Retopology of {label}: {n:,} {topo} faces")
            r = await asyncio.to_thread(blender._run, ["retopo_geometry", str(src), str(out), str(n), str(it), str(kpb), topo], 1800)
            s = _retopo_summary(r)
            # see-through holes count as a lost shape too: a thin cape remeshed into a closed surface with tunnels (regression Test B)
            bad_shape = s["outline_min"] < 0.85 or (s["surface_lost"] or 0) > 0.03 or (s.get("holes") or 0) > HOLES_MAX
            over = (s["faces"] or 0) > 1.5 * n
            if topo == "quad" and (bad_shape or over):
                # quads lost the shape (thin blades, wires: 23 Nov 2026, a fan guard kept 42 % of its outline), or an open part was voxel
                # rebuilt far over its share of the budget (the fan's motor housing: 6,945 faces for a share of 1,784). Triangles keep thin
                # features and hold the budget; they are used only when they keep the shape.
                why = (f"quads lost the shape (outline {s['outline_min']:.0%}, surface lost {(s['surface_lost'] or 0):.0%}, see-through holes "
                       f"{(s.get('holes') or 0):.1%})" if bad_shape else
                       f"quads came out at {s['faces']:,} faces for a share of {n:,}")
                await jobs.emit(job, message=f"{label}: {why}; trying triangles")
                r2 = await asyncio.to_thread(blender._run, ["retopo_geometry", str(src), str(out) + "_tri", str(n), str(it), str(kpb), "triangle"], 1800)
                s2 = _retopo_summary(r2)
                tri_ok = s2["outline_min"] >= 0.85 and (s2["surface_lost"] or 0) <= 0.03 and (s2.get("holes") or 0) <= HOLES_MAX
                if tri_ok or (bad_shape and s2["outline_min"] >= s["outline_min"] and (s2["surface_lost"] or 0) <= (s["surface_lost"] or 0)
                              and (s2.get("holes") or 0) <= (s.get("holes") or 0)):
                    import shutil
                    shutil.rmtree(out, ignore_errors=True)
                    shutil.move(str(out) + "_tri", str(out))
                    r2["fallback"] = f"{why}: triangles instead ({s2['faces']:,} faces, outline {s2['outline_min']:.0%})"
                    return r2
            return r
        if parts:
            reps, spec = {}, {"parts": []}
            for k, (name, path) in enumerate(parts):
                n = max(300, int(round(faces * (shares.get(name) or 1 / len(parts)))))
                reps[name] = await one(path, d / name, n, f"part {name}", k, len(parts))
                spec["parts"].append({"name": name, "path": str(d / name / "retopo.glb")})
            (d / "combine.json").write_text(_json.dumps(spec), encoding="utf-8")
            comb = await asyncio.to_thread(blender._run, ["combine_parts", str(d / "combine.json"), str(d / "combined")], 900)
            sheet = jobs.parts_sheet_image(d / "combined", comb.get("sheet"))
            if sheet is not None:
                sheet.save(d / "combined" / "parts_sheet.png")
            files = _parts_files(d / "combined")
            meas = {"per_part": {nm: _retopo_summary(r) for nm, r in reps.items()}, "budget": faces, "topology": topo,
                    "parts": comb["parts"]}
            meas.update(_retopo_worst(meas["per_part"]))
            # the assembly keeps its size: joined parts against the source parts (a part moved off its place changes the bounds)
            before = validators.last_report(v["id"]) or await validators.inspect(store.file_path(v, "mesh"))
            after = await validators.inspect(d / "combined" / "parts.glb")
            meas["dimensions_before_m"], meas["dimensions_after_m"] = before.get("dimensions_m"), after.get("dimensions_m")
            meas["fallbacks"] = {nm: s["fallback"] for nm, s in meas["per_part"].items() if s.get("fallback")}
            summary = (f"Retopologized {len(parts)} parts to {topo}s (budget {faces:,} faces, shared by surface): "
                       + "; ".join(f"{nm} {s['faces']:,} {'triangles' if s.get('fallback') or s.get('topology') == 'triangle' else 'faces'}, "
                                   f"outline min {s['outline_min']:.0%}" for nm, s in meas["per_part"].items())
                       + (". " + "; ".join(f"{nm}: {fb}" for nm, fb in meas["fallbacks"].items()) if meas["fallbacks"] else ""))
        else:
            r = await one(store.file_path(v, "mesh"), d / "single", faces, f"{v['kind']} v{v['number']}", 0, 1)
            files = [{"src": str(d / "single" / "retopo.glb"), "role": "mesh", "name": "retopo.glb"}]
            meas = {**_retopo_summary(r), "budget": faces, "topology": topo, "warnings": r.get("warnings"), "actions": r.get("actions")}
            if r.get("fallback"):
                meas["fallbacks"] = {"mesh": r["fallback"]}
            meas.update(_retopo_worst({"mesh": meas}))
            summary = (f"Retopologized {v['kind']} v{v['number']} to {meas['faces']:,} {topo} faces (budget {faces:,}"
                       + (f", {meas['quads']:,} quads" if topo == "quad" else "") + f"); outline kept {meas['outline_min']:.1%} in the worst view, "
                       f"surface lost {meas['surface_lost']:.2%}" + (". Quad remesh failed: decimated instead" if topo == "quad" and not meas["quad_ok"] else "")
                       + (". " + "; ".join(r.get("warnings") or []) if r.get("warnings") else ""))
        return [Output("retopo_mesh", files, model=f"3D Engine {'QuadriFlow' if topo == 'quad' else 'collapse decimation'}",
                       settings={"retopo": meas, "topology": topo, "faces": faces, "smoothing": ctx.settings.get("smoothing", DEFAULT_SMOOTH)},
                       parent_id=v["id"], summary=summary)]


def _retopo_summary(r: dict) -> dict:
    tp = r.get("topology") or {}
    ok = r.get("outline_kept") or {}
    return {"faces": tp.get("faces"), "quads": tp.get("quads"), "triangles": tp.get("game_triangles"), "quad_ratio": tp.get("quad_ratio"),
            "quad_ok": bool(tp.get("quad_remesh")), "outline_kept": ok, "outline_min": min((ok.get(k) or 0) for k in ("front", "side", "top")) if ok else 0,
            "spikes": max((ok.get(k + "_outside") or 0) for k in ("front", "side", "top")) if ok else 0,
            "holes": max((ok.get(k + "_holes") or 0) for k in ("front", "side", "top")) if ok else 0,
            "surface_lost": r.get("surface_lost"), "dimensions_before_m": r.get("dimensions_m"), "dimensions_after_m": r.get("dimensions_after_m"),
            "hollow_skin": bool((r.get("walls") or {}).get("thin_shell")), "seconds": r.get("seconds"), "fallback": r.get("fallback"),
            "topology": r.get("topology_requested")}


HOLES_MAX = 0.003    # see-through holes (share of the source's outline, worst view) a retopo may open


def _retopo_worst(per: dict) -> dict:
    vals = list(per.values())
    return {"outline_min_all": min(x["outline_min"] for x in vals), "surface_lost_max": max(x["surface_lost"] or 0 for x in vals),
            "holes_max": max((x.get("holes") or 0) for x in vals),
            "spikes_max": max(x["spikes"] for x in vals), "faces_total": sum(x["faces"] or 0 for x in vals)}


class LocalUV(JobProvider):
    """UV unwrap as its own stage: one shared 0..1 layout for every object of the current mesh (Smart UV Project + pack), measured
    (islands, overlap, outside 0..1, coverage, stretch) and drawn as uv_layout.png. The geometry is checked to be unchanged.
    Meshes over 200,000 triangles are refused: retopologize first (Tripo's Smart UV takes at most 80,000)."""
    key, stage, title = "blender_uv", "uv", "3D Engine UV unwrap (Smart UV Project, packed)"
    LIMIT = 200_000

    def available(self) -> dict:
        from ..services import find_blender
        return {"ok": bool(find_blender()), "reason": "" if find_blender() else "3D Engine (Blender) is not installed"}

    async def run(self, ctx: RunContext) -> Result:
        v = ctx.inputs[0]
        rep = validators.last_report(v["id"]) or {}
        tris = rep.get("game_triangles")
        if tris and tris > self.LIMIT:
            raise ValueError(f"{v['kind']} v{v['number']} has {tris:,} triangles: UV unwrapping is for the production mesh (at most "
                             f"{self.LIMIT:,}); retopologize first")
        return await super().run(ctx)

    async def work(self, ctx: RunContext, job: dict) -> list[Output]:
        import asyncio
        import json as _json

        from .. import blender, config as C, jobs
        from .. import quality_modes
        v = ctx.inputs[0]
        d = C.CACHE_DIR / "pipeline" / job["id"]
        d.mkdir(parents=True, exist_ok=True)
        # margin = about 4 pixels of the texture the asset will get (measured 23 Nov 2026: a fixed 0.004 left a fan with 1,779 small
        # islands at 12.5 % coverage, 0.001 gave 35 %; a rock 63 % -> 69 %). Seam angle 80: fewest islands at the same stretch.
        tex = int(ctx.settings.get("tex") or quality_modes.get("tex") or 2048)
        cfg = {"margin": float(ctx.settings.get("margin") or round(4.0 / tex, 5)), "angle": float(ctx.settings.get("angle") or 80)}
        (d / "cfg.json").write_text(_json.dumps(cfg), encoding="utf-8")
        await jobs.emit(job, progress=0.1, message=f"Unwrapping {v['kind']} v{v['number']}")
        r = await asyncio.to_thread(blender._run, ["uv_unwrap", str(store.file_path(v, "mesh")), str(d / "uv"), str(d / "cfg.json")], 1800)
        files = [{"src": str(d / "uv" / "uv.glb"), "role": "mesh", "name": "uv.glb"},
                 {"src": str(d / "uv" / "uv_layout.png"), "role": "uv_preview", "name": "uv_layout.png"}]
        meas = {k: r.get(k) for k in ("objects", "faces", "geometry_unchanged", "method", "margin", "islands", "outside_share", "coverage",
                                      "coverage_pixels", "overlap_share", "stretch_p05_p50_p95", "density_spread", "seconds")}
        meas.update({"texture_px": tex, "angle": cfg["angle"]})
        summary = (f"Unwrapped {v['kind']} v{v['number']} ({r.get('objects')} object(s)): {r.get('islands')} islands, {r.get('coverage', 0):.0%} of "
                   f"the texture used, overlap {r.get('overlap_share', 0):.2%}, stretch p95 {(r.get('stretch_p05_p50_p95') or [0, 0, 0])[2]}; geometry "
                   + ("unchanged" if r.get("geometry_unchanged") else "CHANGED"))
        return [Output("uv", files, model="Smart UV Project", settings={"uv": meas}, parent_id=v["id"], summary=summary)]


# ------------------------------------------------------------------ textures (Batch 7): made only when asked, never changing mesh or UVs
def _texture_files(d: Path) -> list[dict]:
    files = [{"src": str(d / "textured.glb"), "role": "mesh", "name": "textured.glb"}]
    for p in sorted((d / "textures").glob("*.png")):
        files.append({"src": str(p), "role": f"map:{p.stem}", "name": p.name})
    for view in ("front", "right", "back", "left"):
        if (d / f"render_{view}.png").is_file():
            files.append({"src": str(d / f"render_{view}.png"), "role": f"render_{view}", "name": f"render_{view}.png"})
    if (d / "render_front.png").is_file():
        files.append({"src": str(d / "render_front.png"), "role": "preview", "name": "preview.png"})
    return files


def _texture_source(ctx: RunContext, uv: dict) -> dict:
    """Where the colours come from: settings.source_version, else the nearest generator mesh (hd_mesh / prod_mesh) the UVs descend from
    (its own texture and full detail; a repaired or retopologized mesh has neither)."""
    if ctx.settings.get("source_version"):
        v = store.version(ctx.settings["source_version"])
        if not v or v["project_id"] != ctx.project["id"] or v["group"] != "geometry":
            raise ValueError("source_version must be a mesh version of this project")
        return v
    for v in store.lineage(uv["id"]):
        if v["kind"] in ("hd_mesh", "prod_mesh"):
            return v
    raise ValueError("no generated mesh with colours in this mesh's history: give source_version")


class LocalTextureBake(JobProvider):
    """GENERATE TEXTURES, local: bake the generator's colour, surface detail (normal map) and roughness / metallic / occlusion from the
    source mesh onto the approved mesh's approved UVs (colors = source), or the approved reference picture projected first (colors =
    picture). The approved geometry and UVs are never changed (checked). settings: tex (default: quality mode), normal, colors,
    source_version."""
    key, stage, title = "blender_texture_bake", "texture", "3D Engine bake from the source (local)"

    def available(self) -> dict:
        from ..services import find_blender
        return {"ok": bool(find_blender()), "reason": "" if find_blender() else "3D Engine (Blender) is not installed"}

    async def work(self, ctx: RunContext, job: dict) -> list[Output]:
        import asyncio
        import json as _json

        from .. import blender, config as C, jobs, quality_modes
        geo = next(v for v in ctx.inputs if v["group"] == "geometry")
        uv = next(v for v in ctx.inputs if v["group"] == "uv")
        if geo["id"] not in (uv.get("inputs") or []):
            raise ValueError(f"uv v{uv['number']} was not made for {geo['kind']} v{geo['number']}")
        src = _texture_source(ctx, uv)
        tex = int(ctx.settings.get("tex") or quality_modes.get("tex") or 2048)
        colors = ctx.settings.get("colors") or "auto"
        if colors not in ("auto", "source", "picture", "views"):
            raise ValueError("colors must be auto, source, picture or views")
        cfg = {"tex": tex, "normal": bool(ctx.settings.get("normal", True)), "colors": colors}
        ref = store.current(ctx.project["id"], "reference")
        pic = store.file_path(ref, "picture") if ref else None
        views = {w: store.file_path(ref, "picture" if w == "front" else f"view_{w}") for w in ("front", "left", "back", "right")} if ref else {}
        cfg["views"] = {w: str(p) for w, p in views.items() if p and p.is_file()}
        if pic:
            cfg["picture"] = str(pic)
        if colors == "picture" and not pic:
            raise ValueError("colors = picture needs an approved reference picture")
        if colors == "views" and len(cfg["views"]) < 2:
            raise ValueError("colors = views needs an approved multi-view reference (front and at least one other side)")
        d = C.CACHE_DIR / "pipeline" / job["id"]
        d.mkdir(parents=True, exist_ok=True)
        (d / "cfg.json").write_text(_json.dumps(cfg), encoding="utf-8")
        await jobs.emit(job, progress=0.1, message=f"Baking {tex}px maps from {src['kind']} v{src['number']} onto uv v{uv['number']}")
        r = await asyncio.to_thread(blender._run, ["texture_bake", str(store.file_path(src, "mesh")), str(store.file_path(uv, "mesh")), str(d / "t"),
                                                   str(d / "cfg.json")], 2400)
        mc = r.get("map_checks") or {}
        summary = (f"Baked {', '.join(x['role'] for x in r.get('textures') or [])} at {tex}px from {src['kind']} v{src['number']} "
                   f"(colours from {r.get('colours_from') or 'its own colours'}) onto uv v{uv['number']} of "
                   f"{geo['kind']} v{geo['number']}; unbaked colour {mc.get('unbaked_colour_area', 0):.1%}; geometry and UVs "
                   + ("unchanged" if r.get("geometry_and_uvs_unchanged") else "CHANGED") + "."
                   + (" " + "; ".join(r.get("warnings") or []) if r.get("warnings") else ""))
        return [Output("texture_set", _texture_files(d / "t"), model=f"3D Engine bake ({(r.get('bake') or {}).get('device')})",
                       settings={"texture": r, "geometry": geo["id"], "uv": uv["id"], "source": src["id"], "colors": colors, "tex": tex},
                       summary=summary)]


class LocalTextureEdit(JobProvider):
    """Region edit of a texture version (a Magic-Brush-style edit): render one side, MiniMax H3 edits the boxed area of that picture (a
    crop around the box with some context, so the model sees it large), and the edited pixels are written back into the base-colour map
    only inside the box (feathered) and only where the surface is visible from that side. Geometry, UVs and the other maps are not
    touched (checked); the result is a new texture version whose parent is the edited one.
    settings: view (front | right | back | left), box [x0, y0, x1, y1] in 0..1 of the side picture (top-left origin), prompt, feather (px)."""
    key, stage, title, editor = "texture_region_edit", "texture", "Region edit (MiniMax H3 on a side picture, projected back)", True
    RES = 1024

    def available(self) -> dict:
        from .. import comfy
        from ..services import find_blender
        miss = comfy.missing("edit_h3")
        reason = "MiniMax H3 edit is not installed" if miss else "" if find_blender() else "3D Engine (Blender) is not installed"
        return {"ok": not reason, "reason": reason}

    @staticmethod
    def check_settings(st: dict) -> tuple[str, list[float], str]:
        view = st.get("view") or "front"
        box = [float(t) for t in (st.get("box") or [])]
        prompt = (st.get("prompt") or "").strip()
        if view not in ("front", "right", "back", "left"):
            raise ValueError("view must be front, right, back or left")
        if len(box) != 4 or not (0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1) or (box[2] - box[0]) * (box[3] - box[1]) < 1e-4:
            raise ValueError("box must be [x0, y0, x1, y1] inside 0..1 with x0 < x1 and y0 < y1")
        if not prompt:
            raise ValueError("say what to change in the box (the prompt is empty)")
        return view, box, prompt

    async def work(self, ctx: RunContext, job: dict) -> list[Output]:
        import asyncio
        import json as _json
        import random
        import shutil

        from PIL import Image, ImageDraw, ImageFilter

        from .. import blender, comfy, config as C, jobs
        v = next((x for x in ctx.inputs if x["kind"] == "texture_set"), None)
        if not v:
            raise ValueError("a region edit needs a texture version")
        view, box, prompt = self.check_settings(ctx.settings)
        res = self.RES
        d = C.CACHE_DIR / "pipeline" / job["id"]
        d.mkdir(parents=True, exist_ok=True)
        mesh = str(store.file_path(v, "mesh"))
        await jobs.emit(job, progress=0.05, message=f"Rendering the {view} side")
        await asyncio.to_thread(blender._run, ["render_side", mesh, str(d / "side.png"), view, str(res)], 600)
        side = Image.open(d / "side.png").convert("RGB")
        bx = [box[0] * res, box[1] * res, box[2] * res, box[3] * res]
        mx, my = max(48.0, 0.25 * (bx[2] - bx[0])), max(48.0, 0.25 * (bx[3] - bx[1]))
        crop = (max(0, int(bx[0] - mx)), max(0, int(bx[1] - my)), min(res, int(bx[2] + mx + 1)), min(res, int(bx[3] + my + 1)))
        cw, ch = crop[2] - crop[0], crop[3] - crop[1]
        k = 1024 / max(cw, ch)
        side.crop(crop).resize((max(64, round(cw * k)), max(64, round(ch * k))), Image.LANCZOS).save(d / "crop.png")
        mask = Image.new("L", (res, res), 0)
        ImageDraw.Draw(mask).rectangle(bx, fill=255)
        feather = int(ctx.settings.get("feather") if ctx.settings.get("feather") is not None else 8)
        if feather:
            mask = mask.filter(ImageFilter.GaussianBlur(feather))
        mask.save(d / "mask.png")
        await jobs.ensure_comfy(job)
        await jobs.gpu_prepare("h3_image")
        full = (f"{prompt}. Change only the surface colours and markings of the object in the middle of the picture; keep its shape, "
                "outline, position, size, the camera, the lighting and the background exactly as they are.")
        seed = int(ctx.settings.get("seed") or random.randint(0, 2**31 - 1))

        async def prog(frac, msg):
            await jobs.emit(job, progress=None if frac is None else 0.15 + 0.5 * frac, message=f"MiniMax H3 edit: {msg}")
        await jobs.emit(job, progress=0.15, message=f"MiniMax H3 is editing the boxed area of the {view} side: {prompt[:80]}")
        r = await comfy.run_workflow("edit_h3", {"prompt": full, "enhance": False, "mp": 1.0}, seed, comfy.stage_input(str(d / "crop.png")),
                                     f"texedit_{job['id']}", prog, cancelled=lambda: job.get("cancel"))
        got = next(f["path"] for f in r["files"] if f["path"].lower().endswith((".png", ".jpg", ".jpeg", ".webp")))
        edited = side.copy()
        with Image.open(got) as im:
            edited.paste(im.convert("RGB").resize((cw, ch), Image.LANCZOS), crop[:2])
        edited.save(d / "edited.png")
        await jobs.emit(job, progress=0.7, message="Writing the edit back into the base-colour map (inside the box, visible texels only)")
        (d / "cfg.json").write_text(_json.dumps({"view": view, "res": res}), encoding="utf-8")
        pr = await asyncio.to_thread(blender._run, ["project_edit", mesh, str(d / "edited.png"), str(d / "mask.png"), str(d / "o"),
                                                    str(d / "cfg.json")], 1800)
        if not pr.get("texels_changed"):
            raise RuntimeError(f"no surface of the model is visible inside that box from the {view} side, so nothing was changed")
        (d / "o" / "textures").mkdir(parents=True, exist_ok=True)
        for f in v["files"]:                                 # the other maps are the parent's, unchanged
            if f["role"].startswith("map:") and f["role"] != "map:base_color":
                shutil.copyfile(store.file_path(v, f["role"]), d / "o" / "textures" / f["name"])
        for k2, sv in enumerate(("front", "right", "back", "left")):
            await jobs.emit(job, progress=0.8 + 0.04 * k2, message=f"Rendering the edited model: {sv}")
            await asyncio.to_thread(blender._run, ["render_side", str(d / "o" / "textured.glb"), str(d / "o" / f"render_{sv}.png"), sv, "768"], 600)
        before = await validators.inspect(store.file_path(v, "mesh"))
        after = await validators.inspect(d / "o" / "textured.glb")
        same = before.get("vertices") == after.get("vertices") and before.get("faces") == after.get("faces") and \
            all(abs(a - b) <= 1e-5 for a, b in zip(before.get("dimensions_m") or [], after.get("dimensions_m") or [])) and \
            abs((before.get("area_m2") or 0) - (after.get("area_m2") or 0)) <= 1e-6 * max(1.0, before.get("area_m2") or 1)
        files = _texture_files(d / "o") + [{"src": str(d / "side.png"), "role": "edit_before", "name": "edit_before.png"},
                                           {"src": str(d / "edited.png"), "role": "edit_picture", "name": "edit_picture.png"},
                                           {"src": str(d / "mask.png"), "role": "edit_mask", "name": "edit_mask.png"}]
        old = (v.get("settings") or {}).get("texture") or {}
        tr = {**old, "geometry_and_uvs_unchanged": bool(same), "renders": [f"render_{sv}.png" for sv in ("front", "right", "back", "left")],
              # the base colour is measured again; the normal map is the parent's (copied), the seams are not re-measured
              "map_checks": {**(old.get("map_checks") or {}), "unbaked_colour_area": pr.get("unbaked_colour_area")},
              "seams": {"skipped": "not measured again after a region edit (the parent's seams were measured)"},
              "edit": {"view": view, "box": box, "prompt": prompt, "texels_changed": pr.get("texels_changed"), "model": "MiniMax H3 edit",
                       "seed": seed, "feather_px": feather, "parent": v["id"],
                       "unchanged_check": "vertex count, face count, size and surface area of the model compared before and after"}}
        boxtxt = ", ".join(f"{t:.2f}" for t in box)
        return [Output("texture_set", files, model="MiniMax H3 region edit", settings={**(v.get("settings") or {}), "texture": tr},
                       prompt=full, parent_id=v["id"],
                       summary=f"Region edit of texture v{v['number']} ({view} side, box {boxtxt}): \"{prompt}\"; "
                               f"{pr.get('texels_changed', 0):,} base-colour texels rewritten inside the box; normal and PBR maps copied "
                               "unchanged; geometry " + ("unchanged" if same else "CHANGED") + ". The edited picture may not line up "
                               "exactly with the model at the box's edge: check the renders.")]


class TripoTexture(JobProvider):
    """Optional cloud texturing (Tripo POST /v3/models/texture, texture model v3.5-20260815, read 23 Nov 2026 from
    developers.tripo3d.com/en/docs/models-texture): the approved UV mesh is uploaded, Tripo paints it from a prompt or the approved
    reference picture, and its result is baked onto the approved UVs (Tripo's own UVs and mesh are never kept), so geometry and UVs stay
    as approved. settings: prompt (else the reference picture), quality = fast | standard | detailed | extreme, delight, tex."""
    local = False
    key, stage, title = "tripo_texture", "texture", "Tripo texture v3.5 (cloud, uses Tripo credits), baked onto your UVs"
    MODEL = "v3.5-20260815"

    def available(self) -> dict:
        from . import tripo
        s = tripo.status()
        return {"ok": s["available"], "reason": s["reason"]}

    async def work(self, ctx: RunContext, job: dict) -> list[Output]:
        import asyncio
        import json as _json

        from .. import blender, config as C, db, jobs, quality_modes
        from . import tripo
        geo = next(v for v in ctx.inputs if v["group"] == "geometry")
        uv = next(v for v in ctx.inputs if v["group"] == "uv")
        d = C.CACHE_DIR / "pipeline" / job["id"]
        d.mkdir(parents=True, exist_ok=True)
        quality = ctx.settings.get("quality") or "standard"
        if quality not in ("fast", "standard", "detailed", "extreme"):
            raise ValueError("quality must be fast, standard, detailed or extreme")
        body = {"model": self.MODEL, "pbr": True, "texture_quality": quality}
        prompt = (ctx.settings.get("prompt") or "").strip()
        pic = None
        if not prompt:
            ref = store.current(ctx.project["id"], "reference")
            pic = store.file_path(ref, "picture") if ref else None
            if not pic:
                raise ValueError("give a prompt, or approve a reference picture for Tripo to follow")
            body["delight"] = bool(ctx.settings.get("delight", True))
        old = db.get_job(ctx.settings["_retry_job"]) if ctx.settings.get("_retry_job") else None
        resume = ((old or {}).get("params") or {}).get("tripo_task")
        got = await tripo.texture_task(job, store.file_path(uv, "mesh"), body, prompt, pic, d, resume)
        await jobs.emit(job, progress=0.85, message="Baking Tripo's texture onto your approved UVs")
        tex = int(ctx.settings.get("tex") or quality_modes.get("tex") or 2048)
        (d / "cfg.json").write_text(_json.dumps({"tex": tex, "normal": True, "colors": "source"}), encoding="utf-8")
        r = await asyncio.to_thread(blender._run, ["texture_bake", got["mesh"], str(store.file_path(uv, "mesh")), str(d / "t"), str(d / "cfg.json")], 2400)
        t = got["tripo"]
        return [Output("texture_set", _texture_files(d / "t"), model=f"Tripo texture {self.MODEL} + 3D Engine bake",
                       settings={"texture": r, "geometry": geo["id"], "uv": uv["id"], "tripo": t, "tex": tex, "colors": "tripo"},
                       prompt=prompt,
                       summary=f"Tripo painted uv v{uv['number']} remotely (task {t['task_id']}, {t.get('credits_consumed')} credits, "
                               f"{'prompt' if prompt else 'reference picture'}); baked onto the approved UVs at {tex}px; geometry and UVs "
                               + ("unchanged." if r.get("geometry_and_uvs_unchanged") else "CHANGED."))]


class HunyuanPaint(JobProvider):
    """GENERATE TEXTURES, local AI painter: Hunyuan3D 2.1 Paint (Tencent) paints albedo, metallic and roughness onto the approved mesh's
    approved UVs from the approved reference picture (its own remesh and xatlas re-unwrap are skipped, so geometry and UVs stay as
    approved: checked). The normal map and occlusion are still baked from the source mesh (the painter makes neither), then every map
    is padded and checked like any bake. settings: tex, views (6-9), resolution (512 | 768), seed, source_version."""
    key, stage, title = "hunyuan21_paint", "texture", "Hunyuan3D 2.1 Paint (local AI painter, PBR from your reference picture), on your UVs"

    def available(self) -> dict:
        from ..services import find_blender
        from . import hy3dpaint
        st = hy3dpaint.status()
        reason = ("Hunyuan3D 2.1 Paint is not installed (missing: " + ", ".join(st["missing"]) + ")") if not st["installed"] else \
            "" if find_blender() else "3D Engine (Blender) is not installed"
        return {"ok": not reason, "reason": reason}

    async def work(self, ctx: RunContext, job: dict) -> list[Output]:
        import asyncio
        import json as _json

        from .. import blender, config as C, jobs, quality_modes
        from . import hy3dpaint
        geo = next(v for v in ctx.inputs if v["group"] == "geometry")
        uv = next(v for v in ctx.inputs if v["group"] == "uv")
        if geo["id"] not in (uv.get("inputs") or []):
            raise ValueError(f"uv v{uv['number']} was not made for {geo['kind']} v{geo['number']}")
        ref = store.current(ctx.project["id"], "reference")
        pic = store.file_path(ref, "picture") if ref else None
        if not pic or not Path(pic).is_file():
            raise ValueError("Hunyuan3D 2.1 Paint needs an approved reference picture")
        tex = int(ctx.settings.get("tex") or quality_modes.get("tex") or 2048)
        views = max(6, min(9, int(ctx.settings.get("views") or 6)))
        res = int(ctx.settings.get("resolution") or 512)
        if res not in (512, 768):
            raise ValueError("resolution must be 512 or 768")
        seed = int(ctx.settings.get("seed") or 0)
        # the painter's own texture size: Tencent's pipeline paints at 4096 and saves at 2048; at 4096 the bake needed more memory than
        # the 3090 PC had free (23 Dec 2026: out of memory at 28 GB), so it paints at 2048 and the 3D Engine scales to the project's size
        paint_tex = min(tex, int(ctx.settings.get("paint_tex") or 2048))
        try:
            src = _texture_source(ctx, uv)
        except ValueError:
            src = None            # no generated mesh in the history: the normal map is baked from the UV mesh itself (flat detail)
        d = C.CACHE_DIR / "pipeline" / job["id"]
        (d / "paint").mkdir(parents=True, exist_ok=True)
        await jobs.emit(job, progress=0.05, message=f"Preparing uv v{uv['number']} for the painter")
        prep = await asyncio.to_thread(blender._run, ["paint_prep", str(store.file_path(uv, "mesh")), str(d / "paint_in.obj")], 600)
        # the object cut out of its studio background (BiRefNet in Davency) and centred on white, the input Tencent's own demo gives the
        # painter; with the background left in, its grey and the floor shadow get painted onto the model
        await jobs.emit(job, progress=0.08, message="Cutting the object out of the reference picture (BiRefNet)")
        from ..aimanager.benchmark import _white
        from ..allsides import quality as _q
        try:
            mk = (await _q.masks([str(pic)], f"paint_{job['id']}"))[0]
            pic = Path(_white(str(pic), mk, d / "paint_reference.png"))
        except Exception as e:  # noqa
            raise RuntimeError(f"could not cut the object out of the reference picture (Davency / BiRefNet): {e}") from e
        await jobs.gpu_prepare("paint")
        await jobs.emit(job, progress=0.12, message=f"Hunyuan3D 2.1 Paint: {views} views at {res}px from the reference picture (about 2 minutes)")
        pr = await asyncio.to_thread(hy3dpaint.paint, d / "paint_in.obj", Path(pic), d / "paint", paint_tex, views, res, seed)
        await jobs.emit(job, progress=0.8, message=f"Putting the painted maps on uv v{uv['number']}, baking the normal map, padding, checks")
        label = f"Hunyuan3D 2.1 Paint from the reference picture (seed {seed})"
        cfg = {"tex": tex, "normal": True, "colors": "painted",
               "painted": {"albedo": str(d / "paint" / "albedo.png"), "metallic": str(d / "paint" / "metallic.png"),
                           "roughness": str(d / "paint" / "roughness.png"), "label": label}}
        (d / "cfg.json").write_text(_json.dumps(cfg), encoding="utf-8")
        src_mesh = store.file_path(src, "mesh") if src else store.file_path(uv, "mesh")
        r = await asyncio.to_thread(blender._run, ["texture_bake", str(src_mesh), str(store.file_path(uv, "mesh")), str(d / "t"), str(d / "cfg.json")], 2400)
        files = _texture_files(d / "t")
        sheet = hy3dpaint.views_sheet(d / "paint", d / "paint_views.png")
        if sheet:
            files.append({"src": str(sheet), "role": "paint_views", "name": "paint_views.png"})
        files.append({"src": str(pic), "role": "paint_reference", "name": "paint_reference.png"})
        mc = r.get("map_checks") or {}
        return [Output("texture_set", files, model=f"{hy3dpaint.MODEL_NAME} + 3D Engine (normal map, padding)",
                       settings={"texture": r, "paint": pr, "prep": prep, "geometry": geo["id"], "uv": uv["id"], "source": src["id"] if src else None,
                                 "colors": "hunyuan21_paint", "tex": tex, "paint_tex": paint_tex, "views": views, "resolution": res, "seed": seed},
                       summary=(f"Hunyuan3D 2.1 Paint painted uv v{uv['number']} of {geo['kind']} v{geo['number']} from the reference picture "
                                f"({len(pr.get('views') or [])} views at {res}px, seed {seed}, {pr.get('seconds', {}).get('total')} s, peak "
                                f"{pr.get('peak_vram_gb')} GB VRAM); albedo, metallic and roughness painted at {paint_tex}px"
                                + (f" and scaled to {tex}px" if paint_tex != tex else "") + ", normal map from "
                                f"{(src['kind'] + ' v' + str(src['number'])) if src else 'the UV mesh itself'}; unbaked colour "
                                f"{mc.get('unbaked_colour_area', 0):.1%}; geometry and UVs "
                                + ("unchanged." if r.get("geometry_and_uvs_unchanged") else "CHANGED.")))]


# ------------------------------------------------------------------ rig and animation (Batch 8): a rig counts only after measured deformation
def _anim_blender(mode: str, path, extra: list, timeout: int = 1800, script: str = "blender_autorig.py") -> dict:
    from ..anim import characters as CH
    return CH.run_blender(mode, Path(path), timeout=timeout, extra=[str(x) for x in extra], script=script)


def _rig_source(ctx: RunContext) -> tuple[dict, dict | None]:
    """The approved geometry, and the current texture set made for it (rigging the textured model keeps its materials)."""
    geo = next(v for v in ctx.inputs if v["group"] == "geometry")
    tex = store.current(ctx.project["id"], "texture")
    if tex and not tex["stale"] and geo["id"] in (tex.get("inputs") or []) and store.file_path(tex, "mesh"):
        return geo, tex
    return geo, None


async def _same_mesh(a_path, b_path, a_id: str | None = None) -> dict:
    """Two files hold the same mesh: triangle count and size (an imported rig must be the approved geometry, not another mesh)."""
    a = (validators.last_report(a_id) if a_id else None) or await validators.inspect(a_path)
    b = await validators.inspect(b_path)
    da, db = a.get("dimensions_m") or [0, 0, 0], b.get("dimensions_m") or [0, 0, 0]
    size = max((abs(x - y) / max(abs(x), 1e-9) for x, y in zip(da, db)), default=1.0)
    same = a.get("game_triangles") == b.get("game_triangles") and size <= 0.01
    return {"same": bool(same), "triangles": [a.get("game_triangles"), b.get("game_triangles")], "size_change": round(size, 5),
            "dimensions_m": [da, db]}


async def _rig_test(rigged: Path, d: Path) -> tuple[dict, list[dict]]:
    """The rig's analysis and the 6-pose deformation test (blender_rig.py), with the skeleton picture and the pose sheet."""
    import asyncio

    from ..anim import rig_names
    from . import rigviz
    rt = await asyncio.to_thread(_anim_blender, "rigtest", rigged, [d])
    if not rt.get("ok"):
        raise RuntimeError(f"the rig test did not run: {rt.get('error') or 'no result'}")
    sk = rigviz.skeleton_picture(d / rt["pictures"]["rest"], rt["camera"], rt["bones"], d / "skeleton.png")
    sheet = rigviz.pose_sheet(d, rt["pictures"], rt["deformation"], d / "poses.png")
    names = [b["name"] for b in rt["bones"]]
    roles = rig_names.auto_map(names)
    rep = {"analysis": rt["analysis"], "deformation": rt["deformation"], "bones": len(names), "deform_bones": sum(1 for b in rt["bones"] if b["deform"]),
           "roles": roles, "missing_roles": [r for r in rig_names.REQUIRED if not roles.get(r)], "bone_names": names[:200]}
    return rep, [{"src": str(sk), "role": "preview", "name": "skeleton.png"}, {"src": str(sheet), "role": "rig_poses", "name": "poses.png"}]


def _rig_summary(what: str, rig: dict) -> str:
    dfm = rig.get("deformation") or {}
    sk = (rig.get("analysis") or {}).get("skin") or {}
    pose = ((rig.get("analysis") or {}).get("pose") or {}).get("type")
    return (f"{what}: {rig.get('bones')} bones ({pose or 'pose unknown'}), skin on {sk.get('coverage', 0):.1%} of the vertices, "
            f"{sk.get('more_than_4_influences', 0)} vertices over 4 influences; deformation test {dfm.get('passed', 0)}/{dfm.get('ran', 0)} poses "
            "passed" + ("" if not rig.get("missing_roles") else f"; bones not recognised for {', '.join(rig['missing_roles'])}")
            + ("; the mesh is unchanged" if rig.get("geometry_unchanged") else "; the MESH DIFFERS from the approved geometry") + "."
            + (" " + "; ".join(rig.get("warnings") or []) if rig.get("warnings") else ""))


class LocalAutoRig(JobProvider):
    """Automatic humanoid rig, local (anim/blender_autorig.py): a rig check from the front silhouette (legs apart, arms out in a T- or
    A-pose, neck, facing), a 22-bone Mixamo-named skeleton fitted to those landmarks, bone-heat weights (nearest-bone weights where heat
    leaves vertices empty), at most 4 influences, normalised. The mesh is not changed (rest positions compared). Then the 6-pose
    deformation test. settings: force (rig even when the check has warnings it cannot place joints around)."""
    key, stage, title = "blender_autorig", "rig", "3D Engine automatic humanoid rig (silhouette landmarks, bone-heat weights)"

    def available(self) -> dict:
        from ..services import find_blender
        return {"ok": bool(find_blender()), "reason": "" if find_blender() else "3D Engine (Blender) is not installed"}

    async def work(self, ctx: RunContext, job: dict) -> list[Output]:
        import asyncio
        import json as _json

        from .. import config as C, jobs
        geo, tex = _rig_source(ctx)
        src_v = tex or geo
        d = C.CACHE_DIR / "pipeline" / job["id"]
        d.mkdir(parents=True, exist_ok=True)
        (d / "cfg.json").write_text(_json.dumps({"force": bool(ctx.settings.get("force")), "replace_rig": True}), encoding="utf-8")
        await jobs.emit(job, progress=0.1, message=f"Rig check and automatic rig of {src_v['kind']} v{src_v['number']}")
        r = await asyncio.to_thread(_anim_blender, "autorig", store.file_path(src_v, "mesh"), [d / "rigged.glb", d / "cfg.json"])
        if not r.get("ok"):
            raise RuntimeError(r.get("error") or "the automatic rig failed")
        await jobs.emit(job, progress=0.6, message="Testing joint deformation (6 poses)")
        rep, files = await _rig_test(d / "rigged.glb", d / "test")
        rig = {**rep, "method": "automatic (silhouette landmarks + bone heat)", "rig_check": r.get("rig_check"), "weights": r.get("weights"),
               "geometry_unchanged": bool(r.get("geometry_unchanged")), "rest_deviation_m": r.get("rest_deviation_m"), "joints": r.get("joints"),
               "warnings": r.get("warnings") or []}
        return [Output("rig", [{"src": str(d / "rigged.glb"), "role": "mesh", "name": "rigged.glb"}] + files,
                       model="3D Engine auto rig (bone heat)", settings={"rig": rig, "geometry": geo["id"], "texture_set": tex["id"] if tex else None},
                       parent_id=geo["id"], summary=_rig_summary(f"Automatic rig of {src_v['kind']} v{src_v['number']}", rig))]


class Mesh2MotionRig(JobProvider):
    """A rig made by hand in Mesh2Motion (the Anim Studio): the pipeline sends the approved model to a Mesh2Motion character
    (POST /api/pipeline/projects/{pid}/mesh2motion); this takes that character's rigged version back, checks that it is the same mesh
    (triangles and size) and runs the same deformation test. settings: character, version (current or a number)."""
    key, stage, title = "mesh2motion_import", "rig", "Rig made by hand in Mesh2Motion (Anim Studio), imported and tested"

    def available(self) -> dict:
        from ..services import find_blender
        return {"ok": bool(find_blender()), "reason": "" if find_blender() else "3D Engine (Blender) is not installed"}

    async def work(self, ctx: RunContext, job: dict) -> list[Output]:
        import shutil

        from .. import config as C, jobs
        from ..anim import characters as CH
        geo, tex = _rig_source(ctx)
        cid = ctx.settings.get("character") or ((ctx.project.get("state") or {}).get("pipeline_m2m") or {}).get("character")
        if not cid:
            raise ValueError("no Mesh2Motion character: send the model to Mesh2Motion first, rig it there, then import")
        which = str(ctx.settings.get("version") or "current")
        f = CH.file_of(cid, which)
        if f.suffix.lower() not in (".glb", ".gltf"):
            raise ValueError(f"the Mesh2Motion version is {f.suffix}: export it as GLB")
        d = C.CACHE_DIR / "pipeline" / job["id"]
        d.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(f, d / "rigged.glb")
        await jobs.emit(job, progress=0.2, message=f"Testing the Mesh2Motion rig (character {cid}, version {which})")
        rep, files = await _rig_test(d / "rigged.glb", d / "test")
        same = await _same_mesh(store.file_path(tex or geo, "mesh"), d / "rigged.glb", (tex or geo)["id"])
        rig = {**rep, "method": "Mesh2Motion (by hand)", "character": cid, "character_version": which, "geometry_match": same,
               "geometry_unchanged": same["same"]}
        return [Output("rig", [{"src": str(d / "rigged.glb"), "role": "mesh", "name": "rigged.glb"}] + files, model="Mesh2Motion",
                       settings={"rig": rig, "geometry": geo["id"], "texture_set": tex["id"] if tex else None}, parent_id=geo["id"],
                       summary=_rig_summary(f"Mesh2Motion rig (character {cid}, version {which})", rig))]


class TripoRig(JobProvider):
    """Optional cloud rig (Tripo POST /v3/animations/rig-check, then /v3/animations/rig with model v3.0-20260909 and Mixamo bone names;
    docs read 23 Nov 2026). The approved model is uploaded; the rigged model is checked to be the same mesh and gets the same deformation
    test. settings: rig_type (default: what rig-check says), spec (mixamo | tripo | unity | unreal | actorcore | vrm)."""
    local = False
    key, stage, title = "tripo_rig", "rig", "Tripo auto rig v3.0 (cloud, uses Tripo credits)"
    MODEL = "v3.0-20260909"

    def available(self) -> dict:
        from . import tripo
        s = tripo.status()
        return {"ok": s["available"], "reason": s["reason"]}

    async def work(self, ctx: RunContext, job: dict) -> list[Output]:
        from .. import config as C, db
        from . import tripo
        geo, tex = _rig_source(ctx)
        src_v = tex or geo
        d = C.CACHE_DIR / "pipeline" / job["id"]
        d.mkdir(parents=True, exist_ok=True)
        old = db.get_job(ctx.settings["_retry_job"]) if ctx.settings.get("_retry_job") else None
        resume = ((old or {}).get("params") or {}).get("tripo_task")
        got = await tripo.rig_task(job, store.file_path(src_v, "mesh"), {"model": self.MODEL, "spec": ctx.settings.get("spec") or "mixamo",
                                                                         "rig_type": ctx.settings.get("rig_type")}, d, resume)
        rep, files = await _rig_test(Path(got["mesh"]), d / "test")
        same = await _same_mesh(store.file_path(src_v, "mesh"), got["mesh"], src_v["id"])
        rig = {**rep, "method": f"Tripo {self.MODEL}", "geometry_match": same, "geometry_unchanged": same["same"], "tripo": got["tripo"]}
        return [Output("rig", [{"src": got["mesh"], "role": "mesh", "name": "rigged.glb"}] + files, model=f"Tripo rig {self.MODEL}",
                       settings={"rig": rig, "geometry": geo["id"], "texture_set": tex["id"] if tex else None, "tripo": got["tripo"]},
                       parent_id=geo["id"],
                       summary=_rig_summary(f"Tripo rig (task {got['tripo']['task_id']}, {got['tripo'].get('credits_consumed')} credits, "
                                            f"rig type {got['tripo'].get('rig_type')})", rig))]


async def _anim_test(animated: Path, rig_v: dict, d: Path) -> tuple[dict, list[dict]]:
    import asyncio
    import json as _json

    from . import rigviz
    d.mkdir(parents=True, exist_ok=True)
    (d / "cfg.json").write_text(_json.dumps({}), encoding="utf-8")
    ac = await asyncio.to_thread(_anim_blender, "animcheck", animated, [d, d / "cfg.json"])
    if not ac.get("ok"):
        raise RuntimeError(f"the animation check did not run: {ac.get('error') or 'no result'}")
    sheet = rigviz.frame_sheet(d, ac["pictures"], d / "motion.png")
    same = await _same_mesh(store.file_path(rig_v, "mesh"), animated)
    return {**ac, "same_mesh_as_rig": same}, [{"src": str(sheet), "role": "preview", "name": "motion.png"}]


async def _bake_track(rig_v: dict, track: dict, opts: dict, d: Path) -> dict:
    import asyncio
    import json as _json
    (d / "track.json").write_text(_json.dumps(track), encoding="utf-8")
    (d / "opts.json").write_text(_json.dumps(opts), encoding="utf-8")
    r = await asyncio.to_thread(_anim_blender, "apply", store.file_path(rig_v, "mesh"), [d / "track.json", d / "animated.glb", d / "opts.json"],
                                1800, "blender_mocap.py")
    if not r.get("ok") or not (d / "animated.glb").is_file():
        raise RuntimeError(f"retargeting onto the rig failed: {r.get('error') or 'no result'}")
    return r


def _anim_summary(what: str, a: dict, rt: dict | None = None) -> str:
    w = (rt or {}).get("warnings") or []
    if isinstance(w, dict):                       # the retarget reports counts, e.g. {"frames_without_torso": 0}: only the non-zero ones
        w = [f"{k.replace('_', ' ')}: {v}" for k, v in w.items() if v]
    return (f"{what}: {a.get('frames')} frames at {a.get('fps')} fps ({a.get('seconds')} s), {a.get('moving_bones')} of {a.get('bones')} bones "
            f"move; skin stretched > 2x on at most {a.get('stretched_share_max', 0):.2%} of edges, squashed on {a.get('squashed_share_max', 0):.2%}; "
            f"{a.get('below_floor_m', 0) * 100:.1f} cm below the floor at worst; root travel {a.get('root_travel_m', 0):.2f} m."
            + (" Retarget: " + "; ".join(str(x) for x in w) + "." if w else ""))


class MoMaskMotion(JobProvider):
    """Text to motion, local: MoMask (HumanML3D, the Anim Studio's install) makes a 22-joint motion from the prompt; God's Eye
    post-processes it (speed, intensity, loop, in place), cleans it and retargets it onto the approved rig in Blender
    (anim/blender_mocap.py). Then the clip is measured over its frames. settings: prompt, style, duration_s (0 = MoMask decides, at most
    9.8 s), seed, in_place (default on), loop, speed, intensity, guidance, temperature."""
    key, stage, title = "momask_motion", "animation", "MoMask text-to-motion (local), retargeted onto the approved rig"

    def available(self) -> dict:
        from ..anim import momask
        from ..services import find_blender
        if not find_blender():
            return {"ok": False, "reason": "3D Engine (Blender) is not installed"}
        s = momask.status()
        return {"ok": bool(s.get("installed")), "reason": "" if s.get("installed") else "MoMask is not installed (Settings > Dependencies)"}

    async def work(self, ctx: RunContext, job: dict) -> list[Output]:
        import asyncio
        import random

        from .. import config as C, jobs
        from ..anim import momask, motion as M
        rig = next(v for v in ctx.inputs if v["group"] == "rig")
        p = ctx.settings
        text = momask.prompt_text(p.get("prompt", ""), p.get("style", ""))
        if not text:
            raise ValueError("write what the motion should be")
        d = C.CACHE_DIR / "pipeline" / job["id"]
        d.mkdir(parents=True, exist_ok=True)
        seed = int(p.get("seed") or random.randint(1, 99999))
        frames = int(round(float(p.get("duration_s") or 0) * 20))
        req = {"mode": "generate", "text": text, "frames": min(196, frames), "seed": seed, "cond_scale": float(p.get("guidance", 4.0)),
               "temperature": float(p.get("temperature", 1.0)), "variations": 1}
        await jobs.emit(job, progress=0.1, message=f"MoMask: \"{text[:80]}\"")
        r = await asyncio.to_thread(momask.run, req)
        if not r.get("ok"):
            raise RuntimeError(r.get("error") or "MoMask failed")
        smp = r["samples"][0]
        in_place = bool(p.get("in_place", True))
        fps = float(p.get("fps") or 30)
        joints = momask.postprocess(smp["joints"], 20.0, fps, float(p.get("speed", 1.0)), float(p.get("intensity", 1.0)), bool(p.get("loop")),
                                    in_place)
        track, clean_rep, _ = M.prepare_track(M.from_smpl22(joints, fps), {})
        await jobs.emit(job, progress=0.45, message=f"Retargeting {len(joints)} frames onto rig v{rig['number']}")
        name = (p.get("name") or text)[:60]
        rt = await _bake_track(rig, track, {"name": name, "mapping": p.get("mapping") or {}, "root_xy": "in_place" if in_place else "track",
                                            "vertical": "ground_lock"}, d)
        await jobs.emit(job, progress=0.75, message="Measuring the clip over its frames")
        a, files = await _anim_test(d / "animated.glb", rig, d / "check")
        return [Output("animation", [{"src": str(d / "animated.glb"), "role": "mesh", "name": "animated.glb"}] + files
                       + [{"src": str(d / "track.json"), "role": "track", "name": "track.json"}],
                       model="MoMask (HumanML3D) + 3D Engine retarget",
                       settings={"animation": a, "retarget": {k: rt.get(k) for k in ("action", "frames", "scene_fps", "seconds", "scale",
                                                                                      "facing_yaw_deg", "root_xy", "vertical", "mapping", "warnings")},
                                 "momask": {"device": r.get("device"), "seconds": r.get("seconds"), "seed": seed, "frames_20fps": smp.get("frames")},
                                 "cleaning": clean_rep, "rig": rig["id"], "in_place": in_place},
                       prompt=text, parent_id=rig["id"],
                       summary=_anim_summary(f"\"{text}\" (MoMask on {r.get('device')}, seed {seed}) on rig v{rig['number']}", a, rt))]


class StudioMotion(JobProvider):
    """A motion captured or generated in the Anim Studio (RGB Mocap, multi-camera or Prompt to motion), cleaned the same way and
    retargeted onto the approved rig. settings: character, motion, root_xy (in_place | track | track_from_start), vertical."""
    key, stage, title = "studio_motion", "animation", "Motion from the Anim Studio (mocap or saved MoMask), retargeted onto the rig"

    def available(self) -> dict:
        from ..services import find_blender
        return {"ok": bool(find_blender()), "reason": "" if find_blender() else "3D Engine (Blender) is not installed"}

    async def work(self, ctx: RunContext, job: dict) -> list[Output]:
        from .. import config as C, jobs
        from ..anim import characters as CH, motion as M
        rig = next(v for v in ctx.inputs if v["group"] == "rig")
        cid, mid = ctx.settings.get("character"), ctx.settings.get("motion")
        if not cid or not mid:
            raise ValueError("give the Anim Studio character and motion")
        meta = next((m for m in CH.load(cid).get("motions", []) if m["id"] == mid), None)
        if not meta:
            raise ValueError("no such motion in that character")
        d = C.CACHE_DIR / "pipeline" / job["id"]
        d.mkdir(parents=True, exist_ok=True)
        o = {k: ctx.settings[k] for k in ("root_xy", "vertical", "smooth", "fov_deg") if ctx.settings.get(k) is not None}
        track, clean_rep, root_rep = M.prepare_track(M.load_track(cid, mid), o)
        await jobs.emit(job, progress=0.3, message=f"Retargeting \"{meta['name']}\" onto rig v{rig['number']}")
        bo = {"name": meta["name"][:60], "mapping": ctx.settings.get("mapping") or {}, **{k: o[k] for k in ("root_xy", "vertical") if k in o}}
        rt = await _bake_track(rig, track, bo, d)
        a, files = await _anim_test(d / "animated.glb", rig, d / "check")
        return [Output("animation", [{"src": str(d / "animated.glb"), "role": "mesh", "name": "animated.glb"}] + files
                       + [{"src": str(d / "track.json"), "role": "track", "name": "track.json"}],
                       model=f"Anim Studio motion ({meta.get('source')}, {meta.get('model', '')}) + 3D Engine retarget",
                       settings={"animation": a, "retarget": {k: rt.get(k) for k in ("action", "frames", "scale", "root_xy", "vertical", "warnings")},
                                 "cleaning": clean_rep, "root_estimate": root_rep, "character": cid, "motion": mid, "rig": rig["id"]},
                       prompt=meta["name"], parent_id=rig["id"], summary=_anim_summary(f"\"{meta['name']}\" on rig v{rig['number']}", a, rt))]


TRIPO_PRESETS = ["preset:idle", "preset:walk", "preset:run", "preset:dive", "preset:climb", "preset:jump", "preset:slash", "preset:shoot",
                 "preset:hurt", "preset:fall", "preset:turn"]


class TripoRetarget(JobProvider):
    """Optional cloud motion presets (Tripo POST /v3/animations/retarget, up to 5 presets). Tripo retargets only onto its own rig task, so
    the current rig must have been made by the Tripo rig provider. settings: animations (preset names), in_place."""
    local = False
    key, stage, title = "tripo_retarget", "animation", "Tripo animation presets (cloud, uses Tripo credits; Tripo rigs only)"

    def available(self) -> dict:
        from . import tripo
        s = tripo.status()
        return {"ok": s["available"], "reason": s["reason"]}

    async def work(self, ctx: RunContext, job: dict) -> list[Output]:
        from .. import config as C, db
        from . import tripo
        rig = next(v for v in ctx.inputs if v["group"] == "rig")
        task = ((rig.get("settings") or {}).get("tripo") or {}).get("task_id")
        if not task:
            raise ValueError("Tripo animates only a rig Tripo made: rig with the Tripo rig provider first")
        presets = [x for x in (ctx.settings.get("animations") or ["preset:walk"]) if x in TRIPO_PRESETS][:5]
        if not presets:
            raise ValueError(f"animations must be among {', '.join(TRIPO_PRESETS)}")
        d = C.CACHE_DIR / "pipeline" / job["id"]
        d.mkdir(parents=True, exist_ok=True)
        old = db.get_job(ctx.settings["_retry_job"]) if ctx.settings.get("_retry_job") else None
        resume = ((old or {}).get("params") or {}).get("tripo_task")
        got = await tripo.retarget_task(job, task, {"animations": presets, "out_format": "glb", "animate_in_place": bool(ctx.settings.get("in_place"))},
                                        d, resume)
        a, files = await _anim_test(Path(got["mesh"]), rig, d / "check")
        return [Output("animation", [{"src": got["mesh"], "role": "mesh", "name": "animated.glb"}] + files, model="Tripo retarget",
                       settings={"animation": a, "tripo": got["tripo"], "rig": rig["id"], "presets": presets}, prompt=", ".join(presets),
                       parent_id=rig["id"],
                       summary=_anim_summary(f"Tripo presets {', '.join(presets)} (task {got['tripo']['task_id']}, "
                                             f"{got['tripo'].get('credits_consumed')} credits)", a))]


# ------------------------------------------------------------------ export (Batch 9): every file read back and compared (Test G)
EXPORT_FORMATS = ("glb", "gltf", "fbx", "obj", "stl", "usd", "blend")
EXPORT_PRESETS = ("generic", "unity", "unreal", "blender")


def _slug(name: str) -> str:
    import re
    return re.sub(r"[^a-z0-9]+", "_", (name or "asset").lower()).strip("_")[:48] or "asset"


def _engine_textures(tex: dict, preset: str, en: str, out: Path, size: int | None = None) -> list[str]:
    """The texture set as an engine expects it (the Export Studio's conventions): Unreal T_<Name>_BC / _N (DirectX normal: green
    flipped) / _ORM; Unity base colour, normal, MetallicSmoothness (R metallic, A smoothness = 1 - roughness) and Occlusion."""
    from PIL import Image, ImageOps
    def get(role):
        p = store.file_path(tex, f"map:{role}")
        return p if p and p.is_file() else None

    def load(p, mode):
        im = Image.open(p).convert(mode)
        return im.resize((size, size), Image.LANCZOS) if size and im.size != (size, size) else im
    base, nrm, orm = get("base_color"), get("normal"), get("occlusion_roughness_metallic")
    if not base:
        return []
    out.mkdir(parents=True, exist_ok=True)
    written = []
    if preset == "unreal":
        load(base, "RGB").save(out / f"T_{en}_BC.png"); written.append(f"T_{en}_BC.png")
        if nrm:
            r, g, b = load(nrm, "RGB").split()
            Image.merge("RGB", (r, ImageOps.invert(g), b)).save(out / f"T_{en}_N.png"); written.append(f"T_{en}_N.png")
        if orm:
            load(orm, "RGB").save(out / f"T_{en}_ORM.png"); written.append(f"T_{en}_ORM.png")
    elif preset == "unity":
        load(base, "RGB").save(out / f"{en}_BaseColor.png"); written.append(f"{en}_BaseColor.png")
        if nrm:
            load(nrm, "RGB").save(out / f"{en}_Normal.png"); written.append(f"{en}_Normal.png")
        if orm:
            ao, rough, metal = load(orm, "RGB").split()
            Image.merge("RGBA", (metal, metal, metal, ImageOps.invert(rough))).save(out / f"{en}_MetallicSmoothness.png")
            ao.save(out / f"{en}_Occlusion.png")
            written += [f"{en}_MetallicSmoothness.png", f"{en}_Occlusion.png"]
    return written


def _zip_dir(src: Path, dst: Path) -> Path:
    import zipfile
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(src.rglob("*")):
            if f.is_file():
                z.write(f, f.relative_to(src))
    return dst


class BlenderExport(JobProvider):
    """Export, local (process.py mode pipeline_export): the approved asset in the chosen formats (GLB, glTF, FBX, OBJ, STL in millimetres,
    USD, .blend) with an engine preset (Unity, Unreal, Blender or generic axes and units; engine-named textures for Unity and Unreal),
    then every file imported again and measured like the source (Test G). The source is the most complete approved file: the current
    animation (skeleton and clip), else the rig, else the textured mesh, else the mesh; the current texture set's material is put on it
    when that file was made before it. engine = unity_urp | unity_hdrp | unreal5: the Export Studio's package for a static mesh (LODs,
    convex collision, engine textures, Unity package or Unreal files) with its headless engine import check.
    settings: formats, preset, name, static, engine, lods (percent), tex, engine_check, bake_ao."""
    key, stage, title = "blender_export", "export", "3D Engine export (formats, engine presets, every file read back and compared)"

    def available(self) -> dict:
        from ..services import find_blender
        return {"ok": bool(find_blender()), "reason": "" if find_blender() else "3D Engine (Blender) is not installed"}

    async def work(self, ctx: RunContext, job: dict) -> list[Output]:
        import asyncio
        import json as _json
        import shutil

        from .. import blender, config as C, exportstudio as ES, jobs
        by = {v["group"]: v for v in ctx.inputs}
        geo, tex, rig, anim = by.get("geometry"), by.get("texture"), by.get("rig"), by.get("animation")
        st = ctx.settings
        formats = [f for f in (st.get("formats") or ["glb", "fbx"]) if f in EXPORT_FORMATS]
        preset = st.get("preset") or "generic"
        engine = st.get("engine") or "none"
        if not formats and engine == "none":
            raise ValueError(f"choose formats among {', '.join(EXPORT_FORMATS)} or an engine package")
        if preset not in EXPORT_PRESETS:
            raise ValueError(f"preset must be one of {', '.join(EXPORT_PRESETS)}")
        if engine not in ES.TARGETS:
            raise ValueError(f"engine must be one of {', '.join(ES.TARGETS)}")
        static = bool(st.get("static"))
        if engine != "none" and (rig or anim) and not static:
            raise ValueError("the engine package with LODs and collision is for static meshes: export the rigged character as FBX or GLB with "
                             "the unity or unreal preset, or tick 'static copy' for a statue")
        src_v = (None if static else anim) or (None if static else rig) or tex or geo
        made_with = None                               # the texture set baked into the rig / animation file, if any
        if src_v["kind"] == "rig":
            made_with = (src_v.get("settings") or {}).get("texture_set")
        elif src_v["kind"] == "animation":
            rv = store.version((src_v.get("settings") or {}).get("rig") or "") or {}
            made_with = (rv.get("settings") or {}).get("texture_set")
        mats_from = tex if tex and src_v["kind"] in ("rig", "animation") and made_with != tex["id"] else None
        slug = _slug(st.get("name") or ctx.project["name"])
        en = ES.engine_name(slug)
        d = C.CACHE_DIR / "pipeline" / job["id"]
        out = d / en
        if out.exists():
            shutil.rmtree(out)
        out.mkdir(parents=True, exist_ok=True)
        studio = d / "studio" / slug
        spec = {"src": str(store.file_path(src_v, "mesh")), "materials_from": str(store.file_path(mats_from, "mesh")) if mats_from else None,
                "out_dir": str(out / "files"), "name": en, "formats": formats, "preset": preset, "static": static,
                "studio_blend": str(studio / "model.blend") if engine != "none" else None}
        (d / "spec.json").write_text(_json.dumps(spec), encoding="utf-8")
        await jobs.emit(job, progress=0.05, message=f"Writing {', '.join(formats) or 'the engine source'} from {src_v['kind']} v{src_v['number']} "
                                                    f"({preset} preset) and reading every file back")
        r = await asyncio.to_thread(blender._run, ["pipeline_export", str(d / "spec.json")], 3600)
        tex_files = _engine_textures(tex, preset, en, out / "engine_textures") if tex and preset in ("unity", "unreal") else []
        engine_summary = None
        if engine != "none":
            if not tex:
                raise ValueError("the engine package needs the approved texture set")
            (studio / "textures").mkdir(parents=True, exist_ok=True)
            for role in ("base_color", "normal", "occlusion_roughness_metallic"):
                p = store.file_path(tex, f"map:{role}")
                if p and p.is_file():
                    shutil.copyfile(p, studio / "textures" / f"{role}.png")
            pbr = ((tex.get("settings") or {}).get("texture") or {}).get("pbr") or {}
            (studio / "report.json").write_text(_json.dumps({"retopo": {"pbr": pbr, "parts": []}, "pipeline": ctx.project["id"]}), encoding="utf-8")
            lods = [max(0.01, min(0.95, float(x) / 100)) for x in (st.get("lods") or [50, 25, 12])][:3]
            if any(b >= a for a, b in zip([1.0] + lods, lods)):
                raise ValueError("each LOD must keep fewer triangles than the one before it")
            await jobs.emit(job, progress=0.4, message=f"Engine package for {ES.TARGETS[engine]} (Export Studio: LODs, collision, engine textures"
                                                       + (", headless engine import check" if st.get("engine_check", True) else "") + ")")
            engine_summary = await ES.export(job, {"model": slug, "target": engine, "formats": [], "lods": lods, "tex": int(st.get("tex") or 2048),
                                                   "bake_ao": bool(st.get("bake_ao")), "validate": bool(st.get("engine_check", True))},
                                             studio, out / "engine")
        await jobs.emit(job, progress=0.9, message="Packing the export")
        files = []
        fd = out / "files"
        for fmt, rel in (r.get("files") or {}).items():
            p = fd / rel
            if fmt in ("gltf", "obj", "usd"):          # several files: one zip per format
                files.append({"src": str(_zip_dir(p.parent, d / f"{en}_{fmt}.zip")), "role": f"file:{fmt}", "name": f"{en}_{fmt}.zip"})
            else:                                       # the GLB is the version's "mesh" (the 3D view and its download), stored once
                files.append({"src": str(p), "role": "mesh" if fmt == "glb" else f"file:{fmt}", "name": p.name})
        if engine_summary and engine_summary.get("zip"):
            files.append({"src": str(out / "engine" / engine_summary["zip"]), "role": "engine", "name": engine_summary["zip"]})
        files.append({"src": str(_zip_dir(out, d / f"{en}_export.zip")), "role": "zip", "name": f"{en}_export.zip"})
        for v in (tex, rig, anim, geo):
            pv = store.file_path(v, "preview") if v else None
            if pv and pv.is_file():
                files.append({"src": str(pv), "role": "preview", "name": "preview.png"})
                break
        e = {"preset": preset, "formats": formats, "engine": engine, "static": static or bool(r.get("made_static")), "name": en,
             "source": {"id": src_v["id"], "kind": src_v["kind"], "number": src_v["number"]},
             "inputs": {k: (v["kind"], v["number"]) for k, v in by.items()}, "materials_from": r.get("materials_from"),
             "blender": {k: r.get(k) for k in ("source", "files", "reimport", "bytes", "errors", "warnings", "rigged", "animated", "seconds")},
             "engine_textures": tex_files,
             "engine_summary": {k: (engine_summary or {}).get(k) for k in ("target_name", "lods", "collision_pieces", "validation", "status",
                                                                            "triangles", "dimensions_m", "zip", "seconds")} if engine_summary else None}
        ok = [f for f in formats if not (r.get("reimport") or {}).get(f, {}).get("error") and f in (r.get("files") or {})]
        summary = (f"Exported {src_v['kind']} v{src_v['number']} as {', '.join(ok) or 'no file'} ({preset} preset"
                   + (", static copy" if e["static"] and (rig or anim) else "") + "); every file was read back in the 3D Engine and compared"
                   + (f"; engine package {ES.TARGETS[engine]}: {engine_summary.get('status')}" if engine_summary else "") + "."
                   + (" Errors: " + "; ".join(f"{k}: {v}" for k, v in (r.get("errors") or {}).items()) if r.get("errors") else ""))
        return [Output("export", files, model=f"3D Engine {r.get('blender', '')}", settings={"export": e}, parent_id=src_v["id"], summary=summary)]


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
           LocalRepair(), LocalOptimise(), LibraryImport(), LocalSegment(), LocalPartsEdit(), LocalRetopo(), LocalUV(), LocalTextureBake(), HunyuanPaint(), TripoTexture(),
           LocalTextureEdit(), LocalAutoRig(), Mesh2MotionRig(), TripoRig(), MoMaskMotion(), StudioMotion(), TripoRetarget(), BlenderExport()):
    REGISTRY[_p.stage].append(_p)


def _register_job_kind():
    from .. import jobs
    jobs.EXTRA_RUNNERS["pipeline_task"] = run_pipeline_task


_register_job_kind()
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
