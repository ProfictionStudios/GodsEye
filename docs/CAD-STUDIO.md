# CAD Studio (22 Nov 2026)

Sidebar > Studio > **CAD**. Describe a part or an assembly, add reference images (photos, drawings, sketches, blueprints), or both. An AI
writes a design specification; **FreeCAD 1.1.4 (OCCT 7.8.1)** builds real BREP solids with a PartDesign feature history; God's Eye
validates them and exports STEP / STL / FBX and more, reading every file back.

## How it works
| Step | What happens | Code |
|---|---|---|
| Interpret | The chosen AI (Auto = best local model; any local model; or Claude Code / Codex / Gemini from AI Agent Manager) turns text + images into a spec. Local models get the images as real image inputs; CLI agents get the local vision model's reading of them (labelled). Values the user did not give are marked `estimated`; missing essentials come back as questions. One automatic repair if the JSON is invalid. | `app/cad/service.py compile_spec`, `spec.py SCHEMA` |
| Specification | Plain JSON, mm and degrees: named parameters, components (placement), features (box, cylinder, cone, sphere, torus, pad, pocket, hole incl. modelled ISO threads, revolve, loft, sweep, fillet, chamfer, shell, linear / polar pattern, mirror). Any number can be an expression of parameters. Editable in the UI before generating. | `spec.py normalise` |
| Generate | FreeCADCmd (headless, its own Python 3.11) builds a document: spreadsheet `Params` (aliases), `App::Part` assembly, one `PartDesign::Body` per component, sketches with named dimension constraints bound to `Params`, real features. Saved as `model.FCStd` (opens in FreeCAD, parametric there too). | `fc_build.py build` |
| Validate | Per component: BREP valid, solid count, closed shells, open edges (seams and degenerate edges excluded), non-manifold edges, OCCT BOP check (self-intersections), invalid faces, feature validity, units sanity (tight bounding box), mass from material density. Assembly: missing components, overlaps (volume), duplicates, parts touching nothing. Status: `valid solids` / `valid solids with notes` / `not valid`. | `fc_build.py validate` |
| Versions | Every change is a new version (`vNNN`). Only a version whose parts are all valid closed solids becomes current; invalid or failed versions stay viewable and the previous valid model is kept. | `service.generate` |
| Change | Parameter edits rebuild the whole feature tree from the spec (fillet / chamfer edges are re-chosen by rule, so they never break on FreeCAD's topological naming). Move / rotate components by placement. AI changes by instruction; an AI change that fails gets one automatic repair with FreeCAD's real errors; "Fix with AI" sends the validation issues back. | `service.change_params / edit` |
| Export | STEP AP203 / AP214 / AP242 (schema set through OCCT `write.step.schema`; header checked), STL binary / ASCII (tolerance, units, scale), OBJ, 3MF, BREP, FCStd, and FBX / GLB through Blender (hierarchy, names, materials, real size in metres, Unity/Unreal axes). Assembly, all components, selected components, or the CAD project. Every file is read back: STEP solids + volume, STL watertightness, FBX / GLB re-imported with names and sizes. A model that is not valid closed solids is exported with a clear "not manufacturing-ready" note. | `fc_build.py export`, `blender_export.py` |
| Viewport | Z-up, perspective / orthographic, Front / Back / Left / Right / Top / Bottom / Iso, shaded / shaded + edges / wireframe, section plane (X/Y/Z), bounding box with dimensions, axes, measure (two points), explode, hide / isolate, pick faces (type, area, radius, normal) and edges (type, length, radius) from the real BREP. | `frontend/src/components/CadViewer.tsx` |

Projects: `E:\GodsEye\cad\<id>\` (project.json, refs, vNNN\spec.json / model.FCStd / result.json / view.json, exports\). Each project is also
registered in God's Eye's project memory (kind `cad`) with its events.

## Measured (22 Nov 2026)
- **Your example bracket from text** (qwen3.8:27b wrote the spec in 32 s): used every given value, marked plate height and hole positions as estimated and asked 3 questions; built one valid solid 100 × 60 × 68 mm (BasePlate > VerticalPlate > MountHoles > EdgeFillets); thickness 8 -> 12 mm rebuilt to 72 mm tall; STEP AP242 (1 solid, volume matches), watertight STL and real-size FBX read back.
- **AI change** "8 mm holes + 3 mm chamfer on the top edges": the first result self-intersected (chamfer met the vertical fillets) and was not made current; the automatic repair gave a valid version with 8 mm holes (measured r = 4.0) and the chamfer, but it dropped the 2 mm vertical fillets (recorded in the version history).
- **Image to CAD**: an engineering drawing of a flange (Ø80, 10 thick, Ø20 bore, 4 × Ø8 on PCD 60). qwen3.6:27b read every dimension from the picture (source `image`) and estimated only the 45° hole angle (stated); built exactly 80 × 80 × 10 mm with circle edges r 40 / 10 / 4 and holes 30.0 mm from the axis.
- **AI-written 5-part desk fan from text**: builds 5 bodies; validation found blades not joined to the hub, a misplaced housing and grille and overlaps, so no version became current. Two "Fix with AI" rounds fixed the rotor and the housing; the grille ring (1 open edge) and a rotor / grille overlap remained. Multi-part assemblies written by the AI can need several rounds or a hand edit of the placement.
- Kernel test with hand-written specs: bracket and fan (revolve, modelled M10 thread, polar pattern, torus, shell) build as valid solids; STEP AP203 / AP214 / AP242 headers verified; STL, OBJ, 3MF, BREP, FCStd, FBX, GLB all read back.

## Limits (honest)
- Polygon / revolve outlines and sweep paths use their values at build time (they are rebuilt from the spec on every change, but inside the FCStd only named dimensions, feature sizes and placements are bound to the spreadsheet).
- Assembly "constraints" are placement expressions on parameters plus the validator's contact / overlap / floating checks, not FreeCAD's Assembly-workbench joints.
- Fillets and chamfers select edges by rule (vertical, top, bottom, circular, outer, all), not by picking individual edges.
- In FreeCAD itself, changing a spreadsheet value can break a fillet's edge reference (FreeCAD's topological naming); in God's Eye every change rebuilds from the spec, so it does not.
