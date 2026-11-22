"""Routes: /api/characters/* (shared characters) and /mesh2motion/* (the locally built Mesh2Motion app, with God's Eye's bridge script)."""
from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response

from .. import config as C
from . import characters as CH
from . import motion as M

router = APIRouter()
M2M_DIST = C.ROOT / "vendor" / "mesh2motion-app" / "dist"
BRIDGE = Path(__file__).parent / "m2m_bridge.js"


def _ch(cid: str) -> dict:
    try:
        return CH.load(cid)
    except (FileNotFoundError, ValueError) as e:
        raise HTTPException(404, str(e))


@router.get("/api/characters")
def characters():
    return {"characters": CH.list_all(), "mesh2motion_built": (M2M_DIST / "create.html").is_file()}


@router.post("/api/characters")
async def import_character(file: UploadFile | None = File(default=None), library: str = Form(""), name: str = Form("")):
    """From an upload (GLB, glTF, FBX, OBJ) or from God's Eye's 3D model library (its model.glb)."""
    if library:
        src = C.MODELS3D / library / "model.glb"
        if not src.is_file() or ".." in library:
            raise HTTPException(404, "no such model in the 3D library")
        return await asyncio.to_thread(CH.create, name or library, src, f"3D library: {library}")
    if not file:
        raise HTTPException(400, "upload a model or pick one from the 3D library")
    ext = Path(file.filename or "x.glb").suffix.lower()
    if ext not in (".glb", ".gltf", ".fbx", ".obj"):
        raise HTTPException(400, "GLB, glTF, FBX or OBJ")
    with tempfile.TemporaryDirectory(prefix="ge_chup_") as d:
        p = Path(d) / f"upload{ext}"
        p.write_bytes(await file.read())
        return await asyncio.to_thread(CH.create, name or Path(file.filename).stem, p, f"upload: {file.filename}")


@router.get("/api/characters/{cid}")
def character(cid: str):
    return _ch(cid)


@router.get("/api/characters/{cid}/file/{which}")
def character_file(cid: str, which: str):
    _ch(cid)
    try:
        f = CH.file_of(cid, which)
    except (FileNotFoundError, ValueError) as e:
        raise HTTPException(404, str(e))
    return FileResponse(f, filename=f"{_ch(cid)['name']}_{which}{f.suffix}")


@router.post("/api/characters/{cid}/versions")
async def add_version(cid: str, file: UploadFile = File(...), kind: str = Form("rigged"), note: str = Form("")):
    """Saves a result (from the Mesh2Motion bridge, Blender, mocap retargeting) as a new version; the original is never changed."""
    _ch(cid)
    data = await file.read()
    if len(data) < 64:
        raise HTTPException(400, "empty file")
    return await asyncio.to_thread(CH.add_version, cid, data, kind, note, file.filename or "")


@router.post("/api/characters/{cid}/current/{n}")
def set_current(cid: str, n: int):
    ch = _ch(cid)
    if not any(v["n"] == n for v in ch["versions"]):
        raise HTTPException(404, "no such version")
    ch["current"] = n
    CH.save(ch)
    return ch


@router.post("/api/characters/{cid}/deform-test")
async def deform_test(cid: str, version: str = "current"):
    ch = _ch(cid)
    try:
        f = CH.file_of(cid, version)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    r = await asyncio.to_thread(CH.run_blender, "deform", f)
    v = next((x for x in ch["versions"] if x["file"] == f.name), None)
    if v is not None:
        v["deformation"] = r
        CH.save(ch)
    return r


@router.post("/api/characters/{cid}/convert-pose")
async def convert_pose(cid: str, target: str = Form(...), version: str = Form("current")):
    """T-pose or A-pose: bakes the new arm angle into the rest pose of a rigged version and saves it as a new version."""
    _ch(cid)
    if target.upper() not in ("T", "A"):
        raise HTTPException(400, "target is T or A")
    try:
        r = await asyncio.to_thread(CH.convert_pose, cid, version, target)
    except (FileNotFoundError, ValueError) as e:
        raise HTTPException(404, str(e))
    if not r.get("ok"):
        raise HTTPException(422, r.get("error"))
    return r


