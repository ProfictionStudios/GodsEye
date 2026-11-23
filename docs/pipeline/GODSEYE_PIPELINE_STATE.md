# Pipeline state (checkpoint)

Last updated 23 Nov 2026, at the end of Batch 10.

| Batch | State | Evidence |
|---|---|---|
| 1. Audit, research, hole diagnosis | **Done** | `f6a1347` (corrected in Batch 4) |
| 2. Store, state machine, providers, context, API | **Done** | `ca395b5` |
| 3. UI, subject picker, multi-view, variants, optional Tripo | **Done** | `4877b79` |
| 4. Inspection, repair, rollback, restore, gate | **Done** | `66d50d2` |
| 5. Segmentation into volumes, part editing | **Done** | `7e86646` |
| 6. Retopo and UV stages (jobs, mesh-first) | **Done** (see the test results) | `retopo_geometry`, `uv_unwrap` and `combine_parts` modes; 34 pipeline tests; live on the rock and the fan |
| 7. Texture stage (explicit button) | **Done** (see the test results) | `texture_bake`, `render_side` and `project_edit` modes; providers `blender_texture_bake`, `texture_region_edit` and `tripo_texture` (optional); 38 pipeline tests including Test E; live on the rock and the fan |
| 8. Rig and animation | **Done** (see the test results) | `anim/blender_autorig.py` (`rigcheck`, `autorig`, `rigtest`, `animcheck`); providers `blender_autorig`, `mesh2motion_import`, `tripo_rig`, `momask_motion`, `studio_motion`, `tripo_retarget`; 39 pipeline tests (241 in the suite); live adventurer rigged (6/6) and walking |
| 9. Export and engine paths | **Done** (see the test results) | `process.py` mode `pipeline_export`; provider `blender_export`; `exportstudio.export()` reused for Unity / Unreal packages; Test G per format; live: 7 formats, Unreal 5.8 and Unity 6000.6 URP checks passed |
| 10. Regression A to G | **Ran; not complete.** A, C, D, E, F and G pass. B does not: segmentation is now partial (skeleton cuts pass every gate); the retopologized cape has see-through holes (#56, now gated); hair and eyes as separate parts are not available. See [GODSEYE_REGRESSION.md](GODSEYE_REGRESSION.md) | `scripts/pipeline_regression.py`; evidence `regression_2026-11-23.json`; projects `903adb7dafd4402b` (A), `ee18d3aa476244ce` (B), `3ed3b67dc8194d2c` (C) |

**Live projects:**
- "Adventurer (Batch 8 live)" `ba2dea0ffa814c4c`, a character for animation:
  - reference, hd_mesh v1, retopo_mesh v1 (11,176 quads), uv v1, texture_set v1 and rig v2 (6/6 poses) are approved for the live test;
  - rig v1 failed (bone heat, since fixed);
  - animation v1 (MoMask walk) was approved by the assistant as the test operator (Batch 9, to test exporting the clip);
  - export v1 (7 formats), v2 (Unreal package) and v4 (Unity URP package) passed and wait for the user's approval; v3 failed (material name, since fixed).
- "Hollow rock (Test C, generator source)" `f6394a409bee4e5a`:
  - geometry = retopo_mesh v1 (5,379 quads); uv v3 approved and current;
  - texture_set v1 (baked) and v2 (moss region edit) passed every gate and **wait for the user's approval**.
- "Desk fan (segmentation test)" `bde5197b8f3443aa`:
  - geometry = retopo_mesh v3 (4 parts, 6,649 faces); uv v3 approved and current;
  - texture_set v1 failed (map check measured at 512 px, since fixed); v2 passed and **waits for the user's approval**.
