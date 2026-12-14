# Test results

## Redesign Batch 3: Geometry workspace (11–15 Dec 2026)

| Test | Where | Result |
|---|---|---|
| `tests/test_geometry.py`, 9 tests | backend | Pass. Covered:<br>• the geometry-only graph drops the texture branch and keeps every link valid;<br>• a changed template is refused;<br>• geometry-only reaches the job;<br>• presets and settings (edited targets win, bad operations refused);<br>• the gates pass a good decimation and refuse lost parts, new holes and moved surfaces, while a voxel remesh may move 1%;<br>• Optimise is optional and makes geometry;<br>• a real Blender run on a cube;<br>• the automatic chain approves only passing steps, skips a needless repair and stops at a failure |
| Full backend suite | backend | **265 passed** (7 min 43 s). One older test's expected print workflow was updated: Optimise is now an optional stage there too |
| `optimise_mesh.py` on the chest's HD mesh (699,261 triangles), straight from Blender | CLI | Clean-up + 100K: 35 s, 99,999 triangles, p95 0.09 mm. Limited dissolve + 30K: open edges 2 → 267 until decimation **triangulates first**, then 30,000 and 0 open edges. Planar: 249,515 triangles, 2 pieces. Voxel 4 mm: 0.36% of the surface lost (max 32 mm), so the gate refuses it |
| TRELLIS.2 geometry only, live (project `f7c0ce2b82964656`) | real backend, RTX 3090 | Davency 4 min 31 s instead of 7 min 43 s; whole run 5 min 24 s instead of 8 min 39 s. GLB 16.8 MB instead of 50.4 MB, with **0 images, 0 textures, no UVs**; 699,305 triangles |
| Automatic preset, live (inspect, repair, optimise Balanced) | real backend | Inspect measured. Repair: 2 open edges and 1 non-manifold edge → 0, approved. Optimise: 699,304 → 100,000 triangles, p95 0.092 mm, max 0.38 mm, 1 piece, 0 open edges; every gate passed; approved and in use |
| Manual Low poly 5K, live, through the UI | built-in browser | 100,000 → 5,000 triangles in 4.2 s, p95 1.07 mm, max 3.67 mm. Every gate passed; **waits for the user's approval** (manual runs are never approved automatically) |
| Geometry tab, presets, viewer looks | built-in browser | Measurements of the in-use mesh; Manual / Automatic switch; Low poly picks a 5,000 target and ticks decimation. The Faces look shows the 5K chest all blue (every face outward), with its legend |

## Redesign Batch 2: New Model workspace (23 Nov 2026)

| Test | Where | Result |
|---|---|---|
| `tests/test_newmodel.py`, 10 tests | backend | Pass. Covered:<br>• the agent choice is per workspace and persisted;<br>• CLI agents get text only and say so;<br>• an agent that cannot run raises an error, with no switch;<br>• stage requests go to the workspace's agent;<br>• New Model validates before creating anything and refuses an agent that cannot run;<br>• Generate approves only a passing reference and starts the geometry chain;<br>• a failing reference stops everything;<br>• the drawn-view resolution reaches the job |
| Full backend suite | backend | First run: 254 passed, 2 failed. The spec test's stand-in did not take the new `agent_id` argument, now passed only when given. The region-edit test passed when rerun alone; it had run during a backend restart. **Second run: 256 passed** (7 min 52 s) |
| Main 3D screen | built-in browser, 1440×900 | New model button, search, and Recent (23) / Projects / Library / References shelves. **Bug found and fixed:** tiles stayed invisible because a component defined inside the render remounted every 5 s and restarted the fade-in |
| New Model workspace | built-in browser | Two panels. Multi-view disabled for TRELLIS.2. Agent list: local Qwen, 5 Ollama models, Claude Code, Codex, Kimi; Gemini CLI and OpenCode disabled (not installed). Models: TRELLIS.2 and Hunyuan3D multi-view; Tripo disabled (not set up). Pasting a picture fills the front slot. Hunyuan3D: four slots, "Missing: left, back, right", Drawn views 1.0 MP, generator colours disabled |
| **Generate, live** ("treasure chest", project `e360ea96385c44bd`) | real backend, RTX 3090 | Reference: 5 checks passed, approved with the New Model note. Spec by qwen3.8:27b. HD mesh run: job queued 10 s after Generate, TRELLIS.2 done in 8 min 39 s, 12 checks, every gate passed (2 open edges and 1 non-manifold edge reported). Waiting for the user's approval. The Model versions viewer opened in **Solid** |
| **Found and fixed:** topology | live | The form sent topology "quad" for every model. It now sends "auto" unless the model takes a polygon target |

