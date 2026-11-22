"""Separate subjects in a reference picture (22 Nov 2026).

A picture with two views of one rock side by side was sent to single-view image-to-3D: the generator built both rocks as one hollow,
sub-millimetre skin, and the game-mesh rebuild crumpled it. The vision check had reported "two views shown" and the job went on anyway.
Image-to-3D generators (Tripo's guide says the same: "single subject per image") need one subject per picture, so a single-view job
now isolates the largest subject when the picture holds several clearly separate ones.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image

MAX_SIDE = 220          # the mask is labelled at this size (fast, and gaps under ~0.5 % of the picture are bridged)
MIN_SHARE = 0.25        # a component counts as a subject when it is at least this share of the largest one


def _foreground(img: Image.Image, mask_path: str | None) -> np.ndarray:
    if mask_path:
        with Image.open(mask_path) as m:
            return np.asarray(m.convert("L").resize(img.size)) > 127
    a = np.asarray(img.convert("RGB")).astype(np.int16)
    border = np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]])
    bg = np.median(border, axis=0)
    return np.abs(a - bg).sum(axis=2) > 40


def _label(mask: np.ndarray) -> list[dict]:
    h, w = mask.shape
    seen = np.zeros_like(mask, dtype=bool)
    out = []
    for y in range(h):
        for x in range(w):
            if not mask[y, x] or seen[y, x]:
                continue
            stack = [(y, x)]
            seen[y, x] = True
            n, y0, y1, x0, x1 = 0, y, y, x, x
            while stack:
                cy, cx = stack.pop()
                n += 1
                y0, y1, x0, x1 = min(y0, cy), max(y1, cy), min(x0, cx), max(x1, cx)
                for ny, nx in ((cy + 1, cx), (cy - 1, cx), (cy, cx + 1), (cy, cx - 1)):
                    if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        stack.append((ny, nx))
            out.append({"area": n, "box": (x0, y0, x1 + 1, y1 + 1)})
    return out


def find_subjects(img_path: str, mask_path: str | None = None) -> dict:
    """Clearly separate subjects in the picture, largest first: {"count", "subjects": [{"box": (x0, y0, x1, y1) in pixels, "share"}],
    "method"}."""
    with Image.open(img_path) as im:
        img = im.convert("RGB")
    fg = _foreground(img, mask_path)
    s = min(1.0, MAX_SIDE / max(img.size))
    sw, sh = max(1, round(img.size[0] * s)), max(1, round(img.size[1] * s))
    small = np.asarray(Image.fromarray(fg.astype(np.uint8) * 255).resize((sw, sh), Image.NEAREST)) > 127
    for _ in range(1):   # bridge hairline gaps inside one object (a crack, a thin handle)
        d = small.copy()
        d[1:, :] |= small[:-1, :]; d[:-1, :] |= small[1:, :]; d[:, 1:] |= small[:, :-1]; d[:, :-1] |= small[:, 1:]
        small = d
    comps = sorted(_label(small), key=lambda c: -c["area"])
    total = sw * sh
    if not comps:
        return {"count": 0, "subjects": [], "method": "mask" if mask_path else "background colour"}
    big = comps[0]["area"]
    keep = [c for c in comps if c["area"] >= MIN_SHARE * big and c["area"] >= 0.01 * total]
    subj = [{"box": tuple(int(round(v / s)) for v in c["box"]), "share": round(c["area"] / max(1, sum(k["area"] for k in keep)), 3)}
            for c in keep]
    return {"count": len(subj), "subjects": subj, "method": "BiRefNet mask" if mask_path else "background colour"}


def crop_subject(img_path: str, box: tuple, out_path: str, pad: float = 0.08) -> str:
    """The subject's box with a margin, centred on a square canvas filled with the picture's own background colour."""
    with Image.open(img_path) as im:
        img = im.convert("RGB")
    a = np.asarray(img).astype(np.int16)
    bg = tuple(int(v) for v in np.median(np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]]), axis=0))
    x0, y0, x1, y1 = box
    p = int(pad * max(x1 - x0, y1 - y0))
    crop = img.crop((max(0, x0 - p), max(0, y0 - p), min(img.size[0], x1 + p), min(img.size[1], y1 + p)))
    side = max(crop.size)
    canvas = Image.new("RGB", (side, side), bg)
    canvas.paste(crop, ((side - crop.size[0]) // 2, (side - crop.size[1]) // 2))
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path)
    return out_path
