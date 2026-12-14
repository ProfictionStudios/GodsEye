# God's Eye 3D Asset Pipeline: architecture and plan

Written 22 Nov 2026 (Batch 1). This plan builds on what God's Eye already has: it is not a rewrite.
- Facts about Tripo: [GODSEYE_TRIPO_RESEARCH.md](GODSEYE_TRIPO_RESEARCH.md).
- The hole defect: [GODSEYE_HOLE_DIAGNOSIS.md](GODSEYE_HOLE_DIAGNOSIS.md).

## 1. What exists today (audited 22 Nov 2026)

**Machine:** RTX 3090 (24 GB), Ryzen 9 5950X, 64 GB RAM, Blender 5.3, ComfyUI 0.45.6, Ollama.

**Installed and present**

| Kind | Models |
|---|---|
| LLM (Ollama) | `qwen3.8:27b` (reasoning and vision, called "Demon"), `qwen3.6:27b` (coding), `qwen3.6:35b`, `qwen3.5:27b`, `qwen3.5:9b`, `qwen3-embedding:0.6b` |
| 3D generation (ComfyUI) | TRELLIS.2 + Pixal3D (single-view default), Pixal3D multi-view, Hunyuan3D 2.0 multi-view (multi-view default), TripoSG, Stable Fast 3D, Hi3DGen |
| 3D texturing | Bake from the generator's textured mesh (3D Engine). **Correction (Batch 7): Hunyuan3D 2.1 PBR paint is not installed or integrated** (`models3d.py`: `integrated: False`, no files) |
| Images | MiniMax H3 (text-to-image, edit, video), Z-Image Turbo, BiRefNet (cutout), MoGe (field of view) |

Not fully installed: Hunyuan3D 2.0, Hunyuan3D 2.1 (shape), Hunyuan3D 2.0 mv turbo, TripoSplat.

**Code (backend `app/`)**

| Area | Modules |
|---|---|
| Jobs and queue | `jobs.py` (1,800 lines): staged builds in `.staging`, checkpoint `_resume`, `.failed` folder, per-job log |
| Blender | `blender.py` plus `blender/process.py` (about 4,000 lines): process, retopo, verify, edit, carve, silhouettes, export pack |
| Multi-view and references | `refstudio.py`, `allsides/*` (generation, approval, correction, quality, carving, reconstruction, partsroute), `views3d.py` |
| Parts | `components.py`, parts split in `process.py` |
| Export and engines | `exportstudio.py`, `unitypkg.py`, `unityverify.py`, `unitycheck.py`, Blender MCP hand-off |
| Rigging and animation | `anim/*` (Mesh2Motion, `blender_rig`, MoMask text-to-motion, RGB mocap, multicam) |
| Orchestration | `core/*`: agent platform, orchestrator plus 7 agents, task routing (`aimanager/taskrouting.py`) |

**Persistence**

`E:\GodsEye\database\godseye.db`:
- `assets` (454), `jobs` (471, with `params._resume` checkpoints);
- `core_tasks`, `core_steps` (with `acceptance`, `evidence`, `verdict`, `checkpoint`), `core_events`, `core_approvals`, `core_notes`.

`E:\GodsEye\projects\projects.db` (All Sides memory):
- `projects`;
- `images` (versions with `parent_id`, `sha256`, `prompt`, `model`, `settings`, `seed`, `checks`);
- `slots` (`current_id`, `approved_id`, `status`);
- `events`, `instructions`, `summaries`.

On disk: each model folder holds `source/comfyui_original.glb` (never overwritten), `highpoly.glb`, the game mesh, textures, and `report.json`.

## 2. Tripo stages mapped to God's Eye

| Stage | Exists now | Gap | Batch |
|---|---|---|---|
| 0. Asset project and spec | All Sides `projects` plus `instructions` and `summaries`; core tasks | No asset spec (category, target, budget, rig, segmentation); no single project spanning all stages | 2 |
| 1. Reference preparation | Upload; BiRefNet cutout; H3 image generation and edit; Reference Studio; All Sides six views with versions, approval and compare; **subject isolation (new)** | T-pose and extraction templates; a cutout splitting several subjects in the UI; consistency warning before generation; upscale | 3 |
| 2a. HD generation | TRELLIS.2 + Pixal3D, Hunyuan3D 2.0 mv, Hi3DGen; raw source kept; **Generate only (new)** | Variant comparison; per-version records | 3 |
| 2b. Smart Mesh | Not available locally: no installed generator outputs native low-poly topology | Optional Tripo P2 provider; local candidates must be evaluated, and a download needs the user's yes | 3 |
| 3. Inspection and QC | Viewer: wire edges, LODs, collision, game-ready badge; geometry verdict; final check; Demon render comparison; **fold gate and wall thickness (new)** | Hologram, normals and face-orientation view; a stats panel listing every measure; deterministic check report per version | 4 |
| 4. Repair and completion | `clean_geometry`, `close_game_mesh` (fragments, hole fill, normals), voxel rebuild; **hollow-skin path (new)** | Repair workspace with per-defect operations and before/after measurement; rollback; AI completion (none installed locally) | 4 |
| 5. Segmentation | Split by material and connectivity, Demon naming, components, All Sides parts route | Semantic Simple / Balanced / Detailed; part completion (Quick Cap); hide, isolate, merge and split in the UI | 5 |
| 6. Retopology | QuadriFlow with outline and surface checks, decimation fallback, LODs | Separate stage with its own versions; triangle vs quad choice; symmetry | 6 |
| 7. UV | Smart project plus pack, `uv_edges.bin`, UV texture checks | Overlap and stretch metrics; 2D UV view; UV versions | 6 |
| 8. Texture | Bake from high poly (colour, normal, roughness, metallic, AO, 1K to 8K); projection from the picture; Hunyuan3D 2.1 paint (correction: not installed) | **Textures are still made during the rebuild.** The mesh-first rule needs an explicit Generate Textures step; region edits; texture versions tied to geometry and UV versions | 7 |
| 9. Rig and animation | Anim Studio: Mesh2Motion rig, MoMask text-to-motion, mocap | Joint deformation test before "rigged"; skeleton presets | 8 |
| 10. Export | GLB, FBX, OBJ, STL, blend; Unity URP / HDRP packages with import check; Blender hand-off | USD / USDZ / 3MF; Unreal path check; round-trip compare for every format | 9 |

