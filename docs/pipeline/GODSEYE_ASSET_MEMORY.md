# Asset memory: where God's Eye keeps project state

The databases and files are the source of truth. This page only summarises them.

## Today (22 Nov 2026)

| Store | Holds | Notes |
|---|---|---|
| `E:\GodsEye\database\godseye.db` `assets` | Every upload and generated file (path, mime, meta) | An isolated subject is a new `upload` asset; its meta has `isolated_from`, `subject`, `of` and `box` |
| `godseye.db` `jobs` | Every job: params (including the `_resume` checkpoint and `_isolation`), result, error, state | A retried job continues from its checkpoint (generated mesh, isolated picture) |
| `godseye.db` `core_tasks` / `core_steps` / `core_events` / `core_approvals` | Agent-platform tasks with acceptance criteria, evidence, verdicts, checkpoints | Reused for Qwen-driven stage execution (Batch 2) |
| `E:\GodsEye\projects\projects.db` | All Sides projects: `images` (versions with parent, SHA-256, prompt, model, settings, seed, checks), `slots` (current and approved), `events`, `instructions`, `summaries` | The base for the pipeline version store (Batch 2) |
| `E:\GodsEye\outputs\3d-models\<name>\` | `source/comfyui_original.glb` (raw generator output, never changed), `highpoly.glb`, game mesh, textures, `report.json` (every measure and decision) | `.staging` holds builds in progress, `.failed` holds failed builds |
| `E:\GodsEye\logs\jobs\<id>.log` | Step-by-step log of each job | |
| `E:\GodsEye\cache\backups\` | Backups made before changes | For example `rock_formation_before_thinshell_20261122-200644` |

## Planned (Batch 2)

The new tables `asset_specs`, `asset_versions`, `stage_runs` and `validations` go in `projects.db`. The schema is in [GODSEYE_PIPELINE_ARCHITECTURE.md](GODSEYE_PIPELINE_ARCHITECTURE.md) §3.1.

Files will live in `E:\GodsEye\projects\<project>\<stage>\<version>\`. Every version will record:
- project, stage, parent and input versions;
- files with their SHA-256;
- provider, model and version, settings, exact prompt;
- status, validation, approval, timestamps.
