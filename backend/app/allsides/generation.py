"""MultiViewGenerationService: six views of the object in the original upload, each drawn from real pictures.

Every view gets the original upload as <Picture 1> and, as <Picture 2..5>, views of the same object that are already approved or
passed their checks (never a view that failed: its mistake would spread). The prompt names the parts this view must show,
from the parts list Demon made of the original. After drawing, every view is checked (quality.py). A view with missing parts is
redrawn once with the missing parts named; if it still fails it is marked 'Needs correction' with the reason.

Drawing (MiniMax H3, ~21 GB) and checking (Demon, ~18 GB) cannot share the 24 GB GPU, so the work is batched to keep model swaps
few: parts list -> front -> check front -> other views -> check -> redraw failures -> check again.
"""
import random
import time
from pathlib import Path

import httpx

from .. import comfy, config as C, jobs, refstudio
from ..projectmemory import memory, modelconfig, refimages, versions
from . import quality

ORDER = ("front", "back", "left", "right", "top", "bottom")
NEIGHBOURS = {"front": ("left", "right", "top", "back"), "back": ("left", "right", "top", "front"), "left": ("front", "back", "top", "right"),
              "right": ("front", "back", "top", "left"), "top": ("front", "left", "right", "back"), "bottom": ("front", "left", "right", "back")}
HOW = refstudio.HOW
CAMERA_OK = refstudio.CAMERA_OK
POINTS = {"camera": "front", "toward the camera": "front", "away": "back", "away from the camera": "back", "image-left": "left", "image-right": "right"}


def state(pid: str) -> dict:
    return memory.require(pid)["state"]


def original(pid: str) -> dict:
    o = memory.originals(pid)
    if not o:
        raise ValueError("this project has no original picture")
    return o[0]


def good(pid: str, view: str) -> dict | None:
    """The view's approved version, else its current version if that passed its checks."""
    s = versions.slot(pid, view)
    if s["approved_id"]:
        return refimages.get(s["approved_id"])
    if s["current_id"] and s["status"] == "generated":
        img = refimages.get(s["current_id"])
        c = (img or {}).get("checks") or {}
        if img and not c.get("problems") and (c.get("demon") or c.get("original")):   # checked, not merely left over from a stopped run
            return img
    return None


def references(pid: str, view: str, n: int, first: dict | None = None) -> list[tuple[dict, str]]:
    """[(image, label)]: <Picture 1> = `first` or the original, then the original, then good neighbouring views; each file once."""
    out, seen = [], set()

    def add(img, label):
        if img and img["sha256"] not in seen and len(out) < n:
            seen.add(img["sha256"])
            out.append((img, label))
    o = original(pid)
    add(first, "the picture to fix")
    add(o, "the original reference picture the user uploaded")
    for nv in NEIGHBOURS[view]:
        add(good(pid, nv), f"the {'approved ' if versions.slot(pid, nv)['approved_id'] else ''}{nv} view of the same object")
    return out


def picture_lines(refs: list[tuple[dict, str]]) -> str:
    return " ".join(f"<Picture {k}> is {label}." for k, (_, label) in enumerate(refs, 1))


async def connected_pictures(prompt_id: str) -> list[str]:
    """The picture files Davency really fed into the H3 conditioning node for this run (read back from its history)."""
    async with httpx.AsyncClient(timeout=10) as c:
        h = (await c.get(f"{C.COMFY_URL}/history/{prompt_id}")).json().get(prompt_id) or {}
    api = (h.get("prompt") or [None, None, {}])[2]
    cond = next((v for v in api.values() if v.get("class_type") == "MiniMaxH3ImageConditioning"), None)
    if not cond:
        return []

    def source(link):
        node = api.get(str(link[0])) if isinstance(link, list) else None
        while node and node.get("class_type") != "LoadImage":
            inp = node.get("inputs", {}).get("input") or node.get("inputs", {}).get("image")
            node = api.get(str(inp[0])) if isinstance(inp, list) else None
        return node["inputs"]["image"] if node else None
    keys = sorted(k for k in cond["inputs"] if k.startswith("images."))
    return [s for s in (source(cond["inputs"][k]) for k in keys) if s]