## 3. Target architecture

```
UI: 3D Asset Pipeline workspace (stage list, buttons, viewer, validation, history)
        |
API: /api/pipeline/... (projects, versions, stage runs, approvals)
        |
Stage runner (state machine, resumable) --- Context compiler -> Qwen (plan / interpret / summarise only)
        |                                          |
Providers per capability                    Validators
  local: ComfyUI workflows,                   deterministic: Blender audits (topology, walls, folds,
         Blender (process.py modes),                         silhouettes, UV, textures, export re-import)
         Anim Studio                          AI: Demon render comparison
  optional: Tripo API (off by default)        user: approve / reject / retry / restore
        |
Store: projects.db (SQLite metadata) + files under E:\GodsEye\projects\<id>\ (the real source of truth)
```

### 3.1 Store (Batch 2): extend `projects.db`; do not start a second database

New tables:
- `asset_specs`:
  - `project_id`, `name`, `category`, `input_mode`, `target` (render, game, animation, print, general);
  - `topology`, `poly_budget`, `texture`, `segmentation`, `rig`;
  - `spec_json` (made once by Qwen and confirmed by the user);
  - `created`.
- `asset_versions`:
  - `id`, `project_id`, `stage`, `kind` (reference, hd_mesh, prod_mesh, repaired_mesh, part, uv, texture_set, rig, animation, export);
  - `parent_id`, `inputs_json` (version ids), `files_json` (relative paths plus SHA-256);
  - `provider`, `model`, `settings_json`, `prompt`;
  - `status`, `validation_id`, `approved`, `created`, `updated`.
  - A texture version stores `geometry_version` and `uv_version`.
- `stage_runs`:
  - `id`, `project_id`, `stage`, `state`, `attempt`;
  - `input_versions`, `output_versions`, `job_id`;
  - `error`, `started`, `finished`.
- `validations`:
  - `id`, `version_id`, `kind` (deterministic, ai, user), `checks_json` (each check: measured value, limit, pass or fail), `created`.

Files live in `projects/<id>/<stage>/<version>/`. Nothing in an approved version is ever overwritten; a change makes a new version.

### 3.2 State machine (Batch 2)

- Normal path: `PENDING → RUNNING → VALIDATING → PASSED → WAITING_FOR_USER → APPROVED`.
- Failure: `RUNNING → FAILED → RETRY_REQUIRED`.
- Blocked: `PENDING → BLOCKED`, when an input version is missing or unapproved.

The state is written to SQLite on every transition. On startup, runs left in `RUNNING` are re-attached to their job, or set to `RETRY_REQUIRED`, using the same checkpoint idea as `jobs._resume`.

Invalidation:
- a new geometry version marks its UV and texture descendants `stale`;
- a new UV version marks its textures `stale`.
They are never deleted.

### 3.3 Providers (Batch 2, then filled per batch)

One small interface per capability:
- `available() -> {ok, missing}`
- `run(inputs: list[version], settings) -> outputs`
- `describe() -> {provider, model, version}`

Capabilities:
- `image_prep`, `multiview`, `reconstruct_hd`, `reconstruct_prod`;
- `complete`, `segment`, `retopo`, `uv`, `texture`;
- `rig`, `motion`, `export`.

Local adapters wrap the existing functions: `comfy.run_workflow`, `blender.retopo`, `process.py` modes, `anim/*`.

The **Tripo adapter** (Batch 3 or later):
- the key is DPAPI-encrypted in `E:\GodsEye\secrets`, as other keys are;
- it is off by default and refused in local-only mode;
- it shows credits per task;
- it downloads outputs at once, because URLs expire in 5 minutes.

No silent provider fallback: a fallback only runs when the user has switched it on.

### 3.4 Qwen's role (Batch 2)

Qwen plans, prepares settings, interprets validation results and writes the stage summary.

It never certifies geometry: only Blender measurements can pass a geometry check.

The **context compiler** builds each request from:
- the stage;
- the asset spec;
- the input version's summary and files (images passed as files);
- the previous stage's summary;
- the relevant validation results;
- the required output and constraints.

The conversation history is never sent. Summaries are stored in the existing `summaries` table.

### 3.5 Validation gates (Batch 4)

Each stage has deterministic checks, recorded with measured value and limit. See [GODSEYE_PIPELINE_VALIDATION.md](GODSEYE_PIPELINE_VALIDATION.md) for the list and the measured thresholds.

A failed gate blocks the next stage until the user repairs it, retries it, or explicitly overrides it. An override is recorded.

### 3.6 UI (Batches 2 to 9)

A "3D Asset Pipeline" view inside the existing 3D page; the current New model / library / model views stay.
- One row per stage: status, provider and model, parameters, Execute, real progress (job events), output, validation, Retry, Approve, previous versions.
- **Generate Textures** stays disabled until the geometry and UV gates have passed (Batch 7).

## 3.7 What Batch 2 built (22 Nov 2026)

Code is in `backend/app/pipeline/`:

