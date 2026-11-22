# Why the rock came out with holes (defect report, 22 Nov 2026)

**Model:** `rock_formation`.
- Picture: two views of one stone pillar, side by side, on a grey background.
- Build: single-view, quality mode Ultra, budget Medium (6,000 faces), smoothing Strong.

Every number below was measured. The scripts and raw results are in [evidence/](evidence/).

## Short answer

The holes were made by God's Eye's game-mesh rebuild, not by the 3D generator, the exporter or the viewer. The chain:

1. **The picture showed two views of one object.**
   - The vision check flagged it ("two views shown", single_object false), but the job continued.
   - TRELLIS.2 + Pixal3D built both rocks.
   - It returned each one as a **closed, hollow skin only 0.66 to 0.98 mm thick**: outer and inner wall joined into one closed piece, with almost no volume.
2. **The rebuild started with a voxel remesh** at about size / 220 (5.5 mm here).
   - A voxel 7 times thicker than the wall cannot represent the wall, so the remesh **punched pits through it**.
3. QuadriFlow failed three times on the pitted copy (outline kept 82 to 84%, needs 85%; one seed lost 33.7% of the surface).
4. The fallback **decimated the pitted copy and shrink-wrapped it** onto the original. That folded the surface over itself: **20.1%** of the game mesh's area faces against the generated surface, compared with 0.0 to 2.1% on good builds.
   - The folds read as dark slits, and as see-through "lace" in previews that cull back faces.

## Evidence

Left to right:
1. Generator output (clean).
2. Voxel copy (already pitted).
3. Voxel copy decimated (crumpled).
4. Plus shrink-wrap (crumpled).
5. The generator's mesh decimated directly (clean).

![stages](evidence/rock_stages_source_voxel_decimate_shrinkwrap_direct.png)

### Wall thickness (rays cast inward from 2,000 to 4,000 sampled faces)

| Generated mesh | Signed volume | Wall p10 / p50 / p90 | Walls under 1% of size | Lines crossing the surface 4+ times |
|---|---|---|---|---|
| `rock_formation` (two-view picture) | **0.0009 m³** | **0.63 / 0.75 / 0.97 mm** | **100%** | 213 of 256 |
| `rock_pillar` (same rock, one view) | 0.141 m³ | 266 / 475 / 733 mm | 0% | 1 of 301 |
| `test_simple_chest` | 0.143 m³ | 52 / 440 / 693 mm | 2.3% | 30 of 302 |
| `funko_single_picture` | 0.096 m³ | 12 / 299 / 544 mm | 9.7% | 54 of 271 |

### Topology of the generator's GLB (`topo_rock_src.json`)

- 72,786 open edges, but **0 after merging duplicate vertices**: they are UV seams, not holes.
- 0 non-manifold edges, 0 inconsistently wound edges, 0 degenerate faces.
- After merging: 2 closed pieces (the two rocks), each a skin with about 0.0005 m³ of volume.

### Folding after each fallback step (`fallback_6000.json`; nearest-surface measure against a hollow reference, so the values are inflated)

| Step | Folded share |
|---|---|
| Voxel copy at 5.5 mm | 7.3% |
| Decimated to 12,000 triangles | 7.9% |
| Plus shrink-wrap (the old fallback) | 10.8% |
| Generated mesh decimated directly | 16.2%, but visually clean (see the note below) |

> Against a hollow skin, every direction has a wall facing it, so "folded" cannot be judged reliably. The render above is the deciding evidence. The job now skips the fold gate for hollow skins.

## The ten questions from the brief

1. **Which model generated the mesh?**
   - TRELLIS.2 + Pixal3D, the single-view default (`report.json`: `mode: single-view`).
2. **Does the original output already contain holes?**
   - No. It is closed (0 open edges after merging seams, 0 non-manifold).
   - But it is hollow, with walls under 1 mm, which no later voxel step can survive.
3. **Does GLB / OBJ / FBX conversion cause it?**
   - No. The same damage appears in a Blender-only reproduction before any export.
   - The exported `model.glb` re-imports with the same triangle count (`verify`).
4. **Does Blender import correctly?**
   - Yes. The imported generator mesh renders clean (panel 1).
5. **Does remeshing or decimation destroy surfaces?**
   - Yes, and this was the cause.
   - The voxel remesh pits walls thinner than a voxel.
   - Decimating and shrink-wrapping the pitted copy folds it.
