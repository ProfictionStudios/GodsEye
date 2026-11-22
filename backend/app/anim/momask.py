"""Prompt to Motion with MoMask (Guo et al., CVPR 2024; github.com/EricGuo5513/momask-codes, MIT): text -> 3D human motion (HumanML3D,
22 joints, 20 fps), and refinement that regenerates chosen time sections of an existing motion from a new text (MoMask's masked editing).
MoMask runs in its own Python environment under D:\\GodsEyeTools\\momask (installed from Settings > Dependencies), never inside God's Eye's
backend environment; each request is one subprocess on the GPU when it has room, else on the CPU (said in the result).
God's Eye adds: speed, loop (blends the end into the start), intensity (scales the movement around the clip's average pose), style words,
frame rate, start / end from another motion (MoMask inpaints between kept frames)."""
from __future__ import annotations

import asyncio
import json
import math
import re
import shutil
import subprocess
import tempfile
import threading
import time
import zipfile
from pathlib import Path

from .. import config as C

BASE = Path(r"D:\GodsEyeTools\momask") if Path("D:\\").exists() else C.DATA_ROOT / "tools" / "momask"
CODE = BASE / "momask-codes"
PY = BASE / "env" / "Scripts" / "python.exe"
CKPT = CODE / "checkpoints" / "t2m"
NEEDED = ["t2m_nlayer8_nhead6_ld384_ff1024_cdp0.1_rvq6ns", "rvq_nq6_dc512_nc512_noshare_qdp0.2", "tres_nlayer8_ld384_ff1024_rvq6ns_cdp0.2_sw",
          "length_estimator"]
REPO = "https://github.com/EricGuo5513/momask-codes"
MODELS_GDRIVE = "1vXS7SHJBgWPt59wupQ5UUzhFObrnGkQ0"   # humanml3d_models.zip, from the repository's prepare/download_models.sh
MODEL_NAME = "MoMask (HumanML3D checkpoint, Guo et al. 2024), MIT licence"
_LOCK = threading.Lock()
NO_WINDOW = 0x08000000


def status() -> dict:
    have = {n: (CKPT / n).is_dir() for n in NEEDED}
    return {"installed": PY.is_file() and CODE.is_dir() and all(have.values()), "python": PY.is_file(), "code": CODE.is_dir(), "checkpoints": have,
            "dir": str(BASE), "model": MODEL_NAME}


