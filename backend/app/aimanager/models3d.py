"""3D Generation Model Manager: every 3D reconstruction model God's Eye knows, what is installed, verified downloads, defaults.

Facts here are measured or read from the official sources, never guessed:
- file names, folders, sizes and licences: the official Hugging Face repos (Comfy-Org, VAST-AI, tencent, stabilityai, Stable-X)
- node support: the running Davency (ComfyUI 0.45.6 built-in nodes, checked against /object_info)
- quality: God's Eye's own runs (six-view outline match) and the benchmark page; "not measured" until then
A download only starts after you confirmed it, only from the official repo, and every file is checked against the SHA-256 the
repo publishes before it is moved into Davency's model folder. Nothing here changes ComfyUI, Ollama, Blender or CUDA/PyTorch.
"""
import asyncio
import hashlib
import shutil
import time
from pathlib import Path

import httpx

from .. import comfy, config as C

HF = "https://huggingface.co"
TARGET_ROOT = C.MODEL_ROOTS[0]          # Davency's shared model folder (where TRELLIS.2 and Pixal3D already are)
LOG = C.DATA_ROOT / "logs" / "model-downloads.log"
MARGIN_GB = 2.0


def _f(folder, name, gb, repo, path):
    return {"folder": folder, "file": name, "size_gb": gb, "repo": repo, "path": path}


SHARED = {
    "dino_l": _f("clip_vision", "dino_v3_L_naf_fp32.safetensors", 1.13, "Comfy-Org/Pixal3D", "clip_vision/dino_v3_L_naf_fp32.safetensors"),
    "shape_vae": _f("vae", "trellis_2_shape_vae_bf16.safetensors", 1.02, "Comfy-Org/Pixal3D", "vae/trellis_2_shape_vae_bf16.safetensors"),
    "tex_vae": _f("vae", "trellis_2_texture_vae_bf16.safetensors", 0.88, "Comfy-Org/Pixal3D", "vae/trellis_2_texture_vae_bf16.safetensors"),
    "birefnet": _f("background_removal", "birefnet.safetensors", 0.41, "Comfy-Org/BiRefNet", "background_removal/birefnet.safetensors"),
    "moge": _f("geometry_estimation", "moge_2_vitl_normal_fp16.safetensors", 0.62, "Comfy-Org/MoGe", "geometry_estimation/moge_2_vitl_normal_fp16.safetensors"),
}
NOT_MEASURED = "not measured here yet (the benchmark records peak VRAM)"

