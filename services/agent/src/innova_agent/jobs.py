"""Postgres-backed job queue for a single worker.

Lifecycle, each step in its own short transaction so no lock or connection is held
while a job runs and `running` is visible to the API:
  claim_next (queued -> running, commit) -> execute (no DB) -> record (-> succeeded/failed).
Jobs left `running` by a crashed worker are re-queued on worker start (`requeue_interrupted`);
handlers must therefore be idempotent.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from innova_agent.models import Job, JobStatus

JobHandler = Callable[[dict[str, Any]], dict[str, Any]]
MAX_ERROR_LENGTH = 2000


@dataclass(frozen=True)
class Outcome:
    status: JobStatus
    duration_ms: int
    result: dict[str, Any] | None = None
    error: str | None = None


def enqueue(session: Session, kind: str, params: dict[str, Any] | None = None) -> Job:
    job = Job(kind=kind, params=dict(params or {}), status=JobStatus.QUEUED)
    session.add(job)
    session.flush()
    return job


def claim_next(session: Session) -> Job | None:
    job = session.scalar(
        select(Job)
        .where(Job.status == JobStatus.QUEUED)
        .order_by(Job.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if job is None:
        return None
    job.status = JobStatus.RUNNING
    job.started_at = datetime.now(UTC)
    session.flush()
    return job


def execute(kind: str, params: dict[str, Any], handlers: dict[str, JobHandler]) -> Outcome:
    """Run a handler outside any transaction. Never raises for handler errors."""
    started = time.monotonic()
    handler = handlers.get(kind)
    try:
        if handler is None:
            raise LookupError(f"no handler for job kind '{kind}'")
        result = handler(dict(params))
        status, error = JobStatus.SUCCEEDED, None
    except Exception as exc:  # noqa: BLE001 - the job table is where failures are reported
        result, status = None, JobStatus.FAILED
        error = f"{type(exc).__name__}: {exc}"[:MAX_ERROR_LENGTH]
    return Outcome(status, int((time.monotonic() - started) * 1000), result, error)


def record(session: Session, job_id: int, outcome: Outcome) -> Job:
    job = session.get(Job, job_id)
    if job is None:
        raise LookupError(f"job {job_id} not found")
    job.status = outcome.status
    job.result = outcome.result
    job.error = outcome.error
    job.duration_ms = outcome.duration_ms
    job.finished_at = datetime.now(UTC)
    session.flush()
    return job


def requeue_interrupted(session: Session) -> int:
    """Single-worker design: anything `running` when the worker starts was interrupted."""
    result = session.execute(
        update(Job)
        .where(Job.status == JobStatus.RUNNING)
        .values(status=JobStatus.QUEUED, started_at=None)
    )
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


def last_succeeded(session: Session, kind: str) -> Job | None:
    return session.scalar(
        select(Job)
        .where(Job.kind == kind, Job.status == JobStatus.SUCCEEDED)
        .order_by(Job.finished_at.desc())
        .limit(1)
    )
