"""Colour fidelity of a model against its reference views (22 Nov 2026).

The six-view comparison measured only the OUTLINE: a model with misplaced parts inside its silhouette or wrong colours still scored well
(the broken parts-route desk fan: 64%). This measures the colour separately, per view: the model's own texture colours rendered flat
(no lighting) from exactly the comparison's camera, against the view picture, both cropped to the object and compared pixel by pixel
where both show the object, as a CIE76 colour difference (Delta E in CIE Lab). Lower is better: about 2-3 is barely visible, 10 is a
clear difference, 25+ is a different colour. Pure PIL (the backend has no numpy).
"""
import math
from pathlib import Path

from PIL import Image, ImageCms

_SRGB = ImageCms.createProfile("sRGB")
_LAB = ImageCms.createProfile("LAB")
_TO_LAB = ImageCms.buildTransformFromOpenProfiles(_SRGB, _LAB, "RGB", "LAB")
SIZE = 160


def _crop(im: Image.Image, mask: Image.Image) -> tuple[Image.Image, Image.Image] | None:
    bb = mask.point(lambda v: 255 if v > 127 else 0).getbbox()
    if not bb:
        return None
    return im.crop(bb), mask.crop(bb)


def view_delta_e(ref_png: str, ref_mask_png: str, render_rgba_png: str) -> dict | None:
    """Median and 90th-percentile Delta E between a reference view and the model's flat colour render of that view."""
    with Image.open(ref_png) as r0, Image.open(ref_mask_png) as m0, Image.open(render_rgba_png) as g0:
        ref = r0.convert("RGB"); rmask = m0.convert("L").resize(ref.size)
        g = g0.convert("RGBA"); gmask = g.getchannel("A"); gren = g.convert("RGB")
        a, b = _crop(ref, rmask), _crop(gren, gmask)
        if not a or not b:
            return None
        (rc, rm), (gc, gm) = a, b
        W = SIZE
        H = max(8, int(round(SIZE * rc.height / max(rc.width, 1))))
        rc, rm = rc.resize((W, H), Image.BILINEAR), rm.resize((W, H), Image.NEAREST)
        gc, gm = gc.resize((W, H), Image.BILINEAR), gm.resize((W, H), Image.NEAREST)
        rl, gl = ImageCms.applyTransform(rc, _TO_LAB), ImageCms.applyTransform(gc, _TO_LAB)
    des = []
    for (L1, a1, b1), (L2, a2, b2), m1, m2 in zip(rl.getdata(), gl.getdata(), rm.getdata(), gm.getdata()):
        if m1 > 127 and m2 > 127:
            # PIL's 8-bit Lab: L 0-255 means 0-100; a and b are stored with a +128 offset (neutral grey = 128, 128), so their
            # differences are taken directly (checked 22 Nov 2026: sRGB red -> a 209 = +81, green -> 80 = -48)
            des.append(math.sqrt(((L1 - L2) * 100 / 255) ** 2 + (a1 - a2) ** 2 + (b1 - b2) ** 2))
    if len(des) < 50:
        return None
    des.sort()
    return {"delta_e_median": round(des[len(des) // 2], 1), "delta_e_p90": round(des[int(len(des) * 0.9)], 1), "pixels": len(des)}


def summary(per_view: dict) -> dict | None:
    vals = [v["delta_e_median"] for v in per_view.values() if v]
    if not vals:
        return None
    vals.sort()
    med = vals[len(vals) // 2]
    return {"delta_e_median": med, "views": len(vals),
            "verdict": "close" if med <= 10 else "noticeably different" if med <= 20 else "different colours",
            "method": "CIE76 Delta E between each view picture and the model's flat (unlit) texture colours from the same camera, "
                      "over the pixels where both show the object; lower is better (10 = a clear difference)"}
