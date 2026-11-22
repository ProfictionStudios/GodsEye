# All Sides, project memory and image consistency: plan

This plan covers three things: the All Sides workspace in the 3D Generate menu, a project memory stored on this PC, and more consistent pictures.
Everything below was checked against the running system on 19 Nov 2026 before any code was written.

## 1. What the inspection found

| Area | Found | Consequence |
|---|---|---|
| 3D Generate menu | `ThreeD.tsx`, view `"new"` ("From a picture" / "From a description") | The ALL SIDES button goes in that header; it opens its own workspace inside the 3D page |
| Image model | MiniMax H3 Image edit (`edit_h3`). Its `MiniMaxH3ImageConditioning` node has **5 picture inputs** (`images.image_1` … `image_5`), and the prompt can name them `<Picture 1>` … `<Picture 5>` | Several real pictures can go into one generation. Until now only `image_1` was ever connected |
| H3 sampler | `KSampler`: 6 steps, cfg 1, euler/simple, denoise 1. The latent comes from the conditioning node, not from the picture | Seed, steps, prompt guidance (cfg), resolution (megapixels), prompt enhancer and number of reference pictures are real settings. **Denoise / img2img strength, "reference strength" and "style strength" do not exist in this model**: they are shown as not supported, not faked |
| 3D reconstruction | Pixal3D `Pixal3DMultiViewConditioning` takes exactly **front, left, back, right** (fixed camera angles) and goes into TRELLIS.2 | A real multi-view reconstruction exists, but **top and bottom cannot be conditioned on**. They are used to check the finished model (outline comparison from above and below). The original upload is used directly as the view it shows when it is a straight side view |
| Why chat forgets pictures | `build_ollama_messages` sends pictures only from the **last** user message; earlier uploads and generated pictures reach Demon only as a text note | Demon cannot see the original after the first turn |
| Why edits drift | The chat edit sends **one** picture (the newest upload or the last result) and the raw message text; earlier corrections are not repeated | A correction can come out as a different object |
| Chat history length | Every message is sent with no token count. Ollama silently cuts the start of an over-long prompt | The original instructions are the first thing lost |
| Context sizing | `routing.fit_ctx` already computes the longest context that stays on the GPU (calibrated on this RTX 3090) | Presets are checked with it instead of a guess |
| Token counting | Ollama 0.40.16 has no tokenize endpoint, but `/api/show` (verbose) returns the full tokenizer (gpt2 byte-level BPE, 248,320 tokens, pre-tokenizer `qwen35`) | Exact local counting in Python, checked against Ollama's own `prompt_eval_count` |
| Storage | Chats and assets already live in SQLite (`db.py`); Reference Studio projects are JSON files | The new project memory is a separate SQLite database with files beside it. Nothing existing is migrated or removed |
| Python libraries | Pillow only (no numpy / OpenCV) | Image checks use Pillow: Laplacian sharpness, BiRefNet masks, colour histograms |

## 2. Components (backend)

`app/projectmemory/` — memory, shared by chat and All Sides
- **LocalProjectDatabase** (`projectdb.py`): SQLite `E:\GodsEye\projects\projects.db` (WAL, one transaction per change). Tables: `projects`, `images` (path, sha256, size, prompt, model, settings, seed, status, version, **parent_id**, **sources**), `events` (prompts, answers, corrections, decisions), `instructions` (pinned constraints), `summaries` (compaction).
- **ReferenceImageManager** (`refimages.py`): copies an upload into the project, hashes it, records its size, sets it read-only, never edits it.
- **ImageVersionManager** (`versions.py`): version numbers per slot, parent links back to the original, restore.
- **ProjectMemoryManager** (`memory.py`): one project per chat or All Sides workspace: save, load, export (zip), delete, the memory panel's data.
- **ContextWindowManager** (`context.py`, `tokens.py`): FAST 8K / BALANCED 16K / PROJECT 32K / EXTENDED 64K, each checked against the model's own limit and the VRAM it would need. Exact token counts, usage, compaction to a stored summary.
- **PromptContextCompiler** (`compiler.py`): builds the context package for every chat answer and picture edit. It lists which pictures were really attached.
- **ModelConfigurationManager** (`modelconfig.py`): the settings each installed model really supports.

