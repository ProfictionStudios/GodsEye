"""3D model benchmark: the same picture (or the same four views) and the same seed through several 3D models, measured the same way.

Runs as an ordinary God's Eye job (kind "bench3d"), so it waits its turn in the GPU queue and shows in the job bar and Task Manager.
Every number is measured on this PC:
- time: wall-clock seconds of the generation in Davency
- VRAM: the GPU's memory in use, sampled every second during the generation (peak and the level before it started)
- outline match: the raw generated mesh's silhouette against the BiRefNet cut-out of each given picture, at the model's real size,
  after a 24-turn scan for the way the model faces (the same method as the Reference Studio / All Sides comparison)
- mesh validity: non-finite vertices, collapsed parts, open and non-manifold edges, separate pieces (3D Engine)
- size of the mesh, triangles, materials and which texture maps it carries
What is NOT scored: how good the surface looks, or texture quality. Those need your eyes, so the textured previews sit side by side.
The raw generator output is measured (before God's Eye's repair / retopology), so models are compared on what they generate.
"""
import asyncio
import json
import shutil
import time
from pathlib import Path

from PIL import Image

from .. import blender, comfy, config as C, db, jobs, services, views3d
from . import models3d as M

DIR = C.DATA_ROOT / "benchmarks"
STAGES = ["Cut out the pictures (BiRefNet)", "Generate with each model (Davency)", "Measure (3D Engine)", "Save the results"]
WIRED = ("trellis2_pixal3d", "pixal3d_mv", "hunyuan3d_2mv", "hunyuan3d_2mv_turbo", "hunyuan3d_2", "hunyuan3d_21")
ORBIT = ("front", "left", "back", "right")


def runnable(mid: str) -> tuple[bool, str]:
    m = M.MODELS.get(mid)
    if not m:
        return False, "unknown model"
    if mid not in WIRED:
        return False, "no benchmark graph for this model yet"
    if not m["files"] or any(not M._present(f) for f in m["files"]):
        return False, "not installed"
    return True, ""


def view_sets() -> list[dict]:
    """All Sides projects whose front, left, back and right views are approved: a ready four-view input."""
    out = []
    try:
        from ..allsides import approval
        from ..projectmemory import memory
        for p in memory.projects():
            pid = p.get("id")
            imgs = {v: approval.approved_image(pid, v) for v in ORBIT}
            if all(imgs.values()):
                out.append({"project": pid, "name": p.get("name"), "views": {v: imgs[v]["asset_id"] for v in ORBIT}})
    except Exception:  # noqa
        pass
    return out


class _VRAM:
    """Samples the GPU's used memory every second while a generation runs."""

    def __init__(self):
        self.base = None
        self.peak = 0
        self._stop = False
        self._task = None

    async def _loop(self):
        while not self._stop:
            g = await asyncio.to_thread(services.gpu_info)
            used = (g or {}).get("used_mb")
            if used is not None:
                self.base = used if self.base is None else self.base
                self.peak = max(self.peak, used)
            await asyncio.sleep(1.0)

    def start(self):
        self._task = asyncio.get_running_loop().create_task(self._loop())

    async def stop(self) -> dict:
        self._stop = True
        if self._task:
            await asyncio.wait([self._task], timeout=3)
        return {"before_mb": self.base, "peak_mb": self.peak or None, "added_mb": (self.peak - self.base) if self.base is not None and self.peak else None}


