"""ComfyUI integration: capability discovery, workflow building, submission, monitoring, output collection.

Workflows come from ComfyUI's own bundled templates (copied into GodsEye/workflows) and are submitted through the
existing comfy-mcp server (it converts UI-format graphs to API format); progress comes from ComfyUI's websocket and
completion from /history. Nothing here fabricates results: a job succeeds only when ComfyUI reports output files that
exist on disk.
"""
import asyncio, json, os, queue, random, re, shutil, subprocess, threading, time, urllib.parse
import httpx, websockets
from . import config as C

ASPECTS = {"1:1": (1024, 1024), "16:9": (1344, 768), "9:16": (768, 1344), "4:3": (1152, 896),
           "3:4": (896, 1152), "3:2": (1216, 832), "2:3": (832, 1216), "21:9": (1536, 640)}

# task -> required model files (subfolder, filename, GB, source url)
HF = "https://huggingface.co"
REQUIRES = {
    "t2i": {"title": "Text-to-image (Z-Image-Turbo Int8)", "template": "z_image_turbo_int8.json", "files": [
        ("diffusion_models", "z_image_turbo_int8_convrot.safetensors", 5.78, f"{HF}/Comfy-Org/z_image_turbo/resolve/main/split_files/diffusion_models/z_image_turbo_int8_convrot.safetensors"),
        ("text_encoders", "qwen_3_4b_fp8_mixed.safetensors", 5.25, f"{HF}/Comfy-Org/z_image_turbo/resolve/main/split_files/text_encoders/qwen_3_4b_fp8_mixed.safetensors"),
        ("vae", "ae.safetensors", 0.31, f"{HF}/Comfy-Org/z_image_turbo/resolve/main/split_files/vae/ae.safetensors")]},
    "edit": {"title": "Image edit / image-to-image (Qwen-Image-Edit 2511 Int8)", "template": "image_qwen_image_edit_2511_int8.json", "files": [
        ("diffusion_models", "qwen_image_edit_2511_int8_convrot.safetensors", 19.09, f"{HF}/Comfy-Org/Qwen-Image-Edit_ComfyUI/resolve/main/split_files/diffusion_models/qwen_image_edit_2511_int8_convrot.safetensors"),
        ("text_encoders", "qwen_2.5_vl_7b_fp8_scaled.safetensors", 8.74, f"{HF}/Comfy-Org/HunyuanVideo_1.5_repackaged/resolve/main/split_files/text_encoders/qwen_2.5_vl_7b_fp8_scaled.safetensors"),
        ("vae", "qwen_image_vae.safetensors", 0.24, f"{HF}/Comfy-Org/Qwen-Image_ComfyUI/resolve/main/split_files/vae/qwen_image_vae.safetensors"),
        ("loras", "Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors", 0.79, f"{HF}/lightx2v/Qwen-Image-Edit-2511-Lightning/resolve/main/Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors")]},
    "3d": {"title": "Image-to-3D (TRELLIS.2 + Pixal3D)", "template": "3d_pixal3d_trellis2_image_to_model.json", "files": [
        ("diffusion_models", "trellis_2_int8_convrot.safetensors", 4.9, ""), ("diffusion_models", "pixal3d_int8_convrot.safetensors", 5.2, ""),
        ("vae", "trellis_2_shape_vae_bf16.safetensors", 1.0, ""), ("vae", "trellis_2_texture_vae_bf16.safetensors", 0.9, ""),
        ("clip_vision", "dino_v3_L_naf_fp32.safetensors", 1.1, ""), ("geometry_estimation", "moge_2_vitl_normal_fp16.safetensors", 0.6, ""),
        ("background_removal", "birefnet.safetensors", 0.4, "")]},
    "3d_mv": {"title": "Multi-view to 3D (Pixal3D multi-view)", "template": "3d_pixal3d_multi_views.json", "files": [
        ("diffusion_models", "pixal3d_multiview_int8_convrot.safetensors", 5.58, ""),
        ("vae", "trellis_2_shape_vae_bf16.safetensors", 1.0, ""), ("vae", "trellis_2_texture_vae_bf16.safetensors", 0.9, ""),
        ("clip_vision", "dino_v3_L_naf_fp32.safetensors", 1.1, ""), ("background_removal", "birefnet.safetensors", 0.4, "")]},
    "video": {"title": "Text/Image-to-video (Wan 2.2 TI2V 5B)", "template": "video_wan2_2_5B_ti2v.json", "files": [
        ("diffusion_models", "wan2.2_ti2v_5B_fp16.safetensors", 9.31, f"{HF}/Comfy-Org/Wan_2.2_ComfyUI_Repackaged/resolve/main/split_files/diffusion_models/wan2.2_ti2v_5B_fp16.safetensors"),
        ("text_encoders", "umt5_xxl_fp8_e4m3fn_scaled.safetensors", 6.27, f"{HF}/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/split_files/text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors"),
        ("vae", "wan2.2_vae.safetensors", 1.31, f"{HF}/Comfy-Org/Wan_2.2_ComfyUI_Repackaged/resolve/main/split_files/vae/wan2.2_vae.safetensors")]},
    # ---- MiniMax H3 (best open model, Nov 2026). Licence: MiniMax H3 Community Licence (not for use in the US, EU, UK, South Korea).
    "t2i_h3": {"title": "Text-to-image (MiniMax H3 Image)", "template": "image_minimax_h3_image_t2i.json", "files": [
        ("diffusion_models", "minimax_h3_image_pruned_int8_convrot.safetensors", 20.98, "https://huggingface.co/Comfy-Org/MiniMax-H3-Image/resolve/main/diffusion_models/minimax_h3_image_pruned_int8_convrot.safetensors"),
        ("text_encoders", "qwen3vl_32b_minimax_h3_int8_convrot.safetensors", 27.14, "https://huggingface.co/Comfy-Org/MiniMax-H3/resolve/main/text_encoders/qwen3vl_32b_minimax_h3_int8_convrot.safetensors"),
        ("text_encoders", "qwen3.5_9b_w4a8_gptq.safetensors", 7.34, f"{HF}/Comfy-Org/Qwen3.5/resolve/main/text_encoders/qwen3.5_9b_w4a8_gptq.safetensors"),
        ("vae", "minimax_h3_image_vae_fp16.safetensors", 1.17, "https://huggingface.co/Comfy-Org/MiniMax-H3-Image/resolve/main/vae/minimax_h3_image_vae_fp16.safetensors")]},
    "edit_h3": {"title": "Image edit (MiniMax H3 Image)", "template": "image_minimax_h3_image_edit.json", "files": [
        ("diffusion_models", "minimax_h3_image_pruned_int8_convrot.safetensors", 20.98, "https://huggingface.co/Comfy-Org/MiniMax-H3-Image/resolve/main/diffusion_models/minimax_h3_image_pruned_int8_convrot.safetensors"),
        ("text_encoders", "qwen3vl_32b_minimax_h3_int8_convrot.safetensors", 27.14, "https://huggingface.co/Comfy-Org/MiniMax-H3/resolve/main/text_encoders/qwen3vl_32b_minimax_h3_int8_convrot.safetensors"),
        ("text_encoders", "qwen3.5_9b_w4a8_gptq.safetensors", 7.34, f"{HF}/Comfy-Org/Qwen3.5/resolve/main/text_encoders/qwen3.5_9b_w4a8_gptq.safetensors"),
        ("vae", "minimax_h3_image_vae_fp16.safetensors", 1.17, "https://huggingface.co/Comfy-Org/MiniMax-H3-Image/resolve/main/vae/minimax_h3_image_vae_fp16.safetensors")]},
    "video_h3": {"title": "Text/Image-to-video with sound (MiniMax H3)", "template": "video_minimax_h3_t2v.json", "files": [
        ("diffusion_models", "minimax_h3_fl2va_pruned_int8_convrot.safetensors", 20.97, "https://huggingface.co/Comfy-Org/MiniMax-H3/resolve/main/diffusion_models/minimax_h3_fl2va_pruned_int8_convrot.safetensors"),
        ("text_encoders", "qwen3vl_32b_minimax_h3_int8_convrot.safetensors", 27.14, "https://huggingface.co/Comfy-Org/MiniMax-H3/resolve/main/text_encoders/qwen3vl_32b_minimax_h3_int8_convrot.safetensors"),
        ("vae", "minimax_h3_video_vae_int8_convrot.safetensors", 2.81, "https://huggingface.co/Comfy-Org/MiniMax-H3/resolve/main/vae/minimax_h3_video_vae_int8_convrot.safetensors"),
        ("vae", "minimax_h3_audio_vae_fp32.safetensors", 0.61, "https://huggingface.co/Comfy-Org/MiniMax-H3/resolve/main/vae/minimax_h3_audio_vae_fp32.safetensors"),
        ("loras", "minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors", 1.96, "https://huggingface.co/lightx2v/Minimax-h3-Turbo/resolve/main/minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors")]},
}

