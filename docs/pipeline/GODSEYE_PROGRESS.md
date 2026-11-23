# Progress: 3D Asset Pipeline

## Batch 10: regression A to G (23 Nov 2026): ran, not complete

**Result** ([GODSEYE_REGRESSION.md](GODSEYE_REGRESSION.md)): A, C, D, E, F and G pass every item on this PC. **B does not pass**:
- segmentation of the character fails its gate;
- hair, eyes and eyebrows as separate parts are not available;
- the texture is partial (measured ΔE passes, but there are visible patches on the cape).

**Done**
- **Regression runner** (`backend/scripts/pipeline_regression.py`): drives the real API for each test, records every value and verdict in `docs/pipeline/evidence/`, and never counts "not available" as a pass.
- **Reference comparison** for mesh and texture versions: outline per view at real size, colour ΔE and proportions against the approved pictures. Reported only.
- **Fixed, found by the regression:**
  - a shape-only multi-view mesh was textured grey and passed. Now colours are "auto" (the reference views projected when the model has none), with a "colour source" gate;
  - the multi-view projection misplaced side views and painted the backdrop. Now: height scale, torso-band alignment, filled and eroded masks, nearest-shown fallback. Side ΔE went from 26–27 to 7–13;
  - silhouette colour renders showed the active map node instead of the base colour;
  - the runner hung on a restart (pipe inherited by the backend).
- **Dates:** the Batch 9 docs said 24 Nov; the PC's date is 23 Nov, so they were corrected.

