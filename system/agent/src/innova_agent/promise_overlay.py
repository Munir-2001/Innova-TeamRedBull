"""Recorded confirmed promises in the day's run: a later confirmed date is a delay case, and every
item on a confirmed PO line carries the promise (decisions.md, 30 Nov 2026).

`CONFIRMATIONS_STORE` unset (the default) = nothing changes and the database is not read. Set:

- `sync(settings, runs, item_days)`: the current promises (`promises.current_promises`, in the
  active simulation's view), re-read when the table changed since the last call; a change drops
  every cached day run and the cached "last day with items", so the next call recomputes them.
- `with_cases(data, promises)`: a `ChainData` that also knows one delay event per recorded PO
  line whose confirmed date is LATER than the line's original promise `d_original`: the line,
  still open on the email day, arriving on the confirmed date (`predicted.line_event`, as the
  confirmation reply's engine run), as of the email's day, with the stable id
  `CASE_EVENT_ID_BASE + row id` and the email id `confirmation:<email id>:<document>`. The day's
  triage picks it up like a supplier email (`announced`, link confidence high: the PO line is
  the check's). Only emails sent on or before as_of are ever seen (the event's `as_of` is the
  email's day). Skipped: the line not found as of the email day, received, nothing open, no
  original date, a date not later, or the package already holds a delay event of the same email
  on the same PO line (the email was read as a delay as well: one case, not two).
- `mark(run, promises)`: each item whose PO line has a promise from a confirmation sent on or
  before the run's day gets it (`DayItem.promise`): the newest by email day. An on-time promise
  keeps a predicted item on the list, marked "confirmed": the risk model's warning is not hidden
  by a promise (the least surprising choice, decisions.md).

A planner's action applies from the confirmation's day: the state shown is the newest action,
whatever day is viewed (an undo is a correction of what the email was taken to say).
"""

import threading
from collections.abc import Iterable, MutableMapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from typing import Any

from innova_agent.config import Settings
from innova_agent.db import session_scope
from innova_agent.pipeline.confirmation import CONFIRMATION_EMAIL_PREFIX, po_line_of
from innova_agent.pipeline.models import DailyRun, PromiseMark
from innova_agent.promises import current_promises, version
from innova_agent.sim_mode import active_sim_id
from steps.s03_po_line.confirmations_nightly import CONFIRMATION_EVENT
from steps.s08_supplier_score.predicted import PREDICTED_EVENT_ID_BASE, line_event
from steps.shared.data.base import AsOfError, ChainData, Row, norm, open_qty
from steps.shared.data.pseudo_data import WithPseudoEvents

CASE_EVENT_ID_BASE = 800_000
"""Above the listener's events (500,000 + its insert order), below the predicted ones."""

_lock = threading.Lock()
_seen: dict[str | None, tuple[int, int]] = {}  # sim id -> the table version last read
_cache: dict[str | None, tuple["Promise", ...]] = {}


@dataclass(frozen=True)
class Promise:
    """One recorded PO line of a confirmed document (a copy of its `confirmed_promise` row)."""

    id: int
    doc_id: str
    email_id: str
    sent_date: date
    a: str | None
    s: str | None
    n: str | None
    line_no: int
    confirmed_qty: float | None
    confirmed_date: date | None
    source: str

    @property
    def case_email_id(self) -> str:
        return f"{CONFIRMATION_EMAIL_PREFIX}{self.doc_id}"


def enabled(settings: Settings) -> bool:
    return bool(settings.confirmations_store)


def sync(
    settings: Settings,
    runs: MutableMapping[Any, Any],
    item_days: MutableMapping[Any, Any],
) -> tuple[Promise, ...]:
    """The current promises; drops the cached runs when the table changed (see the module doc).
    Call it with the API's run lock held."""
    if not enabled(settings):
        return ()
    sim_id = active_sim_id(settings)
    with session_scope() as session:
        now = version(session, sim_id)
        with _lock:
            if _seen.get(sim_id) == now:
                return _cache[sim_id]
        rows = current_promises(session, sim_id)
        found = tuple(
            Promise(
                id=r.id,
                doc_id=r.doc_id,
                email_id=r.email_id,
                sent_date=r.sent_date,
                a=r.a,
                s=r.s,
                n=r.n,
                line_no=int(r.line_no or 0),
                confirmed_qty=r.confirmed_qty,
                confirmed_date=r.confirmed_date,
                source=r.source,
            )
            for r in rows
        )
    with _lock:
        first = sim_id not in _seen
        _seen[sim_id], _cache[sim_id] = now, found
    if not first or runs:
        runs.clear()
        item_days.clear()
    return found


def reset() -> None:
    """Forget the versions read (tests)."""
    with _lock:
        _seen.clear()
        _cache.clear()


LineKey = tuple[str, str, str, int | None]


