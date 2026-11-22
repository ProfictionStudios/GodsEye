# Asset memory: where God's Eye keeps pipeline state

The databases and files are the source of truth. This page only summarises them.

## Pipeline store (built in Batch 2, 22 Nov 2026)

All of it is in `E:\GodsEye\projects\projects.db` (the All Sides project memory, WAL journal, every change in one transaction), next to the existing `projects`, `images`, `slots`, `events`, `instructions` and `summaries` tables.

| Table | One row per | Key columns |
|---|---|---|
| `projects` (existing, `kind = 'asset'`) | Asset project | `state.pipeline_current` = the current (approved) version id per group: reference, geometry, uv, texture, rig, animation, export |
| `asset_specs` | Project | `category`, `input_mode`, `target`, `topology`, `poly_budget`, `texture`, `segmentation`, `rig`; `spec` (details written once by Qwen) and `spec_model` |
| `asset_versions` | Stage output | `stage`, `kind`, `number`, `parent_id`, `inputs` (version ids), `files` (role, name, relative path, SHA-256, bytes), `provider`, `model`, `settings`, `prompt`, `status`, `approved`, `stale` (reason), `run_id`, `summary` |
| `stage_runs` | Attempt at a stage | `run_state` (exposed as `state`), `attempt`, `provider`, `settings`, `inputs`, `outputs`, `job_id`, `error`, `history` (every state with time and reason), `retry_of` |
| `validations` | Measurement of a version | `kind` (deterministic, ai, user), `passed`, `checks` (each: name, value, limit, passed, gate, note), `summary` (the raw inspection report for meshes) |

**Files** live in `E:\GodsEye\projects\<project>\pipeline\<kind>\v<n>\`.
- Each file is copied in through a temporary name, flushed and renamed, then hashed and made read-only.
- `store.intact()` re-checks every hash.

**Events** (`events` table): every run state change, version, approval, stale mark and summary, with its reason.

**Jobs:** long GPU work still runs as an ordinary job in `godseye.db` `jobs`. The run stores `job_id`, and the job's `_resume` checkpoint is reused by a retry.

## Rules the code enforces

- A change is a new version. Approved files are never overwritten, and versions are never deleted by the pipeline.
- Approving a version makes it its group's current one. Versions made from the group's older versions become **stale** (the reason is recorded). Staleness passes down the chain (geometry → UVs → textures).
- A stale version cannot be approved, and no gate accepts it.
- A version can be approved only when its newest deterministic validation passed.

## Other stores (unchanged)

| Store | Holds |
|---|---|
| `godseye.db` `assets` / `jobs` | Uploads and outputs. Jobs with params, checkpoints, results. An isolated subject is an `upload` asset with `isolated_from`. |
| `godseye.db` `core_*` | Agent-platform tasks, steps, approvals, notes |
| `E:\GodsEye\outputs\3d-models\<name>\` | Library models (`source/comfyui_original.glb` is never changed) |
| `E:\GodsEye\logs\jobs\<id>.log` | Job logs |
