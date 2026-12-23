"""Runs inside Hunyuan3D 2.1 Paint's own Python environment (D:\\GodsEyeTools\\hy3dpaint\\env), never in God's Eye's backend.

    python hy3dpaint_run.py request.json out_dir

Paints PBR maps (albedo, metallic, roughness) onto a mesh's OWN UVs from one reference picture. Tencent's pipeline would remesh the
mesh and re-unwrap it with xatlas; God's Eye keeps the approved geometry and UVs, so this runner calls the same steps without those
two. request.json: {"code": <src\\hy3dpaint>, "root": <install dir>, "mesh": <.obj with UVs>, "image": <picture>, "tex": 4096,
"views": 6, "resolution": 512, "render": 2048, "seed": 0}. Writes albedo.png, metallic.png, roughness.png (row 0 = top = v 1, the
usual image orientation), view_<i>_albedo.png / view_<i>_mr.png, and prints one JSON line starting with "RESULT ".
"""
import json
import os
import sys
import time
import types


def _stage(name: str) -> None:
    msg = f"stage: {name}"
    try:
        import psutil
        import torch
        msg += f" (process {psutil.Process().memory_info().private / 2**30:.1f} GB, GPU {torch.cuda.memory_allocated() / 2**30:.1f} GB)"
    except Exception:  # noqa
        pass
    print(msg, flush=True)