ENGINES = {"t2i": ["t2i_h3", "t2i"], "edit": ["edit_h3", "edit"], "video": ["video_h3", "video"]}
ENGINE_NAMES = {"t2i_h3": "MiniMax H3 Image", "t2i": "Z-Image Turbo", "edit_h3": "MiniMax H3 Image", "edit": "Qwen-Image-Edit 2511",
                "video_h3": "MiniMax H3", "video": "Wan 2.2 5B"}
H3_ASPECT = {"1:1": "1:1 (Square)", "16:9": "16:9 (Widescreen)", "9:16": "9:16 (Portrait Widescreen)", "4:3": "4:3 (Standard)", "3:4": "3:4 (Portrait Standard)",
             "3:2": "3:2 (Photo)", "2:3": "2:3 (Portrait Photo)", "21:9": "21:9 (Ultrawide)"}


H3_RATIO = {"1:1 (Square)": 1.0, "16:9 (Widescreen)": 16 / 9, "9:16 (Portrait Widescreen)": 9 / 16, "4:3 (Standard)": 4 / 3,
            "3:4 (Portrait Standard)": 3 / 4, "3:2 (Photo)": 3 / 2, "2:3 (Portrait Photo)": 2 / 3, "21:9 (Ultrawide)": 21 / 9}


