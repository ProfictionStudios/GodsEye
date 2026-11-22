# Bug fix progress: "3D reconstruction not completing / partial model shown"

This file is updated after every batch, so a run cut off (usage limit, restart) continues from here without redoing or skipping
anything. Times are local (IST). Job ids are God's Eye task ids (logs: `E:\GodsEye\logs\jobs\<id>.log`).

## Batch 0 - diagnosis and code (done 19 Nov, before the usage limit)

- Diagnosis: the desk fan (Reference Studio project 51d524b4623c44aa) had FINISHED 16:00-16:31; its 8 model folders and
  library rows were later removed with the app's Delete; the projects still said "done"; history/Task Manager wording said
  "started". Details: `docs/ALL-SIDES-MEMORY-PLAN.md`, section "Reconstruction not completing".
- Code: staged builds + atomic promotion, rebuild checked before it replaces a model, persisted job state, standard phases,
  duplicate refusal, orphan release, per-job log, deletion log, deleted/recover states, library build strip. Backups of every
  touched file: `E:\GodsEye\cache\backups\critical_bug_20261119_222953`. Tests: 109 passed (14 new in `tests/test_jobstate.py`).
- Verified live (19 Nov 22:49-23:02): tests 3 and 4 (progress bar on every page; library lists unfinished builds as processing,
  completed count unchanged).

## Batch 1 - desk fan recovery (done)

| part | recovery task | triangles (original -> recovered) |
|---|---|---|
| fan base | 1291d2a5f95142f2 | 11,516 -> 11,516 |
| fan neck | 22098d06fa1341dd | 10,320 -> 10,320 |
| motor housing | 7fc6ea4036f6405e | 11,980 -> 12,000 |
| fan blades | 9380e42746cf4800 | 11,378 -> 11,382 |
| fan grille | 7d3799bc97a7482d | 12,882 -> 12,650 |
| fan hub | f6de7077164c42da | 11,790 -> 11,790 |
| whole object (reference) | cc028346b581470d | 15,090 -> 14,935 |

All rebuilt from Davency's original raw meshes (no generation), each passed its final check and was promoted from staging.
Re-assembly 3f99c628f82948d5 done 23:02:29 (69,658 triangles); comparison 2bfda2c7 done 23:02:41: **62%** (front 69, back 69,
left 67, right 65, top 57, bottom 43). The original assembly scored 68%. Small triangle differences come from the mesh-closing
code added since 16:00.

## Batch 2 - precision check of the desk fan assembly (measured; fix in progress)

Measured on `desk_fan_all_sides_parts_assembled` (re-assembly 3f99c628):
- Closure: 6/6 parts closed, 0 open edges, 0 non-manifold edges (grille 5 pieces: separate wires; neck 2 pieces).
- Placement vs the target boxes measured in the approved front + right views (part bounding boxes read from the GLB in
  headless Blender, `fan_part_precision.json` in the session scratchpad): every part is uniformly 0.81x because the whole
  assembly is scaled to the measured height 0.812 m; normalised centres match the boxes within about 1%. The exception is the
  motor housing: 20% wider and 9% shallower than its box (fit error 0.72).
- Why the six-view score fell from 68% to 62%: front/back/left/right are unchanged (69/69/67/65); top 70->57 and bottom
  68->43. The 68% was measured before the comparison was switched to real size (17:12, 19 Nov); the old method stretched each
  outline to fill its box and hid depth errors. Placement is the same as the original assembly (same boxes, turns, size).
- Real precision faults seen against the approved views:
  1. Motor housing turned wrong: the assembler only tries the reference angle 45 deg +-15 per part; the motor housing (an open
     cup in its part picture, a thin-walled shell of 0.45 L in its mesh) fitted best at 30 deg with error 0.72, so it sits
     diagonally and reads as a short blob instead of the long cylinder behind the grille.
  2. Motor housing texture renders almost black (part picture is green).
  3. Grille: TRELLIS lost most of the thin wires (generator limit; not an assembly fault).

Fix 1 (done): `backend/blender/process.py` run_assemble widens the turn search when the guessed turn +-15 deg fits poorly
(error > 0.3): turns up to 90 deg either way, each paying 0.004 per degree away from the guess; the search is recorded per part
(`assembly.parts[].turn_search`). Backup: `E:\GodsEye\cache\process.py.bak_20261120_*`. No backend restart needed (the
assembler runs in a fresh Blender process). Re-assembled as a new version, the first one kept:

