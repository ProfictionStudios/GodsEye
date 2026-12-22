# 3D generation redesign: Batch 1 audit (23 Nov 2026)

The user's brief asks for a simpler 3D generation workflow:
- a New Model workspace;
- geometry first;
- optional topology;
- a Textures tab and a Texture Fixing tab;
- shadow removal;
- sliced generation;
- an export panel with LODs;
- multi-selection everywhere;
- an AI agent chosen per panel.

Batch 1 inspects what exists and finds the cause of the texture artefacts in the user's Unity screenshot. Progress per batch: [GODSEYE_REDESIGN_PROGRESS.md](GODSEYE_REDESIGN_PROGRESS.md).

## 1. The texture artefacts in Unity (the "rock" chest)

**Where the files came from**
- Unity project `E:\trial\ai local` (URP, 6000.6.4f1), folder `Assets/GodsEye/rock`.
- God's Eye asset project `52322978a36f4452` ("rock"; a wooden chest with gold bands), exported on 23 Nov 2026 with the Unity URP preset (export v2, engine package `rock_URP.unitypackage`).

**How the maps were made**
1. TRELLIS.2 single-view model with its own PBR maps: 4096 base colour, 4096 occlusion / roughness / metallic, 2048 normal.
2. Repair.
3. QuadriFlow retopology: 29,227 quads.
4. Smart UV Project: **508 islands**, island margin 0.00098 (about 4 px at 4096), 66% of the texture used.
5. Cycles bake of the TRELLIS maps onto those UVs at 4096, **bake margin 16 px**.
6. The Unity packager (`app/unitypkg.py`) wrote `_BaseColor`, `_Normal`, `_MetallicSmoothness` (R metallic, A = 1 − roughness) and `_Occlusion`. It copies the baked pixels unchanged.

Maps side by side: [evidence/unity_rock_maps.png](evidence/unity_rock_maps.png). Reference next to God's Eye's own render of the bake: [evidence/rock_ref_vs_bake.png](evidence/rock_ref_vs_bake.png).

### Cause 1, measured: the empty texture space is black, glossy and fully occluded

34% of each 4096 map lies outside the UV islands. The 16 px bake margin fills part of it; the rest is **black** in base colour and AO, and **smoothness 1** in the metallic map's alpha (0.57–0.66 of the outside texels).

Unity builds mipmaps by averaging, so far enough down the chain the empty texels mix into the islands. Measured on the real UV layout: each map's mip chain was compared with a copy padded properly (push-pull fill), on texels covered by islands.

| Mip (size) | Base colour texels off by > 5% | Base colour darker by | Smoothness off by > 5% | AO texels off by > 5% |
|---|---|---|---|---|
| 256 px and up | ≤ 0.1% | 0% | 0% | ≤ 0.2% |
| 128 px | 2.9% | 0.4% | 1.5% | 4.4% |
| 64 px | 11.5% | 2.2% | 8.7% | 14.4% |
| 32 px | 21.8% | 4.7% | 16.9% | 26.7% |

What it looks like: up close (mips 0–3) the margin protects the islands. When the chest is small on screen, as in the user's Game view, or far away, the edges of every island turn dark and shiny. Thin islands (the gold bands, the trim) are hit hardest.

**Fix (Batch 5):** after every bake, fill all empty texels of every map with push-pull padding, so empty space carries its neighbours' values. The packer then inherits clean maps.

### Cause 2, measured by the bake itself: 508 islands and 6,511 seam edges with colour jumps

The texture stage's seam check reported a mean colour difference of 0.033 across seams and **p95 0.135**. About 1 seam edge in 20 shows a 13%+ jump in colour, enough to see as a line up close.

The number of islands is the root: Smart UV Project at an 80° angle limit cut the quad mesh into 508 pieces.

**Correction (Batch 5, 22 Dec 2026):** measured at the bake's own 4096 px, the colour across these seams was already continuous (p95 0.017, mean 0.0066). The check above ran at 512 px, where each sample averages an 8×8 block that also takes in the black empty texels and neighbouring islands, which is cause 1, and is fixed by the padding. A seam blend was built, measured (full-resolution p95 0.017 → 0.022, slightly worse) and is off by default.

**Fixes (Batches 3 and 5):**
- fewer, larger islands (a UV option, measured by the existing island and stretch checks);
- a seam repair that blends across seam edges;
- dilation across seams.

### Ruled out (measured)
- **Import settings:** base colour sRGB on; metallic / AO / normal sRGB off; the normal map is imported as a normal map; no alpha-is-transparency; mipmaps on, bilinear, aniso 4. All correct.
- **Normal map and tangent space:** LOD0 reaches Unity as 58,454 triangles, the same triangles the bake used (the GLB the bake read holds only triangles). Unity recalculates tangents with MikkTSpace, as Blender does. The normal map is OpenGL (Y+), which Unity expects.
- **LOD UVs:** collapse-decimated LOD1–3 keep their UVs. Even LOD3 has only 0.16% of its triangles with outlier texel density (0.12% of the area), and 0.09% flipped.
- **Low-resolution source:** TRELLIS.2 gave a 4096 colour map.
- **Metallic 0 / 1:** the gold bands are metal in the reference, so metallic = 1 there is right.

### Not measured yet
- **Baked lighting in the base colour.** TRELLIS's colours may carry shading from the reference picture. This belongs to Batch 5 (shadow and lighting removal, with before/after).
- **Per-LOD textures and compression:** every LOD uses the same 4K maps, uncompressed in the Default platform. That is a performance issue, not a visual one (Batch 7, texture downscaling).