MODELS = {
    "trellis2_pixal3d": {
        "name": "TRELLIS.2 + Pixal3D", "vendor": "Microsoft (TRELLIS.2) + Tencent ARC (Pixal3D), repackaged by Comfy-Org",
        "version": "TRELLIS.2 4B int8 convrot + Pixal3D int8 convrot", "architecture": "sparse-voxel flow transformer (shape) with pixel-aligned Pixal3D conditioning, voxel texture bake",
        "inputs": "1 picture", "multiview": False, "outputs": "textured GLB (base colour baked in Davency); 3D Engine adds normal, roughness, metallic, AO",
        "texture": "yes", "pbr": "base colour from the model; normal / roughness / metallic / AO baked by God's Eye in 3D Engine",
        "segmentation": "no (parts are split in 3D Engine or built separately with the Reference Studio parts route)",
        "license": "MIT (TRELLIS.2); Pixal3D per Comfy-Org/Pixal3D", "windows": "yes: ComfyUI built-in nodes", "native": True, "integrated": True,
        "task": "3d", "roles": ["single"], "vram": NOT_MEASURED,
        "measured": "Funko from its original picture: 87% six-view outline match (PASSED, 19 Nov 2026); desk fan parts assembled 68%",
        "files": [_f("diffusion_models", "trellis_2_int8_convrot.safetensors", 4.89, "Comfy-Org/TRELLIS.2", "diffusion_models/trellis_2_int8_convrot.safetensors"),
                  _f("diffusion_models", "pixal3d_int8_convrot.safetensors", 5.20, "Comfy-Org/Pixal3D", "diffusion_models/pixal3d_int8_convrot.safetensors"),
                  SHARED["shape_vae"], SHARED["tex_vae"], SHARED["dino_l"], SHARED["moge"], SHARED["birefnet"]]},
    "pixal3d_mv": {
        "name": "Pixal3D multi-view", "vendor": "Tencent ARC, repackaged by Comfy-Org", "version": "int8 convrot",
        "architecture": "TRELLIS.2-style flow model conditioned on four camera-posed views",
        "inputs": "front, left, back, right (4 posed views)", "multiview": True, "outputs": "textured GLB", "texture": "yes",
        "pbr": "as TRELLIS.2 + Pixal3D", "segmentation": "no", "license": "per Comfy-Org/Pixal3D", "windows": "yes: ComfyUI built-in nodes",
        "native": True, "integrated": True, "task": "3d_mv", "roles": ["multi"], "vram": NOT_MEASURED,
        "measured": "benchmark 20 Nov 2026 (raw mesh, same four views and seed): desk fan 53% (a flat sheet), Funko 32%; 65-97 s, 9-12.6 GB peak VRAM",
        "files": [_f("diffusion_models", "pixal3d_multiview_int8_convrot.safetensors", 5.20, "Comfy-Org/Pixal3D", "diffusion_models/pixal3d_multiview_int8_convrot.safetensors"),
                  SHARED["shape_vae"], SHARED["tex_vae"], SHARED["dino_l"], SHARED["birefnet"]]},
    "hunyuan3d_2mv": {
        "name": "Hunyuan3D 2.0 multi-view", "vendor": "Tencent, repackaged by Comfy-Org", "version": "hunyuan3d-dit-v2-mv fp16",
        "architecture": "flow-matching DiT on a 3D ShapeVAE latent, conditioned on up to four views (front / left / back / right)",
        "inputs": "any of front, left, back, right", "multiview": True, "outputs": "untextured mesh (God's Eye projects colours from the views in 3D Engine)",
        "texture": "no (shape only in ComfyUI)", "pbr": "baked by God's Eye in 3D Engine", "segmentation": "no",
        "license": "Tencent Hunyuan Community Licence (not licensed in the EU, UK or South Korea)", "windows": "yes: ComfyUI built-in nodes",
        "native": True, "integrated": True, "task": "hy_mv", "roles": ["multi"], "vram": "measured: 6.5-6.9 GB peak (benchmark, 20 Nov 2026)",
        "measured": "benchmark 20 Nov 2026, same four approved views and seed: desk fan outline 73% (Pixal3D multi-view 53%), Funko 91% (Pixal3D multi-view 32%); "
                    "55-58 s. Finished game models through All Sides (21 Nov 2026, six-view match): Funko 91% all-quad (Pixal3D multi-view 41%, "
                    "TRELLIS.2 from one picture 87%), desk fan 63% (Pixal3D multi-view 45-46%; thin grille wires fall back to triangles). "
                    "Raw mesh is untextured: colours are projected from the four views (skin about 15% darker than the views); not carved",
        "settings": {"steps": 20, "cfg": 7.5, "resolution": 3072, "octree": 256},
        "files": [_f("checkpoints", "hunyuan3d-dit-v2-mv_fp16.safetensors", 4.59, "Comfy-Org/hunyuan3D_2.0_repackaged", "split_files/hunyuan3d-dit-v2-mv_fp16.safetensors")]},
    "hunyuan3d_2mv_turbo": {
        "name": "Hunyuan3D 2.0 multi-view turbo", "vendor": "Tencent, repackaged by Comfy-Org", "version": "hunyuan3d-dit-v2-mv-turbo fp16",
        "architecture": "step-distilled version of Hunyuan3D 2.0 multi-view (guidance-distilled)", "inputs": "any of front, left, back, right",
        "multiview": True, "outputs": "untextured mesh", "texture": "no (shape only)", "pbr": "baked by God's Eye in 3D Engine", "segmentation": "no",
        "license": "Tencent Hunyuan Community Licence (not licensed in the EU, UK or South Korea)", "windows": "yes: ComfyUI built-in nodes",
        "native": True, "integrated": True, "task": "hy_mv", "roles": ["multi"], "vram": NOT_MEASURED, "measured": None,
        "settings": {"steps": 20, "cfg": 4.0, "guidance": 3.5, "resolution": 3072, "octree": 256},
        "files": [_f("checkpoints", "hunyuan3d-dit-v2-mv-turbo_fp16.safetensors", 4.59, "Comfy-Org/hunyuan3D_2.0_repackaged", "split_files/hunyuan3d-dit-v2-mv-turbo_fp16.safetensors")]},
    "hunyuan3d_2": {
        "name": "Hunyuan3D 2.0", "vendor": "Tencent, repackaged by Comfy-Org", "version": "hunyuan3d-dit-v2 fp16",
        "architecture": "flow-matching DiT on a 3D ShapeVAE latent", "inputs": "1 picture", "multiview": False, "outputs": "untextured mesh",
        "texture": "no (shape only)", "pbr": "baked by God's Eye in 3D Engine", "segmentation": "no",
        "license": "Tencent Hunyuan Community Licence (not licensed in the EU, UK or South Korea)", "windows": "yes: ComfyUI built-in nodes",
        "native": True, "integrated": False, "task": "hy_single", "roles": ["single"], "vram": NOT_MEASURED, "measured": None,
        "settings": {"steps": 20, "cfg": 7.5, "resolution": 3072, "octree": 256},
        "files": [_f("checkpoints", "hunyuan3d-dit-v2_fp16.safetensors", 4.59, "Comfy-Org/hunyuan3D_2.0_repackaged", "split_files/hunyuan3d-dit-v2_fp16.safetensors")]},
    "hunyuan3d_21": {
        "name": "Hunyuan3D 2.1", "vendor": "Tencent, repackaged by Comfy-Org", "version": "hunyuan_3d_v2.1",
        "architecture": "flow-matching DiT on a 3D ShapeVAE latent (2.1 shape model)", "inputs": "1 picture", "multiview": False,
        "outputs": "untextured mesh (Tencent's PBR paint model is not part of ComfyUI)", "texture": "no (shape only in ComfyUI)",
        "pbr": "baked by God's Eye in 3D Engine", "segmentation": "no",
        "license": "Tencent Hunyuan Community Licence (not licensed in the EU, UK or South Korea)", "windows": "yes: ComfyUI built-in nodes",
        "native": True, "integrated": False, "task": "hy_single", "roles": ["single"],
        "vram": "vendor: about 10 GB for shape generation (Tencent's Hunyuan3D-2.1 README); not measured here", "measured": None,
        "settings": {"steps": 30, "cfg": 5.0, "resolution": 4096, "octree": 256, "crop": "center"},
        "files": [_f("checkpoints", "hunyuan_3d_v2.1.safetensors", 6.86, "Comfy-Org/hunyuan3D_2.1_repackaged", "hunyuan_3d_v2.1.safetensors")]},
    "triposplat": {
        "name": "TripoSplat", "vendor": "VAST-AI", "version": "triposplat fp16", "architecture": "image-to-Gaussian-splat diffusion, converted to a mesh by SplatToMesh",
        "inputs": "1 picture", "multiview": False, "outputs": "Gaussian splat + mesh from the splat (vertex colours)", "texture": "vertex colour",
        "pbr": "no", "segmentation": "no", "license": "MIT", "windows": "yes: ComfyUI built-in nodes", "native": True, "integrated": False,
        "task": None, "roles": ["single"], "vram": NOT_MEASURED, "measured": None,
        "test_note": "a splat model: its mesh comes from a splat-to-mesh conversion, so expect softer geometry than TRELLIS.2",
        "files": [_f("diffusion_models", "triposplat_fp16.safetensors", 0.69, "VAST-AI/TripoSplat", "diffusion_models/triposplat_fp16.safetensors"),
                  _f("clip_vision", "dino_v3_vit_h.safetensors", 1.57, "VAST-AI/TripoSplat", "clip_vision/dino_v3_vit_h.safetensors"),
                  _f("vae", "flux2-vae.safetensors", 0.31, "VAST-AI/TripoSplat", "vae/flux2-vae.safetensors"),
                  _f("vae", "triposplat_vae_decoder_fp16.safetensors", 0.54, "VAST-AI/TripoSplat", "vae/triposplat_vae_decoder_fp16.safetensors"),
                  SHARED["birefnet"]]},
    # ---- need their own Python environment (compiled CUDA extensions); not offered as one-click installs
    "triposg": {"name": "TripoSG", "vendor": "VAST-AI", "version": "1.5B", "architecture": "rectified-flow transformer on an SDF VAE (geometry only)",
                "inputs": "1 picture", "multiview": False, "outputs": "untextured mesh", "texture": "no", "pbr": "no", "segmentation": "no", "license": "MIT",
                "windows": "needs its own Python environment (diso / mesh extraction builds); not part of ComfyUI", "native": False, "integrated": False,
                "roles": [], "vram": "vendor: at least 8 GB", "size_note": "7.40 GB of weights (VAST-AI/TripoSG)", "files": []},
    "sf3d": {"name": "Stable Fast 3D", "vendor": "Stability AI", "version": "1.0", "architecture": "feed-forward large reconstruction model with UV unwrap",
             "inputs": "1 picture", "multiview": False, "outputs": "textured GLB (fast, low detail)", "texture": "yes", "pbr": "roughness / metallic values",
             "segmentation": "no", "license": "Stability AI Community Licence (gated: accept on Hugging Face)",
             "windows": "needs its own environment with a compiled texture-baker extension", "native": False, "integrated": False, "roles": [],
             "vram": "not measured", "size_note": "3.75 GB (stabilityai/stable-fast-3d)", "files": []},
    "hi3dgen": {"name": "Hi3DGen", "vendor": "Stable-X", "version": "trellis-normal v0.1", "architecture": "normal-map-bridged TRELLIS v1",
                "inputs": "1 picture", "multiview": False, "outputs": "untextured mesh", "texture": "no", "pbr": "no", "segmentation": "no", "license": "MIT",
                "windows": "needs the TRELLIS v1 environment (spconv, kaolin, nvdiffrast): hard to build on Windows", "native": False, "integrated": False,
                "roles": [], "vram": "not measured", "size_note": "2.47 GB (Stable-X/trellis-normal-v0-1)", "files": []},
    "hunyuan21_paint": {"name": "Hunyuan3D 2.1 PBR paint", "vendor": "Tencent", "version": "hunyuan3d-paintpbr-v2-1",
                        "architecture": "multi-view diffusion texture painter (PBR: albedo, metallic, roughness)", "inputs": "mesh + picture",
                        "multiview": True, "outputs": "PBR texture maps for an existing mesh", "texture": "yes (dedicated texture model)", "pbr": "yes",
                        "segmentation": "no", "license": "Tencent Hunyuan Community Licence (not licensed in the EU, UK or South Korea)", "native": False,
                        "integrated": True, "roles": ["texture"],
                        "windows": "yes: its own environment under D:\\GodsEyeTools\\hy3dpaint with the CUDA rasteriser built locally (Settings > Dependencies)",
                        "vram": "measured 23 Dec 2026 (rock chest, 6 views at 512 px, painted at 2048 px): peak 13.0 GB VRAM, 29 GB RAM, 57.5 s",
                        "size_note": "6.4 GB paint model + 4.3 GB DINOv2-giant + 64 MB Real-ESRGAN; used by Generate textures (paints onto the approved UVs)",
                        "files": []},
}
DEFAULTS = {"single": "trellis2_pixal3d", "multi": "pixal3d_mv"}


