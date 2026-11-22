"""MultiViewReconstructionService: the approved views -> one 3D model, then the model compared with all six views.

Backend limit, measured in the workflow (3d_pixal3d_multi_views.json): Pixal3DMultiViewConditioning has exactly four camera-posed
inputs (front, left, back, right) feeding TRELLIS.2. So the four approved side views are the reconstruction input; the approved top
and bottom views and the original cannot be conditioned on. The original goes in as the job's reference picture (Demon's analysis,
naming, material reference) and, when it is a straight side view, as that view itself. Top and bottom are used to CHECK the result:
the model's outline from above and below is compared with them.

After the build, the job's own record is read back to confirm that all four approved pictures reached Pixal3D and none was drawn
by the job (views_info.given / generated).
"""
import time
from pathlib import Path

from PIL import Image

from .. import blender, comfy, config as C, db, jobs, refstudio, views3d
from ..projectmemory import memory, refimages
from . import approval, generation as G

USED = tuple(views3d.ORDER)                 # front, left, back, right -> Pixal3D
CHECKED_ONLY = ("top", "bottom")


async def start(pid: str, opts: dict) -> dict:
    if not approval.all_approved(pid):
        missing = [v for v in approval.VIEWS if not approval.approved_image(pid, v)]
        raise ValueError("Approve all six views first (not approved: " + ", ".join(missing) + ")")
    if comfy.missing("3d_mv"):
        raise ValueError("The Pixal3D multi-view model files are not installed")
    p = memory.require(pid)
    o = G.original(pid)
    imgs = {v: approval.approved_image(pid, v) for v in approval.VIEWS}
    for img in list(imgs.values()) + [o]:
        if not refimages.intact(img):
            raise ValueError(f"{Path(img['path']).name} is missing or changed on disk since it was stored")
    name = jobs.slug(opts.get("name") or p["name"] or "all_sides_model")
    st = p["state"]
    route = "single" if opts.get("route") == "single" else "multi"
    if route == "single":
        # TRELLIS.2 from the original upload; all six approved views then carve (if consistent) and judge the result. On the Funko figure
        # (19 Nov 2026) this matched the six views at 87% where Pixal3D multi-view reached 41%.
        params = {"asset_id": o["asset_id"], "views": "single", "name": name + "_single", "prompt": st.get("prompt") or st.get("object") or name,
                  "allsides_project": pid, "budget": opts.get("budget") or "medium", "carve_views": {v: imgs[v]["asset_id"] for v in approval.VIEWS}}
        j = jobs.new_job("model3d", params)
        models = st.get("models") or []
        models.append({"job": j["id"], "name": params["name"], "time": time.time(), "route": "single", "sent": {},
                       "original": o["id"], "checked_only": {v: imgs[v]["id"] for v in approval.VIEWS}})
        memory.update_state(pid, stage="model", models=models)
        memory.event(pid, "model", "3D model queued from the original picture (TRELLIS.2); the six approved views carve and judge it", {"job": j["id"]})
        await jobs.enqueue(j)
        return j
    params = {"asset_id": o["asset_id"], "views": "multi", "view_assets": {v: imgs[v]["asset_id"] for v in USED}, "name": name,
              "prompt": st.get("prompt") or st.get("object") or name, "allsides_project": pid,
              "quality": opts.get("quality") or "high", **{k: opts[k] for k in ("budget", "tex", "parts") if opts.get(k)},
              "carve_views": {v: imgs[v]["asset_id"] for v in approval.VIEWS}}   # all six approved views shape the mesh afterwards
    j = jobs.new_job("model3d", params)
    sent = {v: {"image": imgs[v]["id"], "version": imgs[v]["version"], "sha256": imgs[v]["sha256"], "file": Path(imgs[v]["path"]).name} for v in USED}
    models = st.get("models") or []
    models.append({"job": j["id"], "name": name, "time": time.time(), "sent": sent,
                   "checked_only": {v: imgs[v]["id"] for v in CHECKED_ONLY}, "original": o["id"]})
    memory.update_state(pid, stage="model", models=models)
    memory.event(pid, "model", f"3D model queued from the approved front, left, back and right views (Pixal3D multi-view); "
                 f"top and bottom are used to check it", {"job": j["id"], "sent": sent})
    await jobs.enqueue(j)
    return j


