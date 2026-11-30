"""Operational tables owned by the agent service.

Phase 0 only needs users, the append-only audit log and the job queue. Domain tables
(PO lines, promises, follow-ups, drafts, ...) arrive with their phases.
"""

from datetime import date, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Role(StrEnum):
    """Both role models (`innova_agent.roles`); the database keeps the v2 names (migration 0006)."""

    PLANNER = "planner"
    CONTROLLER = "controller"
    ADMIN = "admin"
    BUYER = "buyer"
    MRP_CONTROLLER = "mrp_controller"
    SALES = "sales"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    role: Mapped[Role] = mapped_column(
        Enum(Role, name="user_role", values_callable=lambda e: [m.value for m in e]),
        nullable=False,
    )
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class AuditLog(Base):
    """Append-only. UPDATE/DELETE are rejected by a database trigger (see migration 0001)."""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    actor: Mapped[str] = mapped_column(String(100), nullable=False)
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(50), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(100), nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)


class Job(Base):
    """Postgres-backed job queue, consumed by a single worker with SKIP LOCKED."""

    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    kind: Mapped[str] = mapped_column(String(50), nullable=False)
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    status: Mapped[JobStatus] = mapped_column(
        Enum(JobStatus, name="job_status", values_callable=lambda e: [m.value for m in e]),
        nullable=False,
        default=JobStatus.QUEUED,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class Connection(Base):
    """An outside connection set up by an admin (migration 0007): `erp_db` or `gmail`.

    `config` is non-secret; `secret` is a Fernet token (innova_agent.connections.crypto) that is
    never returned by the API, never logged and never put in the audit log."""

    __tablename__ = "connections"

    kind: Mapped[str] = mapped_column(String(20), primary_key=True)
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    secret: Mapped[bytes | None] = mapped_column(LargeBinary)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="not_configured")
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_class: Mapped[str | None] = mapped_column(String(80))
    updated_by: Mapped[str] = mapped_column(String(100), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class ConnectionOAuthState(Base):
    """One pending Google consent: the SHA-256 of `state`, the admin, the PKCE verifier
    (encrypted). Single use, short-lived."""

    __tablename__ = "connection_oauth_state"

    state_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    verifier: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ConfirmedPromise(Base):
    """What a supplier confirmed for one PO line, recorded automatically or by a planner
    (migration 0008, `steps/s03_po_line/confirmed_promise.py`). Append-only: UPDATE and DELETE
    are rejected by a trigger; an undo is a new row. Rows of one action share `action_id`."""

    __tablename__ = "confirmed_promise"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    action_id: Mapped[str] = mapped_column(String(36), nullable=False)
    doc_id: Mapped[str] = mapped_column(String(200), nullable=False)
    email_id: Mapped[str] = mapped_column(String(200), nullable=False)
    doc_index: Mapped[int] = mapped_column(Integer, nullable=False)
    sent_date: Mapped[date] = mapped_column(Date, nullable=False)
    state: Mapped[str] = mapped_column(String(12), nullable=False)
    source: Mapped[str] = mapped_column(String(10), nullable=False)
    a: Mapped[str | None] = mapped_column(String(20))
    s: Mapped[str | None] = mapped_column(String(20))
    n: Mapped[str | None] = mapped_column(String(20))
    r: Mapped[str | None] = mapped_column(String(20))
    line_no: Mapped[int | None] = mapped_column(Integer)
    confirmed_qty: Mapped[float | None] = mapped_column(Float)
    confirmed_date: Mapped[date | None] = mapped_column(Date)
    date_kind: Mapped[str | None] = mapped_column(String(20))
    deliveries: Mapped[int | None] = mapped_column(Integer)
    reason: Mapped[str | None] = mapped_column(Text)
    check_version: Mapped[str] = mapped_column(String(40), nullable=False)
    reading_version: Mapped[str] = mapped_column(String(200), nullable=False)
    actor: Mapped[str] = mapped_column(String(100), nullable=False)
    sim_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
