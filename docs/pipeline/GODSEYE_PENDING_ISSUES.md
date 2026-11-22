# Pending issues

Updated 22 Nov 2026, at the end of Batch 3. Newest first.

| # | Issue | Why it is open | Planned |
|---|---|---|---|
| 14 | Each pipeline HD-mesh run also adds a model to the 3D library (for example `pillar_rock_live_test_hd`) | The local provider runs the existing Generate-only job, which registers its model | Batch 4: tag or hide pipeline-made library entries, or link them to the pipeline version |
| 15 | The Tripo provider was tested only against a fake Tripo server (request shapes from the docs). No real Tripo call was made: there is no key, and each call costs credits | Needs the user's key and consent to spend credits | When the user adds a key: one P2 run, compared with the test |
| 16 | No local Smart Mesh model. The research candidates (QuadGPT, QuadLink, Mesh-Pro, TopGen, Meshy paper) are not confirmed runnable or licensed | See the research §6b | Check repositories and licenses one at a time; a download needs the user's yes |
| 17 | Multi-view consistency limits (scale ±25%, background 60, brightness 40) are first values, not yet measured on real view sets | Set in Batch 3 | Measure on the All Sides projects in Batch 4 |
| 18 | Qwen's run summaries can still overstate (the live hd_mesh v1 summary called it "certified" before the wording fix) | The prompt was fixed. The stored summary always includes the measured facts | Re-check on the next live run |
| 11 | ~~No pipeline UI~~ | **Done in Batch 3** | — |
| 3 | ~~Subject isolation always builds the largest subject~~ | **Done in Batch 3** (subject picker) | — |
| 12 | Stage summaries by Qwen are best effort; the measured summary is kept if Demon is busy | By design | — |
| 13 | A Reference crop can be under the recommended 512 px | Reported, not a gate | Optional upscale (Batch 4) |
| 1 | A hollow-skin game mesh is triangles with both walls kept | A quad rebuild needs a solid | Batch 4 |
| 2 | The fold gate cannot judge hollow skins | Two walls face apart | Batch 4 |
| 4 | Textures are still made during the old game-mesh rebuild (the `model3d` job). The pipeline makes none | Mesh-first: explicit button | Batch 7 |
| 7 | `POST /api/3d/{name}/rebuild` defaults to `medium` / 2K without options | The UI always sends options | Batch 6 |
| 8 | `rock_formation` is still two rocks in one model | Built before isolation | The user can rebuild it |
| 9 | Tripo Studio itself was not observed | No account | Only if the user wants it |
| 10 | Tripo product-doc pages refuse plain HTTP fetches (403) | Site policy | Use the built-in browser |