@router.get("/api/characters/{cid}/bone-map")
async def bone_map(cid: str, version: str = "current"):
    """The skeleton's bones and which of them God's Eye maps to each body part (hips, spine, arms, legs...): edit by hand where it guessed wrong."""
    _ch(cid)
    try:
        r = await asyncio.to_thread(M.bone_map, cid, version)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    if not r.get("ok"):
        raise HTTPException(422, r.get("error"))
    return r


# ------------------------------------------------------------------ motions (RGB Mocap: video, webcam, cameras, text to motion)
@router.post("/api/characters/{cid}/motions")
async def add_motion(cid: str, meta: str = Form(...), track: UploadFile = File(...), video: UploadFile | None = File(default=None)):
    """meta: {name, source (video | webcam | multicam | text), model, format (mediapipe | canonical), fps, image_size, settings};
    track: JSON. mediapipe: {world: [frame: null | 33 x [x, y, z, visibility]], image: [frame: null | 33 x [u, v, visibility]]}."""
    _ch(cid)
    try:
        m = json.loads(meta)
        t = json.loads(await track.read())
    except ValueError:
        raise HTTPException(400, "meta and track must be JSON")
    if m.get("format") == "mediapipe":
        if not isinstance(t.get("world"), list) or not t["world"]:
            raise HTTPException(400, "no frames")
        canon = M.from_mediapipe(t["world"], t.get("image"), m.get("image_size"), float(m.get("fps") or 30))
    else:
        canon = t
        if not isinstance(canon.get("frames"), list) or not canon["frames"] or not canon.get("joints"):
            raise HTTPException(400, "canonical track: joints and frames")
    vid = (video.filename or "video.mp4", await video.read()) if video else None
    extra = {k: m[k] for k in ("settings", "image_size", "cameras") if k in m}
    return await asyncio.to_thread(M.save_motion, cid, m.get("name", ""), m.get("source", "video"), m.get("model", "unknown"), canon, extra, vid)


@router.get("/api/characters/{cid}/motions/{mid}/track")
def motion_track(cid: str, mid: str, cleaned: bool = False, smooth: float = 0.5):
    _ch(cid)
    try:
        t = M.load_track(cid, mid)
    except (FileNotFoundError, ValueError) as e:
        raise HTTPException(404, str(e))
    if cleaned:
        t, rep = M.clean(t, smooth=smooth)
        if t.get("root") == "hip_centered" and t.get("image"):   # one camera: the same depth refinement the retarget uses
            t, _ = M.refine_depth(t)
            t, _ = M.clean(t, smooth=min(1.0, smooth * 0.6), max_gap_s=0.0, min_conf=0.0)
        t.pop("image", None)
        t["report"] = rep
    return t


@router.get("/api/characters/{cid}/motions/{mid}/video")
def motion_video(cid: str, mid: str):
    ch = _ch(cid)
    m = next((x for x in ch.get("motions", []) if x["id"] == mid), None)
    if not m or not m.get("video"):
        raise HTTPException(404, "no video for this motion")
    return FileResponse(M._mdir(cid, mid) / m["video"])


@router.delete("/api/characters/{cid}/motions/{mid}")
def delete_motion(cid: str, mid: str):
    _ch(cid)
    M.delete_motion(cid, mid)
    return {"ok": True}


@router.post("/api/characters/{cid}/motions/{mid}/apply")
async def apply_motion(cid: str, mid: str, body: dict):
    """Retargets the motion onto a version (body.version, default current) in Blender: smoothing, root motion (in_place | track |
    track_from_start), vertical (ground_lock | track), camera field of view, manual bone mapping. Saves a new version."""
    _ch(cid)
    try:
        r = await asyncio.to_thread(M.apply_motion, cid, mid, body.get("version", "current"), body)
    except (FileNotFoundError, ValueError) as e:
        raise HTTPException(404, str(e))
    if not r.get("ok"):
        raise HTTPException(422, r.get("error"))
    return r


@router.post("/api/characters/{cid}/export")
async def export_character(cid: str, body: dict):
    """body: version, fmt (glb | gltf | fbx | bvh), preset (unity | unreal | blender | generic), content (both | mesh | skeleton),
    animations (names; empty = all), anim_mode (all | separate | combined). Every file is re-imported in Blender to check it."""
    _ch(cid)
    try:
        dst = await asyncio.to_thread(M.export_character, cid, body.get("version", "current"), {k: v for k, v in body.items() if k != "version"})
    except (FileNotFoundError, ValueError, RuntimeError) as e:
        raise HTTPException(422, str(e))
    rep = json.loads(dst.with_suffix(dst.suffix + ".json").read_text(encoding="utf-8"))
    return {"file": dst.name, "url": f"/api/characters/{cid}/exports/{dst.name}", "validation": rep.get("validation"), "files": rep.get("files"),
            "exported_animations": rep.get("exported_animations")}


