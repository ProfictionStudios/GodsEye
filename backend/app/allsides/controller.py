"""AllSidesController: the ALL SIDES workflow of the 3D Generate menu.

upload original -> prompt -> generate all sides -> review six views -> correct single views -> approve all -> 3D model from the
approved views -> compare -> project saved (it is saved at every step: everything lives in the project database).
"""
from pathlib import Path

from .. import db, jobs
from ..projectmemory import memory, modelconfig, refimages, versions
from . import approval, correction, generation, partsroute, queue, reconstruction

VIEWS = approval.VIEWS
KIND = "allsides"
ORIGINAL_VIEWS = ("auto", "front", "back", "left", "right", "top", "bottom", "three-quarter", "other")


def _img(img: dict | None, brief: bool = False) -> dict | None:
    if not img:
        return None
    d = {"id": img["id"], "version": img["version"], "role": img["role"], "url": f"/api/assets/{img['asset_id']}/file" if img["asset_id"] else None,
         "file": Path(img["path"]).name, "width": img["width"], "height": img["height"], "sha256": img["sha256"], "model": img["model"],
         "request": img["user_prompt"], "seed": img["seed"], "created": img["created"], "parent_id": img["parent_id"]}
    if not brief:
        d.update(prompt=img["prompt"], sources=img["sources"], checks=img["checks"], settings=img["settings"])
    return d


def create(asset_id: str, prompt: str = "", name: str = "", original_view: str = "auto", use_original: bool = True,
           settings: dict | None = None) -> dict:
    a = db.get_asset(asset_id)
    if not a or not Path(a["path"]).is_file():
        raise ValueError("upload a reference picture first")
    if original_view not in ORIGINAL_VIEWS:
        raise ValueError("unknown view for the original")
    engine = modelconfig.default_engine()
    settings = modelconfig.validate(engine, settings or {})
    p = memory.create(name or (prompt[:40] if prompt else Path(a["path"]).stem), KIND,
                      state={"stage": "reference", "prompt": prompt.strip(), "original_view": original_view, "use_original": bool(use_original),
                             "engine": engine, "settings": settings})
    o = memory.add_original(p["id"], a["path"], None, prompt)   # a separate read-only copy, never the upload itself
    if prompt.strip():
        memory.event(p["id"], "user", prompt.strip())
    for v in VIEWS:
        versions.set_slot(p["id"], v, status="empty")
    return view(p["id"])


def projects() -> list[dict]:
    out = []
    for p in memory.projects(KIND):
        o = memory.originals(p["id"])
        sl = memory.slots(p["id"])
        out.append({"id": p["id"], "name": p["name"], "updated": p["updated"], "stage": p["state"].get("stage"),
                    "original": _img(o[0], True) if o else None,
                    "approved": sum(1 for v in VIEWS if (sl.get(v) or {}).get("approved_id")), "drawn": sum(1 for v in VIEWS if (sl.get(v) or {}).get("current_id"))})
    return out


def view(pid: str) -> dict:
    p = memory.require(pid)
    if p["kind"] != KIND:
        raise KeyError("not an All Sides project")
    st = p["state"]
    o = memory.originals(pid)
    sl = memory.slots(pid)
    views = {}
    for v in VIEWS:
        s = sl.get(v) or versions.slot(pid, v)
        vers = versions.versions(pid, v)
        views[v] = {"status": s["status"], "status_label": approval.STATUS.get(s["status"], s["status"]), "note": s["note"],
                    "current": _img(refimages.get(s["current_id"])) if s["current_id"] else None,
                    "approved_id": s["approved_id"], "versions": [_img(x, True) | {"problems": (x["checks"] or {}).get("problems")} for x in vers]}
    eng = st.get("engine") or modelconfig.default_engine()
    return {"project": {k: p[k] for k in ("id", "name", "created", "updated")}, "state": st, "original": _img(o[0]) if o else None,
            "views": views, "all_approved": all(views[v]["approved_id"] for v in VIEWS), "jobs": queue.project_jobs(pid),
            "paused": queue.paused(), "models": reconstruction.results(pid), "comparisons": st.get("comparisons") or {},
            "engine": {**modelconfig.SPECS[eng], "key": eng}, "engines": modelconfig.engines(), "instructions": memory.instructions(pid),
            "history": memory.events(pid, 150), "parts_route": partsroute.summary(pid),
            "limits": {"reconstruction": "Pixal3D multi-view takes four camera-posed views (front, left, back, right). The approved top and "
                                         "bottom views cannot be fed into it; they are used to check the finished model from above and below.",
                       "used_for_3d": list(reconstruction.USED), "checked_only": list(reconstruction.CHECKED_ONLY)}}


def _busy(pid: str, view_name: str | None = None) -> str | None:
    for j in queue.project_jobs(pid):
        if j["status"] in ("queued", "running") and j["op"] in ("generate", "correct", "inventory"):
            if j["op"] in ("generate", "inventory") or view_name is None or j["view"] == view_name:
                return f"{j['op']} job {j['status']}" + (f" ({j['view']})" if j.get("view") else "")
    return None