# ------------------------------------------------------------------ state
def _present(f: dict) -> Path | None:
    for r in C.MODEL_ROOTS:
        p = r / f["folder"] / f["file"]
        if p.is_file() and p.stat().st_size >= f["size_gb"] * 2**30 * 0.97:
            return p
    return None


def defaults() -> dict:
    s = C.get_settings().get("models3d") or {}
    return {k: s.get(k) or v for k, v in DEFAULTS.items()}


def disk() -> dict:
    u = shutil.disk_usage(TARGET_ROOT)
    return {"folder": str(TARGET_ROOT), "free_gb": round(u.free / 2**30, 1), "total_gb": round(u.total / 2**30, 1)}


def status() -> dict:
    d = defaults()
    out = []
    for mid, m in MODELS.items():
        files = [{**f, "present": bool(_present(f)), "where": str(_present(f) or "")} for f in m["files"]]
        missing = [f for f in files if not f["present"]]
        row = {"id": mid, **{k: v for k, v in m.items() if k != "files"}, "files": files,
               "installed": bool(m["files"]) and not missing, "missing_gb": round(sum(f["size_gb"] for f in missing), 2),
               "download_gb": round(sum(f["size_gb"] for f in missing), 2), "default_for": [k for k, v in d.items() if v == mid],
               "can_download": bool(m["native"] and m["files"] and missing), "download": DL.get(mid)}
        if mid == "hunyuan21_paint":         # its own environment, not Davency weight files
            from ..pipeline import hy3dpaint
            row["installed"] = hy3dpaint.status()["installed"]
        out.append(row)
    return {"models": out, "defaults": d, "disk": disk(), "davency": "ComfyUI built-in nodes (no custom nodes)", "benchmarks": _bench_summary()}


