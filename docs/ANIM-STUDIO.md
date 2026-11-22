# Mesh2Motion Studio and RGB Mocap Studio

Two sidebar pages (Studio group) that share one character store:

- **Mesh2Motion**: rig, skin and animate a character with the open-source Mesh2Motion app, built from its source and served by God's Eye.
- **RGB Mocap**: capture motion from a video, the webcam or several calibrated cameras, or generate it from text. Then bake it onto the character in Blender.

## Characters (shared)

Everything lives in `E:\GodsEye\characters\<id>\`. `character.json` records the name, source, versions, motions, exports and a history of every change.

| File or folder | What it holds |
|---|---|
| `original.<ext>` | The imported model. Never changed. |
| `vNNN.glb` | One file per result: rigged, A/T pose, mocap, retargeted. A new version never overwrites an older one. |
| `motions\<id>\track.json` | A captured or generated motion. |
| `motions\<id>\source.mp4` / `.webm` | The source video of a capture, when there is one. |
| `motions\<id>\momask.npy` | MoMask's features for the motion, needed to refine it later. |
| `exports\` | Every export, with a `.json` that records how Blender re-imported it. |

Every version is analysed in headless Blender (`backend/app/anim/blender_rig.py`):

- meshes, size, ground offset and orientation;
- skeleton and hierarchy;
- T-pose or A-pose (from the upper-arm angle, or from the silhouette when there is no rig);
- skin: coverage, more than 4 influences, normalisation, bound or not;
- animations.

The analysis ignores the bone-display "Icosphere" that Blender's glTF importer adds.

**Deformation test.** The rig is posed six ways: arm raise, elbow, knee, leg raise, spine twist and head turn. Each pose flags:

- tearing (edges stretched more than 2×);
- collapse (edges squashed below 0.35×);
- vertices that move without any weight on the moved bones;
- vertices weighted to a bone they are far from (wrong influence).

A deliberately broken rig (the left thigh's weights moved onto the head) fails 3 of 6 poses. The Mesh2Motion human passes 6 of 6.

**T-pose / A-pose conversion.** Both upper arms are posed (0° or 45° below horizontal), the skin is baked at that pose, and that pose becomes the new rest pose. The result is saved as a new version. Animations made for the old rest pose are removed, because they would play wrong.

## Mesh2Motion (rigging, skinning, library, retargeting)

`vendor/mesh2motion-app` is a git submodule of github.com/Mesh2Motion/mesh2motion-app: MIT code and CC0 animations. It is built with its own Vite: Settings > Dependencies > Mesh2Motion. God's Eye serves `dist/` at `/mesh2motion/` and injects `backend/app/anim/m2m_bridge.js`. No Mesh2Motion source file is changed.

The bridge does two things:

- **Loads the character.** It reads `?ge_char=<id>&ge_file=<original|current|vN>`, fetches the character and places it in Mesh2Motion's file input.
- **Saves every export.** Each Mesh2Motion download (`blob:` link) is also POSTed to `/api/characters/<id>/versions`, as kind `rigged`, `retargeted` (retarget page) or `animated` (composer). The page shows "saved as version N".

Mesh2Motion's own tools cover the following:

- skeleton templates (human, fox, bird, dragon);
- draggable joints with undo/redo, mirror and mesh-volume placement;
- skin weights and weight painting;
- 246 CC0 animations with preview;
- retargeting of the library onto other rigs;
- GLB/FBX export with Unity or Unreal bone names.

Mesh2Motion does **not** do motion capture or text-to-motion. Those are RGB Mocap's.

## RGB Mocap

### One camera (video file or live webcam)

**Detection.** MediaPipe Pose Landmarker 1.2.2 (Apache-2.0) runs in the browser, on the GPU through WebGL, or on the CPU as a fallback.

- The WASM runtime is copied into `frontend/public/mediapipe-wasm` by `scripts/copy-mediapipe.mjs`.
- The heavy, full and lite models are in `E:\GodsEye\models\mediapipe`, served at `/api/mocap/models/…`.
- Nothing is sent anywhere.

**Video.** Each frame is reached by seeking to its exact time, at the frame rate you choose. You can click a person to choose who is tracked; after that, tracking follows the nearest hip position. AVI or MOV files the browser cannot decode are converted to MP4 with FFmpeg (`imageio-ffmpeg`).

**Webcam.** The page uses `requestVideoFrameCallback` and shows:

- detections per second;
- model time;
- camera-to-result latency, when the camera reports a capture time;
- a 2D overlay;
- a live three.js retarget onto the character.

When nobody is detected, the character stays at rest; it is never animated from guessed data. Recording keeps the landmarks, resampled to 30 fps, and a WebM of the take.

**Cleaning** (`backend/app/anim/motion.py`):

- low-confidence points are dropped;
- gaps of up to 0.5 s are filled, and longer gaps hold the nearest frame;
- zero-lag One Euro smoothing (a forward and a backward pass, averaged).

**Depth from one camera.** MediaPipe's own 3D depth is the weak part. On the test footage it showed a false 16° hip twist and a forward lean. `refine_depth` rebuilds every frame from the hips outward:

- the in-plane offset of each bone comes from the 2D image;
- each bone's length is its longest 2D length over the clip, after removing the person's changing distance, with left and right averaged;
- the bone's depth comes from that length by Pythagoras, using the model's depth only for its direction (towards or away from the camera), and capped at the model's own depth.

**Root motion** is an estimate:

- left/right and up/down come from the image;
- distance comes from body size and the camera's field of view (a setting).

The report says that movement towards or away from the camera is the least reliable part.

### Several cameras

**Calibration.** Two options:

- *Checkerboard videos.* Film the same printed board with every camera at the same time. OpenCV calibrates each camera's intrinsics (k3 fixed), then refines each pair jointly with camera 1 (`stereoCalibrate`).
- *Imported matrices.* Load known camera matrices as JSON.

Calibrations are stored in `E:\GodsEye\mocap\calibrations\`.

**Take.** MediaPipe tracks each camera's video in the browser. The backend then:

1. syncs the cameras, automatically from the 2D motion, by hand, or not at all;
2. triangulates every joint with a weighted DLT over the cameras that saw it;
3. keeps each joint's reprojection error as its confidence;
4. fits the floor plane under the feet and turns the performer's first facing to −Y.

Depth and root motion are measured, not estimated.

### Prompt to motion (MoMask)

MoMask (Guo et al., CVPR 2024, MIT; HumanML3D checkpoint) runs in its own environment: `D:\GodsEyeTools\momask` with Python 3.12, torch 2.14.1+cu126 and CLIP ViT-B/32. Install it from Settings > Dependencies.

- **Runner.** `backend/app/anim/momask_run.py` loads the models directly; it uses none of MoMask's plotting or BVH code.
- **Device.** It runs on the GPU when 3 GB of VRAM are free, otherwise on the CPU, and reports which.
- **Settings.** You set the text, an optional style (added to the text), duration (or automatic; at most 9.8 s), how closely to follow the text (guidance), variety (temperature), 1–4 variations and the seed.
- **Post-processing by God's Eye.** You also set speed, intensity (movement around the clip's average pose), loop (the last 0.5 s blends into the first frame), in place, and frame rate.
- **Start from another motion.** MoMask keeps the last second of a motion it made and fills in the rest.
- **Refine.** "Refine a part" regenerates one time section from a new text and keeps the rest, using MoMask's masked editing. The result is a new motion, linked to the original, which stays.

### Baking onto the character (Blender, `backend/app/anim/blender_mocap.py`)

**Bone roles.** Roles come from a name table covering Mixamo, Mesh2Motion/Unreal, Rigify, Unity humanoid and Biped names (`rig_names.py`). Wrong guesses can be fixed by hand in **Bone mapping**.

**Rotations:**

- the pelvis and chest take full rotations from the hip and shoulder lines and the torso's up direction, spread over the spine bones;
- the head comes from the eyes and mouth, or from neck→head;
- every limb is swung to point where the track's limb points;
- the performer is scaled to the character by leg length;
- the character's facing is read from its own skeleton.

**Root:** in place, from the track, or from the track starting where the character stands.

**Height:** feet on the floor, or from the track (jumps).

**Output.** The motion is baked into a new action and the other animations are kept. The result is a new version.

### Export

GLB, glTF, FBX or BVH, with these choices:

- content: mesh + skeleton, mesh only, or skeleton only;
- animations: all in one file, one file per animation, or combined into one clip;
- settings: Unity, Unreal or Blender.

Several files are zipped. Every written file is imported again in Blender, and its meshes, vertices, bones and animations are shown.

## Measured accuracy (22 Nov 2026)

| Test | Result |
|---|---|
| Retarget round trip: an M2M walk sampled → retargeted onto the same skeleton | legs 0.2–0.4 cm, upper body ~4 cm (the spine bend is inferred) |
| One camera, rendered jumping jacks (CC0 mannequin with a face), pose error vs ground truth | MediaPipe depth alone 22.2 cm → with depth refinement 11.2 cm (median 8.6 cm) |
| Two calibrated cameras, same clip | 7.1 cm pose, 8.5 cm absolute incl. root, leg scale within 0.4 % |
| Checkerboard calibration (synthetic views, known cameras) | focal length within 0.1 %, baseline within 0.5 cm, rotation within 0.5° |
| MoMask on the RTX 3090 | ~14 s per request (12 s loading the models) |

A faceless mannequin confuses MediaPipe's front/back: 26 cm error without a face. Real people have faces.

## Settings

| Where | What |
|---|---|
| Settings > Dependencies | Mesh2Motion build, MediaPipe Pose models, OpenCV + NumPy + FFmpeg, MoMask (each with size, licence and source) |
| Settings > Motion Models | Which model does which job, its version, where it runs, what it does and does not do |

## Tests

| File | Covers |
|---|---|
| `tests/test_anim.py` | analysis, good and broken rigs, T↔A |
| `tests/test_mocap.py` | axes, cleaning, depth refinement vs ground truth, root estimate, retarget round trip, bone map |
| `tests/test_multicam.py` | calibration from synthetic board videos, triangulation, world track, auto sync |

The fixtures in `tests/fixtures` come from the CC0 mannequin and animation.

## Limits

- One camera: depth is an estimate, and the spine bend is inferred from the hips and shoulders only.
- No fingers or face animation.
- MoMask makes human motion only, at most 9.8 s per piece; use "start from the end of" to chain pieces.
- The webcam path was built and type-checked, but not exercised with a real camera in development.