def results(pid: str) -> list[dict]:
    """Every model build with its job state and the check that the approved pictures were the ones used."""
    out = []
    for m in memory.require(pid)["state"].get("models") or []:
        j = jobs._jobs.get(m["job"]) or db.get_job(m["job"]) or {}
        r = dict(m, status=j.get("status", "unknown"), progress=j.get("progress"), message=j.get("message"), error=j.get("error"),
                 phase=j.get("phase"))
        model = (j.get("result") or {}).get("model") if isinstance((j.get("result") or {}).get("model"), dict) else None
        if model and r["status"] == "done" and not (C.MODELS3D / (model.get("name") or "") / "model.glb").is_file():
            # the model was deleted from the 3D library after it was built: never shown as a finished model
            r["status"], r["deleted"] = "deleted", True
            r["error"] = (f"The files of {model.get('name')} were deleted from the 3D library. "
                          + ("Its generated mesh still exists, but a multi-view build also needs its framed view pictures, which were "
                             "deleted with it: build it again from the approved views." if m.get("route") != "single" else
                             "Recover rebuilds it from the mesh Davency generated." if jobs.find_raw(j) else "Build it again."))
        if model:
            r["model_name"] = model.get("name")
            r["triangles"] = (model.get("verify") or {}).get("triangles")
            r["views_check"] = verify_used(m, j, model) if m.get("route") != "single" else None
            r["route"] = m.get("route") or "multi"
            r["carve"] = model.get("carve")
        out.append(r)
    return out


def verify_used(m: dict, j: dict, model: dict) -> dict:
    """Did all four approved pictures reach the reconstruction? Read from the job's own record of what it used."""
    p = j.get("params") or {}
    given = sorted(p.get("view_assets") or {})
    vi = None
    d = C.MODELS3D / (model.get("name") or "")
    rep = d / "report.json"
    if rep.is_file():
        import json
        vi = (json.loads(rep.read_text(encoding="utf-8")) or {}).get("views")
    vi = vi or (j.get("result") or {}).get("views_info") or {}
    ok_assets = all(db.get_asset(p["view_assets"][v]) and refimages.get(m["sent"][v]["image"]) and
                    refimages.get(m["sent"][v]["image"])["asset_id"] == p["view_assets"][v] for v in USED) if p.get("view_assets") else False
    panels = sorted(x.stem for x in (d / "views").glob("*.png")) if (d / "views").is_dir() else []
    # byte-level proof (builds since 19 Nov 2026): the hash of each view file the job put into the Pixal3D picture sheet must equal the
    # hash recorded when that approved version was sent
    got = vi.get("given_sha256") or {}
    sha_match = {v: (got.get(v) == (m.get("sent") or {}).get(v, {}).get("sha256")) for v in USED} if got else None
    return {"approved_sent": given, "asset_ids_match_approved_versions": ok_assets, "views_given_to_job": vi.get("given"),
            "views_drawn_by_job": vi.get("generated"), "panels_in_model_folder": panels,
            "sha256_sent": {v: (m.get("sent") or {}).get(v, {}).get("sha256") for v in USED}, "sha256_received": got or None,
            "sha256_match": sha_match,
            "all_four_used": bool(ok_assets and sorted(vi.get("given") or []) == sorted(USED) and not vi.get("generated")
                                  and (sha_match is None or all(sha_match.values())))}


