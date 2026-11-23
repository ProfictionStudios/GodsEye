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

   Everything else installs from wheels. The authors did not test this configuration, so the first run must be checked against their example output and on God's Eye meshes before it is trusted.
2. **WSL2:** runs their code unchanged, flash-attn included. Installing WSL is a Windows feature change for the user to make, and it adds a Linux download.
3. **Compile flash-attn on Windows:** CUDA 12.5 and Visual Studio 2022/2026 are installed. PyTorch cu128 needs the 12.8 toolkit, so this means another toolkit install and a build that often fails. Not recommended.

**Licence:** the code is Apache 2.0. The weights have no model card, so their terms are unknown. They are fine for testing; ask the authors before shipping assets made with them commercially.

**Next step, only after the user's yes:** read the exact sizes, VRAM needs and Windows support of the chosen model, then download it once into the model store (no duplicates) and wire it as an optional segmentation provider, measured like every other stage.

Other sources: [StdGEN++ (arXiv 2601.07660)](https://arxiv.org/html/2601.07660v1), [Tripo segmentation v2 (cloud, semantic)](https://www.scenario.com/blog/tripo-segmentation-3d-mesh-editable-parts-scenario).
