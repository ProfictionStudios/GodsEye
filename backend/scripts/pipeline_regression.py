"""Asset pipeline regression, tests A-G of the brief (PART 10), on this PC through the running backend's API (Batch 10).

    .venv\\Scripts\\python.exe scripts\\pipeline_regression.py A        (or B, C, D, E, F, G; several: A E F)

Every step is a real stage run: nothing is faked, nothing is skipped silently. The runner approves a version only when every gate passed
(it stands in for the user as the test operator; each such approval is labelled "regression"). Results, with every measured value, project
and run id, go to docs/pipeline/evidence/regression_<date>.json, written after each step so a stopped run keeps what it measured.
Verdicts per item of the brief: pass, fail, partial, or "not available" (the system has no way to do it; never counted as a pass).
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import httpx

BASE = "http://127.0.0.1:8700"
ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs" / "pipeline" / "evidence" / f"regression_{time.strftime('%Y-%m-%d')}.json"
ACTIVE = ("PENDING", "RUNNING", "VALIDATING")
c = httpx.Client(base_url=BASE, timeout=600)


# ------------------------------------------------------------------ results
def load() -> dict:
    return json.loads(OUT.read_text(encoding="utf-8")) if OUT.is_file() else {"started": time.time(), "tests": {}}


def save(R: dict):
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(R, indent=1, default=str), encoding="utf-8")


def log(msg: str):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def item(T: dict, what: str, verdict: str, evidence):
    assert verdict in ("pass", "fail", "partial", "not available")
    T["items"].append({"item": what, "verdict": verdict, "evidence": evidence})
    log(f"  [{verdict.upper()}] {what}: {json.dumps(evidence, default=str)[:300]}")


# ------------------------------------------------------------------ API helpers
def get(path):
    r = c.get(path)
    r.raise_for_status()
    return r.json()


def post(path, body=None):
    r = c.post(path, json=body)
    if r.status_code >= 400:
        raise RuntimeError(f"POST {path} -> {r.status_code}: {r.text[:400]}")
    return r.json()


def wait_job(jid: str, minutes: float = 30) -> dict:
    t0 = time.time()
    while True:
        j = get(f"/api/jobs/{jid}")
        if j["status"] not in ("queued", "running"):
            return j
        if time.time() - t0 > minutes * 60:
            raise TimeoutError(f"job {jid} still {j['status']} after {minutes} min")
        time.sleep(5)


def wait_run(r: dict, minutes: float = 45) -> dict:
    t0 = time.time()
    while r["state"] in ACTIVE:
        if time.time() - t0 > minutes * 60:
            raise TimeoutError(f"run {r['id']} still {r['state']}")
        time.sleep(6)
        r = get(f"/api/pipeline/runs/{r['id']}")
    return r


def version(vid):
    return get(f"/api/pipeline/versions/{vid}")


def checks_of(v: dict) -> list[dict]:
    vals = [x for x in v.get("validations") or [] if x["kind"] == "deterministic"]
    return vals[-1]["checks"] if vals else []


def check(v: dict, prefix: str):
    return next((x for x in checks_of(v) if x["name"].startswith(prefix)), None)


def stage(T: dict, pid: str, st: str, body: dict | None = None, approve: bool = True, minutes: float = 45) -> tuple[dict, dict | None]:
    """Run one stage, wait, record it; approve its first output when every gate passed. Returns (run, first output version)."""
    t0 = time.time()
    r = wait_run(post(f"/api/pipeline/projects/{pid}/stages/{st}/run", body or {}), minutes)
    v = version(r["outputs"][0]) if r.get("outputs") else None
    gates = [x for x in checks_of(v) if x.get("gate", True)] if v else []
    rec = {"stage": st, "run": r["id"], "state": r["state"], "seconds": round(time.time() - t0), "provider": r.get("provider"),
           "error": r.get("error"), "version": v and {"id": v["id"], "kind": v["kind"], "number": v["number"]},
           "failed_gates": [f"{x['name']}: {x['value']}" for x in gates if not x["passed"]], "summary": v and v.get("summary", "")[:400]}
    if approve and v and r["state"] == "WAITING_FOR_USER":
        post(f"/api/pipeline/versions/{v['id']}/approve", {"note": "regression (Batch 10): every gate passed; approved by the test runner"})
        rec["approved"] = True
    T["steps"].append(rec)
    log(f"{st}: {r['state']} in {rec['seconds']}s" + (f" -> {v['kind']} v{v['number']}" if v else "") + (f" ({r.get('error')})" if r.get("error") else ""))
    return r, v


def image(prompt: str, seed: int, mode: str = "t2i", asset_id: str | None = None) -> dict:
    j = post("/api/jobs/image", {"mode": mode, "prompt": prompt, "aspect": "1:1", "count": 1, "seed": seed, "quality": "high", "enhance": False,
                                 **({"asset_id": asset_id} if asset_id else {})})
    j = wait_job(j["id"], 15)
    if j["status"] != "done":
        raise RuntimeError(f"image job {j['id']} {j['status']}: {j.get('error')}")
    return j["result"]["media"][0]


def compare(vid: str) -> dict:
    j = wait_job(post(f"/api/pipeline/versions/{vid}/compare")["id"], 15)
    if j["status"] != "done":
        raise RuntimeError(f"comparison job {j['id']} {j['status']}: {j.get('error')}")
    return j["result"]


def project(pid):
    return get(f"/api/pipeline/projects/{pid}")


def fingerprint(pid: str) -> dict:
    """Every version of the project with its file hashes, approval and staleness, the current pointers, and the event count."""
    d = project(pid)
    vs = {}
    for s in d["stages"]:
        for v in s["versions"]:
            vs[v["id"]] = {"kind": v["kind"], "n": v["number"], "approved": v["approved"], "stale": v["stale"],
                           "files": {f["role"]: f["sha256"] for f in v["files"]}}
    for vid in set(d["current"].values()) - set(vs):          # reference / geometry kinds not listed under a stage's outputs
        v = version(vid)
        vs[vid] = {"kind": v["kind"], "n": v["number"], "approved": v["approved"], "stale": v["stale"],
                   "files": {f["role"]: f["sha256"] for f in v["files"]}}
    intact = {vid: version(vid)["intact"] for vid in vs}
    sys.path.insert(0, str(ROOT / "backend"))
    from app.projectmemory import memory                 # the whole project history (the API shows the newest 40 only)
    ev = memory.events(pid, 1_000_000)
    return {"current": d["current"], "versions": vs, "intact": intact, "events": len(ev), "event_ids": sorted(e["id"] for e in ev)}


def report_of(vid: str) -> dict:
    """The newest deterministic inspection report of a mesh version (the measurements behind its checks)."""
    for s in project(version(vid)["project_id"])["stages"]:
        for v in s["versions"]:
            if v["id"] == vid and (v.get("validation") or {}).get("report"):
                return v["validation"]["report"]
    v = version(vid)
    vals = [x for x in v["validations"] if x["kind"] == "deterministic" and (x.get("summary") or "").startswith("{")]
    return json.loads(vals[-1]["summary"]) if vals else {}


# ------------------------------------------------------------------ the tests
def test_a(R: dict):
    """A: a static furniture object, from a generated picture to an exported, engine-checked asset."""
    T = R["tests"]["A"] = {"name": "Static object", "steps": [], "items": [], "started": time.time()}
    log("Test A: picture")
    pic = image("Product photo of a small wooden bedside table with one drawer with a round brass knob and four short square legs, "
                "front view, the whole table visible, plain light grey background, soft even light, no shadows", 2411)
    T["picture"] = pic["asset_id"]
    pid = post("/api/pipeline/projects", {"name": "Bedside table (Test A)", "category": "furniture", "input_mode": "image", "target": "game",
                                          "topology": "quad", "poly_budget": 6000, "texture": "pbr"})["id"]
    T["project"] = pid
    save(R)
    stage(T, pid, "reference", {"settings": {"asset_id": pic["asset_id"], "isolate": "auto"}})
    _, hd = stage(T, pid, "hd_mesh", {"settings": {"views": "auto"}})
    save(R)
    stage(T, pid, "inspect")
    plan = get(f"/api/pipeline/projects/{pid}/repair-plan")
    T["repair_plan"] = plan
    geo = hd
    if plan["plan"]:
        r, rep = stage(T, pid, "repair", {"settings": {"ops": [p["op"] for p in plan["plan"]]}})
        if r["state"] == "WAITING_FOR_USER":
            geo = rep
    _, rt = stage(T, pid, "retopo", {"settings": {"topology": "quad"}})
    _, uv = stage(T, pid, "uv")
    _, tx = stage(T, pid, "texture", {"settings": {"tex": 2048}})
    save(R)
    cmpr = compare(tx["id"]) if tx else {}
    T["compare"] = cmpr
    _, ex = stage(T, pid, "export", {"settings": {"formats": ["glb", "fbx", "obj", "stl", "usd"], "preset": "unity", "name": "BedsideTable",
                                                  "engine": "unity_hdrp", "engine_check": True}}, approve=False)
    T["export"] = ex and {"id": ex["id"], "checks": checks_of(ex)}
    save(R)
    # ---- the brief's items
    rrep = report_of(rt["id"]) if rt else {}
    front = (cmpr.get("views") or {}).get("front") or {}
    item(T, "Geometry resembles references", "pass" if (front.get("iou") or 0) >= 0.60 else "fail",
         {"front_outline_iou": front.get("iou"), "colour_delta_e": front.get("colour_delta_e"), "limit": "outline >= 0.60 (All Sides pass 0.45/view, 60 mean)"})
    item(T, "No unintended holes", "pass" if rrep.get("boundary_edges") == 0 and not (rrep.get("walls") or {}).get("hollow_skin") else "fail",
         {"open_edges": rrep.get("boundary_edges"), "hollow_skin": (rrep.get("walls") or {}).get("hollow_skin"), "on": "retopo mesh"})
    ok_ = check(rt, "outline kept") if rt else None
    sl = check(rt, "surface lost") if rt else None
    item(T, "No missing regions", "pass" if ok_ and ok_["passed"] and sl and sl["passed"] else "fail",
         {"outline_kept_vs_hd": ok_ and ok_["value"], "surface_lost": sl and sl["value"]})
    item(T, "No disconnected fragments", "pass" if rrep.get("components") == 1 else "fail", {"connected_pieces": rrep.get("components")})
    item(T, "Correct proportions", "pass" if front.get("aspect_change") is not None and abs(front["aspect_change"]) <= 0.10 else "fail",
         {"width_height_model": front.get("aspect_model"), "picture": front.get("aspect_picture"), "change": front.get("aspect_change"), "limit": "within 10%"})
    item(T, "Valid mesh", "pass" if rt and not [x for x in checks_of(rt) if x.get("gate", True) and not x["passed"]] else "fail",
         {"retopo_gates": len([x for x in checks_of(rt) if x.get("gate", True)]) if rt else 0, "self_intersections": (rrep.get("self_intersections") or {}).get("share")})
    item(T, "Correct UVs", "pass" if uv and all(x["passed"] for x in checks_of(uv) if x.get("gate", True)) else "fail",
         {k: (check(uv, k) or {}).get("value") for k in ("overlapping UV area", "UVs outside", "texture space used")} if uv else None)
    item(T, "Complete textures", "pass" if tx and all(x["passed"] for x in checks_of(tx) if x.get("gate", True)) else "fail",
         {k: (check(tx, k) or {}).get("value") for k in ("colour left unbaked", "invalid normal", "geometry and UVs unchanged")} if tx else None)
    item(T, "Correct export", "pass" if ex and all(x["passed"] for x in checks_of(ex) if x.get("gate", True)) else "fail",
         [f"{x['name']}: {x['value']}" for x in checks_of(ex)] if ex else None)
    T["finished"] = time.time()
    save(R)


def test_b(R: dict):
    """B: a character from consistent references (front + left / back / right drawn by MiniMax H3 from it), segmented, rigged, animated."""
    sys.path.insert(0, str(ROOT / "backend"))
    from app import views3d
    T = R["tests"]["B"] = {"name": "Character", "steps": [], "items": [], "started": time.time()}
    log("Test B: front picture and three side views")
    front = image("Full body 3D game character: a young female ranger with short tied-back hair, a green hooded cloak worn down on the "
                  "shoulders, brown leather vest, grey trousers and boots, standing in a strict T-pose with both arms straight out at shoulder "
                  "height, legs straight and slightly apart, facing the camera, front view, head to feet visible, plain light grey background, "
                  "soft even lighting, no shadows, no props", 5150)
    views = {"front": front["asset_id"]}
    for k, v in enumerate(("left", "back", "right")):
        views[v] = image(views3d.PROMPTS[v], 5151 + k, mode="edit", asset_id=front["asset_id"])["asset_id"]
    T["pictures"] = views
    pid = post("/api/pipeline/projects", {"name": "Ranger (Test B)", "category": "character", "input_mode": "multi_image", "target": "animation",
                                          "topology": "quad", "poly_budget": 12000, "texture": "pbr", "segmentation": True, "rig": True})["id"]
    T["project"] = pid
    save(R)
    _, ref = stage(T, pid, "reference", {"settings": {"views": views, "isolate": "auto"}})
    T["reference_checks"] = ref and checks_of(ref)
    _, hd = stage(T, pid, "hd_mesh", {"settings": {"views": "multi"}})
    save(R)
    stage(T, pid, "inspect")
    T["compare_hd"] = compare(hd["id"]) if hd else {}
    # segmentation is measured and kept as a version, but not approved: the rig is made on the whole body (see the report)
    _, seg = stage(T, pid, "segment", {"settings": {"granularity": "balanced"}}, approve=False)
    _, rt = stage(T, pid, "retopo", {"settings": {"topology": "quad"}})
    _, uv = stage(T, pid, "uv")
    _, tx = stage(T, pid, "texture", {"settings": {"tex": 2048}})
    save(R)
    T["compare_tex"] = compare(tx["id"]) if tx else {}
    rc = post(f"/api/pipeline/projects/{pid}/rig-check")
    T["rig_check"] = {k: rc.get(k) for k in ("riggable", "type", "pose", "symmetry", "facing", "legs_apart", "reasons", "warnings", "arm_trace", "landmarks")}
    _, rig = stage(T, pid, "rig")
    _, an = stage(T, pid, "animation", {"provider": "momask_motion", "settings": {"prompt": "a person walks forward", "duration_s": 4, "in_place": True, "seed": 3}})
    _, ex = stage(T, pid, "export", {"settings": {"formats": ["glb", "fbx", "usd"], "preset": "unity", "name": "Ranger"}}, approve=False)
    T["export"] = ex and {"id": ex["id"], "checks": checks_of(ex)}
    save(R)
    # ---- the brief's items
    cv = (T["compare_hd"].get("views") or {})
    sides = {w: (r or {}).get("iou") for w, r in cv.items()}
    L = rc.get("landmarks") or {}
    arms = L.get("arms") or {}
    item(T, "Body completeness", "pass" if rc.get("legs_found", rc.get("type") == "biped") and len(arms) == 2 and sides and min(x or 0 for x in sides.values()) >= 0.45 else "fail",
         {"outline_iou_per_view": sides, "mean": T["compare_hd"].get("score"), "rig_check_type": rc.get("type"), "legs_apart": rc.get("legs_apart")})
    item(T, "Head completeness", "pass" if rc.get("neck_found") and (cv.get("front") or {}).get("iou", 0) >= 0.45 else "fail",
         {"neck_found": rc.get("neck_found"), "neck_z": L.get("neck_z"), "front_outline_iou": (cv.get("front") or {}).get("iou")})
    item(T, "Hair as a separate component where requested", "not available",
         "no semantic segmentation (pending issue #24): parts are cut at narrow necks, not by meaning; the spec has no 'hair separate' request")
    item(T, "Eyes and eyebrows as independent geometry where requested", "not available",
         "the generators make one closed surface; no part model separates eyes or eyebrows (pending issue #24)")
    tr = rc.get("arm_trace") or {}
    spans = [t.get("span_m") for t in tr.values()]
    dfm = ((version(rig["id"])["settings"].get("rig") or {}).get("deformation") or {}) if rig else {}
    item(T, "Hands and limbs intact", "pass" if len(spans) == 2 and min(spans) > 0 and abs(spans[0] - spans[1]) <= 0.1 * max(spans) and dfm.get("passed") == 6 else "fail",
         {"arm_spans_m": spans, "deformation_poses_passed": dfm.get("passed"), "rig_check_reasons": rc.get("reasons")})
    segv = version(seg["id"]) if seg else None
    parts = ((segv or {}).get("settings", {}).get("segment") or {}).get("parts") or []
    item(T, "Correct segmentation", "partial" if parts and all(p.get("closed") for p in parts) else "fail",
         {"parts": [{"name": p.get("name"), "closed": p.get("closed"), "area_share": p.get("area_share")} for p in parts],
          "note": "volumes cut at narrow necks (deterministic); names are geometric, not semantic; judged partial by rule: no semantic labels"})
    item(T, "Valid rig", "pass" if rig and all(x["passed"] for x in checks_of(rig) if x.get("gate", True)) else "fail",
         [f"{x['name']}: {x['value']}" for x in checks_of(rig)] if rig else None)
    item(T, "Working joint deformation", "pass" if dfm.get("passed") == 6 and an and all(x["passed"] for x in checks_of(an) if x.get("gate", True)) else "fail",
         {"poses_passed": dfm.get("passed"), "animation_gates": [f"{x['name']}: {x['value']}" for x in checks_of(an) if x.get("gate", True)] if an else None})
    ct = T["compare_tex"]
    item(T, "Texture consistency", "pass" if tx and all(x["passed"] for x in checks_of(tx) if x.get("gate", True)) and (ct.get("colour") or {}).get("delta_e_median", 99) <= 20 else "fail",
         {"colour_delta_e_per_view": {w: r.get("colour_delta_e") for w, r in (ct.get("views") or {}).items()}, "median": (ct.get("colour") or {}).get("delta_e_median"),
          "seam_jump": (check(tx, "colour jump") or {}).get("value") if tx else None})
    T["finished"] = time.time()
    save(R)


def test_b_retexture(R: dict):
    """B2: Test B's texture again after the fix for shape-only meshes (colours = auto: the reference views projected). The first result
    stays in the record; this is added next to it."""
    B = R["tests"]["B"]
    pid = B["project"]
    T = {"name": "Texture consistency after the shape-only fix", "steps": [], "items": [], "started": time.time()}
    B.setdefault("retests", []).append(T)             # every retest is kept, never replaced
    _, tx = stage(T, pid, "texture", {"settings": {"tex": 2048, "colors": "auto"}})
    ct = compare(tx["id"]) if tx else {}
    T["compare_tex"] = ct
    _, ex = stage(T, pid, "export", {"settings": {"formats": ["glb", "fbx", "usd"], "preset": "unity", "name": "Ranger"}}, approve=False)
    T["export"] = ex and {"id": ex["id"], "checks": checks_of(ex)}
    B["export"] = T["export"]                         # Test G reads the newest export of B
    tr = (version(tx["id"])["settings"].get("texture") or {}) if tx else {}
    item(T, "Texture consistency", "pass" if tx and all(x["passed"] for x in checks_of(tx) if x.get("gate", True)) and (ct.get("colour") or {}).get("delta_e_median", 99) <= 20 else "fail",
         {"colours_from": tr.get("colours_from"), "source_colours": tr.get("source_colours"),
          "colour_delta_e_per_view": {w: r.get("colour_delta_e") for w, r in (ct.get("views") or {}).items()}, "median": (ct.get("colour") or {}).get("delta_e_median"),
          "seam_jump": (check(tx, "colour jump") or {}).get("value") if tx else None})
    T["finished"] = time.time()
    save(R)


def test_b_again(R: dict):
    """B3: test B's character again after the fixes (see-through holes in retopo, character segmentation along the skeleton, texture colours
    from the reference views), from the same approved references and HD mesh. Added next to the first result, which stays."""
    B = R["tests"]["B"]
    pid = B["project"]
    T = {"name": "Test B again after the fixes (same references and HD mesh)", "steps": [], "items": [], "started": time.time()}
    B.setdefault("reruns", []).append(T)
    hd_id = next(s["version"]["id"] for s in B["steps"] if s["stage"] == "hd_mesh")      # from the original HD mesh, not the old game mesh
    _, rt = stage(T, pid, "retopo", {"inputs": [hd_id], "settings": {"topology": "quad"}})
    _, uv = stage(T, pid, "uv")
    _, tx = stage(T, pid, "texture", {"settings": {"tex": 2048, "colors": "auto"}})
    ct = compare(tx["id"]) if tx else {}
    T["compare_tex"] = ct
    _, seg = stage(T, pid, "segment", {"settings": {"granularity": "character"}}, approve=False)
    rc = post(f"/api/pipeline/projects/{pid}/rig-check")
    _, rig = stage(T, pid, "rig")
    _, an = stage(T, pid, "animation", {"provider": "momask_motion", "settings": {"prompt": "a person walks forward", "duration_s": 4, "in_place": True, "seed": 3}})
    _, ex = stage(T, pid, "export", {"settings": {"formats": ["glb", "fbx", "usd"], "preset": "unity", "name": "Ranger"}}, approve=False)
    T["export"] = ex and {"id": ex["id"], "checks": checks_of(ex)}
    B["export"] = T["export"]
    save(R)
    rtv = version(rt["id"]) if rt else {}
    rr = (rtv.get("settings") or {}).get("retopo") or {}
    item(T, "Mesh intact after retopology (no see-through holes)", "pass" if rt and (rr.get("holes_max") or 0) <= 0.003 and
         all(x["passed"] for x in checks_of(rtv) if x.get("gate", True)) else "fail",
         {"holes_max": rr.get("holes_max"), "outline_min": rr.get("outline_min_all"), "topology": rr.get("topology"), "fallbacks": rr.get("fallbacks"),
          "faces": rr.get("faces_total")})
    segv = version(seg["id"]) if seg else None
    parts = ((segv or {}).get("settings", {}).get("segment") or {}).get("parts") or []
    names = sorted(p["name"] for p in parts)
    seg_gates = [x for x in checks_of(segv) if x.get("gate", True)] if segv else []
    item(T, "Correct segmentation", "pass" if names == sorted(["head", "torso", "left_arm", "right_arm", "left_leg", "right_leg"]) and
         all(p.get("closed") for p in parts) and all(x["passed"] for x in seg_gates) else "fail",
         {"parts": [{"name": p["name"], "closed": p.get("closed"), "area_share": p.get("area_share"), "open_edges": p.get("open_edges"),
                     "non_manifold": p.get("non_manifold_edges")} for p in parts],
          "failed_gates": [f"{x['name']}: {x['value']}" for x in seg_gates if not x["passed"]]})
    dfm = ((version(rig["id"])["settings"].get("rig") or {}).get("deformation") or {}) if rig else {}
    item(T, "Valid rig", "pass" if rig and all(x["passed"] for x in checks_of(rig) if x.get("gate", True)) else "fail",
         [f"{x['name']}: {x['value']}" for x in checks_of(rig)] if rig else None)
    item(T, "Working joint deformation", "pass" if dfm.get("passed") == 6 and an and all(x["passed"] for x in checks_of(an) if x.get("gate", True)) else "fail",
         {"poses_passed": dfm.get("passed"), "animation_state": an and an.get("status")})
    item(T, "Texture consistency", "pass" if tx and all(x["passed"] for x in checks_of(tx) if x.get("gate", True)) and (ct.get("colour") or {}).get("delta_e_median", 99) <= 20 else "fail",
         {"colour_delta_e_per_view": {w: r.get("colour_delta_e") for w, r in (ct.get("views") or {}).items()}, "median": (ct.get("colour") or {}).get("delta_e_median"),
          "colours_from": ((version(tx["id"])["settings"].get("texture") or {}).get("colours_from")) if tx else None})
    item(T, "Hands and limbs intact", "pass" if rc.get("riggable") and dfm.get("passed") == 6 else "fail",
         {"arm_spans_m": [t.get("span_m") for t in (rc.get("arm_trace") or {}).values()], "rig_check_reasons": rc.get("reasons")})
    T["finished"] = time.time()
    save(R)


def test_c(R: dict):
    """C: an existing defective mesh (the hollow-skin rock from the first screenshot's library model)."""
    T = R["tests"]["C"] = {"name": "Existing defective mesh", "steps": [], "items": [], "started": time.time()}
    pid = post("/api/pipeline/projects", {"name": "Defective rock (Test C)", "category": "prop", "target": "game", "topology": "quad"})["id"]
    T["project"] = pid
    # an existing mesh comes without a reference picture: the HD stage's reference gate is overridden (recorded on the run)
    _, hd = stage(T, pid, "hd_mesh", {"provider": "library_import", "override": True,
                                      "settings": {"library_model": "rock_formation", "which": "source"}}, approve=False)
    h0 = {f["role"]: f["sha256"] for f in version(hd["id"])["files"]}
    stage(T, pid, "inspect")
    rep = report_of(hd["id"])
    blocked, _ = stage(T, pid, "texture", approve=False)
    plan = get(f"/api/pipeline/projects/{pid}/repair-plan")
    T["repair_plan"] = plan
    # a repair that does not treat the measured defect first: it must be refused and the input kept (the fallback)
    wrong, wv = stage(T, pid, "repair", {"settings": {"ops": ["merge_seams"]}}, approve=False)
    right, rv = stage(T, pid, "repair", {"settings": {"ops": [p["op"] for p in plan["plan"]]}})
    h1 = {f["role"]: f["sha256"] for f in version(hd["id"])["files"]}
    save(R)
    item(T, "Defects are detected", "pass" if (rep.get("walls") or {}).get("hollow_skin") or rep.get("boundary_edges") else "fail",
         {"hollow_skin": (rep.get("walls") or {}).get("hollow_skin"), "open_edges": rep.get("boundary_edges"), "non_manifold": rep.get("non_manifold_edges"),
          "self_intersections": (rep.get("self_intersections") or {}).get("share"), "hd_gate_failures": T["steps"][0]["failed_gates"]})
    item(T, "Original mesh is preserved", "pass" if h0 == h1 and version(hd["id"])["intact"] else "fail", {"hashes_same": h0 == h1, "intact": version(hd["id"])["intact"]})
    ops = [p["op"] for p in plan["plan"]]
    item(T, "Correct repair method is selected", "pass" if "thicken_skin" in ops else "fail", {"plan": plan["plan"], "unrepairable": plan["unrepairable"]})
    item(T, "Repair results are measured", "pass" if rv and checks_of(rv) else "fail", [f"{x['name']}: {x['value']}" for x in checks_of(rv)] if rv else None)
    item(T, "Failed repair triggers an appropriate fallback", "pass" if wrong["state"] == "RETRY_REQUIRED" and "input stays" in (wrong["history"][-1]["note"] if wrong.get("history") else get(f"/api/pipeline/runs/{wrong['id']}")["history"][-1]["note"]) else "fail",
         {"wrong_repair_state": wrong["state"], "note": get(f"/api/pipeline/runs/{wrong['id']}")["history"][-1]["note"], "failed_gates": T["steps"][3]["failed_gates"]})
    item(T, "No texture generation starts before approval", "pass" if blocked["state"] == "BLOCKED" else "fail",
         {"texture_run_state": blocked["state"], "why": get(f"/api/pipeline/runs/{blocked['id']}")["history"][-1]["note"]})
    T["finished"] = time.time()
    save(R)


def _restart_backend():
    # no pipes: the new backend inherits the script's handles, and waiting on a captured pipe it holds never returns (a run hung 17 min)
    subprocess.run(["powershell", "-NoProfile", "-File", str(ROOT / "backend" / "restart.ps1")], stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300)
    for _ in range(60):
        try:
            if c.get("/api/system/live", timeout=5).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(3)
    raise RuntimeError("the backend did not come back")


def test_d(R: dict, pid: str):
    """D: stop God's Eye while a stage is running, start it again, and resume the same asset."""
    T = R["tests"]["D"] = {"name": "Resume", "steps": [], "items": [], "started": time.time(), "project": pid}
    before = fingerprint(pid)
    r = post(f"/api/pipeline/projects/{pid}/stages/retopo/run", {"settings": {"topology": "triangle"}})
    for _ in range(60):                                   # wait until the job is really running inside its 3D Engine work
        j = get(f"/api/jobs/{r['job_id']}")
        if j["status"] == "running" and (j.get("progress") or 0) > 0.04:
            break
        time.sleep(1)
    T["interrupted_job"] = {"run": r["id"], "job": r["job_id"], "progress": j.get("progress"), "message": j.get("message")}
    log(f"Test D: stopping God's Eye with run {r['id']} {j.get('status')} ({j.get('message')})")
    _restart_backend()
    time.sleep(5)
    after_run = get(f"/api/pipeline/runs/{r['id']}")
    after = fingerprint(pid)
    T["after_restart"] = {"state": after_run["state"], "history": after_run["history"][-3:]}
    same_files = all(after["versions"].get(k, {}).get("files") == v["files"] for k, v in before["versions"].items())
    item(T, "The interrupted stage is settled, not left running or marked done", "pass" if after_run["state"] in ("RETRY_REQUIRED", "WAITING_FOR_USER") else "fail",
         T["after_restart"])
    item(T, "Actual files remain", "pass" if same_files and all(after["intact"].get(k) for k in before["versions"]) else "fail",
         {"versions": len(before["versions"]), "all_intact": all(after["intact"].get(k) for k in before["versions"]), "hashes_same": same_files})
    item(T, "Stage states and approved outputs remain", "pass" if after["current"] == before["current"] and
         all(after["versions"][k]["approved"] == v["approved"] for k, v in before["versions"].items()) else "fail",
         {"current_before": before["current"], "current_after": after["current"]})
    if after_run["state"] == "RETRY_REQUIRED":
        rr, rv = None, None
        rr = wait_run(post(f"/api/pipeline/runs/{r['id']}/retry"), 30)
        T["steps"].append({"stage": "retopo (retry after restart)", "run": rr["id"], "state": rr["state"], "attempt": rr.get("attempt")})
        item(T, "The same asset resumes", "pass" if rr["state"] == "WAITING_FOR_USER" else "fail", {"retry_run": rr["id"], "state": rr["state"], "attempt": rr.get("attempt")})
    else:
        item(T, "The same asset resumes", "pass", {"note": "the job finished during the restart and was collected", "state": after_run["state"]})
    T["finished"] = time.time()
    save(R)


def test_e(R: dict, pid: str):
    """E: change the textures of an approved mesh (a region edit and a new bake from the picture); geometry and UVs must not change."""
    T = R["tests"]["E"] = {"name": "Texture-only regeneration", "steps": [], "items": [], "started": time.time(), "project": pid}
    before = fingerprint(pid)
    cur = before["current"]
    tex = cur["texture"]
    r = wait_run(post(f"/api/pipeline/versions/{tex}/texture-edit", {"view": "front", "box": [0.3, 0.3, 0.7, 0.6], "prompt": "a carved floral pattern"}), 20)
    ev = version(r["outputs"][0]) if r.get("outputs") else None
    T["steps"].append({"stage": "texture region edit", "run": r["id"], "state": r["state"], "version": ev and ev["id"], "error": r.get("error")})
    if ev and r["state"] == "WAITING_FOR_USER":
        post(f"/api/pipeline/versions/{ev['id']}/approve", {"note": "regression (Batch 10)"})
    _, nv = stage(T, pid, "texture", {"settings": {"tex": 2048, "colors": "picture"}})
    after = fingerprint(pid)
    g, u = cur["geometry"], cur["uv"]
    same = lambda k: after["versions"][k]["files"] == before["versions"][k]["files"] and after["intact"][k] and not after["versions"][k]["stale"]
    item(T, "Approved geometry unchanged", "pass" if same(g) and after["current"]["geometry"] == g else "fail",
         {"geometry": g, "hashes_same": after["versions"][g]["files"] == before["versions"][g]["files"], "stale": after["versions"][g]["stale"]})
    item(T, "UV data unchanged (no UV change was requested)", "pass" if same(u) and after["current"]["uv"] == u else "fail",
         {"uv": u, "hashes_same": after["versions"][u]["files"] == before["versions"][u]["files"], "stale": after["versions"][u]["stale"]})
    item(T, "The texture changes were made", "pass" if ev and nv and after["current"]["texture"] == nv["id"] else "fail",
         {"region_edit": ev and {"id": ev["id"], "texels_changed": ev["settings"]["texture"].get("edit", {}).get("texels_changed")},
          "new_bake": nv and nv["id"], "current_texture": after["current"]["texture"]})
    T["finished"] = time.time()
    save(R)


def test_f(R: dict, pid: str):
    """F: switch providers for the next operations; memory, sources and approved outputs must stay intact."""
    T = R["tests"]["F"] = {"name": "Provider switch", "steps": [], "items": [], "started": time.time(), "project": pid}
    before = fingerprint(pid)
    hd_stage = next(s for s in project(pid)["stages"] if s["stage"] == "hd_mesh")
    first = hd_stage["runs"][0]["provider"] if hd_stage["runs"] else None
    _, lib = stage(T, pid, "hd_mesh", {"provider": "library_import", "settings": {"library_model": "rock_pillar_game", "which": "game"}}, approve=False)
    tr, _ = stage(T, pid, "hd_mesh", {"provider": "tripo_hd"}, approve=False)
    tt, _ = stage(T, pid, "texture", {"provider": "tripo_texture", "settings": {"prompt": "oak"}}, approve=False)
    after = fingerprint(pid)
    kept = all(after["versions"].get(k, {}).get("files") == v["files"] and after["intact"].get(k) for k, v in before["versions"].items())
    item(T, "Generate with one provider, switch for the next operation", "pass" if lib and lib.get("provider", "library_import") else "fail",
         {"first_hd_provider": first, "switched_to": "library_import", "new_version": lib and {"id": lib["id"], "kind": lib["kind"], "number": lib["number"]}})
    item(T, "Project memory intact", "pass" if set(before["event_ids"]) <= set(after["event_ids"]) else "fail",
         {"events_before": before["events"], "events_after": after["events"], "all_earlier_events_kept": set(before["event_ids"]) <= set(after["event_ids"])})
    item(T, "Source assets intact", "pass" if after["versions"][before["current"]["reference"]]["files"] == before["versions"][before["current"]["reference"]]["files"] else "fail",
         {"reference": before["current"]["reference"]})
    item(T, "Approved outputs intact", "pass" if kept and after["current"] == before["current"] else "fail",
         {"all_previous_versions_same_hashes": kept, "current_unchanged": after["current"] == before["current"]})
    item(T, "A provider that cannot run is refused, never replaced", "pass" if tr["state"] == "BLOCKED" and tt["state"] == "BLOCKED" else "fail",
         {"tripo_hd": tr["state"], "tripo_texture": tt["state"], "why": get(f"/api/pipeline/runs/{tr['id']}")["history"][-1]["note"]})
    T["finished"] = time.time()
    save(R)


def test_g(R: dict):
    """G: the exports of A (static, engine package) and B (rigged, animated), read back and compared (made by tests A and B)."""
    T = R["tests"]["G"] = {"name": "Export validation", "steps": [], "items": [], "started": time.time()}
    for k in ("A", "B"):
        ex = (R["tests"].get(k) or {}).get("export")
        if not ex:
            item(T, f"Export of test {k}", "fail", "test not run")
            continue
        v = version(ex["id"])
        e = v["settings"]["export"]
        b = e["blender"]
        for fmt, got in (b.get("reimport") or {}).items():
            src = b["source"]
            item(T, f"Test {k} {fmt.upper()}: dimensions, geometry, materials, maps, hierarchy, skeleton, animations",
                 "pass" if next((x["passed"] for x in checks_of(v) if x["name"].startswith(fmt.upper() + " read back")), False) else "fail",
                 {"size_m": [src.get("size_m"), got.get("size_m")], "triangles": [src.get("triangles"), got.get("triangles")],
                  "materials": [src.get("materials"), got.get("materials")], "maps": [src.get("images"), got.get("images")],
                  "bones": [src.get("bones"), got.get("bones")], "clips": [len(src.get("clips") or []), len(got.get("clips") or [])]})
        if e.get("engine_summary"):
            es = e["engine_summary"]
            item(T, f"Test {k} engine package ({es.get('target_name')})", "pass" if not (es.get("validation") or {}).get("problems") else "fail",
                 {"status": es.get("status"), "problems": (es.get("validation") or {}).get("problems")})
    T["finished"] = time.time()
    save(R)


if __name__ == "__main__":
    want = [a.upper() for a in sys.argv[1:]] or ["A"]
    R = load()
    for t in want:
        log(f"===== Test {t} =====")
        try:
            if t == "A":
                test_a(R)
            elif t == "B":
                test_b(R)
            elif t == "B2":
                test_b_retexture(R)
            elif t == "B3":
                test_b_again(R)
            elif t == "C":
                test_c(R)
            elif t in ("D", "E", "F"):
                pid = (R["tests"].get("A") or {}).get("project")
                if not pid:
                    raise RuntimeError(f"test {t} runs on test A's asset: run A first")
                {"D": test_d, "E": test_e, "F": test_f}[t](R, pid)
            elif t == "G":
                test_g(R)
        except Exception as e:  # noqa: recorded, never hidden
            R["tests"].setdefault(t, {"items": []})["error"] = f"{type(e).__name__}: {e}"
            log(f"Test {t} stopped: {type(e).__name__}: {e}")
        save(R)
    log(f"results: {OUT}")
