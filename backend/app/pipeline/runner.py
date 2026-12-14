"""Stage runner: runs one stage of one asset project through the state machine (states.py), with its gate, provider, validation,
approval and retry. Every step is written to projects.db as it happens, so a run survives a restart:

- a run waiting for a God's Eye job is completed when the job ends (jobs.ON_FINISH), or at the next start-up from the job's record;
- a run that was working inside the backend when it stopped becomes FAILED -> RETRY_REQUIRED, never silently "done".
"""
from __future__ import annotations

import asyncio
import json
import time

from .. import db, jobs
from ..projectmemory import memory
from . import providers, states as S, store, validators
from .stages import STAGES

AUTO_SUMMARY = True       # after a run, Demon writes a short summary of it (best effort; tests switch it off)


def _ctx(r: dict, inputs: list[dict] | None = None) -> providers.RunContext:
    p = store.project(r["project_id"])
    vin = inputs if inputs is not None else [store.version(i) for i in r.get("inputs") or []]
    return providers.RunContext(project=p, spec=p["spec"] or {}, run=r, inputs=[v for v in vin if v], settings=r.get("settings") or {})


async def start(pid: str, stage: str, *, provider: str | None = None, inputs: list[str] | None = None, settings: dict | None = None,
                override: bool = False, retry_of: str | None = None, attempt: int = 1) -> dict:
    if stage not in STAGES:
        raise KeyError(f"unknown stage {stage}")
    if not store.project(pid):
        raise KeyError("asset project not found")
    prov = providers.get(stage, provider)
    vin, problems = store.resolve_inputs(pid, stage, inputs)
    r = store.create_run(pid, stage, provider=prov.key, settings=settings, inputs=[v["id"] for v in vin], retry_of=retry_of, attempt=attempt)
    if problems and not override:
        return store.transition(r["id"], S.BLOCKED, "; ".join(problems))
    av = prov.available()
    if not av["ok"]:
        return store.transition(r["id"], S.BLOCKED, f"{prov.title} cannot run: {av['reason']} (no other provider is used without your choice)")
    note = f"provider {prov.key}" + (f"; gate overridden by the user: {'; '.join(problems)}" if problems else "")
    r = store.transition(r["id"], S.RUNNING, note)
    ctx = _ctx(r, vin)
    try:
        res = await prov.run(ctx)
    except Exception as e:  # noqa
        return _fail(r["id"], f"{type(e).__name__}: {e}")
    if res.job_id:
        store.set_run(r["id"], job_id=res.job_id)
        memory.event(pid, "stage", f"{STAGES[stage].title}: job {res.job_id} queued" + (f" ({res.note})" if res.note else ""), {"run": r["id"]})
        job = jobs._jobs.get(res.job_id) or db.get_job(res.job_id)
        if job and job.get("status") in ("done", "error", "cancelled"):   # the job ended before the hook could see this run
            await complete_from_job(r["id"], job)
        return store.run(r["id"])
    return await finish(r["id"], res, ctx)


def _fail(rid: str, error: str) -> dict:
    r = store.run(rid)
    if r["state"] in (S.RUNNING, S.VALIDATING):
        store.transition(rid, S.FAILED, error, error=error[:4000])
    return store.transition(rid, S.RETRY, "retry the stage when the cause is fixed")