def set_fields(pid: str, **kw) -> dict:
    p = memory.require(pid)
    st = {}
    if kw.get("name"):
        memory.rename(pid, kw["name"])
    if kw.get("prompt") is not None:
        st["prompt"] = kw["prompt"].strip()
        memory.event(pid, "user", f"description changed: {st['prompt']}")
    if kw.get("original_view"):
        if kw["original_view"] not in ORIGINAL_VIEWS:
            raise ValueError("unknown view for the original")
        st["original_view"] = kw["original_view"]
    if kw.get("use_original") is not None:
        st["use_original"] = bool(kw["use_original"])
    if kw.get("settings") is not None:
        eng = p["state"].get("engine") or modelconfig.default_engine()
        st["settings"] = modelconfig.validate(eng, {**(p["state"].get("settings") or {}), **kw["settings"]})
        memory.event(pid, "decision", "generation settings: " + ", ".join(f"{k}={v}" for k, v in st["settings"].items()))
    if kw.get("components") is not None:
        comps = [c for c in kw["components"] if isinstance(c, dict) and str(c.get("name", "")).strip()]
        for c in comps:
            c["views"] = {v: str((c.get("views") or {}).get(v, "")) for v in VIEWS}
        st["components"] = comps
        memory.event(pid, "decision", "parts list edited: " + ", ".join(c["name"] for c in comps))
    if st:
        memory.update_state(pid, **st)
    return view(pid)


async def generate(pid: str, settings: dict | None = None, only_missing: bool = False, views: list | None = None) -> dict:
    memory.require(pid)
    b = _busy(pid)
    if b:
        raise ValueError(f"this project is busy: {b}")
    if settings:
        set_fields(pid, settings=settings)
    return await queue.submit(pid, "generate", "All Sides: six views", only_missing=bool(only_missing), views=views or None)


async def correct(pid: str, view_name: str, request: str, settings: dict | None = None, mode: str = "fix") -> dict:
    if view_name not in VIEWS:
        raise ValueError("unknown view")
    if len((request or "").strip()) < 3:
        raise ValueError("describe what to fix")
    if not versions.slot(pid, view_name)["current_id"]:
        raise ValueError(f"the {view_name} view has no picture yet")
    b = _busy(pid, view_name)
    if b:
        raise ValueError(f"busy: {b}")
    st = memory.require(pid)["state"]
    if settings:
        modelconfig.validate(st.get("engine") or modelconfig.default_engine(), settings)
    if mode not in ("fix", "redraw"):
        raise ValueError("mode is fix or redraw")
    return await queue.submit(pid, "correct", f"All Sides: {mode} the {view_name} view", view=view_name, request=request.strip(),
                              settings=settings or {}, mode=mode)


async def refresh_parts(pid: str) -> dict:
    b = _busy(pid)
    if b:
        raise ValueError(f"this project is busy: {b}")
    return await queue.submit(pid, "inventory", "All Sides: parts list")


def replace(pid: str, view_name: str, asset_id: str, note: str = "") -> dict:
    a = db.get_asset(asset_id)
    if view_name not in VIEWS or not a:
        raise ValueError("unknown view or picture")
    if _busy(pid, view_name):
        raise ValueError("that view is being generated")
    correction.replace(pid, view_name, a["path"], None, note)
    return view(pid)


def restore(pid: str, view_name: str, iid: str) -> dict:
    if _busy(pid, view_name):
        raise ValueError("that view is being generated")
    img = versions.restore(pid, view_name, iid)
    memory.event(pid, "restore", f"{view_name} view: version {img['version']} restored", {"view": view_name, "image": iid})
    return view(pid)


async def run(j: dict):
    p = j["params"]
    pid = p["project"]
    op = p["op"]
    if op == "generate":
        await generation.run(j, pid)
    elif op == "correct":
        await correction.run(j, pid)
    elif op == "compare":
        await reconstruction.run_compare(j, pid)
    elif op == "inventory":
        await generation.inventory(j, pid, force=True)
        await jobs.finish(j, "done", result={"project": pid, "components": len(memory.require(pid)["state"].get("components") or [])})
    else:
        raise ValueError(f"unknown All Sides step {op}")


async def compare(pid: str, model: str) -> dict:
    return await queue.submit(pid, "compare", f"All Sides: compare {model}", model=model)


jobs.EXTRA_RUNNERS["allsides"] = run


def _after_model(j: dict):
    """A model built from an All Sides project is compared with its six views as soon as it is finished."""
    pid = (j.get("params") or {}).get("allsides_project")
    model = (j.get("result") or {}).get("model")
    if j.get("kind") != "model3d" or not pid or not isinstance(model, dict) or not memory.get(pid):
        return None
    memory.update_state(pid, stage="inspect")
    memory.event(pid, "model", f"3D model {model.get('name')} built ({(model.get('verify') or {}).get('triangles', '?')} triangles); comparing it with the six views")
    return _compare_then_components(pid, model["name"])


async def _compare_then_components(pid: str, name: str):
    """Compare the whole model with the six views, then cut it into the project's components (whole object first, then components: the
    parts keep the scale, orientation and attachment they have in the object). Only for models built from the approved views."""
    j = await compare(pid, name)
    names = [c.get("name") for c in memory.require(pid)["state"].get("components") or [] if c.get("name")]
    if len(names) >= 2:
        from .. import components
        from ..config import MODELS3D
        if "front" in components.view_pictures(MODELS3D / name):
            st = memory.require(pid)["state"]
            try:
                cj = await components.start(name, names, st.get("prompt") or st.get("object") or name)
                memory.event(pid, "model", f"{name}: cutting it into its {len(names)} components (" + ", ".join(names) + ")", {"job": cj["id"]})
            except ValueError as e:
                memory.event(pid, "model", f"{name}: not split into components: {e}")
    return j


jobs.ON_DONE.append(_after_model)
