# Pending issues

Updated 22 Nov 2026, at the end of Batch 5. Newest first.

| # | Issue | Why it is open | Planned |
|---|---|---|---|
| 23 | Segmented parts are often **open**. The desk fan's 4 parts have 27–560 open and 13–45 non-manifold edges after capping | Only simple cut loops are capped safely; branching or pinched loops (where a blade meets the hub, or the guard's wires) stay open rather than becoming non-manifold caps | Better capping of branching loops; AI part completion when a model is available |
| 24 | No semantic segmentation. The volume method finds necks and thin sheets, not meanings: a chest with no necks stays one part at simple and balanced; at detailed its 7 corner fittings separate (caps 30–54%) | No local semantic 3D segmentation model is installed. Tripo's semantic `mesh/segment` v2 is cloud-only | Optional Tripo segmentation provider (key, credits); check local candidates (no download without the user's yes) |
| 25 | Parts are named by Demon from a colour sheet: good on the fan ("fan blades", "base", "motor housing", "front guard"); not measured on other objects | Best effort by design | Watch on characters (Test B) |
| 26 | Segmentation takes about 60 s on a 700k-triangle mesh, inside the API request | Voxel inside test and transfer to the full mesh | Move to a job if larger meshes take much longer |
| 19 | `thicken_skin` grows the outer surface (0.6–0.7%); the cavity stays inside | Measured and reported | A true solid needs the opening capped |
| 20 | Repairs run inside the API request (9–15 s) | — | A job if needed |
| 21 | AI mesh or part completion is not available | Tripo's completion needs its own segmentation task; no local model | With an optional Tripo segmentation provider |
| 22 | Colours and UVs after `thicken_skin` are not meaningful | Mesh-first | Batch 7 |
| 15 | Tripo tested only against a fake server | No key; credits | When the user adds a key |
| 16 | No local Smart Mesh model | Candidates not confirmed | Check repositories and licenses; a download needs the user's yes |
| 17 | Multi-view consistency limits are first values | Not measured on real sets | Measure on All Sides projects |
| 18 | Qwen summaries can overstate | The Batch 5 summary listed every finding with its number | Keep watching |
| 4 | Textures are made in the old `model3d` rebuild; the pipeline makes none | Mesh-first | Batch 7 |
| 7 | `POST /api/3d/{name}/rebuild` defaults to `medium` / 2K without options | The UI sends options | Batch 6 |
| 8 | `rock_formation` is two rocks in one model | Built before isolation | The user can rebuild it |
| 9, 10 | Tripo Studio not observed; product docs refuse plain fetches | — | — |
