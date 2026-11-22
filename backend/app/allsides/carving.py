"""Six-view geometry stage: the approved front, back, left, right, top AND bottom views shape the generated mesh.

Pixal3D multi-view can only be conditioned on four posed side views. After it has produced a mesh, all six approved views are used
as a visual hull: BiRefNet cuts out each view, the outline is placed on the model exactly as the comparison places it (side views by
height at the bottom centre, top / bottom by width at the centre, in the model's bounding box turned to the facing that matches the
side views best), slightly widened, and every generated face outside any view's outline is removed (Blender, run_carve). So the top
and bottom views remove geometry that the side views cannot see is wrong. A view that would remove more than a quarter of the
surface disagrees with the model and is skipped (reported), so one bad view cannot destroy the mesh.
"""
import time
from pathlib import Path

from PIL import Image, ImageFilter

from .. import blender, comfy, refstudio

ORBIT_SHIFT = {"front": 0, "left": -90, "back": 180, "right": 90}
DILATE = 0.02          # outline widened by 2% of the picture: views drawn independently are not pixel-exact


async def find_yaw(glb: str, masks: dict[str, str], work: Path) -> tuple[float, dict]:
    """The turn of the model that best matches the side views (24 steps), as the comparison finds it."""
    scan = (await blender.silhouettes(glb, str(work / "scan"), 256, scan=24))["scan"]
    refs = {v: Image.open(masks[v]) for v in ORBIT_SHIFT if v in masks}
    turns = {}
    for a in sorted(float(x) for x in scan):
        ious = []
        for v, im in refs.items():
            b = (a + ORBIT_SHIFT[v]) % 360
            key = min(scan, key=lambda s: min(abs(float(s) - b), 360 - abs(float(s) - b)))
            with Image.open(scan[key]) as sm:
                try:
                    ious.append(refstudio.overlap(sm, im, 240)[0])
                except ValueError:
                    ious.append(0.0)
        turns[a] = sum(ious) / max(1, len(ious))
    for im in refs.values():
        im.close()
    return (max(turns, key=turns.get) if turns else 0.0), turns


async def carve(raw_glb: str, views: dict[str, str], out_glb: str, work: Path) -> dict:
    """views: {view: picture path} (the approved views). Writes out_glb; returns the carving report."""
    work.mkdir(parents=True, exist_ok=True)
    order = [v for v in ("front", "back", "left", "right", "top", "bottom") if v in views]
    names = [comfy.stage_input(views[v]) for v in order]
    masks = dict(zip(order, await comfy.foreground_masks(names, f"carve_{int(time.time())}")))
    yaw, turns = await find_yaw(raw_glb, masks, work)
    spec = {"yaw": yaw, "max_view_share": 0.25, "views": {}}
    for v in order:
        with Image.open(masks[v]) as m:
            m = m.convert("L").point(lambda x: 255 if x > 127 else 0)
            box = m.getbbox()
            if not box:
                continue
            k = max(3, int(max(m.size) * DILATE) | 1)
            d = m.filter(ImageFilter.MaxFilter(k))
            path = work / f"mask_{v}.png"
            d.save(path)
            spec["views"][v] = {"mask": str(path), "box": list(box), "size": list(m.size)}
    import json
    sp = work / "carve_spec.json"
    sp.write_text(json.dumps(spec), encoding="utf-8")
    rep = await blender.carve(raw_glb, str(sp), out_glb)
    rep.update(yaw=yaw, views_used=[v for v, r in (rep.get("views") or {}).items() if r.get("used")],
               views_skipped=[v for v, r in (rep.get("views") or {}).items() if not r.get("used")])
    return rep
