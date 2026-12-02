"""ERP export runs in the `jobs` table (kind `erp_export`): start, execute, read the last one.

A run is one `jobs` row: queued when asked (button or schedule), running, then succeeded or
failed with the outcome in `result` (status, rows per table, unmapped tables, error class) and the
error class alone in `error`. One run at a time: a new one is refused while another is running
(a run left `running` for longer than STALE_AFTER, a crashed process, no longer blocks).
"""

import logging
import time
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from innova_agent.config import Settings
from innova_agent.connections import crypto, store
from innova_agent.connections.erp import ErpConfig
from innova_agent.connections.export_job import MapError, load_map, run_export
from innova_agent.db import session_scope
from innova_agent.models import Job, JobStatus
from steps.s01_email_in.raw_build import RawOptions

log = logging.getLogger(__name__)

KIND = "erp_export"
STALE_AFTER = timedelta(hours=6)


class RunRefused(RuntimeError):
    """A run cannot start (code in the message: busy, not_configured, no_connection)."""


def last_run(session: Session) -> Job | None:
    return session.scalar(
        select(Job).where(Job.kind == KIND).order_by(Job.created_at.desc(), Job.id.desc()).limit(1)
    )


def last_started(session: Session) -> Job | None:
    return session.scalar(
        select(Job)
        .where(Job.kind == KIND, Job.started_at.is_not(None))
        .order_by(Job.started_at.desc())
        .limit(1)
    )


def _busy(session: Session) -> bool:
    cutoff = store.now() - STALE_AFTER
    running = session.scalar(
        select(Job.id)
        .where(
            Job.kind == KIND,
            Job.status.in_((JobStatus.QUEUED, JobStatus.RUNNING)),
            Job.created_at >= cutoff,
        )
        .limit(1)
    )
    return running is not None


def queue(session: Session, settings: Settings, *, trigger: str, actor: str) -> Job:
    """A queued run, or RunRefused. The caller executes it (`execute`) after the commit."""
    if not crypto.configured(settings):
        raise RunRefused("not_configured")
    if store.get(session, "erp_db") is None:
        raise RunRefused("no_connection")
    if _busy(session):
        raise RunRefused("busy")
    job = Job(kind=KIND, params={"trigger": trigger}, status=JobStatus.QUEUED)
    session.add(job)
    session.flush()
    store.record(session, actor, "erp_db", "export_queued", outcome="queued", trigger=trigger)
    return job


def _run(config: dict[str, Any], password: str | None, settings: Settings) -> dict[str, Any]:
    try:
        outcome = run_export(
            ErpConfig.model_validate(config),
            password,
            load_map(settings.erp_export_map),
            export_root=settings.erp_export_root,
            now=store.now(),
            raw_options=RawOptions(
                production_account=settings.erp_production_account,
                company=settings.erp_company,
                stock_anchor=settings.erp_stock_anchor,
            ),
        )
    except MapError:
        return {"status": "failed", "error_class": "map_invalid"}
    except Exception as exc:  # noqa: BLE001 - a background run must end its job row
        # The class only: a driver or file error message can carry a host, a path or a value,
        # so it is neither stored nor logged (the job ends `failed` instead of staying running).
        log.error("erp export: unexpected %s", type(exc).__name__)
        return {"status": "failed", "error_class": f"unexpected.{type(exc).__name__}"[:80]}
    return outcome.as_result()


def execute(job_id: int, settings: Settings, *, actor: str) -> None:
    """Run the queued job: its own sessions, so the run's state is visible while it works."""
    started = time.monotonic()
    failure: str | None = None
    password: str | None = None
    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None or job.status != JobStatus.QUEUED:
            return
        job.status, job.started_at = JobStatus.RUNNING, store.now()
        row = store.get(session, "erp_db")
        config = dict(row.config) if row is not None else {}
        try:
            password = store.secrets_of(row, crypto.box_for(settings)).get("password")
        except (crypto.NotConfigured, crypto.SecretUnreadable) as exc:
            failure = type(exc).__name__
    if failure is None:
        result = _run(config, password, settings)
    else:
        result = {"status": "failed", "error_class": failure}
    ok = result.get("status") == "succeeded"
    counts: dict[str, int] = result.get("counts") or {}
    rows = sum(int(v) for v in counts.values())
    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            return
        job.status = JobStatus.SUCCEEDED if ok else JobStatus.FAILED
        job.finished_at = store.now()
        job.duration_ms = int((time.monotonic() - started) * 1000)
        job.result = result
        job.error = None if ok else str(result.get("error_class") or result.get("status"))
        store.record(
            session,
            actor,
            "erp_db",
            "export",
            outcome=result.get("status"),
            error_class=result.get("error_class"),
            trigger=(job.params or {}).get("trigger"),
            rows=rows,
        )
    log.info("erp export %s: status=%s rows=%d", job_id, result.get("status"), rows)