| | v1 `desk_fan_all_sides_parts_assembled` (3f99c628) | v2 `desk_fan_all_sides_parts_assembled_2` (b1722d71) |
|---|---|---|
| motor housing turn / fit | 30 deg / 0.720 | -15 deg / 0.491 |
| motor housing size vs its box (x, y, z) | 1.19, 0.92, 1.00 | 1.00, 1.00, 1.00 |
| other parts size vs box | 1.00 | 1.00 (neck height 1.02) |
| centre offsets (% of height) | <= 0.5 (motor 1.4 deep) | <= 0.2 (motor 1.2 deep: moved onto the blades to close a gap) |
| closure | 6/6 closed | 6/6 closed |
| six views | 62 (69/69/67/65/57/43) | 62 (70/69/66/65/58/44) |

Measured cause of the low top/bottom scores: the drawn top and bottom views disagree with the other four. Object depth/width:
front + side views 0.92, the assembled model 0.92, top view 1.23, bottom view 1.39. No assembly can match both.

Guard added after a regression check (same batch): an unguarded wider search, run on the Funko's version 10 boxes in a scratch
folder (the Funko project was not touched: its reference picture was re-drawn by the user at 22:16 and is not accepted), turned
4 parts and the right boot read sideways in the render. Final rule: widen only when the near fit is above 0.6, the part has no
left/right twin (matched by a shared noun, e.g. "left sleeve without hand" / "right sleeve") and its depth was measured; take a
far turn only if its own fit is under half the near one. Re-checked: Funko 14/14 turns identical to version 10; desk fan only
the motor housing turns (identical to v2). Assembly tests pass (10).

Remaining, reported (not changed): motor housing baked colour is half as bright as its part picture (RGB 19,42,26 vs 28,85,53;
it is an open cup whose shadowed inside TRELLIS baked dark); the grille lost most thin wires in generation. Demon's part boxes
vary slightly between runs (neck fit 0.398 vs 0.571), so a re-assembly is not bit-identical.

## Batch 3 - Funko right sleeve (done, verified, nothing changed)

- 372c8ebc (20:37), 26729e7e (20:55), 53f51d59 (21:06) failed inside Blender with "the rebuilt game mesh lost geometry ...;
  nothing was exported": the part was not touched by them. 792f5d3a (21:36-21:41) passed: the current
  `24d9d53abc0e422b_parts_right_arm` (model.glb written 21:41) is that version: 48,956 triangles, final check ok, 1/1 closed,
  0 open / 0 non-manifold edges. `24d9d53abc0e422b_parts_assembled_10` uses it as "right sleeve"; 14/14 parts closed.
- Precision notes, reported: the rebuilt sleeve is 21% shallower than the generated mesh (0.50 vs 0.63 m deep, within the
  15%-of-largest-side size check; the generator made it as 391 shell pieces). In version 10 its box fit is the worst of all
  parts (1.18 at 15 deg); no turn up to 90 deg fits under half that, so turning would not fix it (checked above).
- Rebuilds are now checked before they replace a model (code batch 0), so a future failed rebuild can never overwrite it.

## Batch 4 - regression tests 1, 2, 6, 8 (running since 02:5x, 20 Nov)

Script `post_recovery.py tests` (session scratchpad) queues: rebuild of a throwaway `zz_fail_test` twice (tests 6 + 8), the
same comparison twice (test 8), `test_simple_chest` from the treasure chest picture (tests 1, 4, 5), and an All Sides build
`test_six_views_fan` from the desk fan's six approved views (test 2). Results go to `post_recovery_result.json`. If it is cut
off: look up those names in the Task Manager; do not queue them again while one is queued or running (the duplicate check
refuses it anyway).

- TEST 6 PASSED: rebuild b872165717d0427b of `zz_fail_test` (broken source mesh) ended Failed with "BlenderError: ... Bad glTF:
  json error: utf-8 (the current model was not changed)"; model.glb byte-identical afterwards; log has the traceback and
  "Machine at failure: backend pid 190728, GPU 30% VRAM 6633/24576 MB 55 C, RAM 18.7/63.9 GB, CPU 14.3%, ...". Found: an
  error containing a line break split its log line; log lines are now kept on one line (live after the next restart).
- TEST 8 (duplicates) PASSED: the same rebuild asked twice -> second answer HTTP 409 "This exact request is already queued as
  task b872165717d0427b"; the same comparison asked twice -> the same task both times.

- TEST 1 PASSED: 28e0538cbe564b13 built `test_simple_chest` from the treasure chest picture: 10,720 triangles, final check ok,
  opened in the viewer complete and textured. (Game-ready label: "needs improvement" - its automatic parts are 9 surface
  regions of one shell, the strict rule since 19 Nov; Demon: shape 8/10, colours 7/10.)
- TEST 4 PASSED (again, with a new build): while it ran it was listed in `/api/3d/builds` as processing and NOT in the library.
  Phases seen in order: Loading references, Preparing reconstruction, Generating geometry, Extracting mesh, Optimising mesh,
  Validating.
