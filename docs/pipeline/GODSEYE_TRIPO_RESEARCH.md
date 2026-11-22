# Tripo research for God's Eye

Written 22 Nov 2026 (Batch 1). It covers what Tripo publicly documents about its workflow and API, and what that means for God's Eye.
We study the **public workflow** only. Tripo's neural networks and internal processing are not public, and nothing here claims to know them.

## Sources and method

| Source | How it was read | Date shown on the pages |
|---|---|---|
| Product docs, `www.tripo3d.ai/product-doc/...` (13 pages: H Series, P Series, Image Preparation, Image to 3D, Multi-View to 3D, Retopo, Smart UV, Texture & PBR, Segmentation, Rigging & Animation, Export & DCC, Game Assets, 3D-printing) | In the built-in browser. A plain HTTP fetch was refused with HTTP 403. | "October 2026" |
| API docs, `developers.tripo3d.com/en/docs/...` (22 pages: introduction, quick start, task lifecycle, models and versions, text/image/multiview-to-model, image-to-multiview, texture, segment, smart segment, complete, decimate, uv, convert, rig, retarget, files, rate limits, error handling, billing, changelog) | HTTP fetch, all 22 returned 200 | changelog up to 2026-11 |

Not read: the API's P-series generation pages, rig-check page, webhooks, presigned upload, import, refine, stylize, the pricing page, and Tripo Studio itself. No Tripo account was used, so **nothing below was observed in the running product**. The "Observed" column is therefore empty throughout; everything is either documented or marked as an inference.

Labels used below: **[Doc]** = stated in the documentation (product page or API page). **[Inf]** = our inference. **[Rec]** = recommendation for God's Eye.

---

## 1. Tripo's user workflow [Doc]

1. **Image preparation** (optional): the 3D Workspace "Image Generation" tab.
   - Inputs: a text prompt, a reference picture, or a template.
   - Image models: GPT Image 2.5 Sunburst, GPT Image 2, Nano Banana Pro, Nano Banana 2, Midjourney v8.2.
   - Settings: aspect ratio 1:1, 16:9, 9:16, 4:3 or 3:4; 1 to 4 images; optional 4K.
   - Templates:
     - Character Extraction, Head Extraction, T Pose, Character Completion, Variants;
     - 3D Enhance, 3D Print-Ready (white model), Photo to Figure, Asset Extraction.
   - Extras:
     - Multi-view Generation (front, left, back and right from one image);
     - Edit Image;
     - Cutout ("splits into 1-10 transparent PNGs");
     - Batch to 3D;
     - 4K Upscale.
   - "Send to 3D" moves an approved picture to generation.
2. **3D generation**: choose one of two paths.
   - **Best Quality** = HD Model = **H Series**.
   - **Clean Topology** = Smart Mesh = **P Series**.
   - Input is a single image, multi-view (2 to 4 images, front required), text, or a batch. Image and text cannot be combined in one generation.
3. **Inspection** in the 3D viewer:
   - Wireframe, to check topology.
   - Hologram shader, to "see through outer surfaces to inspect internal structure".
4. **Post-processing modules**, each started on its own:
   - Retopo;
   - Smart UV;
   - Texture & PBR;
   - Segmentation, with Quick Cap or AI Completion of parts;
   - Rigging & Animation.
5. **Export & DCC Bridge**:
   - Formats: FBX, OBJ, GLB, USDZ, STL, 3MF.
   - Bridges: Blender, Unity, Unreal 5.4+, Maya 2022+, 3ds Max, ZBrush, Godot 4.6+, Cocos 3.8.5+, Roblox Studio, SketchUp.

The workflow pages (Game Assets, 3D-printing) select only the stages they need:
- **Game character**: T-pose reference → Smart Mesh → inspect → PBR texture plus brush edits → Auto Rig → export or Unreal bridge.
- **3D print**: HD Model (multi-view for accuracy) → check thin features, open surfaces and non-manifold areas → completion tools → STL, 3MF or OBJ.

---

## 2. Stage by stage