# ------------------------------------------------------------------ install (Settings > Dependencies)
async def install(job: dict, proc, download):
    """Code (git clone), its own Python 3.12 environment with PyTorch (CUDA when there is an NVIDIA GPU) and CLIP, the HumanML3D checkpoints
    (the repository's Google Drive file), CLIP's ViT-B/32 weights; then one test generation."""
    import shutil as sh
    BASE.mkdir(parents=True, exist_ok=True)
    free = sh.disk_usage(BASE).free / 2**30
    if free < 12:
        raise RuntimeError(f"needs about 8 GB, only {free:.1f} GB free on {BASE.drive}")
    git = sh.which("git")
    if not (CODE / "gen_t2m.py").is_file():
        job["log"].append("getting the MoMask code")
        if git:
            if await proc(job, [git, "clone", "--depth", "1", REPO + ".git", str(CODE)]):
                raise RuntimeError("git clone failed")
        else:
            z = BASE / "momask-codes.zip"
            await download(job, REPO + "/archive/refs/heads/main.zip", z)
            with zipfile.ZipFile(z) as f:
                f.extractall(BASE)
            (BASE / "momask-codes-main").rename(CODE)
            z.unlink()
    uv = sh.which("uv") or next((str(p) for p in (Path.home() / ".local/bin/uv.exe",) if p.is_file()), None)
    if not uv:
        raise RuntimeError("uv is needed to make MoMask's Python environment (https://docs.astral.sh/uv/); install it and retry")
    if not PY.is_file():
        job["log"].append("making a Python 3.12 environment")
        if await proc(job, [uv, "venv", "--python", "3.12", str(BASE / "env")]):
            raise RuntimeError("could not make the Python environment")
    cuda = bool(sh.which("nvidia-smi"))
    torch_ver = _comfy_torch()   # the same build ComfyUI uses is usually already in uv's cache (no second 2.5 GB download)
    job["log"].append(f"PyTorch ({'CUDA 12.6' if cuda else 'CPU'}{', ' + torch_ver if torch_ver else ''})")
    pkgs = [f"torch=={torch_ver}" if torch_ver else "torch", "torchvision"]
    args = [uv, "pip", "install", "--python", str(PY), *pkgs]
    if cuda:
        args += ["--index-url", "https://download.pytorch.org/whl/cu126", "--extra-index-url", "https://pypi.org/simple", "--index-strategy", "unsafe-best-match"]
    if await proc(job, args):
        raise RuntimeError("installing PyTorch failed")
    if await proc(job, [uv, "pip", "install", "--python", str(PY), "numpy", "scipy", "tqdm", "einops", "ftfy", "regex", "packaging", "pillow",
                        "matplotlib", "gdown", "clip @ https://github.com/openai/CLIP/archive/refs/heads/main.zip"]):
        raise RuntimeError("installing MoMask's packages failed")
    if not all((CKPT / n).is_dir() for n in NEEDED):
        CKPT.mkdir(parents=True, exist_ok=True)
        z = CKPT / "humanml3d_models.zip"
        job["log"].append("downloading the HumanML3D checkpoints (Google Drive, from the repository's download script)")
        if not z.is_file() or z.stat().st_size < 10**8:
            if await proc(job, [str(PY), "-m", "gdown", MODELS_GDRIVE, "-O", str(z)]):
                raise RuntimeError("downloading the checkpoints failed (Google Drive may limit downloads; retry later)")
        job["message"] = "unpacking the checkpoints"
        with zipfile.ZipFile(z) as f:
            f.extractall(CKPT)
        for d in list(CKPT.iterdir()):   # the zip may hold a top folder
            if d.is_dir() and d.name not in NEEDED and all((d / n).is_dir() for n in NEEDED if (d / n).exists()) and any((d / n).is_dir() for n in NEEDED):
                for sub in d.iterdir():
                    sub.rename(CKPT / sub.name)
                d.rmdir()
        missing = [n for n in NEEDED if not (CKPT / n).is_dir()]
        if missing:
            raise RuntimeError(f"the checkpoint archive did not contain: {', '.join(missing)}")
        z.unlink()
    job["log"].append("CLIP ViT-B/32 weights")
    if await proc(job, [str(PY), "-c", "import clip; clip.load('ViT-B/32', device='cpu', jit=False)"], cwd=str(CODE)):
        raise RuntimeError("could not load CLIP's weights")
    job["message"] = "test generation"
    r = await asyncio.to_thread(run, {"mode": "generate", "text": "a person walks forward", "frames": 60, "seed": 1})
    if not r.get("ok"):
        raise RuntimeError("the test generation failed: " + (r.get("error") or ""))
    job["done_message"] = f"Installed. Test generation on the {r['device']} in {r['seconds']} s."


def _comfy_torch() -> str | None:
    try:
        sp = C.COMFY_DIR.parent / ".venv" / "Lib" / "site-packages"
        for d in (sp, Path.home() / "Documents" / "ComfyUI" / ".venv" / "Lib" / "site-packages"):
            for m in d.glob("torch-*.dist-info"):
                return m.name[len("torch-"):-len(".dist-info")]
    except OSError:
        pass
    return None


# ------------------------------------------------------------------ run
def free_vram_mb() -> int | None:
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=10,
                           creationflags=NO_WINDOW)
        return int(r.stdout.strip().splitlines()[0])
    except Exception:  # noqa
        return None