async def draw(j: dict, pid: str, view: str, refs: list[tuple[dict, str]], prompt: str, settings: dict, seed: int,
               lo: float, hi: float, label: str) -> tuple[bytes, dict]:
    engine = state(pid).get("engine") or modelconfig.default_engine()
    n = 5 if engine == "edit_h3" else 1
    refs = refs[:min(n, int(settings.get("reference_pictures") or n))]
    names = [comfy.stage_input(img["path"]) for img, _ in refs]
    params = {**modelconfig.workflow_params(engine, settings), "prompt": prompt, "aspect": "1:1", "count": 1}
    if engine == "edit_h3" and len(names) > 1:
        params["extra_images"] = names[1:]

    async def prog(frac, msg):
        await jobs.emit(j, progress=None if frac is None else lo + (hi - lo) * frac, message=f"{label}: {msg}")
    tag = f"as_{view}_{int(time.time())}"
    try:
        res = await comfy.run_workflow(engine, params, seed, names[0], tag, prog, cancelled=lambda: j["cancel"])
    except comfy.ComfyError as e:
        if not e.oom:
            raise
        await jobs.emit(j, message="GPU out of memory - freeing VRAM and retrying once")
        from .. import services
        await services.comfy_free()
        res = await comfy.run_workflow(engine, params, seed, names[0], tag + "r", prog, cancelled=lambda: j["cancel"])
    f = next((x for x in res["files"] if x["path"].lower().endswith((".png", ".jpg", ".jpeg", ".webp"))), None)
    if not f:
        raise RuntimeError("Davency finished but returned no picture")
    wired = await connected_pictures(res["prompt_id"]) if engine == "edit_h3" else names[:1]
    info = {"engine": comfy.ENGINE_NAMES.get(engine, engine), "seconds": res["seconds"], "prompt_id": res["prompt_id"],
            "pictures": [{"n": k, "image_id": img["id"], "label": lab, "file": Path(img["path"]).name, "sha256": img["sha256"],
                          "connected": names[k - 1] in wired} for k, (img, lab) in enumerate(refs, 1)],
            "settings": modelconfig.validate(engine, settings)}
    return Path(f["path"]).read_bytes(), info


# ------------------------------------------------------------------ parts list of the original (Demon)
async def inventory(j: dict, pid: str, force: bool = False) -> list[dict]:
    st = state(pid)
    if st.get("components") and not force:
        return st["components"]
    await jobs.emit(j, message="Demon is listing the parts of the original picture")
    await jobs.gpu_prepare("llm")
    o = original(pid)
    obj = st.get("object") or st.get("prompt") or "the object"
    q = quality.PARTS_Q.format(obj=obj) + (" Also add \"camera\": one of \"front\", \"back\", \"side\", \"top\", \"bottom\", \"three-quarter\" "
                                          "(from where the picture shows the object) and \"front_points_to\": one of \"camera\", \"away\", "
                                          "\"image-left\", \"image-right\", \"up\", \"down\" (where the object's front faces in the picture).")
    # thinking on: without it Demon said fan blades were "hidden" from behind, although they show through the rear grille
    r = await refstudio._vision([o["path"]], q, 1024, 9000, think=True)
    comps = [c for c in (r.get("components") or []) if isinstance(c, dict) and c.get("name")][:12]
    cam, pts = str(r.get("camera") or "").lower(), str(r.get("front_points_to") or "").lower()
    seen_as = cam if cam in ("top", "bottom", "three-quarter") else POINTS.get(pts) if cam in ("front", "back", "side") else None
    memory.update_state(pid, components=comps, object=st.get("object") or r.get("object") or obj, original_seen_as=seen_as,
                        inventory_model=r.get("_model"))
    memory.event(pid, "stage", f"parts list of the original by {r.get('_model')}: " + ", ".join(c["name"] for c in comps)
                 + (f"; the original shows the {seen_as} view" if seen_as else ""))
    return comps


def view_prompt(pid: str, view: str, refs: list, extra: str = "") -> str:
    st = state(pid)
    obj = st.get("object") or "object"
    comps = st.get("components") or []
    parts = [picture_lines(refs), f"Draw the {view} view of exactly this {obj}.",
             refstudio.VIEW_PROMPTS[view].replace("{obj}", obj)]
    show = quality.must_show(comps, view)
    if show:
        parts.append(f"From this side these parts must be visible, exactly as in <Picture 1>: {show}.")
    parts.append("Keep the same design, proportions, component positions, materials and colours as the other pictures. Do not add or "
                 "remove parts, do not simplify details.")
    if st.get("prompt"):
        parts.append(f"The user describes the object as: {st['prompt']}")
    rules = [i["text"] for i in memory.instructions(pid)]
    if rules:
        parts.append("Project rules: " + " | ".join(rules[:8]))
    if extra:
        parts.append(extra)
    return "\n".join(parts)


