# Pending issues

Updated 23 Nov 2026, at the end of Batch 7. Newest first.

| # | Issue | Why it is open | Planned |
|---|---|---|---|
| 31 | No local texture generator: local textures come only from the generator mesh's own colours or the reference picture projected onto it. Hunyuan3D 2.1 PBR paint is **not installed** (earlier docs said it was) | It needs Tencent's own environment, a compiled CUDA rasteriser and about 21 GB of VRAM; no download without the user's yes | Ask the user before installing anything; optional Tripo texture exists |
| 32 | Tripo texture tested only against a fake server. The `texture_prompt.image` object shape (`{"file_token": ...}`) is inferred: the docs show the shape for `style_image` only | No key; credits | Check with the first real run |
| 33 | Region edit limits: only the base colour changes; H3's picture may not line up exactly at the box edge; texels seen at a grazing angle get stretched colour; the seam check is not run again after an edit | Projection from one side picture | Edit from two sides; a seam check on the edited map |
| 34 | The four renders are not compared with the reference picture by Demon | Not built; the user judges the look | Demon comparison, reported only (never a gate) |
| 35 | The legacy `model3d` rebuild still measures its maps on a 512 px copy (the pipeline now uses full size), so maps with many small islands can show false "invalid normal" warnings there | Out of the pipeline's scope | Pass `map_res` there too |
| 36 | The fan's right render shows a few light specks on the motor housing (the colour baked from nearby guard surface) | Thin parts close together in the source | Shorter bake ray distance per part, or bake parts separately |
| 37 | "Unbaked colour" counts any black texel, so a surface painted pure black reads as unbaked | Black is how an empty bake looks | Bake a coverage mask alongside the colour |
| 27 | Thin parts cannot be quad-remeshed: the fan's blades and guard (outline 62% / 42% with quads) and its open motor housing (voxel-rebuilt to 6,945 faces against a share of 1,784) fell back to triangles. The fan's retopo is quads for the base only | QuadriFlow needs closed volumes thicker than its edge length | A quad route for thin sheets; capping branching cuts would help the open parts |
| 28 | The fan's UV layout uses 35% of the texture (1,586 small islands from the decimated thin parts); the rock's uses 69% | Many small islands, each with a margin | Join islands, or unwrap thin parts with fewer seams |
| 29 | Retopologized fan parts cross each other on 4.5% of faces (limit 5%), where the parts meet at their caps | Neighbouring parts touch | Watch; trim the caps when parts are retopologized |
| 30 | Repair and segmentation still run inside the API request (Retopo, UV and Textures are jobs now) | — | Move them to `JobProvider` |
| 23 | Segmented parts are often open (branching cuts are left uncapped) | Safe capping only | Better capping; AI part completion if available |
| 24 | No semantic segmentation (necks and thin sheets only) | No local model; Tripo v2 is cloud-only | Optional Tripo segmentation provider |
| 19 | `thicken_skin` grows the outer surface (0.6–0.7%); the cavity stays inside | Measured and reported | — |
| 21 | No AI mesh or part completion | No local model | With an optional Tripo provider |
| 15 | Tripo tested only against a fake server | No key; credits | When the user adds a key |
| 16 | No local Smart Mesh model | Candidates not confirmed | Check repositories and licenses; no download without the user's yes |
| 17 | Multi-view consistency limits are first values | — | Measure on All Sides projects |
| 7 | `POST /api/3d/{name}/rebuild` defaults to `medium` / 2K without options (library route, not the pipeline) | The UI sends options | Leave, or align with the quality mode |
| 8 | `rock_formation` is two rocks in one model | Built before isolation | The user can rebuild it |

**Closed in Batch 7:**
- #4: the pipeline makes textures only by the GENERATE TEXTURES button.
- #22: colours after `thicken_skin` now come from the bake of the generator mesh. The thickened rock's texture shows the source's stone colour.
