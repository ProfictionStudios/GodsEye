"""Pipeline store: asset projects and specs, versions with their files, stage runs, validations (all in projects.db).

The database and the project folder are the source of truth. A version's files are copied into
<data>/projects/<project>/pipeline/<kind>/v<n>/, hashed (SHA-256) and made read-only; nothing writes to them again. A change is a new
version. Approving a version makes it its group's current one and marks the versions made from the group's older versions stale
(kept, never deleted, never accepted by a gate).
"""
from __future__ import annotations

import json
import os
import shutil
import stat
from pathlib import Path

from ..projectmemory import memory
from ..projectmemory import projectdb as P
from ..projectmemory.refimages import sha256_file
from . import states as S
from .stages import DEPENDS, GROUP, STAGES

KIND = "asset"   # projects.kind for pipeline projects


# ------------------------------------------------------------------ projects and specs
def create_project(name: str, *, category: str = "prop", input_mode: str = "image", target: str = "general", topology: str = "auto",
                   poly_budget: int | None = None, texture: str = "pbr", segmentation: bool = False, rig: bool = False) -> dict:
    p = memory.create(name or "Untitled asset", KIND, state={"pipeline_current": {}})
    with P.tx() as c:
        c.execute("INSERT INTO asset_specs(project_id,name,category,input_mode,target,topology,poly_budget,texture,segmentation,rig,spec,"
                  "spec_model,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (p["id"], p["name"], category, input_mode, target, topology, poly_budget, texture, int(bool(segmentation)), int(bool(rig)),
                   "{}", "", P.now(), P.now()))
    memory.event(p["id"], "stage", f"asset project created: {category}, target {target}, input {input_mode}")
    return project(p["id"])


def project(pid: str) -> dict | None:
    p = memory.get(pid)
    if not p or p["kind"] != KIND:
        return None
    p["spec"] = spec(pid)
    return p


def projects() -> list[dict]:
    return [{**p, "spec": spec(p["id"])} for p in memory.projects(KIND)]


def spec(pid: str) -> dict | None:
    s = P.q1("SELECT * FROM asset_specs WHERE project_id=?", (pid,))
    if s:
        s["segmentation"], s["rig"] = bool(s["segmentation"]), bool(s["rig"])
    return s


def set_spec_details(pid: str, details: dict, model: str):
    with P.tx() as c:
        c.execute("UPDATE asset_specs SET spec=?, spec_model=?, updated=? WHERE project_id=?", (P.dumps(details), model, P.now(), pid))


# ------------------------------------------------------------------ versions
def _vdir(pid: str, kind: str, number: int) -> Path:
    return P.project_dir(pid) / "pipeline" / kind / f"v{number}"


def add_version(pid: str, stage: str, kind: str, files: list[dict], *, parent_id: str | None = None, inputs: list[str] | None = None,
                provider: str = "", model: str = "", settings: dict | None = None, prompt: str = "", run_id: str | None = None,
                status: str = "new", summary: str = "") -> dict:
    """files: [{"src": path, "role": "mesh" | "picture" | "original" | ..., "name": optional file name}]. Each file is copied (via a
    temporary name, flushed and renamed), hashed and made read-only."""
    if kind not in GROUP:
        raise ValueError(f"unknown version kind {kind}")
    vid = P.new_id()
    with P.tx() as c:
        number = int(c.execute("SELECT COALESCE(MAX(number),0) FROM asset_versions WHERE project_id=? AND kind=?", (pid, kind)).fetchone()[0]) + 1
        c.execute("INSERT INTO asset_versions(id,project_id,stage,kind,number,parent_id,inputs,files,provider,model,settings,prompt,status,"
                  "approved,stale,run_id,summary,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,0,'',?,?,?,?)",
                  (vid, pid, stage, kind, number, parent_id, P.dumps(inputs or []), "[]", provider, model, P.dumps(settings or {}), prompt,
                   "writing", run_id, summary, P.now(), P.now()))
    d = _vdir(pid, kind, number)
    d.mkdir(parents=True, exist_ok=True)
    rec = []
    for f in files:
        src = Path(f["src"])
        if not src.is_file():
            raise FileNotFoundError(f"{src} does not exist")
        name = Path(f.get("name") or src.name).name
        dest = d / name
        k = 1
        while dest.exists():
            dest = d / f"{Path(name).stem}_{k}{Path(name).suffix}"
            k += 1
        tmp = dest.with_name(dest.name + f".{os.getpid()}.tmp")
        shutil.copyfile(src, tmp)
        with open(tmp, "rb+") as fh:
            os.fsync(fh.fileno())
        os.replace(tmp, dest)
        os.chmod(dest, stat.S_IREAD)
        rec.append({"role": f.get("role") or "file", "name": dest.name, "path": str(dest.relative_to(P.project_dir(pid))),
                    "sha256": sha256_file(dest), "bytes": dest.stat().st_size})
    with P.tx() as c:
        c.execute("UPDATE asset_versions SET files=?, status=?, updated=? WHERE id=?", (P.dumps(rec), status, P.now(), vid))
    memory.event(pid, "generation", f"{kind} v{number} stored ({len(rec)} file(s))", {"version": vid, "stage": stage, "provider": provider})
    return version(vid)


