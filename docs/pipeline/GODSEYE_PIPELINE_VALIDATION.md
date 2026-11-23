# Validation: what is checked, with measured limits

Every check reports a measured value and a limit. There are no invented scores.
- "Gate": a failure blocks or rejects the result.
- "Report": the value is recorded and shown, but does not block.

## In the app now (22 Nov 2026)

| Check | Where | Measures | Limit / rule | Kind |
|---|---|---|---|---|
| Geometry check after generation | `process.py` `run_process` → `report.geometry` | Pieces, fragments, ground slab, size | `failed` verdict stops the build | Gate |
| Subject count in the picture | `subjects.find_subjects` (job stage 0) | Separate foreground regions (BiRefNet mask, or the background colour) | 2 or more subjects, and the vision check reports several objects or views: the largest is built | Gate (automatic fix) |
| Wall thickness of the generated mesh | `process.py` `shell_walls` → `retopo.walls` | Inward ray distance on 2,000 sampled faces | 50% or more of walls under 1% of the model size = hollow skin: no voxel or quad rebuild | Gate (route change) |
| QuadriFlow result | `process.py` `run_retopo` | Outline kept (front, side, top); surface lost; size kept | Outline at least 85%; surface lost at most 3%; size within 10% | Gate (next attempt or fallback) |
| Folded surface of the game mesh | `blender/fold_check.py` via `jobs.retopo_into` | Area share of game-mesh faces whose normal opposes the nearest generated surface | Over 6% = game mesh rejected, high poly kept. Skipped for hollow skins | Gate |
| Closed game mesh | `close_game_mesh`, `part_isolation` | Open and non-manifold edges, fragments | Must be 0, or a voxel rebuild runs (not for hollow skins) | Gate |
| Final check | `jobs.final_check` | Non-finite vertices, collapsed parts, size vs the generated mesh (15%), thumbnail | Any problem = not registered | Gate |
| GLB re-import | `blender.verify` | Triangles, vertices, health | Zero triangles = failure | Gate |
| Render comparison | `jobs.compare_render` (Demon vision) | Shape and colour 1 to 10, plus listed differences | None: the score is the model's opinion, shown as such | Report (AI) |
| Unity import | `unityverify.py` | Headless Unity import of the package | Errors fail the hand-off | Gate (hand-off) |

## Pipeline stage checks (Batch 2, `backend/app/pipeline/validators.py`)

Each check is stored in `validations.checks` as name, measured value, limit, passed, gate.

**Reference picture**

| Check | Limit | Gate |
|---|---|---|
| Files unchanged (SHA-256) | All match | Yes |
| Format | PNG, JPEG or WebP | Yes |
| Shortest side | At least 256 px (Tripo API) | Yes |
| Shortest side, recommended | At least 512 px (Tripo product docs) | No: reported |
| Separate subjects | Exactly 1 (BiRefNet mask, or the background colour) | Yes |

**Multi-view reference sets** (Batch 3)
- Every picture check above runs for each view.
- Then these checks are reported, not blocking, so they warn before generation:

| Check | Limit |
|---|---|
| Subject height of left, back and right against the front | 0.75 to 1.25 |
| Background colour against the front (summed RGB difference) | 60 or less |
| Subject mean brightness against the front | 40 or less |
| Views a multi-view model receives | Front plus at least one side; top and bottom are stored only, because no installed model takes them |

**Mesh** (measured by `backend/blender/inspect_mesh.py` after merging seam duplicates; 8 s on a 700k-triangle mesh)

| Check | Limit | Gate |
|---|---|---|
| Files unchanged (SHA-256) | All match | Yes |
| Triangles | More than 0 | Yes |
| Non-finite vertices | 0 | Yes |
| Size | Every side more than 0 | Yes |
| Hollow skin (walls under 1% of size) | Under 50% | Yes |
| Open edges | 0 | Only for the 3D-print target |
| Non-manifold edges | 0 | Only for the 3D-print target |
| Inconsistent winding, degenerate faces, components (and how many are closed), signed volume | — | No: reported |

## Batch 4 measures and gates

| Check | Measure | Limit | Gate | How the limit was set |
|---|---|---|---|---|
| Self-intersections | Triangle pairs that cross without sharing a vertex (BVH overlap of the mesh with itself), as a share of faces | At most 5% | Yes | Crumpled meshes 11.5–11.6%. Good meshes: chest 0%, pillar 0.04%, Funko 0.99%, assembled fan 1.85% |
| Hollow skin | 50% or more of sampled walls under 1% of the size, **and** median cavity enclosure at least 0.9 (share of 26 directions next to a thin wall that meet the mesh) | Not a skin | Yes | Rock skin: enclosure 0.962. Fan: 0.69 (raw) and 0.65 (game). Solid models: thin walls 0–10% |

**Repair comparison** (`validators.repair_checks`, added to every repaired version). A failure means the repair is never made current: the input stays current, which is the rollback.

