"""ImageApprovalManager: per-view status (Generating / Generated / Needs correction / Approved) and the approved version.

The approved version of a view is stored separately from its current version. A later generation or correction adds a new current
version but never moves or clears the approval, so an approved picture cannot be lost by generating again: the new version waits
for its own approval, and the 3D model is always built from approved versions.
"""
from ..projectmemory import memory, refimages, versions

VIEWS = ("front", "back", "left", "right", "top", "bottom")
STATUS = {"empty": "Empty", "generating": "Generating", "checking": "Checking", "generated": "Generated",
          "needs_correction": "Needs correction", "approved": "Approved", "error": "Failed"}


def approve(pid: str, view: str, iid: str | None = None) -> dict:
    s = versions.slot(pid, view)
    iid = iid or s["current_id"]
    img = refimages.get(iid) if iid else None
    if not img or img["project_id"] != pid or img["slot"] != view:
        raise ValueError(f"the {view} view has no picture to approve")
    if s["status"] in ("generating", "checking") and iid == s["current_id"]:
        raise ValueError(f"the {view} view is still being generated or checked")
    versions.set_slot(pid, view, current_id=iid, approved_id=iid, status="approved", note="")
    memory.event(pid, "approve", f"{view} view approved (version {img['version']})", {"view": view, "image": iid, "sha256": img["sha256"]})
    return img


def unapprove(pid: str, view: str):
    s = versions.slot(pid, view)
    if not s["approved_id"]:
        return
    versions.set_slot(pid, view, approved_id=None, status="generated" if s["current_id"] else "empty")
    memory.event(pid, "unapprove", f"approval of the {view} view withdrawn", {"view": view})


def needs_correction(pid: str, view: str, note: str = ""):
    s = versions.slot(pid, view)
    if not s["current_id"]:
        raise ValueError(f"the {view} view has no picture yet")
    versions.set_slot(pid, view, status="needs_correction", note=note or s["note"])
    memory.event(pid, "decision", f"{view} view marked as needing correction" + (f": {note}" if note else ""), {"view": view})


def approve_all(pid: str) -> list[str]:
    busy = [v for v in VIEWS if versions.slot(pid, v)["status"] in ("generating", "checking")]
    if busy:
        raise ValueError("wait until these views are finished: " + ", ".join(busy))
    empty = [v for v in VIEWS if not versions.slot(pid, v)["current_id"]]
    if empty:
        raise ValueError("these views have no picture yet: " + ", ".join(empty))
    done = []
    for v in VIEWS:
        s = versions.slot(pid, v)
        if s["approved_id"] != s["current_id"]:
            approve(pid, v)
            done.append(v)
    memory.event(pid, "approve", "approve all: " + (", ".join(done) or "everything was already approved"))
    return done


def all_approved(pid: str) -> bool:
    return all(versions.slot(pid, v)["approved_id"] for v in VIEWS)


def approved_image(pid: str, view: str) -> dict | None:
    s = versions.slot(pid, view)
    return refimages.get(s["approved_id"]) if s["approved_id"] else None
