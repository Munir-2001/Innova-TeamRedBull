"""Simulation mode in the app (#51, #54): the simulation the settings name, read-only, and its
clock as an append-only audit row.

A simulation is a folder written by `innova-agent simulate` (`nightly/simulate.py`):
`<SIM_ROOT>/<SIM_ID>/sim.json` and one `days/<YYYY-MM-DD>.json` of counts per calendar day. The
app only reads them (counts, never ids or text). Simulation mode is on when both SIM_ROOT and
SIM_ID are set.

**Clock.** The simulated day is the latest `sim_clock_set` row of the audit log for the sim_id
(entity_type `sim`); without a row it is the simulation's first day. Moving the clock appends a
row: no row is ever updated or deleted, and no file is written.
"""

import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from innova_agent import audit
from innova_agent.config import Settings
from innova_agent.models import AuditLog

SIM_ENTITY = "sim"
SIM_CLOCK_ACTION = "sim_clock_set"
SIM_FILE = "sim.json"
DAYS_DIR = "days"
# `simulate.sim_id_of` writes 16 hex characters; a looser id would let SIM_ID leave SIM_ROOT
SIM_ID_PATTERN = re.compile(r"^[0-9a-f]{8,64}$")
URGENCIES = ("High", "Medium", "Low")


class SimUnavailable(RuntimeError):
    """The configured simulation cannot be read. Messages name settings and files, never data."""


@dataclass(frozen=True)
class SimDay:
    day: date
    emails: int
    events: int
    announced: int
    predicted: int
    high: int
    medium: int
    low: int
    link_by_hand: int


@dataclass(frozen=True)
class SimFolder:
    sim_id: str
    start: date
    end: date
    status: str
    source: str
    days: tuple[SimDay, ...]

    @property
    def days_total(self) -> int:
        return (self.end - self.start).days + 1

    def contains(self, day: date) -> bool:
        return self.start <= day <= self.end


@dataclass(frozen=True)
class Clock:
    day: date
    entry_id: int | None  # None: no row yet, the clock is the simulation's first day
    set_at: datetime | None


def active_sim_id(settings: Settings) -> str | None:
    """The configured sim_id when simulation mode is on, else None."""
    root, sim_id = settings.sim_root.strip(), settings.sim_id.strip()
    return sim_id if root and sim_id else None


def _json(path: Path) -> dict[str, Any] | None:
    try:
        loaded = json.loads(path.read_text("utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SimUnavailable(f"{path.name} of the simulation is unreadable") from exc
    return loaded if isinstance(loaded, dict) else None


def _int(record: dict[str, Any], name: str) -> int:
    value = record.get(name, 0)
    return int(value) if isinstance(value, int | float) else 0


def _day(record: dict[str, Any]) -> SimDay:
    urgency = record.get("by_urgency")
    by_urgency = urgency if isinstance(urgency, dict) else {}
    return SimDay(
        day=date.fromisoformat(str(record["day"])),
        emails=_int(record, "emails"),
        events=_int(record, "events"),
        announced=_int(record, "announced"),
        predicted=_int(record, "predicted"),
        high=_int(by_urgency, "High"),
        medium=_int(by_urgency, "Medium"),
        low=_int(by_urgency, "Low"),
        link_by_hand=_int(record, "link_by_hand"),
    )


def folder_of(settings: Settings) -> Path:
    sim_id = active_sim_id(settings)
    if sim_id is None:
        raise SimUnavailable("simulation mode is off (SIM_ROOT and SIM_ID)")
    if not SIM_ID_PATTERN.fullmatch(sim_id):
        raise SimUnavailable("SIM_ID is not a simulation id (hex characters only)")
    return Path(settings.sim_root.strip()).expanduser() / sim_id


def read_sim(settings: Settings, *, with_days: bool = True) -> SimFolder:
    """The simulation's range, status and (with `with_days`) its day files, in day order. Day
    files of another sim_id or outside the range are ignored."""
    folder = folder_of(settings)
    meta = _json(folder / SIM_FILE)
    if meta is None:
        raise SimUnavailable("no sim.json in the folder of SIM_ROOT/SIM_ID")
    sim_id = folder.name
    if meta.get("sim_id") != sim_id:
        raise SimUnavailable("sim.json names another simulation than SIM_ID")
    try:
        start, end = date.fromisoformat(str(meta["from"])), date.fromisoformat(str(meta["to"]))
    except (KeyError, ValueError) as exc:
        raise SimUnavailable("sim.json has no valid from/to range") from exc
    days: list[SimDay] = []
    if with_days:
        for path in sorted((folder / DAYS_DIR).glob("*.json")):
            record = _json(path)
            if record is None or record.get("sim_id") != sim_id:
                continue
            try:
                day = _day(record)
            except (KeyError, ValueError):
                continue  # not a day file of this simulation (no valid `day`)
            if start <= day.day <= end:
                days.append(day)
    return SimFolder(
        sim_id=sim_id,
        start=start,
        end=end,
        status=str(meta.get("status", "unknown")),
        source=str(meta.get("source", "")),
        days=tuple(days),
    )


def latest_clock(session: Session, sim: SimFolder) -> Clock:
    row = session.scalar(
        select(AuditLog)
        .where(
            AuditLog.entity_type == SIM_ENTITY,
            AuditLog.action == SIM_CLOCK_ACTION,
            AuditLog.entity_id == sim.sim_id,
        )
        .order_by(AuditLog.id.desc())
        .limit(1)
    )
    if row is None:
        return Clock(day=sim.start, entry_id=None, set_at=None)
    try:
        day = date.fromisoformat(str(row.details.get("day")))
    except ValueError as exc:
        raise SimUnavailable("the latest sim_clock_set row has no valid day") from exc
    return Clock(day=day, entry_id=row.id, set_at=row.at)


def record_clock(session: Session, actor: str, sim: SimFolder, day: date) -> AuditLog:
    """Append the clock row (flushed; the caller owns the transaction)."""
    return audit.record(
        session,
        actor=actor,
        action=SIM_CLOCK_ACTION,
        entity_type=SIM_ENTITY,
        entity_id=sim.sim_id,
        details={"day": day.isoformat()},
    )