6. **Is the viewer showing back faces wrongly?**
   - No. The material is double-sided, and a plain Blender render with back-face culling off shows the same slits.
   - Previews that cull back faces turned the folds into see-through holes.
7. **Are normals corrupted?**
   - Winding is consistent (0 inconsistent edges; 0 faces flipped by the pre-bake recalculation).
   - The folds are geometric: the surface really doubles back.
8. **Are components disconnected?**
   - The mesh is two closed pieces, one per rock.
   - Not a cause, but a symptom of the two-view picture.
9. **Are triangles missing?**
   - No. The crumpled game mesh had 0 open edges.
   - The "holes" are pits and folds, not gaps.
10. **Is the reconstruction model producing incomplete geometry?**
    - It produced complete but hollow geometry, for a picture that showed one object twice.
    - The same rock cropped to one view came back solid (walls 266 to 733 mm) and rebuilt as clean quads.

## What was changed

| Fix | Where | What it does |
|---|---|---|
| **One subject per picture** | `backend/app/subjects.py`, `jobs.isolate_subject` | When the vision check reports several objects or views, a single-view job looks for clearly separate subjects (BiRefNet mask, else the background colour). If it finds two or more, it builds the largest. The crop is a new upload asset; the original stays. `isolate: "off"` disables it. |
| **Hollow-skin path** | `backend/blender/process.py` `shell_walls` and `run_retopo` | Measures wall thickness. If 50% or more of the sampled walls are under 1% of the model size, the voxel copy, QuadriFlow and shrink-wrap are all skipped. The generated surface is reduced directly (triangles), and a warning in the report says why. |
| **Fold gate** | `backend/blender/fold_check.py`, `jobs.retopo_into` | A rebuilt game mesh whose surface is more than 6% folded against the generated mesh is rejected. The high-poly model is kept, with the reason in its report. Skipped for hollow skins. |
| **Generate only** | `jobs._build_model3d` (`raw_only`) | Keeps the generator's GLB unchanged, so the untouched source can always be inspected. |

## Results after the fix

| Build | Result |
|---|---|
| `rock_formation` rebuilt with the user's settings (Medium, Strong) | Hollow skin detected (walls 0.79 mm). Reduced directly to 12,000 triangles. **No pits or folds** ([render](evidence/rock_game_mesh_after_fix.png); [before](evidence/rock_game_mesh_before_fix.png)) |
| `rock_pillar_game` (one view, defaults) | Solid. QuadriFlow succeeded: 55,484 triangles, folded 0.01% ([preview](evidence/rock_single_view_game_mesh.png)) |
| `rock_pillar_generate_only` | Generator output unchanged, solid |

## Correction in Batch 4 (22 Nov 2026)

The Batch 1 hollow-skin route reduced the skin directly. It looked clean, but the new self-intersection measure (BVH overlap) showed that its two 0.8 mm walls crossed each other: **1,434 crossing triangle pairs, 11.6% of faces**.

The route was changed. The skin is now thickened outward along its normals by 1.5 voxels into a closed shell, then takes the normal voxel and QuadriFlow route, fitted to the thickened shell. The bake still reads the original surface.

| Measure | Rebuild of `rock_formation` (Medium, Strong): Batch 1 | Batch 4 |
|---|---|---|
| Topology | 12,000 triangles | **5,804 quads** (QuadriFlow succeeded) |
| Crossing faces | 11.6% | **0%** |
| Open / non-manifold edges | 0 / 0 | 0 / 0 |
| Surface offset | none | 6.7 mm outward (0.6% of size), reported in the model's warnings |

Batch 4 also sharpened the hollow-skin test. Thin walls alone also describe a fan (blades, grille: 55% thin), so a skin now also needs a closed cavity behind its thin walls: the median share of directions that meet the mesh is 0.96 for the rock, against 0.65–0.69 for the fan; the line is 0.9. Without this, a fan rebuild would have been sent down the skin route.

Backups: `cache\backups\rock_formation_before_thinshell_20261122-200644` and `rock_formation_before_thicken_20261122-213134`.

Still open: see [GODSEYE_PENDING_ISSUES.md](GODSEYE_PENDING_ISSUES.md).
- A hollow skin's game mesh is triangles, with both walls kept.
- A quad rebuild of such a skin needs a solid first. A shell-to-solid prototype failed because the cavity opens at the base: 85% of faces were "visible from outside".
