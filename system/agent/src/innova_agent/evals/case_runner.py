# Step 9 · Proposal: runs the daily pipeline over one package, cached per day, to pick the eval
#   cases.
# Input -> output: package + day -> DailyRun.
# Called by: evals/cases.py.
"""`CaseRunner`: the daily pipeline over one package, cached per day, for picking and recording the
eval cases (`cases.py`). Every recorded item comes from a run with the default options on the
case's `as_of`; scans over all events use runs without the predicted list (an announced item's
values do not depend on it) and re-read the picked item from the default run."""

from collections import Counter
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

from innova_agent.evals.case_copies import make_copy
from innova_agent.pipeline.models import DailyRun, DayItem
from innova_agent.pipeline.options import PipelineOptions
from innova_agent.pipeline.run import run_daily_triage
from steps.s08_supplier_score.predicted import PREDICTED_EVENT_ID_BASE
from steps.shared.data.base import PoLineKey, Row, norm_key
from steps.shared.data.contract_data import ContractData

DEFAULT_PACKAGE = "default"
SCAN_OPTIONS = PipelineOptions(include_predicted=False)


class CaseError(LookupError):
    """A case cannot be found or built on the package."""


def event_key(row: Row) -> PoLineKey:
    return norm_key((str(row["a"]), str(row["s"] or ""), str(row["n"]), str(row["r"])))


def _item_key(item: DayItem) -> PoLineKey:
    return norm_key(item.event.po_line.key)


def selector(item: DayItem) -> dict[str, Any]:
    key = list(item.event.po_line.key)
    if item.source == "predicted":
        return {"po_line": key}
    return {"email_id": item.event.email_id, "line_no": item.event.line_no, "po_line": key}


def expected(item: DayItem) -> dict[str, Any]:
    s = item.impact.summary
    return {
        "tools_called": list(item.tools_called),
        "action": item.proposal.action,
        "urgency": item.urgency,
        "short_qty": s.short_qty,
        "worst_slack": s.worst_slack,
        "customer_lines_hit": s.customer_lines_hit,
        "demands_hit": s.demands_hit,
        "demands": s.demands,
        "link_by_hand": item.link_by_hand,
        "drafted": item.draft is not None,
    }


def record(name: str, kind: str, item: DayItem, package: str = DEFAULT_PACKAGE) -> dict[str, Any]:
    """One jsonl case."""
    return {
        "name": name,
        "kind": kind,
        "source": item.source,
        "as_of": item.as_of.isoformat(),
        "package": package,
        "selector": selector(item),
        "expected": expected(item),
    }


def find_item(run: DailyRun, case: dict[str, Any]) -> DayItem:
    """The run's item for a case's `source` and `selector`."""
    sel = case["selector"]
    a, s, n, r = (str(k) for k in sel["po_line"])
    key = norm_key((a, s, n, r))
    found = [
        i
        for i in run.items
        if i.source == case["source"]
        and _item_key(i) == key
        and (
            i.source == "predicted"
            or (i.event.email_id == sel["email_id"] and i.event.line_no == sel["line_no"])
        )
    ]
    if len(found) != 1:
        raise CaseError(f"case {case['name']}: {len(found)} matching items")
    return found[0]


class CaseRunner:
    def __init__(self, data: ContractData) -> None:
        self.data = data
        self._runs: dict[tuple[date, bool], DailyRun] = {}
        self._copies: list[CaseRunner] = []

    def run(self, as_of: date, scan: bool = False) -> DailyRun:
        if (as_of, scan) not in self._runs:
            options = SCAN_OPTIONS if scan else PipelineOptions()
            self._runs[(as_of, scan)] = run_daily_triage(self.data, as_of, options)
        return self._runs[(as_of, scan)]

    def real_events(self) -> list[Row]:
        events = [e for e in self.data.events() if int(e["event_id"]) < PREDICTED_EVENT_ID_BASE]
        return sorted(events, key=lambda e: int(e["event_id"]))

    def first_event_day(self) -> date:
        first: date = min(e["as_of"] for e in self.real_events())
        return first

    def announced(self, event: Row) -> DayItem:
        """The event's item in the default run of its day."""
        for item in self.run(event["as_of"]).items:
            if item.source == "announced" and item.event_id == int(event["event_id"]):
                return item
        raise CaseError(f"event {event['event_id']}: not in its day's run")

    def predicted(self, as_of: date, key: PoLineKey) -> DayItem:
        for item in self.run(as_of).items:
            if item.source == "predicted" and _item_key(item) == norm_key(key):
                return item
        raise CaseError(f"predicted line not selected on {as_of.isoformat()}")

    def announced_items(self, used: set[int]) -> list[DayItem]:
        """Every unused announced item (scan runs), by event id."""
        days = sorted({e["as_of"] for e in self.real_events()})
        items = [i for d in days for i in self.run(d, scan=True).items if i.event_id not in used]
        return sorted(items, key=lambda i: i.event_id)

    def first_announced(self, pick: Callable[[DayItem], bool], used: set[int]) -> DayItem | None:
        for item in self.announced_items(used):
            if pick(item):
                return self.announced(self.event_of(item))
        return None

    def scoring_day_items(self, day: date) -> list[DayItem]:
        """The predicted items of `day` when it is a scoring date of the default set, by rank."""
        scores = self.data.risk_scores(day, PipelineOptions().risk_scored_by)
        if not scores or scores[0]["as_of"] != day:
            return []
        items = [i for i in self.run(day).items if i.predicted is not None]
        return sorted(items, key=lambda i: i.predicted.rank if i.predicted else 0)

    def single_event_emails(self) -> set[str]:
        counts = Counter(str(e["email_id"]) for e in self.real_events())
        return {email for email, n in counts.items() if n == 1}

    def event_of(self, item: DayItem) -> Row:
        """This package's event row for an item of the same event (any package)."""
        for event in self.real_events():
            if (
                str(event["email_id"]) == item.event.email_id
                and int(event["line_no"]) == item.event.line_no
                and event_key(event) == _item_key(item)
            ):
                return event
        raise CaseError("event not found in this package")

    def copy(self, kind: str, item: DayItem, work_dir: Path) -> "CaseRunner":
        """A runner over a package copy (`case_copies.make_copy`) targeting the item's event."""
        package_dir = self.data.package.root.parent
        out = make_copy(
            package_dir,
            work_dir / f"{kind.replace(':', '_')}_{item.event_id}",
            kind,
            item.event.email_id,
            item.event.line_no,
            item.event.po_line.key,
        )
        runner = CaseRunner(ContractData(out))
        self._copies.append(runner)
        return runner

    def close(self) -> None:
        for runner in self._copies:
            runner.close()
            runner.data.close()