def run(req: dict, timeout: int = 900) -> dict:
    """One MoMask request in its own environment. The GPU is used when it has 3 GB free, else the CPU (slower)."""
    s = status()
    if not s["installed"]:
        return {"ok": False, "error": "MoMask is not installed: Settings > Dependencies > MoMask text-to-motion"}
    req = dict(req)
    free = free_vram_mb()
    if req.get("device") != "cpu":
        req["device"] = "cuda" if free is not None and free >= 3000 else "cpu"
    with _LOCK, tempfile.TemporaryDirectory(prefix="ge_t2m_") as d:
        rq, out = Path(d) / "req.json", Path(d) / "out.json"
        rq.write_text(json.dumps(req), encoding="utf-8")
        try:
            subprocess.run([str(PY), str(Path(__file__).parent / "momask_run.py"), str(rq), str(out)], cwd=str(CODE), capture_output=True, text=True,
                           timeout=timeout, creationflags=NO_WINDOW)
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": f"MoMask did not finish within {timeout} s"}
        if not out.is_file():
            return {"ok": False, "error": "MoMask stopped without a result"}
        r = json.loads(out.read_text(encoding="utf-8"))
        r["free_vram_mb"] = free
        for smp in r.get("samples", []):   # keep the features next to the result (needed to refine it later)
            src = Path(smp["features"])
            if src.is_file():
                smp["features_bytes"] = src.read_bytes()
        return r


# ------------------------------------------------------------------ God's Eye post-processing (on 22-joint positions)
def _lerp(a, b, w):
    return [[a[j][k] * (1 - w) + b[j][k] * w for k in range(3)] for j in range(len(a))]


