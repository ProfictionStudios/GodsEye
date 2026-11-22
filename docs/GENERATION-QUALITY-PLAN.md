# 3D generation quality: root-cause audit and fixes (started 21 Nov 2026)

This is the user's request "FIX 3D MODEL GENERATION QUALITY (CRITICAL)", tested on the desk fan and the stylised character (Funko). It is worked milestone by milestone; each one is logged here when done, so a run cut off by a usage limit resumes from here.

Sheets (reference + front / three-quarter / wireframe of each route): `E:\GodsEye\benchmarks\quality_audit\fan_sheet.png`, `char_sheet.png`.

## M1: Audit (done 21 Nov 2026)

Everything is measured on the same references:
- Desk fan: All Sides project `7fc723ef`, Reference Studio `51d524b4`.
- Funko: All Sides project `3ad33238`, Reference Studio `c0e9af5e`.

Six-view outline match:

| Route | Desk fan | Funko | What it looks like |
|---|---|---|---|
| Parts route: each component generated alone from a cropped picture, then assembled | 62–65% | 86–88% | **Fan: motor housing and grille misplaced** (user's screenshot). Funko: crumpled jacket, separated legs, hair tint |
| One picture → TRELLIS.2 + Pixal3D, whole object | 67% | 87% | Recognisable structure, but the fan was **built facing 45° sideways** |
| Four approved views → Hunyuan3D 2.0 mv, whole object | 63% | **91%** | Funko right in proportions, parts and colours. Fan right in parts and placement, but **grille wires fragmented** |
| Four views → Pixal3D multi-view | 45–46% | 41% | Wrong shapes |

### Root causes, in order of impact

1. **RC1: the parts route builds unrelated meshes and combines them** (`refstudio.py` part builds + `blender.assemble`).
   - Each component is generated alone from a cropped picture, in its own frame.
   - Assembly then guesses a separate turn for each part (fan: base 60°, neck 30°, motor −15°, blades 60°, grille 45°, hub 30°).
   - Each part is stretched non-uniformly to a 2D box (e.g. 0.59 × 0.67 × 0.53).
   - The parts therefore share neither one orientation nor one set of proportions, and attachment points are guessed. This is the screenshot's failure. Tuning the assembly cannot fix it.
   - **Fix (M3):** generate the whole object first (the best-measured route), then split *that* mesh into the named components. Every component then keeps the exact scale, orientation and attachment it has in the whole object.
2. **RC2: thin structures are lost.**
   - The grille wires and blade edges disappear in three places:
     - (a) Hunyuan's surface extraction resolution (`VAEDecodeHunyuan3D` octree 256);
     - (b) the rebuild's watertight voxel base (`size/220`, 8.9 mm on a 1.97 m Hunyuan-scale model, coarser than the wires);
     - (c) QuadriFlow, now rejected by the 20 Nov shape guards, which fall back to triangles.
   - **Fix (M2):** raise the extraction resolution, measure the gain, and size the rebuild's voxel base from the thinnest parts instead of a fixed share of the size.
3. **RC3: models are not turned to face the front.**
   - TRELLIS builds in the picture's camera frame. The comparison already finds the turn (the fan's 45°), but the model files keep the wrong facing, so the "front" preview, the exports and any engine import all face sideways.
   - **Fix:** apply the measured turn to the model.
4. **RC4: validation can be fooled.**
   - The quality check uses the six-view *outline* plus Demon looking at the *front* preview only.
   - The broken parts assembly still scores 64%, because misplaced parts inside the silhouette and wrong colours don't change the outline, and the front preview hides the defects.
   - **Fix (M4):**
     - keep technical mesh checks separate from visual checks;
     - add a per-view colour-fidelity measurement, using the same pixel rules on the reference and on a flat render;
     - have Demon judge several angles instead of the front only.
5. **Textures (fixed earlier today, measured).**
   - The base-colour bake blackened metal (fixed: EMIT bake), and the previews were 35% too dark (fixed).
   - Hunyuan's view projection matches the views within 1.5%.
   - Remaining limit: per-part generations carry the generator's own tints (parts-route Funko hair, a dark teal). That goes away with RC1's fix, because the components share the whole object's texture.

## M2: Thin parts and extraction detail (done 21 Nov 2026)
Desk fan, the four approved views, Hunyuan3D 2.0 multi-view. Four-view outline match of the raw generated mesh (benchmark method).