| Module | What it does |
|---|---|
| `stages.py` | 12 stages: what each needs (approved) or takes (newest), what it makes, and which batch builds its provider. `workflow(spec)` picks the stages per target, decided from fields, never by an LLM. |
| `states.py` | The state machine, with only the documented transitions |
| `store.py` | Projects, specs, versions (read-only hashed files), runs with history, validations, approval and staleness, input gates |
| `providers.py` | Provider interface plus Reference (local), HD mesh (a Davency job in Generate-only mode) and Inspect (Blender). Every other stage has an "Unbuilt" provider that blocks with the batch number. There is no automatic fallback. |
| `validators.py` | Deterministic checks for reference pictures and meshes (`backend/blender/inspect_mesh.py`) |
| `runner.py` | Start, gate, run, validate, approve and reject, retry. It collects job results through `jobs.ON_FINISH`, and `recover()` at start-up. |
| `context.py` | Stage context compiler; Qwen calls (spec written once, run summaries) |
| `api.py` | `/api/pipeline/*` |

Endpoints:

| Method | Path | Does |
|---|---|---|
| GET | `/api/pipeline/stages` | Stage list with providers and their availability |
| GET, POST | `/api/pipeline/projects` | List or create projects |
| GET | `/api/pipeline/projects/{pid}` | Workflow stages with readiness, blockers, versions, latest run, events |
| POST | `/api/pipeline/projects/{pid}/spec` (`?force=true`) | Qwen writes the spec once |
| GET | `/api/pipeline/projects/{pid}/context/{stage}` | The exact context a stage would send |
| POST | `/api/pipeline/projects/{pid}/stages/{stage}/run` | Body `{provider, inputs, settings, override}` |
| GET | `/api/pipeline/runs/{rid}` | One run |
| POST | `/api/pipeline/runs/{rid}/retry` | Retry a run |
| GET | `/api/pipeline/versions/{vid}` | Version with validations and lineage |
| GET | `/api/pipeline/versions/{vid}/file/{role}` | A version's file |
| POST | `/api/pipeline/versions/{vid}/approve` or `/reject` | Approve or reject |

## 3.8 What Batch 3 added (22 Nov 2026)

**UI:** `frontend/src/components/AssetPipeline.tsx`, opened from the 3D page with **Asset Pipeline**.
- Project list and a New asset form (spec fields).
- Spec card: Demon writes the spec once.
- One row per workflow stage:
  - status, provider choice, the reason a stage cannot run, Run, real job progress, run history;
  - Retry;
  - versions with picture, preview, 3D inspection, measured checks, Approve and Reject;
  - Compare for 2 or 3 mesh versions.
- A visible **GENERATE TEXTURES** button that stays disabled with its reasons.
- The Tripo panel.

**Reference stage:**
- A subject picker: `POST /api/pipeline/subjects` returns the boxes, the user clicks one, and `settings.subject` stores it.
- Multi-view sets (`settings.views`): front required. Front, left, back and right go to a multi-view model; top and bottom are stored only.
- Consistency checks are reported before generation: subject height against the front, background, lighting.

**HD mesh:**
- A multi-view reference sends its side views (`view_assets`).
- `variants: 2..4` starts independent runs whose versions are compared in the UI.

**Optional Tripo provider** (`app/pipeline/tripo.py`):
- H3.1 for HD mesh, P2 for Smart mesh (quad or triangle, face budget from the spec).
- Off by default. The key is DPAPI-encrypted and write-only; local-only mode refuses it.
- Runs as job kind `tripo3d`. The remote task id is the checkpoint, so a retry polls it with no second charge.
- Texture and PBR are always off (mesh-first).
- `GET` and `POST /api/pipeline/tripo` read and change the setting.

## 3.9 What Batch 4 added (22 Nov 2026)

**Inspection** (`backend/blender/inspect_mesh.py`):
- Self-intersections, measured with a BVH overlap.
- A cavity-enclosure test for hollow skins.
- The full report shows in the UI under "All measurements".

**Repair stage** (provider `blender_repair`, `backend/blender/repair_mesh.py`):
- Operations: `merge_seams`, `remove_degenerate`, `fix_non_manifold`, `remove_fragments`, `fill_holes`, `quick_cap`, `fix_normals`, `thicken_skin`.
- The plan comes from the newest inspection (`GET /api/pipeline/projects/{pid}/repair-plan`); the user can untick operations.
- Each result is a new version, measured against its input (`repair_checks`). A worse result is never made current: the run ends RETRY_REQUIRED and the input stays current.

**Restore:** "Make current" on an approved older version calls approve again. What was made from the other version becomes stale and is kept.

**Library import** (provider `library_import` on the HD-mesh stage): brings an existing library mesh in for inspection and repair. Importing without a reference is recorded as a gate override.

**Rebuild route** (`process.py run_retopo`): hollow skins are thickened and then rebuilt with QuadriFlow. The game mesh of a skin is checked for crossing faces (`jobs.retopo_into`).

**Library:** `/api/3d/models` hides meshes made by pipeline runs (`report.json pipeline_run`) unless `?all=true`.

## 3.10 What Batch 5 added (22 Nov 2026)

**Segment stage** (provider `blender_segment`, `process.py` mode `segment`): parts are **volumes**, not patches of skin.
1. The mesh's inside is filled on a voxel grid (96 cells on the longest side) by ray parity along x, y and z (majority vote).
2. The distance to the surface is measured.
3. Every voxel climbs to its local thickness maximum (a watershed).
4. Two volumes stay apart only at a neck: a joint narrower than a share of the thinner one's thickness. That share is 0.55 for simple, 0.72 for balanced and 0.86 for detailed.
5. Faces take the label of the volume behind them. Faces with no volume behind them (blades, wires, cloth) become thin-sheet parts by connectivity.
6. Labels are made on a 40k-face copy and transferred to the full mesh.
7. Cut openings get flat caps (simple loops only). Caps carry their own material slot, `ge_cap`, so they survive GLB and can be removed exactly when parts are merged.