def version(vid: str) -> dict | None:
    v = P.q1("SELECT * FROM asset_versions WHERE id=?", (vid,))
    if v:
        v["approved"] = bool(v["approved"])
        v["group"] = GROUP.get(v["kind"])
    return v


def versions(pid: str, kind: str | None = None, group: str | None = None) -> list[dict]:
    rows = P.q("SELECT * FROM asset_versions WHERE project_id=?" + (" AND kind=?" if kind else "") + " ORDER BY created, number",
               (pid, kind) if kind else (pid,))
    out = []
    for v in rows:
        v["approved"] = bool(v["approved"])
        v["group"] = GROUP.get(v["kind"])
        if group is None or v["group"] == group:
            out.append(v)
    return out


def set_version(vid: str, **kw):
    cols = {k: (P.dumps(v) if k in ("inputs", "files", "settings") else (int(v) if k == "approved" else v)) for k, v in kw.items()}
    with P.tx() as c:
        c.execute(f"UPDATE asset_versions SET {', '.join(f'{k}=?' for k in cols)}, updated=? WHERE id=?", (*cols.values(), P.now(), vid))


def file_path(v: dict, role: str | None = None) -> Path | None:
    """The absolute path of the version's first file with this role (or its first file)."""
    for f in v.get("files") or []:
        if role is None or f["role"] == role:
            return P.project_dir(v["project_id"]) / f["path"]
    return None


def intact(v: dict) -> bool:
    """Every file still exists with the hash recorded when it was stored."""
    for f in v.get("files") or []:
        p = P.project_dir(v["project_id"]) / f["path"]
        if not p.is_file() or sha256_file(p) != f["sha256"]:
            return False
    return True


def current(pid: str, group: str) -> dict | None:
    vid = ((memory.get(pid) or {}).get("state") or {}).get("pipeline_current", {}).get(group)
    return version(vid) if vid else None


def newest(pid: str, group: str) -> dict | None:
    vs = versions(pid, group=group)
    return vs[-1] if vs else None


def lineage(vid: str) -> list[dict]:
    """The version and everything it was made from (parents and inputs), nearest first."""
    out, seen, todo = [], set(), [vid]
    while todo:
        v = version(todo.pop(0))
        if not v or v["id"] in seen:
            continue
        seen.add(v["id"])
        out.append(v)
        todo += [x for x in ([v["parent_id"]] if v.get("parent_id") else []) + list(v.get("inputs") or []) if x not in seen]
    return out


def approve(vid: str, note: str = "") -> dict:
    """Approve a version: it becomes its group's current version; dependants of the group's older versions become stale."""
    v = version(vid)
    if not v:
        raise KeyError("version not found")
    if v["stale"]:
        raise ValueError(f"{v['kind']} v{v['number']} is stale ({v['stale']}) and cannot be approved")
    set_version(vid, approved=True, status="approved")
    cur = memory.get(v["project_id"])["state"].get("pipeline_current", {})
    memory.update_state(v["project_id"], pipeline_current={**cur, v["group"]: vid})
    memory.event(v["project_id"], "approve", f"{v['kind']} v{v['number']} approved" + (f": {note}" if note else ""), {"version": vid})
    stale = invalidate(v["project_id"])
    return {"version": version(vid), "made_stale": stale}


