# Step 9 · Proposal: the 20 synthetic eval cases of the daily run.
# Input -> output: synthetic package -> evals/delay_cases.jsonl.
# Called by: make eval-cases.
"""The 20 synthetic delay cases (`system/evals/delay_cases.jsonl`, docs/reference/agent-plan.md §8,
#11).

`build_cases(data, cases_truth, work_dir)` picks the cases on a synthetic package and records
what the daily pipeline (default options) gives for each: one dict per case with `name`, `kind`
(`named` / `new`), `source`, `as_of`, `package` (`default` or a `copy:` kind, `case_copies.py`),
the `selector` and the `expected` fields.

Named cases (15): the generator's cases (`truth/chain_cases.json`) exercised by a delay event,
in this order: the cases with an `email_id` (their first event), `risk_predicted` (a predicted
item at its anchor Monday), then the cases matched on a PO key or an item (first unused event of
that item). Fewer than 15 -> background events picked by a distinct property (`FILLS`).
New cases (5): `NEW_CASES`, each the first unused event with the property, else a package copy.
"""

from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from innova_agent.evals.case_copies import COPY_LOW_CONFIDENCE, COPY_POOR_SUPPLIER
from innova_agent.evals.case_runner import (
    CaseError,
    CaseRunner,
    event_key,
    record,
)
from innova_agent.pipeline.models import DayItem
from steps.shared.data.base import PoLineKey, Row
from steps.shared.data.contract_data import ContractData

NAMED_TARGET = 15
NEW_CASES = (
    "no_demand",
    "high_no_cover",
    "medium_poor_supplier",
    "ask_partial",
    "low_confidence_link",
)
PREDICTED_CASE = "risk_predicted"
MIN_SUPPLIER_LINES = 3
"""The poor-supplier copy needs a supplier with at least this many receipts before the email."""
ITEM_FIELDS = ("item", "child", "until", "from")
"""Fields of a generator case that name a delayed item (`po_line` names a PO key)."""

Pick = Callable[[DayItem], bool]
FILLS: tuple[tuple[str, Pick], ...] = (
    ("multi_level_link", lambda i: any(link.level >= 2 for link in i.impact.links)),
    (
        "bom_only_demand",
        lambda i: bool(i.impact.links) and all(x.demand_source == "bom" for x in i.impact.links),
    ),
    (
        "already_shipped_link",
        lambda i: any(x.customer_link_source == "already_shipped" for x in i.impact.links),
    ),
    ("two_part_split", lambda i: i.event.split_status == "split"),
)


# ---- named cases -------------------------------------------------------------------------------
def _po_key(case: dict[str, Any]) -> PoLineKey | None:
    value = case.get("po_line")
    if isinstance(value, list) and len(value) == 4:
        return (str(value[0]), str(value[1]), str(value[2]), str(value[3]))
    return None


def _items(case: dict[str, Any]) -> set[str]:
    return {str(case[f]) for f in ITEM_FIELDS if isinstance(case.get(f), str)}


def _email_named(truth: dict[str, Any], events: list[Row]) -> list[tuple[str, Row]]:
    out = []
    for name, case in truth.items():
        if not isinstance(case, dict) or "email_id" not in case:
            continue
        found = [e for e in events if str(e["email_id"]) == str(case["email_id"])]
        if found:
            out.append((name, found[0]))
    return out


def _item_named(truth: dict[str, Any], events: list[Row], used: set[int]) -> list[tuple[str, Row]]:
    out = []
    for name, case in truth.items():
        if not isinstance(case, dict) or "email_id" in case or name == PREDICTED_CASE:
            continue
        key, items = _po_key(case), _items(case)
        found = [
            e
            for e in events
            if int(e["event_id"]) not in used
            and ((key is not None and event_key(e) == key) or str(e["item"]) in items)
        ]
        if found:
            used.add(int(found[0]["event_id"]))
            out.append((name, found[0]))
    return out


def _named(runner: CaseRunner, truth: dict[str, Any], used: set[int]) -> list[dict[str, Any]]:
    events = runner.real_events()
    email = _email_named(truth, events)
    used.update(int(e["event_id"]) for _, e in email)
    out = [record(name, "named", runner.announced(e)) for name, e in email]
    if isinstance(truth.get(PREDICTED_CASE), dict):
        case = truth[PREDICTED_CASE]
        key = (str(case["a"]), str(case["s"]), str(case["n"]), str(case["r"]))
        item = runner.predicted(date.fromisoformat(str(case["as_of"])), key)
        out.append(record(PREDICTED_CASE, "named", item))
    out += [record(n, "named", runner.announced(e)) for n, e in _item_named(truth, events, used)]
    return out[:NAMED_TARGET]


