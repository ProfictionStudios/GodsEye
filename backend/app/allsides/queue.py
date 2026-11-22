"""GenerationQueueManager: All Sides work runs through God's Eye's one job queue (jobs.py): one GPU job at a time, in order,
with progress, cancel, retry, pause / resume, and every job stored in the database (it shows in the Task Manager)."""
from .. import db, jobs

STAGES = {
    "generate": ["Parts list (Demon)", "Draw views (Davency)", "Check views (BiRefNet + Demon)"],
    "correct": ["Redraw one view (Davency)", "Check it (BiRefNet + Demon)"],
    "compare": ["Outlines (BiRefNet + 3D Engine)", "Compare six views"],
    "inventory": ["Parts list (Demon)"],
}


async def submit(pid: str, op: str, label: str, **params) -> dict:
    j = jobs.new_job("allsides", {"project": pid, "op": op, "prompt": label, "_stages": STAGES[op], **params})
    await jobs.enqueue(j)
    return j


def job(jid: str) -> dict | None:
    j = jobs._jobs.get(jid) or db.get_job(jid)
    if not j:
        return None
    pos = None
    if j.get("status") == "queued":
        q = [x for x in jobs._jobs.values() if x.get("status") == "queued"]
        q.sort(key=lambda x: x.get("created", 0))
        pos = next((i + 1 for i, x in enumerate(q) if x["id"] == jid), None)
    return {k: j.get(k) for k in ("id", "kind", "status", "progress", "message", "error", "stage", "stages", "created")} | {
        "op": (j.get("params") or {}).get("op"), "view": (j.get("params") or {}).get("view"), "position": pos}


def project_jobs(pid: str, limit: int = 30) -> list[dict]:
    live = [j for j in jobs._jobs.values() if (j.get("params") or {}).get("project") == pid and j["kind"] == "allsides"]
    ids = {j["id"] for j in live}
    stored = [j for j in db.list_jobs(300) if j.get("kind") == "allsides" and (j.get("params") or {}).get("project") == pid and j["id"] not in ids]
    out = [job(j["id"]) for j in sorted(live + stored, key=lambda x: x.get("created", 0), reverse=True)[:limit]]
    return [x for x in out if x]


def paused() -> bool:
    return bool(jobs.PAUSED["v"])
