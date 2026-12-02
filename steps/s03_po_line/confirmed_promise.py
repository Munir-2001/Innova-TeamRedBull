# Step 3 · PO line: the supplier's confirmed promise per PO line, read from a stored confirmation
#   check, and what each planner action may do to a confirmation (the state machine).
# Input -> output: a stored check (section, result JSON, bridge notes) + the last recorded action ->
#   the promise lines to record, the document's state, and per action: write, nothing, or refuse.
# Called by: innova_agent/promises.py (the API, the auto-record), innova_agent/promise_overlay.py.
"""The confirmation flow (owner, 30 Nov 2026; docs/reference/decisions.md).

A stored check (`confirmations_nightly`) holds what the supplier confirmed per PO line only as
the check's display values (`Check.confirmed_value`, written by `fmt_qty` / `fmt_date`).
`promise_lines` reads them back into numbers, per PO line number:
- the quantity from the `Quantity` check, when it could be read (a hidden or blank one is None);
  a PO line confirmed as several deliveries has their sum;
- the date from the `Delivery date` checks: the LATEST delivery of the line (the full quantity is
  there only then), with the number of deliveries; a date the PDF text does not hold is None;
- several PO lines confirmed as ONE line ("PO lines 3+4") give one promise per line with the date
  and no quantity (the confirmed quantity is their sum: it cannot be split per line).
Dates are as the check compared them: as written (CONFIRMATION_SHIP_DAYS=0), kind `as_written`.

`decide` is the state machine. A document's state comes from its check's section
(`mismatched`, `matched`, `to_check`) and the last action recorded on it (append-only rows:
`confirmed`, `ignored`, `undone`):
- `auto_record`: only a `matched` document never acted on (an undo is never redone by the
  machine), with the setting on, at least one promise line with a date, and no bridge assumption
  (`AUTO_BLOCKING_NOTES`: the order or the pairing was assumed, so a planner looks first);
- `record` (the planner's "Record supplier's values"): any section; `to_check` needs a reason;
  nothing to record (no PO, no value) is refused; already confirmed = nothing to do;
- `ignore` ("not a confirmation / ignore"): `to_check` only; confirmed must be undone first;
- `undo`: a confirmed or ignored document goes back to its check's section; else nothing to do.
"Nothing to do" is the idempotent answer to a repeated click; a refusal names a code only.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from steps.s03_po_line.confirmation_check import parse_date, to_float

Section = Literal["mismatched", "matched", "to_check"]
RecordedState = Literal["confirmed", "ignored", "undone"]
RecordSource = Literal["auto", "planner"]
DocState = Literal[
    "confirmed_auto", "confirmed_planner", "mismatched", "matched", "to_check", "ignored"
]
Action = Literal["auto_record", "record", "ignore", "undo"]
Refusal = Literal["reason_required", "nothing_to_record", "not_to_check", "undo_first"]

DATE_KIND = "as_written"
"""The check compares the dates as the supplier wrote them (CONFIRMATION_SHIP_DAYS=0)."""
AUTO_BLOCKING_NOTES = frozenset(
    {"series_assumed", "paired_single_line", "order_by_items", "order_by_document_year"}
)
"""Bridge notes (`confirmation_bridge.NOTE_TEXT`): the order or the pairing was assumed."""

_LINE_LABEL = re.compile(r"^PO lines? ([0-9+]+)$")
_SPLIT = re.compile(r"\s*\(split over \d+ deliveries\)\s*$")


@dataclass(frozen=True)
class PromiseLine:
    """What the supplier confirmed for one PO line (see the module doc)."""

    line_no: int
    confirmed_qty: float | None
    confirmed_date: date | None
    deliveries: int


@dataclass(frozen=True)
class LastAction:
    """The newest recorded action on a document."""

    state: RecordedState
    source: RecordSource


@dataclass(frozen=True)
class Decision:
    """`write` = the rows to append (`state`, `source`); `noop` = nothing to do; `refuse`."""

    outcome: Literal["write", "noop", "refuse"]
    state: RecordedState | None = None
    source: RecordSource | None = None
    refusal: Refusal | None = None


NOOP = Decision("noop")


def section_of(row: Mapping[str, Any]) -> Section | None:
    """The list a stored check belongs to; None for a document that is not a confirmation."""
    if row["status"] == "not_confirmation":
        return None
    if row["status"] == "checked" and row["verdict"] == "mismatch":
        return "mismatched"
    if row["status"] == "checked" and row["verdict"] == "matched":
        return "matched"
    return "to_check"


def _line_nos(label: str) -> tuple[int, ...]:
    found = _LINE_LABEL.match(label.strip())
    if found is None:
        return ()
    return tuple(int(n) for n in found.group(1).split("+") if n)


def _qty(text: str) -> float | None:
    """`fmt_qty` read back: '1,200' -> 1200.0; 'not readable' -> None."""
    cleaned = _SPLIT.sub("", text).replace(",", "").strip()
    if not cleaned or not re.fullmatch(r"-?[0-9]+(\.[0-9]+)?", cleaned):
        return None
    return to_float(cleaned)


def promise_lines(result: Mapping[str, Any]) -> tuple[PromiseLine, ...]:
    """The promise per PO line of one stored check result (see the module doc), by line no."""
    qty: dict[int, float | None] = {}
    dates: dict[int, list[date]] = {}
    merged: set[int] = set()
    for check in result.get("checks", []):
        nos = _line_nos(str(check.get("po_line") or ""))
        if not nos:
            continue
        field = check.get("field")
        if field == "Quantity":
            value = _qty(str(check.get("confirmed_value") or ""))
            for no in nos:
                qty[no] = value if len(nos) == 1 else None
            if len(nos) > 1:
                merged.update(nos)
        elif field == "Delivery date":
            found = parse_date(check.get("confirmed_value"))
            for no in nos:
                dates.setdefault(no, [])
                if found is not None:
                    dates[no].append(found)
    out = []
    for no in sorted(qty.keys() | dates.keys()):
        days = dates.get(no, [])
        out.append(
            PromiseLine(
                line_no=no,
                confirmed_qty=None if no in merged else qty.get(no),
                confirmed_date=max(days) if days else None,
                deliveries=len(days),
            )
        )
    return tuple(out)


def recordable(lines: Sequence[PromiseLine]) -> bool:
    """At least one PO line with a confirmed quantity or date."""
    return any(p.confirmed_qty is not None or p.confirmed_date is not None for p in lines)


def doc_state(section: Section, last: LastAction | None) -> DocState:
    """What the Confirmations list shows for a document."""
    if last is None or last.state == "undone":
        return section
    if last.state == "ignored":
        return "ignored"
    return "confirmed_auto" if last.source == "auto" else "confirmed_planner"


def decide(
    action: Action,
    section: Section,
    last: LastAction | None,
    lines: Sequence[PromiseLine],
    *,
    reason: str | None = None,
    auto_on: bool = True,
    notes: Sequence[str] = (),
) -> Decision:
    """The state machine (see the module doc)."""
    current = None if last is None or last.state == "undone" else last.state
    has_reason = bool(reason and reason.strip())
    if action == "auto_record":
        dated = any(p.confirmed_date is not None for p in lines)
        if (
            auto_on
            and section == "matched"
            and last is None
            and dated
            and not AUTO_BLOCKING_NOTES.intersection(notes)
        ):
            return Decision("write", "confirmed", "auto")
        return NOOP
    if action == "record":
        if current == "confirmed":
            return NOOP
        if section == "to_check" and not has_reason:
            return Decision("refuse", refusal="reason_required")
        if not recordable(lines):
            return Decision("refuse", refusal="nothing_to_record")
        return Decision("write", "confirmed", "planner")
    if action == "ignore":
        if current == "ignored":
            return NOOP
        if section != "to_check":
            return Decision("refuse", refusal="not_to_check")
        if current == "confirmed":
            return Decision("refuse", refusal="undo_first")
        return Decision("write", "ignored", "planner")
    # undo
    if current is None:
        return NOOP
    return Decision("write", "undone", "planner")
