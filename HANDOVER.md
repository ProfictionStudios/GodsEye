# God's Eye: handover

Written automatically 2026-12-24 03:58 (a Claude Code Stop hook runs `scripts/update_handover.py` after every turn). **Read this first when you continue in a new session or another account**, then check the real state: files, database, running jobs. Everything below was read live; nothing is guessed.

## 1. Latest requests and result

- (no transcript given: run from a hook to include the conversation)

**Claude's latest message** (2026-12-23 22:28 UTC):

> NOCA now works end to end. I installed Ubuntu in the VM myself, connected it, and its first real task finished with a correct answer.
> 
> **First task:** "Take a screenshot of the current desktop and describe what is visible", read-only. NOCA planned it with your local qwen3.8, took the screenshot, analysed it, checked itself, and finished. Its description matched the VM's screen exactly, down to the open Chromium window and the cursor position. The answer shows under "Result" on God's Eye's **Computer agent** page, which now reads **Status: Ready**.
> 
> **How I did the VM install without you:**
> - **Password:** you chose the VM password once in a hidden prompt. It lives only in NOCA's encrypted store, and my scripts pipe it straight to where it's needed; I never saw it.
> - **Unattended install:** I built an Ubuntu ISO that installs itself, with SSH, automatic login to the desktop, and no screen lock. It took about 50 minutes because of security updates on the slow D: drive.
> - **Seeing the VM:** the VM window runs with admin rights, which puts it out of my reach, so you approved a small helper that only acts on this VM. It gives me the VM's screen, keys and mouse clicks.
> 
> **Problems fixed along the way:**
> - **Wrong address:** NOCA's agent runs in its own network space, where "127.0.0.1" means itself, so every screenshot failed until I moved the VM bridge to Docker's address, 172.17.0.1.
> - **gemma4 couldn't plan:** it failed NOCA's planning format three times. qwen3.8 with NOCA's compatibility settings works, and answers a click in 0.5 s without thinking.
> - **VM prerequisites:** NOCA also needed passwordless sudo and `curl` inside the VM, which I set over SSH.
> 
> All 318 backend tests pass, and everything is pushed to GitHub (308d1bd). The setup scripts and every lesson are in `tools/noca/`.
> 
> **Not tested yet: a task that changes something in the VM.** Those pause for your **Approve / Deny** on the page. Approvals are yours, so I haven't clicked one myself. A good first try: "Open the Files app and tell me which folders are in the home folder."
> 
> Do you want to try one now, or leave it for later?
> 
> Try a task that needs your Approve?

## 2. State right now

- **Backend** http://127.0.0.1:8700 is up. Jobs: 0 running, 0 queued.
- **Git** branch `main`. Uncommitted: 
```
 m vendor/mesh2motion-app
```
- **Last commits**
```
308d1bd Computer agent works end to end: unattended VM install, qwen3.8, first task done
91cfd7f Computer agent: NVIDIA NOCA on its own Ubuntu VM, through WSL, local gemma4
7eb5262 Textures: Hunyuan3D 2.1 Paint, a local AI painter on the approved UVs (Batch 4 part 1)
62cef17 Textures: pad every baked map past its UV islands (Batch 5 part 1)
ff62cb3 Automatic chat model: gemma4 (about 2x faster, nearly the same quality)
ea9e739 Dependencies list: the Ollama models in use since 15 Dec
262a38f Legacy slider checkbox switches the sizes instantly and says what each state gives
8553248 Thinking slider starts at 4K/8K; "Legacy slider" checkbox for the old even steps
```
- **Newest pipeline projects** (name, where it stands, id):
  - rock: Textures: Waiting for approval (`52322978a36f4452`)
  - chest geometry-only (Batch 3 test): Optimise mesh: Waiting for approval (`f7c0ce2b82964656`)
  - 1795886584619: HD mesh: Waiting for approval (`bddfa51d052f415d`)
  - treasure chest: HD mesh: Waiting for approval (`e360ea96385c44bd`)
  - Ranger (Test B): Segment: Waiting for approval (`ee18d3aa476244ce`)
  - Bedside table (Test A): Retopologize: Waiting for approval (`903adb7dafd4402b`)

