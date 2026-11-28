"""The API side of the mail listener: its delay events join the package's on Today, without a
restart and without touching DATA_DIR (docs/reference/mail-listener.md §2.6).

`LISTENER_ROOT` unset (the default) = nothing changes. Set, the API reads the listener's
published read model (`<root>/published/`, parquet + VERSION; never the listener's DuckDB file):

- `with_listener(data, settings)`: a `ChainData` that also knows the listener's delay events.
  Each Part A row becomes an engine event as `s03_po_line/events.build_events` makes one (the PO
  line's item, value and quantity from the package), with the stable id
  `LISTENER_EVENT_ID_BASE + event_no` (the listener's insert order, so a URL never changes),
  and the engine runs for those events only (`ChainData.engine_tables_for`, the predicted
  pseudo-events' path), as of each email's day. An email whose events the package already holds
  (a package built from the same mail) is left to the package: matched by email id, or by the
  published `message_key` against the package's `email_ids` (contract B17) on the same day.
- `sync_runs(settings, runs, item_days)`: when VERSION changed since the last call, the cached
  day runs of the days whose events changed (the day's set of event numbers differs: a new day,
  or one more event on a day that already had some; all days on the first change) and the
  cached "last day with items" are dropped, so the next call recomputes them.
"""

import threading
from collections.abc import MutableMapping
from datetime import date
from pathlib import Path
from typing import Any

from innova_agent.config import Settings
from steps.s01_email_in.listener_store import MESSAGE_KEY, published_version, read_published
from steps.s08_supplier_score.predicted import PREDICTED_EVENT_ID_BASE
from steps.shared.data.base import AsOfError, ChainData, Row, norm
from steps.shared.data.pseudo_data import WithPseudoEvents
from steps.shared.engine.keys import event_key_of

LISTENER_EVENT_ID_BASE = 500_000
"""Above any package's row-number event ids, below the predicted pseudo-events'."""

_lock = threading.Lock()
_seen: dict[str, str | None] = {}  # root -> the last VERSION `sync_runs` acted on
# root -> per day, the event numbers published at that version
_days: dict[str, dict[date, frozenset[int]]] = {}


def listener_root(settings: Settings) -> Path | None:
    return Path(settings.listener_root) if settings.listener_root else None


def _event_row(data: ChainData, row: Row) -> Row:
    """One Part A row -> the engine's `events` row (as `build_events`)."""
    key = (row["a"], row["s"], row["n"], row["r"])
    po = data.po_line(key, data.export_date) if all(v is not None for v in key) else None
    po = po or {}
    return {
        "event_id": LISTENER_EVENT_ID_BASE + int(row["event_no"]),
        "event_key": event_key_of(row),
        "email_id": row["email_id"],
        "line_no": row["line_no"],
        "as_of": row["sent_date"],
        "event_type": row["event_type"],
        "event_scope": row["event_scope"],
        "match_confidence": row["match_confidence"],
        "a": row["a"],
        "s": row["s"],
        "n": row["n"],
        "r": row["r"],
        "item": row.get("item") or po.get("item"),
        "po_supplier": row["po_supplier"],
        "qty_used": row["qty_used"],
        "po_qty": row["po_qty"],
        "d_original": row["d_original"],
        "new_date": row["new_date"],
        "date_kind": row["date_kind"],
        "slip_days_vs_original": row["slip_days_vs_original"],
        "t_po_received": row.get("d_received"),
        "qty_now": row.get("qty_now"),
        "date_now": row.get("date_now"),
        "qty_later": row.get("qty_later"),
        "date_later": row.get("date_later"),
        "split_status": row.get("split_status"),
        "po_line_value": po.get("line_value"),
        "po_line_qty": po.get("qty"),
    }


class WithListenerEvents(WithPseudoEvents):
    """`WithPseudoEvents` whose extra events are the listener's: it also answers
    `delay_events(email_id)` for the listener's emails (the triage reads them)."""

    def __init__(self, data: ChainData, rows: list[Row], events: list[Row]) -> None:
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


def _held_by_package(data: ChainData, email: str, rows: list[Row]) -> bool:
    """The package already has delay events of this email: under the same id, or (a replay of
    mail the package was built from) under a package id whose message key (`email_ids`,
    contract B17, or the id itself when it is one) is the email's, sent the same day. The day
    check keeps a supplier's reused Message-ID on another day a new email."""
    try:
        if data.delay_events(email):
            return True
    except AsOfError:
        return True
    key = next((str(r[MESSAGE_KEY]) for r in rows if r.get(MESSAGE_KEY)), None)
    if key is None:
        return False
    days = {r["sent_date"] for r in rows}
    for other in {*data.email_ids_of_message(key), key} - {email}:
        if any(e.get("sent_date") in days for e in data.delay_events(other)):
            return True
    return False


def _fresh_rows(data: ChainData, rows: list[Row]) -> list[Row]:
    """The listener's rows the package does not already hold (by email)."""
    by_email: dict[str, list[Row]] = {}
    for row in rows:
        by_email.setdefault(str(row["email_id"]), []).append(row)
    known = {email: _held_by_package(data, email, rs) for email, rs in by_email.items()}
    out = []
    for row in rows:
        email = str(row["email_id"])
        if not known[email] and LISTENER_EVENT_ID_BASE + int(row["event_no"]) < (
            PREDICTED_EVENT_ID_BASE
        ):
            out.append(row)
    return out


def with_listener(data: ChainData, settings: Settings) -> ChainData:
    """`data` plus the listener's published delay events (see the module doc)."""
    root = listener_root(settings)
    if root is None:
        return data
    rows, _ = read_published(root)
    fresh = _fresh_rows(data, rows)
    if not fresh:
        return data
    return WithListenerEvents(data, fresh, [_event_row(data, r) for r in fresh])


def sync_runs(
    settings: Settings,
    runs: MutableMapping[Any, Any],
    item_days: MutableMapping[Any, Any],
) -> bool:
    """Drop the cached runs the listener's new events change (see the module doc). Call it with
    the API's run lock held. Returns True when something was dropped."""
    root = listener_root(settings)
    if root is None:
        return False
    name = str(root)
    version = published_version(root)
    with _lock:
        if _seen.get(name, "unset") == version:
            return False
        first = name not in _seen
        rows, _ = read_published(root)
        days = _events_by_day(rows)
        before = _days.get(name, {})
        changed = {d for d in days.keys() | before.keys() if days.get(d) != before.get(d)}
        _seen[name], _days[name] = version, days
    stale = [k for k in runs if first or _day_of(k) in changed]
    for k in stale:
        runs.pop(k, None)
    item_days.clear()
    return bool(stale) or first


def _events_by_day(rows: list[Row]) -> dict[date, frozenset[int]]:
    found: dict[date, set[int]] = {}
    for r in rows:
        if r.get("sent_date") is not None:
            found.setdefault(r["sent_date"], set()).add(int(r["event_no"]))
    return {d: frozenset(nos) for d, nos in found.items()}


def _day_of(key: Any) -> date | None:
    if isinstance(key, tuple) and key and isinstance(key[0], date):
        return key[0]
    return None


def reset() -> None:
    """Forget the versions seen (tests)."""
    with _lock:
        _seen.clear()
        _days.clear()
