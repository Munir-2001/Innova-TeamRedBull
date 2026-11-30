"""The planner-case rules (25 Nov 2026), each post-parity and setting-driven: past-due demand,
overdue supply, the need-date basis, `accept_until` and ship days per supplier. Hand-built rows as
`test_reference_impact` (as_of 10 Jan 2026, original 20 Jan, new 10 Feb, 100 pieces), plus whole
runs on the generated fixtures: at the parity values the outputs equal the reference's."""

import random
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
import pytest

from steps.pipeline.impact_event import impact_event
from steps.s04_new_date.arrival import Arrival, arrival_date, parse_ship_days, ship_days_for
from steps.s06_production_orders.demand import NEED_BASIS_UNAVAILABLE
from steps.s09_proposal.accept_until import accept_until
from steps.shared.contract import schema as cs
from steps.shared.engine.run import RunResult, run_reference
from steps.shared.engine.schema import EngineConfig
from tests.test_reference_impact import AS_OF, NEW, ORIGINAL, SUPPLIER, by_pn, ev, link
from tests.tools_helpers import make_package

D = date
Row = dict[str, Any]
PARITY = EngineConfig()
SEPARATE = EngineConfig(past_due_demand="separate")
EXCLUDE = EngineConfig(past_due_demand="exclude")
AT_AS_OF = EngineConfig(overdue_supply="at_as_of")
APP_DEFAULTS = EngineConfig(past_due_demand="separate", overdue_supply="at_as_of")
HORIZON_END = AS_OF + timedelta(days=PARITY.cover_horizon_days)


# ---- 1. past-due demand -------------------------------------------------------------------------
@dataclass(frozen=True)
class PastDue:
    cfg: EngineConfig
    links: list[Row]
    other: list[Arrival]
    delays: dict[str, int]  # per production order in impact_links
    already_short: dict[str, bool | None]  # the impact_links column per production order
    event: dict[str, Any]  # expected impact_events values


def past_and_future() -> list[Row]:
    """A needed 5 Jan (before as_of, inside the reference's 7-day lookback), B needed 25 Jan."""
    return [
        link(pn="A", need_date=D(2026, 1, 5), qty_needed=10.0),
        link(pn="B", need_date=D(2026, 1, 25), qty_needed=10.0),
    ]


SUPPLY_12_JAN = [(D(2026, 1, 12), 10.0)]  # another open PO line, 10 pieces on 12 Jan

PAST_DUE_CASES = {
    "include (parity): the past need is judged and hit": PastDue(
        PARITY,
        past_and_future(),
        [],
        {"A": 21, "B": 16},
        {"A": None, "B": None},
        {"demands": 2, "demands_hit": 2, "already_short_demands": None, "already_short_qty": None},
    ),
    "separate: the past need is already short, never a hit": PastDue(
        SEPARATE,
        past_and_future(),
        [],
        {"A": 0, "B": 16},
        {"A": True, "B": False},
        {"demands": 2, "demands_hit": 1, "already_short_demands": 1, "already_short_qty": 10.0},
    ),
    "exclude: the past need is dropped": PastDue(
        EXCLUDE,
        past_and_future(),
        [],
        {"B": 16},
        {"B": None},
        {"demands": 1, "demands_hit": 1, "already_short_demands": None, "already_short_qty": None},
    ),
    "include: the past need eats the other supply, so the future need is hit": PastDue(
        PARITY,
        past_and_future(),
        SUPPLY_12_JAN,
        {"A": 0, "B": 16},
        {"A": None, "B": None},
        {"demands_hit": 1, "proposal": "ask_partial"},
    ),
    "separate: other supply serves the future need: accept (a planner false alarm)": PastDue(
        SEPARATE,
        past_and_future(),
        SUPPLY_12_JAN,
        {"A": 0, "B": 0},
        {"A": True, "B": False},
        {"demands_hit": 0, "proposal": "accept", "already_short_demands": 1},
    ),
    "separate: nothing past due: the counts are 0, not null": PastDue(
        SEPARATE,
        [link(pn="B", need_date=D(2026, 1, 25))],
        [],
        {"B": 16},
        {"B": False},
        {"already_short_demands": 0, "already_short_qty": 0.0},
    ),
    "separate: a need on as_of itself is judged": PastDue(
        SEPARATE,
        [link(pn="B", need_date=AS_OF)],
        [],
        {"B": 21},
        {"B": False},
        {"already_short_demands": 0, "demands_hit": 1},
    ),
    "separate: a BOM demand needed before as_of is already short too": PastDue(
        SEPARATE,
        [link(pn=None, pa=None, demand_source="bom", level=2, need_date=D(2026, 1, 8))],
        [],
        {"None": 0},
        {"None": True},
        {"already_short_demands": 1, "demands_hit": 0, "proposal": "accept"},
    ),
}


