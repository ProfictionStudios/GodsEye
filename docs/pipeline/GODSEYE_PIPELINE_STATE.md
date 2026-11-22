# Pipeline state (checkpoint)

Last updated 22 Nov 2026, at the end of Batch 3.

| Batch | State | Evidence |
|---|---|---|
| 1. Audit, research, hole diagnosis | **Done** | Commit `f6a1347` |
| 2. Store, state machine, providers, context, API | **Done** | Commit `ca395b5` |
| 3. Pipeline UI, subject picker, multi-view, variants, optional Tripo provider | **Done** (see the test results) | `AssetPipeline.tsx`, `pipeline/tripo.py`; 22 pipeline tests; clicked through in the browser |
| 4. Inspection report, repair, gate | Not started (Inspect stage, fold and wall checks exist) | — |
| 5. Segmentation | Not started | — |
| 6. Retopo and UV stages | Not started | — |
| 7. Texture stage (explicit button) | Not started; the button is shown, disabled | — |
| 8. Rig and animation | Not started | — |
| 9. Export and engine paths | Not started | — |
| 10. Regression A to G | Not started (Test D passed live in Batch 2) | — |

**Live projects** in `E:\GodsEye\projects\projects.db`:
- "Pillar rock (live test)" `5e4bc84d869a4264`: reference v1 and HD mesh v1 approved (HD mesh approved in the UI). Textures are blocked only by "no approved uv yet".
- "Rock sheet picker test": reference v1 (subject 2 of 2, picked in the UI), waiting for approval.
