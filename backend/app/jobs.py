"""Postgres-backed background jobs with progress, retries and readable errors.

The worker claims jobs with SELECT ... FOR UPDATE SKIP LOCKED so several
workers can run safely. Handlers must be idempotent: re-running a job on the
same input upserts by natural keys and never duplicates rows.
"""
from __future__ import annotations

import logging
import time
import traceback

from sqlalchemy import select

from . import config
from .db import SessionLocal
from .models import Job

log = logging.getLogger("jobs")
HANDLERS = {}


def handler(kind):
    def deco(fn):
        HANDLERS[kind] = fn
        return fn
    return deco


def enqueue(db, company_id, kind, payload, project_id=None) -> Job:
    job = Job(company_id=company_id, project_id=project_id, kind=kind, payload=payload,
              max_attempts=config.JOB_MAX_ATTEMPTS)
    db.add(job)
    db.flush()
    return job


class Progress:
    def __init__(self, job_id):
        self.job_id = job_id

    def __call__(self, pct: int, message: str):
        with SessionLocal() as s:
            j = s.get(Job, self.job_id)
            j.progress, j.message = int(pct), message
            s.commit()


class UserFacingError(Exception):
    """An error whose message is safe and useful to show an estimator."""


def run_one() -> bool:
    from . import worker_handlers  # noqa: F401  (registers handlers)
    with SessionLocal() as s:
        job = s.execute(
            select(Job).where(Job.status == "queued").order_by(Job.created_at).limit(1).with_for_update(skip_locked=True)
        ).scalar_one_or_none()
        if not job:
            return False
        job.status, job.attempts, job.message = "running", job.attempts + 1, "Starting"
        s.commit()
        job_id, kind, payload = job.id, job.kind, dict(job.payload)
    try:
        HANDLERS[kind](job_id, payload, Progress(job_id))
        with SessionLocal() as s:
            j = s.get(Job, job_id)
            j.status, j.progress = "succeeded", 100
            if j.message in ("Starting", ""):
                j.message = "Done"
            s.commit()
    except Exception as e:  # noqa: BLE001
        log.exception("job %s failed", job_id)
        with SessionLocal() as s:
            j = s.get(Job, job_id)
            friendly = str(e) if isinstance(e, UserFacingError) else f"{type(e).__name__}: {e}"
            j.error = traceback.format_exc()[-4000:]
            if j.attempts < j.max_attempts and not isinstance(e, UserFacingError):
                j.status, j.message = "queued", f"Attempt {j.attempts} failed ({friendly}); retrying"
            else:
                j.status, j.message = "failed", friendly
            s.commit()
    return True


def run_pending(limit=100):
    n = 0
    while n < limit and run_one():
        n += 1
    return n


def recover_interrupted() -> int:
    """Jobs left 'running' by a worker that was stopped (window closed, laptop
    slept, crash) go back to the queue. Handlers are idempotent, so re-running
    is safe."""
    with SessionLocal() as s:
        stuck = s.execute(select(Job).where(Job.status == "running")).scalars().all()
        for j in stuck:
            j.status, j.progress, j.message = "queued", 0, "Resumed after the app was closed during processing"
            j.attempts = max(0, j.attempts - 1)
        s.commit()
        return len(stuck)


def main():
    logging.basicConfig(level=logging.INFO)
    n = recover_interrupted()
    log.info("worker started (%d interrupted jobs resumed)", n)
    while True:
        if not run_one():
            time.sleep(1.0)


if __name__ == "__main__":
    main()
