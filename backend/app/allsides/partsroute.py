"""Parts route for All Sides: build the 3D model from separate part meshes instead of Pixal3D multi-view.

Why: on the desk fan, Pixal3D multi-view made unusable geometry from four good approved views (outline match 24% and 46%), while
the Reference Studio's parts route had reached 73% on the same fan. So an All Sides project can hand its work to a Reference Studio
project: the original upload becomes the accepted reference picture and the APPROVED views become its approved views (the same
files, nothing is redrawn). The Reference Studio then finds the parts, draws one picture per part, builds one mesh per part and
places them with the approved front and right views. Nothing is copied back: the All Sides project keeps a link and shows the
parts project's state.
"""
import time

from .. import db, jobs, refstudio
from ..projectmemory import memory
from . import approval, generation as G

ANGLE = {"front": "front", "back": "front", "left": "side", "right": "side", "three-quarter": "three-quarter"}


def _version(img: dict, note: str) -> dict:
    return {"asset_id": img["asset_id"], "prompt": img["user_prompt"] or img["prompt"][:300] or note, "seed": img["seed"],
            "engine": img["model"] or "All Sides", "time": img["created"], "width": img["width"], "height": img["height"], "from_all_sides": note}


def link(pid: str, main_view: str | None = None) -> dict:
    """Create (once) the Reference Studio project for this All Sides project and return it. main_view: use that APPROVED view as the
    picture the parts are cut from instead of the original upload (a 447 px original gives eye crops of a few pixels; the approved
    front view is 1024 px and is one of the user's approved source pictures)."""
    p = memory.require(pid)
    st = p["state"]
    rid = st.get("parts_project")
    if rid:
        try:
            return refstudio.load(rid)
        except Exception:
            pass   # the parts project was deleted: make a new one
    for v in ("front", "right"):
        if not approval.approved_image(pid, v):
            raise ValueError(f"Approve the {v} view first: the parts are placed by where they are in the front and right views")
    o = G.original(pid)
    if main_view:
        mv = approval.approved_image(pid, main_view)
        if not mv:
            raise ValueError(f"the {main_view} view is not approved")
        o = mv
    if not o["asset_id"] or not db.get_asset(o["asset_id"]):
        raise ValueError("the original picture has no asset entry")
    d = refstudio.create({"name": f"{p['name']} (parts)", "prompt": st.get("prompt") or st.get("object") or "",
                          "angle": "front" if main_view == "front" else ANGLE.get(st.get("original_seen_as") or "", "three-quarter")})
    rid = d["id"]
    views = {v: approval.approved_image(pid, v) for v in approval.VIEWS}

    def fill(x):
        x["main"] = {"versions": [_version(o, f"approved {main_view} view" if main_view else "original upload")], "current": 0, "accepted": True,
                     "object": st.get("object") or p["name"],
                     "status": "done"}
        for v, img in views.items():
            if img:
                x["views"][v] = {"versions": [_version(img, f"approved {v} view v{img['version']}")], "current": 0, "approved": True, "status": "done"}
        x["allsides_project"] = pid
        refstudio.log(x, f"made from All Sides project {p['name']}: the original upload as the reference picture and "
                         f"{sum(1 for i in views.values() if i)} approved views (same files)")
    refstudio.update(rid, fill)
    memory.update_state(pid, parts_project=rid)
    memory.event(pid, "model", f"parts route: Reference Studio project {rid} made from the original and the approved views",
                 {"refstudio": rid, "views": {v: i["id"] for v, i in views.items() if i}})
    return refstudio.load(rid)


def summary(pid: str) -> dict | None:
    rid = (memory.require(pid)["state"] or {}).get("parts_project")
    if not rid:
        return None
    try:
        d = refstudio.load(rid)
    except Exception:
        return {"id": rid, "missing": True}
    items = d["parts"]["items"]
    meshes = refstudio.part_meshes(d)
    assembled = []
    for m in d.get("models", []):
        if m.get("source") != "assembly":
            continue
        j = jobs._jobs.get(m["job"]) or db.get_job(m["job"]) or {}
        mod = (j.get("result") or {}).get("model") if isinstance((j.get("result") or {}).get("model"), dict) else None
        name = (mod or {}).get("name")
        cmp = (d.get("comparisons") or {}).get(name or "", {})
        assembled.append({"job": m["job"], "status": j.get("status"), "name": name, "triangles": ((mod or {}).get("verify") or {}).get("triangles"),
                          "score": cmp.get("score"), "views": {v: r.get("iou") for v, r in (cmp.get("views") or {}).items()}})
    return {"id": rid, "name": d.get("name"), "parts": len(items), "approved_parts": sum(1 for i in items if i.get("approved")),
            "part_meshes": len(meshes), "parts_status": d["parts"].get("status"), "assembled": assembled, "updated": d.get("updated") or time.time()}