def res_size(label: str, mp: float, mult: int = 32) -> tuple[int, int]:
    """Width/height ComfyUI's ResolutionSelector gives for an aspect label and megapixels (1 MP = 1024*1024)."""
    import math
    r, total = H3_RATIO.get(label, 1.0), mp * 1024 * 1024
    return round(math.sqrt(total * r) / mult) * mult, round(math.sqrt(total / r) / mult) * mult


def closest_aspect(path) -> str:
    """The ResolutionSelector aspect label nearest to an image's own shape, so a start frame is not squashed."""
    import math
    from PIL import Image
    try:
        with Image.open(path) as im:
            ratio = im.width / im.height
    except Exception:
        return "16:9 (Widescreen)"
    return min(H3_RATIO, key=lambda k: abs(math.log(H3_RATIO[k] / ratio)))


def pick(task: str) -> str:
    """Which installed workflow runs a task: your choice in Settings, else the best one that is installed."""
    opts = ENGINES.get(task, [task])
    want = (C.get_settings().get("engines") or {}).get(task)
    if want in opts and not missing(want):
        return want
    return next((k for k in opts if not missing(k)), opts[-1])


# (resolution, orientation) -> (width, height); all multiples of 32 as the Wan 2.2 VAE requires
VIDEO_SIZES = {("480p", "landscape"): (832, 480), ("480p", "portrait"): (480, 832), ("480p", "square"): (640, 640),
               ("720p", "landscape"): (1280, 704), ("720p", "portrait"): (704, 1280), ("720p", "square"): (960, 960)}


def have(sub: str, name: str, gb: float | None = None) -> bool:
    """True when the file exists and, if its size is known, is fully downloaded (a partial download does not count)."""
    for r in C.MODEL_ROOTS:
        f = r / sub / name
        if f.exists() and (not gb or f.stat().st_size >= gb * 1e9 * 0.97):
            return True
    return False


def missing(task: str, fast: bool = True) -> list[dict]:
    out = []
    for sub, name, gb, url in REQUIRES[task]["files"]:
        if task == "edit" and not fast and sub == "loras":
            continue
        if not have(sub, name, gb):
            out.append({"folder": sub, "file": name, "size_gb": gb, "url": url})
    return out


def capabilities() -> dict:
    caps = {}
    for t, spec in REQUIRES.items():
        miss = missing(t)
        wired = True
        caps[t] = {
            "title": spec["title"], "installed": not miss, "available": (not miss) and wired,
            "missing": miss, "missing_gb": round(sum(m["size_gb"] for m in miss), 2),
            "files": [{"folder": s, "file": n, "size_gb": g, "present": have(s, n, g)} for s, n, g, _ in spec["files"]],
            "notes": {
                "t2i": "Seeds, aspect ratios and 1-8 variations supported. Z-Image-Turbo runs at CFG 1, so negative prompts have no effect and are not offered.",
                "edit": "Edits a previous or uploaded image from a text instruction. 4-step Lightning LoRA is used for speed.",
                "3d": "Single reference image -> textured GLB (TRELLIS.2 shape + Pixal3D), then processed in 3D Engine.",
                "3d_mv": "Front, left, back and right views -> textured GLB. Missing views are drawn by MiniMax H3 from your picture first.",
                "video": "Wan 2.2 TI2V 5B: text-to-video and image-to-video, 24 fps, 1-8 s, 480p or 720p.",
                "t2i_h3": "Top open image model (Nov 2026). Native 2048x2048, built-in prompt enhancer, 6 steps. Licence excludes the US, EU, UK and South Korea.",
                "edit_h3": "Instruction-based editing with the same H3 model; keeps the reference layout.",
                "video_h3": "Top open video model with generated sound; text or start image, 24 fps, up to 10 s, 8-step turbo.",
            }[t],
            "engine": ENGINE_NAMES.get(t, t),
        }
    for task in ENGINES:   # which workflow actually runs each task right now
        caps[task]["active"] = pick(task)
        caps[task]["active_name"] = ENGINE_NAMES.get(caps[task]["active"], caps[task]["active"])
    return caps


# ---------------------------------------------------------------- workflow builders
def _load(name):
    return json.loads((C.WORKFLOWS / name).read_text(encoding="utf-8"))


def _sub(wf):
    return {n["id"]: n for n in wf["definitions"]["subgraphs"][0]["nodes"]}


def stage_input(src: str) -> str:
    name = f"ge_{int(time.time() * 1000)}_{os.path.basename(src)}"
    C.COMFY_IN.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, C.COMFY_IN / name)
    return name


