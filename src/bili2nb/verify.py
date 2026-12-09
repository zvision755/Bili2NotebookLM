"""`bili2nb verify <job_id>`: read-only check of what the cloud notebook REALLY holds for a saved job.

One read of the source list (no write, nothing uploaded or renamed). The job's recorded source ids are compared
with the notebook: every recorded source must exist and not be in ERROR; sources still processing are reported as
not ready. Sources in the notebook that the job did not record (for example files added by hand afterwards) are
listed as `unrecorded` and never counted as a problem."""

from __future__ import annotations

from collections.abc import Callable

from bili2nb.errors import Bili2nbError
from bili2nb.i18n import t
from bili2nb.jobs.db import Job
from bili2nb.notebook.adapter import notebook_url
from bili2nb.retry import with_backoff


def _expected(job: Job) -> list[dict]:
    if job.parts:
        return [{"key": i["key"], "title": i["title"], "source_id": i.get("source_id")}
                for i in (job.plan or {}).get("items", [])]
    # A single-part job must hold EVERY source it is supposed to have, not just the ones it recorded: an upload that
    # stopped after the audio has to show up as "missing", never as a clean bill of health.
    return [{"key": k, "title": k, "source_id": job.sources.get(k)} for k in job.source_kinds()]


def verify_job(job: Job, adapter, *, log: Callable[[str], None] = lambda m: None) -> dict:
    """Returns the report; raises nothing for a mismatch (the caller maps `ok` to an exit code)."""
    if not job.notebook_id:
        raise Bili2nbError("NOTEBOOK_CREATE_FAILED", t(f"任务 {job.job_id} 还没有创建笔记本，没有云端结果可核对。",
                                                          f"Job {job.job_id} has no notebook yet; there is nothing in the cloud to verify."),
                           extra={"job_id": job.job_id})
    have = {s.id: s for s in with_backoff(lambda: adapter.list_sources(job.notebook_id), "verify sources", log=log)}
    rows, missing, not_ready, errored = [], [], [], []
    recorded = set()
    for e in _expected(job):
        sid = e["source_id"]
        src = have.get(sid) if sid else None
        state = "missing" if src is None else ("error" if src.status == "ERROR" else
                                               "ready" if src.status == "READY" else "not_ready")
        if sid:
            recorded.add(sid)
        {"missing": missing, "error": errored, "not_ready": not_ready}.get(state, []).append(e["title"])
        rows.append({"key": e["key"], "title": e["title"], "source_id": sid, "state": state,
                     "cloud_status": src.status if src else None})
    unrecorded = [{"source_id": s.id, "title": s.title, "cloud_status": s.status}
                  for sid, s in have.items() if sid not in recorded]
    return {
        "status": "ok" if rows and not (missing or errored or not_ready) else "mismatch",
        "job_id": job.job_id, "job_status": job.status, "notebook_id": job.notebook_id,
        "notebook_url": notebook_url(job.notebook_id),
        "expected_sources": len(rows), "ready_sources": sum(1 for r in rows if r["state"] == "ready"),
        "missing": missing, "error": errored, "not_ready": not_ready,
        "sources": rows, "unrecorded": unrecorded,
    }
