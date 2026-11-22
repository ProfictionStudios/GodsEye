"""CAD Studio operations: compile a request (text + reference images) into a spec with the chosen AI, build it with FreeCAD, change
parameters, edit with instructions, keep versions, validate, export and read the exports back."""
from __future__ import annotations

import asyncio
import base64
import json
import time
from pathlib import Path

from . import kernel as K, projects as PR, spec as S

IMAGE_READ = """You are reading reference images for a CAD model. Describe precisely, as a list:
- the object and its parts (components), their shapes (box, cylinder, plate, tube, revolved profile...), how they connect;
- every visible feature: holes (through / blind, count, pattern), slots, bends, fillets, chamfers, ribs, threads, symmetry;
- every dimension written on the image (drawings, sketches, blueprints) exactly as written, with its units;
- proportions between parts when no dimension is written (say "about 2x as wide as tall"), never invent millimetre values from a photo;
- the kind of image (photo, engineering drawing, orthographic views, sketch, CAD screenshot)."""

EDIT = """Here is the current CAD specification of the design (JSON). Change it as the user asks and return the COMPLETE updated
specification as one ```json block in the same format. Keep everything the user did not ask to change, keep parameter names, and keep
dimensions the user set. If the request is impossible or ambiguous, still return the spec and put a question in "questions".

Current specification:
```json
{spec}
```

User's change: {instruction}"""


def _b64(p: Path) -> str:
    from ..projectmemory import compiler
    return compiler.b64(str(p))[0]


async def _local(model_key: str | None, role: str, system: str, user: str, images: list[str], think: bool) -> tuple[str, str]:
    from ..core import providers as P, roles, registry, hardware
    if model_key:
        m = await registry.get(model_key)
        if not m:
            raise RuntimeError(f"{model_key} is not available")
        pid, mid = m["provider"], m["id"]
    else:
        d = await roles.pick(role)
        pid, mid, m = d["provider"], d["model"], await registry.get(d["key"])
    prov = P.get(pid)
    prep = await hardware.prepare(pid, m or {"id": mid, "provider": pid}, 32768)
    msg = {"role": "user", "content": user}
    if images:
        msg["images"] = images
    text = ""
    async with hardware.lock_for(pid):
        async for ev in prov.chat(mid, [{"role": "system", "content": system}, msg], None,
                                  {"num_ctx": max(prep["ctx"], 49152) if think else prep["ctx"], "temperature": 0.15, "think": think,
                                   "max_tokens": 20000}):   # thinking + a full multi-part spec needs room (12k ran out on a 5-part fan)
            if ev["type"] == "token":
                text += ev["text"]
            elif ev["type"] == "error":
                raise RuntimeError(ev["error"])
    return text, f"{pid}/{mid}"


async def ask(agent: str, system: str, user: str, image_paths: list[Path], think: bool = True) -> dict:
    """agent: 'auto' | '<provider>/<model>' (local / OpenAI-compatible) | a CLI agent id from AI Agent Manager (claude, codex, gemini, ...).
    Returns {text, agent, image_reading?}. CLI agents cannot see the pictures, so the local vision model reads them first and that
    reading (labelled as such) goes into their prompt."""
    images = [_b64(p) for p in image_paths]
    from ..aimanager import providers as aim
    if agent in (aim.catalog() or {}) and aim.catalog()[agent].get("type") == "cli":
        reading = ""
        if images:
            reading, _ = await _local(None, "vision", "You read pictures precisely and do not guess numbers.", IMAGE_READ, images, False)
        prompt = (system + "\n\n" + (f"The user attached {len(images)} reference image(s). A local vision model read them as follows (its reading, "
                                     f"not the pictures themselves):\n{reading}\n\n" if reading else "") + user)
        chunks = []

        async def on(c):
            chunks.append(c)
        r = await aim.run(agent, prompt, on)
        if not r.get("ok"):
            raise RuntimeError(f"{agent}: {r.get('error')}")
        return {"text": r["text"], "agent": agent, "image_reading": reading or None}
    key = None if agent in ("", "auto", None) else agent
    text, used = await _local(key, "vision" if images else "reasoning", system, user, images, think)
    return {"text": text, "agent": used, "image_reading": None}


