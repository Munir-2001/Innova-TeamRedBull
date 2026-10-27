"""Single worker process: polls the job queue and runs handlers.

Phase 0 registers no real jobs yet (`noop` only); import/engine handlers arrive in later phases.
"""

import logging
import signal
import time
from types import FrameType
from typing import Any

from innova_agent import jobs
from innova_agent.config import get_settings
from innova_agent.db import session_scope

log = logging.getLogger(__name__)


def _noop(params: dict[str, Any]) -> dict[str, Any]:
    return {"echo": params}


HANDLERS: dict[str, jobs.JobHandler] = {"noop": _noop}


def run_once() -> bool:
    """Claim and run at most one job. Returns True if a job was processed."""
    with session_scope() as session:
        job = jobs.claim_next(session)
        if job is None:
            return False
        job_id, kind, params = job.id, job.kind, dict(job.params)
    outcome = jobs.execute(kind, params, HANDLERS)
    with session_scope() as session:
        jobs.record(session, job_id, outcome)
    log.info(
        "job finished",
        extra={
            "job_id": job_id,
            "kind": kind,
            "status": outcome.status.value,
            "duration_ms": outcome.duration_ms,
        },
    )
    return True


def run_forever() -> None:
    stopping = False

    def _stop(signum: int, _frame: FrameType | None) -> None:
        nonlocal stopping
        log.info("worker stopping", extra={"signal": signum})
        stopping = True

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    interval = get_settings().worker_poll_interval_s
    with session_scope() as session:
        requeued = jobs.requeue_interrupted(session)
    log.info("worker started", extra={"requeued_jobs": requeued})
    while not stopping:
        try:
            processed = run_once()
        except Exception:
            log.exception("worker loop error")
            processed = False
        if not processed:
            time.sleep(interval)