@router.get("/api/characters/{cid}/exports/{name}")
def export_file(cid: str, name: str):
    _ch(cid)
    f = CH._dir(cid) / "exports" / name
    if "/" in name or "\\" in name or ".." in name or not f.is_file():
        raise HTTPException(404, "no such export")
    return FileResponse(f, filename=name)


# ------------------------------------------------------------------ RGB Mocap models
MP_DIR = C.DATA_ROOT / "models" / "mediapipe"
MP_MODELS = {"heavy": "pose_landmarker_heavy.task", "full": "pose_landmarker_full.task", "lite": "pose_landmarker_lite.task"}


@router.get("/api/mocap/status")
def mocap_status():
    from . import momask
    return {"mediapipe": {k: (MP_DIR / v).is_file() for k, v in MP_MODELS.items()}, "mediapipe_dir": str(MP_DIR),
            "momask": momask.status(), "opencv": _has("cv2"), "numpy": _has("numpy")}


@router.get("/api/mocap/models")
def motion_models():
    """Settings > Motion Models: what does what in Mesh2Motion Studio and RGB Mocap, which exact model or tool, where it runs, its licence."""
    from . import momask
    from .. import services
    mp = {k: (MP_DIR / v).is_file() for k, v in MP_MODELS.items()}
    b = services.find_blender()
    mm = momask.status()
    m2m = (M2M_DIST / "create.html").is_file()
    return {"categories": [
        {"id": "rigging", "title": "Rigging and skinning", "models": [
            {"name": "Mesh2Motion", "version": "local build of github.com/Mesh2Motion/mesh2motion-app", "licence": "MIT (code), CC0 (animations)",
             "installed": m2m, "runs": "in the browser (God's Eye serves it)",
             "does": "fits a skeleton template you adjust joint by joint, computes skin weights, weight painting, CC0 animation library, retargets library "
                     "animations, exports GLB / FBX", "does_not": "motion capture or text to motion"}]},
        {"id": "capture", "title": "Motion capture from video and webcam", "models": [
            {"name": f"MediaPipe Pose Landmarker ({k})", "version": "@mediapipe/tasks-vision 1.2.2, float16 model", "licence": "Apache-2.0", "installed": v,
             "runs": "in the browser, GPU (WebGL) or CPU", "does": "33 body landmarks per person and frame, 2D and 3D, with visibility",
             "does_not": "measure true depth from one camera (God's Eye refines it from bone lengths and says it is an estimate)"} for k, v in mp.items()]},
        {"id": "cameras", "title": "Several cameras", "models": [
            {"name": "OpenCV calibration + triangulation", "version": "opencv-python-headless (backend)", "licence": "Apache-2.0", "installed": _has("cv2"),
             "runs": "backend, CPU", "does": "checkerboard calibration, weighted triangulation of every camera's landmarks, floor from the feet",
             "does_not": "track the person (MediaPipe does, per camera)"}]},
        {"id": "text", "title": "Prompt to motion", "models": [
            {"name": "MoMask", "version": "HumanML3D checkpoint (Guo et al., CVPR 2024)", "licence": "MIT (code); trained on HumanML3D (research data)",
             "installed": mm["installed"], "runs": f"own Python environment in {mm['dir']}; GPU when 3 GB are free, else CPU",
             "does": "text to 3D human motion (22 joints, up to 9.8 s), regenerates chosen time sections (refine), continues another motion",
             "does_not": "fingers, faces or non-human skeletons"}]},
        {"id": "bake", "title": "Retargeting, baking, checks and export", "models": [
            {"name": "Blender (headless)", "version": b["version_dir"] if b else None, "licence": "GPL-3.0", "installed": bool(b), "runs": "backend, CPU",
             "does": "character analysis, T/A-pose conversion, deformation tests, bakes captured / generated motion onto the skeleton, GLB / glTF / FBX / "
                     "BVH export with Unity, Unreal and Blender settings, re-imports every export to check it", "does_not": "generate motion"}]},
    ]}


