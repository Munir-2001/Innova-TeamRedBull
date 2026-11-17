# Step 3 · PO line: the planner group of a delay event: Late, Confirmed or Open question, from its
#   event type and its dates.
# Input -> output: event_type + new_date + the PO line's d_original -> late / confirmed /
#   open_question.
# Called by: innova_agent/pipeline/chain.py (DayItem.group), the Today API.
"""Planner groups (decisions.md, 16 Nov: "Planner groups come from code, not from the LLM").

The LLM's event types stay for extraction and labelling; planners see three groups derived here:
- **late**: the new date is later than the original promise -> action cards;
- **confirmed**: on time or earlier -> info list;
- **open_question**: a solicitation (someone asks for a date) -> waiting.

The type and the lateness are different questions: a confirmation can be late, so the group is
decided by dates, except for a solicitation, whose date is the date asked for, not a promise.
The dates are the engine's: the announced arrival (step 4 `delayed_arrivals` in `announced`
mode: ship days added, the last part of a split, no re-slip), passed in by the caller as
`new_date`, and the PO line's `d_original`; never the line's current due date. A ship date on
the promise day therefore counts as late (the goods arrive after it).

A missing date never hides an event from the action cards when there is something to act on:
- no `new_date`: nothing was promised, so the event waits for an answer -> `open_question`;
- no `d_original`: lateness cannot be ruled out -> `late`.

Predicted events (risk model, no email) go through the same rule: their `new_date` is
`d_original` + at least one day (`s08_supplier_score/predicted.py`), so they are `late`.
"""

from datetime import date
from typing import Literal

PlannerGroup = Literal["late", "confirmed", "open_question"]

PLANNER_GROUPS: tuple[PlannerGroup, ...] = ("late", "confirmed", "open_question")
"""Display order of the groups: the action cards first."""

OPEN_QUESTION_TYPES = frozenset({"solicitation"})
"""Event types that ask for a date rather than give one."""


# Step 3 · PO line:
def planner_group(
    event_type: str | None, new_date: date | None, d_original: date | None
) -> PlannerGroup:
    """The planner group of one event (see the module doc for the missing-date rules)."""
    if event_type is not None and event_type.strip().lower() in OPEN_QUESTION_TYPES:
        return "open_question"
    if new_date is None:
        return "open_question"
    if d_original is None or new_date > d_original:
        return "late"
    return "confirmed"