- TEST 5 PASSED: after it finished it was gone from the processing list and in the library with its final thumbnail (seen in
  the app: the card replaced the processing strip entry).
- TEST 3 seen again: the progress bar of the running test-2 build stayed on top of the library and model pages.
- TEST 2 PASSED: ad7b4b74c76e4939 built `test_six_views_fan` from All Sides project 7fc723ef. The job log names every picture
  with its sha256; the hashes of the four files that went into the Pixal3D sheet equal the hashes recorded for the approved
  front v4 / left v4 / back v2 / right v1 (sha256_match all true, none drawn by the job); top v4 (dbe2617d5bb8fe05) and bottom
  v1 (8bb5a5605432d6cc), the approved versions, went to carving and checking. Pixal3D accepts exactly four camera views, so
  top/bottom cannot condition the generation. (The multi-view model itself matches the six views at 45%: the known weakness of
  Pixal3D multi-view on this object; the parts route gives 62%.)
- Batch 4 complete: tests 1, 2, 3, 4, 5, 6, 8 passed. Only test 7 (restart) is left.

## Batch 5 - regression test 7 (restart) and the orphan part of test 8 (done 03:10-03:13, 20 Nov)

- Started 8f33762a6f4842f0 (`test_restart_chest`), waited until Davency was sampling its prompt 831de8c5 (3D generation, step
  3/12), then restarted the backend (queue otherwise empty, no model download running per `/api/aim/models3d`).
- TEST 7 PASSED: the job was restored as Failed: "Interrupted: God's Eye restarted before this job finished. It stopped during
  stage 2/5 '3D generation (Davency)' (last report at 03:10:16 ...). Run it again." The startup log says it stopped 1 orphaned
  GPU task: Davency prompt 831de8c5 (running, its job ended); the job log has "Davency prompt ... stopped". All 12 recent
  records came back with the same status and phase (11 Completed, 1 Failed) and their start/finish times (20/20 recent tasks
  have a duration; before this fix they had none after a restart).
- A second restart at 03:10:47 (pid 128616) came from the AI Model Manager session; it was told.
- TEST 8 (orphans) PASSED: afterwards no orphaned Davency prompt, Davency queue empty, no God's Eye Blender process, staging
  folder empty. GPU processes: Davency 6.3 GB cached models, an Ollama runner, Windows desktop, browser.

Also fixed in this batch: the live panel briefly flagged a finished 3D Engine "verify" process as ownerless (the process list is
cached 10 s); processes that ended in the last 5 minutes are now ignored (`blender.ENDED`; live after the next restart).

## Batch 6 - docs and close (done 03:15, 20 Nov)

- Write-up appended to `docs/ALL-SIDES-MEMORY-PLAN.md` ("Reconstruction not completing / partial model shown").
- Last fix: after a delete, a later build can reuse the model's name; the project then listed the old entry as done with the old
  numbers. Earlier entries of a rebuilt name now read "replaced" (`refstudio.model_results`; live after the next restart).
- Full suite: 127 passed before this last fix; job/studio tests 22 passed after it (15 in `tests/test_jobstate.py`).

### Files changed by this work
Backend `app/`: jobs.py, db.py, comfy.py, blender.py, sysmon.py, store.py, refstudio.py, allsides/reconstruction.py, main.py
(shared with the AI Model Manager session: small exact patches only). `backend/blender/process.py` (assembly turn search).
Tests: `tests/test_jobstate.py` (new), `tests/test_studio.py` (log test updated to the new log lines).
Frontend `src/`: api.ts (shared), components/TaskManager.tsx, ThreeD.tsx, RefStudio.tsx, JobBar.tsx (built).
Backups: `E:\GodsEye\cache\backups\critical_bug_20261119_222953`, `E:\GodsEye\cache\process.py.bak_20261120_*`.

### Not done / limits (reported)
- Desk fan motor housing texture is half as bright as its picture; grille wires lost in generation; the drawn top/bottom views
  are too deep (redraw them in All Sides if those views matter).
- Not rebuilt: All Sides `desk_fan_all_sides` / `_b` (multi-view: their view pictures were deleted with them) and the older
  vintage desk fan builds (project e6b7113e): their Recover buttons work if wanted.
- Test models kept in the library: `test_simple_chest`, `test_six_views_fan` (delete them from the library if not wanted).

## Previously "still to do" (all done above)

4. Regression tests 1, 2, 6, 8: script `post_recovery.py` in the session scratchpad (fixed: the assemble/rebuild endpoints answer
   `{"job": {...}}`). Run it with the existing assembly id so nothing is redone.
5. Regression test 7 (restart) only after the AI Model Manager session's Hunyuan3D download and bench3d job finish
   (check `/api/system/live` first).
6. Docs and final report.