def _fills(runner: CaseRunner, used: set[int], missing: int) -> list[dict[str, Any]]:
    """Up to `missing` background events, one per property in turn (`FILLS`), named after the
    property (`<property>_2`, ... on later rounds)."""
    out: list[dict[str, Any]] = []
    for round_no in range(1, missing + 1):
        found = False
        for name, pick in FILLS:
            if len(out) == missing:
                return out
            item = runner.first_announced(pick, used)
            if item is not None:
                used.add(item.event_id)
                out.append(record(name if round_no == 1 else f"{name}_{round_no}", "new", item))
                found = True
        if not found:
            raise CaseError(f"only {len(out)} background events for {missing} fill-ins")
    return out


# ---- new cases ---------------------------------------------------------------------------------
def _no_demand(runner: CaseRunner, used: set[int]) -> DayItem:
    item = runner.first_announced(lambda i: i.impact.summary.demands == 0, used)
    if item is not None:
        return item
    day = runner.first_event_day()
    while day <= runner.data.export_date:
        for found in runner.scoring_day_items(day):
            if found.source == "predicted" and found.impact.summary.demands == 0:
                return found
        day += timedelta(days=1)
    raise CaseError("no_demand: no event and no predicted line without demand")


def _poor_rule(item: DayItem) -> bool:
    s = item.impact.summary
    return item.urgency == "Medium" and s.demands_hit == 0 and s.demands > 0


def _poor_supplier(runner: CaseRunner, used: set[int], work_dir: Path) -> dict[str, Any]:
    item = runner.first_announced(_poor_rule, used)
    if item is not None:
        used.add(item.event_id)
        return record("medium_poor_supplier", "new", item)
    for cand in runner.announced_items(used):
        s = cand.impact.summary
        if cand.proposal.action != "accept" or s.demands == 0 or cand.link_by_hand:
            continue
        if cand.supplier.n_lines < MIN_SUPPLIER_LINES:
            continue
        copy = runner.copy(COPY_POOR_SUPPLIER, cand, work_dir)
        moved = copy.announced(copy.event_of(cand))
        if _poor_rule(moved):
            used.add(cand.event_id)
            return record("medium_poor_supplier", "new", moved, COPY_POOR_SUPPLIER)
    raise CaseError("medium_poor_supplier: no candidate turns Medium on the copy")


def _low_confidence(runner: CaseRunner, used: set[int], work_dir: Path) -> dict[str, Any]:
    item = runner.first_announced(lambda i: i.link_by_hand, used)
    if item is not None:
        used.add(item.event_id)
        return record("low_confidence_link", "new", item)
    single = runner.single_event_emails()
    for cand in runner.announced_items(used):
        if cand.proposal.action == "accept" or cand.event.email_id not in single:
            continue
        copy = runner.copy(COPY_LOW_CONFIDENCE, cand, work_dir)
        used.add(cand.event_id)
        return record(
            "low_confidence_link", "new", copy.announced(copy.event_of(cand)), COPY_LOW_CONFIDENCE
        )
    raise CaseError("low_confidence_link: no candidate event")


def _new(runner: CaseRunner, used: set[int], work_dir: Path) -> list[dict[str, Any]]:
    def take(name: str, pick: Pick) -> dict[str, Any]:
        item = runner.first_announced(pick, used)
        if item is None:
            raise CaseError(f"{name}: no event with the property")
        used.add(item.event_id)
        return record(name, "new", item)

    no_demand = _no_demand(runner, used)
    if no_demand.source == "announced":
        used.add(no_demand.event_id)
    high = take("high_no_cover", lambda i: i.urgency == "High" and _no_cover(i))
    poor = _poor_supplier(runner, used, work_dir)
    partial = take("ask_partial", lambda i: i.proposal.action == "ask_partial")
    low = _low_confidence(runner, used, work_dir)
    return [record("no_demand", "new", no_demand), high, poor, partial, low]


def _no_cover(item: DayItem) -> bool:
    return any(link.cover_new is None for link in item.impact.links)


def build_cases(
    data: ContractData, cases_truth: dict[str, Any], work_dir: Path
) -> list[dict[str, Any]]:
    """The 20 cases (see the module doc). Package copies are written under `work_dir`."""
    runner = CaseRunner(data)
    used: set[int] = set()
    try:
        named = _named(runner, cases_truth, used)
        named += _fills(runner, used, NAMED_TARGET - len(named))
        cases = named + _new(runner, used, work_dir)
    finally:
        runner.close()
    names = [c["name"] for c in cases]
    if len(set(names)) != len(names):
        raise CaseError("case names are not unique")
    return cases
