"""Job queue and worker (needs Postgres)."""

from typing import Any

import pytest
from sqlalchemy import text

from innova_agent import jobs, worker
from innova_agent.db import get_engine, session_scope
from innova_agent.models import Job, JobStatus

pytestmark = pytest.mark.db


def _status(job_id: int) -> str:
    """Read status through a separate connection, i.e. what the API would see."""
    with get_engine().connect() as conn:
        return str(
            conn.execute(text("SELECT status FROM jobs WHERE id=:i"), {"i": job_id}).scalar()
        )


def test_claim_is_committed_before_the_handler_runs(
    clean_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    with session_scope() as s:
        job_id = jobs.enqueue(s, "probe").id
    seen: list[str] = []

    def probe(_params: dict[str, Any]) -> dict[str, Any]:
        seen.append(_status(job_id))
        return {}

    monkeypatch.setitem(worker.HANDLERS, "probe", probe)
    assert worker.run_once() is True
    assert seen == ["running"]
    assert _status(job_id) == "succeeded"


def test_jobs_run_in_order_and_record_duration(clean_db: str) -> None:
    with session_scope() as s:
        first = jobs.enqueue(s, "noop", {"n": 1}).id
        second = jobs.enqueue(s, "noop", {"n": 2}).id
    assert worker.run_once() is True
    with session_scope() as s:
        done = s.get(Job, first)
        assert done is not None and done.status is JobStatus.SUCCEEDED
        assert done.result == {"echo": {"n": 1}}
        assert done.duration_ms is not None and done.finished_at is not None
        pending = s.get(Job, second)
        assert pending is not None and pending.status is JobStatus.QUEUED


def test_failed_handler_is_recorded_not_raised() -> None:
    def boom(_params: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError("exploded")

    outcome = jobs.execute("boom", {}, {"boom": boom})
    assert outcome.status is JobStatus.FAILED and outcome.error == "RuntimeError: exploded"
    assert outcome.result is None


def test_unknown_kind_fails_cleanly() -> None:
    outcome = jobs.execute("mystery", {}, {})
    assert outcome.status is JobStatus.FAILED and "no handler" in (outcome.error or "")


def test_record_unknown_job_raises(clean_db: str) -> None:
    with session_scope() as s, pytest.raises(LookupError):
        jobs.record(s, 999_999, jobs.execute("noop", {}, worker.HANDLERS))


def test_claim_skips_rows_locked_by_another_worker(clean_db: str) -> None:
    with session_scope() as s:
        jobs.enqueue(s, "noop")
    with session_scope() as holder:
        assert jobs.claim_next(holder) is not None
        with session_scope() as other:
            assert jobs.claim_next(other) is None


def test_interrupted_running_jobs_are_requeued(clean_db: str) -> None:
    with session_scope() as s:
        job_id = jobs.enqueue(s, "noop").id
    with session_scope() as s:
        jobs.claim_next(s)
    assert _status(job_id) == "running"
    with session_scope() as s:
        assert jobs.requeue_interrupted(s) == 1
    assert _status(job_id) == "queued"
    assert worker.run_once() is True and _status(job_id) == "succeeded"


def test_worker_run_once_idle(clean_db: str) -> None:
    assert worker.run_once() is False