async def validate_version(v: dict, spec: dict, run_id: str | None) -> dict:
    if v["kind"] == "reference":
        checks = validators.reference_checks(v)
        summary = ""
    elif v["group"] == "geometry":
        rep = await validators.inspect(store.file_path(v, "mesh"))
        checks = [validators.chk("files unchanged since stored (SHA-256)", store.intact(v), "all match", store.intact(v))]
        checks += validators.mesh_checks(rep, spec.get("target") or "general")
        if v["kind"] == "parts":
            checks += validators.parts_checks((v.get("settings") or {}).get("segment") or {})
        if v["kind"] == "retopo_mesh":
            checks += validators.retopo_checks((v.get("settings") or {}).get("retopo") or {})
        if v["kind"] == "optimised_mesh":
            # measured against its input: both ways on the surface, and the same inspection before and after
            before = validators.last_report(v["parent_id"]) if v.get("parent_id") else None
            if v.get("parent_id") and before is None:
                pv = store.version(v["parent_id"])
                before = await validators.inspect(store.file_path(pv, "mesh")) if pv else None
            checks += validators.optimise_checks((v.get("settings") or {}).get("optimise") or {}, before, rep)
        if v["kind"] == "repaired_mesh" and v.get("parent_id"):
            # measured against its input: a repair that made anything worse never becomes current (the input stays: the rollback)
            before = validators.last_report(v["parent_id"]) or await validators.inspect(store.file_path(store.version(v["parent_id"]), "mesh"))
            checks += validators.repair_checks(before, rep, (v.get("settings") or {}).get("repair") or {})
        summary = json.dumps(rep)
    elif v["kind"] == "texture_set":
        checks = [validators.chk("files unchanged since stored (SHA-256)", store.intact(v), "all match", store.intact(v))]
        checks += validators.texture_checks((v.get("settings") or {}).get("texture") or {})
        summary = ""
    elif v["kind"] == "rig":
        checks = [validators.chk("files unchanged since stored (SHA-256)", store.intact(v), "all match", store.intact(v))]
        checks += validators.rig_checks((v.get("settings") or {}).get("rig") or {})
        summary = ""
    elif v["kind"] == "animation":
        checks = [validators.chk("files unchanged since stored (SHA-256)", store.intact(v), "all match", store.intact(v))]
        checks += validators.animation_checks((v.get("settings") or {}).get("animation") or {})
        summary = ""
    elif v["kind"] == "export":
        checks = [validators.chk("files unchanged since stored (SHA-256)", store.intact(v), "all match", store.intact(v))]
        checks += validators.export_checks((v.get("settings") or {}).get("export") or {})
        summary = ""
    elif v["kind"] == "uv":
        checks = [validators.chk("files unchanged since stored (SHA-256)", store.intact(v), "all match", store.intact(v))]
        checks += validators.uv_checks((v.get("settings") or {}).get("uv") or {})
        summary = ""
    else:
        checks = [validators.chk("files unchanged since stored (SHA-256)", store.intact(v), "all match", store.intact(v))]
        summary = ""
    return store.add_validation(v["project_id"], version_id=v["id"], run_id=run_id, kind="deterministic", checks=checks, summary=summary)


async def finish(rid: str, res: providers.Result, ctx: providers.RunContext | None = None) -> dict:
    """The provider's output exists: store it as versions, validate them, and move the run on."""
    r = store.run(rid)
    ctx = ctx or _ctx(r)
    try:
        store.transition(rid, S.VALIDATING, "output received; measuring it")
    except S.TransitionError:
        return store.run(rid)          # another path (job hook or start-up recovery) is already finishing this run
    try:
        if res.report is not None:
            v = ctx.inputs[0]
            checks = validators.mesh_checks(res.report, ctx.spec.get("target") or "general")
            vals = [store.add_validation(r["project_id"], version_id=v["id"], run_id=rid, kind="deterministic", checks=checks,
                                         summary=json.dumps(res.report))]
            made = []
        else:
            made, vals = [], []
            for o in res.outputs:
                v = store.add_version(r["project_id"], r["stage"], o.kind, o.files, parent_id=o.parent_id, inputs=[i["id"] for i in ctx.inputs],
                                      provider=r["provider"], model=o.model, settings=o.settings, prompt=o.prompt, run_id=rid, summary=o.summary)
                made.append(v)
                vals.append(await validate_version(v, ctx.spec, rid))
        store.set_run(rid, outputs=[v["id"] for v in made])
    except Exception as e:  # noqa
        return _fail(rid, f"{type(e).__name__}: {e}")
    failed = [f"{c['name']}: {c['value']} (limit {c['limit']})" for val in vals for c in val["checks"] if c.get("gate", True) and not c["passed"]]
    for v in made:
        store.set_version(v["id"], status="failed_validation" if failed else "validated")
    if failed:
        store.transition(rid, S.FAILED, "validation failed: " + "; ".join(failed), error="validation failed: " + "; ".join(failed))
        rolled = any(v["kind"] == "repaired_mesh" for v in made)
        out = store.transition(rid, S.RETRY, "the repair is not better than its input, so the input stays the current mesh (nothing was "
                                             "replaced); try other repair options" if rolled else
                               "the outputs are kept as failed versions; change the input or settings and retry")
    else:
        n = sum(len(v["checks"]) for v in vals)
        if made:
            store.transition(rid, S.PASSED, f"{n} checks measured, every gate passed")
            out = store.transition(rid, S.WAITING, "waiting for your approval")
        else:   # a report about its input (inspection): nothing to approve, so the run ends at PASSED
            out = store.transition(rid, S.PASSED, f"{n} checks measured, every gate passed; recorded on the inspected version",
                                   finished=time.time())
    if AUTO_SUMMARY and made:
        from . import context
        asyncio.get_running_loop().create_task(context.summarise_run(rid))
    return out