`app/allsides/` — the workspace
- **ImageApprovalManager** (`approval.py`): Generating / Generated / Needs correction / Approved; Approve all. An approved picture is never replaced by a later generation.
- **MultiViewGenerationService** (`generation.py`): six views; each one gets the original **plus** the views already drawn as real pictures.
- **ImageCorrectionService** (`correction.py`): one view only. The view being fixed, the original and the closest approved views go in as pictures; earlier corrections go in the prompt. Afterwards it flags any change that would affect other views.
- **Image checks** (`quality.py`): cut-off edges, resolution, sharpness against the original, proportions between views, colour against the original. Demon's opinion on missing or extra parts is labelled as an opinion.
- **MultiViewReconstructionService** (`reconstruction.py`): front, left, back and right → Pixal3D multi-view. Afterwards it checks that all four approved pictures were used, and compares the model with all six views.
- **GenerationQueueManager** (`queue.py`): wraps the existing job queue (sequential, retry, cancel, pause).
- **AllSidesController** (`controller.py`): the steps and the API.

## 3. Milestones and tests

1. Project database, reference manager, versions, memory manager: unit tests, plus a restart test.
2. Multi-picture H3 edit: check in Davency's history that every picture was connected.
3. Tokenizer and context manager: check counts against Ollama; compaction keeps pinned items.
4. Prompt compiler in chat (answers and picture edits).
5. All Sides backend: six views, correction of one view, approval, 3D build.
6. Frontend: ALL SIDES workspace, memory panel in chat, context indicator.
7. The seven validation tests from the request, run for real.

Results are added at the end of this file as each milestone is tested.

## 4. What was built

