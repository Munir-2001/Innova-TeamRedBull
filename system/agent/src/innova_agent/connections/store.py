"""The `connections` table (migration 0007): read, save and mark one connection, with the audit row.

Every change and every test writes one append-only audit row: who, which connection, what
happened, the outcome and the names of the fields that changed. Never a value: no secret, no host,
no user name, no account address (`audit_details` drops anything else).
"""

from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy.orm import Session

from innova_agent import audit
from innova_agent.connections.crypto import SecretBox
from innova_agent.models import Connection

Kind = Literal["erp_db", "gmail"]
KINDS: tuple[Kind, ...] = ("erp_db", "gmail")
AUDIT_KEYS = frozenset({"outcome", "error_class", "changed", "secret_changed", "trigger", "rows"})


def now() -> datetime:
    return datetime.now(UTC)


def get(session: Session, kind: Kind) -> Connection | None:
    return session.get(Connection, kind)


def audit_details(details: dict[str, Any]) -> dict[str, Any]:
    """Only the allowed keys reach the audit log (a guard against passing a value by mistake)."""
    return {k: v for k, v in details.items() if k in AUDIT_KEYS}


def record(session: Session, actor: str, kind: Kind, action: str, **details: Any) -> None:
    audit.record(
        session,
        actor=actor,
        action=f"connection.{action}",
        entity_type="connection",
        entity_id=kind,
        details=audit_details(details),
    )


def save(
    session: Session,
    kind: Kind,
    *,
    config: dict[str, Any],
    secrets: dict[str, str | None],
    box: SecretBox,
    actor: str,
    status: str | None = None,
) -> Connection:
    """Replace the non-secret config and update the secrets: a key with a value replaces it, a
    key with None removes it, a key left out stays. The secrets are sealed again as a whole."""
    row = get(session, kind)
    if row is None:
        row = Connection(kind=kind, config={}, status="not_configured", updated_by=actor)
        session.add(row)
    before = box.open(row.secret)
    current = dict(before)
    changed = sorted(k for k in set(config) | set(row.config) if config.get(k) != row.config.get(k))
    for key, value in secrets.items():
        if value is None:
            current.pop(key, None)
        else:
            current[key] = value
    secret_changed = sorted(k for k in secrets if current.get(k) != before.get(k))
    row.config = dict(config)
    row.secret = box.seal(current) if current else None
    if status is not None:
        row.status = status
    row.updated_by = actor
    row.updated_at = now()
    session.flush()
    record(
        session, actor, kind, "save", outcome="ok", changed=changed, secret_changed=secret_changed
    )
    return row


def mark(
    session: Session,
    kind: Kind,
    *,
    status: str,
    error_class: str | None,
    tested: bool = False,
    config_updates: dict[str, Any] | None = None,
) -> Connection | None:
    """Set the status (and the error class, an error code only) without touching the secrets."""
    row = get(session, kind)
    if row is None:
        return None
    row.status = status
    row.last_error_class = error_class
    if tested:
        row.last_tested_at = now()
    if config_updates:
        row.config = {**row.config, **config_updates}
    session.flush()
    return row


def secrets_of(row: Connection | None, box: SecretBox) -> dict[str, str]:
    return box.open(row.secret) if row is not None else {}
