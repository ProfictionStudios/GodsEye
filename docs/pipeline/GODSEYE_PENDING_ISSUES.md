# Pending issues

Updated 22 Nov 2026, at the end of Batch 2. Newest first.

| # | Issue | Why it is open | Planned |
|---|---|---|---|
| 11 | No pipeline UI yet: the stages run through `/api/pipeline` only | Batch 2 built the machinery | Batch 3: the 3D Asset Pipeline workspace (stage rows, Run, Approve, Retry, versions, validation) |
| 12 | Stage summaries by Qwen run in the background after a run. If Demon is busy or down, the measured summary is kept (labelled "deterministic") | By design: never block a stage on the LLM | — |
| 13 | A Reference crop from a small picture can be under the recommended 512 px (the live test gave 449 px) | Reported, not a gate (the API minimum is 256 px) | Batch 3: optional 4K upscale through H3 edit |
| 1 | A hollow-skin game mesh is triangles with both walls kept | A quad rebuild needs a solid. The shell-to-solid prototype failed (the cavity opens at the base) | Batch 4: a solid-from-skin repair |
| 2 | The fold gate cannot judge hollow skins | Two walls face apart | Batch 4 |
| 3 | Subject isolation always builds the largest subject | No picker yet | Batch 3 |
| 4 | Textures are still made during the old game-mesh rebuild (the `model3d` job). The pipeline itself makes no textures | Brief: mesh-first, explicit button | Batch 7 |
| 5 | No local "Smart Mesh" generator | None installed; a download needs the user's yes | Batch 3: evaluate, or the optional Tripo P2 provider |
| 6 | Multi-view uses 4 views; top and bottom are used only for carving | What the installed models accept | Batch 3 |
| 7 | `POST /api/3d/{name}/rebuild` defaults to `medium` / 2K without options | The UI always sends options | Batch 6 |
| 8 | `rock_formation` is still two rocks in one model | Built before isolation | The user can rebuild it from the original picture |
| 9 | Tripo Studio itself was not observed | No account | Only if the user wants a hands-on comparison |
| 10 | Tripo product-doc pages refuse plain HTTP fetches (403) | Site policy | Use the built-in browser |
