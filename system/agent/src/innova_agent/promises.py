"""Confirmed promises in our database (`confirmed_promise`, migration 0008): the planner's and the
app's actions on an order confirmation, and the promises they leave per PO line.

The rules are `steps/s03_po_line/confirmed_promise.py` (`decide`); this module only reads the
newest action of a document, writes the rows a decision asks for and one audit row per write.
Append-only: an undo is a new action. Actions of a simulation carry its `sim_id` and are seen
only in it. One action per document at a time (a transaction-level advisory lock on its id),
so a double click cannot record twice. Audit rows hold names and counts, never a value.
Nothing is written to the ERP or Cyberplan and nothing is sent.
"""

import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from innova_agent import audit
from innova_agent.config import Settings
from innova_agent.models import ConfirmedPromise
from innova_agent.sim_mode import active_sim_id
from steps.s03_po_line.confirmations_store import result_from_json
from steps.s03_po_line.confirmed_promise import (
    DATE_KIND,
    Action,
    Decision,
    LastAction,
    PromiseLine,
    RecordedState,
    RecordSource,
    Section,
    decide,
    promise_lines,
    section_of,
)

ENTITY = "confirmation"  # the reply's audit rows use the same entity and id
AUTO_ACTOR = "auto-record"
AUDIT_ACTION: dict[RecordedState, str] = {
    "confirmed": "confirmation_recorded",
    "ignored": "confirmation_ignored",
    "undone": "confirmation_undone",
}
AUTO_AUDIT_ACTION = "confirmation_auto_recorded"
Row = dict[str, Any]


@dataclass(frozen=True)
class Recorded:
    """The newest action on one document and its rows (one per PO line when confirmed)."""

    action_id: str
    state: RecordedState
    source: RecordSource
    at: datetime
    reason: str | None
    rows: tuple[ConfirmedPromise, ...]

    @property
    def last(self) -> LastAction:
        return LastAction(self.state, self.source)


@dataclass(frozen=True)
class Applied:
    decision: Decision
    recorded: Recorded | None  # the document's newest action after the call
    entry_id: int | None  # the audit row, when something was written


def doc_id_of(row: Mapping[str, Any]) -> str:
    """The listed document's id: email id and document number."""
    return f"{row['email_id']}:{row['doc_index']}"


def _sim_filter(sim_id: str | None) -> Any:
    column = ConfirmedPromise.sim_id
    return column.is_(None) if sim_id is None else column == sim_id


def newest_actions(
    session: Session, sim_id: str | None, doc_ids: Collection[str] | None = None
) -> dict[str, Recorded]:
    """Per document, its newest action (by row id), seen in `sim_id` (None = outside one)."""
    query = select(ConfirmedPromise).where(_sim_filter(sim_id))
    if doc_ids is not None:
        if not doc_ids:
            return {}
        query = query.where(ConfirmedPromise.doc_id.in_(list(doc_ids)))
    by_doc: dict[str, list[ConfirmedPromise]] = {}
    for row in session.scalars(query.order_by(ConfirmedPromise.id)):
        by_doc.setdefault(row.doc_id, []).append(row)
    out: dict[str, Recorded] = {}
    for doc_id, rows in by_doc.items():
        newest = rows[-1]
        mine = tuple(r for r in rows if r.action_id == newest.action_id)
        out[doc_id] = Recorded(
            action_id=newest.action_id,
            state=newest.state,  # type: ignore[arg-type]  # the table's CHECK holds the values
            source=newest.source,  # type: ignore[arg-type]
            at=newest.created_at,
            reason=newest.reason,
            rows=tuple(r for r in mine if r.line_no is not None),
        )
    return out


def version(session: Session, sim_id: str | None) -> tuple[int, int]:
    """(rows, newest id) of the table as `sim_id` sees it: changes with every action."""
    found = session.execute(
        select(func.count(), func.coalesce(func.max(ConfirmedPromise.id), 0)).where(
            _sim_filter(sim_id)
        )
    ).one()
    return int(found[0]), int(found[1])


def current_promises(session: Session, sim_id: str | None) -> list[ConfirmedPromise]:
    """The PO-line rows of every document whose newest action is `confirmed`."""
    return [
        row
        for recorded in newest_actions(session, sim_id).values()
        if recorded.state == "confirmed"
        for row in recorded.rows
    ]


def inputs_of(check: Mapping[str, Any]) -> tuple[Section | None, tuple[PromiseLine, ...]]:
    """The check's section and the promise lines its result holds."""
    return section_of(check), promise_lines(result_from_json(check.get("result_json")))