| Setting | Outline | Time | Peak VRAM | Triangles |
|---|---|---|---|---|
| extraction octree 256 (default) | 73% | 52 s | 6.8 GB | 0.60 M |
| octree 384 | 73% | 87 s | 7.1 GB | 1.30 M |
| octree 512 | 73% | 185 s | 8.3 GB | 2.29 M |
| latent 3072 tokens / 20 steps (default), seeds 1234, 7, 99 | 73%, 73%, 73% | 52 s | | |
| latent 4096 / 30, the same seeds | 76%, 73%, 72% | 64 s | | |
| latent 6144 / 30, seed 1234 | 72% | 77 s | | |

Stage loss (same four views): desk fan, raw generated mesh 73% → finished game mesh 70%; Funko 91% → 92%.

**Conclusions**
- **The grille wires are limited by Hunyuan3D's generated shape**, not by the mesh extraction (the wireframes look identical at 256 / 384 / 512) and not by the latent size or step count (differences are within seed noise). Defaults stay.
- God's Eye's own rebuild now costs about 3 points on the fan and none on the Funko (the 20 Nov shape guards).
- Going further needs a different generator. That is a download decision for the user; see M7.
- Files: `quality_audit/m2_octree/` (octree runs and the latent runs; the latent script wrote there too) and `m2_stage_loss/`.

## M3: Whole object first, then components (code done 22 Nov 2026)

**What replaces what.** Instead of generating each component on its own and assembling, the whole object is built from the approved views (Hunyuan3D 2.0 multi-view, the best measured route). That one mesh is then cut into the project's named components:
- `app/components.py`;
- `process.py regroup_components` / `_component_votes`, run as a model edit (undoable, history kept);
- job kind `components3d`;
- `POST /api/3d/{name}/components`;
- automatic after an All Sides build from approved views when the project has a component list (`allsides/controller.py`).

**How a face is assigned.**
- BiRefNet gives the object's outline in each approved view, and Demon gives a box and a main colour per component.
- The views combine into one **3D box** per component: front/back give width and height, left/right give depth. 2D boxes alone could not separate parts that sit inside each other: the motor behind the hub, the blades inside the grille.
- Each face goes to the smallest box that contains it, measured by linear size so that colour can still decide, weighted by how well **its own texture colour** matches the component's colour. That is what separates the silver grille from the green blades that the generator fused at the same depth.
- **Left/right pairs** are split at the model's centre plane; the model faces −Y, so its own left is +X. Demon's boxes did not reliably tell a figure's left arm from its right.
- Whole colour regions go to one component when ≥ 70% of their faces agree, so boundaries follow material edges. Borders are smoothed, and specks merge into their neighbour.

**Measured on copies** (`quality_audit/m3/`, part sheets `m3_both.png`):
- **Desk fan:** all 6 components found and placed right: grille, three blades, hub at the front, motor housing behind, neck, base.
- **Funko:** hair, head, torso, belt, both arms, and both legs on their correct sides.
  - Eyes and eyebrows are painted on the head, not separate geometry, so they are reported as such.
  - Hands are not reliable: Demon's boxes for them were wrong.

**Tests:** `tests/test_components.py`. A box on a box, one mesh, must split exactly at z = 1.0. 130 tests pass.

## M4: Validation that can't be fooled by an outline (done 22 Nov 2026)
- **Colour fidelity** (`app/fidelity.py`, part of the All Sides six-view comparison):
  - The 3D Engine renders the model's own texture colours flat, from exactly the comparison's six cameras.
  - Each view is compared with its view picture over the pixels where both show the object, as CIE76 ΔE: about 2–3 is barely visible, 10 a clear difference, 25+ a different colour.
  - Reported separately from the outline. Test: `tests/test_fidelity.py`. The first version wrapped PIL's offset-stored Lab channels and reported ~250 on near-neutral colours; caught by testing with known colours, and fixed.
- **Demon's visual judgement** now sees the front **and** a three-quarter render. With the front only, the misassembled parts fan looked right.
- Technical checks stay separate: mesh validity, closed parts, final check.

## M3b: Closing the cuts (22 Nov 2026, partly done)
- **Weld before splitting.** Components cut from one surface are open where they join. Capping the duplicate seams between former colour regions built walls inside a part (1,941 non-manifold edges on the figure). The joined mesh is now welded before splitting.
- **Cap simple loops only, after splitting pinch vertices.**
- **Result:**

  | Model | Non-manifold edges | Open edges | Closed volumes |
  |---|---|---|---|
  | Desk fan | 1,330 → 31 | 250 remain | the base (1 of 6) |
  | Figure | 1,941 → 178 | 350 remain | 0 of 9 |

