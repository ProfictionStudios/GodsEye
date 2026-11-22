# AI Model & Agent Manager

Two separate managers:
- **AI Agent Manager**: who writes code, reasons and chats. Choices are local Demon (Ollama), the signed-in CLI agents, OpenAI API and custom endpoints.
- **3D Generation Models**: which model builds the geometry.

Project memory, chats, pictures, meshes and the queue live in God's Eye's own database and folders, so switching either one never touches them.

## Progress (batch by batch, so a run cut off by a usage limit resumes from here)

| # | Batch | State |
|---|---|---|
| 1 | Milestone 1: audit of agents, 3D models, hardware and disk (this file) | done 19 Nov 2026 |
| 2 | Backend: secure key store (DPAPI), provider adapters, settings, API routes | done: `app/aimanager/{secretstore,providers,taskrouting,router}.py`; Gemini CLI + OpenCode adapters and model flags in `agents.py`; chat and Code page run through `aimanager.providers.run` (main.py); DPAPI round trip verified, no plaintext in the file |
| 3 | Backend: 3D model registry, verified download / verify / remove, defaults | done: `app/aimanager/models3d.py` (11 models, official sizes, resumable SHA-256-checked downloads into Davency's shared folder, refusals checked), `gpu.py` (VRAM state, safe unload); Hunyuan3D graphs validated against the running Davency's node list |
| 4 | Settings UI: the 10 sections, Agent Manager, 3D Generation Models | done: `frontend/src/components/settings/*`, `aimApi.ts`, `Admin.tsx` regrouped (every existing card kept); checked in the app on the live backend |
| 5 | Chat / Code use the active agent; local-only mode; task routing table | done: `taskrouting.py`; chat routes by active agent / automatic routing / per-task choice, says which provider answered, fallback only when switched on |
| 6 | Benchmark: same picture through several 3D models, measured checks, saved results | done: `benchmark.py` (job kind `bench3d`, results in `E:\GodsEye\benchmarks\<id>\result.json`), `Benchmark3D.tsx`. Its routes load at the next backend restart |
| 7 | Hunyuan3D 2.0 multi-view wired into the pipeline (only after download approval + benchmark) | in progress. Steps: <br>1. Downloaded 20 Nov with the user's OK (SHA-256 verified). <br>2. Benchmarked: desk fan 73% vs Pixal3D 53%, Funko 91% vs 32% (`E:\GodsEye\benchmarks\668f2d4aaf104390`, `e14c54205ab84074`). <br>3. Code written: `process.py project_views()` (colours from the four views), `jobs.py` multi-view branch, `models3d` marks it integrated. <br>4. Projection verified on the raw desk fan mesh: colours right on every side.
<br>5. All Sides end-to-end build `b951d66e` (`desk_fan_hunyuan_views`): final check passed and six-view match 57% (Pixal3D multi-view: 45%). But the model is VISUALLY BROKEN. At the Ultra 30k-face budget QuadriFlow "succeeded" yet shredded the thin blades and grille and added spikes, and the size checks did not catch it. So the multi-view default went back to Pixal3D.
<br>6. Added `outline_kept()` / `OUTLINE_MIN` in `process.py`: a QuadriFlow result is rejected unless it keeps at least 85% of the outline from front, side and top, with no surface outside the bounds. Also added `surface_lost()` / `SURFACE_LOST_MAX` (3%). With both, the desk fan's QuadriFlow tries were rejected (17–18% of the surface lost); the triangle fallback keeps the blades inside the grille, and the six-view match rose to 63%. Control `test_simple_chest` still passes as all quads (outline 99.7%, nothing lost).
<br>7. Funko end-to-end `edee4565` was BROKEN: a hollow lace, six-view 59%. Measured cause: six-view carving opened Hunyuan's surface-net mesh (76 → 5,242 open edges, 7 → 113 pieces), and the rebuild voxelised the open shell. The same raw mesh, uncarved, rebuilt as clean all-quad with QuadriFlow, nothing lost and correct colours. Fix (21 Nov): `jobs.py` skips carving for Hunyuan builds, and `retopo_into` rebuilds Hunyuan models from the uncarved original.
<br>8. The long "spike" lines in wireframe previews were a preview artefact, not geometry: a bridging-edge test on GLB / OBJ / FBX found 0 bridging edges in every model. The Wireframe modifier's even thickness exploded on sliver triangles, so `use_even_offset` is now off.
<br>9. Fresh All Sides build `cbb1f5f2` (`funko_hunyuan_nocarve`): six-view **91%** (front 96, back 96, left 89, right 86, top 93, bottom 84), all-quad 26,948 faces, nothing lost in the rebuild. The repair rebuild `62af603e` brought `funko_hunyuan_views` from the 59% lace to 91% as well.
<br>10. **Decision (21 Nov): Hunyuan3D 2.0 multi-view is the multi-view default.** Funko 91% vs Pixal3D multi-view 41%; desk fan 63% vs 45–46%. (An earlier note said skin bakes 15% darker: that measurement was biased; see "Colour fidelity" below.) | **done** |
| 8 | Tests and report | done: `tests/test_aimanager.py` 13 tests; whole suite 122 passed |

## Long memory (200k tokens) and project graphs (20 Nov 2026)

**Memory length**
- **Limits:** it now goes up to 262,144 tokens, the installed models' own maximum, read from the models. The settings endpoint clamps to 2,048–262,144.
- **Where it lives:** Settings > Context and Memory shows, for each length, how much of the chat model sits on the GPU and how much in system RAM. Free VRAM and RAM are measured, and each model's exact cache per token is read from the model (64 KB per token for the 27B models, 20 KB for the 35B MoE, 32 KB for the 9B).
- **"Use RAM when the GPU is full" (`ram_context`):**
  - Off (default): the length is still cut to what fits on the GPU, and the reply says how to keep it.
  - On: the full length is kept and Demon AI holds the overflow in RAM. 6 GB of RAM always stays free for the system; if even that does not fit, the length is limited and the reason is shown.

Measured on this PC (21 Nov 2026, short prompt, 120-token reply, Davency's VRAM freed first, which a real chat also does):

| Model | Memory length | Placement | On GPU / in RAM (Ollama's report) | Reply speed |
|---|---|---|---|---|
| `qwen3.8:27b` (dense) | 32,768 | Ollama | 16.2 GB / 0 | 58.6 tokens/s (20 Nov) |
| `qwen3.8:27b` (dense) | 200,000 | Ollama | 12.3 GB / 11.0 GB | **9.8 tokens/s** |
| `qwen3.8:27b` (dense) | 200,000 | VRAM-first, 44 of 65 layers | 12.5 GB / 10.0 GB | 9.3 tokens/s |
| `qwen3.6:35b` (MoE) | 200,000 | Ollama | 17.1 GB / 4.6 GB | **72.9 tokens/s** |
| `qwen3.6:35b` (MoE) | 200,000 | VRAM-first, 33 layers | 16.9 GB / 5.9 GB | 46.7 tokens/s |

Conclusions:
- **Placement stays with Ollama.** Forcing more layers onto the GPU ("VRAM first") was no faster on the dense model and much slower on the MoE, so it was not wired in, and the code was removed.
- **Use the MoE for long memory.** `qwen3.6:35b` (MoE) keeps 72.9 tokens/s at 200,000 tokens, more than the dense 27B at 32k. The 27B drops to about 9.8 tokens/s once part of it sits in RAM.
- **The 0.8 tokens/s from 20 Nov was not reproduced.** It was measured while other GPU/CPU work was running.

**Project graphs (Graphify)**
- **What:** for projects opened in the Code tab, God's Eye builds a code graph with Graphify 0.9.85 (`graphify update`, no AI model). The graph holds files, classes, functions, calls and imports.
- **Where:** in `E:\GodsEye\cache\graphify\<id>`, from a mirror of the project's code files. Graphify writes into the folder it scans, so God's Eye scans the mirror; the project folders are never written to, and a test checks this.
- **How Demon uses it:** each Code request starts with the graph's most related nodes for that request (about 1,200 tokens, with file:line). The `project_graph` tool asks the graph more questions.
- **Why:** a large project fits in a normal memory length this way.
- **Speed:** measured builds took 2.1 s for `E:\trial\ai local` (3 code files) and 8.2 s for God's Eye's frontend (41 files, 384 nodes).
- **Settings:** Settings > Context and Memory > Project graphs has the switch and a Build / Update / Remove per project.

## Colour fidelity (21 Nov 2026)

Everything here was measured against the reference pictures: median colour over the same pixels, with the same skin / silver / dark rules on both.

1. **The "15% darker" note was a biased measurement.** It counted only bright skin pixels in the reference. Measured fairly (flat, unlit front render against the front view), the baked texture is within 1.5% of the views: skin 202,167,137 against 205,169,140.
2. **Real bug: the base colour bake blackened metal.** Cycles' DIFFUSE/COLOR pass returns base colour × (1 − metallic) × 0.963, i.e. 96% at metallic 0, 48% at 0.5 and black at 1 (controlled bake of a known colour).
   - The generator paints metal correctly bright: the Funko's metallic texels have a median sRGB brightness of 0.93.
   - The old bake turned the silver jacket into 89 (raw generator: 241).
   - The 19 Nov "dark metal" correction (`metal_plausibility`) was compensating for this bake.
   - **Fix:** `process.py bake_base_colour()` bakes the base colour through an Emission shader (EMIT), which is exact. Result: the jacket is 242, the same as the generator. The dark-metal correction no longer triggers on it (0.7% of the surface, under its 2% threshold).
3. **Previews were lit too dark.** Workbench studio lighting showed skin at 65% (the best studio light: 85%). Previews are also what Demon scores for colour.
   - A plain white world made metal flat white, because a metal shows what it reflects.
   - **Fix:** colour previews (`preview.png`, `preview_front.png`) now render in EEVEE under Blender's bundled `city.exr`, scaled to average brightness 1, with dielectric reflections at 0.1 for the render only. Skin is now 94–103%, silver 148 against 145 on the single-picture Funko, and the pipeline's own front preview shows skin at 207,172,142 against 205,170,140.
   - Black parts read a little grey on view-projected models: 54 against 24.
   - Wireframe sheets are unchanged. If EEVEE fails, the render falls back to Workbench.
   - The exported GLB/FBX are unchanged: no specular extension, same as before.
4. **Regression test:** `tests/test_colour_fidelity.py` (Blender `selftest_colour` mode) checks that the bake is exact at metallic 1 and 0, and that the preview restores the engine, world and material inputs.
5. **Library rebuilt (21 Nov 2026, with the user's OK).** Every model that has its generator mesh (31) was rebuilt with the settings it was last built with, and the two part-built projects were re-assembled.
   - All passed their final checks.
   - Log, backups and per-model before/after: `E:\GodsEye\cache\colour_rebuild\PROGRESS.md` and `progress.json`.
6. **Black "metal" fix.** When near-black "metal" is turned into black plastic (`metal_plausibility`), its colour is now darkened by (1 − metallic), as it must be for a dielectric. Without that, the exact bake showed the generator's dark teal on black hair and trousers. Covered by `selftest_colour`.

## How it works

### Settings sections

1. **General:** chat model, internet, what is in use now (active agent, 3D models, texture route, connections), theme.
2. **AI Agent Manager:**
   - Active agent and default agent.
   - Local-only mode.
   - Every provider:
     - its state: connection, sign-in or key, version;
     - its settings: model, endpoint, max output tokens, temperature, context, tool permissions, timeout, retries;
     - Test connection, Refresh models, Save configuration, Set as default, Use now, Disconnect, Install (for the CLIs);
     - usage as sent from God's Eye.
   - Custom OpenAI-compatible providers.
3. **3D Generation Models:**
   - What builds geometry, textures, repair, retopology and PBR.
   - Every known model: version, architecture, inputs, outputs, multi-view, texture, PBR, segmentation, VRAM, Windows/CUDA, licence, measured quality, files.
   - Actions: Download (confirm dialog with size, free space, licence and sources), Verify installation (SHA-256), Remove, Set as default.
   - The benchmark.
4. **Image Generation Models:** the Davency picture and video model choices and files (moved from "Models").
5. **Local Model Storage:** God's Eye storage and the Demon (Ollama) models.
6. **GPU and VRAM:**
   - Live GPU, VRAM, RAM, CPU and temperature.
   - What is loaded where, and processes on the GPU.
   - Unload Demon or free Davency. Both are refused while a generation runs.
   - The memory rules, the FAST / HIGH QUALITY / ULTRA PRECISION profile, Max Power, hardware.
7. **Blender Integration:** 3D Engine status and what it does.
8. **API Connections:** Demon, Davency and 3D Engine services with "Check and fix"; every provider's key or sign-in state.
9. **Context and Memory:** memory and learning.
10. **Automatic AI Routing:**
    - On/off and automatic fallback.
    - A per-task provider choice with the plain rules.
    - A "Which provider?" preview.
    - The always-local tasks.

### Switching agents

- **Never touches stored data.** Chats, project memory, reference pictures, generated images and meshes, approvals, Blender files, versions, the queue and settings are all in God's Eye's database and folders. The agent only receives the request text, plus the last six messages when "agent context" is on.
- **Pictures stay local.** A chat message with pictures always goes to local Demon, which can see them.
- **Every reply names its source.** It says which provider and model answered, and why: the active agent, automatic routing or a per-task choice. Cloud replies are marked as cloud.
- **Sign-ins and keys:**
  - CLI agents use their own sign-in. God's Eye only checks that a sign-in file exists, never reads it.
  - API keys are encrypted with Windows DPAPI in `E:\GodsEye\secrets`. Only this Windows account can decrypt them, and they are never sent back to the browser or logged.

### Not done / limits

- **Gemini CLI and OpenCode are not installed.** Their adapters are untested here until you install them (the Install button runs `npm install -g …` after you confirm).
- **OpenCode is limited** to read-only runs in God's Eye's empty scratch folder until its permission handling is verified.
- **No vendor usage readings.** Vendors' billing and quota pages cannot be read through their CLIs; "usage" counts what God's Eye sent.
- **Hunyuan3D is not wired in yet.** The graphs are written and validated against Davency's nodes, but they have not run, because the weights are not downloaded. A model becomes a pipeline default only after it is wired into the 3D job and beats the current default on the benchmark.
- **Models that need their own environment** (TripoSG, Stable Fast 3D, Hi3DGen, Hunyuan3D 2.1 PBR paint) are listed with the reason and are not installed. Mixing their CUDA builds into Davency could break it.

## Milestone 1: audit (19 Nov 2026, measured on this PC)

**Hardware:** RTX 3090 (24 GB), Ryzen 9 5950X, 64 GB RAM.

**Software:**
- Davency: ComfyUI 0.45.6, Python 3.13.12, PyTorch 2.12.1+cu130.
- Ollama, at C:\Users\akash\AppData\Local\Programs\Ollama.
- Blender 5.3.

**Disk:** both drives are nearly full.
- C: has 67 GB free (93% used). Davency's models live here, in ComfyUI-Shared\models.
- E: has 26 GB free (95% used). God's Eye's data lives here.

Every download is checked against the free space first.

### AI agents found

| Agent | State | How God's Eye uses it |
|---|---|---|
| Demon (Ollama, local) | connected | default for chat, Code tab, vision, prompts (per-task model routing in `routing.py`) |
| Claude Code CLI 2.1.270 | installed, signed in, enabled | its own CLI (`claude -p`), read-only plan mode unless editing is allowed |
| Codex CLI 0.167.0-alpha | installed, enabled | `codex exec`, read-only sandbox unless editing is allowed |
| Kimi Code 2.5.2 | installed, enabled | `kimi -p`, read-only |
| Gemini CLI | **not installed** | can be installed from the manager (`npm i -g @google/gemini-cli`), then signs in with its own login |
| OpenCode | **not installed** | can be installed (`npm i -g opencode-ai`); runs against local Ollama or a provider |
| OpenAI API | no key stored | key kept encrypted with Windows DPAPI, never in project files, browser storage or logs |
| Custom OpenAI-compatible server (LM Studio, vLLM, llama.cpp, OpenRouter) | none configured | endpoint + optional key |

Before this change, agents were used only when you picked them per message, with the selector or @claude / @codex / @kimi. No setting made one the default.

### 3D generation models installed (Davency, ComfyUI built-in nodes, no custom nodes)

| Model | Files (GB) | Inputs | Output | Multi-view | Notes from real runs here |
|---|---|---|---|---|---|
| TRELLIS.2 int8 (Microsoft, MIT) + Pixal3D int8 (Tencent ARC) | 4.89 + 5.20, shared VAEs 1.9, DINOv3 1.13, MoGe 0.62, BiRefNet 0.41 | 1 picture | textured GLB (PBR bake in-graph) | no | Funko from the original picture: 87% six-view match (PASSED). Desk fan parts assembled: 68% |
| Pixal3D multi-view int8 | 5.20 (+ shared) | front, left, back, right | textured GLB | yes (4 posed views) | Funko: 41% (wrong shape), desk fan multi-view worse than single picture. **Weak.** |

### What Davency 0.45.6 can run natively but has no weights for

These run on the built-in nodes, so no new Python environment is needed and ComfyUI, Ollama and Blender stay untouched.

| Model | Official files | Size | Licence | Inputs | Notes |
|---|---|---|---|---|---|
| Hunyuan3D 2.0 multi-view | Comfy-Org/hunyuan3D_2.0_repackaged `hunyuan3d-dit-v2-mv_fp16.safetensors` | 4.59 GB | Tencent Hunyuan Community (excludes EU, UK, South Korea; you are outside them) | front / left / back / right, any subset | real multi-camera conditioning node `Hunyuan3Dv2ConditioningMultiView`; shape only (God's Eye bakes textures in 3D Engine) |
| Hunyuan3D 2.0 multi-view turbo | same repo, `-mv-turbo_` | 4.59 GB | same | same | fewer steps, faster |
| Hunyuan3D 2.0 | same repo, `hunyuan3d-dit-v2_fp16` | 4.59 GB | same | 1 picture | shape only |
| Hunyuan3D 2.1 | Comfy-Org/hunyuan3D_2.1_repackaged `hunyuan_3d_v2.1.safetensors` | 6.86 GB | same | 1 picture | shape only in ComfyUI (Tencent's PBR paint model needs its own environment) |
| TripoSplat (VAST-AI) | VAST-AI/TripoSplat (5 files) | 4.15 GB (0.41 is the BiRefNet you already have) | MIT | 1 picture | Gaussian splat, converted to mesh by `SplatToMesh` |
| Idol | Comfy-Org/Idol | 3.11 GB | Apache-2.0 | 1 picture | Gaussian splat |

Also built in: Stable Video 3D conditioning (orbit pictures), texture nodes (`BakeTextureFromViews`, `UltraTexConditioning`, `PaintMesh`), Depth Anything 3 and MoGe, SAM 3D Body. Cloud partner nodes (Tripo, Meshy, Rodin, Tencent, fal) exist but stay off: they send your pictures to those companies.

### Candidates that need their own Python environment (not installed)

| Model | Official repo | Weights | Licence | Windows | Verdict |
|---|---|---|---|---|---|
| TripoSG | VAST-AI/TripoSG | 7.40 GB | MIT | needs its own env, CUDA builds of its mesh extraction | geometry only; vendor says 8 GB VRAM minimum. Worth it only if Hunyuan3D / TRELLIS.2 lose the benchmark |
| Stable Fast 3D | stabilityai/stable-fast-3d | 3.75 GB | Stability Community (gated: accept on Hugging Face) | needs a compiled texture extension | fast but low detail; not a quality upgrade |
| Hi3DGen | Stable-X/trellis-normal-v0-1 | 2.47 GB | MIT | needs TRELLIS v1 env (spconv, kaolin, nvdiffrast), hard on Windows | normal-guided detail on TRELLIS v1; TRELLIS.2 already newer |
| Hunyuan3D 2.1 PBR paint | tencent/Hunyuan3D-2.1 | 13.88 GB (incl. shape) | Tencent Hunyuan Community | needs compiled rasteriser; vendor: 21 GB VRAM for texture | the only dedicated open PBR texture painter; heavy |

Newer Hunyuan3D versions (2.5, 3.0, 3.1) are hosted services only; no open weights were found. Sources:
- [State of AI 3D Generation 2026](https://www.3daistudio.com/state-of-ai-3d-generation-2026)
- [Hunyuan3D 2.1 vs TRELLIS.2](https://triposr.org/blog/hunyuan3d-vs-trellis)
- [HY3D-Bench](https://github.com/Tencent-Hunyuan/HY3D-Bench)

Weight sizes and licences come from Hugging Face's own file listings.

### Recommendation

- **Keep:** TRELLIS.2 + Pixal3D for single-picture geometry. It is the best measured model here.
- **Install one thing:** Hunyuan3D 2.0 multi-view. It is 4.59 GB, built into Davency, and its multi-view conditioning is real. Then benchmark it against Pixal3D multi-view on the same views. It replaces Pixal3D multi-view only if it measures better.
- **Don't download now:** the other models. Neither drive has room for many, and none is likely to beat TRELLIS.2 on single pictures. The benchmark decides.
- **Textures, retopology, PBR:** these stay in Blender: baking, QuadriFlow / decimation, PBR maps. Retopology needs geometry tools, not an image model.