def _bench_summary() -> dict:
    try:
        from . import benchmark
        return benchmark.summary()
    except Exception:   # noqa
        return {}


def set_default(role: str, mid: str) -> dict:
    if role not in DEFAULTS:
        raise ValueError("role must be single or multi")
    m = MODELS.get(mid)
    if not m:
        raise KeyError(mid)
    if role not in m["roles"]:
        raise ValueError(f"{m['name']} is not a {role}-view model")
    if not m["integrated"]:
        raise ValueError(f"{m['name']} is not connected to the 3D pipeline yet; it can be tested and benchmarked, and becomes selectable once it "
                         "is wired in and has beaten the current default on the benchmark")
    if m["files"] and any(not _present(f) for f in m["files"]):
        raise ValueError(f"{m['name']} is not fully installed")
    s = dict(C.get_settings().get("models3d") or {})
    s[role] = mid
    C.save_settings({"models3d": s})
    return defaults()


# ------------------------------------------------------------------ verify (size + the SHA-256 the official repo publishes)
async def _official_sha(f: dict) -> str | None:
    folder = f["path"].rsplit("/", 1)[0] if "/" in f["path"] else ""
    async with httpx.AsyncClient(timeout=30, follow_redirects=True, headers={"User-Agent": "local-model-manager"}) as c:
        r = await c.get(f"{HF}/api/models/{f['repo']}/tree/main" + (f"/{folder}" if folder else ""))
    if r.status_code != 200:
        return None
    for it in r.json():
        if it.get("path") == f["path"]:
            return (it.get("lfs") or {}).get("oid")
    return None


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(16 * 2**20), b""):
            h.update(chunk)
    return h.hexdigest()