@pytest.mark.parametrize("case", list(PAST_DUE_CASES.values()), ids=list(PAST_DUE_CASES))
def test_past_due_demand(case: PastDue) -> None:
    out_links, event = impact_event(ev(), case.links, case.other, case.cfg)

    rows = {str(r["pn"]): r for r in out_links}
    assert {k: r["delay_days"] for k, r in rows.items()} == case.delays
    assert {k: r["already_short"] for k, r in rows.items()} == case.already_short
    assert {k: event[k] for k in case.event} == case.event
    # an already-short row is never a hit and keeps its planned completion
    for r in out_links:
        if r["already_short"]:
            assert not r["hit"] and r["cover_new"] is None and r["cover_base"] is None


def test_exclude_dropping_every_demand_gives_the_no_demand_row() -> None:
    """Invariant `no_hit_priority`: an event with no impact_links row has priority 0.0."""
    out_links, event = impact_event(ev(), [link(need_date=D(2026, 1, 5))], [], EXCLUDE)

    assert out_links == []
    assert (event["demands"], event["priority"], event["proposal"]) == (0, 0.0, "accept")


def test_past_due_higher_levels_take_their_delay_from_judged_rows_only() -> None:
    """A level-2 parent of a past-due level-1 order: the child is not judged, so it adds no
    delay; the parent row stays (it is not level 1)."""
    links = [
        link(pn="A", need_date=D(2026, 1, 5), prod_item="SUB-1"),
        link(
            pn="P", level=2, need_item="SUB-1", need_date=D(2026, 1, 28), d_plan_end=D(2026, 1, 29)
        ),
    ]
    include = by_pn(impact_event(ev(), links, [], PARITY)[0])
    separate = by_pn(impact_event(ev(), links, [], SEPARATE)[0])

    assert include["P"]["delay_days"] > 0
    assert separate["P"]["delay_days"] == 0 and separate["P"]["already_short"] is False
    assert separate["A"]["already_short"] is True


# ---- 2. overdue supply --------------------------------------------------------------------------
@dataclass(frozen=True)
class Overdue:
    event: Row
    links: list[Row]
    other: list[Arrival]
    as_planned: dict[str, int]
    at_as_of: dict[str, int]
    covers_at_as_of: dict[str, date | None] = field(default_factory=dict)


OVERDUE_CASES = {
    "the delayed line was due before as_of: its baseline is as_of, not the past date": Overdue(
        ev(d_original=D(2026, 1, 5), new_date=D(2026, 1, 15)),
        [link(pn="A", need_date=D(2026, 1, 8))],
        [],
        {"A": 7},  # baseline 5 Jan covers the 8 Jan need in time
        {"A": 5},  # baseline 10 Jan is already 2 days short: only 5 extra days
    ),
    "an overdue other line covers on as_of, not on its past date": Overdue(
        ev(),
        [link(pn="A", need_date=D(2026, 1, 8)), link(pn="B", need_date=D(2026, 1, 25))],
        [(D(2026, 1, 1), 10.0)],
        {"A": 0, "B": 16},
        {"A": 0, "B": 16},
        {"A": AS_OF},
    ),
    "future dates are untouched": Overdue(
        ev(),
        [link(pn="A", need_date=D(2026, 1, 25))],
        [(D(2026, 1, 12), 5.0)],
        {"A": 16},
        {"A": 16},
    ),
}


@pytest.mark.parametrize("case", list(OVERDUE_CASES.values()), ids=list(OVERDUE_CASES))
def test_overdue_supply(case: Overdue) -> None:
    planned = by_pn(impact_event(case.event, case.links, case.other, PARITY)[0])
    now = by_pn(impact_event(case.event, case.links, case.other, AT_AS_OF)[0])

    assert {k: r["delay_days"] for k, r in planned.items()} == case.as_planned
    assert {k: r["delay_days"] for k, r in now.items()} == case.at_as_of
    for pn, cover in case.covers_at_as_of.items():
        assert now[pn]["cover_new"] == cover == now[pn]["cover_base"]
    assert all(r["cover_new"] is None or r["cover_new"] >= AS_OF for r in now.values())