| Stage | Input [Doc] | Options [Doc] | Output [Doc] | Optional / repeatable [Doc] | API [Doc] |
|---|---|---|---|---|---|
| **H Series (HD Model)** | One image (PNG, JPG or WebP; product page recommends at least 512 px, API at least 256 px; max 20 MB), multi-view (2 to 4), or text | Version H3.1 (flagship), H3.0, H2.5; texture 2K, 4K or 8K; Ultra on or off; Triangle or Quad; Remove Lighting; PBR | About 2 million faces, textured, in "a few minutes" | Texture can be redone later | `POST /v3/generation/image-to-model`, `.../multiview-to-model`, `.../text-to-model` |
| **P Series (Smart Mesh)** | One image, multi-view, text, or a batch | P2.0: quad and triangle, up to 50K triangles or 25K quads, 10 to 40 s. P1.0: triangles only, up to 20K, about 2 s. Default 5,000 (page) or 10,000 (Image to 3D page). 1, 2 or 4 variants with their own poly counts. Symmetry "is auto-detected, not a toggle" | Untextured geometry ("pure geometry") | "Retopo is usually not needed for … P Series output"; "Smart Mesh / P Series output cannot be retopologized" | Same endpoints with `model = P2-20260801` or `P1-20260311`. P2: 48 to 50,000 triangles or 48 to 25,000 quads. 100 credits without texture, 110 to 130 with texture (changelog) |
| **Image to multiview** | One image | none documented | Front, left, back and right view URLs | — | `POST /v3/generation/image-to-multiview`. Its task ID can feed `multiview-to-model` |
| **Retopo** | A high-poly model, generated or uploaded | Quad or Triangle; 500 to 50,000 (Studio); optional "Smart Mesh P1.0" toggle | Low-poly mesh. **"Retopo changes the mesh, which invalidates UV mapping"**, so textures must be re-applied | Repeatable: change the poly count and retry | `POST /v3/mesh/decimate` (`highpoly_to_lowpoly`). v3.0: 35 credits (triangles) or 40 (quads), with `smart_uv`. v2.0: 30. v1.0: 10. v2/v3 limits: 500 to 20,000 triangles or 500 to 10,000 quads. v1.0: up to 2M triangles or 150K quads |
| **Smart UV** | Mesh up to **80,000 triangles or 40,000 quads** (Studio); API: up to 80,000 equivalent triangles, and larger inputs fail with a refund | No settings ("Retry generates a different layout") | New UVs and a 2D atlas preview. **Existing textures are discarded** | Retry | `POST /v3/mesh/uv`, 20 credits. `bake=false` returns UVs only |
| **Texture & PBR** | Any model, Tripo or uploaded; text prompt or reference image | 2K, 4K or 8K (2048, 4096, 8192 px); Remove Lighting. API: `texture_quality` fast, standard, detailed or extreme (8K); `texture_version` v3.5-20260815 (current), v3.0, v2.5; `delight`; `texture_alignment`; `part_names` | Maps listed in Studio: Base Color, Normal, Roughness, Metallic (4 maps). **No height, emission or AO map is documented** | "Re-texture freely … without degrading the mesh" | `POST /v3/models/texture` (`texture_model`). The API's `images` parameter takes 2 to 4 views |
| **Segmentation** | Any model | Simple (3 to 6 parts), Balanced (6 to 15), Detailed (15+) | Colour-coded parts. "keeps the original model" | Repeat at another precision | `POST /v3/mesh/segment`. v1.0 is geometry based; v2.0-20260430 (beta) is semantic, with `segmentation_granularity` and `split_by_connectivity` |
| **Smart segmentation** | An image or a GLB plus a 4x4 transform | granularity coarse, medium or fine; hint | Mask, segmented model, plus a modelling step | — | `POST /v3/mesh/smartsegment` (example cost 85 credits) |
| **Part completion** | **Only the output of a segmentation task** (API) | Quick Cap ("instant, free … flat caps"); AI Completion ("may lose fine detail", subscription) | Closed parts | Docs advise Quick Cap first | `POST /v3/mesh/complete`, `completion_mode` `ai_completion` or `quick_cap`, `part_names` |
| **Rigging** | A recognisable humanoid or other creature; T-pose or A-pose advised | Studio: Humanoid or Others (quadruped, hexapod, octopod, avian, serpentine, fish-like). Presets: ActorCore, Mixamo, UE5 Mannequin, VRM 1.0, Unity Humanoid. API v3.0-20260909: `rig_type`, `spec` = tripo, mixamo, actorcore, unity, unreal, vrm | Skeleton and automatic weights | Manual weight editing "Not within Tripo Studio"; export to a DCC tool for that | `POST /v3/animations/rig-check`, then `POST /v3/animations/rig` (example 25 credits; the Studio FAQ says 20) |
| **Animation** | A rigged model | Motion library; **Text to Motion in Studio** | Animated model; FBX keeps the clips | — | `POST /v3/animations/retarget`: presets only, up to 5 per task. **No text-to-motion endpoint is documented** |
| **Export** | Any model | FBX, OBJ, GLB, USDZ, STL, 3MF; include textures, rig, animation | Files, or a DCC Bridge transfer | "export is one model at a time" | `POST /v3/models/convert` (GLTF, FBX, USDZ, OBJ, STL, 3MF). Options include `pivot_to_center_bottom`, `scale_factor`, `flatten_bottom`, `texture_size`, `fbx_preset` and `texture_packaging` |