async def complete_from_job(rid: str, job: dict) -> dict:
    r = store.run(rid)
    if not r or r["state"] != S.RUNNING:
        return r
    if job.get("status") != "done":
        return _fail(rid, f"job {job['id']} {job.get('status')}: {job.get('error') or 'no error text'}")
    ctx = _ctx(r)
    try:
        res = await providers.get(r["stage"], r["provider"]).collect(ctx, job)
    except Exception as e:  # noqa
        return _fail(rid, f"{type(e).__name__}: {e}")
    return await finish(rid, res, ctx)


def on_job_finish(job: dict):
    """jobs.ON_FINISH hook: a pipeline run waiting for this job continues."""
    r = store.run_for_job(job["id"])
    if r and r["state"] == S.RUNNING:
        asyncio.get_running_loop().create_task(complete_from_job(r["id"], dict(job)))


if on_job_finish not in jobs.ON_FINISH:
    jobs.ON_FINISH.append(on_job_finish)


async def recover() -> list[dict]:
    """At start-up (after jobs.interrupt_stale): settle every run the last stop left open."""
    done = []
    for r in store.runs_in(S.ACTIVE):
        if r["state"] == S.PENDING:
            done.append(store.transition(r["id"], S.BLOCKED, "God's Eye stopped before this run started; start it again"))
            continue
        if r["state"] == S.RUNNING and r.get("job_id"):
            job = db.get_job(r["job_id"])
            if job and job.get("status") in ("queued", "running"):
                continue                                   # still in the queue of this process
            done.append(await complete_from_job(r["id"], job or {"id": r["job_id"], "status": "missing", "error": "the job record is gone"}))
            continue
        if r["state"] == S.VALIDATING and r.get("outputs"):
            ctx = _ctx(r)
            vals = [await validate_version(store.version(v), ctx.spec, r["id"]) for v in r["outputs"]]
            failed = [c["name"] for val in vals for c in val["checks"] if c.get("gate", True) and not c["passed"]]
            if failed:
                store.transition(r["id"], S.FAILED, "validation failed after a restart: " + "; ".join(failed))
                done.append(store.transition(r["id"], S.RETRY, "retry the stage"))
            else:
                store.transition(r["id"], S.PASSED, "validated again after a restart")
                done.append(store.transition(r["id"], S.WAITING, "waiting for your approval"))
            continue
        done.append(_fail(r["id"], "God's Eye restarted while this run was working inside the backend"))
    return done


def approve(version_id: str, note: str = "") -> dict:
    v = store.version(version_id)
    if not v:
        raise KeyError("version not found")
    if not store.passed(version_id):
        raise ValueError(f"{v['kind']} v{v['number']} has no passed deterministic validation, so it cannot be approved")
    res = store.approve(version_id, note)
    r = store.run(v["run_id"]) if v.get("run_id") else None
    if r and r["state"] == S.WAITING and all((store.version(o) or {}).get("approved") for o in r.get("outputs") or []):
        store.transition(r["id"], S.APPROVED, note or "approved by the user")
    return res


def reject(version_id: str, note: str = "") -> dict:
    v = store.version(version_id)
    if not v:
        raise KeyError("version not found")
    store.set_version(version_id, status="rejected")
    r = store.run(v["run_id"]) if v.get("run_id") else None
    if r and r["state"] == S.WAITING:
        store.transition(r["id"], S.REJECTED, note or "rejected by the user")
    return store.version(version_id)


async def retry(rid: str) -> dict:
    old = store.run(rid)
    if not old:
        raise KeyError("run not found")
    if old["state"] not in (S.RETRY, S.BLOCKED, S.REJECTED):
        raise ValueError(f"only a failed, blocked or rejected run can be retried (this one is {S.LABELS[old['state']]})")
    settings = {k: v for k, v in (old.get("settings") or {}).items() if k != "_retry_job"}
    if old.get("job_id") and old["state"] == S.RETRY:
        settings["_retry_job"] = old["job_id"]           # a job-based provider continues from the job's checkpoint
    return await start(old["project_id"], old["stage"], provider=old["provider"], settings=settings, retry_of=rid,
                       attempt=int(old.get("attempt") or 1) + 1)
