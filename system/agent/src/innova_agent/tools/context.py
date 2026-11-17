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
from steps.shared.data.base import ChainData
from steps.shared.engine.schema import EngineConfig
from steps.shared.llm.provider import FakeProvider, LLMProvider

DECISION_ACTION = "decision_logged"
DECISION_ENTITY = "delay_event"
PO_LINE_FIELDS = ("a", "s", "n", "r")

PoLineKey = tuple[str, str, str, str]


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
    event_key: str | None = None  # None only for an event the data cannot name (bare id kept)
    # the event's PO line when the decision was taken: a line-level key survives a re-link to
    # another PO line, and the decision must not follow it there (`po_line_changed`)
    po_line: PoLineKey | None = None

    @property
    def entity_id(self) -> str:
        """The audit row's entity id: the stable event key (16 Nov 2026), else the bare id."""
        return self.event_key or str(self.event_id)

    def details(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "proposal": self.proposal,
            "planner_action": self.planner_action,
            "reason": self.reason,
            "as_of": self.as_of.isoformat(),
            # the night's row number, for display; it may name another event on a later night
            "event_id": self.event_id,
        }
        if self.event_key is not None:
            out["event_key"] = self.event_key
        if self.po_line is not None:
            out["po_line"] = dict(zip(PO_LINE_FIELDS, self.po_line, strict=True))
        return out


def decision_entity_ids(event_key: str, event_id: int) -> tuple[str, str]:
    """The audit entity ids that name one item's decisions: its stable key, and the bare event
    id under which decisions were logged before 16 Nov 2026 (kept readable, never rewritten)."""
    return (event_key, str(event_id))


def is_legacy_entity_id(entity_id: str) -> bool:
    """A decision row logged before the stable key: entity id = the bare event id."""
    return entity_id.isdigit()


def _po_code(value: object) -> str:
    return "" if value is None else str(value).strip().upper()


def stored_po_line(details: dict[str, Any] | None) -> PoLineKey | None:
    """The PO line a decision row was logged on; None for rows written before 16 Nov 2026."""
    po = (details or {}).get("po_line")
    if not isinstance(po, dict) or po.get("n") is None:
        return None
    a, s, n, r = (_po_code(po.get(f)) for f in PO_LINE_FIELDS)
    return (a, s, n, r)


def po_line_changed(details: dict[str, Any] | None, current: PoLineKey) -> bool:
    """True when the row was logged on another PO line than the event's current one (a re-link
    moved the event): that decision is not the event's decision. Rows without a stored PO line
    keep the earlier behaviour (False). Codes compared with upper(trim())."""
    stored = stored_po_line(details)
    if stored is None:
        return False
    a, s, n, r = (_po_code(v) for v in current)
    return stored != (a, s, n, r)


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
    committed: the caller owns the transaction). With `sim_id` (simulation mode on) every row
    carries `details.sim_id`: decisions taken in a simulation are never mistaken for live ones."""

    def __init__(self, session: Session, sim_id: str | None = None) -> None:
        self._session = session
        self._sim_id = sim_id

    def append(self, entry: DecisionEntry) -> tuple[int, datetime]:
        details = entry.details()
        if self._sim_id is not None:
            details["sim_id"] = self._sim_id
        row = audit.record(
            self._session,
            actor=entry.actor,
            action=DECISION_ACTION,
            entity_type=DECISION_ENTITY,
            entity_id=entry.entity_id,
            details=details,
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