### Dependencies [Doc unless marked]
- Retopo invalidates UVs and textures.
- Smart UV discards textures, needs at most 80K triangles or 40K quads, and the docs say to run Retopo first when the mesh is above that.
- Texture comes after UV.
- Part completion needs a segmentation result (API).
- Rig-check comes before rig. Retarget needs a rigged model, from the rig task or a later task on it.
- P Series output cannot be retopologized.
- Batch export is not available.
- [Inf] Every post-processing stage creates a new model version; the docs say segmentation "keeps the original model".

### Documented failure cases and limitations [Doc]
- **Generation:**
  - "Single subject per image"; "Multiple objects generated as one: use one subject per image".
  - Front-only input "forces the model to guess the back".
  - Inconsistent multi-view sets give seams, invented sides, or a lopsided mesh.
- **P Series:**
  - Vertices of parts may not be welded ("Merge by Distance").
  - Clothing can intersect the body.
  - OBJ and GLB may triangulate on export.
- **Retopo:** thin features (horns, fingers) are lost at low poly counts.
- **Segmentation:** over- or under-splitting; open surfaces after splitting; AI Completion loses detail.
- **Rigging:** shoulder deformation, jittery clips; hair cannot simulate.
- **API:**
  - Model URLs expire 5 minutes after success.
  - `export_orientation` can give a wrong orientation while the task still reports `success`.
  - Error code 2018 "Model too complex".

---

## 3. Model versions [Doc]

| Family | Studio name | API id | Notes |
|---|---|---|---|
| H3.1 | Best Quality (flagship) | `v3.1-20260211` | Up to 1.5M triangles (standard) or 2M (ultra), 150K quads |
| H3.0 | | `v3.0-20250812` | Up to 1M (standard) or 2M (ultra) |
| H2.5 | | `v2.5-20250123` | Up to 500K; the only H version that free users can export |
| P2.0 | Clean Topology | `P2-20260801` | Quads and triangles, up to 50K triangles or 25K quads |
| P1.0 | (legacy) | `P1-20260311` | Triangles only, 50 to 20K; no quad, smart_low_poly, generate_parts or geometry_quality |
| Texture | | `v3.5-20260815` (default since 2026-11), v3.0, v2.5 | `delight` exists in v3.5 only |
| Segment | | `v1.0-20250506`, `v2.0-20260430` (beta, semantic) | |
| Rig | | `v1.0-20240301` (default, biped), `v2.5-20260210`, `v3.0-20260909` (recommended for humanoids) | |
| Retopo | | v1.0, v2.0 (default), v3.0 | |

Generation-time options on the H endpoints [Doc]:
- `quad` (forces FBX; 10,000 faces if no limit is set);
- `smart_low_poly` (500 to 20K triangles or 500 to 10K quads; "complex inputs may fail");
- `generate_parts` (needs texture off and PBR off);
- `geometry_quality` standard or detailed;
- `auto_size` (real-world metres);
- `export_uv`.

## 4. API mechanics [Doc]

**Requests and auth**
- Base URL `https://openapi.tripo3d.com/v3`.
- Header `Authorization: Bearer <key>`; the key is shown once in the Tripo Console.
- Responses use the envelope `{code, data}`; errors add `message`, `suggestion` and `request_id`.

**Tasks**
- Every operation is an asynchronous task that returns `task_id`.
- Poll `GET /v3/tasks/{id}` every 1 to 2 s (Quick Start: no more than 1 request per second), or use a webhook.
- Statuses: `queued`, `running` (0 to 100), `success`, `failed`, `cancelled`. Treat unknown values as still running, with a timeout.

**Files**
- Upload with `POST /v3/files`: images JPEG or PNG up to 20 MB; models GLB, GLTF, FBX, OBJ or STL up to 150 MB.
- Files over 60 MB use presigned upload.
- `file_token` goes into `input`.

**Limits**
- Rate limits are per key; HTTP 429 returns code 1007, with `X-RateLimit-*` headers.
- Concurrency per account and category; HTTP 429 returns code 2000 with `Retry-After`.

| Category | Default concurrency |
|---|---|
| H generation | 10 |
| P generation | 5 |
| Image generation | 1 |
| Animation | 10 |
| Model processing | 5 |
| Mesh operations | 10 |