def _notes(check: Mapping[str, Any]) -> tuple[str, ...]:
    return tuple(n for n in str(check.get("notes") or "").split(",") if n)


def _rows(
    check: Mapping[str, Any],
    decision: Decision,
    lines: Sequence[PromiseLine],
    *,
    actor: str,
    reason: str | None,
    sim_id: str | None,
) -> list[ConfirmedPromise]:
    assert decision.state is not None and decision.source is not None
    base = {
        "action_id": str(uuid.uuid4()),
        "doc_id": doc_id_of(check),
        "email_id": str(check["email_id"]),
        "doc_index": int(check["doc_index"]),
        "sent_date": check["sent_date"],
        "state": decision.state,
        "source": decision.source,
        "reason": reason.strip() if reason and reason.strip() else None,
        "check_version": str(check["check_version"]),
        "reading_version": f"{check['model']}/{check['prompt_version']}",
        "actor": actor,
        "sim_id": sim_id,
    }
    if decision.state != "confirmed":
        return [ConfirmedPromise(**base)]
    return [
        ConfirmedPromise(
            **base,
            a=check.get("po_a"),
            s=check.get("po_s"),
            n=check.get("po_n"),
            r=str(p.line_no),
            line_no=p.line_no,
            confirmed_qty=p.confirmed_qty,
            confirmed_date=p.confirmed_date,
            date_kind=DATE_KIND if p.confirmed_date is not None else None,
            deliveries=p.deliveries,
        )
        for p in lines
        if p.confirmed_qty is not None or p.confirmed_date is not None
    ]


def apply(
    session: Session,
    check: Mapping[str, Any],
    action: Action,
    *,
    actor: str,
    settings: Settings,
    as_of: date,
    reason: str | None = None,
) -> Applied:
    """Decide `action` on the stored check's document and write what the decision asks for:
    the rows and one audit row (counts and names only). The caller commits."""
    doc_id = doc_id_of(check)
    sim_id = active_sim_id(settings)
    section, lines = inputs_of(check)
    if section is None:
        raise ValueError("not a confirmation")
    session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"cp:{doc_id}"})
    before = newest_actions(session, sim_id, [doc_id]).get(doc_id)
    decision = decide(
        action,
        section,
        before.last if before else None,
        lines,
        reason=reason,
        auto_on=settings.confirmations_auto_record,
        notes=_notes(check),
    )
    if decision.outcome != "write":
        return Applied(decision, before, None)
    rows = _rows(check, decision, lines, actor=actor, reason=reason, sim_id=sim_id)
    session.add_all(rows)
    session.flush()
    assert decision.state is not None
    details: dict[str, Any] = {
        "as_of": as_of.isoformat(),
        "section": section,
        "state": decision.state,
        "source": decision.source,
        "n_lines": sum(r.line_no is not None for r in rows),
        "n_dated": sum(r.confirmed_date is not None for r in rows),
        "has_reason": rows[0].reason is not None,
        "check_version": str(check["check_version"]),
    }
    if sim_id is not None:
        details["sim_id"] = sim_id
    entry = audit.record(
        session,
        actor=actor,
        action=AUTO_AUDIT_ACTION if decision.source == "auto" else AUDIT_ACTION[decision.state],
        entity_type=ENTITY,
        entity_id=doc_id,
        details=details,
    )
    after = newest_actions(session, sim_id, [doc_id]).get(doc_id)
    return Applied(decision, after, entry.id)


def auto_record(
    session: Session, checks: Sequence[Mapping[str, Any]], settings: Settings, as_of: date
) -> int:
    """Record every matched confirmation never acted on (`decide("auto_record")`); the number
    written. Idempotent: a document with any action, an undo included, is left alone."""
    if not settings.confirmations_auto_record:
        return 0
    matched = [c for c in checks if section_of(c) == "matched"]
    known = newest_actions(session, active_sim_id(settings), [doc_id_of(c) for c in matched])
    written = 0
    for check in matched:
        if doc_id_of(check) in known:
            continue
        done = apply(
            session, check, "auto_record", actor=AUTO_ACTOR, settings=settings, as_of=as_of
        )
        written += done.decision.outcome == "write"
    return written


def recorded_rows(recorded: Recorded | None) -> list[Row]:
    """The promise lines of a confirmed document, for the API (values, no actor)."""
    if recorded is None or recorded.state != "confirmed":
        return []
    return [
        {
            "line_no": r.line_no,
            "confirmed_qty": r.confirmed_qty,
            "confirmed_date": r.confirmed_date,
            "deliveries": r.deliveries,
        }
        for r in recorded.rows
    ]
