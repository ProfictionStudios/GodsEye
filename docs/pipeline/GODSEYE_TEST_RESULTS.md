# Test results

## Batch 2 (22 Nov 2026)

| Test | Where | Result |
|---|---|---|
| Backend suite | `backend/tests` | **218 passed**: 202 before, plus 16 in `test_pipeline.py` |
| State machine: documented path allowed, 7 invalid transitions refused | `test_state_machine_allows_only_the_documented_path` | Pass |
| Workflow per target (print, game without a Smart Mesh provider, animated character) | `test_workflow_follows_the_target_and_real_providers` | Pass |
| Reference stored read-only with a hash, run history PENDING → RUNNING → VALIDATING → PASSED → WAITING, approval sets current | test | Pass |
| Two subjects cut to one, original kept | test | Pass |
| A 200 px picture fails "shortest side": RETRY_REQUIRED, version kept, cannot be approved, retry is attempt 2 | test | Pass |
| HD mesh blocked without an approved reference; Texture blocked with "Batch 7"; no provider substitution | tests | Pass |
| HD-mesh job collected **after a simulated restart** (new database connection, job done) → WAITING, file hash equals the generator's | test | Pass |
| A failed job → RETRY_REQUIRED; the retry calls `jobs.retry` (checkpoint) and is attempt 2 | test | Pass |
| A run cut off inside the backend → RETRY_REQUIRED at start-up | test | Pass |
| New geometry makes UVs and textures stale (reasons recorded); files and approvals kept; stale versions cannot be approved; texture gate blocked | test | Pass |
| Stage context: only the stage's inputs, picture as attachment, pinned rule included, chat history excluded | test | Pass |
| Spec written once by Qwen, reused on the second call, rewritten only with `force` | test | Pass |
| Blender inspection: closed cube (0 open edges, 1 closed component, volume 1.00 m³); hollow skin (0.5 mm walls) fails the gate; one missing square = 4 open edges, which blocks only the print target | tests (real Blender) | Pass |
| Inspection ends at PASSED; it records a validation and approves nothing | test | Pass |

### Live run on the real backend
Project `5e4bc84d869a4264`, built from the user's two-view rock picture.

1. **Reference:** the BiRefNet mask found 2 subjects and the largest was cut out. Gates passed. The 449 px side was reported as below the recommended 512. Approved.
2. **Spec:** written by qwen3.8:27b in 7 s (777 tokens, picture attached). The second call reused it. The hd_mesh stage context is 1,163 tokens.
3. **HD mesh:** Davency job `c0c768fe0d8942cd` was started in Generate-only mode.
4. **Forced restart:** the backend was stopped right after the generator finished. At start-up the run became RETRY_REQUIRED, with the job's interruption reason.
5. **Retry** (attempt 2, job `1d57638a914f4f96`): "Continuing from the generated mesh … nothing is generated again".
   - The run reached WAITING_FOR_USER with 11 checks.
   - Mesh: 698,901 triangles, 0% thin walls, 1 component, 0.147 m³.
   - Reported, not blocking: 6 open and 3 non-manifold edges.
6. **Inspect:** PASSED with 10 checks, recorded on the HD mesh.
7. **Texture:** blocked: "no approved geometry yet; no approved uv yet".
8. **Unbuilt stages** (repair, retopo and the rest) report the batch that builds them.

### Not verified in Batch 2
- There is no UI yet, so nothing was clicked.
- The Qwen run summary after the wording fix was not re-run live; the deterministic summary was checked in tests.

## Batch 1 (22 Nov 2026)

| Test | Job / file | Result |
|---|---|---|
| Backend suite | `backend/tests` | **202 passed**: 198 before, plus 4 new in `test_subjects.py` |
| User's rock rebuilt with the user's settings (Medium, Strong smoothing, 4K) | job `463c6b2ec12847b7` → `rock_formation` | Hollow skin detected (0.66 / 0.79 / 0.98 mm, 99.9% thin). Reduced directly to 12,000 triangles. **No pits or folds** in a plain render. Fold gate skipped (skin). Backup: `cache\backups\rock_formation_before_thinshell_20261122-200644` |
| User's original two-view picture, fresh default build (Ultra) | job `bd49745c67fd490a` → `rock_isolation_test` | Isolation: **2 subjects** (BiRefNet; shares 54% / 46%), the larger built. **Solid** (walls 293 / 490 / 748 mm, 0% thin). QuadriFlow quads, 58,934 triangles. **Folded 0.0%**. Geometry ok. Vision comparison: shape 8/10, colours 9/10 |
| Same rock, one view cropped by hand, defaults | job `200d2bc32ef24703` → `rock_pillar_game` | Solid; quads, 55,484 triangles; folded 0.01% |
| Generate only, one view | job `670afab09771435f` → `rock_pillar_generate_only` | `model.glb` is the generator's output, unchanged; solid |
| Fold measure catches a real inversion | `rock_pillar_game` with a 15% region turned inside out | 16.4% (rejected at 6%); unchanged mesh 0.01% |
| Fold measure on good builds | 6 library models | 0.0% to 2.1% (details in [GODSEYE_PIPELINE_VALIDATION.md](GODSEYE_PIPELINE_VALIDATION.md)) |
| Subject detection | 5 library pictures | Rock sheet: 2 subjects. Chest, Funko, desk fan: 1 each. Under 0.2 s each |
| Wall thickness | 4 generator meshes | Rock sheet 100% thin; Funko 9.7%; chest 2.3%; pillar 0% (limit 50%) |
| Root cause reproduced step by step | `evidence/fallback_exp.py` | Source clean, voxel copy pitted, decimated crumpled, shrink-wrapped crumpled, direct decimation clean ([image](evidence/rock_stages_source_voxel_decimate_shrinkwrap_direct.png)) |

### Not verified in Batch 1
- The UI was not driven in a browser this batch (backend jobs only).
- Rebuild of a hollow skin with parts switched off was not run.
- Tests A to G from the brief belong to later batches.
