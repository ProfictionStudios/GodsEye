"""Multi-view input for 3D generation: the four orbit views (front, left, back, right) Pixal3D multi-view expects.

Missing views are drawn from the reference picture by MiniMax H3 edit (enhancer off: with it on, a 'left side' request came
back as a three-quarter view in testing). Each view is cut out with BiRefNet, then all views are framed CONSISTENTLY: the
camera orbits at one height, so the object's height is the one size every view shares. Every view is scaled to the same
object height and centred on black, and the widest extent over all views spans 1/1.1 of the frame (the rig's framing).
Pure PIL (the backend has no numpy).
"""
from pathlib import Path
from PIL import Image

ORDER = ("front", "left", "back", "right")
KEEP = ("Keep exactly the same object: same shape, proportions, colours, materials and every detail. The camera is exactly level with the "
        "middle of the object (zero elevation, like an orthographic elevation drawing): the top surface must NOT be visible. "
        "The whole object visible and centred, plain light grey studio background, soft even light, no shadow.")
PROMPTS = {   # orientation as the multi-view rig defines it: 'left' = camera at the object's left side, its front points to image-left
    "front": "Show this object from straight in front (front view, the front faces the camera). " + KEEP,
    "left": "Show this object's left side: a 90-degree side view where the front of the object points to the LEFT edge of the image. " + KEEP,
    "back": "Show this object from directly behind (back view, rotated 180 degrees). " + KEEP,
    "right": "Show this object's right side: a 90-degree side view where the front of the object points to the RIGHT edge of the image. " + KEEP,
}
PANEL = 1024
PAD = 1.1


def _cutout(img_path: str, mask_path: str):
    """(object on black, soft mask, bounding box x0, y0, x1, y1 of the mask)."""
    im = Image.open(img_path).convert("RGB")
    m = Image.open(mask_path).convert("L").resize(im.size, Image.LANCZOS)
    box = m.point(lambda v: 255 if v > 127 else 0).getbbox()
    if not box or (box[2] - box[0]) * (box[3] - box[1]) < 400:
        raise ValueError(f"no object found in {Path(img_path).name}")
    on_black = Image.composite(im, Image.new("RGB", im.size, (0, 0, 0)), m)
    return on_black, box


def compose(views: dict[str, str], masks: dict[str, str], out_dir: Path) -> dict:
    """Write out_dir/views/<view>.png (framed panels) and out_dir/views/sheet.png (4 panels side by side). Returns the framing used."""
    vd = out_dir / "views"
    vd.mkdir(parents=True, exist_ok=True)
    cut = {v: _cutout(views[v], masks[v]) for v in ORDER if v in views}
    # common object height so the widest extent of any view fits 1/PAD of the panel
    ratios = [(b[2] - b[0]) / max(b[3] - b[1], 1) for _, b in cut.values()]
    target_h = PANEL / PAD / max(1.0, max(ratios))
    sheet = Image.new("RGB", (PANEL * 4, PANEL), (0, 0, 0))
    info = {}
    for i, v in enumerate(ORDER):
        if v not in cut:
            continue
        img, (x0, y0, x1, y1) = cut[v]
        s = target_h / (y1 - y0)
        w, h = max(1, round((x1 - x0) * s)), max(1, round((y1 - y0) * s))
        piece = img.crop((x0, y0, x1, y1)).resize((w, h), Image.LANCZOS)
        panel = Image.new("RGB", (PANEL, PANEL), (0, 0, 0))
        panel.paste(piece, ((PANEL - w) // 2, (PANEL - h) // 2))
        panel.save(vd / f"{v}.png")
        sheet.paste(panel, (i * PANEL, 0))
        info[v] = {"scale": round(s, 4), "object_px": [w, h], "source": Path(views[v]).name}
    sheet.save(vd / "sheet.png")
    return {"sheet": str(vd / "sheet.png"), "panel": PANEL, "object_height_px": round(target_h), "views": info}
