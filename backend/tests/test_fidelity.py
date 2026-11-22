"""Colour fidelity (22 Nov 2026): Delta E between a view picture and a model's flat colour render. Known answers; the first version
wrapped PIL's offset-stored a/b channels and reported ~250 for nearly neutral colours."""
from PIL import Image

from app import fidelity


def _square(path, col, alpha):
    im = Image.new("RGBA" if alpha else "RGB", (100, 100), (0, 0, 0, 0) if alpha else (255, 255, 255))
    im.paste(col + ((255,) if alpha else ()), (20, 20, 80, 80))
    im.save(path)
    return str(path)


def test_delta_e_known_colours(tmp_path):
    mask = tmp_path / "m.png"
    m = Image.new("L", (100, 100), 0); m.paste(255, (20, 20, 80, 80)); m.save(mask)
    ref = _square(tmp_path / "ref.png", (128, 128, 128), False)
    same = fidelity.view_delta_e(ref, str(mask), _square(tmp_path / "a.png", (128, 128, 128), True))
    near = fidelity.view_delta_e(ref, str(mask), _square(tmp_path / "b.png", (126, 130, 128), True))
    far = fidelity.view_delta_e(ref, str(mask), _square(tmp_path / "c.png", (0, 128, 0), True))
    assert same["delta_e_median"] == 0.0
    assert 1.0 <= near["delta_e_median"] <= 4.0          # barely visible, not wrapped to ~250
    assert 50 <= far["delta_e_median"] <= 90             # green vs grey: a different colour
    assert fidelity.summary({"front": near, "left": far})["delta_e_median"] in (near["delta_e_median"], far["delta_e_median"])