# ---- 4. accept_until ----------------------------------------------------------------------------
@dataclass(frozen=True)
class Until:
    links: list[Row]
    expected: date | None
    proposal: str | None  # None: not this test's concern (the reference rules decide it)
    event: Row = field(default_factory=ev)
    other: list[Arrival] = field(default_factory=list)
    cfg: EngineConfig = PARITY


UNTIL_CASES = {
    "one need before the new date: until that need": Until(
        [link(need_date=D(2026, 1, 25))], D(2026, 1, 25), None
    ),
    "one need after the new date: accept, until that need": Until(
        [link(need_date=D(2026, 3, 1))], D(2026, 3, 1), "accept"
    ),
    "the other supply covers everything: no date": Until(
        [link(need_date=D(2026, 1, 25))], None, "accept", other=SUPPLY_12_JAN
    ),
    "the first need is covered by other supply: until the second": Until(
        [link(pn="A", need_date=D(2026, 1, 25)), link(pn="B", need_date=D(2026, 2, 20))],
        D(2026, 2, 20),
        "accept",
        other=SUPPLY_12_JAN,
    ),
    "partial split: the first part covers the first need, the later part moves": Until(
        [
            link(pn="A", qty_needed=30.0, need_date=D(2026, 1, 28)),
            link(pn="B", qty_needed=30.0, need_date=D(2026, 2, 3)),
        ],
        D(2026, 2, 3),
        None,
        event=ev(
            split_status="split",
            qty_now=40.0,
            date_now=D(2026, 1, 25),
            qty_later=60.0,
            date_later=D(2026, 2, 5),
        ),
    ),
    "ship date: the answer is an arrival, ship days already in": Until(
        [link(need_date=D(2026, 3, 1))], D(2026, 3, 1), "accept", event=ev(date_kind="ship")
    ),
    "only needs before as_of: no date": Until([link(need_date=D(2026, 1, 5))], None, None),
    "past need included, future need decides": Until(
        [link(pn="A", need_date=D(2026, 1, 5)), link(pn="B", need_date=D(2026, 1, 25))],
        D(2026, 1, 25),
        None,
    ),
    "common part short in the baseline too: until the baseline cover, only the extra counts": Until(
        [
            link(pn="A", qty_needed=10.0, need_date=D(2026, 1, 15)),
            link(pn="B", qty_needed=10.0, need_date=D(2026, 1, 16)),
        ],
        D(2026, 1, 20),  # the original date: later adds days to A beyond its baseline short
        "chase_and_reconfirm_customers",
        event=ev(qty_used=10.0),
    ),
    "no demand: no date": Until([], None, "accept"),
}


@pytest.mark.parametrize("case", list(UNTIL_CASES.values()), ids=list(UNTIL_CASES))
def test_accept_until(case: Until) -> None:
    _, event = impact_event(case.event, case.links, case.other, case.cfg)

    assert event["accept_until"] == case.expected
    if case.proposal is not None:
        assert event["proposal"] == case.proposal


def _hits_by_brute_force(links: list[Row], other: list[Arrival], arrival: date) -> bool:
    """Any need on or after as_of hit with the whole delayed line arriving on `arrival`."""
    moved = ev(new_date=arrival)
    out_links, _ = impact_event(moved, links, other, PARITY)
    return any(r["hit"] and r["level"] == 1 and r["need_date"] >= AS_OF for r in out_links)


@pytest.mark.parametrize("seed", range(25))
def test_accept_until_equals_a_day_by_day_scan(seed: int) -> None:
    """Random demands and other supply: the binary search gives the last safe day of a scan."""
    rnd = random.Random(seed)  # noqa: S311
    links = [
        link(
            pn=f"P{k}",
            qty_needed=float(rnd.choice([5, 10, 20, 40])),
            need_date=AS_OF + timedelta(days=rnd.randint(-6, 90)),
        )
        for k in range(rnd.randint(1, 6))
    ]
    other = [
        (AS_OF + timedelta(days=rnd.randint(-5, 60)), float(rnd.choice([5, 10, 30])))
        for _ in range(rnd.randint(0, 3))
    ]
    _, event = impact_event(ev(), links, other, PARITY)

    days = [AS_OF + timedelta(days=k) for k in range(0, 130)]
    safe = [d for d in days if not _hits_by_brute_force(links, other, d)]
    hit = [d for d in days if d not in safe]
    if not hit or not safe or hit[0] < safe[0]:
        expected = None
    else:
        expected = safe[-1] if safe[-1] < hit[0] else None
    # monotone: every safe day comes before every hit day
    assert not hit or not safe or max(safe) < min(hit)
    assert event["accept_until"] == expected


