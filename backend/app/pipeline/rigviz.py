"""Pictures for the rig and animation stages (Batch 8), drawn from what Blender measured: the skeleton over the rest-pose picture, a sheet of
the deformation-test poses with their verdicts, and a sheet of animation frames. Pillow only; no measurement is made here."""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

POSE_ORDER = ["rest", "arm_raise", "elbow_bend", "knee_bend", "leg_raise", "spine_twist", "head_turn"]


def _to_px(cam: dict, x: float, z: float) -> tuple[float, float]:
    res, size = cam["res"], cam["size"]
    cx, cz = cam["center"]
    return ((x - cx) / size + 0.5) * res, (0.5 - (z - cz) / size) * res


def skeleton_picture(rest_png: Path, cam: dict, bones: list[dict], out: Path) -> Path:
    """The rest pose seen from the front with every bone drawn from its head to its tail (deforming bones gold, end bones grey)."""
    im = Image.open(rest_png).convert("RGB")
    d = ImageDraw.Draw(im)
    for b in bones:
        h, t = _to_px(cam, b["head"][0], b["head"][2]), _to_px(cam, b["tail"][0], b["tail"][2])
        col = (240, 190, 60) if b.get("deform", True) else (160, 160, 160)
        d.line([h, t], fill=col, width=3)
        d.ellipse([h[0] - 4, h[1] - 4, h[0] + 4, h[1] + 4], fill=(255, 255, 255), outline=col)
    im.save(out)
    return out


def pose_sheet(d: Path, pictures: dict, deformation: dict, out: Path, cell: int = 300) -> Path:
    """The rest pose and the six test poses side by side, each labelled with its measured verdict."""
    verdict = {t["test"]: t for t in (deformation or {}).get("tests") or []}
    names = [n for n in POSE_ORDER if n in pictures]
    cols = 4
    rows = (len(names) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * cell, rows * (cell + 22)), (30, 30, 30))
    dr = ImageDraw.Draw(sheet)
    for i, n in enumerate(names):
        x, y = (i % cols) * cell, (i // cols) * (cell + 22)
        with Image.open(d / pictures[n]) as im:
            sheet.paste(im.convert("RGB").resize((cell, cell)), (x, y))
        t = verdict.get(n)
        ok = n == "rest" or (t and t.get("ok"))
        label = n.replace("_", " ") + ("" if n == "rest" else ("  ok" if ok else "  FAILED: " + "; ".join(t.get("problems") or []) if t else "  skipped"))
        dr.rectangle([x, y + cell, x + cell, y + cell + 22], fill=(30, 30, 30))
        dr.text((x + 6, y + cell + 5), label[:48], fill=(120, 220, 120) if ok else (240, 110, 110))
    sheet.save(out)
    return out


def frame_sheet(d: Path, pictures: list[dict], out: Path, cell: int = 260) -> Path:
    """Frames of an animation side by side (the motion preview)."""
    sheet = Image.new("RGB", (len(pictures) * cell, cell + 20), (30, 30, 30))
    dr = ImageDraw.Draw(sheet)
    for i, p in enumerate(pictures):
        with Image.open(d / p["file"]) as im:
            sheet.paste(im.convert("RGB").resize((cell, cell)), (i * cell, 0))
        dr.text((i * cell + 6, cell + 4), f"frame {p['frame']}", fill=(200, 200, 200))
    sheet.save(out)
    return out
