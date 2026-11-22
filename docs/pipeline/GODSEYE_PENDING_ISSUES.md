# Pending issues

Updated 22 Nov 2026, at the end of Batch 4. Newest first.

| # | Issue | Why it is open | Planned |
|---|---|---|---|
| 19 | `thicken_skin` and the skin rebuild grow the outer surface (6.7–8.3 mm on a 1.2 m rock, 0.6–0.7%) and soften the finest cracks. The cavity stays inside: it is a thick shell, not a solid | The outer and inner walls cannot be told apart reliably (Batch 1 prototype). The growth is measured and reported | A true solid needs the opening capped; revisit for the 3D-print target |
| 20 | Repairs run inside the API request (9–15 s on 700k triangles), not as a queued job | Simple first version | Move to a job if repairs on larger meshes take longer |
| 21 | AI mesh completion (Tripo Mesh Complete needs a segmentation task; no local completion model) is not available | Research §2: completion takes only segmentation output | Batch 5, with segmentation (Quick Cap is available now) |
| 22 | A repaired mesh keeps the material slot but its colours and UVs are not meaningful after `thicken_skin` | Mesh-first: textures are made later | Batch 7 |
| 14 | ~~Pipeline HD runs added copies to the 3D library~~ | **Done in Batch 4**: hidden unless `?all=true` (1 existing model tagged) | — |
| 1, 2 | ~~A hollow-skin game mesh is triangles with both walls; the fold gate cannot judge skins~~ | **Done in Batch 4**: thicken route (quads, 0 crossings); skins are judged by crossing faces | — |
| 15 | Tripo tested only against a fake server | No key; credits | When the user adds a key |
| 16 | No local Smart Mesh model | Candidates not confirmed runnable | Check repositories and licenses; a download needs the user's yes |
| 17 | Multi-view consistency limits are first values | Not yet measured on real view sets | Measure on the All Sides projects |
| 18 | Qwen summaries can overstate | Prompt fixed; the Batch 4 live summary listed the measurements without overclaiming | Keep watching |
| 12, 13 | Qwen summaries are best effort; small reference pictures are reported only | By design | Optional upscale later |
| 4 | Textures are made during the old `model3d` rebuild; the pipeline makes none | Mesh-first | Batch 7 |
| 7 | `POST /api/3d/{name}/rebuild` defaults to `medium` / 2K without options | The UI sends options | Batch 6 |
| 8 | `rock_formation` is two rocks in one model | Built before isolation | The user can rebuild it from the picture |
| 9, 10 | Tripo Studio not observed; product docs refuse plain fetches | No account; site policy | — |
