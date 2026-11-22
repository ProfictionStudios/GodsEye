# God's Eye upgrade: audit and milestone plan

Milestone 1 of the "complete product upgrade" brief. Written 18 Nov 2026 from the code and from runs on this PC
(RTX 3090 24 GB, Ryzen 9 5950X / 32 threads, 64 GB RAM, Windows 11). Everything below was checked, not assumed;
where something was not checked it says so.

Source backup taken before any upgrade change: `E:\GodsEye\exports\app-backups\20261118-210207` (74 files).
The app folder is **not a git repository**, so this backup is currently the only rollback point.

---

## 1. Architecture today

| Part | What it is | Size |
|---|---|---|
| Backend | FastAPI on 127.0.0.1:8700 (`backend/app`), own venv, SQLite (`E:\GodsEye\database\godseye.db`) | ~5,400 lines Python, ~100 routes |
| Frontend | React 19 + TypeScript 7 + Vite 8 + Tailwind 4 + three.js, built to `frontend/dist`, served by the backend | ~3,500 lines TSX |
| Chat / agents | Ollama (Demon models), `qwen.py` streaming, `intent.py` routing chat vs image/video/3D, `learn.py` memory | |
| Code tab | `codeagent.py` tool-calling agent (read/search/edit/write/run/process/web/MCP/Unity), approvals, backups, DEMON.md | 789 lines |
| Media | ComfyUI ("Davency", v0.45.6) through `comfy.py`; workflows are ComfyUI's own templates in `workflows/` | |
| 3D | Pixal3D + TRELLIS.2 in ComfyUI, then Blender 5.3 headless (`backend/blender/process.py`: repair, smooth, QuadriFlow retopology, bake, export GLB/FBX/OBJ) | |
| Jobs | in-memory queue (`jobs.py`), one heavy job at a time, GPU hand-off between Ollama and ComfyUI, progress over SSE | |
| MCP | `mcptools.py`: stdio + HTTP client, servers discovered from Claude Code / Claude Desktop / OpenCode configs | |

Pages: Chat, Code, Tasks, Images, Video, 3D models, Models, Settings, Folder (project) page.

## 2. What works (verified)

- Chat: streaming, history, folders/projects with MEMORY.md, search, rename/move/delete, edit a message, regenerate, copy, image attachments and paste, model + thinking selector, web search, local memory.
- Code agent: reads before writing, exact edits that keep line endings, syntax check after each edit (Python, JSON, JS, TS, bracket balance), self-review pass, terminal commands with approval cards, background processes with preview, MCP tools, context panel + compacting, per-project settings, backups of replaced files. Tested earlier with a harness on `qwen3.5:9b` and `qwen3.6:27b` (fix a bug and run unittest, rename across files, start a server and check it).
- Image: MiniMax H3 Image (4 MP) + edit, fallbacks Z-Image-Turbo / Qwen-Image-Edit. Video: MiniMax H3 with sound, fallback Wan 2.2. All four H3 modes tested today (see README).
- 3D: image -> 3D and text -> 3D, quad retopology to a polygon budget, colour + normal bake, wireframe preview, GLB/FBX/OBJ + zip export, grid of models with view/delete, rebuild with new options.
- Task manager: running/queued/recent jobs, cancel, real stage messages from ComfyUI/Blender.

## 3. Defects found (with evidence)

### 3D generation (highest impact on "usable assets")
| # | Defect | Evidence |
|---|---|---|
| D1 | Text-to-3D never checks the reference picture's **view**. The prompt asks for a three-quarter view; H3 rendered the shoe head-on, so only the toe was visible and the generator invented a heel-less lump. | `outputs/3d-models/brown_derby_shoe/reference.png`, `preview_wire.png` |
| D2 | **Single view only.** Unseen sides are guessed. The Pixal3D multi-view model (front/left/back/right) is downloaded but not wired; there are no front/side/back upload slots. | `workflows/3d_pixal3d_multi_views.json`, node 324 `Pixal3DMultiViewConditioning` |
| D3 | **No geometry acceptance gate.** A job reports "done" even when the raw mesh is open with 24% inconsistent faces, or (your screenshot) has floating fragments and a background slab. Nothing detects fragments, ground planes or holes before retopology. | shoe `report.json`: "169680 faces (24.3%) inconsistent on an open mesh" |
| D4 | **PBR maps are dropped by the game mesh.** The generator produces base colour, metallic, roughness and AO; the game-ready mesh keeps only base colour + normal. | `modern_dining_chair/textures/` has 2 maps; raw `occlusion_roughness_metallic.png` exists only in the source |
| D5 | When the model's outline does not match the reference (score 0.48), reference colours are skipped silently and generator colours are kept; no re-try, no warning in the UI. | shoe `retopo.reference_projection` |
| D6 | **Everything is one fused mesh**: no parts, hierarchy, pivots or per-part regeneration. | `verify.objects: 1` on every model |
| D7 | Follow-up prompts are taken literally: "alternate" produced "a single isolated **alternate** shoe". | job `90f4fd98bb074fe7` design prompt |
| D8 | Internal analysis, prompt design and candidate scoring use the chat default (`preferred_model = qwen3.5:9b`, the smallest model) instead of the best vision model. | shoe `analysis.model: qwen3.5:9b` |
| D9 | Viewer has wireframe, shading and stats, but no orthographic front/side/top views, no UV view, no part hierarchy. | `ModelViewer.tsx` |

