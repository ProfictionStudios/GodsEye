# God's Eye - local AI creative studio

## Desktop app and setup
- **GodsEye-Setup.exe** checks everything God's Eye needs on this PC: Git, Node.js, uv, Python 3.13, the code, the backend's packages, the web interface build, the backend, then everything in Settings > Dependencies (Ollama + models, ComfyUI + model packs, Blender, FreeCAD, Unity Hub, Mesh2Motion, MediaPipe, OpenCV, MoMask...).
  - Each item shows as found (with where and which version) or missing (with its size).
  - Only the missing items you tick are downloaded, from official sources.
  - It then copies GodsEye.exe into the install folder and makes Desktop and Start-menu shortcuts.
  - `GodsEye-Setup.exe --report out.json [--finish]` checks without a window.
- **GodsEye.exe** opens God's Eye as a desktop app in its own window (WebView2). It starts the backend first if it isn't running.
  - The same app stays available in any browser at http://127.0.0.1:8700.
  - `--web` opens it in the browser, `--stop` stops the backend, `--remote` also listens on the network.
- Build both with `packaging\build.ps1` (output in `packaging\dist`). Details: `docs/DESKTOP-APP.md`.

## Install from GitHub (fresh PC)
1. Install **Python 3.13**, **Node.js LTS** and **Git** (or let step 4 do the rest once the app runs).
2. Clone and set up:
   ```powershell
   git clone https://github.com/ProfictionStudios/GodsEye.git; cd GodsEye
   python -m venv backend\.venv; backend\.venv\Scripts\python -m pip install -r backend\requirements.txt
   cd frontend; npm install; npm run build; cd ..
   ```
3. Start: `start-godseye.ps1` (or `GodsEye.bat`), then open http://127.0.0.1:8700.
4. **Settings > Dependencies**: download what you need, each with its own button (official sources, progress shown, nothing without your OK):
   Ollama + the Qwen models (chat, agents, code), ComfyUI + its model packs (images, video, 3D), Blender (3D Engine), FreeCAD (CAD Studio),
   Unity Hub, .NET SDK, 7-Zip and the optional cloud coding CLIs. 3D generation models: Settings > 3D Generation Models.