async def compile_spec(prompt: str, image_paths: list[Path], agent: str = "auto", units: str = "mm") -> dict:
    """Request (+ images) -> {spec (normalised), raw, estimated, questions, agent, attempts}. One repair round if the JSON does not validate."""
    system = "You are a CAD engineer who writes precise, buildable parametric CAD specifications.\n\n" + S.SCHEMA + "\n\n" + S.EXAMPLE
    user = (f"Display units requested: {units}.\n" + (f"{len(image_paths)} reference image(s) are attached: use them for shape, features and "
            "proportions; use only dimensions that are written on them or given by the user.\n" if image_paths else "") + f"Request: {prompt}")
    r = await ask(agent, system, user, image_paths)
    attempts, last_err = 1, None
    for _ in range(2):
        try:
            raw = S.extract_json(r["text"])
            raw["units"] = raw.get("units") or units
            spec = S.normalise(raw)
            return {"spec": spec, "raw": raw, "estimated": raw.get("estimated") or [], "questions": raw.get("questions") or [],
                    "assembly": raw.get("assembly") or [], "manufacturing": raw.get("manufacturing") or [], "agent": r["agent"],
                    "image_reading": r.get("image_reading"), "attempts": attempts}
        except S.SpecError as e:
            last_err = str(e)
            attempts += 1
            r = await ask(agent, system, user + f"\n\nYour previous specification was not valid: {e}\nReturn the corrected complete specification.",
                          image_paths)
    raise S.SpecError(f"the AI's specification is still invalid after a repair: {last_err}")


# ------------------------------------------------------------------ versions
def _summary(res: dict) -> dict:
    v = res.get("validation") or {}
    return {"status": "failed" if res.get("errors") else (v.get("status") or "unknown"), "errors": res.get("errors") or [],
            "issues": v.get("issues") or [], "components": len(v.get("components") or {}), "closed_solids": v.get("closed_solids")}


def generate(proj: dict, spec: dict, note: str, source: str = "user") -> dict:
    """Build a new version. It becomes current only when every feature built; otherwise the previous valid version stays current."""
    spec = S.normalise(spec)
    n, d = PR.new_version_dir(proj)
    (d / "spec.json").write_text(json.dumps(spec, indent=1), encoding="utf-8")
    res = K.run_freecad({"op": "build", "spec": spec, "out": str(d)})
    view = res.pop("view", None)
    if view:
        (d / "view.json").write_text(json.dumps(view), encoding="utf-8")
    (d / "result.json").write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    sm = _summary(res)
    ver = {"n": n, "created": time.time(), "note": note[:300], "source": source, **sm, "seconds": res.get("wall_seconds")}
    proj["versions"].append(ver)
    # current moves only to a model whose every component is a valid closed solid (22 Nov 2026: an AI edit that made self-intersecting
    # geometry became current); anything else stays viewable as a version, and the previous valid model is kept
    if not sm["errors"] and res.get("ok") and sm["closed_solids"]:
        proj["current"] = n
    ver["became_current"] = proj["current"] == n
    PR.save(proj)
    PR.remember(proj, "generation", f"v{n}: {note[:200]} -> {sm['status']}", {"version": n, "issues": sm["issues"][:10], "errors": sm["errors"][:5]})
    return {"version": ver, "result": res, "current": proj["current"]}


def current_spec(proj: dict) -> dict:
    if not proj.get("current"):
        raise ValueError("this project has no valid version yet")
    return json.loads((PR.version_dir(proj, proj["current"]) / "spec.json").read_text(encoding="utf-8"))


def change_params(proj: dict, values: dict[str, float], units: str = "mm") -> dict:
    f = S.UNITS.get(units, 1.0)
    sp = current_spec(proj)
    conv = {k: (v if (sp["parameters"].get(k, {}).get("unit") != "mm") else v * f) for k, v in values.items()}
    new = S.set_params(sp, conv)
    return generate(proj, new, "parameters: " + ", ".join(f"{k}={values[k]:g} {units if sp['parameters'][k]['unit'] == 'mm' else sp['parameters'][k]['unit']}" for k in values), "parameters")