def _has(mod):
    import importlib.util
    return importlib.util.find_spec(mod) is not None


# ------------------------------------------------------------------ several cameras
@router.get("/api/mocap/calibrations")
def calibrations():
    from . import multicam as MC
    return {"calibrations": MC.list_calibrations()}


@router.get("/api/mocap/calibrations/{cal_id}")
def calibration(cal_id: str):
    from . import multicam as MC
    try:
        return MC.load_calibration(cal_id)
    except (FileNotFoundError, ValueError) as e:
        raise HTTPException(404, str(e))


@router.post("/api/mocap/calibrations")
async def new_calibration(videos: list[UploadFile] = File(...), cols: int = Form(...), rows: int = Form(...), square_mm: float = Form(...),
                          offsets: str = Form("[]"), name: str = Form(""), step: int = Form(5)):
    """One checkerboard video per camera, filmed at the same time. cols x rows = INNER corners of the board; square_mm = one square's side."""
    from . import multicam as MC
    with tempfile.TemporaryDirectory(prefix="ge_cal_") as d:
        paths = []
        for i, v in enumerate(videos):
            p = Path(d) / f"cam{i}{Path(v.filename or 'v.mp4').suffix.lower()[:6] or '.mp4'}"
            p.write_bytes(await v.read())
            paths.append(p)
        try:
            cal = await asyncio.to_thread(MC.calibrate, paths, cols, rows, square_mm, json.loads(offsets or "[]") or None, max(1, step))
        except (ValueError, RuntimeError) as e:
            raise HTTPException(422, str(e))
    if name:
        cal["name"] = name[:80]
        MC.save_calibration(cal)
    return cal


@router.post("/api/mocap/calibrations/import")
def import_calibration(body: dict):
    """Known camera matrices (a calibrated rig, a render): {name, cameras: [{K: 3x3, D: [k1, k2, p1, p2, k3], R: 3x3, t: [3], size: [w, h]}]},
    R and t take points from camera 1's coordinates to this camera's (x right, y down, z forward, metres)."""
    from . import multicam as MC
    if len(body.get("cameras") or []) < 2:
        raise HTTPException(400, "at least two cameras")
    try:
        return MC.save_calibration({"name": body.get("name") or "", "cameras": body["cameras"], "source": "imported"})
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.delete("/api/mocap/calibrations/{cal_id}")
def delete_calibration(cal_id: str):
    from . import multicam as MC
    f = MC.CAL_DIR / f"{cal_id}.json"
    if any(c in cal_id for c in "/\\.:") or not f.is_file():
        raise HTTPException(404, "no such calibration")
    f.unlink()
    return {"ok": True}


@router.post("/api/characters/{cid}/motions/multicam")
async def multicam_motion(cid: str, body: dict):
    """body: {name, calibration (id), fps, model, tracks: [per camera: [frame: null | 33 x [u, v, visibility]]], offsets: [frames] | "auto"}.
    Triangulates the cameras' 2D landmarks into a real 3D track (floor-aligned) and saves it as a motion of the character."""
    from . import multicam as MC
    _ch(cid)
    try:
        cal = MC.load_calibration(body.get("calibration", ""))
    except (FileNotFoundError, ValueError):
        raise HTTPException(404, "no such calibration")
    tracks = body.get("tracks") or []
    if len(tracks) != len(cal["cameras"]):
        raise HTTPException(400, f"the calibration has {len(cal['cameras'])} cameras, {len(tracks)} tracks were sent")
    offs = body.get("offsets")
    try:
        if offs == "auto":
            offs, how = await asyncio.to_thread(MC.auto_offsets, tracks), "auto (from the motion)"
        elif isinstance(offs, list) and len(offs) == len(tracks):
            how = "manual"
        else:
            offs, how = [0] * len(tracks), "none (the first frames of the videos are the same moment)"
        frames, rep = await asyncio.to_thread(MC.triangulate, cal, tracks, [int(x) for x in offs])
        world, info = await asyncio.to_thread(MC.to_world, frames, float(body.get("fps") or 30))
    except (ValueError, RuntimeError) as e:
        raise HTTPException(422, str(e))
    rep.update(info)
    rep["sync"] = how
    meta = {"cameras": {"calibration": cal["id"], "count": len(cal["cameras"]), "report": rep}}
    m = await asyncio.to_thread(M.save_motion, cid, body.get("name", "cameras"), "multicam",
                                f"{body.get('model', 'MediaPipe Pose')} x {len(tracks)} cameras, triangulated (OpenCV)", world, meta)
    return {"motion": m, "report": rep}