# ------------------------------------------------------------------ checks
async def measure_views(pid: str, views: list[str], tag: str) -> dict:
    """BiRefNet masks for the given views' current pictures + the original -> measured checks stored on each version."""
    o = original(pid)
    cur = {v: refimages.get(versions.slot(pid, v)["current_id"]) for v in views}
    cur = {v: img for v, img in cur.items() if img}
    others = {v: refimages.get(versions.slot(pid, v)["current_id"]) for v in ORDER if v not in cur and versions.slot(pid, v)["current_id"]}
    allv = {**cur, **others}
    paths = [o["path"]] + [img["path"] for img in allv.values()]
    ms = await quality.masks(paths, tag)
    om = quality.measure(o["path"], ms[0])
    meas = {v: quality.measure(img["path"], m) for (v, img), m in zip(allv.items(), ms[1:])}
    props = quality.proportion_checks(meas)
    for v, img in cur.items():
        pc = quality.picture_checks(v, meas[v], om)
        versions.set_checks(img["id"], {"measured": {k: x for k, x in meas[v].items() if k != "hist"} | pc["info"],
                                        "measured_problems": pc["problems"], "proportions": props.get(v, [])})
    return {"meas": meas, "props": props}


async def demon_check(pid: str, view: str, img: dict) -> dict:
    st = state(pid)
    comps = st.get("components") or []
    exp = quality.expected(comps, view)
    q = quality.CHECK_Q.format(obj=st.get("object") or "the object", view=view, how=HOW[view],
                               expect="; ".join(f"{c['name']} ({c['views'][view]})" for c in exp) or "(none listed)")
    try:
        r = await refstudio._vision([original(pid)["path"], img["path"]], q, 1024, 1200)
    except Exception as e:
        return {"skipped": f"{type(e).__name__}: {e}"[:200]}
    cam = str(r.get("camera") or "").lower().strip()
    return {"model": r.get("_model"), "same_object": r.get("same_object"), "camera": cam or None,
            "right_view": (cam in CAMERA_OK[view]) if cam and view in ("front", "back", "left", "right") else None,
            "components": r.get("components") or [], "missing": quality.missing_from(r, comps, view),
            "extra_parts": (r.get("extra_parts") or [])[:6], "differences": (r.get("differences") or [])[:6]}


def verdict(img: dict) -> tuple[str, list[str]]:
    """'generated' or 'needs_correction' and the reasons, from the stored checks."""
    c = refimages.get(img["id"])["checks"] or {}
    d = c.get("demon") or {}
    why = []
    if d.get("missing"):
        why.append("missing: " + ", ".join(d["missing"]))
    if d.get("same_object") is False:
        why.append("Demon: not the same object as the original")
    if d.get("right_view") is False:
        why.append(f"Demon sees a {d.get('camera')} view")
    if d.get("extra_parts"):
        why.append("extra parts: " + ", ".join(map(str, d["extra_parts"])))
    why += [p for p in c.get("measured_problems") or [] if p.startswith("object cut off") or p.startswith("no object")]
    warn = [p for p in (c.get("measured_problems") or []) + (c.get("proportions") or []) if p not in why]
    versions.set_checks(img["id"], {"problems": why, "warnings": warn})
    return ("needs_correction" if why else "generated"), why