**Tried and dropped:**

| Approach | Result |
|---|---|
| Texture-colour regions | 15 "parts" on a plain stone pillar; about half of each part was cap |
| Surface thickness classes | Same problem |

**Names:** Demon names the parts from a numbered colour sheet (front and back) plus the reference picture. This is best effort; without the vision model the parts keep their `part_N` names.

**Outputs** (a `parts` version, geometry group):
- `parts.glb` (a hierarchy);
- one GLB per part (`part:<name>` file roles);
- the parts sheet;
- per-part measures: faces, surface share, open and non-manifold edges after capping, closed or not, volume, cap share.

**Part editing** (`POST /api/pipeline/versions/{vid}/parts-edit`, provider `blender_parts_edit`): rename, merge (the caps between the merged parts are removed, so the surface is continuous again), delete, cap, split_loose. Every edit is a new version.

**UI:**
- A parts panel: a 3D view where parts can be selected, hidden and isolated.
- A table with each part's measured state and cap share; a cap share over 25% is flagged as "patch of skin".
- Rename, merge, cap, split, delete, and a GLB download per part.
- A granularity choice on the stage.

## 3.11 What Batch 6 added (23 Nov 2026)

**Stages that run as jobs:** `JobProvider` stages run as God's Eye jobs (kind `pipeline_task`). They show in the Task Manager, never hold an API request open, and a restart settles them like any job. Retopo and UV use this.

**Retopo stage** (provider `blender_retopo`, `process.py` mode `retopo_geometry`): the rebuild route with `geometry_only` (mesh-first: no UVs, no bake, no exports).
- **Topology:**
  - quad: QuadriFlow; hollow skins are thickened first;
  - triangle: collapse decimation of the welded source, keeping a small gap open rather than voxel-rebuilding it.
- **Face budget:** from the run's `faces` setting, else the spec, else the quality mode.
- **Placement:** the result is moved back to the source's position.
- **Parts versions:** each part gets its share of the budget by surface and is retopologized on its own, then the parts are joined (mode `combine_parts`).
- **Per-part fallback:** when quads lose a part's shape (outline under 85% or more than 3% of the surface lost) or come out over 1.5× its share, that part is redone as triangles. The triangles are kept only if they keep the shape, and the switch is recorded.
- **Refusal:** a Smart Mesh (`prod_mesh`) is refused unless `force` is set (Tripo: P-series output is not retopologized).

**Retopo checks** (`validators.retopo_checks`):
- outline kept ≥ 85% (worst view, worst part);
- surface lost ≤ 3%;
- spikes outside the source bounds ≤ 0.2%;
- faces ≤ 1.3× the budget;
- size kept (the whole assembly for parts);
- quad share reported.

