# Pipeline state (checkpoint)

Last updated 22 Nov 2026, at the end of Batch 2.

| Batch | State | Evidence |
|---|---|---|
| 1. Audit, research, hole diagnosis | **Done** | Commit `f6a1347`; see [GODSEYE_TEST_RESULTS.md](GODSEYE_TEST_RESULTS.md) |
| 2. Store, state machine, providers, context compiler, API | **Done** | `backend/app/pipeline/`; 16 tests; live run on the real backend, including a forced restart (see the test results) |
| 3. Reference and reconstruction stages, pipeline UI | Not started. Subject isolation and the Reference and HD-mesh providers already exist (Batches 1 and 2) | — |
| 4. Inspection, repair, gate | Not started. The Inspect stage (Blender measurements) and the fold and wall checks already exist | — |
| 5. Segmentation | Not started | — |
| 6. Retopo and UV stages | Not started | — |
| 7. Texture stage (explicit button) | Not started | — |
| 8. Rig and animation | Not started | — |
| 9. Export and engine paths | Not started | — |
| 10. Regression A to G | Not started. Test D (resume after restart) passed live in Batch 2 | — |

**Live test project:** "Pillar rock (live test)", id `5e4bc84d869a4264`, in `E:\GodsEye\projects\projects.db`.
- Reference v1: approved.
- HD mesh v1: waiting for approval.
- Two Inspect runs: one ended at the old WAITING state before the fix, the other at PASSED.
- One Texture run: blocked.
