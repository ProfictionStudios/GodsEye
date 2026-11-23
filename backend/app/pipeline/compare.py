"""Reference comparison of a pipeline mesh version (Batch 10): does the model look like its reference pictures?

For each view the approved reference holds (front, and left / back / right in a multi-view set):
  - outline: the model's orthographic silhouette at its real size against the BiRefNet cut-out of the picture (refstudio.overlap_framed,
    the All Sides comparison's measure: IoU, side views by height and aligned at the bottom);
  - colour: the model's own flat texture colours from the same camera against the picture (fidelity.view_delta_e, CIE76 Delta E).
The front of a pipeline model is the view from -Y (the generator builds it facing the picture's camera), so the model is not turned.
Proportions: the model's width / height in each view against the cut-out's.
Recorded as a "reference" validation of the version. It is a report for the user: it never gates and never certifies geometry.
"""
from __future__ import annotations

import time
from pathlib import Path

from PIL import Image

from .. import blender, comfy, config as C, fidelity, jobs, refstudio
from ..projectmemory import memory
from . import store

VIEWS = ("front", "left", "back", "right")


def pictures(pid: str) -> dict[str, Path]:
    ref = store.current(pid, "reference")
    out = {}
    if ref:
        for v in VIEWS:
            p = store.file_path(ref, "picture" if v == "front" else f"view_{v}")
            if p and p.is_file():
                out[v] = p
    return out


async def start(vid: str) -> dict:
    v = store.version(vid)
    if not v or not store.file_path(v, "mesh"):
        raise ValueError("a mesh version is needed")
    if not pictures(v["project_id"]):
        raise ValueError("no approved reference picture to compare with")
    j = jobs.new_job("pipeline_compare", {"version": vid, "_stages": ["Compare with the reference"],
                                          "prompt": f"compare {v['kind']} v{v['number']} with the reference"})
    await jobs.enqueue(j)
    return j


def _aspect(mask: Image.Image) -> float | None:
    bb = mask.convert("L").point(lambda x: 255 if x > 127 else 0).getbbox()
    return (bb[2] - bb[0]) / max(bb[3] - bb[1], 1) if bb else None


async def run(j: dict):
    v = store.version(j["params"]["version"])
    pid = v["project_id"]
    pics = pictures(pid)
    out = C.CACHE_DIR / "pipeline" / j["id"]
    out.mkdir(parents=True, exist_ok=True)
    await jobs.emit(j, status="running", stage=0, progress=0.05, message=f"Cutting out {len(pics)} reference picture(s) (BiRefNet)")
    await jobs.ensure_comfy(j)
    masks = dict(zip(pics, await comfy.foreground_masks([comfy.stage_input(str(p)) for p in pics.values()], f"pcmp_{int(time.time())}")))
    await jobs.emit(j, progress=0.5, message="3D Engine: the model's outline and flat colours from each side")
    shot = await blender.silhouettes(str(store.file_path(v, "mesh")), str(out), 512, yaw=0.0)
    sil, frames, colours = shot["silhouettes"], shot.get("frames") or {}, shot.get("colours") or {}
    views, colour_views = {}, {}
    for w, mp in masks.items():
        try:
            with Image.open(sil[w]) as sm, Image.open(mp) as rm:
                iou, diff = refstudio.overlap_framed(sm, frames[w], rm, w)
                ra = _aspect(rm)
                x0, y0, x1, y1 = frames[w]
                ma = (x1 - x0) / max(y1 - y0, 1e-9)
            diff.save(out / f"diff_{w}.png")
            views[w] = {"iou": round(iou, 3), "aspect_model": round(ma, 3), "aspect_picture": round(ra, 3) if ra else None,
                        "aspect_change": round(ma / ra - 1, 3) if ra else None, "diff": str(out / f"diff_{w}.png")}
            if colours.get(w):
                colour_views[w] = fidelity.view_delta_e(str(pics[w]), mp, colours[w])
                if colour_views[w]:
                    views[w]["colour_delta_e"] = colour_views[w]["delta_e_median"]
        except Exception as e:  # noqa
            views[w] = {"error": f"{type(e).__name__}: {e}"[:200]}
    ious = [r["iou"] for r in views.values() if "iou" in r]
    score = round(100 * sum(ious) / len(ious)) if ious else None
    colour = fidelity.summary(colour_views)
    chk = __import__("app.pipeline.validators", fromlist=["chk"]).chk
    checks = [chk(f"outline match, {w} (IoU at real size)", r.get("iou", r.get("error")), f">= {refstudio.PASS_VIEW / 100:.2f}",
                  (r.get("iou") or 0) * 100 >= refstudio.PASS_VIEW, gate=False,
                  note=(f"width/height {r['aspect_model']} (picture {r['aspect_picture']})" + (f", colour Delta E {r['colour_delta_e']}"
                        if r.get("colour_delta_e") is not None else "")) if "iou" in r else "")
              for w, r in views.items()]
    checks.append(chk("outline match, mean of the views (%)", score, f">= {refstudio.PASS_SCORE}", (score or 0) >= refstudio.PASS_SCORE, gate=False))
    if colour:
        checks.append(chk("colour difference, median of the views (Delta E)", colour["delta_e_median"], "<= 20 (10 = a clear difference)",
                          colour["delta_e_median"] <= 20, gate=False, note=colour["verdict"]))
    rep = {"views": views, "score": score, "colour": colour, "pictures": list(pics), "method": "refstudio.overlap_framed + fidelity.view_delta_e"}
    store.add_validation(pid, version_id=v["id"], run_id=None, kind="reference", checks=checks, summary=__import__("json").dumps(rep))
    memory.event(pid, "stage", f"{v['kind']} v{v['number']} compared with the reference: outline {score}%"
                 + (f", colour Delta E {colour['delta_e_median']}" if colour else "") + " (" +
                 ", ".join(f"{w} {r['iou']:.0%}" for w, r in views.items() if "iou" in r) + ")", {"version": v["id"]})
    await jobs.finish(j, "done", result={"version": v["id"], "score": score, "views": views, "colour": colour})


jobs.EXTRA_RUNNERS["pipeline_compare"] = run