## 2. What exists today

### 3D page (`frontend/src/components/ThreeD.tsx`)
- **Library:** a grid of finished models (`ModelCard`) with three buttons: Asset Pipeline, All Sides, New model.
- **New model** (the one-shot flow):
  - picture or description, one or multi view;
  - game-mesh options: budget, textures, normal map, colours, smoothing, parts;
  - Unity hand-off and Blender hand-off;
  - "Generate 3D model" **retopologizes and bakes textures by default**; "Generate only" keeps the raw generator output.
- **Model view:** viewer with wireframe, shading, grid, LODs, collision, UV and reference tabs; part editing (move, rotate, scale, pivot, undo); rebuild; Unity check.
- **Asset Pipeline** (`AssetPipeline.tsx`): the staged, versioned workflow built in pipeline Batches 1–10, geometry first.
  - Stages: reference → HD mesh (or Smart mesh) → inspect → repair → segment → retopo → UV → texture → rig → animation → export.
  - Every output is a version with measured checks, approvals and stale marking.
  - The Model versions dropdown browses every mesh version.
  - **Most of the brief's workflow already exists here**; the problem is that it is not the simple front door.
- **All Sides** (`AllSides.tsx`): six consistent views, then a model.

### Generation backends (`backend/app/pipeline/providers.py`)

| Stage | Local | Cloud (optional) |
|---|---|---|
| Reference | BiRefNet mask (`LocalReference`) | |
| HD mesh | `LocalHDMesh`: TRELLIS.2 single view, Hunyuan3D-2mv multi view; `LibraryImport` | `TripoMesh` v3.1 |
| Smart mesh | none | Tripo P2 |
| Text to 3D | the old flow: text → picture → 3D (`prompt3dJob`) | |
| Inspect, repair, segment, retopo, UV | Blender: measured checks; repair ops; volume / character segmentation; QuadriFlow or collapse decimation; Smart UV | |
| Texture | `LocalTextureBake` (colours from the model / views / picture); `LocalTextureEdit` (region edit, MiniMax H3 on a side render, projected back) | `TripoTexture` |
| Rig, animation | auto-rig, Mesh2Motion, MoMask, studio motion | Tripo rig / retarget |
| Export | `BlenderExport`: glb, gltf, fbx, obj, stl, usd, blend; presets generic / unity / unreal / blender; read back and compared; engine packages with LOD0–3 and collision | |

**Missing**
- A local text-prompted texture **generator**: the bake takes colours that already exist; MiniMax H3 only edits regions.
- 3MF export.
- Texture downscaling.
- Per-LOD textures.
- Decimation presets as their own versions: decimation exists inside retopo and LODs.
- Planar / limited-dissolve simplification.
- Sliced generation.
- Shadow removal.
- Texture padding.

### Agents (`backend/app/agents.py`, `backend/app/core/`)
- **CLI agents**, each the vendor's own CLI with its existing login, read-only in a scratch folder, enabled in Settings: Claude Code, Codex (OpenAI), Kimi, Gemini CLI, OpenCode.
- **LLM providers:** Ollama on this PC, and OpenAI-compatible endpoints with keys kept on the backend (DPAPI). Role pins exist (`core/roles.py`).
- **The pipeline's LLM calls** (`pipeline/context.py` `ask`) always use local Qwen through Ollama. **No panel has its own agent selector**; Chat and Code have one.

### Asset grids
About 11 screens show grids: the 3D library, Media, Model Manager, pipeline versions, Export Studio, Integrations, settings (Agent Manager, 3D benchmark, GPU), Perf and Admin. **None supports multi-selection**: single click only; delete is per item, with a dependency check on 3D models (`modelUsage`).

## 3. Plan per batch (what is reused and what is new)

| Batch | Reuse | New |
|---|---|---|
| 2 New Model | `AssetPipeline` projects, stages and providers; upload; the old flow's text→picture | A clean front door: New Model workspace (Reference left, Configuration right), generation-model list from the stage providers (only what is available), agent selector, **textures off by default**, hand-over into the pipeline project |
| 3 Geometry / topology | inspect, repair, retopo, UV, Model versions | Manual / automatic operation checklist; decimate, planar and limited-dissolve presets as versions showing actual counts; inspection views (orientation, normals, x-ray) |
| 4 Textures | texture stage, region edit, Tripo texture | Prompt and reference-image inputs passed as images; per-map previews and per-map regenerate where a backend supports it; texture history |
| 5 Texture fixing | map checks, seam check, region edit | **Padding fix (cause 1)**, seam blend (cause 2), per-map corrections, before / after, shadow and lighting removal for references (a real model; researched first) |
| 6 Sliced | segment, parts versions | Spatial slicing with shared coordinates, seam handling, assembly, per-slice regeneration where a backend allows |
| 7 Export | `BlenderExport`, engine packages, LODs | LOD settings per level, texture downscaling per LOD (copies, master untouched), selected-part export, 3MF if Blender writes it correctly |
| 8 Multi-selection | per-item delete with dependency check | One shared selection component for every grid, plus a contextual toolbar |
| 9 Agents | `agents.py`, core providers, role pins | Per-workspace agent setting (stored per panel), separate from the generation model; pipeline `ask` routed to the chosen agent; connection errors shown, never a silent switch |
| 10 Regression | the regression runner | Every batch's operations tested in the real app |
