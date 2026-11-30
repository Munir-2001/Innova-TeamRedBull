"""The confirmation flow's rules (`steps/s03_po_line/confirmed_promise.py`), table-driven: the
promise read back from a stored check, the document's state, and what each action may do.
Invented values only."""

import datetime as dt
from typing import Any

import pytest

from steps.s03_po_line.confirmation_check import fmt_date, fmt_qty
from steps.s03_po_line.confirmed_promise import (
    Action,
    LastAction,
    PromiseLine,
    Section,
    decide,
    doc_state,
    promise_lines,
    recordable,
    section_of,
)

D1, D2, D3 = dt.date(2025, 3, 10), dt.date(2025, 3, 24), dt.date(2025, 4, 2)


def _check(po_line: str, field: str, confirmed: str, status: str = "ok") -> dict[str, Any]:
    return {
        "line": "x",
        "po_line": po_line,
        "field": field,
        "po_value": "",
        "confirmed_value": confirmed,
        "status": status,
        "delta": "",
        "conf_index": 0,
    }


def test_promise_of_a_plain_line() -> None:
    result = {
        "checks": [
            _check("PO line 1", "Quantity", fmt_qty(1200.0)),
            _check("PO line 1", "Unit price", "€3.10"),
            _check("PO line 1", "Delivery date", fmt_date(D1)),
            _check("PO line 2", "Quantity", fmt_qty(5.5)),
            _check("PO line 2", "Delivery date", fmt_date(D2) + " (from the email)", "mismatch"),
        ]
    }
    assert promise_lines(result) == (
        PromiseLine(1, 1200.0, D1, 1),
        PromiseLine(2, 5.5, D2, 1),
    )


def test_split_deliveries_sum_and_take_the_latest_date() -> None:
    result = {
        "checks": [
            _check("PO line 3", "Quantity", fmt_qty(600.0) + " (split over 2 deliveries)"),
            _check("PO line 3", "Delivery date", fmt_date(D3)),
            _check("PO line 3", "Delivery date", fmt_date(D1)),
        ]
    }
    assert promise_lines(result) == (PromiseLine(3, 600.0, D3, 2),)


def test_merged_lines_get_the_date_but_no_quantity() -> None:
    result = {
        "checks": [
            _check("PO lines 4+5", "Quantity", fmt_qty(900.0)),
            _check("PO lines 4+5", "Delivery date", fmt_date(D2)),
        ]
    }
    assert promise_lines(result) == (PromiseLine(4, None, D2, 1), PromiseLine(5, None, D2, 1))


@pytest.mark.parametrize(
    ("qty", "date", "want"),
    [
        ("not readable", "not stated", PromiseLine(1, None, None, 0)),
        ("not in the PDF text", "not in the PDF text", PromiseLine(1, None, None, 0)),
        (fmt_qty(10.0), "not stated", PromiseLine(1, 10.0, None, 0)),
        ("not readable", fmt_date(D1), PromiseLine(1, None, D1, 1)),
    ],
)
def test_values_not_read_are_none(qty: str, date: str, want: PromiseLine) -> None:
    result = {
        "checks": [
            _check("PO line 1", "Quantity", qty, "unknown"),
            _check("PO line 1", "Delivery date", date, "unknown"),
        ]
    }
    assert promise_lines(result) == (want,)


def test_no_result_or_no_po_line_gives_nothing() -> None:
    assert promise_lines({}) == ()
    assert promise_lines({"checks": [_check("Item", "Item", "D")]}) == ()
    assert not recordable(())
    assert not recordable((PromiseLine(1, None, None, 0),))
    assert recordable((PromiseLine(1, 3.0, None, 0),))


@pytest.mark.parametrize(
    ("status", "verdict", "want"),
    [
        ("checked", "mismatch", "mismatched"),
        ("checked", "matched", "matched"),
        ("checked", "to_check", "to_check"),
        ("checked", "not_checked", "to_check"),
        ("to_check", None, "to_check"),
        ("not_confirmation", None, None),
    ],
)
def test_section_of(status: str, verdict: str | None, want: str | None) -> None:
    assert section_of({"status": status, "verdict": verdict}) == want


AUTO = LastAction("confirmed", "auto")
BY_PLANNER = LastAction("confirmed", "planner")
IGNORED = LastAction("ignored", "planner")
UNDONE = LastAction("undone", "planner")


@pytest.mark.parametrize(
    ("section", "last", "want"),
    [
        ("matched", None, "matched"),
        ("matched", AUTO, "confirmed_auto"),
        ("matched", UNDONE, "matched"),
        ("mismatched", BY_PLANNER, "confirmed_planner"),
        ("mismatched", None, "mismatched"),
        ("to_check", IGNORED, "ignored"),
        ("to_check", UNDONE, "to_check"),
    ],
)
def test_doc_state(section: Section, last: LastAction | None, want: str) -> None:
    assert doc_state(section, last) == want


