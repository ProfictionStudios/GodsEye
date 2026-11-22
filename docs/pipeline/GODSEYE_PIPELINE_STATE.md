# Pipeline state (checkpoint)

Last updated 22 Nov 2026, at the end of Batch 4.

| Batch | State | Evidence |
|---|---|---|
| 1. Audit, research, hole diagnosis | **Done** | Commit `f6a1347` (corrected in Batch 4, see the hole diagnosis) |
| 2. Store, state machine, providers, context, API | **Done** | Commit `ca395b5` |
| 3. UI, subject picker, multi-view, variants, optional Tripo | **Done** | Commit `4877b79` |
| 4. Inspection report, repair, rollback, restore, gate | **Done** (see the test results) | `repair_mesh.py`, `inspect_mesh.py` (self-intersections, cavity test); 27 pipeline tests; live Test C on two defective meshes |
| 5. Segmentation | Not started | — |
| 6. Retopo and UV stages | Not started (the geometry gate is in place) | — |
| 7. Texture stage | Not started; the button is shown, disabled | — |
| 8. Rig and animation | Not started | — |
| 9. Export and engine paths | Not started | — |
| 10. Regression A to G | Not started. Test D passed in Batch 2; Test C passed in Batch 4 | — |

**Live projects** in `E:\GodsEye\projects\projects.db`:
- "Pillar rock (live test)": reference and HD mesh approved.
- "Rock sheet picker test": reference waiting for approval.
- "Hollow rock (Test C, generator source)" `f6394a409bee4e5a`: the import failed the hollow-skin gate; repaired mesh v1 approved and current.
- "Hollow rock (Test C, Batch 1 game mesh)" `8ef79a8b4ddf4c6a`: the import failed the hollow-skin and crossing gates; repaired mesh v1 waiting for approval.

**Library model** `rock_formation`: rebuilt through the new skin route (5,804 quads, 0 crossings). Backups are in `cache\backups`.