def main(req_path: str, out: str) -> None:
    import faulthandler
    faulthandler.enable()        # a native crash (rasteriser, CUDA) still prints where it happened
    t0 = time.time()
    req = json.load(open(req_path, encoding="utf-8"))
    code, root = req["code"], req["root"]
    os.makedirs(out, exist_ok=True)
    os.environ.setdefault("HF_HOME", os.path.join(root, "hf"))
    os.environ["HF_HUB_OFFLINE"] = "1"          # never download while painting: the install step fetched everything
    sys.modules.setdefault("bpy", types.ModuleType("bpy"))   # only Tencent's OBJ -> GLB helper uses bpy; God's Eye exports with Blender
    sys.path.insert(0, code)
    os.chdir(code)

    import numpy as np
    import torch
    import torchvision.transforms.functional as _tvf
    # basicsr 1.4.2 (Real-ESRGAN's base) imports torchvision.transforms.functional_tensor, removed in torchvision 0.17: the same
    # function (rgb_to_grayscale) lives in torchvision.transforms.functional
    sys.modules.setdefault("torchvision.transforms.functional_tensor", _tvf)
    import trimesh
    from PIL import Image
    from textureGenPipeline import Hunyuan3DPaintConfig, Hunyuan3DPaintPipeline

    import gc
    from transformers import AutoModel
    _from_pretrained = AutoModel.from_pretrained

    def _lean(*a, **k):
        # Tencent's Dino_v2 loads DINOv2-giant in float32 (4.3 GB, plus a second copy while the model is built) and only then casts it
        # to float16. On the 3090 PC that pushed Windows past its commit limit right after the paint model (access violation, 23 Dec
        # 2026: commit free 1.0 GB at the crash). Loading it directly in float16 with low_cpu_mem_usage gives the same float16 weights.
        if "dinov2" in str(a[0] if a else k.get("pretrained_model_name_or_path", "")):
            gc.collect()
            k.setdefault("torch_dtype", torch.float16)
            k.setdefault("low_cpu_mem_usage", True)
        return _from_pretrained(*a, **k)
    AutoModel.from_pretrained = _lean

    import textureGenPipeline as _tgp

    def _load_models(self):
        # Tencent's UNet loader builds the 1.9-billion-parameter UNet in float32 (7.4 GB) next to its float16 weights (3.7 GB) and only
        # then casts it; built with float16 as the default type it is float16 from the start (same weights, about 7 GB less memory).
        # The upscaler (Real-ESRGAN) stays float32.
        torch.cuda.empty_cache()
        self.models["super_model"] = _tgp.imageSuperNet(self.config)
        gc.collect()
        prev = torch.get_default_dtype()
        torch.set_default_dtype(torch.float16)
        try:
            self.models["multiview_model"] = _tgp.multiviewDiffusionNet(self.config)
        finally:
            torch.set_default_dtype(prev)
        gc.collect()
    _tgp.Hunyuan3DPaintPipeline.load_models = _load_models

    views = int(req.get("views") or 6)
    cfg = Hunyuan3DPaintConfig(views, int(req.get("resolution") or 512))
    lean_dino = os.path.join(root, "models", "dinov2-giant-fp16")
    if os.path.isfile(os.path.join(lean_dino, "model.safetensors")):
        cfg.dino_ckpt_path = lean_dino          # float16 copy made by hy3dpaint_prepare.py (2.1 GB instead of 4.3 GB)
    cfg.multiview_cfg_path = os.path.join(code, "cfgs", "hunyuan-paint-pbr.yaml")
    cfg.realesrgan_ckpt_path = os.path.join(root, "ckpt", "RealESRGAN_x4plus.pth")
    cfg.texture_size = int(req.get("tex") or 4096)
    cfg.render_size = int(req.get("render") or 2048)
    torch.cuda.reset_peak_memory_stats()
    _stage("loading models")
    pipe = Hunyuan3DPaintPipeline(cfg)
    t_load = time.time() - t0

    seed = int(req.get("seed") or 0)
    mv = pipe.models["multiview_model"]
    orig_seed = mv.seed_everything
    mv.seed_everything = lambda _s: orig_seed(seed)      # Tencent fixes the seed at 0; God's Eye offers other seeds ("try again")

    mesh = trimesh.load(req["mesh"], process=False, force="mesh")
    if getattr(mesh.visual, "uv", None) is None or len(mesh.visual.uv) != len(mesh.vertices):
        raise RuntimeError("the mesh has no per-vertex UVs")
    _stage("mesh")
    pipe.render.load_mesh(mesh=mesh)
    vp = pipe.view_processor
    elevs, azims, weights = vp.bake_view_selection(cfg.candidate_camera_elevs, cfg.candidate_camera_azims, cfg.candidate_view_weights,
                                                   cfg.max_selected_view_num)
    normal_maps = vp.render_normal_multiview(elevs, azims, use_abs_coor=True)
    position_maps = vp.render_position_multiview(elevs, azims)

    img = Image.open(req["image"])
    img = img.resize((512, 512))
    if img.mode == "RGBA":
        bg = Image.new("RGB", img.size, (255, 255, 255))
        bg.paste(img, mask=img.getchannel("A"))
        img = bg
    style = [img.convert("RGB")]

    _stage("painting views")
    t1 = time.time()
    with torch.no_grad():
        mvs = mv(style, normal_maps + position_maps, prompt="high quality", custom_view_size=cfg.resolution, resize_input=True)
        t_views = time.time() - t1
        enh = {"albedo": [], "mr": []}
        for i in range(len(mvs["albedo"])):
            mvs["albedo"][i].save(os.path.join(out, f"view_{i}_albedo.png"))
            mvs["mr"][i].save(os.path.join(out, f"view_{i}_mr.png"))
            enh["albedo"].append(pipe.models["super_model"](mvs["albedo"][i]).resize((cfg.render_size, cfg.render_size)))
            enh["mr"].append(pipe.models["super_model"](mvs["mr"][i]).resize((cfg.render_size, cfg.render_size)))
        _stage("baking onto the UVs")
        tex, mask = vp.bake_from_multiview(enh["albedo"], elevs, azims, weights)
        mask_np = (mask.squeeze(-1).cpu().numpy() * 255).astype(np.uint8)
        tex_mr, mask_mr = vp.bake_from_multiview(enh["mr"], elevs, azims, weights)
        mask_mr_np = (mask_mr.squeeze(-1).cpu().numpy() * 255).astype(np.uint8)
        painted_share = float((mask_np > 0).mean())
        tex = vp.texture_inpaint(tex, mask_np)
        pipe.render.set_texture(tex, force_set=True)
        tex_mr = vp.texture_inpaint(tex_mr, mask_mr_np)
        pipe.render.set_texture_mr(tex_mr)

    def save(a, name, grey=False):
        a = np.clip(np.asarray(a, dtype=np.float32), 0.0, 1.0)
        if grey:
            a = a[..., 0]
        Image.fromarray((a * 255.0 + 0.5).astype(np.uint8)).save(os.path.join(out, name))

    save(pipe.render.get_texture(), "albedo.png")
    met, rough = pipe.render.get_texture_mr()
    save(met, "metallic.png", grey=True)
    save(rough, "roughness.png", grey=True)
    Image.fromarray(mask_np).save(os.path.join(out, "painted_mask.png"))
    res = {"ok": True, "views": [{"elev": float(e), "azim": float(a), "weight": float(w)} for e, a, w in zip(elevs, azims, weights)],
           "texture": cfg.texture_size, "render": cfg.render_size, "resolution": cfg.resolution, "seed": seed,
           "painted_share_of_texture": round(painted_share, 4),
           "seconds": {"load": round(t_load, 1), "views": round(t_views, 1), "total": round(time.time() - t0, 1)},
           "peak_vram_gb": round(torch.cuda.max_memory_allocated() / 2**30, 2)}
    try:
        import psutil
        mi = psutil.Process().memory_info()
        res["peak_ram_gb"] = round(getattr(mi, "peak_pagefile", getattr(mi, "peak_wset", 0)) / 2**30, 2)
    except Exception:  # noqa
        pass
    print("RESULT " + json.dumps(res), flush=True)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