LINES = (PromiseLine(1, 10.0, D1, 1),)
QTY_ONLY = (PromiseLine(1, 10.0, None, 0),)
NONE: tuple[PromiseLine, ...] = ()

# (id, action, section, last, lines, reason, auto_on, notes, outcome, state, source, refusal)
CASES: list[tuple[Any, ...]] = [
    # auto-record: only matched, never acted on, setting on, a date, no assumption
    ("auto matched", "auto_record", "matched", None, LINES, None, True, (),
     "write", "confirmed", "auto", None),
    ("auto setting off", "auto_record", "matched", None, LINES, None, False, (),
     "noop", None, None, None),
    ("auto mismatch", "auto_record", "mismatched", None, LINES, None, True, (),
     "noop", None, None, None),
    ("auto to check", "auto_record", "to_check", None, LINES, None, True, (),
     "noop", None, None, None),
    ("auto after undo", "auto_record", "matched", UNDONE, LINES, None, True, (),
     "noop", None, None, None),
    ("auto twice", "auto_record", "matched", AUTO, LINES, None, True, (),
     "noop", None, None, None),
    ("auto no date", "auto_record", "matched", None, QTY_ONLY, None, True, (),
     "noop", None, None, None),
    ("auto series assumed", "auto_record", "matched", None, LINES, None, True,
     ("series_assumed",), "noop", None, None, None),
    # record (the planner)
    ("record mismatch", "record", "mismatched", None, LINES, None, True, (),
     "write", "confirmed", "planner", None),
    ("record mismatch with reason", "record", "mismatched", None, LINES, "ok", True, (),
     "write", "confirmed", "planner", None),
    ("record twice", "record", "mismatched", BY_PLANNER, LINES, None, True, (),
     "noop", None, None, None),
    ("record on auto", "record", "matched", AUTO, LINES, None, True, (),
     "noop", None, None, None),
    ("record after undo", "record", "matched", UNDONE, LINES, None, True, (),
     "write", "confirmed", "planner", None),
    ("record to check, no reason", "record", "to_check", None, LINES, None, True, (),
     "refuse", None, None, "reason_required"),
    ("record to check, blank reason", "record", "to_check", None, LINES, "  ", True, (),
     "refuse", None, None, "reason_required"),
    ("record to check, reason", "record", "to_check", None, LINES, "seen the PDF", True, (),
     "write", "confirmed", "planner", None),
    ("record nothing", "record", "to_check", None, NONE, "seen the PDF", True, (),
     "refuse", None, None, "nothing_to_record"),
    ("record ignored", "record", "to_check", IGNORED, LINES, "after all", True, (),
     "write", "confirmed", "planner", None),
    # ignore: to check only
    ("ignore to check", "ignore", "to_check", None, NONE, None, True, (),
     "write", "ignored", "planner", None),
    ("ignore twice", "ignore", "to_check", IGNORED, NONE, None, True, (),
     "noop", None, None, None),
    ("ignore mismatch", "ignore", "mismatched", None, LINES, None, True, (),
     "refuse", None, None, "not_to_check"),
    ("ignore confirmed", "ignore", "to_check", BY_PLANNER, LINES, None, True, (),
     "refuse", None, None, "undo_first"),
    # undo: a confirmed or ignored document only
    ("undo auto", "undo", "matched", AUTO, LINES, None, True, (),
     "write", "undone", "planner", None),
    ("undo planner", "undo", "mismatched", BY_PLANNER, LINES, None, True, (),
     "write", "undone", "planner", None),
    ("undo ignored", "undo", "to_check", IGNORED, NONE, None, True, (),
     "write", "undone", "planner", None),
    ("undo nothing", "undo", "mismatched", None, LINES, None, True, (),
     "noop", None, None, None),
    ("undo twice", "undo", "matched", UNDONE, LINES, None, True, (),
     "noop", None, None, None),
]  # fmt: skip


@pytest.mark.parametrize(
    (
        "action",
        "section",
        "last",
        "lines",
        "reason",
        "auto_on",
        "notes",
        "outcome",
        "state",
        "source",
        "refusal",
    ),
    [c[1:] for c in CASES],
    ids=[c[0] for c in CASES],
)
def test_decide(
    action: Action,
    section: Section,
    last: LastAction | None,
    lines: tuple[PromiseLine, ...],
    reason: str | None,
    auto_on: bool,
    notes: tuple[str, ...],
    outcome: str,
    state: str | None,
    source: str | None,
    refusal: str | None,
) -> None:
    got = decide(action, section, last, lines, reason=reason, auto_on=auto_on, notes=notes)
    assert (got.outcome, got.state, got.source, got.refusal) == (outcome, state, source, refusal)
