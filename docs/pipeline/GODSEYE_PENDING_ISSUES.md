# Pending issues

Updated 23 Nov 2026, after redesign Batch 2 (pipeline regression: see [GODSEYE_REGRESSION.md](GODSEYE_REGRESSION.md); redesign: [GODSEYE_REDESIGN_PROGRESS.md](GODSEYE_REDESIGN_PROGRESS.md)). Newest first.

| # | Issue | Why it is open | Planned |
|---|---|---|---|
| 67 | Brass and gold come out pale cream instead of the reference's saturated gold, in Hunyuan3D 2.1 Paint (rock chest v3) and in the bake (v2) | The painted albedo of metal is delit and desaturated | Measure the metal texels' hue against the reference's metal pixels; correct hue and saturation of metallic texels only |
| 66 | Hunyuan3D 2.1 Paint leaves colour seams where different painted views meet (rock chest v3: full-resolution seam p95 0.18; the bake had 0.017); a lighter strip on the back of the lid | Each view is painted separately; Tencent's blend is a weighted average per texel | Try 8-9 views, the seam blend (`seam_blend`, off by default) on painted textures only, then measure again |
| 65 | Planar and limited dissolve can split a mesh into pieces (the chest: 1 → 2), measured and reported but not gated | A dissolve merges faces only by angle | Gate "pieces not more than before" for dissolves, or weld after them |
| 64 | The main 3D screen's thumbnail of a textures-off project is the generator's own coloured preview | The HD mesh's preview comes from the generation job | Render a Solid (clay) thumbnail when textures are off |
| 63 | **Texture artefacts in Unity** (the rock chest; redesign audit): empty UV space is black, glossy and fully occluded beyond the 16 px bake margin and bleeds through mipmaps (11–15% of island texels wrong at 64 px). 508 UV islands give seam colour jumps (p95 0.135) | Diagnosed in redesign Batch 1. **Fixed for every new bake** (redesign Batch 5, 22 Dec 2026): every map's empty space is push-pull padded; base colour texels off at the 64 px mip 15.2% → 3.6%, smoothness 10.7% → 0%. The rock chest's texture v2 has it and waits for the user's approval; then re-export for Unity. Seams were already continuous at full resolution (p95 0.017) | Left: occlusion still 10% off at 32 px (neighbouring islands, 4-texel gaps in the rock's old UVs; the UV stage now leaves 16 at 4K) |
| 62 | Tests can write the real `settings.json`: `conftest.py` isolates the databases, not the settings file | New tests redirect `C.SETTINGS_FILE` themselves | Add an autouse fixture for the settings file |
| 61 | Registry models appear in the agent list by their key (`ollama/qwen3.6:27b`) | The registry has no display name for them | Show the provider's model name |
| 60 | CLI agents (Claude Code, Codex, Kimi, Gemini CLI, OpenCode) get text only: reference pictures are not sent to them | Their read-only CLI runs take a prompt | Say so in every answer (done); pass picture files where a CLI can read them safely |
| 59 | Agent selector only in New Model so far; texture, rig and other workspaces store a choice but have no dropdown yet | Redesign Batch 9 | One `AgentSelect` per workspace |
| 58 | ~~TRELLIS.2 always decodes its texture~~ **Addressed in redesign Batch 3:** New Model's "Geometry only" prunes the texture branch (`comfy.geometry_only`). "Off" stays the default because TRELLIS's colours are the Textures step's best all-sided source | — | Revisit when Batch 4 brings a texture generator that does not need them |
| 56 | **Thin sheets tear in retopology** (the ranger's cape): the HD mesh's cape is a double-layered tangle (34,049 non-manifold edges). Every route keeps see-through holes above 0.3%: quads at 12k / 24k / 40k faces, triangles, a repair first (rolled back). A Solidify of open sheets destroyed the shape and was removed | The generator's thin cloth is not a clean surface | Rebuild thin sheets from the silhouette (a cloth panel per side), or keep the HD cape as its own part and decimate it instead of remeshing; the gate refuses holed meshes meanwhile |
| 57 | Character segmentation (`segment_body`): a cut through overlapping shells (the mannequin's neck ring) leaves a few open or non-manifold edges on one part | Caps need one simple loop per cut | Cap each loop separately, or weld overlapping shells first |
| 51 | **Test B not passed: segmentation.** (Partly addressed: the skeleton segmentation passes every gate; 5 of 6 parts are closed on the ranger) Character parts cross each other (5.5% of faces on the HD mesh, 7.1% on the game mesh; limit 5%); most parts are open; the head stays in the torso; both arms are one part | Volume watershed cuts at narrow necks only; branching cuts are not capped (#23) | Cap branching cuts; a skeleton-guided split for characters (rig check landmarks); semantic parts need a model (#24) |
| 52 | **Test B not passed: hair, eyes and eyebrows as separate parts** | No semantic segmentation or part generator here; the spec has no "separate" request | An optional Tripo semantic segmentation (v2), or a local part model. Candidates researched 23 Nov 2026 in [GODSEYE_PART_MODELS_RESEARCH.md](GODSEYE_PART_MODELS_RESEARCH.md). **PartLLM was installed and tried on the ranger the same day: not good enough.** Hair was right in 1 of 6 runs; eyes and eyebrows were only surface patches; long name lists loop; each run used over 24 GB. It is kept on D: and not wired in. **Hunyuan3D-Part was researched the same day:**
- X-Part makes part geometry, but parts are automatic, not named.
- It runs out of memory even on 95 GB GPUs as released.
- Its licence excludes the EU, UK and South Korea.
- Its Sonata start-up weights are non-commercial; they can be skipped.

**P3-SAM was installed and tried the same day.**
- It runs in 6.6 GB.
- The bun came out as its own part on the retopo but not on the HD mesh.
- No eyes or eyebrows in any run.

Neither local segmenter can find eyes or eyebrows that are only sculpted bumps. They need a source mesh with that geometry, or a generator that adds it. The remaining options are Tripo's cloud segmentation (optional, credits) and StdGEN (hair only). Ask before downloading anything |
| 53 | **Test B partial: texture.** After the shape-only fix, ΔE median is 6.9, but the ranger's front shows light patches on the right half of the cape | The HD source has 34,049 non-manifold edges (a double-layered cape); the bake takes the wrong layer there | Bake from a cleaned source (merge the double layer), or limit the bake's ray distance per part |
| 54 | The reference comparison's colour ΔE compares a flat render with a lit picture: about 4 is the floor on a good match (front of the ranger 3.8), so ΔE is relative, not absolute | Lighting in the pictures | De-lighting the pictures before comparing |
| 55 | The regression runner approves versions as the test operator (labelled "regression"); the test projects A, B and C have runner approvals, not the user's | Automation | The user reviews the test projects or deletes them |
| 46 | Rigged characters get no engine check: their FBX and GLB are read back in Blender only. The Export Studio's Unity and Unreal packages (with checks) are for static meshes | Skeletal import needs its own package layout and engine scripts | A skeletal-mesh import check in Unity and Unreal |
| 47 | FBX and OBJ come back with 2 of 3 maps: their materials have no slot for glTF's packed occlusion / roughness / metallic map | Format limit | The engine-named textures (Unity MetallicSmoothness and Occlusion; Unreal ORM) are written next to them |
| 48 | Unity HDRP was not run live (URP passed) | Time | Run it with the next export |
| 49 | An export version stores a copy of every file (about 100 MB for the adventurer in 7 formats plus the zip) | Versions are kept read-only, never shared | Store the zip only, or keep exports outside the version store |
| 50 | No LODs for skinned meshes | The LOD code works on static meshes | Decimate per LOD while keeping the weights |
| 38 | The automatic rig needs a biped standing in a T- or A-pose with its legs apart, seen from −Y. Arms down, sitting poses and non-bipeds are refused with reasons | Landmarks come from the front silhouette | Mesh2Motion by hand covers the rest; Tripo's creature rig types (fake-server tested only) |
| 39 | Bone heat leaves loose pieces empty (Mesh2Motion's mannequin is built from separate pieces: 27% of its vertices got nearest-bone weights). Nearest-bone weights can reach across a nearby limb | Heat needs one connected surface | The deformation gate guards it; the share is reported. Possible fix: weight loose pieces from the surface they touch |
| 40 | The automatic skeleton has no fingers, face or twist bones (one hand bone per side) | First version | Finger chains from the hand silhouette |
| 41 | Mesh2Motion send and import were not run live | — | Run it on the next character |
| 42 | The 6 test poses are fixed rotations in each bone's own axes. On the automatic rig, "arm raise" swings the arm down: the test measures how the skin deforms, not the direction | The Anim Studio's test was written for Mesh2Motion's bone rolls | Pose by world direction |
| 43 | Demon's run summary sometimes says a version is "approved for the next stage" before the user approved it (adventurer texture v1) | Model wording; the state machine and the gates are not affected | Tighten the summary prompt: never state approval |
| 44 | The animation floor check uses the rest floor: a clip can float (the highest lowest point is reported, not gated) | A jump legitimately leaves the floor | A foot-contact check for in-place walks |
| 45 | MoMask takes about 40 s per request on the GPU (it loads its models every time) | Separate environment, one process per request | Keep it loaded while the pipeline is busy |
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
