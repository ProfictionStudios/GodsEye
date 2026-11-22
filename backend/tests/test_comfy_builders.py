"""ComfyUI workflow builders put the right values into the templates (no ComfyUI or GPU needed)."""
from PIL import Image

from app import comfy


def test_resolution_selector_formula_matches_the_template_table():
    # the H3 template's own table: 0.2 -> 608x352, 0.4 -> 864x480, 0.9 -> 1280x736, 0.98 -> 1344x768 (16:9)
    assert [comfy.res_size("16:9 (Widescreen)", mp) for mp in (0.2, 0.4, 0.9, 0.98)] == [(608, 352), (864, 480), (1280, 736), (1344, 768)]
    assert comfy.res_size("1:1 (Square)", 0.4) == (640, 640)


def test_closest_aspect_follows_the_start_image(tmp_path):
    p = tmp_path / "wide.png"
    Image.new("RGB", (1600, 900)).save(p)
    assert comfy.closest_aspect(p) == "16:9 (Widescreen)"
    Image.new("RGB", (900, 1200)).save(p)
    assert comfy.closest_aspect(p) == "3:4 (Portrait Standard)"


def test_h3_image_builder(monkeypatch):
    monkeypatch.setattr(comfy.C, "get_settings", lambda: {"max_mode": False})
    wf = comfy.build("t2i_h3", {"prompt": "a chest", "aspect": "16:9"}, 7, None, "tag")
    top = {n["id"]: n for n in wf["nodes"]}
    assert top[14]["widgets_values"][:2] == ["16:9 (Widescreen)", 4.0]          # Max (native) is the default
    assert top[23]["widgets_values"][:3] == ["a chest", True, 7]
    assert comfy._sub(wf)[15]["widgets_values"][1] == 16384                      # enhancer limit raised (8192 truncated its answer)
    wf = comfy.build("t2i_h3", {"prompt": "a chest", "quality": "high"}, 7, None, "tag")
    assert {n["id"]: n for n in wf["nodes"]}[14]["widgets_values"][1] == 2.4


def test_h3_video_builder_uses_the_int8_encoder_and_17k_plus_5_frames(monkeypatch):
    monkeypatch.setattr(comfy.C, "get_settings", lambda: {})
    p = {"prompt": "a dragon", "duration": 4, "resolution": "480p", "orientation": "landscape"}
    wf = comfy.build("video_h3", p, 3, None, "tag")
    wv = {n["id"]: n for n in wf["nodes"]}[140]["widgets_values"]
    assert wv[6] == "qwen3vl_32b_minimax_h3_int8_convrot.safetensors"   # RTX 3090 has no FP4
    assert wv[9] is True and wv[12] == 8
    assert p["_frames"] == 107 and (p["_frames"] - 5) % 17 == 0 and p["_size"] == (864, 480)


def test_partial_downloads_do_not_count_as_installed(tmp_path, monkeypatch):
    d = tmp_path / "vae"
    d.mkdir()
    (d / "x.safetensors").write_bytes(b"0" * 1000)
    monkeypatch.setattr(comfy.C, "MODEL_ROOTS", [tmp_path])
    assert comfy.have("vae", "x.safetensors", 0.000001)
    assert not comfy.have("vae", "x.safetensors", 0.001)          # 1 MB expected, 1 KB present
