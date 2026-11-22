"""Runs inside MoMask's own Python environment, with the working directory = momask-codes (MIT, Guo et al. 2024).

argv: request.json result.json
request: {"mode": "generate" | "edit", "text": str, "frames": int (20 fps; 0 = let MoMask's length estimator choose), "seed": int,
          "cond_scale": float, "temperature": float, "topkr": float, "time_steps": int, "variations": int, "device": "cuda" | "cpu",
          edit only: "source": path to the source motion's features (.npy, 263 per frame), "sections": [[start_frame, end_frame], ...] to regenerate}
result:  {"ok", "samples": [{"joints": T x 22 x 3 (HumanML3D: metres, Y up, facing +Z), "features": path .npy}], "fps": 20, "device", "seconds"}
"""
import json
import os
import sys
import time
import traceback
from os.path import join as pjoin

req = json.load(open(sys.argv[1], encoding="utf-8"))
out = sys.argv[2]
res = {"ok": False}
t0 = time.time()
try:
    import numpy as np
    for _alias, _t in (("float", float), ("int", int), ("bool", bool), ("object", object)):   # MoMask (2023) uses aliases NumPy 1.24 removed
        if not hasattr(np, _alias):
            setattr(np, _alias, _t)
    import torch
    import torch.nn.functional as F
    from torch.distributions.categorical import Categorical

    sys.path.insert(0, os.getcwd())
    from models.mask_transformer.transformer import MaskTransformer, ResidualTransformer
    from models.vq.model import RVQVAE, LengthEstimator
    from utils.fixseed import fixseed
    from utils.get_opt import get_opt
    from utils.motion_process import recover_from_ric

    dev = torch.device("cuda:0" if req.get("device", "cuda") == "cuda" and torch.cuda.is_available() else "cpu")
    CK, DS = "./checkpoints", "t2m"
    NAME, RES = "t2m_nlayer8_nhead6_ld384_ff1024_cdp0.1_rvq6ns", "tres_nlayer8_ld384_ff1024_rvq6ns_cdp0.2_sw"
    fixseed(int(req.get("seed", 10107)))

    model_opt = get_opt(pjoin(CK, DS, NAME, "opt.txt"), device=dev)
    vq_opt = get_opt(pjoin(CK, DS, model_opt.vq_name, "opt.txt"), device=dev)
    vq_opt.dim_pose = 263
    vq = RVQVAE(vq_opt, vq_opt.dim_pose, vq_opt.nb_code, vq_opt.code_dim, vq_opt.output_emb_width, vq_opt.down_t, vq_opt.stride_t, vq_opt.width,
                vq_opt.depth, vq_opt.dilation_growth_rate, vq_opt.vq_act, vq_opt.vq_norm)
    ck = torch.load(pjoin(CK, DS, vq_opt.name, "model", "net_best_fid.tar"), map_location="cpu", weights_only=False)
    vq.load_state_dict(ck["vq_model" if "vq_model" in ck else "net"])
    model_opt.num_tokens, model_opt.num_quantizers, model_opt.code_dim = vq_opt.nb_code, vq_opt.num_quantizers, vq_opt.code_dim

    res_opt = get_opt(pjoin(CK, DS, RES, "opt.txt"), device=dev)
    res_opt.num_quantizers, res_opt.num_tokens = vq_opt.num_quantizers, vq_opt.nb_code
    rt = ResidualTransformer(code_dim=vq_opt.code_dim, cond_mode="text", latent_dim=res_opt.latent_dim, ff_size=res_opt.ff_size,
                             num_layers=res_opt.n_layers, num_heads=res_opt.n_heads, dropout=res_opt.dropout, clip_dim=512,
                             shared_codebook=vq_opt.shared_codebook, cond_drop_prob=res_opt.cond_drop_prob, share_weight=res_opt.share_weight,
                             clip_version="ViT-B/32", opt=res_opt)
    ck = torch.load(pjoin(CK, DS, RES, "model", "net_best_fid.tar"), map_location="cpu", weights_only=False)
    rt.load_state_dict(ck["res_transformer"], strict=False)

    mt = MaskTransformer(code_dim=model_opt.code_dim, cond_mode="text", latent_dim=model_opt.latent_dim, ff_size=model_opt.ff_size,
                         num_layers=model_opt.n_layers, num_heads=model_opt.n_heads, dropout=model_opt.dropout, clip_dim=512,
                         cond_drop_prob=model_opt.cond_drop_prob, clip_version="ViT-B/32", opt=model_opt)
    ck = torch.load(pjoin(CK, DS, NAME, "model", "latest.tar"), map_location="cpu", weights_only=False)
    mt.load_state_dict(ck["t2m_transformer" if "t2m_transformer" in ck else "trans"], strict=False)

    le = LengthEstimator(512, 50)
    ck = torch.load(pjoin(CK, DS, "length_estimator", "model", "finest.tar"), map_location="cpu", weights_only=False)
    le.load_state_dict(ck["estimator"])
    for m in (vq, rt, mt, le):
        m.eval().to(dev)
    mean = np.load(pjoin(CK, DS, model_opt.vq_name, "meta", "mean.npy"))
    std = np.load(pjoin(CK, DS, model_opt.vq_name, "meta", "std.npy"))
    res["load_seconds"] = round(time.time() - t0, 1)

    text = req["text"]
    n = max(1, min(4, int(req.get("variations", 1))))
    captions = [text] * n
    kw = dict(timesteps=int(req.get("time_steps", 18)), cond_scale=float(req.get("cond_scale", 4)), temperature=float(req.get("temperature", 1.0)),
              topk_filter_thres=float(req.get("topkr", 0.9)), gsample=bool(req.get("gumbel", False)))
    with torch.no_grad():
        if req.get("mode", "generate") == "edit":
            src = np.load(req["source"])
            L = min(len(src), 196) // 4 * 4
            src = src[:L]
            motion = (src - mean) / std
            if L < 196:
                motion = np.concatenate([motion, np.zeros((196 - L, motion.shape[1]))], axis=0)
            motion = torch.from_numpy(motion)[None].float().to(dev).repeat(n, 1, 1)
            tokens, _ = vq.encode(motion)
            mask = torch.zeros_like(tokens[..., 0])
            for a, b in req["sections"]:
                mask[:, max(0, int(a) // 4): max(int(a) // 4 + 1, int(b) // 4)] = 1
            token_lens = torch.LongTensor([L // 4] * n).to(dev)
            mids = mt.edit(captions, tokens[..., 0].clone(), token_lens, force_mask=False, edit_mask=mask.bool().clone(), **kw)
            mids = rt.generate(mids, captions, token_lens, temperature=1, cond_scale=2)
            res["edited_frames"] = [[int(a) // 4 * 4, max(int(a) // 4 + 1, int(b) // 4) * 4] for a, b in req["sections"]]
        else:
            frames = int(req.get("frames") or 0)
            if frames <= 0:
                emb = mt.encode_text(captions)
                token_lens = Categorical(F.softmax(le(emb), dim=-1)).sample()
                token_lens = torch.clamp(token_lens, 10, 49)
            else:
                token_lens = torch.LongTensor([max(10, min(196, frames)) // 4] * n).to(dev)
            mids = mt.generate(captions, token_lens, **kw)
            mids = rt.generate(mids, captions, token_lens, temperature=1, cond_scale=5)
        pred = vq.forward_decoder(mids).detach().cpu().numpy()
    data = pred * std + mean
    samples = []
    stem = os.path.splitext(out)[0]
    for k in range(n):
        L = int(token_lens[k]) * 4
        feat = data[k][:L]
        joints = recover_from_ric(torch.from_numpy(feat).float(), 22).numpy()
        fp = f"{stem}_{k}.npy"
        np.save(fp, feat)
        samples.append({"joints": joints.round(5).tolist(), "features": fp, "frames": L})
    res.update({"ok": True, "samples": samples, "fps": 20, "device": str(dev), "seconds": round(time.time() - t0, 1),
                "gpu": torch.cuda.get_device_name(0) if dev.type == "cuda" else None})
except Exception as e:  # noqa
    res["error"] = f"{type(e).__name__}: {e}"
    res["trace"] = traceback.format_exc()[-3000:]
json.dump(res, open(out, "w", encoding="utf-8"))