# ------------------------------------------------------------------ Prompt to Motion (MoMask)
@router.post("/api/characters/{cid}/motions/generate")
async def generate_motion(cid: str, body: dict):
    """body: text, style, duration_s (0 = MoMask estimates; max 9.8 s), seed, guidance, temperature, variations (1-4), speed, intensity, loop,
    in_place, fps, continue_from (motion id). Each variation is saved as a motion of the character."""
    from . import momask
    _ch(cid)
    try:
        return await asyncio.to_thread(momask.generate_motions, cid, body)
    except (ValueError, RuntimeError, FileNotFoundError) as e:
        raise HTTPException(422, str(e))


@router.post("/api/characters/{cid}/motions/{mid}/refine")
async def refine_motion(cid: str, mid: str, body: dict):
    """Regenerates the section start_s..end_s of a Prompt-to-Motion motion from body.text, keeping the rest (MoMask's masked editing)."""
    from . import momask
    _ch(cid)
    try:
        return await asyncio.to_thread(momask.refine_motion, cid, mid, body)
    except StopIteration:
        raise HTTPException(404, "no such motion")
    except (ValueError, RuntimeError, FileNotFoundError) as e:
        raise HTTPException(422, str(e))


@router.post("/api/mocap/transcode")
async def transcode(file: UploadFile = File(...)):
    """Converts a video the browser cannot decode (AVI, some MOV) to H.264 MP4 with FFmpeg (imageio-ffmpeg), so MediaPipe can read it."""
    try:
        import imageio_ffmpeg
    except ImportError:
        raise HTTPException(503, "FFmpeg is not installed: Settings > Dependencies > OpenCV + NumPy (includes FFmpeg)")
    import subprocess
    ext = Path(file.filename or "v.avi").suffix.lower()[:6] or ".avi"
    with tempfile.TemporaryDirectory(prefix="ge_tc_") as d:
        src, dst = Path(d) / f"in{ext}", Path(d) / "out.mp4"
        src.write_bytes(await file.read())
        r = await asyncio.to_thread(subprocess.run, [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-i", str(src), "-c:v", "libx264", "-pix_fmt", "yuv420p",
                                                    "-preset", "veryfast", "-crf", "18", "-an", str(dst)],
                                    capture_output=True, text=True, timeout=1800, creationflags=0x08000000)
        if r.returncode or not dst.is_file():
            raise HTTPException(422, "FFmpeg could not convert the video: " + (r.stderr or "")[-400:])
        return Response(dst.read_bytes(), media_type="video/mp4")


@router.get("/api/mocap/models/{name}")
def mocap_model(name: str):
    if name not in MP_MODELS.values() or not (MP_DIR / name).is_file():
        raise HTTPException(404, "model not downloaded: Settings > Dependencies > MediaPipe Pose")
    return FileResponse(MP_DIR / name, media_type="application/octet-stream")


@router.delete("/api/characters/{cid}")
def delete_character(cid: str):
    _ch(cid)
    CH.delete(cid)
    return {"ok": True}


# ------------------------------------------------------------------ Mesh2Motion, built from vendor/mesh2motion-app (MIT), served locally
@router.get("/mesh2motion/{path:path}")
def m2m(path: str):
    if not path:
        path = "create.html"
    f = (M2M_DIST / path).resolve()
    if M2M_DIST.resolve() not in f.parents and f != M2M_DIST.resolve() or not f.is_file():
        raise HTTPException(404, "not found (is Mesh2Motion built? see Settings > Dependencies)")
    if f.suffix == ".html":   # God's Eye's bridge: load a character from God's Eye, save exports back as versions
        html = f.read_text(encoding="utf-8")
        tag = f'<script>{BRIDGE.read_text(encoding="utf-8")}</script>'
        return HTMLResponse(html.replace("</body>", tag + "</body>") if "</body>" in html else html + tag)
    return FileResponse(f)
