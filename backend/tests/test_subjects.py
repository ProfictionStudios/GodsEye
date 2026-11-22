"""Subject isolation for single-view image-to-3D (22 Nov 2026: two views of one rock in one picture made a hollow 0.75 mm skin)."""
from PIL import Image, ImageDraw

from app import subjects


def _picture(tmp_path, boxes, size=(735, 449), bg=(59, 59, 59), name="p.png"):
    im = Image.new("RGB", size, bg)
    d = ImageDraw.Draw(im)
    for b in boxes:
        d.rectangle(b, fill=(140, 110, 80))
    p = tmp_path / name
    im.save(p)
    return str(p)


def test_two_views_side_by_side_are_two_subjects_largest_first(tmp_path):
    p = _picture(tmp_path, [(42, 20, 325, 430), (457, 30, 697, 420)])
    r = subjects.find_subjects(p)
    assert r["count"] == 2
    a, b = r["subjects"]
    assert a["share"] > b["share"]
    x0, y0, x1, y1 = a["box"]
    assert abs(x0 - 42) <= 6 and abs(x1 - 326) <= 6       # the left (larger) one, in full-size pixels


def test_one_object_with_a_hairline_crack_stays_one_subject(tmp_path):
    p = _picture(tmp_path, [(100, 50, 300, 400), (302, 50, 500, 400)])   # a 1 px gap: one object with a crack
    assert subjects.find_subjects(p)["count"] == 1


def test_small_specks_are_not_subjects(tmp_path):
    p = _picture(tmp_path, [(100, 50, 500, 400), (620, 400, 630, 410)])
    assert subjects.find_subjects(p)["count"] == 1


def test_crop_is_square_and_centred_on_the_subject(tmp_path):
    p = _picture(tmp_path, [(42, 20, 325, 430), (457, 30, 697, 420)])
    r = subjects.find_subjects(p)
    out = subjects.crop_subject(p, r["subjects"][0]["box"], str(tmp_path / "crop.png"))
    with Image.open(out) as im:
        assert im.size[0] == im.size[1]
        assert im.getpixel((im.size[0] // 2, im.size[1] // 2)) == (140, 110, 80)
        assert im.getpixel((2, 2)) == (59, 59, 59)          # filled with the picture's own background