def _white(src: str, mask: str, dest: Path, size: int = 1024) -> str:
    """The object cut out by its BiRefNet mask, centred on white with a 10% margin (the input Hunyuan3D's own preprocessing makes)."""
    with Image.open(src) as im, Image.open(mask) as mk:
        im = im.convert("RGB")
        mk = mk.convert("L").resize(im.size)
        box = mk.point(lambda v: 255 if v > 127 else 0).getbbox() or (0, 0, im.width, im.height)
        crop, cm = im.crop(box), mk.crop(box)
        side = int(max(crop.size) / 0.8)
        canvas = Image.new("RGB", (side, side), (255, 255, 255))
        canvas.paste(crop, ((side - crop.width) // 2, (side - crop.height) // 2), cm)
        canvas.resize((size, size), Image.LANCZOS).save(dest)
    return str(dest)


async def _generate(j, mid: str, refs: dict, masks: dict, seed: int, tag: str, work: Path, prog) -> str:
    m = M.MODELS[mid]
    work.mkdir(parents=True, exist_ok=True)   # 20 Nov 2026: the Hunyuan3D input pictures were written into a folder that did not exist yet
    if mid == "trellis2_pixal3d":
        if "front" not in refs:
            raise ValueError("needs one picture")
        res = await comfy.run_workflow("3d", {"panel": views3d.PANEL}, seed, comfy.stage_input(refs["front"]), f"{tag}_{mid}", prog,
                                       timeout=2400, cancelled=lambda: j["cancel"])
        files = res["files"]
    elif mid == "pixal3d_mv":
        if not all(v in refs for v in ORBIT):
            raise ValueError("needs the four views front, left, back and right")
        info = views3d.compose({v: refs[v] for v in ORBIT}, {v: masks[v] for v in ORBIT}, work / "pixal_views")
        fov = await comfy.estimate_fov(comfy.stage_input(str(work / "pixal_views" / "views" / "front.png")))
        res = await comfy.run_workflow("3d_mv", {"panel": views3d.PANEL, "fov": round(fov, 2) if fov else 20.0}, seed, comfy.stage_input(info["sheet"]),
                                       f"{tag}_{mid}", prog, timeout=2400, cancelled=lambda: j["cancel"])
        files = res["files"]
    else:
        names = {}
        for v in (ORBIT if m["multiview"] else ("front",)):
            if v in refs:
                names[v] = comfy.stage_input(_white(refs[v], masks[v], work / f"white_{v}.png"))
        if m["multiview"] and len(names) < 2:
            raise ValueError("a multi-view model needs at least two views")
        if not names:
            raise ValueError("needs one picture")
        g = M.hunyuan_graph(mid, names, seed, f"3d/godseye/{tag}_{mid}")
        probs = await M.check_graph(g)
        if probs:
            raise RuntimeError("graph does not fit this Davency: " + "; ".join(probs))
        files = await comfy.run_api(g, timeout=2400)
    glbs = [f["path"] for f in files if str(f["path"]).lower().endswith(".glb") and Path(f["path"]).is_file()]
    if not glbs:
        raise RuntimeError("Davency finished but wrote no GLB")
    return glbs[-1]


async def outline_match(glb: str, masks: dict, out: Path) -> dict:
    """Silhouette overlap with every given picture, at the model's real size, after finding which way the model faces."""
    from .. import refstudio
    out.mkdir(parents=True, exist_ok=True)
    scan = (await blender.silhouettes(glb, str(out / "scan"), 256, scan=24))["scan"]
    shift = {"front": 0, "left": -90, "back": 180, "right": 90}
    refs = {v: Image.open(p) for v, p in masks.items() if v in shift}
    turns = {}
    try:
        for a in sorted(float(x) for x in scan):
            ious = []
            for v, rm in refs.items():
                b = (a + shift[v]) % 360
                key = min(scan, key=lambda s: min(abs(float(s) - b), 360 - abs(float(s) - b)))
                with Image.open(scan[key]) as sm:
                    try:
                        ious.append(refstudio.overlap(sm, rm, 240)[0])
                    except ValueError:
                        ious.append(0.0)
            turns[a] = sum(ious) / max(1, len(ious))
    finally:
        for r in refs.values():
            r.close()
    yaw = max(turns, key=turns.get) if turns else 0.0
    shot = await blender.silhouettes(glb, str(out), 512, yaw=yaw)
    sil, frames = shot["silhouettes"], shot.get("frames") or {}
    views = {}
    for v, mp in masks.items():
        if v not in sil:
            continue
        with Image.open(sil[v]) as sm, Image.open(mp) as rm:
            iou, diff = refstudio.overlap_framed(sm, frames[v], rm, v) if v in frames else refstudio.overlap(sm, rm)
        diff.save(out / f"diff_{v}.png")
        views[v] = round(iou, 3)
    vals = list(views.values())
    return {"yaw": yaw, "views": views, "score": round(100 * sum(vals) / len(vals)) if vals else None,
            "spread": round(max(vals) - min(vals), 3) if len(vals) > 1 else None, "method": "framed" if frames else "outline-box"}


def _mesh_facts(ver: dict) -> dict:
    h = ver.get("health") or {}
    iso = h.get("isolation") or {}
    parts = iso.get("parts") or []
    return {"triangles": ver.get("triangles"), "vertices": ver.get("vertices"), "objects": ver.get("objects"), "materials": ver.get("materials"),
            "texture_maps": ver.get("texture_roles") or [], "uv_layers": ver.get("uv_layers"), "size_m": ver.get("dimensions_m"),
            "nonfinite_vertices": h.get("nonfinite_vertices"), "collapsed_parts": h.get("degenerate_objects") or [],
            "open_edges": sum(p.get("open_edges", 0) for p in parts) if parts else None,
            "non_manifold_edges": sum(p.get("non_manifold_edges", 0) for p in parts) if parts else None,
            "pieces": sum(p.get("pieces", 0) for p in parts) if parts else None, "closed_parts": iso.get("closed_parts"), "parts": iso.get("total_parts"),
            "valid": not h.get("nonfinite_vertices") and not h.get("degenerate_objects") and (ver.get("triangles") or 0) > 0}


async def run(j: dict):
    p = j["params"]
    rid = j["id"]
    out = DIR / rid
    out.mkdir(parents=True, exist_ok=True)
    tag = f"bench_{int(time.time())}"
    refs = {}
    if p.get("views"):
        refs = {v: db.get_asset(a)["path"] for v, a in p["views"].items() if v in ORBIT and db.get_asset(a)}
    elif p.get("asset_id") and db.get_asset(p["asset_id"]):
        refs = {"front": db.get_asset(p["asset_id"])["path"]}
    if not refs:
        raise ValueError("the benchmark needs a picture or four approved views")
    for v, path in refs.items():
        shutil.copyfile(path, out / f"input_{v}{Path(path).suffix}")
    await jobs.ensure_comfy(j)
    await jobs.emit(j, stage=0, progress=0.02, message=f"Cutting out {len(refs)} picture(s) (BiRefNet)")
    names = {v: comfy.stage_input(path) for v, path in refs.items()}
    masks = dict(zip(names, await comfy.foreground_masks(list(names.values()), tag)))
    seed = int(p.get("seed") or 1234)
    results = []
    models = list(p["models"])
    for k, mid in enumerate(models):
        jobs.check(j)
        m = M.MODELS[mid]
        ok, why = runnable(mid)
        if not ok:
            results.append({"model": mid, "name": m["name"], "skipped": why})
            continue
        frac0 = 0.05 + 0.9 * k / len(models)

        async def prog(frac, msg, k=k, name=m["name"]):
            await jobs.emit(j, stage=1, progress=None if frac is None else 0.05 + 0.9 * (k + 0.75 * frac) / len(models), message=f"{name} ({k + 1}/{len(models)}): {msg}")
        await jobs.emit(j, stage=1, progress=frac0, message=f"{m['name']} ({k + 1}/{len(models)}): preparing the GPU")
        await jobs.gpu_prepare("3d")
        vram = _VRAM()
        vram.start()
        t0 = time.time()
        row = {"model": mid, "name": m["name"], "seed": seed, "inputs": sorted(refs)}
        try:
            glb = await _generate(j, mid, refs, masks, seed, tag, out / mid, prog)
            row["seconds"] = round(time.time() - t0, 1)
        except (jobs.JobCancelled, comfy.Cancelled):
            raise
        except Exception as e:  # noqa
            row["error"] = f"{type(e).__name__}: {e}"[:400]
            row["seconds"] = round(time.time() - t0, 1)
        finally:
            row["vram"] = await vram.stop()
        if "error" not in row:
            dest = out / mid / "raw.glb"
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(glb, dest)
            await jobs.emit(j, stage=2, progress=frac0 + 0.75 * 0.9 / len(models), message=f"{m['name']}: measuring the mesh and its outline (3D Engine)")
            try:
                ver = await blender.verify(str(dest))
                row["mesh"] = _mesh_facts(ver)
                row["outline"] = await outline_match(str(dest), masks, out / mid / "outline")
                await blender.wire(str(dest), str(out / mid / "preview.png"), 512, "textured")
                row["preview"] = f"{mid}/preview.png"
            except Exception as e:  # noqa
                row["measure_error"] = f"{type(e).__name__}: {e}"[:400]
        results.append(row)
        _save(rid, p, refs, results, done=False)
    await jobs.emit(j, stage=3, progress=0.98, message="Saving the benchmark")
    rec = _save(rid, p, refs, results, done=True)
    await jobs.finish(j, "done", result={"benchmark": rid, "results": [{k: r.get(k) for k in ("model", "seconds", "error", "skipped")} for r in results],
                                         "best": rec.get("best")})


def _save(rid: str, p: dict, refs: dict, results: list, done: bool) -> dict:
    scored = [r for r in results if (r.get("outline") or {}).get("score") is not None and (r.get("mesh") or {}).get("valid")]
    best = max(scored, key=lambda r: r["outline"]["score"])["model"] if scored else None
    rec = {"id": rid, "time": time.time(), "label": p.get("label") or "", "inputs": sorted(refs), "seed": p.get("seed") or 1234, "models": p["models"],
           "results": results, "done": done, "best": best,
           "best_rule": "highest outline match among valid meshes (texture and surface quality are not scored: compare the previews)"}
    (DIR / rid).mkdir(parents=True, exist_ok=True)
    (DIR / rid / "result.json").write_text(json.dumps(rec, indent=1), encoding="utf-8")
    return rec


def runs(limit: int = 30) -> list[dict]:
    out = []
    if DIR.is_dir():
        for f in sorted(DIR.glob("*/result.json"), key=lambda x: x.stat().st_mtime, reverse=True)[:limit]:
            try:
                out.append(json.loads(f.read_text(encoding="utf-8")))
            except ValueError:
                pass
    return out


def summary() -> dict:
    """Per model: its best and latest outline match over the saved benchmarks (for the model list)."""
    s: dict = {}
    for r in runs(100):
        for x in r.get("results", []):
            sc = (x.get("outline") or {}).get("score")
            if sc is None:
                continue
            e = s.setdefault(x["model"], {"runs": 0, "best": None, "latest": None, "inputs": None})
            e["runs"] += 1
            e["best"] = sc if e["best"] is None else max(e["best"], sc)
            if e["latest"] is None:
                e["latest"], e["inputs"] = sc, r.get("inputs")
    return s


async def start(p: dict) -> dict:
    models = [m for m in (p.get("models") or []) if m in M.MODELS]
    if not models:
        raise ValueError("choose at least one model")
    bad = [f"{M.MODELS[m]['name']}: {runnable(m)[1]}" for m in models if not runnable(m)[0]]
    if len(bad) == len(models):
        raise ValueError("none of these can run: " + "; ".join(bad))
    if not p.get("asset_id") and not p.get("views"):
        raise ValueError("give a picture or a set of four views")
    j = jobs.new_job("bench3d", {"asset_id": p.get("asset_id"), "views": p.get("views"), "models": models, "seed": int(p.get("seed") or 1234),
                                 "label": (p.get("label") or "")[:80], "prompt": "benchmark: " + ", ".join(M.MODELS[m]["name"] for m in models),
                                 "_stages": STAGES})
    await jobs.enqueue(j)
    return j


jobs.EXTRA_RUNNERS["bench3d"] = run
