# Pending issues

Updated 23 Nov 2026, at the end of Batch 6. Newest first.

| # | Issue | Why it is open | Planned |
|---|---|---|---|
| 27 | Thin parts cannot be quad-remeshed: the fan's blades and guard (outline 62% / 42% with quads) and its open motor housing (voxel-rebuilt to 6,945 faces against a share of 1,784) fell back to triangles. The fan's retopo is quads for the base only | QuadriFlow needs closed volumes thicker than its edge length | A quad route for thin sheets; capping branching cuts would help the open parts |
| 28 | The fan's UV layout uses 35% of the texture (1,586 small islands from the decimated thin parts); the rock's uses 69% | Many small islands, each with a margin | Join islands, or unwrap thin parts with fewer seams |
| 29 | Retopologized fan parts cross each other on 4.5% of faces (limit 5%), where the parts meet at their caps | Neighbouring parts touch | Watch; trim the caps when parts are retopologized |
| 30 | Repair and segmentation still run inside the API request (Retopo and UV are jobs now) | — | Move them to `JobProvider` |
| 23 | Segmented parts are often open (branching cuts are left uncapped) | Safe capping only | Better capping; AI part completion if available |
| 24 | No semantic segmentation (necks and thin sheets only) | No local model; Tripo v2 is cloud-only | Optional Tripo segmentation provider |
| 19 | `thicken_skin` grows the outer surface (0.6–0.7%); the cavity stays inside | Measured and reported | — |
| 21 | No AI mesh or part completion | No local model | With an optional Tripo provider |
| 22 | Colours after `thicken_skin` are not meaningful | Mesh-first | Batch 7 |
| 15 | Tripo tested only against a fake server | No key; credits | When the user adds a key |
| 16 | No local Smart Mesh model | Candidates not confirmed | Check repositories and licenses; no download without the user's yes |
| 17 | Multi-view consistency limits are first values | — | Measure on All Sides projects |
| 4 | Textures are made in the old `model3d` rebuild; the pipeline makes none yet | Mesh-first | **Batch 7** |
| 7 | `POST /api/3d/{name}/rebuild` defaults to `medium` / 2K without options (library route, not the pipeline) | The UI sends options | Leave, or align with the quality mode |
| 8 | `rock_formation` is two rocks in one model | Built before isolation | The user can rebuild it |