async def verify(mid: str) -> dict:
    m = MODELS.get(mid)
    if not m:
        raise KeyError(mid)
    res = []
    for f in m["files"]:
        p = _present(f)
        if not p:
            res.append({"file": f["file"], "ok": False, "problem": "missing"})
            continue
        want = await _official_sha(f)
        got = await asyncio.to_thread(_sha256, p)
        res.append({"file": f["file"], "ok": want is None or want == got, "sha256": got, "official_sha256": want,
                    "problem": None if want is None or want == got else "SHA-256 differs from the official file",
                    "note": "the repo publishes no SHA-256 for this file: size checked only" if want is None else None})
    return {"model": mid, "ok": bool(res) and all(r["ok"] for r in res), "files": res}


# ------------------------------------------------------------------ download (official repo only, after confirmation, resumable, hash-checked)
DL: dict[str, dict] = {}
_tasks: dict[str, asyncio.Task] = {}


def _log(text: str):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as fh:
        fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}\t{text}\n")


def plan(mid: str) -> dict:
    """What a download would do, for the confirmation dialog."""
    m = MODELS.get(mid)
    if not m:
        raise KeyError(mid)
    missing = [f for f in m["files"] if not _present(f)]
    need = round(sum(f["size_gb"] for f in missing), 2)
    dk = disk()
    return {"model": mid, "name": m["name"], "files": [{"file": f["file"], "folder": f["folder"], "size_gb": f["size_gb"],
                                                        "source": f"{HF}/{f['repo']}/blob/main/{f['path']}"} for f in missing],
            "download_gb": need, "free_gb": dk["free_gb"], "free_after_gb": round(dk["free_gb"] - need, 1), "folder": dk["folder"],
            "fits": dk["free_gb"] - need >= MARGIN_GB, "license": m["license"], "vram": m["vram"], "native": m["native"]}


