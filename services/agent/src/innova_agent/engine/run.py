"""`innova-agent replay --as-of`: run the engine for one date and persist its candidates.

Candidates come from the same rules and guards as the screens; the guards also see the
follow-ups already in Postgres (open ones block the line and thread; sent ones count toward the
weekly cap). Inserts are idempotent: the partial unique index allows one open follow-up per line.
Nothing is sent here — drafts wait for a planner's approval (Phase 3).
"""

import logging
from dataclasses import dataclass
from datetime import date

from sqlalchemy import text
from sqlalchemy.orm import Session

from innova_agent import audit, db
from innova_agent.drafting import compose
from innova_agent.engine import guards, priority
from innova_agent.llm.provider import FakeProvider, LLMProvider
from innova_agent.readmodel import followups as fu
from innova_agent.readmodel.service import ReadService
from innova_agent.workdays import add_working_days

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class EngineRun:
    as_of: date
    candidates: int
    created: int


def _history(session: Session, service: ReadService, as_of: date) -> guards.History:
    open_rows = session.execute(
        text("SELECT key, thread_id FROM follow_up WHERE status IN ('to_approve', 'approved')")
    ).all()
    start = add_working_days(as_of, -guards.WEEK_WD)
    # Pending follow-ups count toward the weekly cap as well as sent ones, so a rerun cannot
    # hand a blocked line's slot to another line of the same supplier.
    sent_rows = session.execute(
        text(
            "SELECT supplier, as_of FROM follow_up "
            "WHERE status IN ('to_approve', 'approved', 'sent') "
            "AND as_of BETWEEN :start AND :as_of"
        ),
        {"start": start, "as_of": as_of},
    ).all()
    chasers = service.store.chasers(start, as_of)
    return guards.History(
        open_keys=frozenset(r.key for r in open_rows),
        open_threads=frozenset(r.thread_id for r in open_rows if r.thread_id),
        sent=tuple((r.supplier, r.as_of) for r in sent_rows)
        + tuple((c["supplier"], c["sent_on"]) for c in chasers),
    )


def run_engine(
    service: ReadService, as_of: date, actor: str, provider: LLMProvider | None = None
) -> EngineRun:
    """Drafts are reworded by `provider` (fake by default) and kept only if the facts check
    passes; otherwise the plain template is stored."""
    llm = provider or FakeProvider()
    sources: dict[str, int] = {"llm": 0, "template": 0}
    views = service.open_views(as_of)
    found = [c for v in views if (c := fu.evaluate(v, service.cfg)) is not None]
    created = 0
    with db.session_scope() as session:
        decision = guards.apply(found, _history(session, service, as_of), service.cfg, as_of)
        for c in decision.kept:
            view = c.view
            language = fu.language_for(view.facts.supplier_group)
            draft = compose(view, c.trigger, language, llm)
            subject, body = draft.subject, draft.body
            result = session.execute(
                text(
                    "INSERT INTO follow_up (key, supplier, trigger, stage, label, fired_on, as_of, "
                    "priority, thread_id, language, subject, body) VALUES (:key, :supplier, "
                    ":trigger, :stage, :label, :fired_on, :as_of, :priority, :thread, :lang, "
                    ":subject, :body) ON CONFLICT (key) WHERE status IN ('to_approve', 'approved') "
                    "DO NOTHING"
                ),
                {
                    "key": view.facts.key,
                    "supplier": view.facts.supplier,
                    "trigger": c.trigger,
                    "stage": c.stage,
                    "label": c.label,
                    "fired_on": c.fired_on,
                    "as_of": as_of,
                    "priority": priority.score(view),
                    "thread": c.thread_id,
                    "lang": language,
                    "subject": subject,
                    "body": body,
                },
            )
            created += result.rowcount or 0  # type: ignore[attr-defined]
            sources[draft.source] += result.rowcount or 0  # type: ignore[attr-defined]
        audit.record(
            session, actor=actor, action="engine.run", entity_type="engine_run",
            entity_id=as_of.isoformat(),
            details={
                "candidates": len(found), "kept": len(decision.kept), "created": created,
                "drafts": sources, "provider": llm.model,
            },
        )  # fmt: skip
    log.info("engine run", extra={"as_of": as_of.isoformat(), "new_follow_ups": created})
    return EngineRun(as_of=as_of, candidates=len(found), created=created)