**Closing Test B (same day, user's request):**
- **Character segmentation along the skeleton** (`segment_body`, granularity "character"): head, torso, arms, legs, every cut capped flat; it passes every gate on the ranger.
- **See-through holes** are measured (`outline_kept` `*_holes`) and gated in retopology (≤ 0.3%). Quads that open holes try triangles.
- **The ranger's "damaged" look** (the user's screenshot) is holes through the retopologized cape (issue #56), now caught by the gate; no route fixes this cape yet.
- **Model versions panel** (user's request): one card with a dropdown of every version holding a model (original AI mesh, repaired, retopologized, split, joined, textured, rigged, animated, exported). Each has a 3D view, a GLB download and "Use this one"; a split version has "Join all parts", which makes a new version. Nothing is overwritten.
- **Texture colour rule:** one neutral material is not colour; only a hue or several different materials count.

**Next (originally planned):** the Test B gaps (issues 51–53): a character-aware segmentation (skeleton-guided split, capped cuts), semantic parts (a model or the optional Tripo segmentation; ask before any download), and baking past a double-layered cape. Then run B again.

## Batch 9: export and engine paths (23 Nov 2026)

**Done**
- **Export stage:**
  - takes the approved mesh with its current texture set, rig and clip (or a static copy);
  - writes GLB, glTF, FBX, OBJ, STL (mm), USD and .blend with Unity, Unreal, Blender or generic presets;
  - writes engine-named textures for Unity and Unreal.
- **Test G:** every file is imported again and compared with the asset, for what its format can carry: triangles, size, materials, maps, skeleton, skin and clips. One gate per format.
- **Engine packages** for static meshes, reusing the Export Studio: LODs, convex collision, engine textures, a Unity URP/HDRP package or Unreal files, and a headless import check in Unity or Unreal.
- **Staleness:** an export is tied to its geometry, texture, rig and animation, so a newer one makes it stale.
- **UI:** export controls, download buttons per format, and a read-back table.
- **Fixed while testing:**
  - OBJ came back without textures (the textures lived only inside the GLB);
  - the GLB was stored twice;
  - Unity imported the material as Standard with no maps, because the package maps a material called `game_material` (found by the headless Unity check).

**Verified:** see [GODSEYE_TEST_RESULTS.md](GODSEYE_TEST_RESULTS.md), Batch 9.

**Next:** Batch 10, the end-to-end regression A to G on this PC.

## Batch 8: rig and animation (23 Nov 2026)

**Done**
- **Rig check:** from the front silhouette it finds the legs apart, the arms out, the armpits, the neck, T / A pose, symmetry and facing, and says why a mesh cannot be rigged automatically.
- **Automatic humanoid rig** (`blender_autorig`, a job):
  - a 22-bone Mixamo-named skeleton placed on those landmarks;
  - bone-heat weights computed on a welded copy scaled to 2 m, then copied to the original vertices;
  - at most 4 influences, normalised;
  - the mesh is checked to be unchanged at rest.
- **Gate:** a rig passes only after the 6-pose joint deformation test (arm raise, elbow, knee, leg raise, spine twist, head turn) passes every pose. It also needs full skin, at most 4 influences, normalised weights, and the retarget bones recognised. A pose sheet and the skeleton drawn over the rest pose go with every rig version.
- **Rig by hand:** "Send to Mesh2Motion" makes an Anim Studio character from the approved model. Its rigged version is imported back, checked to be the same mesh, and tested the same way.
- **Optional Tripo rig:** rig-check, then rig v3.0 with Mixamo names, task checkpointed. Fake-server tested.
- **Animation stage** (jobs):
  - MoMask text-to-motion, cleaned and retargeted onto the approved rig (the Anim Studio's code, shared);
  - or a motion saved in the Anim Studio;
  - or Tripo presets on a Tripo rig.
- **Animation checks:** each clip is measured over its frames: skin stretch and collapse, sinking into the floor, bones that move, same mesh as the rig. Six frames are shown from a three-quarter view.
- **UI:**
  - Check rig, RIG AUTOMATICALLY, Mesh2Motion send and import, Tripo;
  - GENERATE MOTION (prompt, seconds, in place, loop, seed), Anim Studio motions, Tripo presets;
  - rig and animation pictures and measures on each version;
  - the 3D viewer plays a model's clip.
- **Fixed while testing:**
  - the inspection counted the 80-triangle bone shape Blender's glTF importer adds to skinned files;
  - bone heat weighted no vertex of a real generated character (UV-seam splits, small scale): fixed by binding a welded, scaled copy;
  - shoulders were placed inside the chest on a character with a sloping armpit: the armpit is now where the arm's lower edge leaves the arm's line.
- **Live:** a T-pose adventurer went from an H3 picture to a walking character, through reference, HD mesh, retopo, UV, texture, rig and animation. The rig passed 6/6 and the walk passed every gate.

**Verified:** see [GODSEYE_TEST_RESULTS.md](GODSEYE_TEST_RESULTS.md), Batch 8.

**Next:** Batch 9, export and engine paths: formats, Unity / Unreal / Blender presets, re-import and compare (Test G).

## Batch 7: texture stage, by button only (23 Nov 2026)

**Done**
- **GENERATE TEXTURES** (provider `blender_texture_bake`, a `pipeline_task` job):
  - nothing is textured until the user presses it;
  - needs approved, valid, current geometry and UVs;
  - each run is a new `texture_set` version tied to those two versions.
- **Bake** (`process.py` mode `texture_bake`):
  - Colour comes from the generator mesh the UVs descend from (or the reference picture projected onto it).
  - Maps: base colour, a tangent normal map from the HD surface, and roughness / metallic / occlusion (packed ORM).
  - Everything is baked onto a joined copy. The approved parts get the material, and their positions and UVs are compared before and after.
  - Four flat-lit side renders.
- **Region edit:**
  - draw a box on a side render and say what to change;
  - MiniMax H3 edits a crop around the box;
  - the result is written into the base colour only inside the box and only where that side sees the surface;
  - a new version; the old one is kept.
- **Tripo texture (optional, cloud):**
  - the documented `POST /v3/models/texture` request, with the task checkpointed for retry;
  - Tripo's painted model is only a colour source baked onto the approved UVs.
- **Texture checks:** geometry and UVs unchanged, base colour present, unbaked colour ≤ 2%, invalid normal texels ≤ 2%. A check that did not run fails as "not measured".
- **UI:**
  - resolution, colour source and normal-map controls, then GENERATE or REGENERATE TEXTURES;
  - maps and renders on each version;
  - a box-drawing region editor.
- **Correction:** Hunyuan3D 2.1 PBR paint is not installed or integrated (the Batch 6 handoff said "installed"; `models3d.py` has `integrated: False`).
- **Fixed while testing:**
  - side renders showed whichever image node was active (the normal map) instead of the base colour;
  - a region edit exported the old packed image;
  - map checks at 512 px failed the fan's 4096 px normal map (3.8% "invalid", really 0.19%), so they now run at the map's own resolution.

**Verified:** see [GODSEYE_TEST_RESULTS.md](GODSEYE_TEST_RESULTS.md), Batch 7.

**Next:** Batch 8, rig and animation: rig check, rig, measured joint deformation, motion preview.

## Batch 6: retopology and UV stages (23 Nov 2026)

**Done**
- **Pipeline jobs:** stages can run as queued God's Eye jobs (`pipeline_task`); Retopo and UV do.
- **Retopo stage:**
  - geometry only (mesh-first);
  - quads (QuadriFlow) or triangles (collapse decimation);
  - face budget from the run, the spec or the quality mode;
  - the result is put back at the source's position;
  - parts are done one by one with a budget share and joined again;
  - per-part fallback to triangles when quads lose the shape or overshoot the budget;
  - a Smart Mesh is refused unless forced;
  - checks against the source: outline, surface lost, spikes, budget, size.
- **UV stage:**
  - one shared layout, margin from the texture size, 80° seam angle;
  - measured overlap, outside 0..1, coverage, stretch, density spread, islands;
  - the geometry is checked to be unchanged;
  - a UV layout picture.
- **UI:** Retopo controls, a UV button, the UV picture on the version.
- **Fixed while testing live:**
  - triangle mode had decimated an unwelded mesh, so the seams opened and a voxel rebuild followed;
  - retopologized parts all landed at the origin;
  - the fixed UV margin of 0.004 left a 12.5% layout.

**Verified:** see [GODSEYE_TEST_RESULTS.md](GODSEYE_TEST_RESULTS.md), Batch 6.

**Next:** Batch 7, the explicit GENERATE TEXTURES stage (bake from the source and/or Hunyuan3D 2.1 paint), texture versions tied to their geometry and UV versions, and regional edits.

## Batch 5: segmentation into volumes, part editing (22 Nov 2026)

**Done**
- **Segment stage:**
  - volume watershed: parts are volumes cut at necks, and thin sheets are their own parts;
  - simple, balanced and detailed levels;
  - flat caps tagged as `ge_cap`;
  - per-part measures: closed or open, cap share;
  - Demon names the parts.
- **Part editing as new versions:** rename, merge (removes the caps between the merged parts), delete, cap, split loose pieces.
- **UI parts panel:** 3D select, hide and isolate; a parts table with measured states; edits; a GLB per part.
- **Measurement fixes found on the way:**
  - the assembly inspection no longer welds across parts (that had invented 955 non-manifold edges);
  - pieces are renumbered when several objects are inspected;
  - per-part counts weld each part's own UV seams first.
- **Tried and dropped, with measurements:** texture-colour regions and surface-thickness classes. Both cut the skin into patches (15 "parts" on a plain pillar, caps about 50%).

**Verified:** see [GODSEYE_TEST_RESULTS.md](GODSEYE_TEST_RESULTS.md), Batch 5.

**Next:** Batch 6, the Retopo and UV stages as their own versions, with silhouette, thin-feature, overlap and stretch checks.

## Batch 4: inspection report, repair, rollback, restore, gate (22 Nov 2026)

**Done**
- **Inspection:**
  - self-intersections (BVH overlap, 0.5 s on 700k triangles);
  - a hollow-skin test with a cavity-enclosure measure, so thin-bladed objects such as a fan no longer count as skins;
  - the full report in the UI.
- **Repair stage:**
  - 8 deterministic operations;
  - the plan is derived from the inspection, and the user can untick operations;
  - a new version each time, measured against its input;
  - a worse result is never made current (rollback); the input file is never changed.
- **Restore:** "Make current" for an approved older version.
- **Library import:** existing library meshes can be inspected and repaired.
- **Rebuild route fix (`process.py`):** hollow skins are thickened and then rebuilt with QuadriFlow, replacing the Batch 1 direct reduction, which measured 11.6% crossing faces. The skin's game mesh is checked for crossings.
- **Library:** pipeline-made meshes are hidden from the 3D library.

**Verified:** see [GODSEYE_TEST_RESULTS.md](GODSEYE_TEST_RESULTS.md), Batch 4.

**Next:** Batch 5, segmentation (simple, balanced, detailed) with complete parts and Quick Cap per part.

## Batch 3: pipeline UI, subject picker, multi-view, variants, optional Tripo (22 Nov 2026)

**Done**
- **Asset Pipeline screen** in the 3D page (architecture §3.8): projects, the New asset form, the spec card, stage rows (status, provider, blockers, Run, progress, history, Retry), versions (pictures, 3D inspection, checks, Approve and Reject), mesh Compare, the disabled GENERATE TEXTURES button with its reasons, and the Tripo panel.
- **Reference:** subject picker (click a detected subject) and multi-view sets with consistency checks and a "views the model receives" report.
- **HD mesh:** side views sent from a multi-view reference; 2 to 4 variants as independent runs to compare.
- **Optional Tripo provider:** H3.1 and P2, off by default, DPAPI key, local-only respected, runs as a job, remote task checkpoint, mesh-first requests (texture off).
- **Local Smart Mesh search:** candidates recorded (research §6b), nothing downloaded.

**Verified:** see [GODSEYE_TEST_RESULTS.md](GODSEYE_TEST_RESULTS.md), Batch 3.

**Next:** Batch 4. A full inspection report per version, repair operations with before and after measurements and rollback, the hollow-skin solid repair, and the gate.

## Batch 2: pipeline store, state machine, providers, context, API (22 Nov 2026)

**Done**
- **Store:** four new tables in `projects.db` (`asset_specs`, `asset_versions`, `stage_runs`, `validations`).
  - Version files are copied, hashed and made read-only.
  - Approval sets the current version; older versions' dependants become stale, and are never deleted.
- **States:** the brief's state machine. Invalid transitions raise. Inspection runs end at PASSED.
- **Stages:** 12, with needs and takes gates. The workflow per target is chosen from the spec's fields; Smart Mesh is chosen only when a provider for it can run.
- **Providers:**
  - Reference (local; isolation via the BiRefNet mask or the background colour);
  - HD mesh (a Davency job in Generate-only mode; the result is collected when the job ends, or at start-up);
  - Inspect (`backend/blender/inspect_mesh.py`).
  - Every later stage blocks and names the batch that builds it. There is no automatic fallback.
- **Validators:** reference checks (format, size, subject count, hash) and mesh checks (triangles, finite, size, hollow skin, open and non-manifold edges gated only for print, reported measures).
- **Runner:**
  - start, gate, run, validate, approve and reject, retry (a job retry continues from its checkpoint);
  - `recover()` at start-up;
  - a Qwen summary after each run, with the measured summary always kept.
- **Context compiler:** stage-only packages (spec, inputs with their checks, pictures as image inputs, previous stage summary, pinned rules). It never includes chat history. The spec is written once by Qwen and then read from the database.
- **API:** `/api/pipeline/*` (see the architecture §3.7).

**Verified:** see [GODSEYE_TEST_RESULTS.md](GODSEYE_TEST_RESULTS.md), Batch 2.

**Next:** Batch 3, starting with the pipeline UI (see [GODSEYE_SESSION_HANDOFF.md](GODSEYE_SESSION_HANDOFF.md) §4).

## Batch 1: audit, research, hole diagnosis (22 Nov 2026)

**Done**
- **Audit:**
  - installed LLMs, 3D, image and texture models;
  - backend modules, both SQLite databases, the model folder layout.
  - See [GODSEYE_PIPELINE_ARCHITECTURE.md](GODSEYE_PIPELINE_ARCHITECTURE.md) §1.
- **Tripo research:**
  - 22 API pages and 13 product pages;
  - facts, gaps and inferences kept separate.
  - See [GODSEYE_TRIPO_RESEARCH.md](GODSEYE_TRIPO_RESEARCH.md).
- **Hole defect:** root cause measured. Hollow 0.75 mm skin from a two-view picture, then the voxel step pitted it, then decimation and shrink-wrap folded it. See [GODSEYE_HOLE_DIAGNOSIS.md](GODSEYE_HOLE_DIAGNOSIS.md).
- **Fixes in the build:**
  - subject isolation (`app/subjects.py`, `jobs.isolate_subject`);
  - hollow-skin route (`process.py` `shell_walls`);
  - fold gate (`blender/fold_check.py`, `jobs.fold_check`);
  - shared preview rendering for models kept as generated.
- **Earlier the same day (commit 8b2351b):**
  - new builds follow the quality mode;
  - "Generate only (no processing)".

**Verified:** see [GODSEYE_TEST_RESULTS.md](GODSEYE_TEST_RESULTS.md).

**Next:** Batch 2. Store tables in `projects.db`, stage runner and state machine, provider interface, context compiler, `/api/pipeline`.