# ------------------------------------------------------------------ comparison with all six approved views
async def run_compare(j: dict, pid: str):
    model = j["params"]["model"]
    glb = C.MODELS3D / model / "model.glb"
    if not glb.is_file():
        raise ValueError(f"{model} has no model.glb")
    out = memory.P.project_dir(pid) / "compare" / jobs.slug(model)
    out.mkdir(parents=True, exist_ok=True)
    imgs = {v: approval.approved_image(pid, v) or refimages.get(memory.slots(pid).get(v, {}).get("current_id") or "") for v in approval.VIEWS}
    imgs = {v: i for v, i in imgs.items() if i}
    await jobs.emit(j, stage=0, progress=0.05, message=f"Cutting out the {len(imgs)} view pictures (BiRefNet)")
    await jobs.ensure_comfy(j)
    masks = dict(zip(imgs, await comfy.foreground_masks([comfy.stage_input(i["path"]) for i in imgs.values()], f"ascmp_{int(time.time())}")))
    orbit = [v for v in USED if v in masks]
    yaw, turns = 0.0, {}
    if orbit:   # which way does the model face? try 24 turns against the four side views
        await jobs.emit(j, stage=0, progress=0.3, message="3D Engine: finding which way the model faces (24 turns)")
        scan = (await blender.silhouettes(str(glb), str(out / "scan"), 256, scan=24))["scan"]
        refs = {v: Image.open(masks[v]) for v in orbit}
        shift = {"front": 0, "left": -90, "back": 180, "right": 90}
        for a in sorted(float(x) for x in scan):
            ious = []
            for v in orbit:
                b = (a + shift[v]) % 360
                key = min(scan, key=lambda s: min(abs(float(s) - b), 360 - abs(float(s) - b)))
                with Image.open(scan[key]) as sm:
                    try:
                        ious.append(refstudio.overlap(sm, refs[v], 240)[0])
                    except ValueError:
                        ious.append(0.0)
            turns[a] = sum(ious) / len(ious)
        for r in refs.values():
            r.close()
        yaw = max(turns, key=turns.get)
    await jobs.emit(j, stage=1, progress=0.6, message=f"3D Engine: the model's outline from six sides (turned {yaw:.0f} degrees)")
    shot = await blender.silhouettes(str(glb), str(out), 512, yaw=yaw)
    sil, frames = shot["silhouettes"], shot.get("frames") or {}
    res = {}
    for v, mp in masks.items():
        try:
            with Image.open(sil[v]) as sm, Image.open(mp) as rm:
                iou, diff = refstudio.overlap_framed(sm, frames[v], rm, v)
            f = out / f"diff_{v}.png"
            diff.save(f)
            a = db.add_asset("image", f, "image/png", {"for": "project-memory", "project": pid, "compare": model, "view": v})
            res[v] = {"iou": round(iou, 3), "diff": a["id"], "image": imgs[v]["id"], "approved": bool(approval.approved_image(pid, v)),
                      "used_for_3d": v in USED}
        except Exception as e:
            res[v] = {"error": f"{type(e).__name__}: {e}"[:200]}
    scored = [r["iou"] for r in res.values() if "iou" in r]
    score = round(100 * sum(scored) / len(scored)) if scored else None
    # colour, measured separately from the outline: the model's flat texture colours vs each view picture, same camera
    from .. import fidelity
    colour_views = {}
    for v, mp in masks.items():
        cp = (shot.get("colours") or {}).get(v)
        if cp and v in res and "iou" in res[v]:
            try:
                colour_views[v] = fidelity.view_delta_e(imgs[v]["path"], mp, cp)
            except Exception as e:  # noqa
                colour_views[v] = None
                res[v]["colour_error"] = f"{type(e).__name__}: {e}"[:160]
            if colour_views[v]:
                res[v]["colour_delta_e"] = colour_views[v]["delta_e_median"]
    colour = fidelity.summary(colour_views)
    comps = memory.require(pid)["state"].get("comparisons") or {}
    comps[model] = {"job": j["id"], "time": time.time(), "views": res, "score": score, "yaw": yaw, "verdict": refstudio.verdict(score, res),
                    "colour": colour,
                    "method": "outline overlap (IoU) at the model's real size: the model's orthographic silhouette inside its whole bounding box "
                              "vs the BiRefNet cut-out of each view (side views by height, top / bottom by width); the model is first turned "
                              "to the angle that best matches the four side views"}
    memory.update_state(pid, comparisons=comps)
    memory.event(pid, "model", f"{model} compared with the six views: outline match {score}% ({comps[model]['verdict']['status']})"
                 + ", ".join(f" {v} {r['iou']:.0%}" for v, r in res.items() if "iou" in r))
    await jobs.finish(j, "done", result={"project": pid, "model_name": model, "score": score, "views": res})