def _h3_add_pictures(wf: dict, top: dict, names: list[str], mp: float):
    """Connect extra staged pictures to MiniMaxH3ImageConditioning's images.image_2.. inputs. Each one gets its own LoadImage and
    the same two resize steps as picture 1 (scale to `mp` megapixels, then to a multiple of 32), copied from the template's nodes."""
    import copy
    cond = top[32]
    nid = max(n["id"] for n in wf["nodes"])
    lid = max(max(l[0] for l in wf["links"]), int(wf.get("last_link_id") or 0))
    for k, name in enumerate(names, start=2):
        slot = next(i for i, x in enumerate(cond["inputs"]) if x["name"] == f"images.image_{k}")
        load, scale, mult = copy.deepcopy(top[45]), copy.deepcopy(top[56]), copy.deepcopy(top[48])
        for n in (load, scale, mult):
            nid += 1
            n["id"] = nid
            n["pos"] = [n["pos"][0], n["pos"][1] + 460 * (k - 1)]
        load["widgets_values"] = [name, "image"]
        load.get("widgets_values_named", {}).update(image=name)
        scale["widgets_values"][1] = mp
        scale.get("widgets_values_named", {})["resize_type.megapixels"] = mp
        l1, l2, l3 = lid + 1, lid + 2, lid + 3
        lid += 3
        load["outputs"][0]["links"], load["outputs"][1]["links"] = [l1], None
        scale["inputs"][0]["link"], scale["outputs"][0]["links"] = l1, [l2]
        mult["inputs"][0]["link"], mult["outputs"][0]["links"] = l2, [l3]
        cond["inputs"][slot]["link"] = l3
        wf["nodes"] += [load, scale, mult]
        wf["links"] += [[l1, load["id"], 0, scale["id"], 0, "IMAGE"], [l2, scale["id"], 0, mult["id"], 0, "IMAGE"],
                        [l3, mult["id"], 0, 32, slot, "IMAGE"]]
    wf["last_node_id"], wf["last_link_id"] = nid, lid


def prune_to(wf: dict, outputs: set[int]) -> dict:
    """Keep only the nodes the given output nodes need (and notes); drop every other node and every link that touches one."""
    nodes = {n["id"]: n for n in wf["nodes"]}
    links = {l[0]: l for l in wf["links"]}            # [id, from_node, from_slot, to_node, to_slot, type]
    keep, stack = set(), list(outputs)
    while stack:
        nid = stack.pop()
        if nid in keep or nid not in nodes:
            continue
        keep.add(nid)
        for i in nodes[nid].get("inputs") or []:
            if i.get("link") is not None and i["link"] in links:
                stack.append(links[i["link"]][1])
    wf["nodes"] = [n for n in wf["nodes"] if n["id"] in keep or n["type"] in ("Note", "MarkdownNote")]
    wf["links"] = [l for l in wf["links"] if l[1] in keep and l[3] in keep]
    live = {l[0] for l in wf["links"]}
    for n in wf["nodes"]:
        for o in n.get("outputs") or []:
            o["links"] = [x for x in (o.get("links") or []) if x in live]
    return wf


def geometry_only(wf: dict) -> dict:
    """TRELLIS.2 image-to-3D without its texture branch (redesign Batch 3, issue #58): the saved model is the smoothed, decimated mesh
    (node 238) instead of the textured one, and everything only the texture needed is removed: the texture sampler (12 steps), its
    decode, the 700k-face UV unwrap and the colour / normal / AO bakes. Measured on the chest (23 Nov 2026): that branch took 2 min 46 s
    of the 7 min 43 s in Davency. The template's node ids are checked first, so a changed template fails loudly instead of saving
    something else."""
    top = {n["id"]: n for n in wf["nodes"]}
    want = {322: "Save3DAdvanced", 285: "MeshToFile3D", 238: "MeshSmoothNormals", 186: "DecimateMesh"}
    wrong = [f"{k} is {top[k]['type'] if k in top else 'missing'} (expected {t})" for k, t in want.items() if top.get(k, {}).get("type") != t]
    if wrong:
        raise ComfyError("the TRELLIS.2 template changed, geometry-only cannot be built: " + "; ".join(wrong))
    links = {l[0]: l for l in wf["links"]}
    inp = next(i for i in top[285]["inputs"] if i["name"] == "mesh")
    lid = inp["link"]
    old = links[lid][1]
    links[lid][1], links[lid][2] = 238, 0                   # MeshToFile3D (saved) <- MeshSmoothNormals(Decimate(...)): no texture
    for o in top[old].get("outputs") or []:
        o["links"] = [x for x in (o.get("links") or []) if x != lid]
    top[238]["outputs"][0]["links"] = sorted(set((top[238]["outputs"][0].get("links") or []) + [lid]))
    return prune_to(wf, {322})


