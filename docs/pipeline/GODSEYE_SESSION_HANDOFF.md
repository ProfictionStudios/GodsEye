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

Start **Batch 5** (segmentation):
1. A segment stage with simple, balanced and detailed modes. Parts must be real separate geometry, building on the existing split by material and connectivity in `process.py` and `components.py`.
2. Check whether each part is a closed volume (measured, never claimed).
3. Quick Cap per part (`repair_mesh.py quick_cap`).
4. Part operations in the UI: select, hide, isolate, rename, merge, split, delete, restore, export a part.
5. Record in the research whether any local semantic segmentation model is installed (no download without the user's yes).

Push to GitHub after every task (`git push origin main`): the user asked for this on 22 Nov 2026.
