"""Headless 3D Engine driver (blender -b). The OpenCode 3D Engine MCP is left untouched."""
import asyncio, json, os, subprocess
from . import config as C
from .services import find_blender


class BlenderError(Exception):
    pass


RUNNING: dict = {}   # pid -> {"mode", "started"}: the 3D Engine processes this backend started and is waiting for (an orphan is one not here)
ENDED: dict = {}     # pid -> when it ended: the process list is read every 10 s, so a process that just ended can still be in it
ON_START: list = []  # fn(pid, mode): jobs.py notes the process on the running job's log


def _run(mode_args: list[str], timeout=900, env: dict | None = None) -> dict:
    b = find_blender()
    if not b:
        raise BlenderError("3D Engine is not installed")
    import time as _t
    proc = subprocess.Popen([b["exe"], "-b", "--factory-startup", "--python", str(C.BLENDER_SCRIPT), "--", *mode_args],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, creationflags=0x08000000,
                            env={**os.environ, **env} if env else None)
    RUNNING[proc.pid] = {"mode": mode_args[0] if mode_args else "", "started": _t.time()}
    for h in ON_START:
        try:
            h(proc.pid, mode_args[0] if mode_args else "")
        except Exception:   # noqa
            pass
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()          # never leave a 3D Engine process running on its own
        proc.communicate()
        raise BlenderError(f"3D Engine ({mode_args[0] if mode_args else ''}) did not finish within {timeout} s and was stopped")
    finally:
        RUNNING.pop(proc.pid, None)
        ENDED[proc.pid] = _t.time()
        for k in [k for k, v in ENDED.items() if _t.time() - v > 300]:
            ENDED.pop(k, None)

    from types import SimpleNamespace
    p = SimpleNamespace(stdout=out or "", stderr=err or "", returncode=proc.returncode)
    line = next((l for l in reversed(p.stdout.splitlines()) if l.startswith("@@REPORT@@")), None)
    if not line:
        raise BlenderError(f"3D Engine produced no report (exit {p.returncode}): {(p.stdout + p.stderr)[-600:]}")
    rep = json.loads(line[len("@@REPORT@@"):])
    if rep.get("error"):
        raise BlenderError(rep["error"])
    return rep


# smoothing level -> (Taubin iterations, pass-band). Higher level removes larger-scale facets (and some wrinkle detail).
SMOOTH_LEVELS = {0: (0, 0.1), 1: (80, 0.10), 2: (150, 0.05), 3: (250, 0.025)}


async def process(src_glb: str, out_dir: str, level: int = 0) -> dict:
    it, kpb = SMOOTH_LEVELS.get(int(level), SMOOTH_LEVELS[0])
    return await asyncio.to_thread(_run, ["process", src_glb, out_dir, str(it), str(kpb)])


async def verify(glb: str) -> dict:
    return await asyncio.to_thread(_run, ["verify", glb])


# polygon budgets for game-ready quad meshes (target quad faces)
POLY_BUDGETS = {"low": 2000, "medium": 6000, "high": 15000, "ultra": 30000}
COLOR_MODES = {"auto": "auto", "picture": "on", "generator": "off"}


