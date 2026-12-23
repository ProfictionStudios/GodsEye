"""Hunyuan3D 2.1 Paint (Tencent, github.com/Tencent-Hunyuan/Hunyuan3D-2.1, Tencent Hunyuan Community Licence: not licensed in the EU,
UK or South Korea): a multi-view diffusion painter that makes PBR maps (albedo, metallic, roughness) for an existing mesh from one
reference picture. It runs in its own Python environment under D:\\GodsEyeTools\\hy3dpaint, never inside God's Eye's backend; each
paint is one subprocess (hy3dpaint_run.py) that paints onto the approved UVs (Tencent's own remesh and re-unwrap are skipped).

Layout of the install:
    src\\             Tencent's code (git clone), with the two compiled parts: custom_rasterizer (CUDA) and mesh_inpaint_processor (C++)
    env\\             Python 3.11, PyTorch 2.8 CUDA 12.8
    hf\\              Hugging Face cache: tencent/Hunyuan3D-2.1 (hunyuan3d-paintpbr-v2-1, 6.4 GB), facebook/dinov2-giant (4.3 GB)
    ckpt\\            RealESRGAN_x4plus.pth (the 4x upscaler Tencent's pipeline uses on each painted view)
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

from .. import config as C

BASE = Path(r"D:\GodsEyeTools\hy3dpaint") if Path("D:\\").exists() else C.DATA_ROOT / "tools" / "hy3dpaint"
CODE = BASE / "src" / "hy3dpaint"
PY = BASE / "env" / "Scripts" / "python.exe"
HF = BASE / "hf"
CKPT = BASE / "ckpt" / "RealESRGAN_x4plus.pth"
RUNNER = Path(__file__).parent / "hy3dpaint_run.py"
MODEL_NAME = "Hunyuan3D 2.1 Paint (hunyuan3d-paintpbr-v2-1, Tencent)"
LICENCE = "Tencent Hunyuan Community Licence (not licensed in the EU, UK or South Korea)"
NO_WINDOW = 0x08000000


def _snapshot(repo: str, must: str) -> Path | None:
    snaps = HF / "hub" / ("models--" + repo.replace("/", "--")) / "snapshots"
    if snaps.is_dir():
        for s in snaps.iterdir():
            if (s / must).is_file():
                return s
    return None


def status() -> dict:
    paint = _snapshot("tencent/Hunyuan3D-2.1", "hunyuan3d-paintpbr-v2-1/unet/diffusion_pytorch_model.bin")
    dino = _snapshot("facebook/dinov2-giant", "model.safetensors")
    site = BASE / "env" / "Lib" / "site-packages"
    raster = any(site.glob("custom_rasterizer_kernel*.pyd")) or any(site.glob("custom_rasterizer*/custom_rasterizer_kernel*.pyd")) \
        or any(site.glob("custom_rasterizer*.egg"))
    inpaint = any((CODE / "DifferentiableRenderer").glob("mesh_inpaint_processor*.pyd"))
    have = {"python": PY.is_file(), "code": (CODE / "textureGenPipeline.py").is_file(), "rasterizer": bool(raster),
            "inpaint_processor": inpaint, "paint_model": bool(paint), "dinov2_giant": bool(dino), "realesrgan": CKPT.is_file()}
    missing = [k for k, v in have.items() if not v]
    return {"installed": not missing, "have": have, "missing": missing, "dir": str(BASE), "model": MODEL_NAME, "licence": LICENCE,
            "vram": "measured 23 Dec 2026 on the rock chest: peak 13.0 GB VRAM and 29 GB RAM (Tencent says about 21 GB)"}


# ------------------------------------------------------------------ install (Settings > Dependencies)
REPO = "https://github.com/Tencent-Hunyuan/Hunyuan3D-2.1"
REALESRGAN_URL = "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.1.0/RealESRGAN_x4plus.pth"
PACKAGES = ["ninja==1.11.1.1", "pybind11==2.13.4", "setuptools<80", "wheel", "transformers==4.46.0", "diffusers==0.30.0", "accelerate==1.1.1",
            "pytorch-lightning==1.9.5", "huggingface-hub==0.30.2", "safetensors==0.4.4", "numpy==1.26.4", "scipy==1.14.1", "einops==0.8.0",
            "opencv-python==4.10.0.84", "imageio==2.36.0", "scikit-image==0.24.0", "realesrgan==0.3.0", "basicsr==1.4.2", "trimesh==4.4.7",
            "pymeshlab==2022.2.post3", "pygltflib==1.16.3", "xatlas==0.0.9", "omegaconf==2.3.0", "pyyaml==6.0.2", "tqdm", "psutil", "timm",
            "torchmetrics==1.6.0", "pydantic==2.10.6", "sentencepiece"]


def _vcvars() -> Path | None:
    """vcvars64.bat of a Visual Studio with the C++ tools; 2022 first (CUDA 12 accepts it with -allow-unsupported-compiler at most)."""
    roots = [Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Microsoft Visual Studio",
             Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft Visual Studio"]
    found = []
    for r in roots:
        if r.is_dir():
            found += sorted(r.glob("*/*/VC/Auxiliary/Build/vcvars64.bat"))
    found.sort(key=lambda p: (p.parts[-6] != "2022", p.parts[-6]))
    return found[0] if found else None


def _cuda12() -> Path | None:
    root = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "NVIDIA GPU Computing Toolkit" / "CUDA"
    ok = sorted((d for d in root.glob("v12.*") if (d / "bin" / "nvcc.exe").is_file()), key=lambda d: int(d.name.split(".")[1])) if root.is_dir() else []
    return ok[-1] if ok else None


def fix_windows_sources() -> int:
    """Tencent's rasteriser is written for Linux, where `long` is 64-bit. With MSVC (23 Dec 2026, VS 2022 + CUDA 12.5): torch::zeros({x.size()
    ...}) is a narrowing error (C2398), and data_ptr<long>() does not link (`long` is 32-bit on Windows; torch has int64_t). Both are
    fixed in place (an .orig copy is kept); returns the number of changes."""
    import re
    kdir = CODE / "custom_rasterizer" / "lib" / "custom_rasterizer_kernel"
    n = 0
    for name in ("grid_neighbor.cpp", "rasterizer.cpp", "rasterizer_gpu.cu"):
        p = kdir / name
        if not p.is_file():
            continue
        t = p.read_text(encoding="utf-8")
        orig = t

        def cast(m):
            return "torch::zeros({(int64_t)(" + m.group(1) + ")" if ".size()" in m.group(1) else m.group(0)
        t = re.sub(r"torch::zeros\(\{(?!\(int64_t\))([^,}]+)", cast, t)
        t = t.replace("data_ptr<long>()", "data_ptr<int64_t>()").replace("(long)maxint", "(int64_t)maxint")
        t = re.sub(r"\blong\* ", "int64_t* ", t)
        if t != orig:
            bak = p.with_name(p.name + ".orig")
            if not bak.exists():
                bak.write_text(orig, encoding="utf-8")
            p.write_text(t, encoding="utf-8", newline="")
            n += 1
    return n


async def install(job: dict, proc, download):
    """Tencent's code (git clone), a Python 3.11 environment with PyTorch 2.8 (CUDA 12.8) and the paint pipeline's packages, the two
    compiled parts (needs Visual Studio's C++ tools and a CUDA 12 toolkit), the weights (paint model 6.4 GB, DINOv2-giant 4.3 GB,
    Real-ESRGAN 64 MB). About 11 GB of downloads plus about 5 GB of Python packages."""
    import shutil as sh
    BASE.mkdir(parents=True, exist_ok=True)
    free = sh.disk_usage(BASE).free / 2**30
    if free < 25:
        raise RuntimeError(f"needs about 20 GB, only {free:.1f} GB free on {BASE.drive}")
    vc, cuda = _vcvars(), _cuda12()
    if not vc:
        raise RuntimeError("Visual Studio with 'Desktop development with C++' is needed to build the painter's rasteriser")
    if not cuda:
        raise RuntimeError("a CUDA 12 toolkit (nvcc) is needed to build the painter's rasteriser (developer.nvidia.com/cuda-downloads)")
    git = sh.which("git")
    if not (CODE / "textureGenPipeline.py").is_file():
        if not git:
            raise RuntimeError("Git is not installed: install Git first")
        job["log"].append("getting Tencent's Hunyuan3D-2.1 code")
        if await proc(job, [git, "clone", "--depth", "1", REPO + ".git", str(BASE / "src")]):
            raise RuntimeError("git clone failed")
    uv = sh.which("uv") or next((str(p) for p in (Path.home() / ".local/bin/uv.exe",) if p.is_file()), None)
    if not uv:
        raise RuntimeError("uv is needed to make the painter's Python environment (https://docs.astral.sh/uv/); install it and retry")
    if not PY.is_file():
        job["log"].append("making a Python 3.11 environment")
        if await proc(job, [uv, "venv", "--python", "3.11", str(BASE / "env")]):
            raise RuntimeError("could not make the Python environment")
    job["log"].append("PyTorch 2.8 (CUDA 12.8)")
    if await proc(job, [uv, "pip", "install", "--python", str(PY), "torch==2.8.0", "torchvision==0.23.0", "--index-url",
                        "https://download.pytorch.org/whl/cu128"]):
        raise RuntimeError("installing PyTorch failed")
    if await proc(job, [uv, "pip", "install", "--python", str(PY), *PACKAGES]):
        raise RuntimeError("installing the paint pipeline's packages failed")
    st = status()
    if not (st["have"]["rasterizer"] and st["have"]["inpaint_processor"]):
        job["log"].append("building the rasteriser (CUDA) and the inpaint processor (C++)")
        job["log"].append(f"Windows fixes to Tencent's rasteriser source: {fix_windows_sources()} file(s)")
        bat = BASE / "build.bat"
        bat.write_text("\r\n".join([
            "@echo off", f'call "{vc}" >nul || exit /b 2', f'set "CUDA_HOME={cuda}"', f'set "CUDA_PATH={cuda}"', f'set "PATH={cuda}\\bin;%PATH%"',
            'set "TORCH_CUDA_ARCH_LIST=7.5;8.6;8.9"', 'set "NVCC_APPEND_FLAGS=-allow-unsupported-compiler"', 'set "DISTUTILS_USE_SDK=1"',
            f'cd /d "{CODE / "custom_rasterizer"}" || exit /b 3', f'"{uv}" pip install --python "{PY}" --no-build-isolation . || exit /b 4',
            f'cd /d "{CODE / "DifferentiableRenderer"}" || exit /b 5',
            f'"{PY}" "{Path(__file__).parent / "hy3dpaint_inpaint_setup.py"}" build_ext --inplace || exit /b 6', ""]), encoding="ascii")
        if await proc(job, ["cmd.exe", "/c", str(bat)]):
            raise RuntimeError("building the painter's compiled parts failed (see the log)")
    job["log"].append("downloading the weights (paint model 6.4 GB, DINOv2-giant 4.3 GB)")
    code = ("import os; os.environ['HF_HOME']=r'%s'; from huggingface_hub import snapshot_download as s; "
            "s('tencent/Hunyuan3D-2.1', allow_patterns=['hunyuan3d-paintpbr-v2-1/*']); "
            "s('facebook/dinov2-giant', allow_patterns=['config.json','preprocessor_config.json','model.safetensors'])") % HF
    if await proc(job, [str(PY), "-c", code]):
        raise RuntimeError("downloading the weights failed")
    if not CKPT.is_file():
        await download(job, REALESRGAN_URL, CKPT, 0.06)
    job["log"].append("float16 copy of DINOv2-giant (half the memory while a paint loads)")
    if await proc(job, [str(PY), "-I", str(Path(__file__).parent / "hy3dpaint_prepare.py"), str(BASE)]):
        raise RuntimeError("preparing the float16 weights failed")
    st = status()
    if not st["installed"]:
        raise RuntimeError("installed, but still missing: " + ", ".join(st["missing"]))
    job["done_message"] = "Hunyuan3D 2.1 Paint is ready: choose it in a project's Generate textures stage."


def paint(mesh_obj: Path, picture: Path, out: Path, tex: int = 4096, views: int = 6, resolution: int = 512, seed: int = 0,
          render: int = 2048, timeout: int = 3600) -> dict:
    """One paint: the mesh (an OBJ with the approved UVs) and the reference picture -> albedo.png, metallic.png, roughness.png in out."""
    st = status()
    if not st["installed"]:
        raise RuntimeError("Hunyuan3D 2.1 Paint is not installed (missing: " + ", ".join(st["missing"]) + ")")
    out.mkdir(parents=True, exist_ok=True)
    req = {"code": str(CODE), "root": str(BASE), "mesh": str(mesh_obj), "image": str(picture), "tex": int(tex), "views": int(views),
           "resolution": int(resolution), "seed": int(seed), "render": int(render)}
    rq = out / "request.json"
    rq.write_text(json.dumps(req), encoding="utf-8")
    env = dict(os.environ, HF_HOME=str(HF), HF_HUB_OFFLINE="1", PYTHONIOENCODING="utf-8", PYTORCH_CUDA_ALLOC_CONF="expandable_segments:True")
    t0 = time.time()
    p = subprocess.run([str(PY), "-I", str(RUNNER), str(rq), str(out)], cwd=str(CODE), capture_output=True, text=True, encoding="utf-8",
                       errors="replace", env=env, timeout=timeout, creationflags=NO_WINDOW if os.name == "nt" else 0)
    (out / "paint_log.txt").write_text((p.stdout or "") + "\n--- stderr ---\n" + (p.stderr or ""), encoding="utf-8")
    line = next((x for x in reversed((p.stdout or "").splitlines()) if x.startswith("RESULT ")), None)
    if p.returncode != 0 or not line:
        tail = "\n".join(((p.stderr or "") + (p.stdout or "")).strip().splitlines()[-12:])
        raise RuntimeError(f"Hunyuan3D 2.1 Paint failed (exit {p.returncode}): {tail}")
    res = json.loads(line[len("RESULT "):])
    res["wall_seconds"] = round(time.time() - t0, 1)
    for f in ("albedo.png", "metallic.png", "roughness.png"):
        if not (out / f).is_file():
            raise RuntimeError(f"Hunyuan3D 2.1 Paint finished without {f}")
    return res


def views_sheet(out: Path, dest: Path) -> Path | None:
    """The painted views side by side (albedo row, metallic-roughness row): what the painter made before it was baked onto the UVs."""
    from PIL import Image
    alb = sorted(out.glob("view_*_albedo.png"), key=lambda p: int(p.stem.split("_")[1]))
    if not alb:
        return None
    s = 256
    sheet = Image.new("RGB", (s * len(alb), s * 2), (24, 24, 24))
    for i, a in enumerate(alb):
        sheet.paste(Image.open(a).convert("RGB").resize((s, s)), (i * s, 0))
        mr = a.with_name(a.name.replace("_albedo", "_mr"))
        if mr.is_file():
            sheet.paste(Image.open(mr).convert("RGB").resize((s, s)), (i * s, s))
    sheet.save(dest)
    return dest
