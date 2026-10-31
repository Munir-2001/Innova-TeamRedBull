"""`ToolContext`: what every tool runs against, and the decision log it writes to.

The tools read through `ChainData`, reword drafts through `LLMProvider` (the fake one unless the
caller passes another) and log planner decisions through `DecisionLog`. `traces` collects one
`ToolTrace` per registry call (hashes only: never a payload, a name or an email text).
"""

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any, Protocol

from sqlalchemy.orm import Session

from innova_agent import audit
from innova_agent.data.base import ChainData
from innova_agent.llm.provider import FakeProvider, LLMProvider
from innova_agent.reference.schema import EngineConfig

DECISION_ACTION = "decision_logged"
DECISION_ENTITY = "delay_event"


@dataclass(frozen=True)
class ToolTrace:
    """One registry call: the tool, sha256 of its input and output JSON, duration, success."""

    tool: str
    input_hash: str
    output_hash: str
    duration_ms: int
    ok: bool


@dataclass(frozen=True)
class DecisionEntry:
    """A planner's decision on an event's proposal (no names, no email text)."""

    event_id: int
    proposal: str
    planner_action: str
    reason: str
    actor: str
    as_of: date

    def details(self) -> dict[str, Any]:
        return {
            "proposal": self.proposal,
            "planner_action": self.planner_action,
            "reason": self.reason,
            "as_of": self.as_of.isoformat(),
        }


class DecisionLog(Protocol):
    def append(self, entry: DecisionEntry) -> tuple[int, datetime]:
        """Append one decision; returns (entry id, logged at)."""
        ...


class MemoryDecisionLog:
    """In-memory log for tests and the pipeline dry run: ids from 1, UTC timestamps."""

    def __init__(self) -> None:
        self.entries: list[tuple[int, datetime, DecisionEntry]] = []

    def append(self, entry: DecisionEntry) -> tuple[int, datetime]:
        entry_id, at = len(self.entries) + 1, datetime.now(UTC)
        self.entries.append((entry_id, at, entry))
        return entry_id, at


class AuditDecisionLog:
    """Appends to the append-only `audit_log` table through `audit.record` (flushed, not
    committed: the caller owns the transaction)."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def append(self, entry: DecisionEntry) -> tuple[int, datetime]:
        row = audit.record(
            self._session,
            actor=entry.actor,
            action=DECISION_ACTION,
            entity_type=DECISION_ENTITY,
            entity_id=str(entry.event_id),
            details=entry.details(),
        )
        return row.id, row.at


_CFG_FROM_DATA = EngineConfig()
"""Sentinel: `ToolContext.cfg` defaults to the adapter's `config` (compared by identity)."""


@dataclass(frozen=True)
class ToolContext:
    """See the module doc. Frozen; `traces` is the one mutable member (appended by the registry)."""

    data: ChainData
    provider: LLMProvider = field(default_factory=FakeProvider)
    decisions: DecisionLog = field(default_factory=MemoryDecisionLog)
    cfg: EngineConfig = _CFG_FROM_DATA
    traces: list[ToolTrace] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.cfg is _CFG_FROM_DATA:
            object.__setattr__(self, "cfg", self.data.config)