def build(task: str, p: dict, seed: int, img_name: str | None, tag: str) -> dict:
    if task == "t2i":
        wf = _load("z_image_turbo_int8.json")
        w, h = ASPECTS.get(p.get("aspect", "1:1"), (1024, 1024))
        if p.get("width") and p.get("height"):
            w, h = int(p["width"]) // 16 * 16, int(p["height"]) // 16 * 16
        for n in wf["definitions"]["subgraphs"][0]["nodes"]:
            if n["type"] == "CLIPTextEncode":
                n["widgets_values"] = [p["prompt"]]
            elif n["type"] == "EmptySD3LatentImage":
                n["widgets_values"] = [w, h, int(p.get("count", 1))]
            elif n["type"] == "KSampler":
                n["widgets_values"][0], n["widgets_values"][1] = seed, "fixed"
        for n in wf["nodes"]:
            if n["type"] == "SaveImage":
                n["widgets_values"] = [f"godseye/{tag}"]
        return wf
    if task == "edit":
        wf = _load("image_qwen_image_edit_2511_int8.json")
        sn = _sub(wf)
        sn[151]["widgets_values"] = [p["prompt"]]
        sn[168]["widgets_values"] = [True]  # 4-step Lightning LoRA
        sn[169]["widgets_values"][0], sn[169]["widgets_values"][1] = seed, "fixed"
        for n in wf["nodes"]:
            if n["type"] == "LoadImage":
                n["widgets_values"] = [img_name, "image"]
            elif n["type"] == "SaveImageAdvanced":
                n["widgets_values"][0] = f"godseye/{tag}"
        return wf
    if task == "video":
        wf = _load("video_wan2_2_5B_ti2v.json")
        nd = {n["id"]: n for n in wf["nodes"]}
        fps = max(8, min(30, int(p.get("fps", 24))))
        sec = max(1.0, min(8.0, float(p.get("duration", 4))))
        length = max(9, int(round(sec * fps / 4)) * 4 + 1)  # Wan needs 4n+1 frames
        w, h = VIDEO_SIZES.get((p.get("resolution", "480p"), p.get("orientation", "landscape")), (832, 480))
        nd[55]["widgets_values"] = [w, h, length, 1]
        nd[57]["widgets_values"] = [fps]
        nd[6]["widgets_values"] = [p["prompt"]]
        if p.get("negative"):
            nd[7]["widgets_values"] = [p["negative"]]
        nd[3]["widgets_values"][0], nd[3]["widgets_values"][1] = seed, "fixed"
        nd[58]["widgets_values"][0] = f"godseye/{tag}"
        if img_name:  # image-to-video: switch the template's start image on
            nd[56]["mode"] = 0
            nd[56]["widgets_values"] = [img_name, "image"]
        p["_frames"], p["_size"] = length, (w, h)
        return wf
    if task == "t2i_h3":
        wf = _load("image_minimax_h3_image_t2i.json")
        top = {n["id"]: n for n in wf["nodes"]}
        mp = 2.4 if p.get("quality", "max") == "high" and not C.get_settings().get("max_mode") else 4.0   # 4 MP = native; sampling is only seconds of the total
        top[14]["widgets_values"] = [H3_ASPECT.get(p.get("aspect", "1:1"), "1:1 (Square)"), mp, 32]
        wv = top[23]["widgets_values"]
        wv[0], wv[1], wv[2] = p["prompt"], bool(p.get("enhance", True)), seed
        _sub(wf)[15]["widgets_values"][1] = 16384   # prompt enhancer thinks first; at the template's 8192 tokens its JSON answer can be cut off
        top[9]["widgets_values"] = [f"godseye/{tag}"]
        return wf
    if task == "edit_h3":
        wf = _load("image_minimax_h3_image_edit.json")
        top = {n["id"]: n for n in wf["nodes"]}
        top[43]["widgets_values"] = [p["prompt"]]
        top[45]["widgets_values"] = [img_name, "image"]
        top[38]["widgets_values"][0], top[38]["widgets_values"][1] = seed, "fixed"
        if p.get("steps"):
            top[38]["widgets_values"][2] = max(1, min(50, int(p["steps"])))
        if p.get("cfg"):
            top[38]["widgets_values"][3] = max(1.0, min(10.0, float(p["cfg"])))
        if p.get("extra_images"):   # <Picture 2> ... <Picture 5>: more real pictures for the conditioning node (it has five inputs)
            _h3_add_pictures(wf, top, list(p["extra_images"])[:4], float(p.get("extra_mp") or 1.0))
        top[61]["widgets_values"] = [bool(p.get("enhance", True))]
        top[34]["widgets_values"][1] = 16384        # enhancer token limit: 8196 truncated its answer in testing (edit ran on an empty caption)
        top[56]["widgets_values"][1] = float(p["mp"]) if p.get("mp") else (2.4 if p.get("quality", "max") == "high" and not C.get_settings().get("max_mode") else 4.0)
        top[9]["widgets_values"] = [f"godseye/{tag}"]
        return wf
    if task == "video_h3":
        wf = _load("video_minimax_h3_i2v.json" if img_name else "video_minimax_h3_t2v.json")
        top = {n["id"]: n for n in wf["nodes"]}
        res = p.get("resolution", "480p")
        mp = {"480p": 0.4, "720p": 0.9}.get(res, 0.4)          # 0.4 MP = 864x480 at 16:9, 0.9 MP = 1280x736
        orient = p.get("orientation", "landscape")
        aspect = {"landscape": "16:9 (Widescreen)", "portrait": "9:16 (Portrait Widescreen)", "square": "1:1 (Square)"}.get(orient, "16:9 (Widescreen)")
        if img_name:   # follow the start image's own shape
            aspect = closest_aspect(C.COMFY_IN / img_name)
        sec = max(1.0, min(10.0, float(p.get("duration", 5))))
        sub = top[105 if img_name else 140]
        wv = sub["widgets_values"]
        wv[0], wv[3], wv[4] = p["prompt"], sec, seed
        wv[6] = "qwen3vl_32b_minimax_h3_int8_convrot.safetensors"   # the 8-bit encoder (the FP4 one needs a newer GPU than an RTX 3090)
        wv[9], wv[12] = bool(p.get("turbo", True)), 8                # 8-step turbo LoRA
        if img_name:
            top[114]["widgets_values"] = [img_name, "image"]
        top[115]["widgets_values"] = [aspect, mp, 32]               # width/height feed the model in both templates
        top[92]["widgets_values"][0] = f"godseye/{tag}"
        frames = max(5, round(sec * 24))                            # the model's grid is 17k+5 frames at 24 fps
        p["_frames"], p["_size"], p["fps"] = frames + (5 - frames % 17) % 17, res_size(aspect, mp), 24
        return wf
    if task == "3d_mv":
        # img_name: a sheet of four 1024px panels (front, left, back, right) already cut out, height-matched and centred on black
        # by jobs.compose_views. The template would crop every view to its own outline, which rescales a narrow front view to the
        # size of a long side view; so each panel goes straight from its crop to the conditioning (crop -> save -> conditioning).
        wf = _load("3d_pixal3d_multi_views.json")
        top = {n["id"]: n for n in wf["nodes"]}
        links = {l[0]: l for l in wf["links"]}
        S = int(p.get("panel", 1024))
        top[364]["widgets_values"] = [img_name, "image"]
        for i, (crop, masked, link) in enumerate(((338, 312, 1388), (341, 349, 1394), (342, 350, 1397), (345, 352, 1401))):
            top[crop]["widgets_values"][0] = {"x": i * S, "y": 0, "width": S, "height": S}
            links[link][1], links[link][2] = crop, 0                       # save/conditioning now fed by the crop itself
            top[crop]["outputs"][0]["links"] = sorted(set((top[crop]["outputs"][0].get("links") or []) + [link]))
            top[masked]["outputs"][0]["links"] = [x for x in (top[masked]["outputs"][0].get("links") or []) if x != link]
        for k, off in ((12, 1), (18, 2), (3, 3), (23, 4)):                 # vary the samplers with the job seed
            top[k]["widgets_values"][0], top[k]["widgets_values"][1] = (seed + off) % (2**50), "fixed"
        top[372]["widgets_values"][0] = f"3d/godseye/{tag}"
        if p.get("fov"):   # the views' real field of view (MoGe), not the rig default of 20 degrees
            top[324]["widgets_values"][0] = float(p["fov"])
        return wf
    if task == "3d":
        wf = _load("3d_pixal3d_trellis2_image_to_model.json")
        for n in wf["nodes"]:
            if n["type"] == "LoadImage":
                n["widgets_values"] = [img_name, "image"]
            elif n["type"] == "Save3DAdvanced":
                n["widgets_values"][0] = f"3d/godseye/{tag}"
        if p.get("geometry_only"):
            geometry_only(wf)
        return wf
    raise ValueError(task)