### Coding agent
| # | Defect |
|---|---|
| C1 | **No automated tests anywhere** in God's Eye (backend or frontend), so regressions are only caught by hand. |
| C2 | God's Eye itself is not under git; no diff history, no rollback beyond file backups. |
| C3 | Agent has text search only: no symbol/reference search, no repository map step it must complete before editing. |
| C4 | No git tools (status, diff, branch, commit) and no **restore** of the backups it already makes (the UI only shows the backup path). |
| C5 | Build/test commands are chosen by the model each time; no detection of the project's own build/test commands and no automatic "build -> read errors -> fix -> rebuild" loop that stops only on a real pass. |
| C6 | No coding-specialised model is installed; all five Ollama models are general Qwen 3.x (all support tools, vision, thinking). Best local coder today: `qwen3.8:27b` (dense 27B, Q4_K_M). |

### Interface and models
| # | Defect |
|---|---|
| U1 | No right-hand context panel. GPU memory sits in a pop-up; **CPU % and RAM used are not measured at all** (`/api/system` only reports thread count and free RAM). |
| U2 | Code blocks have copy but **no syntax highlighting** (no highlighter in the bundle). |
| U3 | No conversation branching (regenerate replaces), no voice input, attachments are images only. |
| U4 | MCP servers are visible only inside the Code tab; no app-wide integrations view. |
| U5 | No per-task model assignment (chat / code / vision / prompt design / review); one default model serves everything (see D8). No Ollama load/unload controls or per-model context settings beyond the global `num_ctx`. |

## 4. Local model options checked (RTX 3090 24 GB)