def invalidate(pid: str) -> list[dict]:
    """Mark versions stale whose inputs are no longer their group's current version (or are stale themselves). Repeats until nothing
    changes, so staleness passes down the chain (geometry -> UVs -> textures)."""
    made = []
    changed = True
    while changed:
        changed = False
        for v in versions(pid):
            if v["stale"]:
                continue
            deps = DEPENDS.get(v["group"], ())
            for iid in v.get("inputs") or []:
                inp = version(iid)
                if not inp or inp["group"] not in deps:
                    continue
                cur = current(pid, inp["group"])
                reason = None
                if inp["stale"]:
                    reason = f"made from {inp['kind']} v{inp['number']}, which is stale"
                elif cur and cur["id"] != inp["id"]:
                    reason = f"made for {inp['kind']} v{inp['number']}; the current {inp['group']} is now {cur['kind']} v{cur['number']}"
                if reason:
                    set_version(v["id"], stale=reason)
                    memory.event(pid, "stage", f"{v['kind']} v{v['number']} is stale: {reason}", {"version": v["id"]})
                    made.append({"id": v["id"], "kind": v["kind"], "number": v["number"], "reason": reason})
                    changed = True
                    break
    return made


def resolve_inputs(pid: str, stage: str, explicit: list[str] | None = None) -> tuple[list[dict], list[str]]:
    """The versions a stage run works on, and every reason it cannot run yet. A needed group must have a current version that is
    approved, not stale and whose newest deterministic validation passed; a taken group needs any version."""
    st = STAGES[stage]
    vin, problems = [], []
    if explicit:
        for vid in explicit:
            v = version(vid)
            if not v or v["project_id"] != pid:
                problems.append(f"version {vid} is not part of this project")
                continue
            if v["kind"] == st.output and not v["stale"]:
                vin.append(v)          # editing this stage's own output (a parts or texture version before approval): no approval needed
                continue
            if v["group"] not in st.needs + st.takes:
                problems.append(f"{st.title} does not take a {v['kind']}")
                continue
            if v["group"] in st.needs:
                if not v["approved"]:
                    problems.append(f"{v['kind']} v{v['number']} is not approved")
                if v["stale"]:
                    problems.append(f"{v['kind']} v{v['number']} is stale: {v['stale']}")
            vin.append(v)
        return vin, problems
    for g in st.needs:
        cur = current(pid, g)
        if not cur:
            problems.append(f"no approved {g} yet")
        elif cur["stale"]:
            problems.append(f"the current {g} ({cur['kind']} v{cur['number']}) is stale: {cur['stale']}")
        elif not passed(cur["id"]):
            problems.append(f"the current {g} ({cur['kind']} v{cur['number']}) has no passed validation")
        else:
            vin.append(cur)
    for g in st.takes:
        nv = newest(pid, g)
        if not nv:
            problems.append(f"no {g} yet")
        else:
            vin.append(nv)
    sp = spec(pid) or {}
    for g in st.uses:
        cur = current(pid, g)
        if cur and not cur["stale"] and passed(cur["id"]):
            vin.append(cur)
        elif g == "texture" and (sp.get("texture") or "pbr") != "none":
            problems.append("the spec asks for textures: approve a texture set first (or override to export without)")
        elif g == "rig" and sp.get("rig"):
            problems.append("the spec asks for a rig: approve a rig first (or override to export without)")
    return vin, problems


# ------------------------------------------------------------------ stage runs
def create_run(pid: str, stage: str, *, provider: str, settings: dict | None = None, inputs: list[str] | None = None,
               retry_of: str | None = None, attempt: int = 1) -> dict:
    if stage not in STAGES:
        raise ValueError(f"unknown stage {stage}")
    rid = P.new_id()
    hist = [{"state": S.PENDING, "ts": P.now(), "note": "created" + (f" (retry of {retry_of}, attempt {attempt})" if retry_of else "")}]
    with P.tx() as c:
        c.execute("INSERT INTO stage_runs(id,project_id,stage,run_state,attempt,provider,settings,inputs,outputs,job_id,error,history,retry_of,"
                  "created,updated,finished) VALUES(?,?,?,?,?,?,?,?,'[]',NULL,'',?,?,?,?,NULL)",
                  (rid, pid, stage, S.PENDING, attempt, provider, P.dumps(settings or {}), P.dumps(inputs or []), P.dumps(hist), retry_of,
                   P.now(), P.now()))
    memory.event(pid, "stage", f"{STAGES[stage].title}: run {rid} created with {provider}", {"run": rid})
    return run(rid)


