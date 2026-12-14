# 3D generation redesign: progress

The brief: the user's "3D generation UI redesign, texture workspace, AI agent switching and local export optimisation" (23 Nov 2026). Audit: [GODSEYE_REDESIGN_AUDIT.md](GODSEYE_REDESIGN_AUDIT.md).

| Batch | Scope | State |
|---|---|---|
| 1 | Audit and texture-artefact diagnosis | **Done** 23 Nov 2026. Two measured causes: black / glossy empty texture space bleeding through mipmaps, and 508 UV islands with seam colour jumps. Normal map, import settings and LOD UVs ruled out |
| 2 | New Model workspace (reference + configuration, agent and generation model, untextured by default) | **Done** 23 Nov 2026, tested live. The main 3D screen has New model, search, and Recent / Projects / Library / References. The New Model workspace has the Reference panel (image, multi-view, text; drop, click or paste) and the Configuration panel (agent, generation model, mode, variants, drawn-view resolution, polygon target for Smart Mesh, textures off by default, Advanced folded). The agent is chosen per workspace (`pipeline/agent.py`), separate from the generation model. Live: the chest picture was pasted, Generate pressed; the reference passed 5 checks and was approved; local Qwen (qwen3.8:27b) wrote the spec; TRELLIS.2 made the HD mesh in 8 min 39 s (12 checks, every gate passed); it opened in Solid. See [test results](GODSEYE_TEST_RESULTS.md) |
| 3 | Geometry and topology (manual / automatic operations, Blender optimisation, polygon presets) | **Done** 15 Dec 2026, tested live (architecture §3.17).<br>• **New Optimise stage** (`optimise_mesh.py`): merge by distance, degenerate faces, loose pieces, normals, limited dissolve, planar, decimation to a target, voxel remesh only when asked. Every result is a new version, measured both ways against its input.<br>• **Polygon presets** Original / 500K / 100K / 30K / 5K, editable.<br>• **Geometry tab**: Manual (default) or Automatic preset (approves only passing steps, stops at the first failure).<br>• **Viewer looks**: Normals, Faces, X-ray.<br>• **Workspace tabs** in the project view.<br>• **TRELLIS.2 "Geometry only"**: Davency 4 min 31 s instead of 7 min 43 s on the chest.<br>Live test project `f7c0ce2b82964656`: automatic inspect → repair (2 open + 1 non-manifold edge → 0) → optimise 699,304 → 100,000 triangles (p95 0.092 mm); manual Low poly 100,000 → 5,000 in 4.2 s (p95 1.07 mm) |
| 4 | Textures workspace | Not started |
| 5 | Texture fixing (padding, seams, maps, shadow removal) | Not started |
| 6 | Sliced and non-sliced generation | Not started |
| 7 | Export (LODs, texture downscaling, parts) | Not started |
| 8 | Multi-selection in every grid | Not started |
| 9 | Agent per workspace | Not started |
| 10 | Regression in the real app | Not started |
