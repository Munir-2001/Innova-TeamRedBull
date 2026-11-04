"""The `jobs` table, read by /health for the last successful import.

The v1 single-worker queue (claim / execute / record / requeue) was removed on 3 Nov 2026: it only
ever ran a `noop` handler. The table and its model stay (migration 0001) so /health keeps its shape.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from innova_agent.models import Job, JobStatus


def last_succeeded(session: Session, kind: str) -> Job | None:
    return session.scalar(
        select(Job)
        .where(Job.kind == kind, Job.status == JobStatus.SUCCEEDED)
        .order_by(Job.finished_at.desc())
        .limit(1)
    )