def _r(r: dict | None) -> dict | None:
    if r:
        r["state"] = r.pop("run_state")
        r["label"] = S.LABELS.get(r["state"], r["state"])
    return r


def run(rid: str) -> dict | None:
    return _r(P.q1("SELECT * FROM stage_runs WHERE id=?", (rid,)))


def runs(pid: str, stage: str | None = None) -> list[dict]:
    return [_r(r) for r in P.q("SELECT * FROM stage_runs WHERE project_id=?" + (" AND stage=?" if stage else "") + " ORDER BY created",
                               (pid, stage) if stage else (pid,))]


def runs_in(states_: set[str]) -> list[dict]:
    return [_r(r) for r in P.q(f"SELECT * FROM stage_runs WHERE run_state IN ({','.join('?' * len(states_))}) ORDER BY created",
                               tuple(states_))]


def run_for_job(job_id: str) -> dict | None:
    return _r(P.q1("SELECT * FROM stage_runs WHERE job_id=? ORDER BY created DESC", (job_id,)))


def set_run(rid: str, **kw):
    cols = {k: (P.dumps(v) if k in ("settings", "inputs", "outputs") else v) for k, v in kw.items()}
    with P.tx() as c:
        c.execute(f"UPDATE stage_runs SET {', '.join(f'{k}=?' for k in cols)}, updated=? WHERE id=?", (*cols.values(), P.now(), rid))


def transition(rid: str, new: str, note: str = "", **kw) -> dict:
    """Move a run to a new state (checked against the state machine), with the reason in its history and the project's events."""
    with P.tx() as c:
        row = c.execute("SELECT run_state, history, project_id, stage FROM stage_runs WHERE id=?", (rid,)).fetchone()
        if not row:
            raise KeyError("run not found")
        S.check(row["run_state"], new)
        hist = json.loads(row["history"] or "[]")
        hist.append({"state": new, "ts": P.now(), "note": note[:2000]})
        cols = {"run_state": new, "history": P.dumps(hist), **{k: (P.dumps(v) if k in ("settings", "inputs", "outputs") else v) for k, v in kw.items()}}
        if new in S.FINAL or new == S.WAITING:
            cols.setdefault("finished", P.now())
        c.execute(f"UPDATE stage_runs SET {', '.join(f'{k}=?' for k in cols)}, updated=? WHERE id=?", (*cols.values(), P.now(), rid))
    memory.event(row["project_id"], "error" if new in (S.FAILED, S.RETRY) else "stage",
                 f"{STAGES[row['stage']].title}: {S.LABELS[new]}" + (f": {note}" if note else ""), {"run": rid, "state": new})
    return run(rid)


# ------------------------------------------------------------------ validations
def add_validation(pid: str, *, version_id: str | None, run_id: str | None, kind: str, checks: list[dict], summary: str = "") -> dict:
    """checks: [{"name", "value", "limit", "passed": bool, "gate": bool (default True), "note"}]. Passed = every gate check passed."""
    passed = all(c.get("passed") for c in checks if c.get("gate", True))
    vid = P.new_id()
    with P.tx() as c:
        c.execute("INSERT INTO validations(id,project_id,version_id,run_id,kind,passed,checks,summary,created) VALUES(?,?,?,?,?,?,?,?,?)",
                  (vid, pid, version_id, run_id, kind, int(passed), P.dumps(checks), summary, P.now()))
    return validation(vid)


def validation(vid: str) -> dict | None:
    v = P.q1("SELECT * FROM validations WHERE id=?", (vid,))
    if v:
        v["passed"] = bool(v["passed"])
    return v


def validations(version_id: str) -> list[dict]:
    rows = P.q("SELECT * FROM validations WHERE version_id=? ORDER BY created", (version_id,))
    for v in rows:
        v["passed"] = bool(v["passed"])
    return rows


def passed(version_id: str) -> bool:
    """The newest deterministic validation of this version passed (an AI or user note never certifies geometry)."""
    vs = [v for v in validations(version_id) if v["kind"] == "deterministic"]
    return bool(vs) and vs[-1]["passed"]