def test_accept_until_function_needs_something_to_move() -> None:
    row = link(need_date=D(2026, 1, 25))
    row.update(cover_base=ORIGINAL)
    assert accept_until([row], [], [], AS_OF, HORIZON_END) is None
    assert accept_until([row], [], [(NEW, 0.0)], AS_OF, HORIZON_END) is None
    assert accept_until([row], [], [(NEW, 100.0)], AS_OF, HORIZON_END) == D(2026, 1, 25)


# ---- 5. ship days per supplier ------------------------------------------------------------------
@pytest.mark.parametrize(
    ("table", "supplier", "expected"),
    [
        ((), SUPPLIER, 3),
        ((("99999999", 0),), SUPPLIER, 3),
        (((SUPPLIER, 1),), SUPPLIER, 1),
        (((SUPPLIER, 0),), f" {SUPPLIER} ", 0),
        (((SUPPLIER, 5),), None, 3),
    ],
    ids=["no table", "another supplier", "listed", "listed, untrimmed code", "no supplier"],
)
def test_ship_days_for(
    table: tuple[tuple[str, int], ...], supplier: str | None, expected: int
) -> None:
    cfg = EngineConfig(ship_days_by_supplier=table)
    event = ev(po_supplier=supplier, date_kind="ship")

    assert ship_days_for(event, cfg) == expected
    assert arrival_date(NEW, event, cfg, None) == NEW + timedelta(days=expected)
    on = replace(cfg, workdays="on")
    assert arrival_date(NEW, event, on, None) >= NEW + timedelta(days=expected)


# SHIP_DAYS (30 Nov 2026): the app's default 0 takes a ship date as the arrival; 3 = the
# reference; a supplier listed in SHIP_DAYS_BY_SUPPLIER keeps its own days either way
@pytest.mark.parametrize(
    ("ship_days", "table", "date_kind", "expected"),
    [
        (0, (), "ship", 0),
        (3, (), "ship", 3),
        (0, ((SUPPLIER, 2),), "ship", 2),
        (3, ((SUPPLIER, 0),), "ship", 0),
        (0, (("99999999", 5),), "ship", 0),
        (3, (("99999999", 5),), "ship", 3),
        (3, ((SUPPLIER, 2),), "arrival", 0),
        (0, (), "arrival", 0),
        (3, (), "unknown", 0),
    ],
    ids=[
        "app default 0",
        "reference 3",
        "0, supplier listed",
        "3, supplier listed with 0",
        "0, another supplier listed",
        "3, another supplier listed",
        "arrival date never shifted",
        "arrival date at 0",
        "unknown date never shifted",
    ],
)
def test_arrival_ship_days(
    ship_days: int, table: tuple[tuple[str, int], ...], date_kind: str, expected: int
) -> None:
    cfg = EngineConfig(ship_days=ship_days, ship_days_by_supplier=table)
    event = ev(po_supplier=SUPPLIER, date_kind=date_kind)

    assert arrival_date(NEW, event, cfg, None) == NEW + timedelta(days=expected)
    if expected == 0:  # no working day added: the date as given, whatever the calendar
        assert arrival_date(NEW, event, replace(cfg, workdays="on"), None) == NEW


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", ()),
        (" , ", ()),
        ("21001010:1", (("21001010", 1),)),
        (" 21001011 : 0 , 21001010:2", (("21001010", 2), ("21001011", 0))),
        ("21001010:1,21001010:4", (("21001010", 4),)),  # the last entry wins
    ],
)
def test_parse_ship_days(text: str, expected: tuple[tuple[str, int], ...]) -> None:
    assert parse_ship_days(text) == expected


@pytest.mark.parametrize("text", ["21001010", "21001010:", ":2", "21001010:-1", "21001010:x"])
def test_parse_ship_days_refuses_a_malformed_entry(text: str) -> None:
    with pytest.raises(ValueError, match="account:days"):
        parse_ship_days(text)


# ---- whole runs on the generated fixtures --------------------------------------------------------
@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_package(tmp_path_factory)


