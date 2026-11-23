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

Start **Batch 10**: the end-to-end regression on this PC. These are the brief's acceptance tests (PART 10):
- **A, static object:** generate a product or furniture object. Check that it resembles the references, with no unintended holes, missing regions or loose fragments, correct proportions, a valid mesh, correct UVs, complete textures and a correct export.
- **B, character:** generate a character from consistent references. Check:
  - body and head complete;
  - hair as its own component, and eyes and eyebrows as independent geometry, where requested (pending issue #24: no semantic segmentation);
  - hands and limbs intact;
  - correct segmentation, a valid rig, working joint deformation, consistent textures.
- **C, existing defective mesh:** passed live in Batch 4. Run again: defects detected, original kept, the right repair chosen and measured, a failed repair falls back, and no texture is made before approval.
- **D, resume:** start a task, finish some stages, close the app, restart, and resume. Files, stage states and approved outputs must remain. It passed in Batch 2; run it again end to end.
- **E, texture-only regeneration:** automated in Batch 7. Run it live.
- **F, provider switch:** generate with one provider, switch the provider for the next operation, and check that project memory, sources and approved outputs stay intact.
- **G, export validation:** automated in Batch 9 and passed live.

Do not mark a test passed until it ran on this PC. Record each with its project id and run ids.

Test assets: the adventurer `ba2dea0ffa814c4c` (rigged, animated, exported), the rock and the fan (static, textured; their textures wait for the user's approval).

Push to GitHub after every task (`git push origin main`): the user asked for this on 22 Nov 2026.