**Credits**
- Credits are frozen when a task is created, charged on success, and released on failure or cancel.
- `GET /v3/account/balance`, `/usage` and `/usage/history` report balance and usage.
- From 1 Dec 2026 the console shows RMB at 1 credit = ¥0.07.

**Errors**
- 2 / 1002: authentication.
- 1004: bad parameter.
- 2008: content policy.
- 2010: insufficient credits.
- 2015: version deprecated.
- 2018: model too complex.
- Retry 429 and 500 with exponential backoff, up to 5 times. Never retry 400, 401 or 403.

## 5. What Tripo does not disclose [Doc / Inf]
- The network architectures and training data of the H, P, texture, segmentation, completion and rig models.
- How Smart Mesh produces its topology, and how Smart UV places seams ("no manual UV settings").
- The text-to-motion model (Studio only).
- Numeric rate limits.
- Prices for many tasks: some only appear as `credits_consumed` examples, and the rest are on the pricing page.
- Whether segmentation parts are closed volumes before completion. [Inf] They are not, since completion exists to close them.

## 6. Studio and API differences [Doc]

| Feature | Studio | API |
|---|---|---|
| Text to Motion | Yes | No; presets only |
| Magic-brush texture edits ("brush editing", Game Assets page) | Yes | No endpoint found |
| Image templates (T pose, extraction) | Yes | Plain text-to-image and image-to-image models |
| Retopo range | Up to 50K | v2 and v3 up to 20K triangles or 10K quads; P2 generation reaches 50K |
| Texture maps | 4 (base, normal, roughness, metallic) | `pbr` flag; maps not listed |
| Rig cost | 20 credits (FAQ) | Example shows 25 |
| Export formats | GLB, OBJ, FBX, USDZ, STL, 3MF | Also GLTF |
| Batch | Batch to 3D (10 to 30 images by plan) | Per-task concurrency |

---

## 6b. Local "Smart Mesh" candidates (search of 22 Nov 2026, Batch 3)

No installed local model generates native low-poly or quad topology. One web search found recent research on native quad and quad-dominant generation:
- QuadGPT, ICLR 2026, from a point cloud ([arXiv 2509.21420](https://arxiv.org/abs/2509.21420v2));
- QuadLink ([arXiv 2605.16813](https://arxiv.org/abs/2605.16813));
- Mesh-Pro;
- Hunyuan TopGen;
- a Meshy paper whose authors say code and weights "will be available".

None of the results confirmed downloadable weights that run locally today, and no license was confirmed. MeshAnything and BPT appear only as citations.

**Status:** candidates to check one by one, by repository and license. Nothing has been downloaded; a download needs the user's yes. Until one is proven, the Smart Mesh stage uses only the optional Tripo P2 provider, and the HD mesh plus retopo path covers production meshes.

## 7. What this means for God's Eye [Rec]

1. **One subject per picture.** Tripo's own top tip matches the defect we measured: a picture with two views of one rock produced a hollow skin. God's Eye now isolates the largest subject before single-view generation. See [GODSEYE_HOLE_DIAGNOSIS.md](GODSEYE_HOLE_DIAGNOSIS.md).
2. **Keep the H and P distinction as two output kinds,** not two vendors:
   - "HD source" = the generator's raw mesh (TRELLIS.2, Hunyuan3D 2.0 multi-view, Hi3DGen), kept unchanged.
   - "Production mesh" = the quad or triangle game mesh.
   - Locally no generator produces native low-poly topology, so for now the production mesh comes from the Retopo stage (QuadriFlow, or decimation for hollow skins). An optional Tripo provider could supply P2 meshes.
3. **Mirror Tripo's invalidation rules in the version graph:**
   - a new geometry version invalidates its UVs and textures;
   - a new UV version invalidates its textures;
   - a texture version records the exact geometry and UV version it was made for.
4. **Mesh-first:**
   - Tripo P outputs untextured geometry, and its texture stage is separate.
   - God's Eye currently bakes colours during the game-mesh rebuild. Batch 7 moves that behind an explicit **Generate Textures** button.
5. **Part completion operates on segmentation output only**, as in Tripo. Offer Quick Cap (deterministic, Blender) first and AI completion second, matching Tripo's own advice.
6. **Smart UV limits.** Unwrap only meshes up to about 80K triangles (Tripo's own limit), and unwrap after retopo. God's Eye already unwraps the game mesh only.
7. **Optional Tripo provider.** The v3 API is a practical integration route:
   - per-task endpoints, a file-token upload, polling, and documented errors and concurrency;
   - an API key stored with DPAPI like other keys, off by default, blocked by local-only mode;
   - credits shown per task;
   - files downloaded at once, because URLs expire after 5 minutes.