- **Open limit:** the remaining seams sit where components join. Fully closed volumes per component need a different capping method.

## M5: Benchmark against the failed outputs (22 Nov 2026)
Same All Sides references, measured now with the app's own methods. Sheets: `quality_audit/m5/desk_fan_sheet.png`, `character_sheet.png`; numbers: `m5/result.json`.

| Model | Outline (six views) | Colour ΔE, front / back / left / right | Components |
|---|---|---|---|
| Desk fan, failed parts assembly (user's screenshot) | 64% | 17.3 / 16.7 / 22.7 / 24.4 | 6, misassembled (each turned and stretched on its own) |
| Desk fan, whole object (Hunyuan, before the split) | 63% | 4.5 / 3.5 / 2.4 / 2.3 | colour regions |
| **Desk fan, whole object → components** | 62% | 5.6 / 3.7 / 2.3 / 2.5 | front grille, fan blades, hub cap, motor housing, neck / arm, base (+ rubber foot in an earlier run); logo plate is painted on |
| Character, failed parts assembly | 87% | 7.5 / 6.7 / 9.3 / 9.2 | 14 |
| Character, one picture (TRELLIS.2) | 87% | 9.5 / 11.0 / 11.3 / 12.4 | colour regions |
| **Character, whole object → components** | **90%** | **2.2 / 2.2 / 2.4 / 1.9** | hair, face, silver jacket, striped sleeve, thumbs-up hand, lower hand, belt, studded trousers, boots; eyes, eyebrows and nose are painted on |

Top and bottom views were not used to build the models; colours there are approximations (fan ΔE 24–30, character 8.5 / 19).

**Limits that remain (honest):**
- The desk fan's grille wires are fragmented by the generator itself (M2).
- Components are open at their joints (M3b).
- The character's hands only separate when the project's component list names them; Demon's boxes for small parts are unreliable.

## M6: Materials, normals, real size, engine check (done 22 Nov 2026)

1. **Normal maps baked backwards.**
   - Cause: generated surfaces have inward-facing patches. Baked from them, a desk fan's base and neck normal-map islands pointed straight backwards, (0, 0, −1), which is 9.8% of the map. The green painted base rendered silver while its colour and metallic maps were right.
   - Fix: `run_retopo` turns any texel pointing away from the closed, consistently oriented game mesh around (`normal_map_turned_around` in the report). Recalculating the generated mesh's own orientation was tried and made it worse (12.5%), so it was removed.
   - Result: 0% backward on every component.
2. **One material per component** (`_component_pbr`): each component gets the reference material that matches its colour, written into its own UV islands of the packed ORM map.
   - Cap faces now get zero-area UVs. Before, they stretched across the atlas, and the material bake painted giant triangles over other components (that was the grille's 65% metallic).
   - Fan result: base, neck, motor and blades are non-metal (0.00–0.02) at roughness 0.30; grille and hub are chrome (1.00 / 0.99) at 0.10; the rubber foot has roughness 0.90.
3. **Real size on every build** (`jobs.scale_to_estimate`): the fan is 0.25 m tall (Demon's estimate), no longer 1.97 m.
4. **Unity URP export + import check passed** at real size: 7 components in the hierarchy, a URP Lit material with BaseColor / Normal / MetallicSmoothness / Occlusion, 4 LODs and a collider; bounds equal Blender's and the model is not mirrored.
5. **Final desk fan** (`desk_fan_whole_components`): outline 62%, colour ΔE front 5.6 / back 3.7 / left 2.3 / right 2.7. Sheet: `quality_audit/m5/fan_before_after_final.png`.
6. **`funko_whole_components` was deleted** in the app at 00:46 on 22 Nov (deletions log). It is not rebuilt without the user's word. Its measurements before deletion are in the M5 table.

## Still open
- Grille wires fragmented: a limit of the generator (M2). It needs a different generator; downloading one is the user's decision.
- Components are open where they join, except where a cut loop is simple (M3b).
- Small components (logo plate, rubber foot) depend on Demon's boxes and are unreliable; the logo plate stays painted on.
- The user's own visual review of `desk_fan_whole_components` in the app.