**UV stage** (provider `blender_uv`, mode `uv_unwrap`):
- Smart UV Project at an 80° seam angle and pack, one shared 0..1 layout for all parts.
- Margin of about 4 texture pixels (4 / texture size of the quality mode).
- Meshes over 200,000 triangles are refused ("retopologize first"; Tripo's limit is 80,000).
- Measured: islands, UVs outside 0..1, coverage (exact UV area), overlap (1024² raster), area stretch p05/p50/p95, texel-density spread, geometry unchanged.
- Output: `uv.glb` and a `uv_layout.png` picture (grey = used, red = overlap).

**UV checks** (`validators.uv_checks`):
- Gates: geometry unchanged, nothing outside 0..1, overlap ≤ 1%.
- Reported: coverage, stretch, density spread, islands.

**UI:** Retopo controls (quads or triangles, faces, smoothing); a UV button; the UV layout shown on the version.

## 3.12 What Batch 7 added (23 Nov 2026)

Correction to §1 and earlier handoffs: **Hunyuan3D 2.1 PBR paint is not installed or integrated.** `aimanager/models3d.py` records it as `integrated: False` with no files (it needs Tencent's own environment, a compiled CUDA rasteriser and about 21 GB of VRAM). Batch 7 therefore bakes from the generator's own textured mesh instead, and offers Tripo texturing as the optional cloud route.

**Mesh-first rule:** nothing in the pipeline makes textures until the user presses **GENERATE TEXTURES** (or REGENERATE TEXTURES). The stage needs the current geometry and UVs approved, valid and not stale. Every run is a new `texture_set` version whose inputs are those two versions, so a new mesh or new UVs make it stale.

**Local bake** (provider `blender_texture_bake`, default; `process.py` mode `texture_bake`, a `pipeline_task` job):
- Colour source: the nearest generator mesh (`hd_mesh` / `prod_mesh`) in the UV version's lineage, which has the generator's own texture and full detail; `source_version` can name another mesh.
- `colors = picture` projects the approved reference picture onto the source first.
- Bakes onto a joined copy of the target (one shared layout, one pass): base colour (EMIT), tangent-space normal map from the HD surface (back-facing texels turned round), roughness / metallic / occlusion packed as ORM (or a constant when the source has one value).
- The finished material goes onto the untouched parts. Positions and UVs are compared array for array before and after (`geometry_and_uvs_unchanged`).
- An old target that sits away from its source (made before the Batch 6 placement fix) gets the source aligned by bounds; the mesh is not moved, and the shift is reported.
- Output: `textured.glb`, `textures/*.png`, and flat-lit renders from the front, right, back and left.
- Settings: `tex` (default: quality mode), `normal`, `colors`, `source_version`.

**Region edit** (provider `texture_region_edit`, an editor: `POST /api/pipeline/versions/{vid}/texture-edit` with `view`, `box`, `prompt`):
1. Render the chosen side (mode `render_side`).
2. Crop around the box with context and give the crop to MiniMax H3 edit with the prompt.
3. Paste the result back into the side picture.
4. Mode `project_edit` writes the edited colour into the base-colour map only inside the (feathered) box and only on texels that this side can see (a ray from the camera plane must hit that texel's surface point first).
- Normal and ORM maps are copied from the parent. Geometry is compared before and after.
- The result is a new texture version (parent = the edited one, inputs = the edited version plus its geometry and UVs); the old one is kept.
- The colour map is measured again; the seams are not.

**Tripo texture** (provider `tripo_texture`, optional, cloud, off by default; `tripo.texture_task`; API read 23 Nov 2026 at `developers.tripo3d.com/en/docs/models-texture`):
- Uploads the approved UV mesh (`POST /v3/files`).
- Calls `POST /v3/models/texture` with `input` = the file token, `model` = `v3.5-20260815`, `pbr`, `texture_quality`, and `texture_prompt` = `{"text": ...}` or the reference picture as `{"image": {"file_token": ...}}`. `delight` is sent only with a picture.
- The task id is checkpointed in the job before polling, so a retry polls the same task.
- Tripo's painted model is used only as the colour source of a local bake onto the approved UVs. Tripo's mesh and UVs are never kept.
- Credits consumed are recorded on the version.
- Tested only against a fake server (no key).

**Texture checks** (`validators.texture_checks`):
- Gates: geometry and UVs unchanged; a base colour map; unbaked colour ≤ 2% of the used texels; invalid normal texels ≤ 2% when a normal map was made.
- A measurement that did not run fails its gate as "not measured" instead of passing.
- Reported: PBR channels, colour jump across UV seams, texture size, source alignment.

**UI:**
- Resolution, colour source and a normal-map switch (or prompt and quality for Tripo), then GENERATE TEXTURES or REGENERATE TEXTURES.
- Each texture version shows its maps and four renders.
- Clicking a render opens the region editor: drag a box, type what to change, "Edit region as a new version".

## 3.13 What Batch 8 added (23 Nov 2026)

**Rule:** a rig counts as passed only after measured joint deformation. Rig versions are tied to the geometry version (a new mesh makes them stale, and their animations with them). Rigging never changes the mesh.

**Rig check** (`POST /api/pipeline/projects/{pid}/rig-check`; `anim/blender_autorig.py` mode `rigcheck`; measures only). Landmarks come from the front silhouette (the pipeline's front is the view from −Y), rasterised at height/240:
- Legs: the middle column stays empty from the floor to the crotch.
- Arms: traced from each hand tip inward, column by column, until the armpit. The armpit is where the arm's lower edge drops onto the torso over three columns, or the column becomes the whole torso. The search starts only 15% of the height from the tip, so a thumb below thin fingers is not taken for an armpit.
- Neck: the narrowest middle row above the shoulders.
- Pose: T, A or arms down, from the shoulder→hand angle.
- Also measured: left-right symmetry (silhouette against its mirror) and facing (which way the toes point).
- Not riggable automatically: no two legs, or no two arms held away from the body, or arms more than 62° below horizontal.

**Rig providers:**
- **`blender_autorig`** (local, default, `pipeline_task` job):
  - A 22-bone skeleton with Mixamo names (Hips, Spine, Spine1, Spine2, Neck, Head, Shoulder/Arm/ForeArm/Hand, UpLeg/Leg/Foot/ToeBase), fitted to the landmarks. On a symmetric body (≥ 0.85) the shoulders are mirrored from the side whose armpit was found nearer the hand.
  - Bone-heat weights. Vertices that bone heat leaves empty get nearest-bone weights (3 nearest bones, 1/d⁴); that share is reported.
  - At most 4 influences, normalised.
  - The rest pose is compared with the input mesh vertex by vertex.
  - The textured model is rigged when a current texture set was made for this geometry.
- **`mesh2motion_import`**: rig by hand.
  1. `POST /api/pipeline/projects/{pid}/mesh2motion` makes an Anim Studio character from the current model and returns the Mesh2Motion page.
  2. This provider takes the character's rigged version back.
  3. It checks that the mesh is the same (triangles and size within 1%).
- **`tripo_rig`** (optional, cloud):
  - `POST /v3/animations/rig-check` on the uploaded model, then `POST /v3/animations/rig` with `model` v3.0-20260909, rig-check's `rig_type` and `spec` = mixamo.
  - The rig task is checkpointed. The result gets the same mesh comparison and deformation test.
- **Not in the pipeline:** T-/A-pose conversion. It bakes a new rest shape into the mesh, which would change the approved geometry; it stays in the Anim Studio.

**Rig test** (mode `rigtest`):
- The Anim Studio's analysis and its 6-pose deformation test: arm raise, elbow, knee, leg raise, spine twist, head turn. Each pose checks tearing, collapse, unweighted vertices that move, and weights far from their bone; the volume change per pose is now measured too.
- A front picture of every pose, a pose sheet with each verdict, and the skeleton drawn over the rest pose (`pipeline/rigviz.py`).

**Rig checks** (`validators.rig_checks`):
- Gates:
  - mesh unchanged (auto) or the same mesh (imported);
  - at least 5 poses run and every one passed;
  - skin on every vertex;
  - no vertex over 4 influences;
  - weights normalised;
  - the bones a retarget needs recognised (`rig_names.REQUIRED`).
- Reported: largest volume change, bone count, rest pose, nearest-bone share.

**Animation providers** (`pipeline_task` jobs):
- **`momask_motion`**:
  - MoMask makes the motion from the prompt (with style, duration, seed, guidance and temperature).
  - God's Eye post-processes it: speed, intensity, loop, in place.
  - `motion.prepare_track` cleans it; this is the Anim Studio's cleaning, moved out of `apply_motion` so both use it.
  - It is retargeted onto the approved rig by `anim/blender_mocap.py` `apply`, with the root in place or following the track, and the feet locked to the floor.
- **`studio_motion`**: a motion saved in the Anim Studio (one-camera or multi-camera mocap, or Prompt to motion), prepared and retargeted the same way.
- **`tripo_retarget`** (optional, cloud): up to 5 presets through `POST /v3/animations/retarget`. Tripo only accepts its own rig task as input, so this needs a `tripo_rig` rig.

**Animation check** (mode `animcheck`):
- Samples up to 36 frames of the clip and measures, at the worst sampled frame:
  - edges stretched over 2× or squashed under 0.35×;
  - the lowest point against the rest floor;
  - the highest lowest point (feet off the floor).
- Also measures root travel and how many bones move.
- Six frames are rendered from a three-quarter view (40°) into a motion sheet.

**Animation checks** (`validators.animation_checks`):
- Gates: same mesh as the rig; at least 2 frames; at least 3 bones move; stretched ≤ 0.2% and squashed ≤ 0.4% of edges at the worst frame; at most 2% of the height below the floor.
- Reported: length, root travel, feet off the floor.

**Fixed:** the pipeline's inspection (`inspect_mesh.py`) counted the 80-triangle "Icosphere" bone shape that Blender's glTF importer adds to every skinned file. A rigged copy measured 80 triangles more than its mesh.

**UI:**
- Rig: "Check rig" with its verdict, RIG AUTOMATICALLY, Send to Mesh2Motion / Import, or Rig with Tripo.
- Each rig version shows the skeleton picture, the pose sheet and a table of measures per pose.
- Animation: a prompt with seconds, in place, loop and seed, then GENERATE MOTION; or an Anim Studio motion; or Tripo presets.
- Each animation version shows its frames. The 3D viewer now plays a GLB's first clip.

## 3.14 What Batch 9 added (23 Nov 2026)

**Export inputs.**
- Stages have a new field, `uses`: groups whose current version (approved, valid, not stale) is used when there is one. The export stage needs the geometry and uses the texture set, the rig and the animation.
- `DEPENDS["export"]` lists all four groups, so a newer texture, rig or clip makes an export stale (kept).
- A spec that asks for textures or a rig blocks the export until one is approved; the user can override.

**Export provider** (`blender_export`, a `pipeline_task` job; `process.py` mode `pipeline_export`):
- **Source:** the most complete approved file: the animation (mesh, skin, skeleton, clip), else the rig, else the textured mesh, else the mesh. When the rig was made before the current texture set, that texture set's material is put on it (only when the triangle count matches).
- **Static copy:** the rest pose without skeleton, weights or clips (a statue).
- **Formats:**
  - GLB, glTF (separate files), FBX (textures embedded), .blend (textures packed): skeleton and clips included;
  - OBJ: rest pose, textures written next to the MTL;
  - STL: in millimetres;
  - USD: with textures, skeleton and clips.
- **Presets.** FBX axes and units are the Anim Studio's settings:
  - Unity: Y up, −Z forward, scale all, no leaf bones, deform bones only, unbaked animation. A static mesh gets the axis change baked in.
  - Unreal: the same with "scale units".
  - Blender, or generic.
- **Engine textures:**
  - Unreal: `T_<Name>_BC`, `T_<Name>_N` (DirectX: green flipped), `T_<Name>_ORM`.
  - Unity: `<Name>_BaseColor`, `_Normal`, `_MetallicSmoothness` (R metallic, A = 1 − roughness), `_Occlusion`.
- **Engine package** (static meshes only; a rigged character is refused unless "static copy"):
  - The export writes a `model.blend` in the Export Studio's layout: a `ge_root` object with the parts, and the material named `game_material`, which the Unity package maps to its own material.
  - It then calls the Export Studio's `export()`, which was moved out of its job so both can use it: LODs, convex collision, engine textures, the Unity package (URP or HDRP) or the Unreal files, and the headless import check in Unity or Unreal.
- **Versions:** the GLB is the version's `mesh` (3D view and download). The other formats are `file:<fmt>` (glTF, OBJ and USD zipped with their textures); there is also the engine package and one zip of everything.

**Test G** (`validators.export_checks`): every written file is imported again in a fresh scene and measured like the source:
- triangles, size, materials, texture maps, bones (names), skinned meshes, and clips (count and frames ±1);
- each format is compared only on what it can carry (`validators.CARRIES`);
- one gate per format; the texture-map count is reported where a format has no slot for the packed ORM map (FBX, OBJ);
- an engine package adds its engine check as a gate.

**UI:**
- Format checkboxes, preset, name, "static copy (no rig)", engine package (URP, HDRP, Unreal 5) with LODs, texture size and the engine check, then EXPORT.
- Each export version shows download buttons and a table of what each file came back with.

## 3.15 What Batch 10 added (23 Nov 2026)

**Regression runner** (`backend/scripts/pipeline_regression.py`):
- Tests A–G of the brief, through the running backend's API.
- Pictures from MiniMax H3; multi-view references drawn by H3 with the `views3d` prompts.
- Approvals only when every gate passed, labelled "regression".
- Results after every step in `docs/pipeline/evidence/regression_<date>.json`.
- Verdicts: pass, fail, partial, or "not available" (never counted as a pass).

**Reference comparison** (`pipeline/compare.py`, job kind `pipeline_compare`, `POST /api/pipeline/versions/{vid}/compare`):
- For each view in the approved reference (front, and left/back/right when it is multi-view): the outline at real size against the BiRefNet cut-out (`refstudio.overlap_framed`), the flat colours against the picture (`fidelity.view_delta_e`), and width/height against the picture.
- The model is not turned: the pipeline's front is −Y.
- Stored as a "reference" validation: reported, never a gate. The project detail carries the newest one as `compare`.

**Texture colour source** (`texture_bake`):
- `colors = auto` (default): the model's own texture, vertex colours or material colours; else every approved reference view projected (`project_views`); else the front picture.
- `views` and `picture` can be chosen.
- The report says `source_colours` and `colours_from`. The gate "colour source" fails when nothing gave colour.

**`project_views` registration** (fixed):
- One scale from the height.
- Horizontal alignment on the legs-and-torso band (5–55% of the height).
- Picture masks get interior holes filled and are eroded at the outline (about 0.8% of the height).
- Vertices outside every eroded mask first try the un-eroded one, then borrow the nearest shown vertex's picture position; the most-facing view is the last resort.

**Closing Test B** (same day):
- **`segment_body`** (process.py): the rig check's landmarks and joints come from `anim/blender_autorig.py`, whose dispatch now runs only as the main script. Each limb is cut by a plane at its root joint (neck, shoulder, hip), only inside a capsule around its bones and on its own side. Pieces beyond the plane that do not reach the limb's end stay with the torso. Cuts are capped flat (`_cap_cuts`), and the parts are named by anatomy.
- **`outline_kept`** adds `*_holes`: source outline the new mesh does not cover but encloses on all four sides.
- **`LocalRetopo`** treats holes above `HOLES_MAX` (0.3%) as a lost shape and tries triangles.
- **`retopo_checks`** gates "see-through holes (worst view)".
- **Watertight base:** remeshed finer (½, ⅓ voxel) when the base itself has holes.
- **UI "Model versions":** every version with a model in one dropdown, with a 3D view, download, "Use this one" (approve) and "Join all parts" (parts-edit merge into a new version).

## 3.16 Redesign Batch 2: the New Model workspace and per-workspace agents (23 Nov 2026)

The user's redesign brief (audit: [GODSEYE_REDESIGN_AUDIT.md](GODSEYE_REDESIGN_AUDIT.md), progress: [GODSEYE_REDESIGN_PROGRESS.md](GODSEYE_REDESIGN_PROGRESS.md)) puts a simple front door on this pipeline.

**Agent per workspace** (`pipeline/agent.py`)
- The AI agent plans, writes specs and prompts, and reviews. It is separate from the generation model and never claims to make geometry.
- Ids:
  - `auto`: local Qwen through routing, exactly as before;
  - `model:<registry key>`: an Ollama model on this PC or another host, or an OpenAI-compatible endpoint (keys stay in the backend);
  - `cli:<id>`: Claude Code, Codex, Kimi, Gemini CLI or OpenCode through `agents.py`. Read-only in the scratch folder, text only; the answer says how many pictures were not sent.
- Each workspace's choice is stored in settings `workspace_agents` (model3d, reference, texture, texture_fix, rig, motion, video, cad).
- `context.ask` routes a stage's request to its workspace's agent:
  - texture → texture;
  - rig and animation → rig;
  - everything else → model3d.
- An agent that cannot run raises `AgentError` with the reason. Nothing switches to another agent.
- API:
  - `GET /api/pipeline/agents` (workspaces, choices, every agent with status, local/cloud, pictures yes/no, context);
  - `POST /api/pipeline/agents/{workspace}`.

**New Model** (`pipeline/newmodel.py`)
- `GET /api/pipeline/new-model/options`: the generation models and what each really does.
  - `local_single`: TRELLIS.2 + Pixal3D. Image and text modes; makes its own colours.
  - `local_multi`: Hunyuan3D 2.0 multi-view. Missing views are drawn by MiniMax H3 at `view_mp`, 1.0 MP by default; that value used to be fixed in `jobs.py`, now it is a real parameter passed through `LocalHDMesh`.
  - `tripo_hd` and `tripo_smart`: cloud. Smart Mesh takes a polygon target.
  - Each comes with its availability and reason.
- `POST /api/pipeline/new-model/picture-prompt`: Text to 3D, step 1. The agent writes the picture prompt; the frontend then runs the existing `/api/jobs/image` and the user keeps or redoes the picture.
- `POST /api/pipeline/new-model`:
  1. validates generator, mode, textures and agent (409 with the reason, never a switch);
  2. creates the project;
  3. runs the reference stage.
  - **Only if every reference gate passed**, it approves that version, with the note that pressing Generate was the user's approval. A failing reference returns `started: false` and the reason; nothing is generated.
  - Then a background task: the agent writes the spec (a failure is recorded and generation continues), then the geometry run(s) start (1–4 variants). They run one after the other, so a local agent and the 3D generator never hold the GPU together.
  - Textures are never generated here. `textures: off` (default) opens the model untextured (Solid). `generator` shows TRELLIS.2's own colours, as a draft.
- `GET /api/pipeline/gallery`: projects (thumbnail, status, generator) and every reference picture, for the main 3D screen.

**Frontend**
- `NewModel.tsx`:
  - **Reference (left):** Image / Multi-view / Text modes; drop, click or paste anywhere; four view slots; Replace and Remove; the agent writes the picture prompt; pictures made are shown to pick from.
  - **Configuration (right):** AI agent (`AgentSelect.tsx`), 3D generation model, generation mode, quality (variants, drawn-view resolution only where real), geometry (polygon target only for Smart Mesh), texture generation (Off by default), Advanced folded.
- `ThreeD.tsx` main screen:
  - **New model** as the primary button; search;
  - shelves: Recent, Projects (model history), Library (generated assets), References;
  - the older one-step flow stays as "One-step game mesh".
- `InspectViewer` takes `initialLook`; geometry of a textures-off project opens in Solid.

## 3.17 Redesign Batch 3: the Geometry workspace (11 Dec 2026)

**Optimise stage** (`optimise`, version kind `optimised_mesh`, group geometry; optional, after repair)
- Script: `backend/blender/optimise_mesh.py`. Provider: `LocalOptimise` (a job). Launcher: `validators.optimise_file`.
- Operations, always in this order:
  - merge by distance (tolerance, default 0.1 mm; also deletes duplicated faces);
  - remove degenerate faces;
  - remove loose pieces (under 0.2% of the faces, never the largest);
  - normal correction;
  - limited dissolve (angle; keeps UV seams and material borders);
  - planar (Blender's planar decimation);
  - collapse decimation to a triangle target;
  - voxel remesh: only when listed. It reports that features under about 2 voxels were lost, and it drops colours and UVs.
- **Decimation triangulates first:** collapse on the n-gons a dissolve leaves behind tore 267 open edges into the chest; on triangles it kept 0–2.
- Every step records triangles, faces, vertices, pieces and open edges.
- The result is measured against its input both ways, on 30,000 sampled surface points:
  - input → result: lost parts and holes;
  - result → input: spikes.
- **Gates** (`validators.optimise_checks`):
  - surface kept: p95 ≤ 0.5% of the size; 1% for a voxel remesh;
  - parts lost: ≤ 0.2% of the input's surface farther than 1% of the size;
  - spikes: max ≤ 2% of the size;
  - size kept: ≤ 1%;
  - open edges and non-manifold edges no more than the input's (the same inspection on both).
  - Reported only: triangles against the target, pieces, warnings.
- **Polygon presets** (`providers.OPTIMISE_PRESETS`, in triangles): Original (none), High detail 500K, Balanced 100K, Optimised 30K, Low poly 5K.
  - The UI keeps the user's edited targets in the browser.
  - The result's real count is measured and shown. A target is never a promise.

**Measured on the treasure chest's HD mesh** (699,261 triangles, 1.49 m)

| Run | Time | Triangles | Surface moved (p95 / max) | Notes |
|---|---|---|---|---|
| Clean-up + decimate to 100K | 35 s | 99,999 | 0.09 / 0.45 mm | Merge by distance joined 50,958 seam-split vertices: 1,314 pieces → 1, 99,755 open edges → 2 |
| Limited dissolve + 30K | 26 s | 30,000 | 0.42 / 1.67 mm | 0 open edges after triangulating first |
| Planar | 35 s | 249,515 (108,347 n-gons) | 0.38 / 1.41 mm | Split into 2 pieces |
| Voxel remesh at 4 mm | 9 s | 399,420 | 1.43 / **32.1 mm** | 0.36% of the surface lost: the gate refuses it, as it should |

**Automatic preset** (`pipeline/geometry.py`)
- `POST /api/pipeline/projects/{pid}/geometry/auto {steps, optimise, retopo, uv}` runs inspect → repair → optimise → retopo → uv, in that order, as a background task.
- Repair runs only when the newest inspection's repair plan is not empty.
- A step's output is approved only when every gate passed. The user's Start is that approval; the note says so.
- The first failed, blocked or empty step stops the chain and gives the reason.
- Progress is kept in the project state `geometry_auto` (status, step, done, error).
- `GET /api/pipeline/geometry/options` lists every operation, the stage that really runs it, and the presets.

**TRELLIS.2 geometry only** (issue #58: `comfy.geometry_only`, `prune_to`)
- The saved model is rewired to the smoothed, decimated mesh (node 238), and every node only the texture needed is pruned: 66 → 42 nodes (sampler, decode, UV unwrap, three bakes, texture application). Node types are checked first.
- That branch took 2 min 46 s of 7 min 43 s on the chest.
- New Model's texture setting:
  - `off` (default): colours kept as the Textures step's source;
  - `geometry`: no texture branch;
  - `generator`: shows the colours.

**Frontend**
- `GeometryWorkspace.tsx`:
  - the measurements of the current mesh;
  - Validate;
  - Manual / Automatic preset;
  - `OptimisePicker`: presets with editable targets, every operation with what it does, a voxel warning, tolerances;
  - `OptimiseControls` in the optimise stage.
- The project view has **workspace tabs**: Generate, Geometry, Topology, Textures, Rig & animation, Export, All stages. It opens on the tab of the next required stage.
- `InspectViewer` looks: Solid, Wireframe, Textured, **Normals**, **Faces** (front blue, back red), **X-ray**.

## 4. Batches

| Batch | Delivers | Done when (tests) |
|---|---|---|
| 1 | Audit, Tripo research, hole diagnosis and fix, architecture docs | Research and diagnosis docs; rebuilt rock without holes; isolation job verified; pytest passes |
| 2 | `projects.db` tables, version store, stage runner and state machine, provider interface, context compiler, `/api/pipeline` | Unit tests for transitions, invalidation and resume after restart (Test D: kill the backend mid-run, restart, same state and files) |
| 3 | Reference stage (isolation and consistency warning in the UI, templates through H3 edit), HD generation as versions, variants, optional Tripo provider | Two variants generated and compared; original references and raw meshes stored with SHA-256 |
| 4 | Inspection report per version (all measures), repair operations with before/after measurement and rollback, gate | Test C: a defective mesh is detected, the original is kept, the repair is measured, and a worse repair is rolled back |
| 5 | Segmentation modes, Quick Cap part completion, part operations | Every part a closed volume (measured), or labelled open |
| 6 | Retopo and UV as their own stages, overlap and stretch metrics | Silhouette and thin-feature check after retopo; UV metrics recorded |
| 7 | Explicit texture stage (bake or Hunyuan3D 2.1 paint), texture versions, region edits | Test E: texture regeneration leaves geometry and UV hashes unchanged |
| 8 | Rig check, rig, joint deformation test, motion preview | A rig counts as passed only after measured joint deformation |
| 9 | Export formats, Unity, Unreal and Blender paths, round-trip compare | Test G: dimensions, triangles, materials, maps, hierarchy, skeleton and clips match after re-import |
| 10 | End-to-end regression A to G | All seven tests pass on this PC |
