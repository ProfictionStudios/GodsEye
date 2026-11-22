# Progress: 3D Asset Pipeline

## Batch 1: audit, research, hole diagnosis (22 Nov 2026)

**Done**
- **Audit:**
  - installed LLMs, 3D, image and texture models;
  - backend modules, both SQLite databases, the model folder layout.
  - See [GODSEYE_PIPELINE_ARCHITECTURE.md](GODSEYE_PIPELINE_ARCHITECTURE.md) §1.
- **Tripo research:**
  - 22 API pages and 13 product pages;
  - facts, gaps and inferences kept separate.
  - See [GODSEYE_TRIPO_RESEARCH.md](GODSEYE_TRIPO_RESEARCH.md).
- **Hole defect:** root cause measured. Hollow 0.75 mm skin from a two-view picture, then the voxel step pitted it, then decimation and shrink-wrap folded it. See [GODSEYE_HOLE_DIAGNOSIS.md](GODSEYE_HOLE_DIAGNOSIS.md).
- **Fixes in the build:**
  - subject isolation (`app/subjects.py`, `jobs.isolate_subject`);
  - hollow-skin route (`process.py` `shell_walls`);
  - fold gate (`blender/fold_check.py`, `jobs.fold_check`);
  - shared preview rendering for models kept as generated.
- **Earlier the same day (commit 8b2351b):**
  - new builds follow the quality mode;
  - "Generate only (no processing)".

**Verified:** see [GODSEYE_TEST_RESULTS.md](GODSEYE_TEST_RESULTS.md).

**Next:** Batch 2. Store tables in `projects.db`, stage runner and state machine, provider interface, context compiler, `/api/pipeline`.