async def retopo(src_glb: str, out_dir: str, faces: int = 6000, tex: int = 2048, level: int = 2, normal: bool = True,
                 ref: str | None = None, colors: str = "auto", materials: list[dict] | None = None, name: str = "model", parts: str = "auto") -> dict:
    """Clean quad mesh with a polygon budget + baked PBR maps (+ FBX/OBJ that keep the quads, previews, edge list).
    materials: [{name, color '#rrggbb', metallic, roughness}] from the reference, used where the generator's channels are flat
    and to split the mesh into parts (parts="auto"; "off" keeps one mesh). name: the model's root object name."""
    it, kpb = SMOOTH_LEVELS.get(int(level), SMOOTH_LEVELS[2])
    mpath = "-"
    if materials:
        mpath = os.path.join(out_dir, "_materials.json")
        os.makedirs(out_dir, exist_ok=True)
        with open(mpath, "w", encoding="utf-8") as f:
            json.dump(materials, f)
    args = ["retopo", src_glb, out_dir, str(int(faces)), str(int(tex)), str(it), str(kpb), "1" if normal else "0", ref or "-", COLOR_MODES.get(colors, "auto"), mpath,
            name or "model", "off" if parts == "off" else "auto"]
    try:
        try:
            return await asyncio.to_thread(_run, args, 2400)
        except BlenderError as e:
            if "produced no report" not in str(e):
                raise
            # Blender itself crashed: on 19 Nov 2026 QuadriFlow died with bad_alloc inside qflow::subdivide_edgeDiff (a C++ crash
            # that takes the whole process). Run again without QuadriFlow: triangle decimation, the same fallback it uses on errors.
            rep = await asyncio.to_thread(_run, args, 2400, {"GODSEYE_QUADRIFLOW": "0"})
            rep.setdefault("warnings", []).append("Blender crashed inside QuadriFlow (quad remesh); rebuilt with triangle decimation instead")
            return rep
    finally:
        if mpath != "-":
            try:
                os.remove(mpath)
            except OSError:
                pass


async def export_pack(spec: dict) -> dict:
    """Export Studio files for one engine target (see process.py run_export_pack)."""
    os.makedirs(spec["out_dir"], exist_ok=True)
    spath = os.path.join(spec["out_dir"], "_export.json")
    with open(spath, "w", encoding="utf-8") as f:
        json.dump(spec, f)
    try:
        return await asyncio.to_thread(_run, ["export_pack", spath], 2400)
    finally:
        try:
            os.remove(spath)
        except OSError:
            pass


async def assemble(spec: dict, out_dir: str) -> dict:
    """Place separately built part models into one game model (see process.py run_assemble)."""
    os.makedirs(out_dir, exist_ok=True)
    spath = os.path.join(out_dir, "_assemble.json")
    with open(spath, "w", encoding="utf-8") as f:
        json.dump(spec, f)
    try:
        return await asyncio.to_thread(_run, ["assemble", spath, out_dir], 1800)
    finally:
        try:
            os.remove(spath)
        except OSError:
            pass


async def silhouettes(glb: str, out_dir: str, res: int = 512, yaw: float = 0.0, scan: int = 0) -> dict:
    """Six orthographic white-on-black outlines (front, back, left, right, top, bottom) of the model turned by `yaw` degrees
    -> {silhouettes: {view: png}, size_m}; or with scan=N only the front outline at N evenly spaced turns -> {scan: {deg: png}}."""
    os.makedirs(out_dir, exist_ok=True)
    return await asyncio.to_thread(_run, ["silhouettes", glb, out_dir, str(int(res)), str(float(yaw)), str(int(scan))], 300)


async def wire(glb: str, png: str, res: int = 768, style: str = "wire") -> dict:
    return await asyncio.to_thread(_run, ["wire", glb, png, str(int(res)), style], 300)


async def edit(blend: str, out_dir: str, edits: dict, name: str) -> dict:
    """Apply part edits (rename / move / rotate / scale / pivot / real height / origin) to model.blend and export everything again
    into out_dir (which must not be the model folder itself; the caller moves the files in after a successful run)."""
    os.makedirs(out_dir, exist_ok=True)
    epath = os.path.join(out_dir, "_edits.json")
    with open(epath, "w", encoding="utf-8") as f:
        json.dump(edits, f)
    try:
        return await asyncio.to_thread(_run, ["edit", blend, out_dir, epath, name], 900)
    finally:
        try:
            os.remove(epath)
        except OSError:
            pass


async def carve(glb: str, spec_path: str, out_glb: str) -> dict:
    """Six-view silhouette carving (visual hull) of a generated mesh -> out_glb + report (see blender/process.py run_carve)."""
    return await asyncio.to_thread(_run, ["carve", glb, spec_path, out_glb], 900)
