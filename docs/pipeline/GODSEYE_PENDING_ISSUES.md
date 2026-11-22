# Pending issues

Updated 22 Nov 2026, at the end of Batch 1. Newest first.

| # | Issue | Why it is open | Planned |
|---|---|---|---|
| 1 | A hollow-skin game mesh is triangles with both walls kept (about half its faces are on the inside wall) | A quad rebuild needs a solid. The shell-to-solid prototype (keep faces visible from outside, fill, voxel) failed: 85% of faces see out through the open base, and filling left 2,092 open edges | Batch 4: a solid-from-skin repair (for example a winding-number solid). Until then, prevent skins by building one subject per picture |
| 2 | The fold gate cannot judge hollow skins | Against two walls facing apart, every direction has a wall | Batch 4: judge skins against their outer wall only |
| 3 | Subject isolation always builds the largest subject | There is no UI yet to choose a subject, or to build all of them as separate models | Batch 3: a reference stage with a subject picker and a consistency warning before generation |
| 4 | Textures are still made automatically during the game-mesh rebuild (a bake from the generator's colours) | The brief asks for mesh-first with an explicit Generate Textures button | Batch 7 |
| 5 | No local "Smart Mesh" generator (native low-poly topology) | None installed. Any download needs the user's yes | Batch 3: evaluate candidates, or use the optional Tripo P2 provider |
| 6 | Multi-view builds use 4 views (front, left, back, right). Top and bottom are used only for carving, and never on Hunyuan3D builds | That is what the installed models accept | Batch 3: show which views reached the model (already logged, with SHA-256) |
| 7 | `POST /api/3d/{name}/rebuild` still defaults to budget `medium` and 2K when called without options | The UI always sends its own options, and the endpoint validates names | Batch 6: the retopo stage takes the quality mode as its default |
| 8 | `rock_formation` is still two rocks in one model | It was built before isolation existed. The rebuild fixed the holes, not the picture | The user can rebuild from the original picture: isolation now builds one rock |
| 9 | Tripo Studio itself was not observed | No Tripo account was used. Product facts come from the docs only | Only if the user wants it: a hands-on comparison |
| 10 | Tripo product-doc pages refuse plain HTTP fetches (403) | Site policy | Read them in the built-in browser, as Batch 1 did |
