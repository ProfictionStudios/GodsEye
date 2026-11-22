"""Image checks for All Sides. Every check names its method; nothing is turned into an invented overall score.

Measured (Pillow + BiRefNet cut-out masks):
  - cut off at the edge: the object's mask touches the picture border
  - resolution: the picture's own size
  - sharpness: variance of the Laplacian over the object, compared with the original upload
  - colour: Bhattacharyya similarity of the object's colour histogram with the original's
  - proportions between views: width/height of front vs back and left vs right; depth/width from the top view vs from the sides
Judged by Demon (local vision model), labelled as its opinion:
  - parts list of the original and, per view, which listed parts are missing; extra parts; same object or not
"""
import math
from pathlib import Path

from PIL import Image, ImageFilter, ImageStat

from .. import comfy

VIEWS = ("front", "back", "left", "right", "top", "bottom")
MIN_SIDE = 768
EDGE = 0.005            # mask within 0.5% of the border = touching it
SHARP_MIN = 0.40        # less than 40% of the original's sharpness = blurry
COLOUR_MIN = 0.80       # Bhattacharyya coefficient of the colour histograms
RATIO_TOL = 0.15        # proportions between views may differ by 15%


async def masks(paths: list[str], tag: str) -> list[str]:
    return await comfy.foreground_masks([comfy.stage_input(p) for p in paths], tag)


def _mask(mask_path: str, size) -> Image.Image:
    return Image.open(mask_path).convert("L").resize(size, Image.BILINEAR).point(lambda v: 255 if v > 127 else 0)


def measure(img_path: str, mask_path: str) -> dict:
    with Image.open(img_path) as im:
        im = im.convert("RGB")
        W, H = im.size
        m = _mask(mask_path, im.size)
        box = m.getbbox()
        if not box:
            return {"width": W, "height": H, "empty": True}
        touches = [s for s, hit in (("left", box[0] <= W * EDGE), ("top", box[1] <= H * EDGE), ("right", box[2] >= W * (1 - EDGE)),
                                    ("bottom", box[3] >= H * (1 - EDGE))) if hit]
        lap = im.convert("L").filter(ImageFilter.Kernel((3, 3), [0, 1, 0, 1, -4, 1, 0, 1, 0], scale=1, offset=128))
        sharp = ImageStat.Stat(lap, m.filter(ImageFilter.MinFilter(5))).var[0]   # inside the object only (shrunk: no outline edge)
        small, sm = im.resize((256, round(256 * H / W))), m.resize((256, round(256 * H / W)))
        hist = [0] * 64
        for (r, g, b), k in zip(small.getdata(), sm.getdata()):
            if k:
                hist[(r >> 6) * 16 + (g >> 6) * 4 + (b >> 6)] += 1
        n = sum(hist) or 1
        return {"width": W, "height": H, "bbox": list(box), "obj_w": box[2] - box[0], "obj_h": box[3] - box[1],
                "aspect": round((box[2] - box[0]) / max(1, box[3] - box[1]), 4), "touches": touches, "sharpness": round(sharp, 1),
                "hist": [round(x / n, 5) for x in hist]}


def colour_similarity(h1: list, h2: list) -> float:
    return round(sum(math.sqrt(a * b) for a, b in zip(h1, h2)), 3)


def picture_checks(view: str, meas: dict, orig: dict | None) -> dict:
    """Problems found by measuring one view (against the original where that makes sense)."""
    probs, info = [], {}
    if meas.get("empty"):
        return {"problems": ["no object found in the picture (BiRefNet cut-out was empty)"], "info": {}}
    if meas["touches"]:
        probs.append(f"object cut off at the {' and '.join(meas['touches'])} edge")
    if min(meas["width"], meas["height"]) < MIN_SIDE:
        probs.append(f"low resolution: {meas['width']}x{meas['height']} (under {MIN_SIDE} px)")
    if orig and not orig.get("empty"):
        ratio = meas["sharpness"] / orig["sharpness"] if orig["sharpness"] else None
        sim = colour_similarity(meas["hist"], orig["hist"])
        info.update(sharpness_vs_original=round(ratio, 2) if ratio else None, colour_similarity=sim)
        if ratio is not None and ratio < SHARP_MIN:
            probs.append(f"blurrier than the original (sharpness {ratio:.0%} of the original's)")
        if sim < COLOUR_MIN:
            probs.append(f"colours differ from the original (histogram similarity {sim:.2f}, expected at least {COLOUR_MIN})")
    return {"problems": probs, "info": info}


