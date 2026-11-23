# Part models for hair, eyes and eyebrows (research, 23 Nov 2026)

Test B asks for hair as its own component, and eyes and eyebrows as independent geometry, "where requested". God's Eye has no model for this (pending issue #52). The candidates below come from their repository pages and Hugging Face cards, read on 23 Nov 2026. **Nothing has been downloaded or installed.**

**What each kind of model can do:**
- A **segmentation** model labels an existing surface. Painted-on eyes become a patch of the face, not eyeballs.
- Independent eye and eyebrow **geometry** needs one of:
  - a part **generator** (it completes or creates the part's surface);
  - a character generator that builds layers (body, clothes, hair) from the start.

| Model | What it does | Ask by name ("hair", "eyes") | Licence | Size / GPU | This PC (Windows, RTX 3090 24 GB) |
|---|---|---|---|---|---|
| [PartLLM](https://github.com/czvvd/PartLLM) (SIGGRAPH Asia 2026) | Segments an existing mesh (GLB): whole shape, **by part names**, or by clicks | **Yes** (`--part_names`) | Code Apache 2.0; the weights have no model card or licence | 9.84 GB checkpoint; VRAM not published | **Linux only as published**; runs natively only after a 2-line change (see below) |
| [Hunyuan3D-Part](https://github.com/Tencent-Hunyuan/Hunyuan3D-Part): P3-SAM + X-Part | P3-SAM segments any mesh; X-Part **generates complete part meshes** (hidden surfaces too); "light version" released | Not stated | Not stated in the pages (LICENSE file not read) | Not stated | Not stated |
| [StdGEN](https://github.com/hyz317/StdGEN) (CVPR 2025) | Generates a character from one picture already **split into body, clothes and hair** | No (fixed layers) | Apache 2.0 (code and weights) | Not stated; has a `--low_vram` option | Not stated; Python 3.9, torch 2.1.0 cu118, xformers, torch-scatter |
| [SegviGen](https://github.com/Nelipot-Lee/SegviGen) (SIGGRAPH 2026) | Segments a mesh (clicks, full, or guided by a 2D segmentation) | Not stated | MIT | ≥ 24 GB GPU | **Linux only**; builds TRELLIS.2 with flash-attn and nvdiffrast |
| [SAM3D-Part](https://github.com/Jiahao620/sam3d-part) (SIGGRAPH Asia 2026) | Click a part and get it as its own generated mesh | No (clicks) | SAM License (Meta), plus MIT and Tencent parts | About 14 GB of checkpoints; reference GPU **80 GB** | Unlikely: Linux build, many compiled CUDA extensions, 80 GB reference |
| [PartSAM](https://github.com/czvvd/PartSAM) (ICLR 2026) | Promptable mesh segmentation | Not stated | Not stated | Not stated | Linux packages; release status unclear |

## Recommendation

1. **PartLLM first**, for "hair" and "eyes" by name on God's Eye's own meshes. It fits the pipeline: it segments an existing approved mesh, and the names come from the request. Its size and Windows support were checked on 23 Nov 2026 (next section).
2. **Hunyuan3D-Part (X-Part)** for real geometry. Generated parts are complete, for example a closed head under the hair. Its licence and size must be read first.
3. **StdGEN** as a character generator with separate hair from the start (Apache 2.0). It would be another HD-mesh provider for characters, not a segmenter, and it does not mention eyes.

Not suitable here: SAM3D-Part (80 GB reference GPU) and SegviGen (Linux only).

## PartLLM on this PC (checked 23 Nov 2026)

Read from the [repository](https://github.com/czvvd/PartLLM) (install scripts, requirements, inference code) and the [Hugging Face file list](https://huggingface.co/Czvvd/PartLLM/tree/main). Nothing was downloaded.

**Size**
- Checkpoint: two safetensors files, 4.95 GB + 4.87 GB, **9.84 GB** in all. It is not gated.
- It holds everything, the point encoder too. Inference runs offline (`HF_HUB_OFFLINE=1`); the separate Utonia download only happens when `PARTLLM_UTONIA_ALLOW_DOWNLOAD=1`.
- No second base model: the language model is a Qwen3-VL of the 4B size (2560 hidden, 36 layers), stored in that checkpoint.
- Python environment: PyTorch 2.7 or 2.8 (cu128) plus about 35 packages. Several GB; not measured.
- Disk: E: has 15 GB free, too little. D: has 134 GB free, so it would go in `D:\GodsEyeTools\partllm`, next to MoMask.

**VRAM:** not published. An estimate from the config, to be measured after install:
- weights in bf16: about 10 GB;
- cache: 147 KB per token, and a run is about 4,096 point tokens plus up to 10,240 generated, so about 2 GB.
- About 12–14 GB in all, under the 3090's 24 GB.
- **Measured later: 16.9–27.9 GB per run**, over the card (see the ranger results below). The estimate was wrong.

**Input and output:** a mesh (GLB, OBJ, FBX, PLY, STL), sampled to 81,920 points. The output is one label per face, in the input mesh's face order, with an optional PLY per part. That fits the pipeline: the approved mesh can be split by face, and its vertices are never moved.

**Windows blockers**
- `scripts/install_gpu_deps.py` stops on anything but Linux ("PartLLM CUDA extensions currently require Linux"). `infer.sh` is bash and passes `--config /dev/null`. Both are avoidable: install the packages by hand and call the Python entry points directly.
- Windows wheels exist for Python 3.11 for every compiled package except one:
  - torch-scatter and torch-cluster (PyG, pt27/pt28 cu128);
  - spconv-cu120 / cu126 2.3.x;
  - pymeshlab, libigl, igraph, ray.
- **flash-attn has no Windows wheel**; PyPI has only the source. The code needs it in two places:
  - `test_mask_pred.py` loads the model with `attn_implementation="flash_attention_2"`;
  - the Utonia point encoder is built with `enable_flash=True` and asserts that flash_attn is installed.

  No environment on this PC has flash_attn: God's Eye, ComfyUI, MoMask.
- The torch installer reads "CUDA Version" from `nvidia-smi`. This driver (617.42) prints "CUDA UMD Version: 13.4", so detection fails; `PARTLLM_TORCH_CUDA=cu128` gets round it.
- WSL is not installed (`wsl.exe` says so).
- The optional vLLM speed-up is Linux only. The Hugging Face backend works without it.

**Ways to run it here**
1. **Windows, with a 2-line change (recommended):**
   - load with `sdpa` attention instead of `flash_attention_2`;
   - build the Utonia encoder with `enable_flash=False` (Point Transformer V3's standard attention).

   Everything else installs from wheels. The authors did not test this configuration. The repository ships no example meshes to compare against, so it was checked on God's Eye meshes (below).
2. **WSL2:** runs their code unchanged, flash-attn included. Installing WSL is a Windows feature change for the user to make, and it adds a Linux download.
3. **Compile flash-attn on Windows:** CUDA 12.5 and Visual Studio 2022/2026 are installed. PyTorch cu128 needs the 12.8 toolkit, so this means another toolkit install and a build that often fails. Not recommended.

**Licence:** the code is Apache 2.0. The weights have no model card, so their terms are unknown. They are fine for testing; ask the authors before shipping assets made with them commercially.

## PartLLM install (23 Nov 2026, user approved)

Installed under `D:\GodsEyeTools\partllm`:

| Folder | What | Size |
|---|---|---|
| `src` | [czvvd/PartLLM](https://github.com/czvvd/PartLLM) at commit `e17509b` (14 Nov 2026), plus [partllm_windows.patch](partllm_windows.patch) | small |
| `checkpoints\partllm` | `Czvvd/PartLLM` from Hugging Face, two shards (4,950,880,482 + 4,871,112,400 bytes; sizes match the hub), 1,476 tensors (479 point encoder, 186 mask decoder) | 9.84 GB |
| `env` | Python 3.11.18 (uv-managed), torch 2.8.0+cu128, transformers 4.57.3 with PartLLM's Qwen3-VL copied in, torch-scatter 2.1.2 / torch-cluster 1.6.3 (pt28cu128), spconv-cu120 2.3.6, pymeshlab 2025.7 | several GB |
| `runs` | test inputs and outputs | |

**Steps** (uv's cache was set to `D:\GodsEyeTools\_download\uv-cache` to keep C: free):

1. `uv python install 3.11`, then `uv venv D:\GodsEyeTools\partllm\env --python 3.11`.
2. `uv pip install torch==2.8.0 torchvision==0.23.0 --index-url https://download.pytorch.org/whl/cu128`.
3. `uv pip install -r requirements.txt`. PyTorch stays on cu128.
4. `uv pip install --only-binary :all: --find-links https://data.pyg.org/whl/torch-2.8.0+cu128.html torch-scatter torch-cluster spconv-cu120 pymeshlab`.
5. `uv pip install --no-deps -e .`.
6. `git apply partllm_windows.patch`, then `python scripts\patch_transformers.py`. The patch is two changes, each used only when flash-attn is missing:
   - the language model loads with `sdpa`;
   - the Utonia encoder uses `enable_flash=False`.
7. `hf download Czvvd/PartLLM --local-dir D:\GodsEyeTools\partllm\checkpoints\partllm`.

**Running:** call `recipe\part_seg\tools\inference\infer_grounding.py` directly, not `infer.sh` (bash). Pass `--config` as an empty YAML file, because Windows has no `/dev/null`. A runner started with `python -I` must set stdout to UTF-8 itself: the graph-cut step prints "λ", which cp1252 cannot encode.

## PartLLM on the ranger (Test B), 23 Nov 2026

**Meshes:** the ranger's original AI mesh (HD v1, 210,716 faces) and its approved retopo (v1, 22,549 faces). PartLLM samples 81,920 points from each.

**Runs:**
- one model load per batch;
- ComfyUI's cache freed first, while it was idle, the same as God's Eye does before GPU jobs;
- the first 8-name run was made while ComfyUI held 10–17 GB.

Evidence:
- renders: [16 names](evidence/partllm_ranger_16_names.png), [automatic names](evidence/partllm_ranger_auto_parts.png), [head only](evidence/partllm_ranger_head_only.png), [8 names](evidence/partllm_ranger_8_names.png);
- every number: [evidence/partllm_ranger_2026-11-23.json](evidence/partllm_ranger_2026-11-23.json).

| Run | Inference | PartLLM's GPU peak (allocated / reserved) | What came out |
|---|---|---|---|
| HD, 8 names (hair, eyes, eyebrows, face, scarf, cape, belt, boots) | 365 s with ComfyUI loaded | not logged | **Hair on the ears**; bun and scalp = face; eyes = a speck under one eye; eyebrows = dots in the right place. Unnamed parts forced into named ones: arms = cape, shirt = belt, trousers = boots |
| HD, 16 names (+ ears, nose, mouth, neck, shirt, arms, hands, pants) | 398 s | 27,433 / 36,494 MiB | Best head: **bun = hair**, both ears, both eye sockets as patches, eyebrows, nose, neck, scarf and cape right. Then a **repetition loop**: "Arm" 49 times with one box, up to the 64-class limit, so pants, hands and boots never came; legs unlabelled. Also "hair" on a hip pouch, "belt" on the back of the hood |
| HD head only (top 12%, 9,169 faces), 8 head names | 93 s | 17,870 / 25,362 MiB | **Worse**: bun = neck, ears = hair, "ears" around the nose. Eyebrows and nose roughly right. Without the body the model loses its bearings |
| HD, automatic names ("all the detailed parts") | 81 s | 16,874 / 27,800 MiB | Clean body parts: gloves, arms, boots (each side), pants, head, the hip pouch. Torso, scarf and cape lumped as "backpack". Head is one part (no hair or eyes) |
| Retopo, 16 names | 387 s | 27,858 / 37,604 MiB | Loops after 6 parts ("Ears" ×59); eyes one patch |
| Retopo head only (1,039 faces) | 61 s | 16,916 / 25,188 MiB | Hair = the whole head; the rest scattered |

**Load and speed:**
- Loading takes 107–157 s and 9.1 GB.
- Every run needs 16.9–27.9 GB, more than the 3090's 24 GB. The card sat full (≥ 23.5 GB) for 949 of 1,247 seconds, so the Windows driver overflowed into system RAM. That is why a run takes 1–7 minutes.
- Without flash-attn, the point encoder and the language model use standard attention, which needs more memory. The patch changes that; the authors' Linux setup may need less.

**Verdict: not good enough for Test B, and not wired in as a provider.**
- **Hair:** came out right once (the bun, with 16 names) and wrong in the other runs.
- **Eyes and eyebrows:** only surface patches. The ranger has no eye or eyebrow geometry to separate, as expected for a segmenter.
- **Long name lists:** they loop on both meshes.
- **Head-only passes:** make it worse.
- **Never tested:** the authors' flash-attn configuration. That needs Linux or WSL, so whether the Windows change costs quality is unknown.
- **Worth keeping:** the automatic mode's body split. Gloves, boots, pants and pouch are clothing parts that the skeleton-based `segment_body` cannot name.

## Hunyuan3D-Part (P3-SAM + X-Part), checked 23 Nov 2026

Read from:
- the [repository](https://github.com/Tencent-Hunyuan/Hunyuan3D-Part): READMEs, LICENSE, requirements, config, code;
- the [Hugging Face files](https://huggingface.co/tencent/Hunyuan3D-Part/tree/main), including the safetensors headers, read without downloading the weights;
- issues [#9](https://github.com/Tencent-Hunyuan/Hunyuan3D-Part/issues/9), [#14](https://github.com/Tencent-Hunyuan/Hunyuan3D-Part/issues/14) and [#18](https://github.com/Tencent-Hunyuan/Hunyuan3D-Part/issues/18).

Nothing was downloaded.

**What it does**
- **P3-SAM** segments any mesh into parts automatically, or from a clicked point, and gives each part a box.
- **X-Part** then **generates every part as its own complete mesh**: a diffusion model, 50 steps, decoded on a 512 grid. This means hidden surfaces are filled in, such as the head under the hair.
- The public release is a "light version"; the full X-Part is only in Tencent's Hunyuan3D Studio, which is cloud.
- **No part names:** God's Eye cannot ask for "hair" or "eyes". Parts come out automatically, and God's Eye would have to decide which one is the hair.

**Licence: Tencent Hunyuan 3D-Part Community Licence**
- It does not apply in the EU, the UK or South Korea. The user is outside those (the same as for MiniMax).
- Commercial use is allowed under 1 million monthly active users.
- Tencent claims no rights in outputs. Outputs must not be used to improve other AI models.
- **Sonata catch:** P3-SAM's code downloads Meta's [Sonata](https://github.com/facebookresearch/sonata) weights (434 MB). Those weights are **CC-BY-NC 4.0, non-commercial**; only Sonata's code is Apache 2.0.
  - P3-SAM then overwrites all 453 Sonata tensors with Tencent's own copy from `p3sam.safetensors` (checked in the file header).
  - Building Sonata from its config instead skips that download.

**Size:** 9.5 GB, not gated, a fine-tune of Hunyuan3D-2.1.

| File | Parameters | Size |
|---|---|---|
| DiT | 3.3 B, bf16 | 6.63 GB |
| Conditioner | 768 M | 1.76 GB |
| Shape VAE | | 0.66 GB |
| P3-SAM | 113 M, fp32 | 0.45 GB |

None of it is already on this PC: ComfyUI's models, the Hugging Face cache and `D:\GodsEyeTools` were searched.

**Memory is the blocker**
- As released, it runs out of memory on a **95 GB H20 and on an H100** (issue #9, Oct–Dec 2025). The cause is P3-SAM's box step: 100,000 sampled points with 64 prompts per batch.
- Reported fixes:
  - 10,000 points: under 48 GB;
  - 4 prompts per batch: P3-SAM alone runs on a 24 GB GPU (issue #18, with a 32 GB RTX 5090 confirmed).
- **Nobody has reported the full X-Part pipeline on 24 GB**, and an A6000 (48 GB) user could not run it.
- The demo also moves the whole pipeline to float32. That doubles the DiT to about 13 GB before any work starts.

**Windows**
- Sonata asserts flash-attn: the same blocker as PartLLM. Their own code has the switch, commented out (`ckpt["config"]['enable_flash'] = False`).
- Hard-coded `/root/...` paths need the issue #18 fix.
- `fpsample` 1.0.2 has no Windows wheel; 0.3.3 does.
- Windows wheels exist for spconv-cu124, PyG (torch 2.4 cu124 and 2.8 cu128), pymeshlab 2023.12.post3 and numba.
- The DiT uses PyTorch's own attention.
- Tested by the authors on Python 3.10 with torch 2.4 cu124.

**Fit for Test B**
- **Hair:** possible. If P3-SAM boxes the bun or hair as a part, X-Part makes it a closed mesh, with a complete head under it.
- **Eyes and eyebrows:** unlikely. They would have to be parts P3-SAM finds; the ranger's eyes are sculpted into the face. No model here invents eyeballs the shape does not have.
- **A new mesh:** X-Part's output is generated, not a split of the approved mesh. It would be a new version that must pass the usual fidelity checks against its source (outline, see-through holes), and it never replaces approved geometry.

**Verdict: possible for hair, unlikely for eyes, and risky on memory.**

**Cheapest real test:** P3-SAM alone.
- It is 0.45 GB (`p3sam/p3sam.safetensors`), Sonata built from config, with the issue #18 batch fix.
- The test shows whether its automatic parts isolate the ranger's hair, eyes or eyebrows at all.
- Only if they do is X-Part worth its 9 GB and the memory work.

## P3-SAM on the ranger, 23 Nov 2026 (user approved the 0.45 GB download)

**Install**, under `D:\GodsEyeTools\hy3dpart`:

| Folder | What |
|---|---|
| `src` | [Tencent-Hunyuan/Hunyuan3D-Part](https://github.com/Tencent-Hunyuan/Hunyuan3D-Part) at commit `e96be06` (5 Dec 2025), plus [p3sam_windows.patch](p3sam_windows.patch) |
| `checkpoints\p3sam` | `p3sam.safetensors` (450,968,044 bytes), with the licence and notice |
| `env` | Python 3.11, torch 2.8.0+cu128, spconv-cu120 2.3.6, torch-scatter, fpsample 0.3.3, numba, **numpy 1.26.4**; mostly from the uv cache PartLLM left |
| `runs` | outputs |

8.3 GB on disk. X-Part's 9 GB was **not** downloaded.

**The patch**
- Sonata is built from Tencent's `sonata.json` and not downloaded from Meta (CC-BY-NC). Every tensor loaded from `p3sam.safetensors`, none missing.
- Standard attention is used when flash-attn is missing.
- The hard-coded `point_num` / `prompt_num` override is removed (issue #18).

**NumPy must be below 2:**
- With NumPy 2.4, spconv's compiled core (cumm, `core_cc.pyd`) crashed at the first sparse convolution with "int divide by zero" in `tensorview.from_numpy`. Windows logged exception 0xc0000094.
- NumPy 1.26.4 fixes it.
- Hunyuan3D-Part's requirements pin `numpy==2.1.2`, which is very likely the cause of upstream issue [#19](https://github.com/Tencent-Hunyuan/Hunyuan3D-Part/issues/19) ("Floating point exception", no answer there).

**Runs** (100,000 points, 400 prompts, 4 per batch; ComfyUI's cache freed first). Load: 1.5 s and 445 MiB.

| Run | Time | GPU peak (allocated / reserved) | Parts | Hair, eyes, eyebrows |
|---|---|---|---|---|
| HD (210,716 faces) | 309 s | 6,590 / 7,424 MiB | 15 | **None.** Head, bun and neck are one part. Boots, boot cuffs, gloves and pouch are clean. Torso, arms, legs and scarf are one part (40%). The cape is in 4 patchy pieces |
| Retopo (22,549 faces) | 22 s | 6,590 / 7,956 MiB | 7 | **The bun is its own part** (0.49% of faces), apart from the head. No eyes or eyebrows. Torso and legs are one part; cape, scarf and arms another; the pouches are their own parts |
| HD with post-processing | 302 s | 6,590 / 7,424 MiB | 15 | Same as HD: 99.94% of faces keep their part |

Evidence: [HD render](evidence/p3sam_ranger_hd.png), [retopo render](evidence/p3sam_ranger_retopo.png), [numbers](evidence/p3sam_ranger_2026-11-23.json).

**Verdict: P3-SAM fits this PC easily (6.6 GB), but does not deliver Test B.**
- **Hair:** the bun came out as a part on one of the two meshes.
- **Eyes and eyebrows:** in no run, as expected: the ranger has no eye or eyebrow geometry.
- **X-Part:** builds parts from P3-SAM's boxes, so it would not add eyes either. Its 9 GB download is not worth it for Test B.

**Where this leaves #52**
- PartLLM and P3-SAM both show the limit: neither local segmenter can find eyes or eyebrows that are only sculpted bumps on the face.
- **Hair:** reachable sometimes, from either model.
- **Eyes and eyebrows as independent geometry:** need a source mesh that has them, or a generator that adds them.

## The PartLLM install

**Install kept** under `D:\GodsEyeTools\partllm` (18.3 GB, plus uv's cache of 8.3 GB in `D:\GodsEyeTools\_download\uv-cache`, which `uv cache clean` can empty). Delete the folder to free the space. Nothing in God's Eye uses it yet.

**Next step, only after the user's yes:** read the exact sizes, VRAM needs and Windows support of the chosen model, then download it once into the model store (no duplicates) and wire it as an optional segmentation provider, measured like every other stage.

Other sources: [StdGEN++ (arXiv 2601.07660)](https://arxiv.org/html/2601.07660v1), [Tripo segmentation v2 (cloud, semantic)](https://www.scenario.com/blog/tripo-segmentation-3d-mesh-editable-parts-scenario).