# ------------------------------------------------------------------ the generation job
async def run(j: dict, pid: str):
    p = j["params"]
    st = state(pid)
    engine = st.get("engine") or modelconfig.default_engine()
    miss = comfy.missing(engine)
    if miss:
        raise RuntimeError("Missing Davency model files: " + ", ".join(m["file"] for m in miss))
    settings = modelconfig.validate(engine, {**(st.get("settings") or {}), **(p.get("settings") or {})})
    seed = int(settings.get("seed") or st.get("seed") or random.randint(1, 2**40))
    memory.update_state(pid, stage="views", seed=st.get("seed") or seed, settings=settings)
    todo = [v for v in ORDER if not versions.slot(pid, v)["approved_id"]
            and not (p.get("only_missing") and versions.slot(pid, v)["current_id"])]
    if p.get("views"):
        todo = [v for v in todo if v in p["views"]]
    if not todo:
        await jobs.finish(j, "done", result={"project": pid, "note": "every view is approved or already drawn"})
        return
    for v in todo:
        versions.set_slot(pid, v, status="generating", note="")
    try:
        await jobs.emit(j, stage=0, progress=0.02)
        await jobs.ensure_comfy(j)
        await inventory(j, pid)
        st = state(pid)
        # the original itself is the best possible picture of the side it shows
        ov = st.get("original_view") or "auto"
        seen = st.get("original_seen_as") if ov == "auto" else ov
        used_original = None
        if st.get("use_original", True) and seen in todo:
            o = original(pid)
            img = versions.add(pid, seen, Path(o["path"]).read_bytes(), role="view", status="generated", model="original upload",
                               user_prompt="the original upload, used as this view", sources=[o["id"]], parent_id=o["id"],
                               checks={"original": True, "problems": []})
            todo.remove(seen)
            used_original = seen
            memory.event(pid, "generation", f"the original upload is used as the {seen} view", {"view": seen, "image": img["id"]})
        drawn: dict[str, dict] = {}
        n_ref = int(settings.get("reference_pictures") or 5)

        async def one(v, k, total, lo, hi, extra=""):
            refs = references(pid, v, n_ref)
            data, info = await draw(j, pid, v, refs, view_prompt(pid, v, refs, extra), settings, seed + ORDER.index(v),
                                    lo, hi, f"Drawing the {v} view ({k}/{total})")
            img = versions.add(pid, v, data, role="view", status="checking", prompt=view_prompt(pid, v, refs, extra), model=info["engine"],
                               settings=info["settings"], seed=seed + ORDER.index(v), sources=[x["image_id"] for x in info["pictures"]],
                               job_id=j["id"], checks={"pictures": info["pictures"]})
            memory.event(pid, "generation", f"{v} view drawn from {len(info['pictures'])} pictures "
                         f"({sum(x['connected'] for x in info['pictures'])} confirmed connected in Davency)", {"view": v, "image": img["id"]})
            drawn[v] = img
            return img

        async def check(views, tag):
            await measure_views(pid, views, tag)   # BiRefNet runs in Davency right after drawing, before Demon takes the GPU
            await jobs.gpu_prepare("llm")
            out = {}
            for v in views:
                jobs.check(j)
                img = refimages.get(versions.slot(pid, v)["current_id"])
                versions.set_checks(img["id"], {"demon": await demon_check(pid, v, img)})
                status, why = verdict(img)
                versions.set_slot(pid, v, status=status, note="; ".join(why))
                out[v] = why
            return out
        order = [v for v in ORDER if v in todo]
        total, k = len(order), 0
        # 1) front first: every later view uses it as a reference, so it is checked (and redrawn) before them
        if "front" in order:
            await jobs.gpu_prepare("h3_image")
            k += 1
            await one("front", k, total, 0.05, 0.15)
            await jobs.emit(j, stage=1, progress=0.16, message="Checking the front view")
            bad = await check(["front"], f"asf_{int(time.time())}")
            if bad["front"]:
                await jobs.gpu_prepare("h3_image")
                await one("front", k, total, 0.17, 0.24, "The previous attempt had these problems, fix them: " + "; ".join(bad["front"]))
                await check(["front"], f"asf2_{int(time.time())}")
        rest = [v for v in order if v != "front"]
        if rest:
            await jobs.gpu_prepare("h3_image")
            span = 0.4 / len(rest)
            for i, v in enumerate(rest):
                jobs.check(j)
                k += 1
                await one(v, k, total, 0.25 + i * span, 0.25 + (i + 1) * span)
            await jobs.emit(j, stage=1, progress=0.66, message="Checking every view: missing parts, framing, proportions")
            bad = await check(rest, f"asr_{int(time.time())}")
            redo = [v for v in rest if bad[v]]
            if redo:   # 2) one automatic redraw per failed view, with its problems named
                await jobs.gpu_prepare("h3_image")
                first_try = {v: versions.slot(pid, v)["current_id"] for v in redo}
                span = 0.15 / len(redo)
                for i, v in enumerate(redo):
                    jobs.check(j)
                    await one(v, i + 1, len(redo), 0.7 + i * span, 0.7 + (i + 1) * span,
                              "The previous attempt had these problems, fix them: " + "; ".join(bad[v]))
                await jobs.emit(j, stage=1, progress=0.86, message="Checking the redrawn views")
                bad2 = await check(redo, f"asr2_{int(time.time())}")
                for v in redo:   # keep whichever attempt has fewer problems as the current version (both stay in the history)
                    if len(bad2[v]) > len(bad[v]):
                        versions.restore(pid, v, first_try[v])
                        versions.set_slot(pid, v, status="needs_correction", note="; ".join(bad[v]) + " (the redraw was worse, the first attempt is shown)")
        summary = {v: versions.slot(pid, v)["status"] for v in ORDER}
        memory.update_state(pid, stage="review")
        memory.event(pid, "stage", "views ready for review: " + ", ".join(f"{v} {s}" for v, s in summary.items()))
        await jobs.finish(j, "done", result={"project": pid, "views": summary, "used_original": used_original,
                                             "media": [{"type": "image", "asset_id": img["asset_id"], "url": f"/api/assets/{img['asset_id']}/file",
                                                        "label": f"{v} view"} for v, img in drawn.items()]})
    except BaseException:
        for v in ORDER:
            if versions.slot(pid, v)["status"] in ("generating", "checking"):
                s = versions.slot(pid, v)
                versions.set_slot(pid, v, status="approved" if s["approved_id"] and s["approved_id"] == s["current_id"] else
                                  ("generated" if s["current_id"] else "empty"), note="stopped before this view was finished")
        raise