def proportion_checks(meas: dict[str, dict]) -> dict[str, list[str]]:
    """Every view is framed on its own, so only ratios are compared: front and back must have the same width/height, left and
    right too, and the depth/width ratio seen from above must match the one the side views give."""
    out = {v: [] for v in meas}
    ok = {v: m for v, m in meas.items() if m and not m.get("empty")}

    def pair(a, b, what):
        if a in ok and b in ok:
            ra, rb = ok[a]["aspect"], ok[b]["aspect"]
            d = abs(ra - rb) / max(ra, rb)
            if d > RATIO_TOL:
                for v, o in ((a, b), (b, a)):
                    out[v].append(f"{what}: width/height {ok[v]['aspect']:.2f} here vs {ok[o]['aspect']:.2f} in the {o} view ({d:.0%} apart)")
    pair("front", "back", "proportions")
    pair("left", "right", "proportions")
    side = next((v for v in ("left", "right") if v in ok), None)
    face = next((v for v in ("front", "back") if v in ok), None)
    if side and face:
        dw = ok[side]["aspect"] / ok[face]["aspect"]      # (depth/height) / (width/height) = depth/width
        for v in ("top", "bottom"):
            if v in ok:
                dw_top = ok[v]["obj_h"] / max(1, ok[v]["obj_w"])
                d = abs(dw - dw_top) / max(dw, dw_top)
                if d > RATIO_TOL:
                    out[v].append(f"depth/width {dw_top:.2f} seen from {'above' if v == 'top' else 'below'} vs {dw:.2f} from the {side} and {face} views ({d:.0%} apart)")
    return out


# ------------------------------------------------------------------ Demon: parts list and missing parts
PARTS_Q = ("This picture shows {obj}. List every distinct visible component of it that a viewer would notice if it were missing "
           "(for example blades, grille, knobs, wheels, rotor, windows, logo plate, handle). At most 12. For each one say what it looks like "
           "and how it appears from each of the six directions: front, back, left, right, top, bottom ('hidden' if it cannot be seen from "
           "that side; describe how it looks when it is seen edge-on or through something, e.g. 'blades seen edge-on as angled fins behind "
           "the grille'). Think about what really blocks the view: a part is hidden only if something SOLID covers ALL of it from that side. "
           "See-through parts (wire grilles, cages, glass, mesh, spokes) do not hide what is behind them, and a part that is wider than the "
           "part in front of it still shows around its edges (e.g. fan blades seen from behind show through the rear grille around the motor). "
           "Reply ONLY JSON:{{\"object\": str, \"components\": [{{\"name\": str, \"look\": str, \"views\": {{\"front\": str, "
           "\"back\": str, \"left\": str, \"right\": str, \"top\": str, \"bottom\": str}}}}]}}")
CHECK_Q = ("Picture 1 is the original reference of {obj}. Picture 2 should show the SAME object seen from the {view} ({how}). "
           "These components should be visible from that side: {expect}. Look carefully at picture 2. Reply ONLY JSON: "
           "{{\"same_object\": true|false, \"camera\": one of \"front\", \"back\", \"left side\", \"right side\", \"top\", \"bottom\", "
           "\"three-quarter\", \"components\": [{{\"name\": str, \"status\": \"visible\" | \"occluded\" | \"missing\", \"note\": str}}] (one entry per listed "
           "component: visible = drawn and seen; occluded = correctly hidden from this side by another part of the object; missing = it should "
           "be seen from this side but it is not drawn or is drawn wrongly), "
           "\"extra_parts\": [str] (parts in picture 2 that the original does not have), \"differences\": [str]}}")
IMPACT_Q = ("Picture 1 is the corrected {view} view of {obj}. Picture 2 is the original reference. {others} The user asked for this correction: "
            "\"{request}\". Does the correction change the object's structure (add, remove, move or reshape a component) in a way that other "
            "views would also have to show? Reply ONLY JSON: {{\"structural_change\": true|false, \"affects_views\": [names of other views "
            "among front, back, left, right, top, bottom that would need the same change], \"explanation\": str}}")


HIDDEN = ("hidden", "not visible", "not seen", "invisible", "cannot be seen", "can't be seen", "none", "n/a")


def hidden(text) -> bool:
    """Demon writes e.g. 'Hidden behind the fan blades and grille.': anything that starts like that means not visible from this side."""
    t = str(text or "").strip().lower()
    return not t or any(t.startswith(h) for h in HIDDEN)


def expected(components: list[dict], view: str) -> list[dict]:
    return [c for c in components if not hidden((c.get("views") or {}).get(view))]


def must_show(components: list[dict], view: str) -> str:
    exp = expected(components, view)
    return "; ".join(f"{c['name']} ({c['views'][view]})" for c in exp)


def missing_from(check: dict, components: list[dict], view: str) -> list[str]:
    names = {c["name"].lower() for c in expected(components, view)}
    # only 'missing' fails a view: a part Demon calls occluded (hidden by another part from this side) is not an error
    return [c.get("name") for c in check.get("components") or [] if str(c.get("name", "")).lower() in names
            and (str(c.get("status", "")).lower() == "missing" or ("status" not in c and c.get("visible") is False))]