def _key(a: object, s: object, n: object, r: object) -> LineKey:
    text = str(r).strip() if r is not None else ""
    return (
        norm(str(a or "")) or "",
        norm(str(s or "")) or "",
        norm(str(n or "")) or "",
        (int(text) if text.isdigit() else None),
    )


def _held_by_package(data: ChainData, p: Promise, line: Row) -> bool:
    """The package (or the listener) has a delay event of the same email on this PO line."""
    try:
        rows = data.delay_events(p.email_id, p.sent_date)
    except AsOfError:
        return False
    want = _key(line["a"], line["s"], line["n"], line["r"])
    return any(_key(r.get("a"), r.get("s"), r.get("n"), r.get("r")) == want for r in rows)


def case_events(data: ChainData, promises: Sequence[Promise]) -> tuple[list[Row], list[Row]]:
    """(engine events, delay_events rows) of the late promises (see the module doc)."""
    events: list[Row] = []
    rows: list[Row] = []
    for p in sorted(promises, key=lambda x: x.id):
        event_id = CASE_EVENT_ID_BASE + p.id
        if p.confirmed_date is None or event_id >= PREDICTED_EVENT_ID_BASE:
            continue
        check = {"po_a": p.a, "po_s": p.s, "po_n": p.n}
        line = po_line_of(data, check, p.line_no, p.sent_date)
        if (
            line is None
            or line.get("received")
            or open_qty(line) <= 0
            or line.get("d_original") is None
            or p.confirmed_date <= line["d_original"]
            or _held_by_package(data, p, line)
        ):
            continue
        event = line_event(
            line,
            p.sent_date,
            p.confirmed_date,
            event_id=event_id,
            email_id=p.case_email_id,
            line_no=p.line_no,
            event_type=CONFIRMATION_EVENT,
        )
        events.append(event)
        rows.append(
            {
                "email_id": p.case_email_id,
                "sent_date": p.sent_date,
                "line_no": p.line_no,
                "event_type": CONFIRMATION_EVENT,
                "event_scope": "line",
                "match_confidence": "high",
                **{c: line[c] for c in ("a", "s", "n", "r")},
                "new_date": p.confirmed_date,
                "d_original": line["d_original"],
            }
        )
    return events, rows


class WithConfirmationCases(WithPseudoEvents):
    """`WithPseudoEvents` whose extra events are the late confirmed promises: it also answers
    `delay_events(email_id)` for their `confirmation:` email ids (the triage reads them)."""

    def __init__(self, data: ChainData, events: list[Row], rows: list[Row]) -> None:
        shaped, links, other = data.engine_tables_for(events)
        super().__init__(data, shaped, links, other)
        self._rows: dict[str, list[Row]] = {}
        for row in rows:
            self._rows.setdefault(norm(str(row["email_id"])) or "", []).append(dict(row))

    def delay_events(self, email_id: str, as_of: date | None = None) -> list[Row]:
        rows = self._rows.get(norm(email_id) or "")
        if rows is None:
            return super().delay_events(email_id, as_of)
        if as_of is not None and any(r["sent_date"] > as_of for r in rows):
            raise AsOfError(f"email {email_id} was sent after {as_of.isoformat()}")
        return [dict(r) for r in sorted(rows, key=lambda r: (r["line_no"], r["a"], r["n"], r["r"]))]


def with_cases(data: ChainData, promises: Sequence[Promise]) -> ChainData:
    """`data` plus one delay event per late recorded promise (see the module doc)."""
    if not promises:
        return data
    events, rows = case_events(data, promises)
    if not events:
        return data
    return WithConfirmationCases(data, events, rows)


def _newest(promises: Iterable[Promise], day: date) -> dict[LineKey, Promise]:
    out: dict[LineKey, Promise] = {}
    for p in sorted(promises, key=lambda x: (x.sent_date, x.id)):
        if p.sent_date <= day:
            out[_key(p.a, p.s, p.n, p.line_no)] = p
    return out


def mark(run: DailyRun, promises: Sequence[Promise]) -> DailyRun:
    """Each item on a PO line with a recorded promise known at the run's day gets it."""
    if not promises:
        return run
    by_line = _newest(promises, run.as_of)
    items = []
    for item in run.items:
        ref = item.event.po_line
        p = by_line.get(_key(ref.a, ref.s, ref.n, ref.r))
        if p is None:
            items.append(item)
            continue
        d_original = item.event.d_original
        promise = PromiseMark(
            doc_id=p.doc_id,
            sent_date=p.sent_date,
            confirmed_date=p.confirmed_date,
            confirmed_qty=p.confirmed_qty,
            source="auto" if p.source == "auto" else "planner",
            late=bool(p.confirmed_date and d_original and p.confirmed_date > d_original),
            case=norm(item.event.email_id) == norm(p.case_email_id),
        )
        items.append(item.model_copy(update={"promise": promise}))
    return replace(run, items=tuple(items))
