# Session handoff: 3D Asset Pipeline

Read this first when a new session continues the pipeline work. Then check the real state: the files and databases, not these notes.

## 1. Check the real state

```powershell
cd E:\AI\GodsEye; git log --oneline -5; git status --short
```

```powershell
Invoke-RestMethod http://127.0.0.1:8700/api/system/live | Select-Object -ExpandProperty jobs
```

```powershell
cd E:\AI\GodsEye\backend; .\.venv\Scripts\python.exe -m pytest tests -q -p no:cacheprovider
```

Then:
- Open [GODSEYE_PIPELINE_STATE.md](GODSEYE_PIPELINE_STATE.md) for the batch table.
- Open [GODSEYE_PENDING_ISSUES.md](GODSEYE_PENDING_ISSUES.md) for open problems.
- Open [GODSEYE_TEST_RESULTS.md](GODSEYE_TEST_RESULTS.md) for what was verified, with job ids.

## 2. Where things are

**Code**
- Code: `E:\AI\GodsEye`. Data: `E:\GodsEye`. Full guide: `E:\GodsEye\GODS-EYE-PROJECT.md`.
- Build: `backend/app/jobs.py` (`_build_model3d`, `retopo_into`, `isolate_subject`, `fold_check`).
- Blender: `backend/blender/process.py` (`run_retopo`, `shell_walls`) and `backend/blender/fold_check.py`.
- Subject detection: `backend/app/subjects.py`.
- Pipeline (Batch 2): `backend/app/pipeline/` (stages, states, store, providers, validators, runner, context, api) and `backend/blender/inspect_mesh.py`. The tables are in `E:\GodsEye\projects\projects.db`.

**Docs**
- Research: [GODSEYE_TRIPO_RESEARCH.md](GODSEYE_TRIPO_RESEARCH.md).
- Plan: [GODSEYE_PIPELINE_ARCHITECTURE.md](GODSEYE_PIPELINE_ARCHITECTURE.md).
- Hole defect: [GODSEYE_HOLE_DIAGNOSIS.md](GODSEYE_HOLE_DIAGNOSIS.md).

## 3. Rules that held in Batch 1

- Restart the backend only when `/api/system/live` shows no running or queued job. Restarting: stop the process on port 8700 and it comes back by itself.
- Back up a model folder to `E:\GodsEye\cache\backups` before rebuilding it in place.
- Patch large Python files with a script written with the Write tool, never with a shell heredoc.
- Never download a model without the user's yes.
- Never send the conversation history to Qwen. Send stage context only.

## 4. Next step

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

### Earlier pipeline batches

Batches 2 and 3 are done (architecture §3.7 and §3.8). The UI is `frontend/src/components/AssetPipeline.tsx`; the tests are in `backend/tests/test_pipeline.py`.

Batch 4 is done (architecture §3.9): repair stage, rollback, restore, self-intersections, cavity test, library import, and the thickened-skin rebuild route.

Batch 5 is done (architecture §3.10). No local semantic segmentation model is installed; the volume watershed is deterministic.

Batch 6 is done (architecture §3.11). Retopo and UV run as `pipeline_task` jobs.

Batch 7 is done (architecture §3.12).
- GENERATE TEXTURES bakes from the generator mesh onto the approved UVs (`blender_texture_bake`).
- Region edits use MiniMax H3 on a side render (`texture_region_edit`, `POST /api/pipeline/versions/{vid}/texture-edit`).
- Tripo texture is optional and has been tested against a fake server only.
- Test E passes.
- **Correction:** Hunyuan3D 2.1 PBR paint is not installed (this file said "installed" before Batch 7).
- Texture versions on the rock (v1, v2) and the fan (v2) wait for the user's approval.

Batch 8 is done (architecture §3.13).
- Rig check plus an automatic humanoid rig (`anim/blender_autorig.py`), gated by the 6-pose deformation test.
- Mesh2Motion send and import, and an optional Tripo rig.
- Animation from MoMask, Anim Studio motions or Tripo presets, measured over its frames.
- Live character: "Adventurer (Batch 8 live)" `ba2dea0ffa814c4c`. Its animation v1 waits for the user's approval.

Batch 9 is done (architecture §3.14).
- The export stage (`blender_export`) writes 7 formats with Unity, Unreal, Blender or generic presets.
- Test G reads every file back and compares it with the asset.
- Static engine packages reuse the Export Studio (`exportstudio.export()`). Live, the Unreal 5.8 and Unity 6000.6 URP checks passed.

Batch 10 ran on 23 Nov 2026 and is **not complete** ([GODSEYE_REGRESSION.md](GODSEYE_REGRESSION.md)).
- A, C, D, E, F and G pass every item.
- B (character) does not pass:
  - segmentation fails its gate (parts cross 5.5–7.1%, most parts open, the head stays in the torso);
  - hair, eyes and eyebrows as separate parts are not available (no semantic segmentation);
  - the texture is partial: after the shape-only fixes ΔE is 6.9, but the front shows light patches on a double-layered cape.
- Run it again with `cd backend; .venv\Scripts\python.exe scripts\pipeline_regression.py A B C D E F G` (or one letter).
- Test projects: A `903adb7dafd4402b`, B `ee18d3aa476244ce`, C `3ed3b67dc8194d2c`. Their approvals were made by the runner, labelled "regression".

**Next: close Test B** (pending issues 51–53), then run B again:
1. **Character segmentation:**
   - split along the rig check's landmarks (head at the neck, arms at the armpits, legs at the crotch);
   - cap the branching cuts (#23), so parts are closed and do not cross.
2. **Semantic parts (hair, eyes, eyebrows):** no local model is installed. Options are an optional Tripo semantic segmentation provider (v2, cloud) or a local part model. The local candidates were researched on 23 Nov 2026 ([GODSEYE_PART_MODELS_RESEARCH.md](GODSEYE_PART_MODELS_RESEARCH.md)): PartLLM first (segments by part name), then Hunyuan3D-Part (X-Part) and StdGEN. **PartLLM was installed** (user's yes) in `D:\GodsEyeTools\partllm`, with sdpa in place of flash-attn ([partllm_windows.patch](partllm_windows.patch)). It was tried on the ranger: **not good enough**. Hair was right in 1 of 6 runs; eyes and eyebrows were only patches; 16-name lists loop; each run used 17–28 GB. Its automatic mode splits clothing well (gloves, boots, pants, pouch). It is not wired into God's Eye. **Hunyuan3D-Part was researched** (see the research doc):
- X-Part generates complete parts, but they are automatic, not by name.
- It runs out of memory even on 95 GB GPUs as released; nobody has reported it on 24 GB.
- Eyes are unlikely.

**P3-SAM was installed** (user's yes) in `D:\GodsEyeTools\hy3dpart`. See [p3sam_windows.patch](p3sam_windows.patch); it needs NumPy below 2, or spconv crashes.
- It runs in 6.6 GB.
- The bun came out as a part on the retopo only.
- No eyes or eyebrows.

X-Part (9 GB) was not downloaded. Neither PartLLM nor P3-SAM is wired in. **Ask the user before any download.**
3. **Double-layered cape:** bake from a cleaned source (merge the double layer), or limit the bake's ray distance on thin sheets.

Other test assets: the adventurer `ba2dea0ffa814c4c` (rigged, animated, exported); the rock and the fan (static, textured; their textures wait for the user's approval).

Push to GitHub after every task (`git push origin main`): the user asked for this on 22 Nov 2026.