| Check | Limit |
|---|---|
| Open edges | No more than before |
| Non-manifold edges | No more than before |
| Self-intersection share | No more than before + 0.001 |
| Largest side change | Within 3% of the size (plus 2.2× the thickening, for a skin) |
| Surface moved (p95, sampled result vertices to the input surface) | Within 1% of the size (skin: 1.2× the thickening + 0.5%) |
| At least one measured improvement | — |

**Repair plan** (`validators.repair_plan`), decided from the inspection numbers, never by a language model:

| Measurement | Operation |
|---|---|
| Degenerate faces | `remove_degenerate` |
| Non-manifold edges | `fix_non_manifold` |
| Pieces under 1% of the faces | `remove_fragments` |
| Open edges | `fill_holes`, holes of 64 edges or fewer (`quick_cap` for the print target) |
| Inconsistent winding | `fix_normals` |
| Hollow skin | `thicken_skin` |

`merge_seams` comes first whenever anything is planned. Crumpled surfaces that are not skins are reported as not deterministically repairable.

## Parts versions (Batch 5, `validators.parts_checks`)

| Check | Limit | Gate |
|---|---|---|
| Parts | 1 or more | Yes |
| Surface kept: parts' area without caps against the input's area | Within 0.1% | Yes |
| Every part has faces | — | Yes |
| Per part: closed volume (0 open, 0 non-manifold edges, measured after welding the part's own seams) | Closed | No: reported |
| Per part: cap share | Over 25% flagged "mostly cap": a patch of another part's skin whose hidden surface was never generated | No: reported |

The assembly inspection merges seam duplicates **within each object only**. Welding across parts fused neighbouring caps into 955 false non-manifold edges.

## Retopo and UV versions (Batch 6)

| Check | Limit | Gate |
|---|---|---|
| Retopo: outline kept, worst of front, side and top, worst part | At least 0.85 | Yes |
| Retopo: surface lost (source points farther than 2.5 voxels) | At most 0.03 | Yes |
| Retopo: spikes outside the source bounds | At most 0.002 | Yes |
| Retopo: faces against the budget | At most 1.3× | Yes |
| Retopo: size kept (largest side change) | At most 3% | Yes |
| Retopo: quad share when quads were asked for | At least 0.9 | No: reported |
| UV: geometry unchanged by the unwrap | — | Yes |
| UV: UVs outside 0..1 | At most 0.1% | Yes |
| UV: overlapping area | At most 1% | Yes |
| UV: coverage | At least 0.5 recommended | No: reported |
| UV: area stretch p95 | At most 2 | No: reported |
| UV: density spread | At most 2 | No: reported |

**Measured live:**

| Mesh | Retopo | UV |
|---|---|---|
| Repaired rock | 5,379 quads, outline 98.8%, lost 0.04% | 151 islands, coverage 69%, overlap 0, stretch p95 1.12 |
| Fan parts | 6,649 faces, outline min 92.9%, lost 1.8%, size change 0.27% | 1,586 islands, coverage 35%, overlap 0.07% |

## Texture versions (Batch 7, `validators.texture_checks`)

| Check | Limit | Gate |
|---|---|---|
| Files unchanged since stored (SHA-256) | All match | Yes |
| Geometry and UVs unchanged by texturing (positions and UVs compared array for array; region edits: vertex count, face count, size, area) | Unchanged | Yes |
| Base colour map present | Present | Yes |
| Colour left unbaked: share of the used texels left black | At most 0.02 | Yes; "not measured" fails |
| Invalid normal-map texels (when a normal map was made) | At most 0.02 | Yes; "not measured" fails |
| PBR channels (map, or the constant the source had) | — | No: reported |
| Colour jump across UV seams (mean / p95, sampled on a welded copy) | Mean at most 0.05 | No: reported |
| Texture size | — | No: reported |
| Source aligned to the mesh by bounds | — | No: reported |

A surface painted pure black also counts as "unbaked": the check cannot tell the two apart.

The colour and normal checks run at the map's own resolution, over the UV coverage at that resolution. A 512 px copy of the fan's 4096 px normal map showed 3.81% invalid texels; at full resolution it was 0.19%. The copy blended 1,586 small islands with the empty background around them.

**Measured live:**

| Mesh | Unbaked colour | Invalid normal texels | Seam jump (mean / p95) |
|---|---|---|---|
| Rock, 4096 px | 0.0% | 0.29% | 0.009 / 0.028 |
| Fan, 4096 px | 0.46% | 0.18% | 0.015 / 0.044 |

## Rig and animation versions (Batch 8)

| Check | Limit | Gate |
|---|---|---|
| Rig: mesh unchanged at rest (auto rig: largest vertex move) / same mesh as the approved geometry (imported: triangles, size within 1%) | Unchanged | Yes |
| Rig: joint deformation test, poses passed / run (arm raise, elbow, knee, leg raise, spine twist, head turn) | At least 5 run, all passed | Yes |
| Rig: skin covers every vertex | At least 0.999 | Yes |
| Rig: vertices with more than 4 influences | 0 | Yes |
| Rig: weights not normalised | 0 | Yes |
| Rig: bones a retarget needs (hips, both thighs, shins, upper arms, forearms) | All recognised | Yes |
| Rig: largest volume change in a test pose, bones, rest pose, nearest-bone share | — | No: reported |
| Animation: same mesh as the rig | Unchanged | Yes |
| Animation: frames / bones that move | At least 2 / at least 3 | Yes |
| Animation: edges stretched over 2× at the worst sampled frame | At most 0.2% | Yes |
| Animation: edges squashed under 0.35× at the worst sampled frame | At most 0.4% | Yes |
| Animation: lowest point below the floor | At most 2% of the height | Yes |
| Animation: length, root travel, feet off the floor | — | No: reported |

Each deformation pose fails on more than 0.2% of edges stretched over 2×, more than 0.4% squashed under 0.35×, more than 20 unweighted vertices moving, or more than 20 vertices weighted to a bone far away. These limits come from the Anim Studio, where they were set on Mesh2Motion's human: the good rig passes 6 of 6, and the deliberately broken one fails 3 of 6. The animation limits reuse the same stretch and squash thresholds, as first values.

## Export versions (Batch 9, Test G)

| Check | Limit | Gate |
|---|---|---|
| Each format written | No exporter error | Yes |
| Each format read back matches the asset: triangles equal; size within 1% (STL is read back from millimetres); as far as the format carries them, materials not fewer, texture maps not fewer (GLB, glTF, USD, .blend) or at least one (FBX, OBJ), the same bones by name, skinned meshes not fewer, the same number of clips with frame counts within 1 | Same | Yes |
| Texture maps where the format has no slot for the packed ORM map (FBX, OBJ) | — | No: reported (2/3) |
| Engine package and its headless import check (Unity: package imported, URP/HDRP material with its maps, LOD Group, colliders; Unreal: mesh, LODs, collision, size, material) | Passed | Yes |
| At least one file exported | — | Yes |

What each format carries (`validators.CARRIES`):

| Format | Materials | Maps | Skeleton | Clips |
|---|---|---|---|---|
| GLB / glTF / USD / .blend | yes | all | yes | yes |
| FBX | yes | base colour and normal | yes | yes |
| OBJ | yes | base colour and normal | no | no |
| STL | no | no | no | no |

## Reference comparison and colour source (Batch 10)

| Check | Limit | Gate |
|---|---|---|
| Texture: colour source (the model's own colours, or the reference projected) | Not "none" | Yes |
| Reference comparison: outline match per view (IoU at real size) | At least 0.45 (All Sides per-view pass) | No: reported |
| Reference comparison: outline match, mean of the views | At least 60% | No: reported |
| Reference comparison: colour difference, median of the views (CIE76 ΔE, flat render against the picture) | At most 20 (10 = a clear difference) | No: reported |

On good matches the colour ΔE is about 3–4 (the ranger's front and back), because the pictures are lit and the renders are flat. The regression's verdicts use 0.60 outline for A and 0.45 per view for B, and ΔE ≤ 20.

## How the fold limit was set (measured 22 Nov 2026)

| Game mesh | Folded share |
|---|---|
| `test_simple_chest` | 0.0% |
| `rock_pillar_game` | 0.0% |
| `test_restart_chest` | 0.5% |
| `desk_fan_all_sides_parts` | 0.8% |
| `funko_single_picture` | 2.1% |
| `rock_pillar_game` with a 15% region turned inside out (synthetic) | **16.4%** |
| `rock_formation` before the fix (hollow reference, see note) | 20.1% |

Note: against a hollow skin, every direction has a wall, so this measure cannot judge it. The job skips the gate for skins.

Two alternatives were tried and dropped:
- A per-edge crease measure (neighbouring normals meeting at more than 120°) read 0% on the crumpled rock, so it cannot detect this defect.
- A "same-facing surface nearby" refinement read near 0% everywhere, including the crumpled skin.

## How the hollow-skin limit was set

Walls under 1% of the model size:

| Generated mesh | Share of thin walls |
|---|---|
| `rock_formation` | 100% (99.9% in the job) |
| `funko_single_picture` | 9.7% |
| `test_simple_chest` | 2.3% |
| `rock_pillar` | 0% |

The limit is 50%.

## Planned (Batch 4 and later)

Per-version inspection report with:
- boundary, non-manifold and duplicate counts;
- degenerate faces; inconsistent winding;
- components with their volumes; self-intersections (BVH overlap);
- silhouette difference against the source and the reference views;
- polygon distribution;
- UV overlap and stretch (Batch 6);
- texture map sizes and validity (Batch 7);
- export round-trip compare (Batch 9).

Watertightness is required only for the 3D-print target. For game assets, unintended gaps are checked instead (open edges not on a declared open part).