# ---------------------------------------------------------------- MCP submission (comfy-mcp converts UI graph -> API)
class _Mcp:
    def __init__(self):
        env = dict(os.environ, COMFY_BIN=str(C.COMFY_CLI))
        self.p = subprocess.Popen([str(C.COMFY_MCP)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  env=env, text=True, bufsize=1, creationflags=0x08000000)
        self.q, self.i = queue.Queue(), 0
        threading.Thread(target=lambda: [self.q.put(l) for l in self.p.stdout], daemon=True).start()
        self.rpc("initialize", {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "godseye", "version": "1"}})
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        self.p.stdin.flush()

    def rpc(self, method, params, timeout=120):
        self.i += 1
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.i, "method": method, "params": params}) + "\n")
        self.p.stdin.flush()
        while True:
            r = json.loads(self.q.get(timeout=timeout))
            if r.get("id") == self.i:
                return r

    def tool(self, name, args, timeout=120):
        r = self.rpc("tools/call", {"name": name, "arguments": args}, timeout)
        if "error" in r:
            raise RuntimeError(json.dumps(r["error"]))
        txt = "".join(c.get("text", "") for c in r["result"]["content"] if c.get("type") == "text")
        try:
            return json.loads(txt)
        except Exception:
            return {"raw": txt}

    def close(self):
        try:
            self.p.terminate()
        except Exception:
            pass