## PartLLM trial on the ranger (23 Nov 2026)

Run outside God's Eye, with PartLLM's own code (Windows change: `sdpa` in place of flash-attn). Details: [GODSEYE_PART_MODELS_RESEARCH.md](GODSEYE_PART_MODELS_RESEARCH.md#partllm-on-the-ranger-test-b-23-nov-2026).

| Test | Result |
|---|---|
| Install on Windows (Python 3.11, torch 2.8 cu128, spconv, PyG wheels, no flash-attn) | Pass: every compiled package runs on the 3090 |
| Checkpoint download | Pass: 9.84 GB, both shards the hub's sizes, 1,476 tensors |
| Hair, eyes and eyebrows as parts on the ranger (6 runs) | **Not good enough**. Hair right once (the bun, 16 names), wrong in the other runs. Eyes and eyebrows are surface patches at best. 16-name lists loop. Head-only crops are worse |
| Body parts with automatic names | Clean gloves, arms, boots, pants, head and pouch. Torso, scarf and cape lumped together |
| Memory and time | 16.9–27.9 GB per run (over 24 GB: system RAM overflow), 61–398 s per run, plus 107–157 s to load |
| **P3-SAM** (Hunyuan3D-Part's segmenter, 0.45 GB, Sonata built from config) on the ranger | Runs in 6.6 GB. HD: 309 s, 15 parts, the head and bun one part. Retopo: 22 s, 7 parts, **the bun separate**. No eyes or eyebrows in any run |
| P3-SAM with NumPy 2.4 | **Crash** (int divide by zero in spconv's core). NumPy 1.26.4 fixes it |

## Batch 10 (23 Nov 2026)

| Test | Where | Result |
|---|---|---|
| Backend suite | `backend/tests` | **246 passed** (44 pipeline tests), after closing work on Test B |
| Retopo checks refuse see-through holes (a cape with tunnels: outline 98%, closed, still refused); versions made before the measure get no such check | test | Pass |
| Character segmentation on the unrigged CC0 mannequin: head, torso, left/right arm, left/right leg; ≥ 5 of 6 closed (the mannequin's overlapping neck ring leaves the head with 2 open edges); symmetric arm and leg shares; crossings at most the source's own + 5% | test (real Blender) | Pass |
| Browser: Model versions panel on the ranger. The dropdown lists all 28 versions with a model (original AI mesh, repaired, retopo, parts, UV, textured, rigged, animated, exported) with their state; the 3D view, Download GLB and "Use this one" work | built-in browser | Pass |
| Texture checks: a texture with no colour source fails its gate; the painted dumbbell's material colours count as its own (auto uses them) | test | Pass |
| **Regression A–G** (the brief's acceptance tests) | live, this PC | **A, C, D, E, F, G pass; B not passed** (segmentation fail; hair and eyes not available; texture partial). Full table: [GODSEYE_REGRESSION.md](GODSEYE_REGRESSION.md); every value: [evidence/regression_2026-11-23.json](evidence/regression_2026-11-23.json) |

## Batch 9 (23 Nov 2026)

| Test | Where | Result |
|---|---|---|
| Backend suite | `backend/tests` | **244 passed** (42 pipeline tests). The old "unbuilt stage" test now checks a provider that cannot run here (Smart Mesh, Tripo off): blocked, never switched. Every stage has a provider since this batch |
| Export checks compare only what each format carries: an FBX with another clip name and 2/3 maps passes (maps reported); a GLB missing bones and its clip fails; a USD 100× too big fails; a write error and an engine check with problems fail; nothing exported fails | test | Pass |
| Real Blender, painted dumbbell: export blocked until a texture set is approved (the spec asks for textures) → all 7 formats with the Unreal preset → every format read back matches; STL read back from millimetres at the same size; `T_Painted_BC/N` written; GLB stored once as the version's mesh → a new texture set makes the export stale (kept) | test | Pass |
| Real Blender, mannequin rigged (6/6) and animated (stand-in motion): GLB, FBX, USD and .blend each come back with 22 bones, 1 skinned mesh and the clip; a static copy has no bones; an engine package for the rigged character is refused ("static meshes") | test | Pass |

### Live on the real backend: "Adventurer (Batch 8 live)" `ba2dea0ffa814c4c`
The walk (animation v1) was approved by the assistant as the test operator, labelled "Batch 9 live test", so that exporting a clip could be tested live.

| Export | Result |
|---|---|
| v1: animation v1, all 7 formats, Unity preset | 12 s. Every format matches: 22,350 triangles, 0.891 × 0.200 × 0.891 m; GLB, glTF, USD and .blend 3/3 maps, 22 bones, the 95-frame clip; FBX the same with 2/3 maps; OBJ 2/3 maps; STL geometry. Unity textures written |
| v2: static copy, Unreal Engine 5 package with the engine check | 51 s, **passed**. Unreal 5.8.3 read back `SM_Adventurer` with 4 LODs (22,350 / 11,174 / 5,586 / 2,682 triangles), 5 convex collision pieces, bounds 20.0 × 89.1 × 89.1 cm, material `M_Adventurer` with `T_Adventurer_BC/N/ORM` |
| v3: static copy, Unity URP package with the engine check | **Failed in Unity**: the model's material came in as Standard with no maps. The package maps a material called `game_material`; the pipeline's is `pipeline_texture`. Kept as a failed version |
| v4 (retry, after naming the material `game_material`) | 57 s, **passed**. Unity 6000.6.4 (headless): URP Lit material with its maps, an LOD Group with 4 levels, 5 colliders |

**Browser check:**
- The Export row shows the formats, preset, name, "static copy (no rig)" and the engine options. The engine note appears for the rigged character.
- EXPORT is disabled while an export runs.
- Export v1 shows 9 download buttons and the read-back table (source and 7 formats).

### Not verified in Batch 9
- Unity HDRP was not run live (URP was).
- Rigged characters in Unity or Unreal: their FBX is read back in Blender only; no engine check for skeletal meshes yet.
- USD in an engine or in another program.

## Batch 8 (23 Nov 2026)

| Test | Where | Result |
|---|---|---|
| Backend suite | `backend/tests` | **241 passed** (39 pipeline tests) |
| Rig and animation checks: a failed pose, fewer than 5 poses, partial skin, over 4 influences, unnormalised weights and missing bones each fail their gate; a clip with no moving bones or sinking 8% into the floor fails | test | Pass |
| Mesh2Motion's CC0 mannequin with its rig removed: rig stage as a `pipeline_task` job → rig check biped, T-pose, facing −Y → 22 bones, all retarget roles, skin 100%, 0 over 4 influences, mesh unchanged (< 1e-5 m) → **6/6 poses passed**, every gate passed; pose sheet and skeleton picture stored | test | Pass |
| The same rig with the left thigh's weights moved onto the head fails exactly the deformation gate | test | Pass |
| A box is refused by the rig check with 2 reasons (no legs, no arms held out) | test | Pass |
| Animation with a stand-in for MoMask (the jumping-jacks track sampled from the same mannequin): retargeted, ≥ 10 bones move, ≤ 2% below the floor, same mesh as the rig, every gate passed; then the same motion as an Anim Studio motion (`studio_motion`); then a new mesh makes the rig and its animation stale (kept, files intact) | test | Pass |
| Tripo rig against a fake server: blocked while off; rig-check body `{"input": "file_1"}`; rig body `{"input", "model": "v3.0-20260909", "rig_type": "biped", "out_format": "glb", "spec": "mixamo"}`; 25 credits recorded; 6/6 poses on the returned rig; task checkpointed, key never stored. Retarget body `{"input": "rg1", "animations": ["preset:walk"], ...}` (an unknown preset dropped), 10 credits, the clip measured | test | Pass |
| Anim Studio tests (`test_anim.py`) with the changed `blender_rig.py` | test | 4 pass |

### Live on the real backend: "Adventurer (Batch 8 live)" `ba2dea0ffa814c4c`

| Stage | Result |
|---|---|
| Reference | MiniMax H3 picture of a T-pose adventurer (seed 8812), stored and approved |
| HD mesh | TRELLIS.2 + Pixal3D: 699,930 triangles, 0.90 × 0.20 × 0.89 m; 8 open edges, 4 non-manifold edges (reported) |
| Retopo | 32 s: 11,176 quads (budget 12,000), one closed piece, outline 97.7%, surface lost 0.29% |
| UV | 929 islands, 71% coverage, overlap 0.49% |
| Texture | 2048 px in 25 s: unbaked 0.25%, invalid normal texels 0.01% |
| Rig check | biped, T-pose, symmetry 0.93, facing −Y, legs apart |
| Rig, attempt 1 | **Failed the gate**: bone heat weighted none of the 16,802 vertices (the GLB is split along 929 UV islands, and the model is 0.89 m tall). Everything got nearest-bone weights, and only 3/6 poses passed. Kept as a failed version |
| Rig, attempt 2 (after the fix) | Bone heat on a welded copy (11,171 vertices) scaled to 2 m: **every vertex weighted by heat, 6/6 poses passed**, largest volume change 1.3%, mesh unchanged (3e−8 m). Shoulders at ±8.6 cm (before the armpit fix: ±7.2 cm, inside the chest) |
| Animation | GENERATE MOTION "a person walks forward confidently", 4 s, in place, seed 21: MoMask 41 s on the GPU, 56 s in all. 95 frames, 22/22 bones move, stretched 0.08%, squashed 0.06%, 1.3 cm below the floor at worst (1.4% of height). Every gate passed. The frames show a walk |

**Browser check:**
- The Rig row has Check rig ("Can be rigged automatically: biped, T-pose, symmetry 0.933…") and RIG AUTOMATICALLY.
- Rig v2 shows the skeleton picture, the pose sheet and the per-pose table.
- GENERATE MOTION stays disabled until a prompt is typed.
- "Inspect in 3D" on the animation plays the clip: canvas frames 0.6 s apart differ once the camera has settled. On the rig version they are identical.
- Every pipeline request returned 200.

### Not verified in Batch 8
- Mesh2Motion by hand: the send and import endpoints were not run live. The import path is the same as Tripo's (same-mesh check and deformation test, which are tested).
- Tripo rig and retarget with a real key.
- An A-pose or a non-humanoid (the rig check refuses non-bipeds; Tripo's creature rig types are untested).
- Characters with loose pieces (hair cards, capes): bone heat fills fewer vertices there, and the nearest-bone share is reported.

## Batch 7 (23 Nov 2026)

| Test | Where | Result |
|---|---|---|
| Backend suite | `backend/tests` | **238 passed** (38 pipeline tests) |
| Texture checks: a moved mesh fails; a map check that did not run fails as "not measured"; 30% unbaked fails; no normal map is reported, not failed | test | Pass |
| **Test E**, real Blender, coloured dumbbell (red end at −X, blue at +X): HD mesh approved → UV job → approved → GENERATE TEXTURES (512 px) → base colour, normal, ORM, 4 renders, all gates pass, front render red on the left and blue on the right → approved → REGENERATE (no normal map) → v2. The geometry and UV versions keep the same SHA-256 for every file, stay approved, current and not stale; v1 is kept | test | Pass |
| Region edit through the API, with a stand-in for H3 (no GPU in tests) that paints its crop yellow: a bad box is refused (400); front box over the red end → v2 (parent v1, inputs v1 + geometry + UVs), base colour changed, normal map identical, front render yellow in the box, blue end unchanged, **back of the red end still red** (not visible from the front, so untouched), geometry unchanged | test | Pass |
| Tripo texture against a fake server: blocked while Tripo is off; request body exactly `{"model": "v3.5-20260815", "pbr": true, "texture_quality": "standard", "input": "file_1", "texture_prompt": {"text": ...}}`; every call has the bearer key; credits (40) and task id on the version; result baked onto the approved UVs (colours right in the render); task checkpointed in the job; key never stored | test | Pass |

### Live on the real backend (RTX 3090, OptiX)

| Project | Run | Result |
|---|---|---|
| Hollow rock `f6394a409bee4e5a`, retopo_mesh v1 + uv v3 | GENERATE TEXTURES, 4096 px | texture_set v1: bake 31.7 s; unbaked 0.0%; invalid normal texels 0.29%; seam jump mean 0.009 / p95 0.028 (1,559 seam edges); roughness, metallic, occlusion as maps; geometry and UVs unchanged. The source was 309 mm from this older retopo (made before the placement fix) and was aligned by bounds. Renders show the generator's stone colour and detail. **Waiting for your approval** |
| Same | Region edit, front, box 0.18–0.42 × 0.28–0.50, "a patch of bright green moss growing on the rock" (real MiniMax H3) | texture_set v2 in 139 s: 928,627 texels rewritten; moss only in the box on the left rock; everything else unchanged; every gate passed. **Waiting for your approval** |
| Desk fan `bde5197b8f3443aa`, retopo_mesh v3 (4 parts) + uv v3 | GENERATE TEXTURES, 4096 px, attempt 1 | **Failed**: invalid normal texels 3.81% (limit 2%), measured on a 512 px copy. Measured again at full resolution over the exact UV coverage: 0.19% (inside islands 0.13%, island edges 0.46%, none facing inward). The 512 px copy blends the fan's 1,586 tiny islands with the empty background. The map checks now run at the map's own size |
| Same | Retry, attempt 2 | texture_set v2: bake 38.8 s; unbaked 0.46%; invalid normal texels 0.18%; seam jump mean 0.015 / p95 0.044 (4,055 seam edges); geometry and UVs unchanged. Renders: green body and blades, white guard, gold badge. **Waiting for your approval** |

**Browser check (built-in browser):**
- The Textures row shows the resolution, colour source and normal-map controls and REGENERATE TEXTURES.
- Each texture version shows its maps and four renders.
- Clicking a render opens the region editor.
- A real mouse drag draws the box. "Edit region" stays disabled until a prompt is typed.
- A fast drag first drew no box. The drag start is now kept in a ref.

### Not verified in Batch 7
- Tripo texturing with a real key: fake server only. The `texture_prompt.image` object shape is inferred from the docs, which show only `style_image`'s shape.
- `colors = picture` (reference projected before the bake) was not run live.
- No Demon comparison of the renders with the reference picture. The user judges the look.
- No character was textured.

## Batch 6 (23 Nov 2026)

| Test | Where | Result |
|---|---|---|
| Backend suite | `backend/tests` | **234 passed** (34 pipeline tests) |
| Retopo and UV checks hold their limits (a shredded mesh fails outline and surface lost; a UV set with overlap or moved geometry fails) | test | Pass |
| Real Blender dumbbell: Retopo as a `pipeline_task` job (2,000-face budget) → outline at least 85%, surface lost at most 3%, within budget → approved → UV job → geometry unchanged, no overlap, inside 0..1 → approved → Textures blocked only by "Batch 7" | test | Pass |
| A Smart Mesh (`prod_mesh`) is refused by Retopo without `force` | test | Pass |

### Direct runs on the stone pillar (generator mesh)
| Mode | Result | Time |
|---|---|---|
| Quads, 6,000 | 5,509 quads, outline 99.5%, surface lost 0.05% | 36 s |
| Triangles, 12,000 | First run: 18,683 faces with 5,317 quads (bug: unwelded seams, then an open gap caused a voxel rebuild). **After the fix: 11,994 triangles, outline 99.8%, lost 0%** | 30 s |
| UV | 4–5 s, no overlap, stretch p95 1.09–1.13 | — |

### Live on the real backend
**"Hollow rock (Test C)", repaired thick shell**
- Retopo job: 16 s, **5,379 quads**, outline 98.8%, surface lost 0.04%, size within 0.6%.
- UV: 5 s, 151 islands, **69% coverage**, overlap 0, stretch p95 1.12, geometry unchanged.

**"Desk fan", parts v3 (4 parts), budget 8,000**

| Attempt | What happened | Result |
|---|---|---|
| 1 | Thin parts lost their shape with quads (guard outline 42%, surface lost 52%, crossings 26%, 33,969 faces). The parts also landed at the origin | Refused; parts v3 stayed current |
| 2 | Parts back in place (size within 0.27%); blades and guard as triangles (outline 98% and 93%) | Refused on budget: 11,913 / 8,000 (motor housing voxel-rebuilt to 6,945 faces) |
| 3 | Base 2,077 quads; blades 1,940, guard 951 and motor housing 1,681 triangles | **Passed**: 6,649 faces, outline min 92.9%, lost 1.8%, crossings 4.5% |

- UV on the fan: margin 0.004 gave 12.5% coverage (1,779 islands). The margin is now from the texture size (0.00098 for 4096 px) at an 80° seam angle: **35% coverage**, 1,586 islands, overlap 0.07%, geometry unchanged.
- In the UI, the UV row shows the layout picture; the version is approved and current.

### Not verified in Batch 6
- Triangle topology was run live only as the per-part fallback.
- No character was retopologized.

## Batch 5 (22 Nov 2026)

| Test | Where | Result |
|---|---|---|
| Backend suite | `backend/tests` | **231 passed** (31 pipeline tests) |
| Parts checks: surface kept, every part has faces, per-part closed or open reported, cap over 25% flagged | test | Pass |
| Real Blender dumbbell (two blocks joined by a thin bar): balanced → 2 volumes, both **closed**, caps under 10%, neither block swallowed the other; rename → new version, old version intact; merge → one **closed** volume (the caps between were removed) | test | Pass |

### Segmentation methods compared on real generator meshes (balanced)
| Mesh | Texture-colour regions | Surface thickness classes | **Volume watershed (kept)** |
|---|---|---|---|
| Stone pillar (one volume) | 15 parts, caps about 50% | 15 parts | **1 part** |
| Chest | 14 parts, caps about 50% | 14 parts | **1 part, closed** (detailed: body plus 7 corner fittings) |
| Desk fan | 5 parts | 22 parts | **4 parts**: base and stand, motor housing, blades and front guard, guard ring; caps 0.3–2.4% |
| Time | 25–37 s | 101–109 s | 24–41 s |

### Live on the real backend
- "Desk fan (segmentation test)": the library fan was imported and approved, then **Segment (balanced) in 63 s**.
- Demon (qwen3.8:27b) named the parts "fan blades", "base", "motor housing" and "front guard".
- 19 checks; gates passed.
- Each part is reported as open: blades 560 open / 26 non-manifold edges, base 27 / 13, motor housing 137 / 45, front guard 494 / 41.
- In the UI: the parts table shows each state, and **rename "fan_blades" → "blades"** made parts v3 while keeping v2.

### Not verified in Batch 5
- Merge, delete, cap and split were tested on the dumbbell, but not run live on the fan.
- No character (Test B) has been segmented yet.

## Batch 4 (22 Nov 2026)

| Test | Where | Result |
|---|---|---|
| Backend suite | `backend/tests` | **229 passed**: 224 before, plus 5 new pipeline tests (27 pipeline tests in all) |
| Repair plan from measurements: nothing proposed for a clean mesh; holes → merge plus fill (print: Quick Cap); fragments; skin → thicken; crumpled → reported, not repaired | test | Pass |
| Real Blender: a cube with one square missing → Inspect → Repair (merge, fill): 4 → 0 open edges, improvement passed; approved and current; the input intact | test | Pass |
| A worse "repair" (more holes) → RETRY_REQUIRED "the input stays the current mesh", the failed version kept, cannot be approved; Restore: approving an older version makes it current again | test | Pass |
| Hollow skin (nested cubes, 0.5 mm) → thickened: not a skin, 0 open, 0 non-manifold, improvement and surface checks pass | test (real Blender) | Pass |
| Two interpenetrating cubes → self-intersections over 0; a single cube → 0 | test (real Blender) | Pass |

### Measurements that set the limits
- **Self-intersections (share of faces):**
  - crumpled meshes: Batch 1 game mesh 11.57%, older crumpled rebuild 11.54%;
  - good meshes: chest 0%, pillar 0.04%, Funko 0.99%, assembled desk fan 1.85%.
- **Hollow-skin cavity enclosure (median):** rock skin 0.962 against fan 0.692 (raw) and 0.654 (game). The other solid models score 0.0–0.85 and have under 11% thin walls.

### Live Test C (the brief) on the real backend
| Step | Generator source of `rock_formation` | Batch 1 game mesh of `rock_formation` |
|---|---|---|
| Defects detected at import | Hollow skin (gate failed) | Hollow skin **and** 11.6% crossing faces (2 gates failed) |
| Original kept | Yes (hash intact) | Yes |
| Repair chosen from measurements | merge seams → thicken skin | Same; the crossings were noted as removed by the thickening |
| Repair measured (18 checks) | All passed: 0 open edges, 0 non-manifold, crossings 0.02%, size +16 mm, surface p95 8.3 mm (limit 16 mm) | All passed: crossings 11.6% → **0.11%**, surface p95 17 mm (limit 33 mm) |
| Time | 15 s | 9 s |
| Texture stage before approval | Blocked | Blocked |
| UI | Repair plan, measurements, Approve → repaired mesh v1 current; Retopo blocked only by its Batch 6 provider | — |

### Live rebuild of `rock_formation` with the user's settings (Medium, Strong) through the new skin route
- Skin detected (walls 0.79 mm, enclosure 0.962), thickened 6.7 mm, **QuadriFlow succeeded: 5,804 quads**.
- Game mesh: 0 open edges, 0 non-manifold, 2 closed pieces, **0 crossing pairs** (Batch 1 route: 1,434).
- Textured preview checked visually.

### Not verified in Batch 4
- Repairs were not timed on meshes over 700k triangles.
- `fix_non_manifold` and `remove_degenerate` were tested only in the plan logic, not on a real mesh.

## Batch 3 (22 Nov 2026)

| Test | Where | Result |
|---|---|---|
| Backend suite | `backend/tests` | **224 passed**: 218 before, plus 6 new pipeline tests |
| Subject picker: subject 2 gives the right rock's crop; subject 3 fails with "does not exist" and needs a retry | test | Pass |
| Multi-view set: roles stored per view; a shorter left view fails the scale check as reported (not blocking); top is "stored only" | test | Pass |
| HD mesh from a multi-view reference sends only `left` (top never sent) with views = multi | test | Pass |
| `variants: 2` through the API → 2 runs with different jobs; variants refused (400) for the Reference stage; project detail shows both runs | test (FastAPI TestClient) | Pass |
| Tripo off by default, available after enabling with a key, refused in local-only mode; the key never appears in the status | test (settings and secrets faked) | Pass |
| Tripo P2 against a fake Tripo server: exact request body, Bearer header, 110 credits recorded, `prod_mesh` version stored; the job keeps `tripo_task`; the key is not in the job; a retry polls the task with no upload and no new task | test | Pass |
| Type-check and build | `npx tsc --noEmit`, `npm run build` | Clean |

### Clicked through in the browser (built-in browser, real backend)
1. 3D models → **Asset Pipeline** opened with the project list.
2. "Pillar rock (live test)": the spec card shows Qwen's spec. Stage rows show the reference (Approved) and HD mesh (Waiting for approval) with run history and checks.
   - **Inspect in 3D** loaded HD mesh v1 from the project store (three.js: 698,904 triangles, 0.640 × 0.921 × 0.672 m).
   - **Approve** moved the run to Approved. Textures is now blocked only by "no approved uv yet". The GENERATE TEXTURES button is shown and disabled.
   - Tripo shows "(cannot run)" with its reason.
3. **New asset** form → "Rock sheet picker test" created with the game workflow.
4. Reference: the two-view rock picture was uploaded.
   - "2 separate subjects found (BiRefNet mask)" with clickable boxes. Subject 2 was picked, then **Store reference**.
   - Result: "front: subject 2 of 2 cut out", 5 checks, waiting for approval; 449 px flagged as a non-blocking report.
5. My first scripted upload went into the chat composer by mistake. The attachment was removed (it was never sent).

### Not verified in Batch 3
- No real Tripo call (no key; credits).
- Variants were not generated live on the GPU (the API path is tested with faked jobs).
- A multi-view set was not generated live.

## Batch 2 (22 Nov 2026)

| Test | Where | Result |
|---|---|---|
| Backend suite | `backend/tests` | **218 passed**: 202 before, plus 16 in `test_pipeline.py` |
| State machine: documented path allowed, 7 invalid transitions refused | `test_state_machine_allows_only_the_documented_path` | Pass |
| Workflow per target (print, game without a Smart Mesh provider, animated character) | `test_workflow_follows_the_target_and_real_providers` | Pass |
| Reference stored read-only with a hash, run history PENDING → RUNNING → VALIDATING → PASSED → WAITING, approval sets current | test | Pass |
| Two subjects cut to one, original kept | test | Pass |
| A 200 px picture fails "shortest side": RETRY_REQUIRED, version kept, cannot be approved, retry is attempt 2 | test | Pass |
| HD mesh blocked without an approved reference; Texture blocked with "Batch 7"; no provider substitution | tests | Pass |
| HD-mesh job collected **after a simulated restart** (new database connection, job done) → WAITING, file hash equals the generator's | test | Pass |
| A failed job → RETRY_REQUIRED; the retry calls `jobs.retry` (checkpoint) and is attempt 2 | test | Pass |
| A run cut off inside the backend → RETRY_REQUIRED at start-up | test | Pass |
| New geometry makes UVs and textures stale (reasons recorded); files and approvals kept; stale versions cannot be approved; texture gate blocked | test | Pass |
| Stage context: only the stage's inputs, picture as attachment, pinned rule included, chat history excluded | test | Pass |
| Spec written once by Qwen, reused on the second call, rewritten only with `force` | test | Pass |
| Blender inspection: closed cube (0 open edges, 1 closed component, volume 1.00 m³); hollow skin (0.5 mm walls) fails the gate; one missing square = 4 open edges, which blocks only the print target | tests (real Blender) | Pass |
| Inspection ends at PASSED; it records a validation and approves nothing | test | Pass |

### Live run on the real backend
Project `5e4bc84d869a4264`, built from the user's two-view rock picture.

1. **Reference:** the BiRefNet mask found 2 subjects and the largest was cut out. Gates passed. The 449 px side was reported as below the recommended 512. Approved.
2. **Spec:** written by qwen3.8:27b in 7 s (777 tokens, picture attached). The second call reused it. The hd_mesh stage context is 1,163 tokens.
3. **HD mesh:** Davency job `c0c768fe0d8942cd` was started in Generate-only mode.
4. **Forced restart:** the backend was stopped right after the generator finished. At start-up the run became RETRY_REQUIRED, with the job's interruption reason.
5. **Retry** (attempt 2, job `1d57638a914f4f96`): "Continuing from the generated mesh … nothing is generated again".
   - The run reached WAITING_FOR_USER with 11 checks.
   - Mesh: 698,901 triangles, 0% thin walls, 1 component, 0.147 m³.
   - Reported, not blocking: 6 open and 3 non-manifold edges.
6. **Inspect:** PASSED with 10 checks, recorded on the HD mesh.
7. **Texture:** blocked: "no approved geometry yet; no approved uv yet".
8. **Unbuilt stages** (repair, retopo and the rest) report the batch that builds them.

### Not verified in Batch 2
- There is no UI yet, so nothing was clicked.
- The Qwen run summary after the wording fix was not re-run live; the deterministic summary was checked in tests.

## Batch 1 (22 Nov 2026)

| Test | Job / file | Result |
|---|---|---|
| Backend suite | `backend/tests` | **202 passed**: 198 before, plus 4 new in `test_subjects.py` |
| User's rock rebuilt with the user's settings (Medium, Strong smoothing, 4K) | job `463c6b2ec12847b7` → `rock_formation` | Hollow skin detected (0.66 / 0.79 / 0.98 mm, 99.9% thin). Reduced directly to 12,000 triangles. **No pits or folds** in a plain render. Fold gate skipped (skin). Backup: `cache\backups\rock_formation_before_thinshell_20261122-200644` |
| User's original two-view picture, fresh default build (Ultra) | job `bd49745c67fd490a` → `rock_isolation_test` | Isolation: **2 subjects** (BiRefNet; shares 54% / 46%), the larger built. **Solid** (walls 293 / 490 / 748 mm, 0% thin). QuadriFlow quads, 58,934 triangles. **Folded 0.0%**. Geometry ok. Vision comparison: shape 8/10, colours 9/10 |
| Same rock, one view cropped by hand, defaults | job `200d2bc32ef24703` → `rock_pillar_game` | Solid; quads, 55,484 triangles; folded 0.01% |
| Generate only, one view | job `670afab09771435f` → `rock_pillar_generate_only` | `model.glb` is the generator's output, unchanged; solid |
| Fold measure catches a real inversion | `rock_pillar_game` with a 15% region turned inside out | 16.4% (rejected at 6%); unchanged mesh 0.01% |
| Fold measure on good builds | 6 library models | 0.0% to 2.1% (details in [GODSEYE_PIPELINE_VALIDATION.md](GODSEYE_PIPELINE_VALIDATION.md)) |
| Subject detection | 5 library pictures | Rock sheet: 2 subjects. Chest, Funko, desk fan: 1 each. Under 0.2 s each |
| Wall thickness | 4 generator meshes | Rock sheet 100% thin; Funko 9.7%; chest 2.3%; pillar 0% (limit 50%) |
| Root cause reproduced step by step | `evidence/fallback_exp.py` | Source clean, voxel copy pitted, decimated crumpled, shrink-wrapped crumpled, direct decimation clean ([image](evidence/rock_stages_source_voxel_decimate_shrinkwrap_direct.png)) |

### Not verified in Batch 1
- The UI was not driven in a browser this batch (backend jobs only).
- Rebuild of a hollow skin with parts switched off was not run.
- Tests A to G from the brief belong to later batches.
