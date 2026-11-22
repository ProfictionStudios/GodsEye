# Test results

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