ON_SUBMIT: list = []   # fn(prompt_id): jobs.py records every Davency prompt on the job that submitted it, so a prompt whose job ended
                       # (a restart, a crash) can be found and stopped, while prompts from ComfyUI's own window are never touched


def submitted(pid: str | None):
    for h in ON_SUBMIT:
        try:
            h(pid)
        except Exception:   # noqa: recording never stops a generation
            pass


def _submit_blocking(path: str) -> dict:
    m = _Mcp()
    try:
        return m.tool("run_workflow", {"workflow_path": path, "wait": False})
    finally:
        m.close()


class Cancelled(Exception):
    """The user cancelled the job while Davency was working on it."""


class ComfyError(Exception):
    def __init__(self, msg, oom=False):
        super().__init__(msg)
        self.oom = oom


async def _watch_ws(client_id: str, pid: str, on_progress, task: str = ""):
    """Best-effort live progress; completion is decided by /history, never by this."""
    enhancer = task in ("t2i_h3", "edit_h3")   # H3's prompt enhancer is an LLM: its "progress" counts tokens up to 8192, not steps
    try:
        async with websockets.connect(f"{C.COMFY_WS}/ws?clientId={client_id}", max_size=None, open_timeout=5) as ws:
            node_cache = {}
            async for msg in ws:
                if isinstance(msg, bytes):
                    continue
                d = json.loads(msg)
                t, data = d.get("type"), d.get("data", {})
                if data.get("prompt_id") not in (None, pid):
                    continue
                if t == "progress" and enhancer and data.get("max", 0) > 200:
                    await on_progress(None, f"Enhancing the prompt ({data.get('value')} tokens written)")
                elif t == "progress":
                    await on_progress(data.get("value", 0) / max(1, data.get("max", 1)), f"Sampling step {data.get('value')}/{data.get('max')}")
                elif t == "executing" and data.get("node"):
                    await on_progress(None, "Davency is processing the workflow")
    except asyncio.CancelledError:
        raise
    except Exception:
        pass


async def _interrupt(c, pid: str):
    """Stop Davency working on this prompt (running: /interrupt, waiting: remove from its queue)."""
    try:
        await c.post(f"{C.COMFY_URL}/interrupt", json={"prompt_id": pid})
        await c.post(f"{C.COMFY_URL}/queue", json={"delete": [pid]})
    except Exception:
        pass


def _collect_outputs(hist_entry: dict) -> list[dict]:
    files = []
    for node_id, out in (hist_entry.get("outputs") or {}).items():
        for key, val in out.items():
            if isinstance(val, list):
                for it in val:
                    if isinstance(it, dict) and it.get("type") == "output" and it.get("filename"):
                        p = C.COMFY_OUT / it.get("subfolder", "") / it["filename"]
                        files.append({"node": node_id, "kind": key, "path": str(p), "exists": p.is_file()})
    return files


async def run_api(prompt: dict, timeout: int = 300) -> list[dict]:
    """Run a small API-format graph directly (no UI conversion) and return its output files."""
    import uuid
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(f"{C.COMFY_URL}/prompt", json={"prompt": prompt, "client_id": uuid.uuid4().hex})
        if r.status_code != 200:
            raise ComfyError(f"Davency rejected the graph: {r.text[:400]}")
        pid = r.json()["prompt_id"]
        submitted(pid)
        t0 = time.time()
        while time.time() - t0 < timeout:
            await asyncio.sleep(0.8)
            h = (await c.get(f"{C.COMFY_URL}/history/{pid}")).json().get(pid)
            if h:
                st = h.get("status", {})
                if st.get("status_str") == "error":
                    d = next((m[1] for m in st.get("messages", []) if m[0] == "execution_error"), {})
                    raise ComfyError(d.get("exception_message") or "Davency reported an error")
                if st.get("completed"):
                    return _collect_outputs(h)
    raise ComfyError("Timed out waiting for Davency")


