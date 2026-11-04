"""Follow-up queue actions (Phase 3). Every action is checked and written to the audit log.

v1 never sends email: "send" marks the follow-up as sent and exports an .eml file to a local
outbox (git-ignored). Approving sends straight away, because approval is the human decision;
undo returns a follow-up to the queue and removes its .eml.
"""

from dataclasses import dataclass
from datetime import date
from email.message import EmailMessage
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.orm import Session

from innova_agent import audit

MAX_REASON = 500
MAX_SUBJECT = 300
MAX_BODY = 10_000


class QueueError(ValueError):
    """The action is not allowed for this follow-up (or its input is invalid)."""


@dataclass(frozen=True)
class QueueRow:
    id: int
    key: str
    supplier: str
    trigger: str
    stage: str
    label: str
    fired_on: date
    as_of: date
    priority: float
    language: str
    subject: str
    body: str
    status: str
    eml_path: str | None = None


_COLUMNS = (
    "id, key, supplier, trigger, stage, label, fired_on, as_of, priority, language, subject, "
    "body, status, eml_path"
)


def _row(session: Session, fid: int, *, lock: bool = True) -> QueueRow:
    row = session.execute(
        text(f"SELECT {_COLUMNS} FROM follow_up WHERE id = :id" + (" FOR UPDATE" if lock else "")),  # noqa: S608
        {"id": fid},
    ).one_or_none()
    if row is None:
        raise QueueError(f"no follow-up {fid}")
    return QueueRow(**row._asdict())


def _set(session: Session, fid: int, status: str, actor: str, **extra: object) -> None:
    sets = ", ".join(f"{k} = :{k}" for k in extra)
    session.execute(
        text(
            "UPDATE follow_up SET status = :status, decided_at = now(), decided_by = :actor"  # noqa: S608
            + (f", {sets}" if sets else "")
            + " WHERE id = :id"
        ),
        {"status": status, "actor": actor, "id": fid, **extra},
    )


def _audit(session: Session, actor: str, action: str, fid: int, **details: object) -> None:
    audit.record(
        session, actor=actor, action=action, entity_type="follow_up", entity_id=str(fid),
        details=details,
    )  # fmt: skip


def list_open(session: Session, as_of: date) -> list[QueueRow]:
    rows = session.execute(
        text(
            f"SELECT {_COLUMNS} FROM follow_up WHERE status = 'to_approve' AND as_of <= :as_of "  # noqa: S608
            "ORDER BY priority DESC, fired_on, id"
        ),
        {"as_of": as_of},
    ).all()
    return [QueueRow(**r._asdict()) for r in rows]


def list_sent(session: Session, start: date, as_of: date) -> list[QueueRow]:
    rows = session.execute(
        text(
            f"SELECT {_COLUMNS} FROM follow_up WHERE status = 'sent' "  # noqa: S608
            "AND as_of BETWEEN :start AND :as_of ORDER BY decided_at DESC, id"
        ),
        {"start": start, "as_of": as_of},
    ).all()
    return [QueueRow(**r._asdict()) for r in rows]


def _waiting(row: QueueRow) -> None:
    if row.status != "to_approve":
        raise QueueError(f"follow-up {row.id} is not waiting for approval ({row.status})")


def edit(session: Session, fid: int, *, actor: str, subject: str, body: str) -> QueueRow:
    row = _row(session, fid)
    _waiting(row)
    subject, body = subject.strip(), body.strip()
    if not subject or not body:
        raise QueueError("subject and body are required")
    if len(subject) > MAX_SUBJECT or len(body) > MAX_BODY:
        raise QueueError("subject or body is too long")
    session.execute(
        text("UPDATE follow_up SET subject = :s, body = :b WHERE id = :id"),
        {"s": subject, "b": body, "id": fid},
    )
    _audit(session, actor, "followup.edit", fid, subject_changed=subject != row.subject)
    return _row(session, fid)


def _export(row: QueueRow, outbox: Path) -> Path:
    outbox.mkdir(parents=True, exist_ok=True)
    msg = EmailMessage()
    msg["Subject"] = row.subject
    msg["X-Innova-Follow-Up"] = str(row.id)
    msg["X-Innova-PO-Line"] = row.key
    msg["X-Innova-Supplier-Account"] = row.supplier
    msg.set_content(row.body)
    path = outbox / f"follow-up-{row.id}.eml"
    path.write_bytes(bytes(msg))
    return path


def approve(session: Session, fid: int, *, actor: str, outbox: Path) -> QueueRow:
    """Human approval; v1 'send' = mark as sent + export the .eml (no SMTP/Gmail/Graph)."""
    row = _row(session, fid)
    _waiting(row)
    _set(session, fid, "approved", actor)
    _audit(session, actor, "followup.approve", fid, trigger=row.trigger)
    path = _export(row, outbox)
    _set(session, fid, "sent", actor, eml_path=str(path))
    _audit(session, actor, "followup.sent", fid, channel="eml_export", file=path.name)
    return _row(session, fid)


def bulk_approve(session: Session, ids: list[int], *, actor: str, outbox: Path) -> list[QueueRow]:
    return [approve(session, fid, actor=actor, outbox=outbox) for fid in ids]


def reject(session: Session, fid: int, *, actor: str, reason: str) -> QueueRow:
    row = _row(session, fid)
    _waiting(row)
    reason = reason.strip()
    if not reason:
        raise QueueError("a reason is required to reject")
    _set(session, fid, "rejected", actor, reject_reason=reason[:MAX_REASON])
    _audit(session, actor, "followup.reject", fid, reason=reason[:MAX_REASON])
    return _row(session, fid)


def undo(session: Session, fid: int, *, actor: str) -> QueueRow:
    """Back to the queue (from approved, sent or rejected); the exported .eml is removed."""
    row = _row(session, fid)
    if row.status not in ("approved", "sent", "rejected"):
        raise QueueError(f"nothing to undo for follow-up {fid} ({row.status})")
    if row.eml_path:
        Path(row.eml_path).unlink(missing_ok=True)
    session.execute(
        text(
            "UPDATE follow_up SET status = 'to_approve', decided_at = NULL, decided_by = NULL, "
            "reject_reason = NULL, eml_path = NULL WHERE id = :id"
        ),
        {"id": fid},
    )
    _audit(session, actor, "followup.undo", fid, previous=row.status)
    return _row(session, fid)