5. Data (chats, models you make, projects) goes to `E:\GodsEye` if drive E: exists, otherwise `data\` next to the code; change it in
   Settings > Local Model Storage. Some install paths for ComfyUI are set in `backend/app/config.py` (`COMFY_*`) for the original PC: adjust them if
   your ComfyUI lives elsewhere.

Docs: `docs/AGENT-PLATFORM.md` (AI core, agents, benchmarks), `docs/CAD-STUDIO.md`, `docs/AI-MODEL-MANAGER.md`, `docs/GENERATION-QUALITY-PLAN.md`.

One local web app that chats with your Ollama/Qwen models, generates and edits images with ComfyUI, and turns a reference image
into a textured GLB (ComfyUI TRELLIS.2 + Pixal3D, then Blender). Everything binds to `127.0.0.1`; nothing calls a cloud AI service.

## Start / stop
- Double-click the **God's Eye** desktop shortcut, or run `GodsEye.bat` (opens http://127.0.0.1:8700).
- `GodsEye.bat -StartComfy` also starts the E: ComfyUI install if it is not running.
- `stop-godseye.ps1` stops only the God's Eye backend (never Ollama, ComfyUI or Blender).

## What is wired up (and what is not)
| Feature | Status |
|---|---|
| Streaming chat, history, model switch, Markdown/code, edit/regenerate/stop | working (Ollama, default `qwen3.8:27b`) |
| Text-to-image: **MiniMax H3 Image** (int8, 2.4 or 4 MP, built-in prompt enhancer); fallback Z-Image-Turbo Int8 | working |
| Image edit / image-to-image / follow-ups: **MiniMax H3 Image**; fallback Qwen-Image-Edit 2511 Int8 + Lightning | working |
| Multi-angle views of an image ("four camera angles") | working (4 edits with view instructions) |
| Image -> 3D (Qwen analysis -> ComfyUI TRELLIS.2 + Pixal3D -> Blender -> GLB + textures, re-verified) | working |
| Video: **MiniMax H3** text/image -> video **with sound**, 24 fps, up to 10 s, 8-step turbo; fallback Wan 2.2 TI2V 5B | working |
| Negative prompts | only on the Wan video fallback (H3 and Z-Image-Turbo do not use them) |
| Game-ready hand-off: Unity URP/HDRP package + headless import check, Open in Blender (checked through the Blender MCP server), Install into a Unity project (checked through MCP for Unity when the project is open) | working (3D page, chat "game-ready ..." requests, Code agent studio tools) |
| 3D Reference Studio: reference picture -> six views -> split parts (one queued task per part) -> 3D model or part meshes + assembly -> outline comparison with the views -> Export Studio | working (see docs/REFERENCE-STUDIO-PLAN.md) |
| Export Studio: Unity URP / HDRP package, Unreal Engine 5 (SM_/T_/UCX_, LODs, ORM, DirectX normal), FBX / GLB / glTF / OBJ / USD, LOD1-3 %, 512-4096 textures, AO bake, mesh report | working; each engine export is imported into a throwaway project of that engine and checked (UE 5.8, Unity 6000.6 URP / 6000.4 HDRP) |
| Queue Pause / Resume (the running task finishes, the rest wait) | working (3D Reference Studio page) |
| ALL SIDES (3D page): one picture -> front / back / left / right / top / bottom drawn from real reference pictures (H3 multi-picture), parts list + missing-part check, fix one view at a time, approve, 3D from the approved views, outline comparison | working (see docs/ALL-SIDES-MEMORY-PLAN.md); Pixal3D takes front / left / back / right, top and bottom are used to check the model; **Build from parts** hands the approved views to the Reference Studio parts route (desk fan: 68% outline match vs 24-46% with Pixal3D multi-view) |
| Project memory: every chat and All Sides project in SQLite (E:\GodsEye\projects), originals read-only with sha256, picture versions with parents, pinned rules, summaries; Memory panel in chat with Save / Export / Delete | working; survives restarts of the app and Ollama |
| Prompt compiler + context manager: original + latest / accepted picture sent as real inputs to Demon and H3, exact token count (Demon's own tokenizer), FAST 8K / BALANCED 16K / PROJECT 32K / EXTENDED 64K checked against the GPU, compaction to a stored summary | working |
| Quality modes FAST / HIGH QUALITY / ULTRA PRECISION (default ULTRA), one progress bar on every page, checkpoint resume of 3D builds, GAME READY only after the checks pass, part check (independent closed volumes), Explode / Assemble / Isolate in the 3D page | working (see docs/ALL-SIDES-MEMORY-PLAN.md sections 10-11) |
| Integrations page: built-in tools and every MCP server on this PC, tools listed live | working (Claude Code / Claude Desktop / OpenCode configs are only read; God's Eye's own list is `config/mcp.json`) |

Tested on the RTX 3090 (24 GB) + 64 GB RAM, 18 Nov 2026, first run after loading (VRAM peak ~23.8 GB for all):
H3 image 2048x2048 ~90 s, H3 edit ~100 s, H3 video 4 s 864x480 with stereo sound ~115 s (text or start image).
Most of the image time is model loading and the prompt enhancer (an LLM that thinks first; its limit is raised to
16384 tokens because the template's 8192 cut its answer off). Video uses the 8-bit text encoder (the FP4 one needs a newer GPU).

### Which model runs
Settings -> Models -> "Which model runs each task": Automatic picks the best one that is fully downloaded (H3 first),
or pin a specific one. A partly downloaded file never counts as installed (sizes are checked).

### Model licences (check before commercial use)
| Model | Licence |
|---|---|
| MiniMax H3 Image / MiniMax H3 (video) | MiniMax H3 Community Licence: free commercial use under USD 20M yearly revenue, attribution required; **not licensed for use in the US, EU, UK or South Korea** |
| Z-Image-Turbo, Qwen-Image-Edit 2511, Wan 2.2 | Apache 2.0 |
| TRELLIS.2 | MIT; Pixal3D (incl. multi-view) MIT |
| Turbo LoRA (lightx2v Minimax-h3-Turbo) | derived from H3, so the H3 licence terms apply to its use |

## Layout
```
GodsEye/
  frontend/   React + TypeScript + Vite + Tailwind + Three.js (built to frontend/dist)
  backend/    FastAPI (app/), Blender script (blender/process.py), own venv (.venv)
  database/   godseye.db (SQLite: chats, assets, jobs)
  outputs/    images/  videos/  3d-models/<name>/{model.glb, textures/, source/, reference.*, report.json}
  workflows/  ComfyUI template graphs used by the backend
  config/     settings.json      logs/  backend + ComfyUI logs
```
Model files are never copied: ComfyUI keeps using the shared models folder.

## Notes
- GPU hand-off: before a ComfyUI job Qwen is unloaded from VRAM (`keep_alive: 0`); before a chat answer ComfyUI models are freed (`/free`). Processes are never killed.
- HTTP 403 on ComfyUI: it rejects requests whose `Origin` hostname differs from `Host` (e.g. `localhost` page calling `127.0.0.1`). The backend sends no Origin. Settings shows the live check.
- Blender runs headless (`blender -b`, newest installed version) for every 3D step. "Open in Blender" starts the normal Blender window; the scene is checked through the Blender MCP server (`mcp-for-blender`, add-on on port 9876). No MCP configuration of another app is changed.
- Dev: `cd frontend; npm run dev` (proxy to the backend), production build: `npm run build`.
- Tests: `run-tests.ps1` (backend pytest + frontend build); `run-tests.ps1 -E2E [-UnityProject <throwaway project>]` also runs the end-to-end regression against the running app (it undoes everything it changes).
