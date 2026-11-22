"""Multi-view input: consistent framing across views, and the rewired Pixal3D multi-view workflow."""
from PIL import Image, ImageDraw

from app import comfy, views3d


def _view(path, w, h, size=1000):
    """A grey picture with a w x h red box (the 'object') and its mask."""
    im = Image.new("RGB", (size, size), (200, 200, 200))
    m = Image.new("L", (size, size), 0)
    x0, y0 = (size - w) // 2, (size - h) // 2 + 40
    ImageDraw.Draw(im).rectangle((x0, y0, x0 + w - 1, y0 + h - 1), fill=(200, 30, 30))
    ImageDraw.Draw(m).rectangle((x0, y0, x0 + w - 1, y0 + h - 1), fill=255)
    im.save(path)
    m.save(str(path).replace(".png", "_m.png"))
    return str(path), str(path).replace(".png", "_m.png")


def test_views_share_one_object_height_and_fit_the_rig(tmp_path):
    # a long object: narrow from the front, long from the sides, drawn at different sizes in each picture
    sizes = {"front": (200, 300), "left": (700, 420), "back": (180, 270), "right": (520, 312)}
    views, masks = {}, {}
    for v, (w, h) in sizes.items():
        views[v], masks[v] = _view(tmp_path / f"{v}.png", w, h)
    info = views3d.compose(views, masks, tmp_path)
    heights = {v: info["views"][v]["object_px"][1] for v in sizes}
    assert len(set(heights.values())) == 1                       # same object height in every view
    widest = max(info["views"][v]["object_px"][0] for v in sizes)
    assert abs(widest - views3d.PANEL / views3d.PAD) <= 2       # the widest view spans 1/1.1 of the frame
    # proportions are kept: the side view stays 700/420 as wide as tall
    lw, lh = info["views"]["left"]["object_px"]
    assert abs(lw / lh - 700 / 420) < 0.02
    sheet = Image.open(info["sheet"])
    assert sheet.size == (views3d.PANEL * 4, views3d.PANEL)
    assert sheet.getpixel((5, 5)) == (0, 0, 0)                  # background is black, as the rig expects


def test_multiview_builder_feeds_panels_straight_to_the_conditioning():
    wf = comfy.build("3d_mv", {"panel": 1024}, 9, "sheet.png", "t")
    top = {n["id"]: n for n in wf["nodes"]}
    links = {l[0]: l for l in wf["links"]}
    assert top[364]["widgets_values"][0] == "sheet.png"
    for i, (crop, masked, link) in enumerate(((338, 312, 1388), (341, 349, 1394), (342, 350, 1397), (345, 352, 1401))):
        assert top[crop]["widgets_values"][0] == {"x": i * 1024, "y": 0, "width": 1024, "height": 1024}
        assert links[link][1] == crop and link in top[crop]["outputs"][0]["links"]      # crop -> save -> conditioning
        assert link not in (top[masked]["outputs"][0].get("links") or [])                # the per-view re-crop is bypassed
    assert top[372]["widgets_values"][0] == "3d/godseye/t"
