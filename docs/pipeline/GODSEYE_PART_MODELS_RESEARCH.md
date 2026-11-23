# Part models for hair, eyes and eyebrows (research, 23 Nov 2026)

Test B asks for hair as its own component, and eyes and eyebrows as independent geometry, "where requested". God's Eye has no model for this (pending issue #52). The candidates below come from their repository pages and Hugging Face cards, read on 23 Nov 2026. **Nothing has been downloaded or installed.**

**What each kind of model can do:**
- A **segmentation** model labels an existing surface. Painted-on eyes become a patch of the face, not eyeballs.
- Independent eye and eyebrow **geometry** needs one of:
  - a part **generator** (it completes or creates the part's surface);
  - a character generator that builds layers (body, clothes, hair) from the start.

| Model | What it does | Ask by name ("hair", "eyes") | Licence | Size / GPU | This PC (Windows, RTX 3090 24 GB) |
|---|---|---|---|---|---|
| [PartLLM](https://github.com/czvvd/PartLLM) (SIGGRAPH Asia 2026) | Segments an existing mesh (GLB): whole shape, **by part names**, or by clicks | **Yes** (`--part_names`) | Code Apache 2.0; weights' licence not stated | Not stated (built on Qwen3-VL) | Not stated; conda Python 3.11 + `install.sh` (Linux-style script) |
| [Hunyuan3D-Part](https://github.com/Tencent-Hunyuan/Hunyuan3D-Part): P3-SAM + X-Part | P3-SAM segments any mesh; X-Part **generates complete part meshes** (hidden surfaces too); "light version" released | Not stated | Not stated in the pages (LICENSE file not read) | Not stated | Not stated |
| [StdGEN](https://github.com/hyz317/StdGEN) (CVPR 2025) | Generates a character from one picture already **split into body, clothes and hair** | No (fixed layers) | Apache 2.0 (code and weights) | Not stated; has a `--low_vram` option | Not stated; Python 3.9, torch 2.1.0 cu118, xformers, torch-scatter |
| [SegviGen](https://github.com/Nelipot-Lee/SegviGen) (SIGGRAPH 2026) | Segments a mesh (clicks, full, or guided by a 2D segmentation) | Not stated | MIT | ≥ 24 GB GPU | **Linux only**; builds TRELLIS.2 with flash-attn and nvdiffrast |
| [SAM3D-Part](https://github.com/Jiahao620/sam3d-part) (SIGGRAPH Asia 2026) | Click a part and get it as its own generated mesh | No (clicks) | SAM License (Meta), plus MIT and Tencent parts | About 14 GB of checkpoints; reference GPU **80 GB** | Unlikely: Linux build, many compiled CUDA extensions, 80 GB reference |
| [PartSAM](https://github.com/czvvd/PartSAM) (ICLR 2026) | Promptable mesh segmentation | Not stated | Not stated | Not stated | Linux packages; release status unclear |

## Recommendation

1. **PartLLM first**, for "hair" and "eyes" by name on God's Eye's own meshes. It fits the pipeline: it segments an existing approved mesh, and the names come from the request. Before downloading, its checkpoint size, VRAM and whether it runs on Windows must be checked.
2. **Hunyuan3D-Part (X-Part)** for real geometry. Generated parts are complete, for example a closed head under the hair. Its licence and size must be read first.
3. **StdGEN** as a character generator with separate hair from the start (Apache 2.0). It would be another HD-mesh provider for characters, not a segmenter, and it does not mention eyes.

Not suitable here: SAM3D-Part (80 GB reference GPU) and SegviGen (Linux only).

**Next step, only after the user's yes:** read the exact sizes, VRAM needs and Windows support of the chosen model, then download it once into the model store (no duplicates) and wire it as an optional segmentation provider, measured like every other stage.

Other sources: [StdGEN++ (arXiv 2601.07660)](https://arxiv.org/html/2601.07660v1), [Tripo segmentation v2 (cloud, semantic)](https://www.scenario.com/blog/tripo-segmentation-3d-mesh-editable-parts-scenario).