## 3. Plan and progress

**3D generation redesign** ([progress](docs/pipeline/GODSEYE_REDESIGN_PROGRESS.md), [audit](docs/pipeline/GODSEYE_REDESIGN_AUDIT.md)):

| Batch | Scope | State |
|---|---|---|
| 1 | Audit and texture-artefact diagnosis | **Done** 23 Nov 2026. Two measured causes: black / glossy empty texture space bleeding through mipmaps, and 508 UV islands with seam colour jumps. Normal map, import settings and LOD UVs ruled out |
| 2 | New Model workspace (reference + configuration, agent and generation model, untextured by default) | **Done** 23 Nov 2026, tested live. The main 3D screen has New model, search, and Recent / Projects / Library / References. The New Model workspace has the Reference panel (image, multi-view, text; drop, click or paste) and the Configuration panel (agent, generation model, mode, variants, drawn-view resolution, polygon target for Smart Mesh, textures off by default, Advanced folded). The agent is chosen per workspace (`pipeline/agent.py`), separate from the generation model. Live: the chest picture was pasted, Generate pressed; the reference passed 5 checks and was approved; local Qwen (qwen3.8:27b) wrote the spec; TRELLIS.2 made the HD mesh in 8 min 39 s (12 checks, every gate passed); it opened in Solid. See [test results](GODSEYE_TEST_RESULTS.md) |
| 3 | Geometry and topology (manual / automatic operations, Blender optimisation, polygon presets) | **Done** 15 Dec 2026, tested live (architecture §3.17).<br>• **New Optimise stage** (`optimise_mesh.py`): merge by distance, degenerate faces, loose pieces, normals, limited dissolve, planar, decimation to a target, voxel remesh only when asked. Every result is a new version, measured both ways against its input.<br>• **Polygon presets** Original / 500K / 100K / 30K / 5K, editable.<br>• **Geometry tab**: Manual (default) or Automatic preset (approves only passing steps, stops at the first failure).<br>• **Viewer looks**: Normals, Faces, X-ray.<br>• **Workspace tabs** in the project view.<br>• **TRELLIS.2 "Geometry only"**: Davency 4 min 31 s instead of 7 min 43 s on the chest.<br>Live test project `f7c0ce2b82964656`: automatic inspect → repair (2 open + 1 non-manifold edge → 0) → optimise 699,304 → 100,000 triangles (p95 0.092 mm); manual Low poly 100,000 → 5,000 in 4.2 s (p95 1.07 mm) |
| 4 | Textures workspace | **Part 1 done** 23 Dec 2026: a local AI texture painter. **Hunyuan3D 2.1 Paint** (Tencent; downloaded with the user's yes: paint model 6.4 GB, DINOv2-giant 4.3 GB, Real-ESRGAN 64 MB) is a third option in Generate textures (`HunyuanPaint` in `pipeline/providers.py`, `pipeline/hy3dpaint.py`, runner `hy3dpaint_run.py`). It paints albedo, metallic and roughness from the approved reference picture (cut out with BiRefNet first) **onto the approved UVs**: Tencent's remesh and xatlas re-unwrap are skipped, the normal map and occlusion are still baked from the HD surface, every map is padded and checked. Own environment under `D:\GodsEyeTools\hy3dpaint` (Python 3.11, PyTorch 2.8 cu128; rasteriser built with VS 2022 + CUDA 12.5 after two Windows source fixes); installable from Settings > Dependencies. Memory: Tencent's loaders built the UNet in float32 and DINOv2 in float32 and crashed the PC at its Windows commit limit; the runner builds them in float16 (same weights). Rock chest, texture **v3 `b8cc78540d8542fd`** (waits for the user): 57.5 s, peak 13.0 GB VRAM and 29 GB RAM, painted at 2048 px and scaled to 4096; clearly more wood detail than the bake (v2), but brass still paler than the reference and full-resolution seams p95 0.18 (bake: 0.017). Evidence: `evidence/rock_paint_v2_vs_v3.png`. Left: prompt input, per-map previews, history UI |
| 5 | Texture fixing (padding, seams, maps, shadow removal) | **Part 1 done** 22 Dec 2026: push-pull padding of every baked map (base colour, normal re-normalised, ORM and the separate occlusion / roughness / metallic files), after every bake (`process.py` `pad_image`, report `fix`). Rock chest re-baked as texture v2 (waits for the user's approval): island texels more than 5% off at the 64 px mip, base colour 15.2% → 3.6%, smoothness 10.7% → 0%, occlusion 21.3% → 10.7%; at 32 px base colour 23.7% → 2.3% ([picture](evidence/rock_padding_before_after.png)). Seams: measured at the real 4096 px they were already continuous (p95 0.017); the 0.135 came from the 512 px check mixing in empty texels. A seam blend was built and measured, made it slightly worse (0.022), and is off by default (`seam_blend`). Still to do: per-map corrections, before / after in the UI, shadow and lighting removal |
| 6 | Sliced and non-sliced generation | Not started |
| 7 | Export (LODs, texture downscaling, parts) | Not started |
| 8 | Multi-selection in every grid | Not started |
| 9 | Agent per workspace | Not started |
| 10 | Regression in the real app | Not started |

**Next step** (from [the session handoff](docs/pipeline/GODSEYE_SESSION_HANDOFF.md)):

### The 3D generation redesign (user brief, 23 Nov 2026)

**Status**
- Batch 1 (audit): done. [GODSEYE_REDESIGN_AUDIT.md](GODSEYE_REDESIGN_AUDIT.md).
- Batch 2 (New Model workspace): done and tested live. Architecture §3.16.
- Batch 3 (Geometry workspace): done and tested live. Architecture §3.17.
- Progress table: [GODSEYE_REDESIGN_PROGRESS.md](GODSEYE_REDESIGN_PROGRESS.md).

**Where the code is**
- Batch 2: `pipeline/agent.py`, `pipeline/newmodel.py`; `NewModel.tsx`, `AgentSelect.tsx`, the main screen in `ThreeD.tsx`.
- Batch 3:
  - `blender/optimise_mesh.py`, `pipeline/geometry.py`;
  - `LocalOptimise` and the presets in `pipeline/providers.py`;
  - `optimise_checks` in `validators.py`;
  - `comfy.geometry_only`;
  - `GeometryWorkspace.tsx`, the workspace tabs in `AssetPipeline.tsx`, and the new looks in `InspectViewer.tsx` / `ModelViewer.tsx`.

**Batch 4 part 1 (23 Dec 2026): Hunyuan3D 2.1 Paint, a local AI texture painter**, is the third option in Generate textures. It paints
onto the approved UVs from the reference picture; see the progress table. Rock chest texture v3 `b8cc78540d8542fd` waits for the user.
Its two measured flaws are issue #66 (seams between painted views) and #67 (pale brass).

**Next: the rest of Batch 4 (Textures workspace)**
- a large prompt and a separate reference-image upload, passed as real image inputs;
- Generate and Regenerate, both keeping the geometry and UVs;
- per-map previews and per-map regeneration where a backend can;
- texture history.

A text-prompted texture generator is still missing locally (Hunyuan3D 2.1 Paint follows a picture, not a prompt): a prompt can go
through MiniMax H3 (draw the picture first), then the painter. Download nothing without the user's yes.

**Automatic handover:** `HANDOVER.md` at the repo root is rewritten after every turn by a Stop hook (`scripts/update_handover.py`, in the user's `~/.claude/settings.json`). It copies this section, the progress table and the newest issues, so keep them current.

**Batch 5 must fix the Unity texture artefacts (#63):** padding of empty texels, and seams.

**Live test projects:**
- "treasure chest" `e360ea96385c44bd` (New Model test): HD mesh v1 waits for the user's approval; approvals are the user's.
- "chest geometry-only (Batch 3 test)" `f7c0ce2b82964656`: its HD mesh was approved for the test, labelled as such. Repair and optimise v1 were approved by the automatic preset. Optimise v2 (Low poly 5K) waits for the user.

**Restarting:** `backend\restart.ps1` started from the tool with `Start-Process -Wait` never returns, because it waits for the server it started. Run it without `-Wait`.

**Newest open issues** ([all](docs/pipeline/GODSEYE_PENDING_ISSUES.md)):

| # | Issue | Why it is open | Planned |
|---|---|---|---|
| 67 | Brass and gold come out pale cream instead of the reference's saturated gold, in Hunyuan3D 2.1 Paint (rock chest v3) and in the bake (v2) | The painted albedo of metal is delit and desaturated | Measure the metal texels' hue against the reference's metal pixels; correct hue and saturation of metallic texels only |
| 66 | Hunyuan3D 2.1 Paint leaves colour seams where different painted views meet (rock chest v3: full-resolution seam p95 0.18; the bake had 0.017); a lighter strip on the back of the lid | Each view is painted separately; Tencent's blend is a weighted average per texel | Try 8-9 views, the seam blend (`seam_blend`, off by default) on painted textures only, then measure again |
| 65 | Planar and limited dissolve can split a mesh into pieces (the chest: 1 → 2), measured and reported but not gated | A dissolve merges faces only by angle | Gate "pieces not more than before" for dissolves, or weld after them |
| 64 | The main 3D screen's thumbnail of a textures-off project is the generator's own coloured preview | The HD mesh's preview comes from the generation job | Render a Solid (clay) thumbnail when textures are off |
| 63 | **Texture artefacts in Unity** (the rock chest; redesign audit): empty UV space is black, glossy and fully occluded beyond the 16 px bake margin and bleeds through mipmaps (11–15% of island texels wrong at 64 px). 508 UV islands give seam colour jumps (p95 0.135) | Diagnosed in redesign Batch 1. **Fixed for every new bake** (redesign Batch 5, 22 Dec 2026): every map's empty space is push-pull padded; base c… |
| 62 | Tests can write the real `settings.json`: `conftest.py` isolates the databases, not the settings file | New tests redirect `C.SETTINGS_FILE` themselves | Add an autouse fixture for the settings file |
| 61 | Registry models appear in the agent list by their key (`ollama/qwen3.6:27b`) | The registry has no display name for them | Show the provider's model name |
| 60 | CLI agents (Claude Code, Codex, Kimi, Gemini CLI, OpenCode) get text only: reference pictures are not sent to them | Their read-only CLI runs take a prompt | Say so in every answer (done); pass picture files where a CLI can read them safely |

## 4. Where things are

- Code `E:\AI\GodsEye` (backend FastAPI `backend/app`, venv `backend/.venv`; frontend React `frontend`; Blender scripts `backend/blender`). Data `E:\GodsEye` (projects.db, outputs, logs\jobs). Full guide `E:\GodsEye\GODS-EYE-PROJECT.md`.
- Pipeline docs: `docs/pipeline/` (architecture, state, validation, pending issues, test results, session handoff).
- Big local models on `D:\GodsEyeTools` (MoMask, PartLLM, P3-SAM). ComfyUI (Davency) `E:\comfy\ComfyUI`, port 8188.

## 5. Check and test

```powershell
cd E:\AI\GodsEye; git log --oneline -5; git status --short
```
```powershell
Invoke-RestMethod http://127.0.0.1:8700/api/system/live | Select-Object -ExpandProperty jobs
```
```powershell
cd E:\AI\GodsEye\backend; .venv\Scripts\python.exe -m pytest tests -q -p no:cacheprovider
```
```powershell
cd E:\AI\GodsEye\frontend; npx tsc --noEmit -p .; npm run build
```

## 6. Rules that hold

- Commit and push `origin main` after every task, without asking (the user's rule).
- Work in batches; keep the progress file current; finish everything; ask only before big downloads.
- Never download a model without the user's yes. Never fabricate results or scores: say what was measured.
- Approvals are the user's. Automatic approvals only where the user switched them on, labelled as such.
- Restart the backend only when no job is running or queued: start `backend\restart.ps1` without `-Wait`.
- Patch large files with a script written by the Write tool, never a shell heredoc.

