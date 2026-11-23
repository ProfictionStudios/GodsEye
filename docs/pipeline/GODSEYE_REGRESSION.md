# Regression A to G (Batch 10, 23 Nov 2026)

The brief's acceptance tests (PART 10), run on this PC through the running backend's API by `backend/scripts/pipeline_regression.py`.

- **Every step is a real stage run.** The pictures come from MiniMax H3, the meshes from the installed generators, and the engine checks from headless Unity 6000.6 and Unreal 5.8.
- **Approvals:** the runner approves a version only when every gate passed. It stands in for the user as the test operator, and each such approval is labelled "regression".
- **Evidence:** every measured value, project id and run id is in [evidence/regression_2026-11-23.json](evidence/regression_2026-11-23.json).

To run it again: `cd backend; .venv\Scripts\python.exe scripts\pipeline_regression.py A B C D E F G`. D, E and F use test A's asset; G uses A's and B's exports.

## Verdict

| Test | Result | Project |
|---|---|---|
| A. Static object | **Pass** (9 of 9) | "Bedside table (Test A)" `903adb7dafd4402b` |
| B. Character | **Not passed**: 5 pass, 1 partial, 1 fail, 2 not available | "Ranger (Test B)" `ee18d3aa476244ce` |
| C. Existing defective mesh | **Pass** (6 of 6) | "Defective rock (Test C)" `3ed3b67dc8194d2c` |
| D. Resume | **Pass** (4 of 4) | test A's asset |
| E. Texture-only regeneration | **Pass** (3 of 3) | test A's asset |
| F. Provider switch | **Pass** (5 of 5) | test A's asset |
| G. Export validation | **Pass** (9 of 9) | test A's and B's exports |

**Batch 10 is not complete:** test B does not pass. What is missing is in [GODSEYE_PENDING_ISSUES.md](GODSEYE_PENDING_ISSUES.md), issues 51–55.

## A. Static object: a bedside table

1. A MiniMax H3 product picture was stored as the reference.
2. HD mesh: TRELLIS.2 + Pixal3D, in 488 s.
3. Inspection found 8 open edges and 4 non-manifold edges. The repair plan from those measurements was merge seams, fix non-manifold and fill holes, and the repair passed.
4. Retopology: 5,738 quads, in 49 s.
5. UVs: 85% of the texture used, no overlap.
6. Texture: 2048 px, nothing unbaked.
7. Compared with the reference, then exported as GLB, FBX, OBJ, STL and USD with a Unity HDRP package.

| Item | Verdict | Measured |
|---|---|---|
| Geometry resembles the references | Pass | Front outline 90.9% (IoU at real size); colour ΔE 12.0 |
| No unintended holes | Pass | 0 open edges, no hollow skin (game mesh) |
| No missing regions | Pass | Outline kept 99.4% against the HD mesh; 0.19% of the surface lost |
| No disconnected fragments | Pass | 1 connected piece |
| Correct proportions | Pass | Width/height 1.26 against the picture's 1.346 (6.4%) |
| Valid mesh | Pass | All 11 retopo gates; self-intersections 0 |
| Correct UVs | Pass | Overlap 0, nothing outside 0..1 |
| Complete textures | Pass | Unbaked 0%, invalid normals 0%, mesh and UVs unchanged |
| Correct export | Pass | 5 formats read back the same; Unity HDRP package checked in headless Unity 6000.6.4: HDRP Lit material with its maps, 4-level LOD Group (11,476 / 5,738 / 2,868 / 1,376 triangles), 1 collider |

## B. Character: a ranger from consistent references

1. A MiniMax H3 front picture in a T-pose. Left, back and right were drawn by H3 from it with the multi-view prompts.
2. All four were stored as one multi-view reference. Subject height was within 1% between the views.
3. Hunyuan3D 2.0 multi-view built the mesh in 139 s.
4. The pipeline then ran retopology (22,549 triangles as quads), UVs, texture, the rig (6/6 poses), a MoMask walk and the export.

