"""Runs CAD jobs in FreeCAD (headless FreeCADCmd, its own Python 3.11) and FBX / GLB conversion in Blender. The CAD kernel is
independent of whichever AI wrote the spec."""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

from .. import config as C

HERE = Path(__file__).parent
FREECAD_DEFAULT = Path(r"D:\GodsEyeTools\FreeCAD\bin\FreeCADCmd.exe")


def freecad_exe() -> Path | None:
    p = Path((C.get_settings().get("core") or {}).get("freecad") or FREECAD_DEFAULT)
    return p if p.is_file() else None


def status() -> dict:
    exe = freecad_exe()
    from .. import services
    b = services.find_blender()
    return {"freecad": str(exe) if exe else None, "freecad_ok": bool(exe), "blender": b["exe"] if b else None}


def run_freecad(job: dict, timeout: int = 600) -> dict:
    exe = freecad_exe()
    if not exe:
        return {"ok": False, "errors": [f"FreeCAD is not installed at {FREECAD_DEFAULT}"]}
    with tempfile.TemporaryDirectory(prefix="ge_cad_") as d:
        jp, rp = Path(d) / "job.json", Path(d) / "result.json"
        jp.write_text(json.dumps({**job, "result": str(rp)}), encoding="utf-8")
        env = dict(os.environ, GE_CAD_JOB=str(jp))
        t0 = time.time()
        try:
            p = subprocess.run([str(exe), str(HERE / "fc_build.py")], env=env, capture_output=True, text=True, timeout=timeout,
                               creationflags=0x08000000, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            return {"ok": False, "errors": [f"FreeCAD did not finish within {timeout} s"]}
        if not rp.is_file():
            return {"ok": False, "errors": ["FreeCAD stopped without a result: " + ((p.stderr or "") + (p.stdout or ""))[-800:]]}
        r = json.loads(rp.read_text(encoding="utf-8"))
        r["wall_seconds"] = round(time.time() - t0, 2)
        log = "\n".join(l for l in ((p.stdout or "") + (p.stderr or "")).splitlines() if "Exception" in l or "Error" in l)
        if log:
            r["freecad_log"] = log[-1500:]
        return r


def run_blender(manifest: dict, timeout: int = 600) -> dict:
    from .. import services
    b = services.find_blender()
    if not b:
        return {"ok": False, "errors": ["Blender is not installed"]}
    with tempfile.TemporaryDirectory(prefix="ge_cadb_") as d:
        mp, rp = Path(d) / "manifest.json", Path(d) / "result.json"
        mp.write_text(json.dumps({**manifest, "result": str(rp)}), encoding="utf-8")
        try:
            p = subprocess.run([b["exe"], "-b", "--factory-startup", "--python", str(HERE / "blender_export.py"), "--", str(mp)],
                               capture_output=True, text=True, timeout=timeout, creationflags=0x08000000, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            return {"ok": False, "errors": [f"Blender did not finish within {timeout} s"]}
        if not rp.is_file():
            return {"ok": False, "errors": ["Blender stopped without a result: " + ((p.stderr or "") + (p.stdout or ""))[-800:]]}
        return json.loads(rp.read_text(encoding="utf-8"))