async def estimate_fov(image_name: str) -> float | None:
    """Horizontal field of view (degrees) of a staged picture, measured by MoGe 2 (MoGeInference -> MoGeGeometryToFOV).
    Pixal3D multi-view needs the views' real FOV: its node says 20 for rig renders and "MoGeGeometryToFOV on one of the views for
    photos". God's Eye always sent 20, while its views are photo-like H3 pictures. None when MoGe is not installed or fails."""
    g = {"m": {"class_type": "LoadMoGeModel", "inputs": {"model_name": "moge_2_vitl_normal_fp16.safetensors"}},
         "l": {"class_type": "LoadImage", "inputs": {"image": image_name}},
         "i": {"class_type": "MoGeInference", "inputs": {"moge_model": ["m", 0], "image": ["l", 0], "resolution_level": 9, "fov_x_degrees": 0.0,
                                                          "batch_size": 1, "force_projection": True, "apply_mask": True, "refine_steps": 0}},
         "f": {"class_type": "MoGeGeometryToFOV", "inputs": {"moge_geometry": ["i", 0], "axis": "horizontal", "unit": "degrees"}},
         "p": {"class_type": "PreviewAny", "inputs": {"source": ["f", 0]}}}
    try:
        async with httpx.AsyncClient(timeout=30) as c:
            r = (await c.post(f"{C.COMFY_URL}/prompt", json={"prompt": g})).json()
            pid = r.get("prompt_id")
            submitted(pid)
            if not pid:
                return None
            t0 = time.time()
            while time.time() - t0 < 300:
                await asyncio.sleep(1.0)
                h = (await c.get(f"{C.COMFY_URL}/history/{pid}")).json().get(pid)
                if not h:
                    continue
                if (h.get("status") or {}).get("status_str") == "error":
                    return None
                ui = (h.get("outputs") or {}).get("p") or {}
                txt = (ui.get("text") or [None])[0]
                if txt is not None:
                    v = float(str(txt).strip().split()[0])
                    return v if 1.0 <= v <= 170.0 else None
                if (h.get("status") or {}).get("completed"):
                    return None
    except Exception:
        return None
    return None


async def foreground_masks(image_names: list[str], tag: str) -> list[str]:
    """BiRefNet foreground masks (white = object) for staged input images, in order."""
    g = {"m": {"class_type": "LoadBackgroundRemovalModel", "inputs": {"bg_removal_name": "birefnet.safetensors"}}}
    for i, name in enumerate(image_names):
        g[f"l{i}"] = {"class_type": "LoadImage", "inputs": {"image": name}}
        g[f"r{i}"] = {"class_type": "RemoveBackground", "inputs": {"bg_removal_model": ["m", 0], "image": [f"l{i}", 0]}}
        g[f"t{i}"] = {"class_type": "MaskToImage", "inputs": {"mask": [f"r{i}", 0]}}
        g[f"s{i}"] = {"class_type": "SaveImage", "inputs": {"images": [f"t{i}", 0], "filename_prefix": f"godseye/{tag}_mask{i}"}}
    files = await run_api(g)
    out = []
    for i in range(len(image_names)):
        f = next((x["path"] for x in files if x["node"] == f"s{i}"), None)
        if not f:
            raise ComfyError(f"no mask produced for view {i + 1}")
        out.append(f)
    return out


async def run_workflow(task: str, p: dict, seed: int, img_name: str | None, tag: str, on_progress, timeout=1800, cancelled=None) -> dict:
    """Submit a built workflow, stream progress, return {'prompt_id', 'files':[...], 'seconds'}."""
    wf = build(task, p, seed, img_name, tag)
    path = C.WORKFLOWS / f"_run_{tag}.json"
    path.write_text(json.dumps(wf), encoding="utf-8")
    await on_progress(0.0, "Submitting to Davency")
    sub = await asyncio.to_thread(_submit_blocking, str(path))
    pid = sub.get("prompt_id")
    if not pid:
        raise ComfyError(f"Davency rejected the workflow: {json.dumps(sub)[:600]}")
    submitted(pid)
    t0 = time.time()
    watcher = asyncio.create_task(_watch_ws(sub.get("client_id", ""), pid, on_progress, task))
    try:
        async with httpx.AsyncClient(timeout=20) as c:
            last_q = None
            while True:
                if cancelled and cancelled():
                    await _interrupt(c, pid)
                    raise Cancelled()
                if time.time() - t0 > timeout:
                    raise ComfyError("Timed out waiting for Davency")
                await asyncio.sleep(1.0)
                h = (await c.get(f"{C.COMFY_URL}/history/{pid}")).json().get(pid)
                if h:
                    st = h.get("status", {})
                    if st.get("status_str") == "error":
                        if cancelled and cancelled():
                            raise Cancelled()
                        msgs = [m for m in st.get("messages", []) if m[0] == "execution_error"]
                        d = msgs[0][1] if msgs else {}
                        text = d.get("exception_message") or "Davency reported an execution error"
                        oom = "out of memory" in (text + d.get("exception_type", "")).lower() or "OutOfMemory" in d.get("exception_type", "")
                        raise ComfyError(f"{d.get('node_type', 'node')}: {text}"[:800], oom=oom)
                    if st.get("completed") or h.get("outputs"):
                        files = _collect_outputs(h)
                        good = [f for f in files if f["exists"]]
                        if not good:
                            raise ComfyError("Job finished but Davency produced no output file on disk")
                        return {"prompt_id": pid, "files": good, "seconds": round(time.time() - t0, 1)}
                else:
                    q = (await c.get(f"{C.COMFY_URL}/queue")).json()
                    pos = next((i for i, it in enumerate(q.get("queue_pending", [])) if it[1] == pid), None)
                    if pos is not None and pos != last_q:
                        last_q = pos
                        await on_progress(None, f"Queued in Davency (position {pos + 1})")
    finally:
        watcher.cancel()
        try:
            path.unlink()
        except OSError:
            pass