| Item | Verdict | Measured |
|---|---|---|
| Body completeness | Pass | Outline 90.3 / 85.1 / 91.9 / 88.2% (front, left, back, right), mean 89%; the rig check finds a biped with its legs apart |
| Head completeness | Pass | Neck found; front outline 90.3% |
| Hair as a separate component where requested | Not available | No semantic segmentation, and the spec has no "hair separate" request (issue #24) |
| Eyes and eyebrows as independent geometry where requested | Not available | The generators make one surface; no part model separates them (issue #24) |
| Hands and limbs intact | Pass | Arm spans 0.656 / 0.648 m; 6/6 deformation poses |
| Correct segmentation | **Fail** | On the HD mesh: 5.5% self-intersecting faces (limit 5%), all parts open. On the closed game mesh: 7.1%, 7 of 9 parts open, the head stays in the torso, both arms are one part. Both kept as failed versions |
| Valid rig | Pass | Every gate: mesh unchanged, 6/6, skin 100%, ≤ 4 influences, retarget bones found |
| Working joint deformation | Pass | 6/6 poses; the walk: 22 bones move, stretch 0.17%, squash 0.06% |
| Texture consistency | **Partial** | See below |

**Texture consistency, step by step** (all attempts are kept in the evidence):
1. **ΔE 35 in every view (fail).** Hunyuan3D 2.0 multi-view builds shape only. The texture stage baked the uncoloured mesh "with its own colours", which is grey, and every map check passed. This was a real gap.
2. **Fix 1:** a new colour source "auto" (the default) projects every approved reference view onto a shape-only mesh. A new gate fails a texture with no colour source.
3. **Result 1: front 3.9, back 4.1, left 27.2, right 25.8 (fail).** The side views were placed by bounding box, and the hand drawn reaching forward widened the picture's box.
4. **Fix 2:** each view is now scaled by height and aligned on the legs-and-torso band. Its mask gets interior holes filled, is eroded at the outline, and vertices no picture shows borrow the nearest shown vertex's colour.
5. **Result 2: front 3.8, back 3.9, right 6.9, left 13.5; median 6.9 (pass on the measured rule).**
6. **Visual review: partial.** The front render still has light patches on the right half of the cape. The HD source has 34,049 non-manifold edges (a double-layered cape), and the bake takes the wrong layer there (issue #53).

### B after the fixes (same day)

| Item | Before | After |
|---|---|---|
| Correct segmentation | Fail (volume watershed: parts crossing 5.5–7.1%, 7 of 9 open, head inside the torso) | **Partial.** The new character segmentation (`segment_body`, granularity "character") cuts along the skeleton: head, torso, left/right arm, left/right leg. Every gate passed (run `3110556ba7374afe`, crossings 4.46%); 5 of 6 parts are closed volumes, and the right arm has 1 non-manifold edge |
| Texture consistency | Partial | **Partial, cause found.** The "cape patches" are **holes through the game mesh**, not texture: on a red background they show red. Retopology turned the cape (in the HD mesh, a tangle with 34,049 non-manifold edges) into a closed surface with tunnels: 0 open edges and 97.8% outline, so no check saw it |
| Mesh intact after retopology | not measured | **Fail.** New measure and gate: see-through holes (worst view) ≤ 0.3%, plus a triangle fallback when quads open holes. This ranger: 0.35% at 12,000 quads, 0.54% at 24,000, 0.36% at 40,000, 0.9% as triangles. A repair first was rolled back (15,044 open edges). The gate now refuses the damaged mesh instead of passing it |

**Test B is still not passed.** The ranger's generated cape cannot yet be made into a game mesh without holes. Hair, eyes and eyebrows as separate parts are still not available.

## C. Existing defective mesh: the hollow-skin rock (`rock_formation`, the generator's source)

| Item | Verdict | Measured |
|---|---|---|
| Defects are detected | Pass | Hollow skin (enclosure 0.962, every wall under 1% of the size); the HD gate failed on it |
| Original mesh is preserved | Pass | Same SHA-256 before and after both repairs; intact |
| Correct repair method is selected | Pass | The plan from the measurements: merge seams, then thicken skin |
| Repair results are measured | Pass | Not a skin, 0 open edges, 0 non-manifold edges, size and surface checks |
| Failed repair triggers an appropriate fallback | Pass | "Merge seams" alone: still a skin, no improvement, so RETRY_REQUIRED: "the input stays the current mesh (nothing was replaced)" |
| No texture generation starts before approval | Pass | Texture run BLOCKED: "no approved geometry yet; no approved uv yet" |

The HD stage's reference gate was overridden for this test, because an existing mesh has no reference picture. The override is recorded on the run.

## D. Resume (God's Eye stopped mid-job)

A retopology job was running (run `588f42def80242d7`) when the backend was stopped and started again.

| Item | Verdict | Measured |
|---|---|---|
| The interrupted stage is settled, not left running or marked done | Pass | FAILED → RETRY_REQUIRED: "God's Eye restarted before this job finished… Run it again" |
| Actual files remain | Pass | All 11 versions intact, every SHA-256 the same |
| Stage states and approved outputs remain | Pass | The current reference, geometry, UVs and texture are the same as before |
| The same asset resumes | Pass | Retry (attempt 2) finished: WAITING_FOR_USER |

The first attempt of this test hung in the runner, not in God's Eye: the runner waited on a pipe that the restarted backend inherited. The runner was fixed and the test run again. The backend's own state was correct both times.

## E. Texture-only regeneration

1. A real MiniMax H3 region edit, "a carved floral pattern" (798,776 texels).
2. A new bake with colours from the picture.

| Item | Verdict | Measured |
|---|---|---|
| Approved geometry unchanged | Pass | Same file hashes, current, not stale |
| UV data unchanged (no UV change requested) | Pass | Same file hashes, current, not stale |
| The texture changes were made | Pass | Region-edit version and the new bake; the new bake is current |

## F. Provider switch

The HD mesh was first made by `local_hd` (TRELLIS.2 + Pixal3D). The next HD operation was switched to `library_import`.

| Item | Verdict | Measured |
|---|---|---|
| Generate with one provider, switch for the next operation | Pass | A new hd_mesh version from `library_import` (not approved) |
| Project memory intact | Pass | All 109 earlier events kept (119 after) |
| Source assets intact | Pass | The reference's hashes are unchanged |
| Approved outputs intact | Pass | Every earlier version has the same hashes; the current versions are unchanged |
| A provider that cannot run is refused, never replaced | Pass | `tripo_hd` and `tripo_texture` BLOCKED: "… cannot run: the Tripo provider is switched off … (no other provider is used without your choice)" |

## G. Export validation

Each file was imported again and compared with the asset: dimensions, geometry, materials, maps, hierarchy, skeleton and animations, as far as the format carries them.

| Export | Verdict | Measured |
|---|---|---|
| A: GLB, USD | Pass | 11,476 triangles, 0.874 × 0.808 × 0.694 m, 1 material, 3/3 maps |
| A: FBX, OBJ | Pass | The same; 2/3 maps (no slot for the packed ORM map; reported) |
| A: STL | Pass | Same triangles and size (read back from millimetres) |
| A: Unity HDRP package | Pass | Headless Unity: material, maps, LOD Group, collider |
| B: GLB, FBX, USD | Pass | 22,549 triangles, 1.891 × 0.454 × 1.969 m, 22 bones (same names), 1 skinned mesh, the walk clip, 2/2 maps |

## Added in Batch 10 to make these tests measurable

- **Reference comparison** (`pipeline/compare.py`, `POST /api/pipeline/versions/{vid}/compare`, a "Compare with the reference" button on mesh and texture versions):
  - for each view of the approved reference, the model's outline at real size against the BiRefNet cut-out (the All Sides measure);
  - its flat colours against the picture (ΔE);
  - width/height against the picture.
  - Reported, never a gate.
- **Texture colour source:**
  - "auto" (default): the model's own texture, vertex colours or material colours, else the reference views projected, else the picture;
  - a new gate fails a texture with no colour source;
  - the multi-view projection is fixed: height scale, torso-band alignment, filled and eroded masks, nearest-shown fallback.
- **Silhouette colour renders** now show the base colour, not whichever map node is active (the same fix as Batch 7's side renders).
- **The runner itself:** `backend/scripts/pipeline_regression.py`.
