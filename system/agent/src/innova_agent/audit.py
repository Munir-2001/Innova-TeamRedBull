"""Append-only audit log writer."""

from typing import Any

from sqlalchemy.orm import Session

from innova_agent.models import AuditLog


def record(
    session: Session,
    *,
    actor: str,
    action: str,
    entity_type: str,
    entity_id: str,
    details: dict[str, Any] | None = None,
) -> AuditLog:
    entry = AuditLog(
        actor=actor,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        details=dict(details or {}),
    )
    session.add(entry)
    session.flush()
    return entry
