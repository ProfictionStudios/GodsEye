"""Runs inside Hunyuan3D 2.1 Paint's own environment, once after the download:

    python hy3dpaint_prepare.py <install dir>

Prepares <install dir>\\models so a paint needs less memory while it
loads (the painter runs in float16 anyway, so its results do not change):
    models\\Hunyuan3D-2.1\\hunyuan3d-paintpbr-v2-1\\   the paint model, every file hard-linked to the download (its UNet is already
                                                     float16: 1.9 billion parameters in 3.7 GB), so the runner can load it from a folder
    models\\dinov2-giant-fp16\\                       DINOv2-giant in float16 (2.1 GB instead of 4.3 GB)
On 23 Dec 2026 the float32 loading pushed the 3090 PC past its Windows commit limit (access violation while loading).
"""
import json
import os
import shutil
import sys
from pathlib import Path


def _snapshot(hf: Path, repo: str, must: str) -> Path:
    snaps = hf / "hub" / ("models--" + repo.replace("/", "--")) / "snapshots"
    for s in snaps.iterdir():
        if (s / must).is_file():
            return s
    raise SystemExit(f"{repo} is not downloaded")


def _link(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        return
    real = src.resolve()
    try:
        os.link(real, dst)
    except OSError:
        shutil.copy2(real, dst)


def main(root: str) -> None:
    root = Path(root)
    hf = root / "hf"
    out = {}
    # the paint model
    snap = _snapshot(hf, "tencent/Hunyuan3D-2.1", "hunyuan3d-paintpbr-v2-1/unet/diffusion_pytorch_model.bin")
    src = snap / "hunyuan3d-paintpbr-v2-1"
    dst = root / "models" / "Hunyuan3D-2.1" / "hunyuan3d-paintpbr-v2-1"
    for f in src.rglob("*"):
        if f.is_dir():
            continue
        _link(f, dst / f.relative_to(src))
    u = dst / "unet" / "diffusion_pytorch_model.bin"
    out["paint_model"] = {"dir": str(dst), "unet_gb": round(u.stat().st_size / 2**30, 2)}
    # DINOv2-giant
    snap = _snapshot(hf, "facebook/dinov2-giant", "model.safetensors")
    ddst = root / "models" / "dinov2-giant-fp16"
    for name in ("config.json", "preprocessor_config.json"):
        _link(snap / name, ddst / name)
    m = ddst / "model.safetensors"
    if not m.is_file():
        from safetensors.torch import load_file, save_file
        sd = load_file(str(snap / "model.safetensors"))
        sd = {k: (v.half() if v.is_floating_point() else v).contiguous() for k, v in sd.items()}
        tmp = m.with_suffix(".tmp")
        save_file(sd, str(tmp), metadata={"format": "pt"})
        os.replace(tmp, m)
        del sd
        cfg = json.loads((snap / "config.json").read_text(encoding="utf-8"))
        cfg["torch_dtype"] = "float16"
        (ddst / "config.json").unlink()
        (ddst / "config.json").write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    out["dinov2"] = {"dir": str(ddst), "gb": round(m.stat().st_size / 2**30, 2)}
    print("RESULT " + json.dumps(out), flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