@pytest.fixture(scope="module")
def parity(package_dir: Path) -> RunResult:
    return run_reference(package_dir, PARITY)


def _sorted(table: pa.Table) -> list[Row]:
    return sorted(table.to_pylist(), key=lambda r: tuple(str(v) for v in r.values()))


def test_explicit_parity_values_equal_the_default_run(package_dir: Path, parity: RunResult) -> None:
    explicit = run_reference(
        package_dir,
        EngineConfig(
            past_due_demand="include",
            overdue_supply="as_planned",
            need_date_basis="completion_minus_1",
            ship_days_by_supplier=(),
        ),
    )
    for name in ("links", "impact_links", "impact_events"):
        assert _sorted(getattr(explicit, name)) == _sorted(getattr(parity, name))
    assert set(pc.unique(parity.impact_links["already_short"]).to_pylist()) == {None}
    events = parity.impact_events
    assert events["already_short_demands"].null_count == events.num_rows


@pytest.mark.parametrize(
    "cfg",
    [SEPARATE, EXCLUDE, AT_AS_OF, APP_DEFAULTS, replace(APP_DEFAULTS, past_due_demand="exclude")],
    ids=["separate", "exclude", "at_as_of", "app defaults", "exclude + at_as_of"],
)
def test_new_settings_keep_every_invariant(
    package_dir: Path, parity: RunResult, cfg: EngineConfig
) -> None:
    result = run_reference(package_dir, cfg)  # raises InvariantError when a rule breaks

    assert result.invariant_problems == ()
    assert result.events.num_rows == parity.events.num_rows == result.impact_events.num_rows
    links = result.impact_links.to_pylist()
    as_of = {e["event_id"]: e["as_of"] for e in result.events.to_pylist()}
    if cfg.past_due_demand != "include":
        # no level-1 / BOM need before as_of is ever a hit
        assert not [
            r
            for r in links
            if r["hit"]
            and (r["level"] == 1 or r["demand_source"] == "bom")
            and r["need_date"] < as_of[r["event_id"]]
        ]
    if cfg.past_due_demand == "separate":
        per_event: dict[int, int] = {}
        for r in links:
            per_event[r["event_id"]] = per_event.get(r["event_id"], 0) + bool(r["already_short"])
        for e in result.impact_events.to_pylist():
            assert e["already_short_demands"] == per_event.get(e["event_id"], 0)


# ---- 3. need date basis -------------------------------------------------------------------------
START_SHIFT = 5  # the planned start at creation, days before the planned completion


def _with_start(package_dir: Path, tmp_path: Path) -> Path:
    """A copy of the fixture package whose production orders carry a planned start."""
    dst = tmp_path / "pkg"
    root = dst / cs.CONTRACT_DIR
    root.mkdir(parents=True)
    for f in (package_dir / cs.CONTRACT_DIR).iterdir():
        (root / f.name).write_bytes(f.read_bytes())
    path = root / f"{cs.PRODUCTION_ORDERS.name}.parquet"
    orders = pq.read_table(path)
    start = pc.subtract(orders["d_original"], pa.scalar(timedelta(days=START_SHIFT)))
    pq.write_table(orders.append_column("d_plan_start_original", start.cast(pa.date32())), path)
    return dst


def test_production_start_is_refused_without_a_stable_start(package_dir: Path) -> None:
    with pytest.raises(ValueError, match="d_plan_start_original") as err:
        run_reference(package_dir, EngineConfig(need_date_basis="production_start"))
    assert str(err.value) == NEED_BASIS_UNAVAILABLE


def test_production_start_moves_the_need_date(package_dir: Path, tmp_path: Path) -> None:
    pkg = _with_start(package_dir, tmp_path)
    same = run_reference(pkg, PARITY)
    start = run_reference(pkg, EngineConfig(need_date_basis="production_start"))

    # the extra column changes nothing at the parity value
    assert _sorted(same.impact_events) == _sorted(run_reference(package_dir, PARITY).impact_events)
    level1 = [
        r for r in start.links.to_pylist() if r["level"] == 1 and r["demand_source"] == "as_built"
    ]
    assert level1
    # need = min(planned start) per order = min(d_original) - 5 <= d_plan_end - 5
    assert all(r["need_date"] <= r["d_plan_end"] - timedelta(days=START_SHIFT) for r in level1)
    assert start.invariant_problems == ()