def postprocess(joints: list, fps_in: float, fps_out: float, speed: float = 1.0, intensity: float = 1.0, loop: bool = False,
                in_place: bool = False) -> list:
    """joints: T x 22 x 3 (HumanML3D). Speed and frame rate by resampling time; intensity scales each frame's pose around the clip's average
    pose (relative to the pelvis); loop blends the last half second into the first frame (pelvis motion kept continuous)."""
    T = len(joints)
    if T < 2:
        return joints
    if abs(intensity - 1.0) > 1e-3:
        rel = [[[p[k] - f[0][k] for k in range(3)] for p in f] for f in joints]
        mean = [[sum(r[j][k] for r in rel) / T for k in range(3)] for j in range(22)]
        joints = [[[f[0][k] + mean[j][k] + (rel[i][j][k] - mean[j][k]) * intensity for k in range(3)] if j else list(f[0]) for j in range(22)]
                  for i, f in enumerate(joints)]
    if in_place:
        joints = [[[p[0] - f[0][0], p[1], p[2] - f[0][2]] for p in f] for f in joints]
    if loop:
        n = min(T // 3, max(2, int(fps_in * 0.5)))
        first = joints[0]
        for i in range(n):
            k = T - n + i
            w = (i + 1) / n
            w = w * w * (3 - 2 * w)
            off = [joints[k][0][0] - first[0][0], 0.0, joints[k][0][2] - first[0][2]]   # keep travelling forward; blend only the pose
            target = [[p[0] + off[0], p[1], p[2] + off[2]] for p in first]
            joints[k] = _lerp(joints[k], target, w)
    dur = (T - 1) / fps_in / max(0.05, speed)
    n_out = max(2, int(round(dur * fps_out)) + 1)
    out = []
    for i in range(n_out):
        u = min(T - 1, i / fps_out * speed * fps_in)
        a = int(math.floor(u))
        b = min(T - 1, a + 1)
        out.append(_lerp(joints[a], joints[b], u - a))
    return out


def _save(cid: str, smp: dict, r: dict, p: dict, name: str, extra: dict) -> dict:
    from . import motion as M
    fps = float(p.get("fps") or 30)
    joints = postprocess(smp["joints"], 20.0, fps, float(p.get("speed", 1.0)), float(p.get("intensity", 1.0)), bool(p.get("loop")),
                         bool(p.get("in_place")))
    track = M.from_smpl22(joints, fps)
    settings = {k: p.get(k) for k in ("text", "style", "duration_s", "seed", "guidance", "temperature", "speed", "intensity", "loop", "in_place", "fps")
                if p.get(k) is not None}
    meta = {"prompt": r.get("prompt"), "settings": settings, "momask": {"device": r.get("device"), "seconds": r.get("seconds"),
                                                                         "frames_20fps": smp["frames"], **extra}}
    m = M.save_motion(cid, name, "text", MODEL_NAME, track, meta)
    if smp.get("features_bytes"):
        (M._mdir(cid, m["id"]) / "momask.npy").write_bytes(smp["features_bytes"])
    return m


def generate_motions(cid: str, p: dict) -> dict:
    """Text (+ style) -> 1-4 variations, each saved as a motion of the character. continue_from: a motion made here whose last second the new
    one starts from (MoMask fills in the rest)."""
    from . import motion as M
    text = prompt_text(p.get("text", ""), p.get("style", ""))
    if not text:
        raise ValueError("write what the motion should be")
    frames = int(round(float(p.get("duration_s") or 0) * 20))
    req = {"mode": "generate", "text": text, "frames": min(196, frames), "seed": int(p.get("seed", 0) or int(time.time()) % 100000),
           "cond_scale": float(p.get("guidance", 4.0)), "temperature": float(p.get("temperature", 1.0)), "variations": int(p.get("variations", 1))}
    extra = {}
    if p.get("continue_from"):
        src = M._mdir(cid, p["continue_from"]) / "momask.npy"
        if not src.is_file():
            raise ValueError("that motion was not made by MoMask here, so it cannot be continued")
        import numpy as np
        prev = np.load(src)
        keep = min(20, len(prev) // 4 * 4)
        L = max(keep + 16, (frames or 120) // 4 * 4)
        L = min(196, L)
        tmp = M._mdir(cid, p["continue_from"]) / "_continue.npy"
        np.save(tmp, np.concatenate([prev[-keep:], np.zeros((L - keep, prev.shape[1]))], axis=0))
        req.update({"mode": "edit", "source": str(tmp), "sections": [[keep, L]]})
        extra = {"continued_from": p["continue_from"], "kept_frames": keep}
    r = run(req)
    if p.get("continue_from"):
        (M._mdir(cid, p["continue_from"]) / "_continue.npy").unlink(missing_ok=True)
    if not r.get("ok"):
        raise RuntimeError(r.get("error") or "MoMask failed")
    r["prompt"] = text
    base = (p.get("name") or text)[:60]
    ms = [_save(cid, smp, r, {**p, "seed": req["seed"]}, base if len(r["samples"]) == 1 else f"{base} ({k + 1})", extra)
          for k, smp in enumerate(r["samples"])]
    return {"motions": ms, "device": r["device"], "seconds": r["seconds"], "load_seconds": r.get("load_seconds"), "free_vram_mb": r.get("free_vram_mb"),
            "seed": req["seed"], "prompt": text}


def refine_motion(cid: str, mid: str, p: dict) -> dict:
    """Regenerates a time section (start_s..end_s at the motion's original speed) of a MoMask motion from a new text, keeping the rest;
    saved as a new motion linked to the original (which stays)."""
    from . import motion as M
    from . import characters as CH
    src = M._mdir(cid, mid) / "momask.npy"
    if not src.is_file():
        raise ValueError("only motions made with Prompt to Motion can be refined")
    ch = CH.load(cid)
    orig = next(m for m in ch["motions"] if m["id"] == mid)
    speed = float((orig.get("settings") or {}).get("speed", 1.0))
    a, b = float(p.get("start_s", 0)) * speed * 20, float(p.get("end_s", 0)) * speed * 20   # back to MoMask's 20 fps timeline
    if b - a < 4:
        raise ValueError("choose a section of at least 0.2 s")
    text = prompt_text(p.get("text", "") or orig.get("prompt", ""), p.get("style", ""))
    r = run({"mode": "edit", "source": str(src), "sections": [[int(a), int(b)]], "text": text, "seed": int(p.get("seed", 0) or int(time.time()) % 100000),
             "cond_scale": float(p.get("guidance", 4.0)), "temperature": float(p.get("temperature", 1.0)), "variations": 1})
    if not r.get("ok"):
        raise RuntimeError(r.get("error") or "MoMask failed")
    r["prompt"] = text
    settings = {**(orig.get("settings") or {}), **{k: v for k, v in p.items() if k in ("speed", "intensity", "loop", "in_place", "fps")}}
    m = _save(cid, r["samples"][0], r, settings, f"{orig['name'][:40]} · refined", {"refined_from": mid, "section_s": [p.get("start_s"), p.get("end_s")],
                                                                                    "edited_frames_20fps": r.get("edited_frames")})
    return {"motion": m, "device": r["device"], "seconds": r["seconds"]}


def prompt_text(text: str, style: str = "") -> str:
    text = re.sub(r"\s+", " ", text).strip()
    if style.strip():
        text = f"{text.rstrip('.')} in a {style.strip()} way"
    return text[:300]