| Need | Installed now | Candidates (from ComfyUI's own template index) |
|---|---|---|
| Image / edit | MiniMax H3 Image int8 (tested) | — |
| Video | MiniMax H3 + sound (tested) | — |
| 3D single view | Pixal3D + TRELLIS.2 | Hunyuan3D 2.1 (4.9 GB) |
| 3D multi-view | Pixal3D multi-view (downloaded, not wired) | Hunyuan3D 2.0 MV / MV Turbo (4.9 GB) |
| Missing views from one picture | MiniMax H3 edit can render side/back views | Qwen multi-angle template (31 GB, Qwen-Image-Edit) |
| Not suitable for game meshes | — | TripoSplat, Idol (Gaussian splats), MoGe (depth only) |
| LLM | qwen3.8:27b, qwen3.6:27b, qwen3.6:35b (MoE), qwen3.5:27b, qwen3.5:9b | a coding-tuned Qwen if one is published for Ollama (to check before downloading) |

TripoSR, Stable Fast 3D and InstantMesh are older than TRELLIS.2/Pixal3D and are not in the installed ComfyUI's
templates; they would need custom nodes. Not recommended unless a test shows a gain.

## 5. Milestones

Each milestone ends with: files changed, tests run, build status, open issues. Nothing large is downloaded without approval.

**M2 - Interface (now)**
- Three regions: left sidebar (new chat, search, projects, recents, workspaces, integrations, settings), centre, and a new collapsible **right context panel**: project, active model and whether it is loaded, GPU %, VRAM, RAM, CPU %, temperature, context use, MCP servers, running tasks, latest outputs.
- Backend `/api/system/live` with real CPU % and RAM (Windows API, no new Python package) plus Ollama's loaded models.
- Neutral graphite theme as the default (existing themes kept).
- Syntax-highlighted code blocks.
- Test: frontend build, endpoint check, visual check in the browser at desktop and narrow widths.

*M2 status (18 Nov 2026): done and checked in the browser at ~1,000 px and with the panel collapsed.*
- Right panel `frontend/src/components/RightPanel.tsx`: project (chat folder or Code folder), model with its friendly name, real loaded/VRAM state from Ollama, ComfyUI memory, GPU %, VRAM, RAM, CPU %, GPU temperature, context window (chat estimate or the Code session's real count), connections + MCP servers, running tasks, latest outputs (192 px thumbnails, ~3 KB each). Collapses to a rail with GPU % and a VRAM bar; slides over the page below 1,280 px; Esc closes.
- Backend `GET /api/system/live` (`backend/app/sysmon.py`, Windows API, no new package; ~0.6 s, mostly nvidia-smi) and `?thumb=` on `/api/assets/{id}/file` (cached JPEGs in `E:\GodsEye\cache\thumbs`).
- Sidebar: New chat, Search, workspaces (Code, Images, Video, 3D models, Tasks), Projects, Recents, Settings at the bottom; nothing removed.
- "Studio" neutral graphite theme, applied once as the new default; the five older themes remain in Settings.
- Code blocks: highlight.js 11.11.1 (20 languages incl. C#, C++, HLSL/shader as C-like, GLSL, Python, TS/JS, PowerShell, JSON, YAML); copy kept.
- Not done in M2 (moved to later milestones): conversation branching, voice input, non-image attachments, an Integrations page for MCP outside the panel. No "scheduled tasks" or "artifacts" entries were added because those features do not exist yet.

**M3 - Models and hardware**
- Task routing table (chat, reasoning, code, review, vision analysis, prompt design) with Automatic or a pinned model per task; every job shows the model it used; no silent fallback (fails with a clear message instead). Fixes D8, U5.
- Ollama panel: installed models with size/quantisation/capabilities, loaded models with VRAM, load/unload, per-model context length.
- Context length chosen from free VRAM; never two big models loaded at once (already enforced for ComfyUI vs Ollama).

*M3 status (18 Nov 2026): done and tested.*
- `backend/app/routing.py`: model catalogue from Ollama (`/api/tags` + `/api/show`): real capabilities, size, quantisation, architecture, MoE flag, max context, and an exact KV-cache size per token (hybrid `qwen35` layers handled; matches Ollama's own log for qwen3.5:9b).
- Task routes with Automatic or a pinned model: Conversation (= the existing default model setting), Programming, Code review, Image understanding, Prompt writing, Memory and summaries. Automatic avoids extra loads (review and memory follow the running model, prompt writing follows image understanding). A pinned model that is missing or lacks a capability stops the task with a fix-it message; tested for missing model, missing vision, and no capable model.
- Wired into: chat (default model), Code agent (default model, review pass, compaction), Code tab one-shot tasks, 3D reference analysis, prompt design, candidate scoring, memory extraction. Jobs and the agent say which model they used.
- GPU fit: VRAM budget = total minus what other programs hold; Ollama's `/api/ps` size was found to leave out 2-5 GB (KV cache and buffers), so a calibrated estimate is used instead (measured with nvidia-smi: qwen3.8:27b 17.9 / 19.5 / 21.2 GB at 8k / 32k / 57k vs estimate 18.0 / 19.8 / 21.5). Context is capped so the model stays on the GPU (e.g. 131k asked -> 60k for the 27B) unless Combined mode is on.
- One large Demon model at a time: other models are unloaded before one loads. Helper calls reuse the loaded context, so memory extraction no longer reloads the chat model after every reply, and the 3D steps share one load (analysis 11.4 s with load, then prompt 3.4 s, scoring 2 pictures 4.8 s).
- Settings > Models: routing table, per-model cards (capabilities, GPU fit, per-model context, load/unload, delete), and the Ollama server's own settings read from its log (flash attention off, KV cache f16 today; how to enable q8_0 is explained, nothing is changed automatically).
- Endpoints: `GET /api/models/routing`, `POST /api/ollama/load`, `POST /api/ollama/unload` (refused while an image/video/3D job runs).
- Not done: automatic switching to a "reasoning" model mid-chat (a chat keeps the model it was started with); a dedicated coding model is not installed (none checked for download yet).

**M4 - Coding agent**
- Mandatory repository map before the first edit (languages, entry points, build/test commands found in package.json, *.csproj, pyproject, CMake, Unity ProjectSettings).
- Symbol/reference search (ripgrep + language-aware patterns), git tools (status/diff/branch/commit with approval), one-click restore of a turn's backups.
- Verify loop: run the detected build/tests after edits, read the real errors, fix, re-run; report pass/fail exactly. Unity mode reads the project's Unity version and packages first.
- Add a backend test suite (pytest) for the agent's file tools and job builders, and a smoke test for the frontend build.

*M4 status (18 Nov 2026): done and tested.*
- Repository map (`backend/app/repomap.py`): languages, frameworks, entry points, tests, and build/test/lint/run commands taken only from the project's own files (package.json scripts with the right npm/pnpm/yarn/bun, pytest/unittest, .sln/.csproj, cargo, go, CMake), Unity version, render pipeline, input handling (from the compiler defines) and packages, git branch/dirty state. It is in the agent's instructions every turn and shown in the Code tab's Tools panel.
- Unity C# compile check (`backend/app/unitycheck.py`): compiles changed scripts with the .NET SDK's Roslyn against the project's own .csproj (sources, defines, LangVersion, references, Unity source generators) and `Library/ScriptAssemblies`; output only in a temp folder, the project is never written and Unity need not be closed. Catches real errors with file:line:CS-code (tested: CS0029, CS0103, a new script not yet in the .csproj). ~1-2 s warm, ~15-20 s cold.
- Agent tools: regex/glob search, find_symbol (definitions vs uses across C#, Python, JS/TS, C/C++, Go, Rust), repo_map, verify, git_status/diff/log, git_commit (approval, only the files it changed). edit_file now refuses files not read in the same task.
- Verify loop: after changes and before finishing, the app runs the project's own check (tests, else build; Unity: compile check). Failures go back to the model with the real output (up to 3 runs); the final answer must state the real result. Shell commands still need approval (or "Always allow").
- Undo: every turn writes an undo record (files created and changed); "Undo these changes" restores them and deletes created files, backing up the current versions first (undo of the undo works). Endpoint `POST /api/code/restore`.
- Unity 6 rules in the prompt for Unity projects (FindObjectsByType, linearVelocity/linearDamping, Input System vs Input Manager from the project, URP/HDRP materials, no allocations in Update, == null for UnityEngine.Object, file = class name).
- Tests: `backend/tests` (33 pytest tests: agent file tools, undo, search, symbols, repo map, routing, workflow builders, Unity compile incl. a real compile against the local project) and `run-tests.ps1` (pytest + frontend type-check/build). Found and fixed two bugs while writing them: undo-of-undo in the same second overwrote its own backup; definitions on line 1 of files with a UTF-8 BOM were missed.
- End to end with the real agent (qwen3.8:27b): fixed a Python bug, verify failed, it fixed test discovery, verify passed, independent re-run passed; wrote a Unity Spinner.cs using the new Input System, compile check passed twice; in the browser: approval card, "Verified" result, Undo restored the file.
- Not done: rollback is offered (one click), not automatic; Unity play-mode/edit-mode tests are not run (needs the editor); `dotnet test`, `cargo test` etc. are detected but were not exercised here (no such projects on this PC).

**M5 - 3D generation**
- Multi-view: upload front/left/back/right (any subset), or generate the missing views from one picture with H3 edit, then Pixal3D multi-view. Fixes D1, D2.
- Reference checks before 3D: vision model verifies one whole object, the requested view, plain background; regenerates otherwise.
- Geometry gate after generation: remove floating fragments and ground slabs, close small holes, report and stop (not "done") when the mesh fails.
- Parts: segment the generated mesh into named parts (loose parts + material regions, with Demon naming them from the reference), keep them as separate objects with pivots, allow regenerating one part from a crop/view of the reference. Honest limit: today's local generators produce one object; true per-part generation will be built from views of each part, assembled and aligned in Blender.

*M5 status (18 Nov 2026): reference checks, geometry gate and similarity score done and in use; multi-view built but OFF by default because it tested worse; parts not done.*

Test result that decided the default (same chest picture, scored by qwen3.8:27b from a straight-on render; models kept in the library as m5test_*):
| Run | Shape | Colours | Time |
|---|---|---|---|
| Single view (TRELLIS.2 + Pixal3D) | 8/10 | 7/10 | 7.7 min |
| Multi-view, H3-drawn views | 4/10 | 3/10 | 13.3 min |
| Multi-view, H3-drawn views with a level camera | 2/10 | 3/10 | 8.6 min |
| Multi-view template exactly as designed (its own crop), same views | squat box, no domed lid (by eye) | | 5 min |
The last row rules out my framing/rerouting: the multi-view model itself loses the shape with drawn views here. Single view is therefore the default ("Automatic" = single); multi-view stays selectable as experimental, and real photos of the other sides may do better than drawn ones (not tested: none available).
- Multi-view (`backend/app/views3d.py`, `comfy.build("3d_mv")`): the missing front/left/back/right views are drawn from the reference by MiniMax H3 edit (enhancer off; with it on a "left side" came back three-quarter), cut out with BiRefNet, and framed consistently (same object height in every view, widest view spans 1/1.1 of the frame, on black). The Pixal3D multi-view template's own per-view crop rescales each view to its outline (a narrow front would be blown up to the size of a long side), so its crop outputs are routed straight to the conditioning; ComfyUI's validator confirms the bypassed nodes are pruned. Orientation follows the node's rig (source read: front az 0 = camera at -Y, left az 90 = camera at +X, object front points to image-left).
- The 3D page: "Shape from: This picture only | Front, sides and back (experimental)", plus optional left/back/right uploads (used instead of drawn views). Default: this picture only (see the test above).
- Reference checks (vision, the Image understanding route): one object, whole object visible, plain background, camera angle, issues. Text-to-3D redraws the picture once when it shows several objects or is cut off; a straight front picture is used directly as the front view. Problems are shown in the model's Quality checks.
- Geometry gate (Blender, both for the high-poly export and the game-mesh rebuild): welds UV-seam vertex copies (without that, every UV island looked like a loose piece: 2,407 "pieces" on the shoe), splits into connected pieces, removes specks, floating fragments and a ground slab, measures holes and non-manifold edges, and gives ok / warning / failed. A failed mesh stops the job with the reasons and is not added to the library (files kept for inspection). Tested: real shoe and island meshes are single closed pieces (ok); an apple with an added floor slab and 3 floating spheres had exactly those removed.
- Similarity: a straight-on render of the finished model is compared with the (front) reference by the vision model: shape /10, colours /10, differences. Shown in Quality checks.
- Chat: a short follow-up ("alternate", "another one") after a 3D request now means a new take on that request (it used to become "an alternate shoe").
- Not done, honestly: component/part generation. The local generators produce one object; splitting it into named parts with pivots, and regenerating one part, needs a part-segmentation step that is not installed. Planned for M7 together with the part hierarchy in the viewer.

**M6 - Texturing**
- Keep the full PBR set on the game mesh (base colour, normal, roughness, metallic, AO); fixes D4.
- Reference consistency: when the outline score is low, re-align and retry instead of silently skipping (D5); show a colour/material comparison against the reference.
- UV checks before export: overlap, stretch, empty texture areas, seams.

*M6 status (19 Nov 2026): done and tested on library models (rebuilds through the job API).*
- Full PBR set on the game mesh: roughness, metallic and ambient occlusion are baked from the generator's own channels (each routed through an Emission shader and baked with EMIT, so the authored values carry over exactly), packed into the glTF occlusion/roughness/metallic map and wired so Blender's glTF exporter writes metallicRoughness + occlusion (confirmed by re-importing the GLB), plus separate roughness / metallic / occlusion PNGs for Unity and Unreal. Fixes D4.
- Material regions from the reference: the vision model lists the visible materials (name, colour, metallic, roughness); where the generator left metallic or roughness flat (the chest: metallic exactly 0, roughness ~0.92 everywhere), every texel is assigned to a material by colour (CIE Lab, k-means from the listed colours, 5x5 majority filter) -> metallic / roughness maps and a material ID map. Channels the generator did author (e.g. the potion bottle) are kept. Chest result: wood planks 66%, gold trim 34% (bands, brackets and lock as metal). The list is saved with the model and reused by later rebuilds.
- Reference projection (D5): the camera of the picture is now searched (azimuth -30..30, elevation 0..40, front preferred because the generators build the model in the picture's camera frame; a wider search falsely matched a chest at -45 deg and put the lock on its side), only surfaces visible from that camera receive the picture (depth buffer), and the picture is cut out with BiRefNet first (kept as reference_cutout.png), so floor shadow and background no longer smear onto the model. Chest: matched azimuth 0 / elevation 10, outline 0.90; the shoe (whose geometry is wrong) is honestly skipped.
- UV and texture checks before export: UV overlap, texture area used, stretched UV area, UVs outside 0-1, unbaked colour area, invalid normal-map texels, with ok/warning and reasons. Chest: overlap 0.09%, stretch 0%, used 57%, unbaked 0%, invalid normals 0.11% -> ok.
- 8K textures: allowed in the 3D page and the rebuild API (was capped at 4K). Chest at 8K: bake 103 s, colour map 42 MB, GLB 91 MB.
- 3D page: Quality checks show the materials (swatch, metal or not, roughness, share), the PBR maps, the UV/texture checks and the projection decision.
- Not done: the similarity score is from generation time (a rebuild does not re-score), and it is judged on a flat Workbench render that does not show metalness; height and opacity maps are not produced (the generators output none); visible seams between UV islands are not checked; texture regeneration of a single part waits for parts (M7). The GLB itself is correct (metallicRoughness + occlusion textures, factors left at 1, so the maps fully control the result); metal looks muted in the 3D page viewer because it reflects a neutral grey room environment.

**M7 - Viewer and export**
- Orthographic front/back/left/right/top/bottom, UV view, part hierarchy with visibility, per-part stats; LODs, collision mesh, texture atlas; Unity URP/HDRP export presets.

*M7 status (19 Nov 2026): done and tested on library models (chest, potion bottle) and in real Unity 6 (URP and HDRP).*
- Parts (D6): the game mesh is split into parts after the bake: every face gets the material Demon found in the reference (the M6 label map), each connected region of one material becomes a part, regions under 0.4% of the surface join the neighbour they share most edges with, loose specks join the nearest part. Custom normals are set before the split, so shading is unchanged across the cuts. Parts sit under a root (the model's origin, bottom centre) with their pivot at their own centre. Demon then names them from a numbered parts sheet (front + back, one flat colour per part) next to the reference, says which listed material each is made of, and estimates the real height; parts it names the same are merged where they touch (the potion's liquid and cork had been split by colour). Chest: front frame (all the gold trim), base, lid, back / front / right side / back side panels, lid side, lid end. Potion: bottle body, red liquid, cork stopper, bottle neck. Option "Split into parts" (on by default) in New model and Modify.
- Exports from one place (`export_all` in the 3D Engine): GLB / FBX / OBJ with the hierarchy, STL (one welded mesh), LOD1 / LOD2 (collapse-decimated to 50% / 25% of the triangles, same UVs and textures), convex collision pieces (plane-cut approximate convex decomposition, at most 8 pieces of at most 236 triangles, named UCX_), the Unity FBX (parts as `<name>_LOD0`, `<name>_LOD1`, `<name>_LOD2`, `<name>_Collision`; metres, Y up, axis conversion baked), per-part quad edges and UV edges for the viewer, previews, and `model.blend` (the editable scene, ~0.4 MB; textures stay files). All parts share one material and one texture set, so the "atlas" is the single UV layout every part already uses (one draw call per LOD); there is nothing to consolidate.
- Unity URP / HDRP presets: `.unitypackage` per pipeline (Download section): the Unity FBX with import settings that remap its material, a Lit material (URP: base, normal, MetallicSmoothness, Occlusion; HDRP: base, normal, MaskMap R metal / G occlusion / B detail / A smoothness), texture import settings (sRGB only for colour, normal map type), and an editor script that builds the LOD Group and convex Mesh Colliders on import and lets the pipeline validate the material keywords. Shader GUIDs were read from the URP 17.6 / HDRP 17.4 package caches on this PC. GUIDs are derived from the model name, so a re-import replaces assets.
- Check in Unity (Download section): imports the package into a throwaway Unity project made from the editor + pipeline version of your own projects (URP: Unity 6000.6.4f1 + URP 17.6.0 from "new-repository"; HDRP: 6000.4.12f1 + HDRP 17.4.0 from "asset test"), headless, never in your projects (`E:\GodsEye\cache\unity-check`), and reads back hierarchy, transforms, LOD Group, colliders, material shader/keywords/textures, texture settings and bounds. Results for the chest and the potion, both pipelines: ok, no errors; LOD Group 3 levels (LOD0 = all parts), convex collider, the package's Lit material on every renderer, no rotation or scale on any object, bounds equal to Blender's (front faces +Z, Y up, metres, error 0.00000 m), front-most vertex matches (not mirrored). About 30 s per check once the project exists (first run per pipeline ~2.5 min).
- Viewer / editor (Module 6): perspective or orthographic, front/back/left/right/top/bottom views (Blender keys 1 / 3 / 7, Ctrl for the opposite side, 5 ortho), click a part to select (bounds box, gold in the list and in the UV view), hide/show parts, move / rotate / scale / pivot gizmos (Q W E R P), pivot to centre / bottom, rename, real height (with Demon's estimate) and model origin, an undo/redo stack (Ctrl+Z / Ctrl+Y) of unsaved changes, "Apply to files" (a queued edit job: the 3D Engine applies the edits to model.blend and re-exports every format, LODs and collision; ~7 s for the chest), and "Undo the last applied edit" (history/ keeps the last 10 versions). UV tab: every part's UV layout over the colour map, wheel zoom, drag pan, click an island to select its part. LOD picker (LOD0 parts / LOD1 / LOD2) and a collision overlay. Mesh inspector per part (faces, quads, triangles, vertices, surface share, size, pivot) and material inspector (material, metal / roughness, shared atlas).
- Tested: chest and potion rebuilt through the job API with parts and naming; an edit (rename + move + pivot to a corner + 0.75 m real height + origin) applied and checked (pivot exactly at the part's corner, height 0.75 m, LODs and collision regenerated), then undone (names and files back); Unity checks above; UI exercised in the browser (select, move gizmo, undo, ortho / top / front views, UV view, collision overlay, Unity results). New automated tests: Unity package layout / materials / mask channels / stable GUIDs, Unity verdict and editor discovery, edit / undo / Unity endpoint validation, naming edits, and a headless 3D Engine self-test (two-material grid -> exactly two parts with a speck merged in, pivots centred, every export written; edit mode rename / move / scale; touching same-named parts merge).
- Bugs found and fixed while testing: Unity's `-importPackage` runs only after `-executeMethod` (and the check quits Unity), so the check now imports and inspects in two runs; model.blend was 23 MB because the high poly's packed textures stayed in the file (orphans are purged before saving: 0.4 MB); the potion's liquid and cork were split into pieces by colour (merge of same-named touching parts); the import script's `AppDomain.GetAssemblies()` gave a Unity warning (now `Type.GetType` with the assembly name).
- Not done, honestly: "regenerate selected component" and "regenerate selected texture" (the local generators make one whole object; regenerating one part needs part-level generation, not installed); parts are regions of one closed surface, so moving a part (opening the lid) shows the opening behind it (no inner faces are generated); the colour-based split follows materials, not geometry, so parts of one material that touch stay one part (the chest's lid gold is part of the "front frame"); LOD decimation can stretch UVs at seams (not measured); the collision decomposition is approximate (the chest and potion are each one hull); the Unity check reads the imported data but does not render a picture; Unreal was not tested (UCX_ names are Unreal's convention).

**M8 - Integration and regression**
- End-to-end runs (text -> 3D -> Blender -> Unity package) through the MCP servers already discovered (Blender, Unity, ComfyUI), plus the regression suite from M4.

*M8 status (19 Nov 2026): done and tested end to end with the real tools (Demon, Davency, 3D Engine, Blender 5.3 with its MCP add-on, Unity 6 with MCP for Unity).*
- Integrations page (sidebar; fixes U4), `backend/app/integrations.py`: every built-in integration checked live (Demon/Ollama, Davency/ComfyUI, 3D Engine, Blender window + MCP add-on, Unity editors and projects, Git, terminal, file system) and every MCP server found in Claude Code / Claude Desktop / OpenCode (read only) plus God's Eye's own list (`config/mcp.json`, add/remove in the page). "List tools" starts the server, lists its tools live and stops it again: Blender MCP 10 tools (6 s), ComfyUI MCP 41, MCP for Unity 48. A server that exits is reported at once with its last error lines (it used to wait 60 s and say only "Empty").
- Hand-off after a 3D job (`backend/app/studio.py`, job option `deliver`): the Unity package for the pipeline of your newest Unity project (or URP/HDRP) is written into the model folder and checked in the throwaway Unity project; the model is scaled to Demon's real-size estimate first (said so, changeable in Size and origin, undoable); and/or Blender opens `model.blend` and the scene is checked through the Blender MCP server (file, root, every part) with a viewport picture saved (`blender_view.png`). Each step is a stage of the job with its real result; a failed hand-off is reported and never undoes the model.
- Chat: "Create a game-ready abandoned helicopter" (no "3D" in it) is now recognised as a 3D request; game-ready / Unity / Blender words pre-tick the hand-off steps on the offer card (they can be unticked). When the job finishes, the chat message says what was built and what each hand-off step really did.
- 3D page, Download: "Install into a Unity project" (Unity Hub's projects or any project folder): shows what it would write and replace first, writes `Assets/GodsEye/<model>` (replaced files backed up to `exports/unity-backups`, a record kept for "Remove from project", which deletes what it added and restores what it replaced), compiles the import script against the project (C# compiler), and when the project is open in Unity with MCP for Unity answering, refreshes Unity through MCP, waits until Unity has compiled and imported, and reads back the model (imported, LOD Group built) and only the console messages that appeared during the import (the console is not cleared). "Open in Blender" / "Re-export from Blender" (edits saved in Blender become every export again; the version before Blender stays in history).
- Code agent: God's Eye studio tools (offered in Unity projects and for 3D requests): `studio_create_3d_model` (approval card; GPU time), `studio_wait` (live progress), `studio_models`, `studio_model_info`, `studio_unity_check`, `studio_unity_install` (approval card listing replaced files), `studio_open_in_blender`. Terminal, git and file tools come from M4.
- Task manager (Module 9): per task the models it used, stage list, GPU use while running, execution log kept on disk (`<data>/logs/jobs/<id>.log`, survives restarts), output files, errors, Retry for failed or cancelled tasks (same request, a new task), finished tasks from the database after a restart.
- End-to-end run 1 (chat, Auto mode): "Create a game-ready abandoned helicopter" -> offer card -> 9 stages in 6 min 7 s: prompt by qwen3.8:27b, picture by MiniMax H3, picture check, materials, TRELLIS.2 + Pixal3D, geometry gate ok, quad rebuild + PBR bake, 15 named parts (main fuselage, door frame, nose cowling, landing gear, rotor hub, cockpit glass, 3 rotor blades, tail boom, tail fin, ...), LODs 10,614 / 5,294 / 2,646 triangles, 6 convex collision pieces, Unity URP check ok (LOD Group 3 levels, bounds within 6 mm), Blender opened and all 15 parts checked through the Blender MCP server. Quality, honestly: Demon scored the match with the picture shape 4/10, colours 3/10: the thin landing skids were mostly lost by the generator and the outline match (0.49) was too low to project the picture's colours, so the generator's darker colours were kept. Then installed from the 3D page into an open Unity project through MCP for Unity: 15 files, C# compile passed, imported, LOD Group built, 0 errors.
- End-to-end run 2 (Code agent, qwen3.8:27b, in a throwaway Unity project): "Use God's Eye to create a game-ready wooden barrel with iron bands, wait for it, then install it into this Unity project." The agent called studio_create_3d_model (approval card), followed the job with studio_wait, called studio_unity_install (approval card listing the 7 files, none replaced), read the model back and answered with the real results: 6 parts (body, bands, front head), 12,134 / 6,066 / 3,032 triangles, scaled to Demon's 0.75 m estimate (the generator made it 0.667 m), Unity check ok, installed with C# compile passed and Unity import + LOD Group confirmed through MCP. 8 min in all. The barrel lies on its side because the picture H3 drew shows it lying (the model is faithful to its picture; asking for an upright pose is a prompt-design improvement, not done).
- Live Unity MCP check: a throwaway URP project (`cache/unity-check/mcp-urp-6000.6.4f1`) with MCP for Unity 10.3.0 copied from your Project COLD's package cache (your project itself was only read) ran headless with the package's own CI bridge; God's Eye talked to it through the MCP for Unity server already in uv's cache (nothing downloaded). The test entry was removed from God's Eye's MCP list and that Unity was stopped afterwards; the project stays as a cache (1.3 GB; all throwaway Unity projects together 4.9 GB in `cache/unity-check`, safe to delete).
- Regression: `run-tests.ps1` (pytest + frontend build) and `run-tests.ps1 -E2E` (`backend/e2e/regression.py` against the running app: services, every page's data, live MCP discovery, model files, edit + undo, both Unity packages, both Unity checks, Blender open/check/close, install + removal in a throwaway project, retry rules; it changes nothing permanently). `backend/e2e/agent_studio.py` runs the Code agent with the studio tools against a throwaway project.
- Bugs found by the end-to-end runs and fixed: Unity warned "inconsistent LOD naming (_LOD1 found but no _LOD0)" on every God's Eye import (Unity reads `_LODn` on mesh names only; the M7 check missed it because Unity does not mark that line as a warning). The Unity FBX now has three group nodes `<name>_LOD0/1/2`, and the check reports such importer messages. Several Unity checks started together collided on one throwaway project (now queued per pipeline). The New model form ignored "Split into parts" (M7). Task rows re-mounted every second. A job started from the chat's offer card never wrote its result into the chat. Tests wrote jobs into the real database (now a temporary one per test; 31 test rows removed from the real database after a backup in `exports/app-backups/20261119-051252-pre-m8`). Hand-off packages kept the generator's arbitrary size (the helicopter was 0.39 m tall; now scaled to Demon's estimate, 3.2 m). "Remove from project" put back God's Eye's own earlier copy of a re-installed file and deleted the import script that other installed models still use (now: files God's Eye wrote are never backed up, shared files stay until the last model is removed). God's Eye's own Unity MCP entry was preferred over one a Unity editor is actually answering (now the answering one is used). `run-tests.ps1 -E2E` reported FAILED after passing (PowerShell variable `$e2e` is the same as the `-E2E` switch).
- Tests: 68 backend tests (15 new: Unity install / backup / removal / refusals / GUID conflicts, hand-off options and stages, retry, task log, models used, game-asset intent, God's Eye MCP list, live tool discovery from a real stdio server, image results saved, broken server, Code agent studio tools, Unity bridge detection, re-install and removal with two models), frontend type-check + build. Final run of `run-tests.ps1 -E2E -UnityProject <throwaway>`: ALL CHECKS PASSED (68 tests, build, 10/10 end-to-end steps).
- Not done, honestly: the part of the spec's example agent flow that "refines each component" separately is not possible with the installed generators (they make one object; parts are split afterwards, see M7); Unreal still untested; MCP servers that need sign-in (ComfyUI cloud partner tools) are listed but not used; the Integrations page shows HTTP MCP servers (like your Project COLD's UnityMCP on 127.0.0.1:8080) as reachable only while Unity runs them, which was not tested with your own project open (by design: your projects were not opened or changed).
