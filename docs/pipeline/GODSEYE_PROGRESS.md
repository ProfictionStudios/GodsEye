# Progress: 3D Asset Pipeline

## Batch 2: pipeline store, state machine, providers, context, API (22 Nov 2026)

**Done**
- **Store:** four new tables in `projects.db` (`asset_specs`, `asset_versions`, `stage_runs`, `validations`).
  - Version files are copied, hashed and made read-only.
  - Approval sets the current version; older versions' dependants become stale, and are never deleted.
- **States:** the brief's state machine. Invalid transitions raise. Inspection runs end at PASSED.
- **Stages:** 12, with needs and takes gates. The workflow per target is chosen from the spec's fields; Smart Mesh is chosen only when a provider for it can run.
- **Providers:**
  - Reference (local; isolation via the BiRefNet mask or the background colour);
  - HD mesh (a Davency job in Generate-only mode; the result is collected when the job ends, or at start-up);
  - Inspect (`backend/blender/inspect_mesh.py`).
  - Every later stage blocks and names the batch that builds it. There is no automatic fallback.
- **Validators:** reference checks (format, size, subject count, hash) and mesh checks (triangles, finite, size, hollow skin, open and non-manifold edges gated only for print, reported measures).
- **Runner:**
  - start, gate, run, validate, approve and reject, retry (a job retry continues from its checkpoint);
  - `recover()` at start-up;
  - a Qwen summary after each run, with the measured summary always kept.
- **Context compiler:** stage-only packages (spec, inputs with their checks, pictures as image inputs, previous stage summary, pinned rules). It never includes chat history. The spec is written once by Qwen and then read from the database.
- **API:** `/api/pipeline/*` (see the architecture §3.7).

**Verified:** see [GODSEYE_TEST_RESULTS.md](GODSEYE_TEST_RESULTS.md), Batch 2.

**Next:** Batch 3, starting with the pipeline UI (see [GODSEYE_SESSION_HANDOFF.md](GODSEYE_SESSION_HANDOFF.md) §4).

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
