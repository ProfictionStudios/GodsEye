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

Batch 2 (the pipeline store, runner, providers, context and API) is done. It is described in the architecture §3.7, and its tests are in `backend/tests/test_pipeline.py`.

Start **Batch 3**:
1. The 3D Asset Pipeline UI in the 3D page: project list and create form, stage rows (status, provider, Run, Approve, Reject, Retry, versions, checks), and the viewer for mesh versions.
2. A Reference stage subject picker and a consistency warning for multi-view sets.
3. HD-mesh variants (two seeds) with comparison.
4. Evaluate a local Smart Mesh option (no download without the user's yes) and the optional Tripo provider (a DPAPI-stored key, off by default).

Push to GitHub after every task (`git push origin main`): the user asked for this on 22 Nov 2026.
