# Pipeline state (checkpoint)

Last updated 23 Nov 2026, at the end of Batch 6.

| Batch | State | Evidence |
|---|---|---|
| 1. Audit, research, hole diagnosis | **Done** | `f6a1347` (corrected in Batch 4) |
| 2. Store, state machine, providers, context, API | **Done** | `ca395b5` |
| 3. UI, subject picker, multi-view, variants, optional Tripo | **Done** | `4877b79` |
| 4. Inspection, repair, rollback, restore, gate | **Done** | `66d50d2` |
| 5. Segmentation into volumes, part editing | **Done** | `7e86646` |
| 6. Retopo and UV stages (jobs, mesh-first) | **Done** (see the test results) | `retopo_geometry`, `uv_unwrap` and `combine_parts` modes; 34 pipeline tests; live on the rock and the fan |
| 7. Texture stage (explicit button) | Not started; the button is shown and blocked only by its provider in both live projects | — |
| 8. Rig and animation | Not started | — |
| 9. Export and engine paths | Not started | — |
| 10. Regression A to G | Not started. Test D (Batch 2) and Test C (Batch 4) passed live | — |

**Live projects ready for Batch 7:**
- "Hollow rock (Test C, generator source)" `f6394a409bee4e5a`: geometry = retopo_mesh v1 (5,379 quads); uv v3 approved and current.
- "Desk fan (segmentation test)" `bde5197b8f3443aa`: geometry = retopo_mesh v3 (4 parts, 6,649 faces); uv v3 approved and current.
