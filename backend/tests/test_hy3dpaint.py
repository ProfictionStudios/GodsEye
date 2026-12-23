"""Hunyuan3D 2.1 Paint install helpers: the Windows fixes to Tencent's rasteriser source, and what status() reports as missing."""
from app.pipeline import hy3dpaint as H

LINUX_SRC = """
    texture_positions[0] = torch::zeros({seq2pos.size() / 3, 3}, float_options);
    texture_feats[0] = torch::zeros({seq2feat.size() / feat_channel, feat_channel}, float_options);
    torch::Tensor keep = torch::zeros({height, width}, float_options);
        long* nptr = grid_neighbors[i].data_ptr<long>();
    auto z_min = torch::ones({height, width}, INT64_options) * (long)maxint;
    unsigned long long big = 0;
"""


def _kernel(tmp_path, monkeypatch, text):
    code = tmp_path / "src" / "hy3dpaint"
    k = code / "custom_rasterizer" / "lib" / "custom_rasterizer_kernel"
    k.mkdir(parents=True)
    (k / "grid_neighbor.cpp").write_text(text, encoding="utf-8")
    monkeypatch.setattr(H, "CODE", code)
    return k / "grid_neighbor.cpp"


def test_windows_fixes_cast_sizes_and_use_int64_once(tmp_path, monkeypatch):
    f = _kernel(tmp_path, monkeypatch, LINUX_SRC)
    assert H.fix_windows_sources() == 1
    t = f.read_text(encoding="utf-8")
    assert "torch::zeros({(int64_t)(seq2pos.size() / 3), 3}" in t
    assert "torch::zeros({(int64_t)(seq2feat.size() / feat_channel), feat_channel}" in t
    assert "torch::zeros({height, width}" in t                                  # no .size(): left alone
    assert "int64_t* nptr = grid_neighbors[i].data_ptr<int64_t>();" in t and "(int64_t)maxint" in t
    assert "unsigned long long big" in t                                       # 64-bit already: untouched
    assert f.with_name("grid_neighbor.cpp.orig").read_text(encoding="utf-8") == LINUX_SRC
    assert H.fix_windows_sources() == 0 and f.read_text(encoding="utf-8") == t   # running it again changes nothing


def test_status_names_every_missing_piece(tmp_path, monkeypatch):
    for name in ("BASE", "HF"):
        monkeypatch.setattr(H, name, tmp_path / name.lower())
    monkeypatch.setattr(H, "CODE", tmp_path / "base" / "src" / "hy3dpaint")
    monkeypatch.setattr(H, "PY", tmp_path / "base" / "env" / "Scripts" / "python.exe")
    monkeypatch.setattr(H, "CKPT", tmp_path / "base" / "ckpt" / "RealESRGAN_x4plus.pth")
    s = H.status()
    assert not s["installed"]
    assert set(s["missing"]) == {"python", "code", "rasterizer", "inpaint_processor", "paint_model", "dinov2_giant", "realesrgan"}
    snap = tmp_path / "hf" / "hub" / "models--facebook--dinov2-giant" / "snapshots" / "abc"
    snap.mkdir(parents=True)
    (snap / "model.safetensors").write_bytes(b"x")
    assert "dinov2_giant" not in H.status()["missing"]
