# Step 8 · Supplier score: turns the week's top risk scores into pseudo delay events that enter at
#   step 3 without an email ("our estimate").
# Input -> output: risk_scores + open po_lines -> predicted pseudo-events.
# Called by: innova_agent/pipeline/run.py, the assistant context, the evidence workload.
"""Predicted-late PO lines (docs/reference/agent-plan.md §4): the week's `risk_scores` list ->
pseudo-events.

Selection: the latest scoring Monday on or before `as_of` of the set `scored_by` (default: the
honest set); `top_k` = the first k rows (sorted by p_late desc), `p_min` = rows with
`p_late >= p_min`. Kept only while the line is ordered and still open at `as_of`, with open qty
> 0, and with no delay event sent on or before `as_of` for the same key (the announced path
covers those). Rank = position in the kept list, 1 = highest p_late.

Each kept line becomes one row in the engine's `events` shape so the ported engine computes its
demands and other supply (`ChainData.engine_tables_for`): no new impact logic. The pseudo-event's
`new_date` = `d_original` + max(ceil(expected_slip_days or 0), 1) days, and never before the day
after `as_of` (the line is still open, so it cannot arrive earlier), is **our estimate** of the
arrival, never an ERP date (nothing is written anywhere).
"""

import math
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field

from steps.shared.data.base import ChainData, Row, norm_key, open_qty
from steps.shared.engine.keys import event_key

PREDICTED_EVENT_TYPE = "predicted_late"
MIN_SLIP_DAYS = 1
"""A predicted line is late by at least one day, even when the model gives no slip."""

PREDICTED_EVENT_ID_BASE = 1_000_000
"""Predicted items get event ids from here, so they never collide with the engine's ids."""


class RiskOptions(Protocol):
    """The knobs of the selection (the daily run's `PipelineOptions` carries them)."""

    @property
    def risk_scored_by(self) -> str: ...
    @property
    def risk_selection(self) -> str: ...
    @property
    def risk_top_k(self) -> int: ...
    @property
    def risk_p_min(self) -> float: ...


class PredictedLine(BaseModel):
    """A risk_scores row selected for the day (top-k or p >= p_min), before the chain."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    as_of: date = Field(description="the scoring date (a Monday)")
    p_late: float
    expected_slip_days: float | None
    top_reasons: tuple[str, ...]
    scored_by: str
    model_version: str
    rank: int = Field(description="1 = highest p_late of the selected set")


@dataclass(frozen=True)
class Selected:
    """A kept risk_scores row: the scores, the PO line as of the run, the pseudo-event."""

    predicted: PredictedLine
    line: Row
    event: Row


def _key(row: Row) -> tuple[str, str, str, str]:
    return norm_key((str(row["a"]), str(row["s"] or ""), str(row["n"]), str(row["r"])))


def _announced_keys(data: ChainData, as_of: date) -> set[tuple[str, str, str, str]]:
    return {_key(e) for e in data.events() if e["as_of"] <= as_of and e.get("n") is not None}


def _choose(rows: list[Row], options: RiskOptions) -> list[Row]:
    if options.risk_selection == "top_k":
        return rows[: options.risk_top_k]
    return [r for r in rows if float(r["p_late"]) >= options.risk_p_min]


def _open_line(data: ChainData, score: Row, as_of: date) -> Row | None:
    line = data.po_line(_key(score), as_of)
    if line is None or line.get("received") or open_qty(line) <= 0:
        return None
    return line


def slip_days(expected_slip_days: float | None) -> int:
    """Days added to `d_original` for the pseudo-event's estimated arrival."""
    return max(math.ceil(expected_slip_days or 0), MIN_SLIP_DAYS)


def pseudo_event(score: Row, line: Row, as_of: date, rank: int) -> Row:
    """One row in `reference.schema.EVENT_COLUMNS` shape for a predicted-late line."""
    new_date = max(
        line["d_original"] + timedelta(days=slip_days(score.get("expected_slip_days"))),
        as_of + timedelta(days=1),
    )
    return line_event(
        line,
        as_of,
        new_date,
        event_id=PREDICTED_EVENT_ID_BASE + rank,
        email_id=f"risk:{score['as_of'].isoformat()}",
        line_no=rank,
        event_type=PREDICTED_EVENT_TYPE,
    )


def line_event(
    line: Row,
    as_of: date,
    new_date: date,
    *,
    event_id: int,
    email_id: str,
    line_no: int,
    event_type: str,
) -> Row:
    """The open PO line `line` arriving on `new_date` (an arrival date) as known on `as_of`, as
    one row in `reference.schema.EVENT_COLUMNS` shape. Shared by the predicted lines and the
    confirmation reply (a confirmed date later than the line's original date)."""
    return {
        "event_id": event_id,
        # a rank of the week's list, like event_id: decisions on it are read per day anyway
        "event_key": event_key(email_id, line_no, "line"),
        "email_id": email_id,
        "line_no": line_no,
        "as_of": as_of,
        "event_type": event_type,
        "event_scope": "line",
        "match_confidence": "high",  # the key is exact: no email to link
        **{c: line[c] for c in ("a", "s", "n", "r", "item")},
        "po_supplier": line["supplier"],
        "qty_used": open_qty(line),
        "po_qty": float(line["qty"]),
        "d_original": line["d_original"],
        "new_date": new_date,
        "date_kind": "arrival",
        "slip_days_vs_original": (new_date - line["d_original"]).days,
        "t_po_received": None,
        "qty_now": None,
        "date_now": None,
        "qty_later": None,
        "date_later": None,
        "split_status": "none",
        "po_line_value": line.get("line_value"),
        "po_line_qty": line.get("qty"),
    }


def _predicted_line(score: Row, rank: int) -> PredictedLine:
    reasons = str(score.get("top_reasons") or "")
    return PredictedLine(
        as_of=score["as_of"],
        p_late=float(score["p_late"]),
        expected_slip_days=score.get("expected_slip_days"),
        top_reasons=tuple(r for r in reasons.split(";") if r),
        scored_by=str(score["scored_by"]),
        model_version=str(score.get("model_version") or ""),
        rank=rank,
    )


@dataclass(frozen=True)
class Selection:
    scoring_date: date | None  # the Monday the list came from; None = no list for the set
    lines: tuple[Selected, ...]


def select_predicted(data: ChainData, as_of: date, options: RiskOptions) -> Selection:
    """The day's predicted-late lines (see the module doc), ranked."""
    scores = data.risk_scores(as_of, options.risk_scored_by)
    announced = _announced_keys(data, as_of)
    kept: list[tuple[Row, Row]] = []
    for score in _choose(scores, options):
        line = _open_line(data, score, as_of) if _key(score) not in announced else None
        if line is not None:
            kept.append((score, line))
    return Selection(
        scoring_date=scores[0]["as_of"] if scores else None,
        lines=tuple(
            Selected(_predicted_line(score, rank), line, pseudo_event(score, line, as_of, rank))
            for rank, (score, line) in enumerate(kept, start=1)
        ),
    )
