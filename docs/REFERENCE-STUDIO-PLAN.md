# 3D Reference Studio: technical plan

The request is a Tripo-style production studio: a prompt or pictures become a reference picture, six consistent views, separate part pictures, per-part meshes assembled into one model, then retopology, UVs, textures, LODs and Unity URP / HDRP / Unreal Engine 5 export.

This plan records what the installed tools can really do, what is built, and what each later stage needs. The rule throughout: no stage is shown as working unless it runs on a real model or tool.

## 1. What exists (inspected 19 Nov 2026)

| Area | What is installed and working | Notes |
|---|---|---|
| Image generation | MiniMax H3 Image (text-to-image, 4 MP) through ComfyUI ("Davency"); fallback Z-Image Turbo | `comfy.run_workflow("t2i_h3")` |
| Image edit / new views | MiniMax H3 Image edit (one input picture); fallback Qwen-Image-Edit 2511 | Draws one picture at a time; multi-picture input is not supported by the template |
| Vision / checks | qwen3.8:27b through Ollama ("Demon"), the "Image understanding" route | It returns part lists with 2D boxes (tested: helicopter, 5 parts in 2 s, boxes on target) and compares two pictures |
| Background cut-out | BiRefNet (ComfyUI `background_removal`) | Used by `comfy.foreground_masks` |
| Segmentation | `SAM3_Detect` node exists, **no SAM3 model file** | Needs a download (approval required). Tripo segment nodes are paid cloud API nodes: not used (God's Eye is local only) |
| 3D generation | TRELLIS.2 + Pixal3D (single picture); Pixal3D multi-view (front, left, back, right) | Multi-view takes exactly the 4 orbit views; top and bottom cannot be fed in |
| Mesh processing | Blender 5.3 headless (`backend/blender/process.py`) | Repair, quad retopology (QuadriFlow-based rebuild), texture bake (base colour, normal, metallic/roughness), part split and naming, 3 LODs, collision, GLB / FBX / OBJ / STL / Unity package |
| Engine export | Unity URP / HDRP package + headless import check + install into a project, checked through MCP for Unity | Unreal Engine 5: not built or tested yet |
| Viewport | three.js `ModelViewer` (PBR, wireframe, ortho views front/back/left/right/top/bottom) | |
| Queue | One sequential GPU queue (`jobs.py`), persisted, with logs, cancel and retry | Added now: Pause / Resume; other modules register job kinds (`EXTRA_RUNNERS`) |
| GPU | RTX 3090, 24 GB | One heavy model at a time. The queue is sequential on purpose; parallel GPU jobs would run out of memory |

## 2. Architecture

```
RefStudio page  ->  /api/refstudio/*  ->  refstudio.py (project file + steps)  ->  jobs queue ("refstudio" kind)
                                                        |                                 |
                                                        |                       comfy.py (H3 draw / edit), Ollama (Demon checks)
                                                        +-> start_model -> existing "model3d" job (Pixal3D / TRELLIS.2 -> Blender)
```

- **Project.** `<outputs>/reference-studio/<id>/project.json` plus `images/`. Every picture is also an asset, so it has thumbnails and can feed the 3D job directly.
- **Slots.** A project has one main slot, six view slots and a list of part slots. Each slot holds:
  - its versions (every redraw is kept);
  - which version is current;
  - the approved flag;
  - a link to its task.
- **Tasks.** Each step is one job: `main`, `views`, `parts`, or `part` (one per part). The Task Manager therefore shows each step's:
  - stages, progress and log;
  - Cancel and Retry buttons.

  A retried task re-links itself to its slots.
- **Responsibilities kept separate, as the spec asks:**
  - drawing (H3);
  - checking (Demon vision);
  - finding parts (Demon vision with boxes);
  - reconstruction (Pixal3D / TRELLIS.2);
  - mesh work (Blender);
  - export (Unity packager).

## 3. Stages: built now vs. later

| # | Stage | Status | How |
|---|---|---|---|
| 1 | Reference input (prompt, category, style, materials, details, angle, up to 6 pictures) | **built** | First picture is redrawn by H3 edit; Demon reads the details of the others into the prompt; "Use my picture" takes it as is |
| 2 | Single reference picture + check | **built** | Demon writes the prompt, H3 draws, Demon checks (one object, nothing cut off, plain background). Every version kept; Accept |
| 3 | All six sides | **built** | H3 edit from the accepted picture, one seed for all views. Demon scores each view against the reference (same object, right angle, differences). Per-view regenerate, version pick and approve |
| 4 | Part segmentation | **built** | Demon lists the parts with boxes and a "moving" flag. The box area is cropped as a thumbnail. Parts can be added or removed by hand |
| 5 | Part picture queue | **built** | One queued task per part: name, thumbnail, status, queue position, progress, failure and retry. Demon checks that each picture shows only that part, complete |
| 6a | 3D from the views | **built** (existing pipeline) | Approved front, left, back and right go to Pixal3D multi-view, or the reference alone goes to TRELLIS.2. The full game-ready build follows |
| 6b | 3D of each part | **built** (existing pipeline) | Each approved part picture becomes its own model |
| 7 | Automatic alignment and assembly of part meshes | **built** | See 4.1 and 4.6. Parts are placed by their boxes in the approved front and right views, turned to the reference picture's measured facing, scaled to the box, small gaps closed, one texture atlas and one material; then it is compared with the views |
| 7b | Six-view comparison with a score | **built** | See 4.2 and 4.4: outline overlap per view, difference pictures, facing found automatically |
| 8 | Topology controls (target count, decimation with % or triangle target, before/after) | **partly there** | Quad retopology with a polygon budget exists on the 3D page. To add: % decimation, LOD3, per-part processing, an explicit clean-up checklist |
| 9 | UV and texture stage | **partly there** | Smart UV + bake of base colour, normal, metallic/roughness exist (512 to 4096). To add: AO bake, overlap and texel-density report, mask map for HDRP |
| 10 | LOD generation | **built** (Export Studio) | LOD1 to LOD3, each at a chosen share of LOD0's triangles |
| 11 | Export studio | **built** | Unity URP, Unity HDRP and Unreal Engine 5, plus FBX, GLB, glTF, OBJ and USD. Each engine export is imported into a throwaway project of that engine and checked. See 4.7 |

## 4. Design of the next stages

### 4.1 Assembly (stage 7)

Each part mesh is placed using boxes Demon finds in the views. The views are drawn from fixed directions, so:

- the front view gives each part's x (width) and z (height);
- the right view gives its y (depth) and z again.

Steps:

1. Ask Demon for part boxes in the approved front and right views (same part names).
2. Build a 3D box for each part from those two 2D boxes, in the units of the whole model (or of the front view's object height).
3. Fit each part mesh into its box in Blender:
   - non-uniform scale is allowed only within a small tolerance, otherwise uniform scale, so the part keeps its shape;
   - the part is centred in the box.
4. Close gaps: snap a part to touch its neighbour when the space between them is under 2% of the model size.
5. Parent the parts under one root; moving parts keep their own pivots.
6. Run the comparison (4.2) and show it. The user can nudge a part (move / scale) and re-run it.

Limit: this places parts by their outer boxes only. A part whose box hides its real shape, such as a curved tail boom, will be placed approximately. The comparison score shows how close the result is.

### 4.2 Comparison (stage 7b)

1. Blender renders the model's silhouette in the six ortho views (the same directions as the view pictures).
2. BiRefNet cuts out each approved view picture.
3. Each pair is scaled to the same object height.
4. The score per view is IoU (overlap ÷ union).
5. A difference picture is shown: red where only the reference has the object, blue where only the model has it.
6. The overall score is the mean over the views that exist.

This is a measurement, not a guess.

### 4.3 Segmentation upgrade (optional, needs approval)

A SAM3 model file would give pixel masks instead of boxes, for cleaner part crops and tighter assembly boxes. It is a download, so it waits for the user's go-ahead.

## 4.4 Comparison: built (19 Nov 2026)

The comparison (4.2) is built, with one addition. A model built from a three-quarter picture faces that picture's camera, not its own front, so a straight comparison is unfair. The comparison therefore first finds which way the model faces:

1. Render the model's front outline at 24 turns (every 15°).
2. Keep the turn whose outlines best match the four side views.
3. Measure all six views at that turn.

## 4.5 Test run: vintage desk fan (19 Nov 2026)

**Reference picture.** H3 drew it in 57 s and Demon checked it: whole object, plain background. The check also flagged the shiny chrome as hard for 3D.

**All sides.** Six views took about 5 minutes; front, back, left and right were consistent and correctly oriented.
- The first top view was another front view, yet Demon scored it 9/10 as a top view. Clearer prompts now say what must and must not be visible.
- The second top view was correct, but Demon called it "back".
- Lesson: Demon's camera-direction answers are unreliable for top and bottom. They are shown as a note, not a pass or fail; for the four side views (asked without naming the expected answer) they count.

**Split parts.** Demon found 7 parts in 2 s: base, neck, motor, blades (moving), grille, hub and brand plate.
- First try, with the whole picture as input: 5 of 7 part pictures still showed the whole fan. Demon's check caught every one.
- Second try, with the part's area cut from the picture as input, the other parts named for removal, and one automatic redraw if the check fails: 6 of 7 were correct.
- The 7th, "hub", is in fact correct (a chrome hub cap), but Demon called it "a button".
- "Motor" became an exposed electric motor rather than the green housing shell. The fix is to rename the part ("motor housing") and redraw it; renaming is on the page.

**3D builds and outline match.** About 6 minutes each, compared with the views:

| Route | Outline match | Facing found | Notes |
|---|---|---|---|
| Single picture (TRELLIS.2) | **68%** | 45° (= the three-quarter camera) | A recognisable fan. The thin wire guard and blades are broken |
| Pixal3D multi-view, 4 approved views | 58% | 165° | A melted blob, although the 4-view sheet fed to it was clean |
| Multi-view with left/right swapped (test) | 38% | 60° | Worse: the original side order is right |

Demon's opinion scored the good single-picture fan 2/10. Its picture-to-render opinion is not a reliable quality measure; the outline match is.

Conclusion: multi-view stays offered, but single picture is the better route today.

## 4.6 Assembly as built

1. **Part meshes.** "Build all missing part meshes" queues one full game-ready build per approved part picture (TRELLIS.2, quads, baked maps).
2. **Boxes.** BiRefNet cuts out the approved front and right views; the object's outline is the unit (its height = 1). Demon gives each part's box in both views. Front gives x and z; right gives y and z (the two z values are averaged). A part not found in the right view keeps its own depth, centred, and the notes say so. A part not found in the front view is left out.
3. **Facing.** Part pictures are drawn at the reference picture's angle, so the part meshes face that camera. The turn comes from the comparison of a reference-picture model (measured), else from the angle setting. Of three candidate turns (that value and ±15°), the one whose proportions best fit the part's box is kept.
4. **Scale.** The median of the three axis ratios. "Fit boxes" allows up to ±25% more per axis. A part whose depth was guessed keeps its own depth proportion.
5. **Gaps.** For each part, smallest first, the nearest point on any other part is found. A gap under 4% of the height is closed to 0.2%. A larger gap stays and is listed as a warning.
6. **Atlas.** Each part's own base colour, normal and ORM maps are copied into one atlas: a tile per part, sized by its surface area, and its UVs are moved into that tile. Nothing is re-baked. The result is one material, `game_material`, like every other God's Eye model, so the 3D page, the Unity packages and the Export Studio all work on it unchanged.
7. **Export and check.** All files are written as for every game model (LODs, collision, Unity FBX, previews, `model.blend`), the result is re-imported to verify it, and a comparison with the views is queued automatically.

### Assembly test: vintage desk fan (19 Nov 2026)

**Part meshes.** 7 part meshes at the "medium" budget took about 24 minutes. Six of them had to be queued twice, because the backend was restarted from outside this session while they waited.

**Assembly.** 30 seconds:
- 7 of 7 parts placed;
- every part touches a neighbour;
- 2048 px atlas;
- 77,042 triangles: 7 × the per-part budget. The page now says so; use "low" for small parts.

**Outline match with the six views**

| Model | Outline match | Facing found |
|---|---|---|
| Assembled from 7 part meshes | **73%** | **0°** (front already where it belongs) |
| Single picture (TRELLIS.2) | 68% | 45° |
| Pixal3D multi-view | 58% | 165° |

The assembled model has separate blades, grille, hub, base and brand plate. The wire guard is still broken, because thin wires are hard for the generator.

**Mesh report on export.**
- Base, motor housing, blades and brand plate are clean: 0 open edges, 0 non-manifold, 0 flipped.
- The neck mesh has 1,246 open edges and 51 zero-area faces.
- The grille has 146 open edges.

These are generator defects, now reported instead of hidden.

**Dry run.** Assembling the barrel and the potion bottle (two library models) with test boxes put the bottle on the barrel, closed a 3.3% gap, and kept both textures through the atlas.

## 4.7 Export Studio as built

**Inputs**
- Target: Unity URP, Unity HDRP, Unreal Engine 5, or files only.
- Formats: FBX, GLB, glTF (separate files), OBJ, USD.
- LOD1 to LOD3 as a % of LOD0's triangles.
- Texture size: 512, 1024, 2048 or 4096.
- Ambient-occlusion bake: Cycles on the GPU, over the whole model, multiplied into the occlusion channel.
- Engine check on or off.

**3D Engine step**
- LODs, convex collision and every file.
- A mesh report per part: open and non-manifold edges, loose vertices, zero-area faces, duplicate vertices, faces Blender's "Recalculate Outside" would flip, whether transforms are applied, and where the origin is.
- Every file written is imported again and counted.

**Unreal Engine 5**
- `SM_<Name>.fbx`: all parts plus `UCX_` collision. The model is turned so its front faces +X, Unreal's forward.
- `SM_<Name>_LOD1..3.fbx`.
- Textures: `T_<Name>_BC`, `T_<Name>_N` (green flipped to DirectX) and `T_<Name>_ORM`.
- Checked by importing into a throwaway UE 5.8 project. `UnrealEditor-Cmd -ExecutePythonScript` runs `ue_import_check.py`, which:
  - imports the mesh with the legacy FBX importer;
  - imports the LODs into the same mesh;
  - imports the textures and sets their compression;
  - builds `M_<Name>` (base colour, normal, and R/G/B → AO/roughness/metallic) and assigns it;
  - reads back the LOD triangle counts, convex collision pieces, bounds in cm and material slots.

**Unity URP / HDRP**
- The same `.unitypackage` layout as the 3D page, with the chosen LODs and texture size.
- Checked by importing it into the throwaway Unity project of that pipeline.

**Problems fixed while testing**
- Unreal's command line read `\ue_import_check.py` as an escape sequence; paths are now passed with forward slashes.
- The `-run=pythonscript` commandlet has no static-mesh editing subsystem, so LODs can't be imported there; the check now uses the full headless editor.
- `UCX_` pieces named after the asset were ignored by Unreal. They are now named after a mesh node in the file.
- `get_simple_collision_count` reports 0 even when a convex piece exists, so the convex pieces are now counted directly.
- Blender 5.3's USD exporter has no `export_textures` option; it was removed.

**Test results: vintage_desk_fan, 1024 px textures, LODs at 50 / 25 / 12%**

| Target | Engine | Result |
|---|---|---|
| Unreal Engine 5 | 5.8.3 | **Passed.** 4 LODs at 14,689 / 7,343 / 3,669 / 1,759 triangles (Unreal welds 13 degenerate ones), 1 convex collision piece, 69.6 × 66.4 × 81.3 cm (the model is 0.70 × 0.66 × 0.81 m), 1 material slot with `M_VintageDeskFan` |
| Unity URP | 6000.6.4f1 | **Passed.** LOD Group with 4 levels, 1 convex collider, URP Lit, bounds identical to Blender, not mirrored |
| Unity HDRP | 6000.4.12f1 | **Passed.** Same as URP, with HDRP Lit |
| FBX / GLB / glTF / OBJ / USD | Blender 5.3 re-import | All five came back with 14,702 triangles, 1 material, the same size |
| Unreal Engine 5, assembled fan, 2048 px, AO baked (OptiX) | 5.8.3 | **Passed** in 56 s through the queue. 4 LODs at 76,552 / 38,358 / 19,169 / 9,188 triangles, 1 convex piece, 55 × 60 × 81 cm, `M_VintageDeskFanAssembled` |

## 5. Honest limits

- The views are drawn by an image model from one picture. They can still differ in small details; the per-view score shows how far.
- Pixal3D multi-view uses only the 4 side views; top and bottom are for checking.
- Part pictures are drawn, not cut out. The image model reconstructs hidden areas of a part, which can differ from the real object.
- Generator quality limits everything downstream. In earlier tests the single picture scored shape 8/10 and multi-view 4/10 on a chest, so both routes are offered.
