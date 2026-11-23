"""Export Studio: engine-ready packages of a game model for Unity URP, Unity HDRP or Unreal Engine 5, plus FBX / GLB / glTF / OBJ / USD.

One export = one job ("export") that:
  1. 3D Engine (Blender, process.py export_pack): LOD0 from model.blend, LOD1..LOD3 at the chosen triangle shares, convex collision,
     optional ambient-occlusion bake of the whole model, the engine FBX layout, the other formats; then every model file written is
     imported again and counted.
  2. Engine textures at the chosen size (Pillow):
       Unreal:  T_<Name>_BC (sRGB), T_<Name>_N (DirectX normal: green flipped), T_<Name>_ORM (R occlusion, G roughness, B metallic)
       Unity:   the Unity packager's own maps (URP MetallicSmoothness + Occlusion, HDRP MaskMap) from base colour / normal / ORM
     With the AO bake on, the baked occlusion is multiplied into the occlusion channel.
  3. Engine check: Unity - the package is imported into a throwaway project (headless Unity); Unreal - the files are imported into a
     throwaway Unreal project by UnrealEditor-Cmd with ue_import_check.py, and what Unreal made of them is read back.
  4. A zip of everything and a summary (triangles, vertices, objects, materials, texture size, LODs, file size, target, validation).

Exports go to <exports>/export-studio/<model>/<run>/; the model folder itself is never changed.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import threading
import time
import zipfile
from pathlib import Path

from PIL import Image, ImageChops, ImageOps

from . import blender, config as C, db, jobs

ROOT = C.EXPORTS / "export-studio"
TARGETS = {"unity_urp": "Unity URP", "unity_hdrp": "Unity HDRP", "unreal5": "Unreal Engine 5", "none": "Files only"}
FORMATS = ("fbx", "glb", "gltf", "obj", "usd")
TEX_SIZES = (512, 1024, 2048, 4096)
STAGES = ["LODs, collision and files (3D Engine)", "Engine textures", "Engine import check", "Package"]
UE_ROOT = Path(os.environ.get("GODSEYE_UE_ROOT", r"C:\Program Files\Epic Games"))
UE_PROJECT = C.CACHE_DIR / "unreal-check" / "GodsEyeCheck"
_ue_lock = threading.Lock()


def engine_name(model: str) -> str:
    return "".join(w.capitalize() for w in re.split(r"[^a-zA-Z0-9]+", model) if w) or "Model"


def unreal_editor() -> Path | None:
    """UnrealEditor-Cmd.exe of the newest installed Unreal Engine 5 (Epic Games folder)."""
    cands = sorted(UE_ROOT.glob("UE_5.*/Engine/Binaries/Win64/UnrealEditor-Cmd.exe"), key=lambda p: [int(x) for x in re.findall(r"\d+", p.parts[-5])] or [0])
    return cands[-1] if cands else None


def _model_dir(model: str) -> Path:
    if not re.fullmatch(r"[a-z0-9_]+", model or ""):
        raise ValueError("bad model name")
    d = C.MODELS3D / model
    if not (d / "model.blend").is_file():
        raise ValueError("this model has no model.blend (only game-ready models can be exported here)")
    return d


async def start(model: str, opts: dict) -> dict:
    d = _model_dir(model)
    target = opts.get("target", "unreal5")
    if target not in TARGETS:
        raise ValueError("target must be one of " + ", ".join(TARGETS))
    fmts = [f for f in (opts.get("formats") or []) if f in FORMATS]
    lods = [max(0.01, min(0.95, float(x) / 100)) for x in (opts.get("lods") or [50, 25, 12])][:3]
    if any(b >= a for a, b in zip([1.0] + lods, lods)):
        raise ValueError("each LOD must keep fewer triangles than the one before it")
    tex = int(opts.get("tex", 2048))
    if tex not in TEX_SIZES:
        raise ValueError("texture size must be 512, 1024, 2048 or 4096")
    if target == "unreal5" and opts.get("validate", True) and not unreal_editor():
        raise ValueError("Unreal Engine 5 is not installed, so the Unreal import check cannot run (turn the check off to export anyway)")
    params = {"model": model, "target": target, "formats": fmts, "lods": lods, "tex": tex, "bake_ao": bool(opts.get("bake_ao", True)),
              "validate": bool(opts.get("validate", True)), "_stages": STAGES, "prompt": f"export {model} for {TARGETS[target]}"}
    j = jobs.new_job("export", params)
    await jobs.enqueue(j)
    return j


def runs(model: str) -> list[dict]:
    out = []
    for f in sorted((ROOT / model).glob("*/summary.json"), reverse=True):
        try:
            out.append(json.loads(f.read_text(encoding="utf-8")))
        except Exception:
            pass
    return out


def _resized(path: Path, size: int, mode: str) -> Image.Image:
    with Image.open(path) as im:
        im = im.convert(mode)
        return im.resize((size, size), Image.LANCZOS) if im.size != (size, size) else im.copy()


def _orm(d: Path, size: int, ao: Path | None) -> Image.Image:
    p = d / "textures" / "occlusion_roughness_metallic.png"
    orm = _resized(p, size, "RGB") if p.is_file() else Image.new("RGB", (size, size), (255, 153, 0))
    if ao and ao.is_file():
        r, g, b = orm.split()
        baked = _resized(ao, size, "L")
        orm = Image.merge("RGB", (ImageChops.multiply(r, baked), g, b))
    return orm


async def run(j: dict):
    p = j["params"]
    model = p["model"]
    d = _model_dir(model)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out = ROOT / model / f"{stamp}_{p['target']}"
    out.mkdir(parents=True, exist_ok=True)
    summary = await export(j, p, d, out)
    problems = summary["validation"]["problems"]
    await jobs.finish(j, "done" if not problems else "error", result={"export": summary},
                      error=None if not problems else "Export written, but the check found problems: " + "; ".join(problems[:4]))


async def export(j: dict, p: dict, d: Path, out: Path) -> dict:
    """The export itself, from a model folder d (model.blend with a ge_root object, textures/, report.json) into out. Used by the
    Export Studio's job (a library model) and by the asset pipeline's export stage (a folder it writes from its approved versions).
    p: model, target, formats, lods, tex, bake_ao, validate. Returns the summary (also written to out/summary.json)."""
    model = p["model"]
    en = engine_name(model)
    t0 = time.time()
    await jobs.emit(j, stage=0, progress=0.03, message="3D Engine: LODs, collision" + (", ambient occlusion bake" if p["bake_ao"] else "") + " and the files")
    rep = await blender.export_pack({"blend": str(d / "model.blend"), "out_dir": str(out), "name": model, "engine_name": en, "target": p["target"],
                                     "formats": p["formats"], "lods": p["lods"], "tex": p["tex"], "bake_ao": p["bake_ao"]})
    jobs.check(j)
    ao = out / "ao_bake.png" if rep.get("ao") else None
    size = p["tex"]
    validation: dict = {"files_reimported": {}, "problems": []}
    for rel, c in (rep.get("validation") or {}).items():
        validation["files_reimported"][rel] = c
        if c.get("error"):
            validation["problems"].append(f"{rel} could not be read back: {c['error']}")
        elif not c.get("triangles"):
            validation["problems"].append(f"{rel} came back with no triangles")
    if rep.get("format_errors"):
        validation["problems"] += [f"{k}: {v}" for k, v in rep["format_errors"].items()]
    base = d / "textures" / "base_color.png"
    nrm = d / "textures" / "normal.png"
    await jobs.emit(j, stage=1, progress=0.55, message=f"Writing the {TARGETS[p['target']]} textures at {size} px")
    engine_files: list[str] = []
    if p["target"] == "unreal5":
        ud = out / "unreal"
        tx = {"base": ud / f"T_{en}_BC.png", "normal": ud / f"T_{en}_N.png", "orm": ud / f"T_{en}_ORM.png"}
        _resized(base, size, "RGB").save(tx["base"])
        if nrm.is_file():
            r, g, b = _resized(nrm, size, "RGB").split()
            Image.merge("RGB", (r, ImageOps.invert(g), b)).save(tx["normal"])   # Unreal reads DirectX normals (green down)
        else:
            tx.pop("normal")
        _orm(d, size, ao).save(tx["orm"])
        engine_files = [str(f) for f in tx.values()]
        jobs.check(j)
        if p["validate"]:
            await jobs.emit(j, stage=2, progress=0.65, message="Importing into a throwaway Unreal Engine 5 project (headless)")
            spec = {"mesh": str(ud / f"{rep['unreal_mesh']}.fbx"), "lods": [str(ud / f"{rep['unreal_mesh']}_LOD{i}.fbx") for i in range(1, len(p["lods"]) + 1)],
                    "textures": {k: str(v) for k, v in tx.items()}, "dest": f"/Game/GodsEye/{en}", "material": f"M_{en}",
                    "out_json": str(out / "unreal_check.json")}
            ue = await asyncio.to_thread(unreal_check, spec)
            validation["unreal"] = ue
            if ue.get("errors"):
                validation["problems"] += [f"Unreal: {e}" for e in ue["errors"]]
            want = [l["triangles"] for l in rep["lods"]]
            got = [l.get("triangles") for l in ue.get("lods") or []]
            if got and len(got) != len(want):
                validation["problems"].append(f"Unreal has {len(got)} LODs, {len(want)} were exported")
            dims = rep.get("dimensions_m") or []
            if ue.get("bounds_cm") and dims:
                # turned 90 degrees for Unreal (front to +X): Blender's depth becomes Unreal's X, width Y
                expect = sorted(x * 100 for x in dims)
                got_b = sorted(ue["bounds_cm"])
                if any(abs(a - b) > max(1.0, 0.03 * b) for a, b in zip(expect, got_b)):
                    validation["problems"].append(f"Unreal size {ue['bounds_cm']} cm differs from the model's {[round(x * 100, 1) for x in dims]} cm")
            if rep.get("collision_pieces") and ue.get("simple_collision") != rep["collision_pieces"]:
                validation["problems"].append(f"Unreal has {ue.get('simple_collision')} convex collision piece(s), {rep['collision_pieces']} were exported as UCX_")
    elif p["target"] in ("unity_urp", "unity_hdrp"):
        from . import unitypkg, unityverify
        pipe = p["target"].split("_")[1]
        sd = out / "unity" / model
        (sd / "textures").mkdir(parents=True, exist_ok=True)
        _resized(base, size, "RGB").save(sd / "textures" / "base_color.png")
        if nrm.is_file():
            _resized(nrm, size, "RGB").save(sd / "textures" / "normal.png")
        _orm(d, size, ao).save(sd / "textures" / "occlusion_roughness_metallic.png")
        meta = json.loads((d / "report.json").read_text(encoding="utf-8"))
        meta.setdefault("retopo", {})["lods"] = rep["lods"]
        meta["retopo"].setdefault("collision", {})["pieces"] = rep.get("collision_pieces")
        (sd / "report.json").write_text(json.dumps(meta), encoding="utf-8")
        data, summary = unitypkg.build(sd, pipe)
        pkg = out / f"{model}_{pipe.upper()}.unitypackage"
        pkg.write_bytes(data)
        engine_files = [str(pkg)]
        validation["unity_package"] = summary
        jobs.check(j)
        if p["validate"]:
            await jobs.emit(j, stage=2, progress=0.65, message=f"Importing the package into a throwaway Unity {pipe.upper()} project (headless)")
            res = await asyncio.to_thread(unityverify.check, str(pkg), model, pipe)
            v = unityverify.verdict(res, summary)
            u = res.get("unity") or {}
            validation["unity"] = {**v, "editor": res.get("editor") or res.get("version"), "lod_group": [len(l.get("renderers") or []) for l in (u.get("lod_group") or [])],
                                   "colliders": len(u.get("colliders") or []), "materials": [m.get("name") for m in u.get("materials") or []]}
            if v["verdict"] == "skipped":
                validation["problems"].append(f"Unity check skipped: {'; '.join(v['reasons'])}")
            elif v["verdict"] != "ok":
                validation["problems"] += [f"Unity: {x}" for x in v["reasons"]]
    # package
    await jobs.emit(j, stage=3, progress=0.95, message="Packing the export into one zip")
    zp = out / f"{model}_{p['target']}.zip"
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
        for f in out.rglob("*"):
            if f.is_file() and f != zp and f.name not in ("unreal_check_spec.json", "summary.json"):
                z.write(f, f.relative_to(out))
    lod0 = rep.get("lod0") or {}
    checked = p["validate"] and (("unreal" in validation) or (validation.get("unity", {}).get("verdict") == "ok"))
    status = "failed" if validation["problems"] else ("passed" if checked else "files checked (engine check off)" if p["target"] != "none" else "files checked")
    # "model_name" / "engine_version", not "model" / "engine": the Task Manager reads those keys as the AI models a task used
    summary = {"run": out.name, "model_name": model, "target": p["target"], "target_name": TARGETS[p["target"]], "time": time.time(),
               "seconds": round(time.time() - t0), "triangles": lod0.get("triangles"), "vertices": lod0.get("vertices"), "objects": lod0.get("objects"),
               "materials": lod0.get("materials"), "texture_size": size, "lods": rep.get("lods"), "lod_count": len(rep.get("lods") or []),
               "collision_pieces": rep.get("collision_pieces"), "dimensions_m": rep.get("dimensions_m"), "ao_bake": rep.get("ao"),
               "files": {**rep.get("files", {}), **{os.path.relpath(f, out).replace("\\", "/"): os.path.getsize(f) for f in engine_files}},
               "zip": zp.name, "zip_bytes": zp.stat().st_size, "formats": rep.get("formats") or {}, "validation": validation, "status": status,
               "engine_name": en, "unreal_mesh": rep.get("unreal_mesh"), "mesh_checks": rep.get("mesh_checks"), "pivot": rep.get("pivot")}
    (out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def unreal_check(spec: dict, timeout: int = 1800) -> dict:
    """Import the Unreal files into the throwaway project with UnrealEditor-Cmd + ue_import_check.py (one at a time)."""
    exe = unreal_editor()
    if not exe:
        return {"errors": ["Unreal Engine 5 is not installed"]}
    with _ue_lock:
        UE_PROJECT.joinpath("Content").mkdir(parents=True, exist_ok=True)
        up = UE_PROJECT / "GodsEyeCheck.uproject"
        if not up.is_file():
            up.write_text(json.dumps({"FileVersion": 3, "EngineAssociation": "", "Description": "God's Eye throwaway project for checking Unreal exports",
                                      "Plugins": [{"Name": "PythonScriptPlugin", "Enabled": True}, {"Name": "EditorScriptingUtilities", "Enabled": True}]}), encoding="utf-8")
        sp = Path(spec["out_json"]).with_name("unreal_check_spec.json")
        sp.write_text(json.dumps({**spec, "quit": True}), encoding="utf-8")
        Path(spec["out_json"]).unlink(missing_ok=True)
        script = Path(__file__).with_name("ue_import_check.py")
        t0 = time.time()
        try:
            # the full editor, headless (-ExecutePythonScript): the static mesh editing subsystem (LOD import) does not exist in the
            # -run=pythonscript commandlet. Forward slashes: Unreal's parser read "\ue_import_check.py" as an escape and lost the "\ue".
            r = subprocess.run([str(exe), str(up), f"-ExecutePythonScript={script.as_posix()}", "-unattended", "-nullrhi", "-nosplash", "-nosound", "-nop4"],
                               capture_output=True, text=True, timeout=timeout, creationflags=0x08000000, env={**os.environ, "GODSEYE_UE_SPEC": str(sp)})
        except subprocess.TimeoutExpired:
            return {"errors": [f"Unreal did not finish within {timeout // 60} minutes"]}
        try:
            res = json.loads(Path(spec["out_json"]).read_text(encoding="utf-8"))
        except Exception:
            tail = (r.stdout or "")[-800:] + (r.stderr or "")[-400:]
            return {"errors": [f"Unreal wrote no result (exit {r.returncode})"], "log_tail": tail}
        res["seconds"] = round(time.time() - t0)
        res["exit_code"] = r.returncode
        return res


jobs.EXTRA_RUNNERS["export"] = run