async def download(mid: str, confirm: bool) -> dict:
    m = MODELS.get(mid)
    if not m:
        raise KeyError(mid)
    if not m["native"] or not m["files"]:
        raise ValueError(f"{m['name']} needs its own Python environment and is not offered as a one-click install: {m.get('windows')}")
    pl = plan(mid)
    if not pl["files"]:
        raise ValueError(f"{m['name']} is already installed")
    if not pl["fits"]:
        raise ValueError(f"not enough disk space: {pl['download_gb']} GB needed, {pl['free_gb']} GB free in {pl['folder']} "
                         f"(keeping {MARGIN_GB:g} GB spare)")
    if not confirm:
        raise ValueError(f"confirm the download first ({pl['download_gb']} GB from Hugging Face, licence: {m['license']})")
    if mid in _tasks and not _tasks[mid].done():
        return DL[mid]
    DL[mid] = {"state": "starting", "file": None, "done_gb": 0.0, "total_gb": pl["download_gb"], "started": time.time(), "error": None, "speed_mbs": None}
    _tasks[mid] = asyncio.get_running_loop().create_task(_download(mid, [f for f in m["files"] if not _present(f)]))
    _log(f"{mid}: download confirmed ({pl['download_gb']} GB)")
    return DL[mid]


async def _download(mid: str, files: list[dict]):
    st = DL[mid]
    done_before = 0.0
    try:
        for f in files:
            dest = TARGET_ROOT / f["folder"] / f["file"]
            dest.parent.mkdir(parents=True, exist_ok=True)
            part = dest.with_name(dest.name + ".part")
            url = f"{HF}/{f['repo']}/resolve/main/{f['path']}"
            st.update(state="downloading", file=f["file"])
            have = part.stat().st_size if part.exists() else 0
            headers = {"User-Agent": "local-model-manager", **({"Range": f"bytes={have}-"} if have else {})}
            t0, got0 = time.time(), have
            async with httpx.AsyncClient(timeout=httpx.Timeout(60, connect=30), follow_redirects=True) as c:
                async with c.stream("GET", url, headers=headers) as r:
                    if r.status_code == 200 and have:
                        have = 0          # the server ignored the range: start over
                    elif r.status_code not in (200, 206):
                        raise RuntimeError(f"Hugging Face answered {r.status_code} for {f['file']}")
                    with open(part, "ab" if have else "wb") as fh:
                        n = have
                        async for chunk in r.aiter_bytes(8 * 2**20):
                            if st.get("cancel"):
                                raise asyncio.CancelledError()
                            fh.write(chunk)
                            n += len(chunk)
                            dt = max(0.5, time.time() - t0)
                            st.update(done_gb=round(done_before + n / 2**30, 2), speed_mbs=round((n - got0) / dt / 2**20, 1))
            st.update(state="checking", file=f["file"])
            want = await _official_sha(f)
            got = await asyncio.to_thread(_sha256, part)
            if want and want != got:
                part.unlink(missing_ok=True)
                raise RuntimeError(f"{f['file']}: SHA-256 {got[:12]}... differs from the official {want[:12]}...; the file was deleted")
            part.replace(dest)
            done_before += f["size_gb"]
            _log(f"{mid}: {f['file']} downloaded and verified (sha256 {got[:16]}...{' (repo publishes no hash: size only)' if not want else ''})")
        st.update(state="done", file=None, finished=time.time())
        _log(f"{mid}: installed")
    except asyncio.CancelledError:
        st.update(state="cancelled", error="cancelled (the partial file is kept so the download can resume)")
        _log(f"{mid}: download cancelled")
    except Exception as e:  # noqa
        st.update(state="error", error=f"{type(e).__name__}: {e}"[:400])
        _log(f"{mid}: download failed: {st['error']}")


def cancel_download(mid: str) -> dict:
    if mid not in DL:
        raise KeyError(mid)
    DL[mid]["cancel"] = True
    return DL[mid]


def remove(mid: str, confirm: bool) -> dict:
    """Delete the model's own weight files (files another installed model also uses stay). The pipeline defaults cannot be removed."""
    m = MODELS.get(mid)
    if not m:
        raise KeyError(mid)
    if mid in defaults().values():
        raise ValueError(f"{m['name']} is a current default: choose another default first")
    others = {(f["folder"], f["file"]) for k, o in MODELS.items() if k != mid and all(_present(x) for x in o["files"]) and o["files"]
              for f in o["files"]}
    todo = [(f, _present(f)) for f in m["files"] if _present(f) and (f["folder"], f["file"]) not in others]
    if not confirm:
        raise ValueError("confirm first: this deletes " + ", ".join(f"{f['file']} ({f['size_gb']} GB)" for f, _ in todo) if todo else "nothing to delete")
    freed = 0.0
    for f, p in todo:
        freed += p.stat().st_size / 2**30
        p.unlink()
        _log(f"{mid}: removed {p}")
    return {"ok": True, "removed": [f["file"] for f, _ in todo], "freed_gb": round(freed, 2),
            "kept_shared": [f["file"] for f in m["files"] if (f["folder"], f["file"]) in others]}


