"""ImageCorrectionService: redraw ONE view from the user's correction, keeping the other five untouched.

Pictures sent (real image inputs): <Picture 1> the view as it is now, <Picture 2> the original upload, then the closest approved
(or checked) views. The instruction carries the correction, earlier corrections of this view, pinned project rules and the parts
this view must show. The new picture becomes a new version (parent = the version it fixes); the old one stays in the history.
An approved version of this view stays approved until the user approves the new one.

Afterwards Demon is asked whether the correction changed the object's structure in a way other views would also need. If so, those
views are FLAGGED for review; they are never changed automatically.
"""
import random
from pathlib import Path

from .. import jobs, refstudio
from ..projectmemory import memory, modelconfig, refimages, versions
from . import generation as G, quality

IMPACT_NOTE = "the correction of the {view} view may also need: {views} ({why})"


def correction_prompt(pid: str, view: str, request: str, refs: list) -> str:
    st = G.state(pid)
    obj = st.get("object") or "object"
    earlier = [i["user_prompt"] for i in versions.versions(pid, view) if i["role"] == "correction" and i["user_prompt"]][-4:]
    lines = [G.picture_lines(refs),
             f"Fix <Picture 1>, the {view} view of this {obj} ({G.HOW[view]}). <Picture 2> is the primary design reference.",
             f"Correction: {request}"]
    if earlier:
        lines.append("Earlier corrections of this view that must stay applied: " + " | ".join(earlier))
    rules = [i["text"] for i in memory.instructions(pid)]
    if rules:
        lines.append("Project rules: " + " | ".join(rules[:8]))
    show = quality.must_show(st.get("components") or [], view)
    if show:
        lines.append(f"It must still show: {show}.")
    lines.append(f"Keep it the {view} view with the same framing. Change only what the correction asks; keep the design, proportions, "
                 "component positions, materials and colours consistent with the other pictures. Do not redesign the object.")
    return "\n".join(lines)


async def run(j: dict, pid: str):
    p = j["params"]
    view, request = p["view"], p["request"].strip()
    st = G.state(pid)
    s = versions.slot(pid, view)
    cur = refimages.get(s["current_id"]) if s["current_id"] else None
    if not cur:
        raise ValueError(f"the {view} view has no picture to correct")
    engine = st.get("engine") or modelconfig.default_engine()
    settings = modelconfig.validate(engine, {**(st.get("settings") or {}), **(p.get("settings") or {})})
    seed = int(settings.get("seed") or random.randint(1, 2**40))   # a fresh seed: the same seed would redraw the same mistake
    versions.set_slot(pid, view, status="generating", note="")
    memory.event(pid, "correction", f"{view} view ({p.get('mode') or 'fix'}): {request}", {"view": view, "from": cur["id"], "mode": p.get("mode") or "fix"})
    try:
        await jobs.ensure_comfy(j)
        await jobs.gpu_prepare("h3_image")
        n = int(settings.get("reference_pictures") or 5)
        if p.get("mode") == "redraw":   # draw the view again from the original + approved views: for parts that are drawn wrongly
            # (in testing, 'fix' kept the left view's blades as a block: with the view itself as <Picture 1> the model keeps its layout)
            refs = G.references(pid, view, n)
            earlier = [i["user_prompt"] for i in versions.versions(pid, view) if i["role"] == "correction" and i["user_prompt"]][-4:]
            prompt = G.view_prompt(pid, view, refs, f"Correction from the user, most important: {request}"
                                   + (" Earlier corrections of this view that must stay applied: " + " | ".join(earlier) if earlier else ""))
        else:
            refs = G.references(pid, view, n, first=cur)
            prompt = correction_prompt(pid, view, request, refs)
        data, info = await G.draw(j, pid, view, refs, prompt, settings, seed, 0.05, 0.6, f"Correcting the {view} view")
        img = versions.add(pid, view, data, role="correction", status="checking", prompt=prompt, user_prompt=request, model=info["engine"],
                           settings=info["settings"], seed=seed, parent_id=cur["id"], sources=[x["image_id"] for x in info["pictures"]],
                           job_id=j["id"], checks={"pictures": info["pictures"]})
        await jobs.emit(j, stage=1, progress=0.62, message="Checking the corrected view")
        await G.measure_views(pid, [view], f"asc_{view}_{img['version']}")
        await jobs.gpu_prepare("llm")
        versions.set_checks(img["id"], {"demon": await G.demon_check(pid, view, img)})
        status, why = G.verdict(img)
        # would this change have to appear in other views too? flag them, never change them
        others = [(G.good(pid, v), v) for v in G.NEIGHBOURS[view][:2]]
        others = [(o, v) for o, v in others if o]
        impact = {}
        try:
            q = quality.IMPACT_Q.format(view=view, obj=st.get("object") or "the object", request=request,
                                        others=" ".join(f"Picture {k} is the {v} view." for k, (_, v) in enumerate(others, 3)))
            impact = await refstudio._vision([img["path"], G.original(pid)["path"]] + [o["path"] for o, _ in others], q, 1024, 600)
        except Exception as e:
            impact = {"skipped": f"{type(e).__name__}: {e}"[:200]}
        affected = [v for v in impact.get("affects_views") or [] if v in G.ORDER and v != view] if impact.get("structural_change") else []
        versions.set_checks(img["id"], {"impact": {k: impact.get(k) for k in ("structural_change", "affects_views", "explanation", "skipped", "_model")}})
        note = "; ".join(why)
        for v in affected:
            sv = versions.slot(pid, v)
            flag = IMPACT_NOTE.format(view=view, views=v, why=impact.get("explanation") or "structural change")
            if sv["current_id"] and flag not in (sv["note"] or ""):
                versions.set_slot(pid, v, note=((sv["note"] + "; ") if sv["note"] else "") + f"review: {flag}")
        if s["approved_id"]:
            note = (note + "; " if note else "") + f"approved version {refimages.get(s['approved_id'])['version']} is kept until you approve this one"
        versions.set_slot(pid, view, status=status, note=note)
        memory.event(pid, "generation", f"{view} view corrected (version {img['version']})" + (f"; flagged for review: {', '.join(affected)}" if affected else ""),
                     {"view": view, "image": img["id"], "affects": affected})
        await jobs.finish(j, "done", result={"project": pid, "view": view, "version": img["version"], "status": status, "problems": why,
                                             "flagged_views": affected, "pictures_sent": info["pictures"],
                                             "media": [{"type": "image", "asset_id": img["asset_id"], "url": f"/api/assets/{img['asset_id']}/file",
                                                        "label": f"{view} view v{img['version']}"}]})
    except BaseException:
        s2 = versions.slot(pid, view)
        if s2["status"] in ("generating", "checking"):
            versions.set_slot(pid, view, status="approved" if s2["approved_id"] == s2["current_id"] else "generated",
                              note="the correction did not finish")
        raise


def replace(pid: str, view: str, asset_path: str, asset_id: str | None, note: str = "") -> dict:
    """The user's own picture for this view (Replace Image): a new version, not checked by a model until asked."""
    s = versions.slot(pid, view)
    img = versions.add(pid, view, Path(asset_path).read_bytes(), role="upload", status="generated", model="user upload",
                       user_prompt=note or "replaced by the user", parent_id=s["current_id"], asset_id=asset_id, register_asset=not asset_id,
                       checks={"problems": []})
    memory.event(pid, "replace", f"{view} view replaced by an uploaded picture (version {img['version']})", {"view": view, "image": img["id"]})
    return img
