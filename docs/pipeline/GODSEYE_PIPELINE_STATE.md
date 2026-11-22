# Pipeline state (checkpoint)

Last updated 22 Nov 2026, at the end of Batch 5.

| Batch | State | Evidence |
|---|---|---|
| 1. Audit, research, hole diagnosis | **Done** | `f6a1347` (corrected in Batch 4) |
| 2. Store, state machine, providers, context, API | **Done** | `ca395b5` |
| 3. UI, subject picker, multi-view, variants, optional Tripo | **Done** | `4877b79` |
| 4. Inspection, repair, rollback, restore, gate | **Done** | `66d50d2` |
| 5. Segmentation into volumes, part editing | **Done** (see the test results) | `process.py` modes `segment` and `parts_edit`; 31 pipeline tests; live fan segmentation named by Demon; renamed in the UI |
| 6. Retopo and UV stages | Not started (geometry gate in place) | — |
| 7. Texture stage | Not started; the button is shown, disabled | — |
| 8. Rig and animation | Not started | — |
| 9. Export and engine paths | Not started | — |
| 10. Regression A to G | Not started. Test D (Batch 2) and Test C (Batch 4) passed live | — |

**Live projects** (`E:\GodsEye\projects\projects.db`):
- "Desk fan (segmentation test)" `bde5197b8f3443aa`: imported fan approved.
  - Parts v1 and v2: 4 parts each, named by Demon.
  - Parts v3: renamed "blades" in the UI.
- Earlier test projects are unchanged; see the Batch 4 state.