# ------------------------------------------------------------------ Davency graphs for models that are installed but not yet in the pipeline
def hunyuan_graph(mid: str, images: dict, seed: int, prefix: str) -> dict:
    """API graph for Hunyuan3D 2.0 / 2.0 multi-view / 2.1, the same nodes and settings as ComfyUI's official templates.
    images: {"front": <Davency input name>, ...} (one picture for the single-view models)."""
    m = MODELS[mid]
    s = m["settings"]
    ck = m["files"][0]["file"]
    g = {"ck": {"class_type": "ImageOnlyCheckpointLoader", "inputs": {"ckpt_name": ck}},
         "ms": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["ck", 0], "shift": 1.0}},
         "lat": {"class_type": "EmptyLatentHunyuan3Dv2", "inputs": {"resolution": s["resolution"], "batch_size": 1}}}
    views = ["front", "left", "back", "right"] if m["multiview"] else ["front"]
    enc = {}
    for v in views:
        if not images.get(v):
            continue
        g[f"img_{v}"] = {"class_type": "LoadImage", "inputs": {"image": images[v]}}
        g[f"cve_{v}"] = {"class_type": "CLIPVisionEncode", "inputs": {"clip_vision": ["ck", 1], "image": [f"img_{v}", 0], "crop": s.get("crop", "none")}}
        enc[v] = [f"cve_{v}", 0]
    if not enc:
        raise ValueError("no picture given")
    if m["multiview"]:
        g["cond"] = {"class_type": "Hunyuan3Dv2ConditioningMultiView", "inputs": enc}
    else:
        g["cond"] = {"class_type": "Hunyuan3Dv2Conditioning", "inputs": {"clip_vision_output": enc["front"]}}
    pos = ["cond", 0]
    if s.get("guidance"):
        g["fg"] = {"class_type": "FluxGuidance", "inputs": {"conditioning": ["cond", 0], "guidance": s["guidance"]}}
        pos = ["fg", 0]
    g["ks"] = {"class_type": "KSampler", "inputs": {"model": ["ms", 0], "positive": pos, "negative": ["cond", 1], "latent_image": ["lat", 0],
                                                    "seed": int(seed), "steps": s["steps"], "cfg": s["cfg"], "sampler_name": "euler",
                                                    "scheduler": "normal", "denoise": 1.0}}
    g["dec"] = {"class_type": "VAEDecodeHunyuan3D", "inputs": {"samples": ["ks", 0], "vae": ["ck", 2], "num_chunks": 8000, "octree_resolution": s["octree"]}}
    g["mesh"] = {"class_type": "VoxelToMesh", "inputs": {"voxel": ["dec", 0], "algorithm": "surface net", "threshold": 0.6}}
    g["save"] = {"class_type": "SaveGLB", "inputs": {"mesh": ["mesh", 0], "filename_prefix": prefix}}
    return g


async def check_graph(g: dict) -> list[str]:
    """Every node class and input name in the graph exists in the running Davency (problems; empty = fine)."""
    async with httpx.AsyncClient(timeout=60) as c:
        oi = (await c.get(f"{C.COMFY_URL}/object_info")).json()
    probs = []
    for nid, n in g.items():
        spec = oi.get(n["class_type"])
        if not spec:
            probs.append(f"{nid}: Davency has no node {n['class_type']}")
            continue
        known = set((spec.get("input") or {}).get("required", {})) | set((spec.get("input") or {}).get("optional", {}))
        probs += [f"{nid}: {n['class_type']} has no input '{k}'" for k in n["inputs"] if k not in known]
        probs += [f"{nid}: {n['class_type']} needs '{k}'" for k in (spec.get("input") or {}).get("required", {}) if k not in n["inputs"]]
    return probs