| Component | File | Notes |
|---|---|---|
| LocalProjectDatabase | `backend/app/projectmemory/projectdb.py` | `E:\GodsEye\projects\projects.db` (WAL, synchronous=FULL, one transaction per change); files written to a temp name, flushed and renamed |
| ReferenceImageManager | `projectmemory/refimages.py` | originals copied, sha256, size, read-only; one file per picture per slot |
| ImageVersionManager | `projectmemory/versions.py` | numbered versions, `parent_id` + `sources` (every picture attached to the request), restore, lineage back to the original |
| ProjectMemoryManager | `projectmemory/memory.py` | projects for chats and All Sides; pinned rules; summaries; `project.json` snapshot after every important change; export (zip) and delete |
| ContextWindowManager | `projectmemory/context.py`, `tokens.py` | presets checked against the model limit and VRAM (`routing.fit_ctx`); exact token count with Demon's own tokenizer; compaction to a stored summary |
| PromptContextCompiler | `projectmemory/compiler.py` | chat: memory block + pictures as real `images`; picture edits: `<Picture 1>` the picture to edit, `<Picture 2>` the original, `<Picture 3>` the accepted version |
| ModelConfigurationManager | `projectmemory/modelconfig.py` | real settings only (seed, steps, cfg, megapixels, reference pictures, enhancer); denoise / reference strength / style strength refused with the reason |
| H3 multi-picture input | `comfy._h3_add_pictures` | `images.image_2..5` of `MiniMaxH3ImageConditioning`, each with its own LoadImage and the template's two resize steps |
| ImageApprovalManager | `allsides/approval.py` | statuses, approve all; the approved version is kept apart from the current one |
| MultiViewGenerationService | `allsides/generation.py` | parts list of the original (Demon, thinking on), six views, checks, one automatic redraw of a failed view |
| ImageCorrectionService | `allsides/correction.py` | one view only; **Fix** (keeps the picture's layout) or **Redraw** (from the original + approved views); impact check flags other views |
| Image checks | `allsides/quality.py` | measured: cut off, resolution, sharpness and colour vs the original, proportions between views; Demon: each part visible / occluded / missing |
| MultiViewReconstructionService | `allsides/reconstruction.py` | four approved side views -> Pixal3D multi-view; check that all four were used; outline comparison with all six |
| GenerationQueueManager | `allsides/queue.py` | the existing job queue (order, cancel, retry, pause) |
| AllSidesController | `allsides/controller.py` | the workflow and the API (`/api/allsides/...`) |
| UI | `ThreeD.tsx` (ALL SIDES button), `AllSides.tsx`, `ProjectMemory.tsx` + Memory button and context meter in `Chat.tsx` | |

## 5. Measurements and fixes found while testing

- Token count vs Ollama `prompt_eval_count` (raw prompts, qwen3.8:27b): 18/18, 49/49, 38/38, 59/59, 1632/1632. Chat template: +11 tokens per reply (thinking off), +9 (on), +5 per message. Pictures: one token per 32x32 px + 3 (997x467 -> 468 measured). Tool definitions add a fixed 190 tokens (measured over 6 requests).
- One H3 view drawn from 3 pictures instead of 1 kept the motor housing and grille of the desk fan; the old single-picture back view had invented a black disc.
- The user saw fan blades missing in the side and back views. Cause: Demon's parts list (thinking off) called the blades "hidden" from behind a see-through grille. With thinking on and a rule about see-through parts, it lists "green blade backs visible around the motor housing edges". The back view now shows them.
- The check first treated "Hidden behind the fan blades" as "must be visible" (fixed: anything starting with hidden / not visible). Then Demon called the hidden motor housing "not visible" in a correct front view (fixed: each part is visible, occluded or missing; only missing fails).
- A view left over from a stopped run counted as a checked reference (fixed: a reference must be approved or checked by Demon).
- Auto-pinning took 9 lines of pasted notes as rules (fixed: messages over 800 characters are content, not instructions).
- Every job waited 6.3 s for the storage check walking `E:\GodsEye` (fixed: the folder total is reused for 2 minutes, free disk space is read every time). Project memory now counts towards the storage limit.
- "Fix" with the view itself as `<Picture 1>` kept the left view almost unchanged (blades still a block). "Redraw" from the original + approved views drew the blades as angled fins.

## 6. Validation tests (run on this PC, 19 Nov 2026)

| Test | Result |
|---|---|
| 1. Generate, close the app, reopen, continue | passed: after a full stop (port closed) and start, the project had the same original (sha256), six views, approval, parts list and 24 history entries; a left-view redraw was then queued and finished |
| 2. Correct only the left view | passed: left went v2 -> v3 (parent = v2), 5 pictures sent and confirmed connected in Davency; front, back, right, top and bottom kept the same current version, file hash and approval |
| 3. New prompt after a generation carries the original and latest picture | passed: the second edit sent Picture 1 = the latest result and Picture 2 = the original upload; Davency's own history shows both LoadImage nodes wired to `images.image_1` / `image_2`. A Demon question afterwards got both pictures and described the changes correctly (yellow blades, dark red base) |
| 4. Fill the context and compact | passed: FAST (8K) chat with 5 long notes; at the 4th the request (5,812 tokens) passed 85% of the 6,144 budget, 5 messages were summarised and stored first; Ollama never received more than 5,344 tokens (no truncation); the pinned rule and the original picture stayed; the last answer quoted the rule |
| 5. Restart Ollama and the app | passed: Ollama stopped (port closed) and restarted (0.40.16), backend restarted; All Sides and chat project memory unchanged |
| 6. 3D model from the six approved views | mechanism passed, model quality failed: both builds received exactly the four approved side views (asset ids match the approved versions, `views.given` = back, front, left, right, `views.generated` = none, the four panels are in the model folder) and were compared with all six views. But Pixal3D multi-view made unusable geometry for this desk fan both times: outline match 24% (5,781 triangles, an ellipsoid with wire fragments) and 46% (23,664 triangles, an egg-shaped wire cage). The input panels were clean and evenly framed (every view 931 px tall). Earlier on the same fan: multi-view 58%, single picture 68%, parts assembled 73% |
| 7. Delete a project | passed: images 2, slots 7, events 5, instructions 1, project 1 rows removed, 3 files and the folder removed, 2 asset entries removed, the project returns 404 |

## 7. Honest limits

- Pixal3D multi-view is the only multi-view reconstruction installed, and on the desk fan it failed twice (24% and 46%); its results vary a lot between seeds. The see-through wire guard is the likely cause. The pipeline is right; the model is the weak link. Use the parts route (section 8) for objects like this.
- Top and bottom views cannot go into the reconstruction (Pixal3D takes four posed views); they are used to check it.
- H3 keeps a view's layout firmly: on the desk fan top view, neither Fix nor Redraw moved the brass badge from the back of the base to under the head.
- Demon's impact check can over-flag: after the left-view blade fix it asked to review front and back, which already showed the blades. Flags never change a view.
- Demon judges parts; its answers are an opinion (shown as such). Measured checks (cut off, sharpness, colour, proportions) are measurements.
- Picture tokens are computed from the measured formula, not read from Ollama; text tokens are exact.

## 8. Parts route (All Sides -> separate part meshes)

`allsides/partsroute.py`, button **Build from parts** under the six views. It makes a 3D Reference Studio project from the All Sides
project: the original upload becomes the accepted reference picture and the approved views become its approved views (the same files,
nothing redrawn). The Reference Studio page opens on it; there the parts are found, drawn one by one, built as meshes and assembled,
placed by the approved front and right views. The All Sides page shows the parts project's progress and the assembly's outline match.

Desk fan, 19 Nov 2026 (same six approved views for every row):

| Route | Outline match (six views) | Triangles | Notes |
|---|---|---|---|
| Pixal3D multi-view, build 1 | 24% | 5,781 | ellipsoid with wire fragments |
| Pixal3D multi-view, build 2 | 46% | 23,664 | egg-shaped wire cage |
| One picture (TRELLIS.2 from the original) | 67% | 15,090 | faces 45 degrees off (three-quarter picture) |
| **Parts route: 6 part meshes assembled** | **68%** (front 69, back 69, left 67, right 66, top 70, bottom 68) | 69,866 | faces forward; base, badge, neck, three blades, hub, guard ring recognisable; thin guard wires broken; motor housing a little short |

Part pictures: 6 parts found by Demon. "fan motor" was drawn as an exposed electric motor (copper windings); renamed to "motor housing"
it took two more drawings (the first was cut off at the edge, flagged by the check) before a complete green housing.

## 9. Investigation: "done" Funko model with an empty viewer (19 Nov 2026)

Project `3ad332388d2948f2` (named 24d9d53abc0e422b), model `24d9d53abc0e422b`, job `6e434b5d8a284699`.

| Question | Finding |
|---|---|
| Raw Pixal3D mesh (`source/comfyui_original.glb`) | valid: 656,774 triangles, all finite, 0.31 x 0.20 x 0.63 m, but 923 loose pieces |
| Final `model.glb` | broken: 3 objects; `left_leg` and `right_leg` (~100 vertices each, at head height) and `part_3` with 4,346 vertices that were NaN in Blender and were written to the GLB as one point (size 0) |
| Root cause | QuadriFlow (quad remesh) returned 4,346 non-finite vertices with seed 0 (reproduced by the recovery run: "QuadriFlow (seed 0) gave a broken mesh: 4346 non-finite vertices"); nothing checked the result, and the job was "done" because the triangle count was not zero |
| Viewer | not at fault: it frames the model's real bounding box, which reached from the collapsed point at the origin up to the two fragments, so almost nothing was visible |
| Left / right 0%, front 67% | the old comparison cropped each outline to its own box and stretched it to full height: the stretched fragment matched the front at 67% and the two fragments, seen from the side, landed beside the figure (0%) |
| GPU 27% with "Nothing running" | no God's Eye job was running; at inspection the GPU was idle (0%), Davency's python (PID 8272) held 898 MB of cached models, the rest was the Windows desktop and the browser. The Machine panel now lists the processes using the GPU |

Fixes:
- QuadriFlow result is checked (finite, not collapsed, same size as its input); seeds 0, 1, 2 are tried, then triangle decimation. A Blender crash inside QuadriFlow (`bad_alloc` in `qflow::subdivide_edgeDiff`, seen on a carved mesh) is retried without QuadriFlow.
- The rebuilt mesh and the final parts must be finite, not collapsed and within 15% of the generated size, or nothing is exported.
- Final check before a model is registered or reported done: GLB present, triangles, finite vertices, no collapsed parts, size vs the generated mesh, thumbnail. A failed model keeps its files (marked in report.json) and the job ends as failed.
- Comparison at the model's real size (`refstudio.overlap_framed`): the model's outline inside its whole projected bounding box (from the renderer), side views by height at the bottom centre, top / bottom by width. Verdict PASSED at 60% overall and 45% in every side view, otherwise NEEDS IMPROVEMENT.
- Viewer: Frame model, Reset, Front / Back / Left / Right / Top / Bottom, Wireframe / Solid / Textured, statistics (vertices, triangles, meshes, materials, size, objects, collapsed parts) and the bounding box (`InspectViewer.tsx`).
- Machine panel: processes using the GPU (Windows GPU counters) and a heartbeat for running jobs.

Six views:
- Pixal3D multi-view really takes four posed views (`Pixal3DMultiViewConditioning`: front, left, back, right) and a field of view. God's Eye always sent 20 degrees; MoGe 2 measures about 25 degrees on these H3 views, and that is now sent.
- Six-view carving (`allsides/carving.py`, Blender `run_carve`): all six approved views, top and bottom included, remove generated faces outside their outlines. Measured on the Funko mesh: removed 27% and lowered the match (41% -> 37%), because the generated shape was wrong. Carving is now accepted only when it removes at most 15%.
- Flipping the Funko mesh upside down did not help (43% / 44%): the multi-view shape itself was wrong, not its orientation.
- "Build from the original picture" (TRELLIS.2 on the original, then carving and the six-view comparison): **87%, PASSED** (front 96, back 96, left 86, right 84, top 89, bottom 73), against 41% for Pixal3D multi-view on the same views.

| Funko model | Six-view match | Verdict |
|---|---|---|
| Pixal3D multi-view, as delivered (collapsed) | old method 28%; real geometry 2 fragments | — |
| Pixal3D multi-view, recovered (valid mesh) | 41% | needs improvement |
| Pixal3D multi-view, carved with six views | 37% | needs improvement (carving now rejected at >15%) |
| TRELLIS.2 from the original picture | **87%** | **passed** |

## 10. Character components, materials, quality modes (19 Nov 2026)

Audit of the installed reconstruction backend (checked in Davency and in the model folders):

| Capability | Installed? |
|---|---|
| TRELLIS.2 (image -> shape + texture), Pixal3D single and multi-view (4 posed views) | yes |
| Semantic part segmentation / part-aware generation / amodal part completion (e.g. Hunyuan3D-Part, HoloPart, PartCrafter) | **no** |
| Hunyuan3D 2 (nodes exist), TripoSplat, SAM 3 | nodes only, no model files |
| Tripo / Tencent / Meshy / Rodin part and retopology nodes | paid cloud services: not used (God's Eye is local only) |
| MoGe 2 (depth, field of view) | yes |

Where the "parts" of a single-picture model came from: `process.py` `segment_parts` + `split_parts` cut ONE generated surface into
regions (by material colour and connectivity). They are surface patches, so hiding "hair" shows the hole where the hair region was.
The new part check (`part_isolation`) measures it: `funko_single_picture` = "surface regions of one shell", 0 of 9 parts closed
(hair region: 4,354 open edges).

Complete components with the installed models: the component route. H3 draws every part on its own and complete (a bald head with
ears under the hair, a full hair volume, sleeves without hands, the hands, eyes, eyebrows); TRELLIS.2 builds each picture as its own
closed volume; the parts are placed with the approved front and right views. Parts are cut from the approved 1024 px front view (the
original is 447 px).

Dark jacket: not the texture (base colour luminance 129 vs the reference's 91) but the material: the generator marked 38% of the surface
metallic with a base colour of 83/255. A dark metal reflects almost nothing and renders black. `metal_plausibility` lifts metal texels to
a physically plausible metal reflectance (L' = 0.70 + 0.30 L, blended by the metallic value); non-metals are untouched.

Also new:
- GAME READY only when the checks pass (final check, finite non-collapsed geometry, no non-manifold edges, independent closed parts
  when there are parts, UV / texture checks); otherwise NEEDS IMPROVEMENT with the failed checks.
- Quality modes FAST / HIGH QUALITY / ULTRA PRECISION (default ULTRA): H3 1.0 / 2.4 / 4.0 MP, 2k / 6k / 30k-face meshes, 1K / 2K / 4K
  textures; assemblies share 8k / 24k / 60k faces between parts by their size (adaptive density, min 800 per part).
- Checkpoint: a 3D build records its generated mesh as a checkpoint; Retry of a failed or interrupted build continues from it.
- One progress bar on every page: the running job's real stage, progress value, last message, elapsed time, time since its last update,
  VRAM and RAM, Pause / Resume queue and Cancel. No estimated time (the stage durations vary too much to predict honestly).
- 3D page parts panel: Explode slider, Assemble, Isolate, Show all, and the part check result.

### Funko character as separate complete parts: results (19-20 Nov 2026)

New version `24d9d53abc0e422b_parts_assembled_6` (earlier versions and the original `funko_single_picture` are kept).

- 14 parts, each its own mesh object under one root: bald head, hair, torso (jacket), left sleeve, right sleeve, left hand,
  right hand, belt, left leg, right leg (the boots are the legs on this figure), left eyeball, right eyeball, left eyebrow,
  right eyebrow. Part pictures by H3 from the approved 1024 px front view (correction: they were drawn at 1.0 MP, not 4 MP -
  the part step ignored the quality mode; fixed, new part pictures use it), part meshes by TRELLIS.2, 4K textures,
  60,000 faces shared by size (hair 27,649, head 13,832 ... eyes 800).
- Part check on the authored parts: **14 / 14 independent closed volumes** (0 open, 0 non-manifold edges).
- Six-view outline comparison: **86%, PASSED** (front 86, back 86, left 86, right 87, top 93, bottom 75).
- Unity URP import: passed (LOD Group with 4 levels, convex collider, bounds match Blender, not mirrored, material with textures).
- Blender re-import of the GLB: 14 objects, 1 material, finite, right size.
- In the app: hiding the hair leaves the complete bald head (ears included); hiding the head leaves the complete hair volume;
  Explode moves every part out along its own direction and Assemble restores the exact pose.
- GAME READY: "not fully checked". Every check that ran passed; the UV / texture check is not run on assemblies yet.

Problems found and fixed on the way:
- Parts kept duplicates (sleeves drawn with hands, eyes with eyebrows, legs that already are boots): renamed and redrawn, shoes dropped.
- QuadriFlow failed (NaN) or left open, non-manifold surfaces on thin parts; closing step + closed voxel fallback; a reduction
  that shrinks a part is undone.
- The part check counted GLB UV-seam splits as holes; it now runs on the authored parts.
- Metal colour: lifting every dark metal turned black hair teal and black boots grey; the part's own picture now decides
  (bright -> silver, dark -> glossy black plastic, mixed -> per texel).
- Assembly material came out as "game_material.014" and Unity had no textures; the name is freed first.
- A decorator ended up on the wrong function and broke GET /api/3d/{name}; fixed, with a regression test.
- Demon once missed the bald head in the front view and it was left out; the part's own box (cut from the same picture) is the fallback.

Remaining limitations (honest):
- No locally installed model segments parts or completes hidden part geometry in 3D; completeness comes from H3 drawing each
  part whole, which is an inference (the back of the bald head is what H3 thinks it looks like).
- Small parts are placed by 2D boxes: the left eyeball sits slightly outside the face; the head picture also has painted eyes
  and brows under the separate ones.
- The right sleeve could not be rebuilt within its size check and kept its earlier 49k-triangle version (the model is 160k
  triangles in total); its black stripes still have the first, wrong metal correction.
- The voxel fallback gives closed, uniform quads, not artist edge flow; no facial or deformation loops are made automatically.
- Texture detail is limited by TRELLIS.2's own texture output; 4K bakes do not add detail the generator did not produce.

### Eyes and right sleeve fixed (20 Nov 2026)

New version `24d9d53abc0e422b_parts_assembled_10`.

- Eyes: the left eyeball and eyebrow were not found in the right view, so their depth was guessed and they sat inside the head
  (the generated head is slightly turned: its surface on the figure's left is further forward). Now (1) a left/right pair takes
  the measured depth of its twin, and (2) surface features (eyes, eyebrows, nose, mouth, badges, buttons) are seated on the part
  around them: a ray from the front onto the smallest much larger part that contains them, 35% embedded. Moved: left eyeball
  49 mm, left eyebrow 40 mm, right eyeball 18 mm, right eyebrow 11 mm. Both eyes and both eyebrows now show, symmetric.
  (A first try did nothing: the feature pattern contained two invisible backspace characters from a patch; removed.)
- No double eyes: the bald head picture had painted eyes and brows. New step "edit a part picture" (H3 edit of the part's
  current picture, Demon part check, kept only if it passes): eyes and brows removed, nose and ears kept; new head mesh.
  A redraw asked for a "blank face" drew the whole figure instead; a failed redraw no longer replaces a part's good picture.
- Right sleeve: TRELLIS made it as 391 shell pieces; fragment removal and face reduction shrank it below the size check, so it
  could not be rebuilt. In the closed fallback both steps are now undone when the part gets smaller (reduction tries the budget,
  2x and 4x). Rebuilt: closed, new metal rule (black stripes plastic, silver lifted); 48,956 triangles - every smaller version
  lost the sleeve's shape, so it stays dense (LODs reduce it in engines).
- Result: 14 / 14 closed parts, six-view match 86% PASSED (front 87, back 87, left 86, right 84, top 92, bottom 80),
  Unity URP passed, 146,008 triangles.
- Still rough: the right eyebrow looks thin where it is seated into a curved part of the face; the jacket's texture is patchy
  (baked from a torso TRELLIS made in many fragments).

### "Reconstruction not completing / partial model shown" (19 Nov 2026)

**What really happened to the desk fan.** Reference Studio project "Desk fan all sides (parts)" (51d524b4623c44aa) finished
16:00-16:31: six part meshes, the whole-object mesh, the assembly (6 parts, 69,866 triangles) and its comparison (68%); every
job log ends in done. Afterwards all eight model folders and their library entries were removed with the app's Delete (the only
code path that removes both; it asks for confirmation each time; no Claude session called it and the tests use temp folders).
The time is unknown: the request log only covers the backend run since 21:42 and deletions were not logged. The vintage desk fan
(e6b7113e) and the two All Sides builds (desk_fan_all_sides, desk_fan_all_sides_b) were deleted the same way.

**Why it looked unfinished.**
- The projects were never told: both still listed the models as done, "Built from the parts" said "mesh ready" for every part,
  the 68% score stayed, and the viewer failed with "404: Not Found" (the "partial model").
- The project history wrote "3D model started (part: ...)" when a build was queued and never wrote when it ended; the Task
  Manager wrote "started from a studio page or the Code agent" under every finished studio task. Both read like a status.
- The screenshot attached to the report is byte-identical to the 5:01 PM one (QuadriFlow NaN collapse, fixed then).
- GPU memory in use with nothing running is Davency keeping models loaded (about 21 GB, empty queue), not work.

**Other gaps found and fixed.**
- New builds were made inside the library folder, so an unfinished or failed build could show up as a model (a failed final
  check wrote report.json and the model was listed). Builds now happen in `3d-models/.staging/<task>/<name>`; only after the
  final check passes is report.json written atomically and the folder renamed into the library in one step. Failed or cancelled
  builds move to `3d-models/.failed/<task>/` (kept, never listed as models). The assembly step uses the same promotion and no
  longer registers a model that failed its check.
- A rebuild moved the new files in before checking them, so a failed rebuild replaced a good model. The new mesh is now checked
  in its temporary folder first; on failure the current model is untouched.
- Job records kept no stage, start time, progress or heartbeat, so a restart lost them. They are stored now, and a job cut off
  by a restart says at which stage and last report it stopped.
- Every 3D task has one of the standard states (Queued, Initialising, Loading references, Preparing reconstruction, Generating
  geometry, Extracting mesh, Optimising mesh, Assembling model, Exporting, Validating, Completed, Failed, Cancelled), derived from
  its real stage and message. Quad rebuild and texture bake are one Blender call, shown as Optimising mesh.
- The same reconstruction request (3D build, rebuild, edit, assemble, compare) is refused while an identical one is queued or
  running (HTTP 409 naming the existing task); a job can never be queued twice.
- Davency prompt ids and 3D Engine process ids are recorded on the job that started them. At startup, God's Eye stops its own
  prompts and Blender workers whose job has ended; prompts from ComfyUI's own window and the user's Blender are never touched.
  The Machine bar shows any GPU work without a running task.
- Per-job log: what went in (pictures with sha256, which views go to Pixal3D and which only carve and check), Davency prompts,
  Blender processes, mesh extracted, export re-imported, validation, promotion, registration, completion; on failure the
  traceback and a machine snapshot (GPU, VRAM, RAM, CPU, processes).
- Deletes are logged to `E:\GodsEye\logs\deletions.log` with the projects that used the model, the delete confirmation lists
  them, and a delete is refused while a rebuild or edit of that model is queued or running.
- Projects show a deleted model as "deleted from the 3D library" (never done) with Recover when its generated mesh still exists.
  Recover rebuilds it from that mesh with the same request and name, nothing generated again. For builds from before checkpoints
  existed, the mesh is found as Davency's output whose name carries the time the job logged its submit (2-7 s apart for the desk
  fan; ambiguous matches are refused).
- Library: a strip above the models shows builds in progress (phase, stage, progress, elapsed, last update, task id, Cancel,
  Log) and failed builds (error, Retry, Recover, where the files are kept). The model page shows a banner while a rebuild runs.
- Assembly turn search (20 Nov 2026): when a part fits its box very poorly (above 0.6) within the guessed turn +-15 deg, has no
  left/right twin and a measured depth, turns up to 90 deg are tried; a far turn is taken only if it fits under half as badly.
  The desk fan's motor housing now fits its box exactly (it was 1.19 x 0.92); the Funko keeps all 14 turns (an unguarded search
  turned a boot sideways).

**Recovery of the desk fan.** All 7 builds were rebuilt from Davency's original meshes (no generation; triangles equal or within
2% of the originals) and re-assembled. Six-view match 62%: front 70, back 69, left 66, right 65, top 58, bottom 44. The earlier
68% was measured with the old stretched comparison. The drawn top and bottom views are 34-51% too deep compared with the front
and side views (depth/width 1.23 and 1.39 against 0.92), so no model can match all six; front and sides match within 1% in
proportion. The two All Sides multi-view builds were not rebuilt: their framed view pictures were deleted with them.

**Regression tests (19-20 Nov 2026), all passed:** 1 simple model complete in the viewer; 2 the four approved views reach
Pixal3D (sha256 equal), top and bottom go to carving/checking; 3 progress bar on every page; 4 unfinished builds listed as
processing, never in the library; 5 the final card replaces the processing entry; 6 a broken rebuild ends Failed with the
Blender error, model unchanged, traceback and machine state logged; 7 a restart during generation restores every record with
its stage, times and phase and stops the orphaned Davency prompt; 8 duplicate requests refused (409), no orphaned GPU work.
Progress log: `docs/BUGFIX-PROGRESS.md`. Tests: 127 pass (14 in `tests/test_jobstate.py`).
