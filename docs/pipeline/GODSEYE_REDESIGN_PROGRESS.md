# 3D generation redesign: progress

The brief: the user's "3D generation UI redesign, texture workspace, AI agent switching and local export optimisation" (23 Nov 2026). Audit: [GODSEYE_REDESIGN_AUDIT.md](GODSEYE_REDESIGN_AUDIT.md).

| Batch | Scope | State |
|---|---|---|
| 1 | Audit and texture-artefact diagnosis | **Done** 23 Nov 2026. Two measured causes: black / glossy empty texture space bleeding through mipmaps, and 508 UV islands with seam colour jumps. Normal map, import settings and LOD UVs ruled out |
| 2 | New Model workspace (reference + configuration, agent and generation model, untextured by default) | In progress |
| 3 | Geometry and topology (manual / automatic operations, Blender optimisation, polygon presets) | Not started |
| 4 | Textures workspace | Not started |
| 5 | Texture fixing (padding, seams, maps, shadow removal) | Not started |
| 6 | Sliced and non-sliced generation | Not started |
| 7 | Export (LODs, texture downscaling, parts) | Not started |
| 8 | Multi-selection in every grid | Not started |
| 9 | Agent per workspace | Not started |
| 10 | Regression in the real app | Not started |