async def edit(proj: dict, instruction: str, agent: str = "auto", base: int | None = None) -> dict:
    """base: the version to start from (the one on screen, e.g. an invalid version being fixed); default the current one or the draft."""
    if base:
        sp = json.loads((PR.version_dir(proj, base) / "spec.json").read_text(encoding="utf-8"))
    else:
        sp = current_spec(proj) if proj.get("current") else (proj.get("draft") or {}).get("spec")
    if not sp:
        raise ValueError("nothing to edit yet")
    system = "You are a CAD engineer who edits parametric CAD specifications.\n\n" + S.SCHEMA
    prompt = EDIT.format(spec=json.dumps(sp, indent=1)[:30000], instruction=instruction)
    r = await ask(agent, system, prompt, PR.ref_paths(proj))
    raw = S.extract_json(r["text"])
    out = generate(proj, raw, f"AI edit ({r['agent']}): {instruction}", "ai-edit")
    if not out["version"]["became_current"]:   # one repair round with the real errors from FreeCAD and the validator
        problems = (out["version"]["errors"] or []) + (out["version"]["issues"] or [])
        fix = (prompt + "\n\nYour previous result failed in FreeCAD:\n" + "\n".join("- " + p for p in problems[:12]) +
               "\nReturn a corrected complete specification that still does what the user asked (e.g. smaller fillet / chamfer sizes, "
               "chamfer and fillet on edges that do not meet, holes clear of edges).")
        r2 = await ask(agent, system, fix, PR.ref_paths(proj))
        try:
            raw2 = S.extract_json(r2["text"])
        except S.SpecError:   # an unreadable repair never loses the first attempt
            out["repair_error"] = "the AI's repair reply contained no readable specification"
            raw2 = None
        if raw2 is not None:
            raw = raw2
            out2 = generate(PR.load(proj["id"]), raw, f"AI repair ({r2['agent']}): {instruction}", "ai-repair")
            out2["first_attempt"] = out["version"]
            out = out2
    out["agent"] = r["agent"]
    out["questions"] = raw.get("questions") or []
    return out


# ------------------------------------------------------------------ export
def export(proj: dict, settings: dict) -> dict:
    n = int(settings.get("version") or proj.get("current") or 0)
    if not n:
        raise ValueError("generate a valid version before exporting")
    vd = PR.version_dir(proj, n)
    res = json.loads((vd / "result.json").read_text(encoding="utf-8"))
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = Path(settings.get("dest") or (PR._dir(proj["id"]) / "exports" / stamp))
    fmts = list(settings.get("formats") or ["step", "stl", "fbx"])
    mesh_fmts = [f for f in fmts if f in ("fbx", "glb", "gltf")]
    fc_fmts = [f for f in fmts if f not in mesh_fmts] + (["parts_for_blender"] if mesh_fmts else [])
    st = {**settings, "dest": str(dest), "formats": fc_fmts, "name": settings.get("name") or proj["name"]}
    r = K.run_freecad({"op": "export", "fcstd": str(vd / "model.FCStd"), "settings": st})
    files, errors = list(r.get("files") or []), list(r.get("errors") or [])
    if mesh_fmts and r.get("parts_for_blender"):
        spec = json.loads((vd / "spec.json").read_text(encoding="utf-8"))
        parts = []
        for p in r["parts_for_blender"]["parts"]:
            c = next((x for x in spec["components"] if x["name"] == p["name"]), {})
            mat = (c.get("material") or spec.get("material") or "").lower()
            parts.append({**p, "color": c.get("color"), "material": c.get("material"),
                          "metal": any(m in mat for m in ("steel", "alumin", "brass", "copper", "titanium", "iron", "metal"))})
        b = K.run_blender({"name": "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in st["name"])[:60], "dest": str(dest), "formats": mesh_fmts,
                           "scale_to_m": 0.001 * float(settings.get("scale") or 1.0), "parts": parts})   # parts are mm; FBX/GLB in metres
        files += b.get("files") or []
        errors += b.get("errors") or []
        try:
            import shutil
            shutil.rmtree(dest / "_parts")
        except OSError:
            pass
    for f in files:   # the file must exist and have been read back
        f["exists"] = Path(f["path"]).is_file()
        f["name"] = Path(f["path"]).name
    v = res.get("validation") or {}
    rec = {"stamp": stamp, "version": n, "dest": str(dest), "settings": {k: v_ for k, v_ in settings.items() if k != "dest"}, "files": files, "errors": errors,
           "solids_valid": v.get("closed_solids"), "validation_status": v.get("status"),
           "note": None if v.get("closed_solids") else "The model is NOT a set of valid closed solids: the files were written, but it is not manufacturing-ready."}
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "export.json").write_text(json.dumps(rec, indent=1, default=str), encoding="utf-8")
    proj["exports"].append({k: rec[k] for k in ("stamp", "version", "dest", "errors")} | {"files": [{"format": f["format"], "name": f["name"]} for f in files]})
    PR.save(proj)
    PR.remember(proj, "stage", f"exported v{n}: " + ", ".join(sorted({f['format'] for f in files})), {"dest": str(dest)})
    return rec
