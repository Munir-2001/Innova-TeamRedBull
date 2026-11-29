"""Need dates of several-line production orders, Cyberplan moves known by as_of, the supplier's
other lines (sibling supply) and the uncertainty flags (29 Nov 2026).

Table-driven on generated rows: a tiny contract in DuckDB memory for the SQL steps (planned and
final dates differ on purpose, so a read of a final value fails a case), and plain rows for the
per-event impact. Nothing here reads real data.
"""

from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pytest

from steps.pipeline.impact_event import impact_event
from steps.s04_new_date.arrival import Arrival
from steps.s05_stock_and_other_supply.stock import StockReading
from steps.s06_production_orders.demand import _level_one, _po_head, _po_moved
from steps.s09_proposal.uncertainty import (
    LINK_UNCERTAIN,
    MRP_MOVED,
    NEED_DATE_UNCERTAIN,
    STOCK_DECISIVE,
    SUPPLY_UNCERTAIN,
    UNCERTAINTY_FLAGS,
    flags_text,
    parse_flags,
    uncertainty_flags,
)
from steps.shared.engine.run import RunResult, run_reference
from steps.shared.engine.schema import EVENT_COLUMNS, EngineConfig, arrow_schema
from tests.test_reference_impact import AS_OF, NEW, ev, link
from tests.tools_helpers import make_package

D = date
Row = dict[str, Any]
APP = EngineConfig(past_due_demand="separate", overdue_supply="at_as_of", stock_mode="on")


# ---- 1. the SQL steps: need dates by line, Cyberplan moves known by as_of -----------------------
EVENT_AS_OF = D(2026, 1, 10)
ITEM = "ITEM-A"
CREATED = D(2026, 1, 2)


def _order(n: str, r: str, d_original: date, *, d_due: date, d_order: date = CREATED) -> Row:
    return {
        "a": "2026",
        "s": "",
        "n": n,
        "r": r,
        "item": f"SUB-{n}-{r}",
        "order_code": f"H2026{int(n):08d} /{r}",
        "d_order": d_order,
        "d_plan_start": d_order,  # the export's launch date: equals d_order, a final value
        "d_original": d_original,  # stable: the Cyberplan due date at creation
        "d_due": d_due,  # final: moves with the order, never read
        "d_completed": None,
        "subcontracted": False,
        "qty": 1.0,
    }


def _component(n: str, d_needed: date) -> Row:
    return {
        "a": "2026",
        "s": "",
        "n": n,
        "r": "10",
        "production_order": f"H2026{int(n):08d}",
        "component": ITEM,
        "qty_required": 5.0,
        "d_needed": d_needed,  # final: moves with the order, never an input
        "d_first_issue": None,
        "d_issued": None,
    }


def _move(n: str, r: str, due: date, exported: date, move_id: int) -> Row:
    return {
        "ID": str(move_id),
        "CODE": f"H2026{int(n):08d} /{r}",
        "STDATE": f"{due.isoformat()} 00:00:00.000",
        "DUEDATE": f"{due.isoformat()} 17:00:00.000",
        "EXPDATE": f"{exported.isoformat()} 00:00:00.000",
    }


@dataclass(frozen=True)
class SqlCase:
    orders: list[Row]
    components: list[Row]
    moves: list[Row]
    cfg: EngineConfig
    # expected level-1 row of order "1": need_date, need_date_earliest, need_date_latest,
    # plan_lines, mrp_need_date
    expected: tuple[date, date, date, int, date | None]


def _one_line() -> list[Row]:
    return [_order("1", "1", D(2026, 2, 20), d_due=D(2026, 2, 6))]


def _two_lines() -> list[Row]:
    return [
        _order("1", "1", D(2026, 1, 30), d_due=D(2026, 2, 6)),
        _order("1", "2", D(2026, 3, 20), d_due=D(2026, 3, 1)),
    ]


# the pattern of the case that triggered this: order created before as_of, pulled forward after
# creation (final d_needed / d_due earlier than d_original), one Cyberplan move known before
# as_of and one known only after it
PULLED = [_order("1", "1", D(2026, 3, 1), d_due=D(2026, 2, 3))]
PULLED_COMPONENTS = [_component("1", D(2026, 2, 3))]
PULLED_MOVES = [
    _move("1", "1", D(2026, 2, 6), D(2026, 1, 8), 1),  # known on 8 Jan: before as_of
    _move("1", "1", D(2026, 2, 3), D(2026, 1, 20), 2),  # exported 20 Jan: after as_of, never read
]

SQL_CASES = {
    "one-line order: need = d_original - 1 in either line mode": SqlCase(
        _one_line(),
        [_component("1", D(2026, 2, 5))],
        [],
        replace(APP, need_date_lines="earliest"),
        (D(2026, 2, 19), D(2026, 2, 19), D(2026, 2, 19), 1, None),
    ),
    "two lines, latest (reference): the latest line's date": SqlCase(
        _two_lines(),
        [_component("1", D(2026, 1, 29))],
        [],
        APP,
        (D(2026, 3, 19), D(2026, 1, 29), D(2026, 3, 19), 2, None),
    ),
    "two lines, earliest: the earliest line's date": SqlCase(
        _two_lines(),
        [_component("1", D(2026, 1, 29))],
        [],
        replace(APP, need_date_lines="earliest"),
        (D(2026, 1, 29), D(2026, 1, 29), D(2026, 3, 19), 2, None),
    ),
    "pulled forward, moves off: d_original - 1, Cyberplan's date only beside it": SqlCase(
        PULLED,
        PULLED_COMPONENTS,
        PULLED_MOVES,
        APP,
        (D(2026, 2, 28), D(2026, 2, 28), D(2026, 2, 28), 1, D(2026, 2, 5)),
    ),
    "pulled forward, moves on: the move known before as_of, not the later one": SqlCase(
        PULLED,
        PULLED_COMPONENTS,
        PULLED_MOVES,
        replace(APP, need_date_moves="on"),
        (D(2026, 2, 5), D(2026, 2, 5), D(2026, 2, 5), 1, D(2026, 2, 5)),
    ),
    "a move exported before the order's creation (an older order's code) is ignored": SqlCase(
        [_order("1", "1", D(2026, 3, 1), d_due=D(2026, 2, 3), d_order=D(2026, 1, 5))],
        PULLED_COMPONENTS,
        [_move("1", "1", D(2026, 2, 6), D(2026, 1, 3), 1)],
        replace(APP, need_date_moves="on"),
        (D(2026, 2, 28), D(2026, 2, 28), D(2026, 2, 28), 1, None),
    ),
    "moves on, two lines, only one moved: latest line keeps d_original": SqlCase(
        _two_lines(),
        [_component("1", D(2026, 1, 29))],
        [_move("1", "1", D(2026, 1, 25), D(2026, 1, 9), 1)],
        replace(APP, need_date_moves="on"),
        (D(2026, 3, 19), D(2026, 1, 24), D(2026, 3, 19), 2, D(2026, 1, 24)),
    ),
}


def _contract(case: SqlCase) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.register("production_orders", pa.Table.from_pylist(case.orders))
    con.register("production_components", pa.Table.from_pylist(case.components))
    moves = case.moves or [_move("9", "1", D(2020, 1, 1), D(2020, 1, 1), 9)]  # keep the columns
    con.register("mrp_moves", pa.Table.from_pylist(moves))
    events = [ev(as_of=EVENT_AS_OF, item=ITEM)]
    schema = arrow_schema(EVENT_COLUMNS)
    con.register("events", pa.Table.from_pylist(events, schema=schema))
    return con


@pytest.mark.parametrize("case", list(SQL_CASES.values()), ids=list(SQL_CASES))
def test_level_one_need_dates(case: SqlCase) -> None:
    con = _contract(case)
    _po_head(con)
    _po_moved(con)
    _level_one(con, case.cfg)
    rows = con.execute(
        "SELECT need_date, need_date_earliest, need_date_latest, plan_lines, mrp_need_date, "
        "need_date_final FROM dem1 WHERE pn = '1'"
    ).fetchall()
    assert len(rows) == 1
    assert rows[0][:5] == case.expected
    # the final d_needed travels as a truth column only (`need_date_final`), never as an input
    assert rows[0][5] == case.components[0]["d_needed"]


# ---- 2. the flags -------------------------------------------------------------------------------
NEW_ARR = D(2026, 2, 10)


def _d1(**over: Any) -> Row:
    row: Row = {
        "level": 1,
        "demand_source": "as_built",
        "delay_days": 0,
        "need_date": D(2026, 3, 1),
        "need_date_earliest": D(2026, 3, 1),
        "need_date_latest": D(2026, 3, 1),
        "mrp_need_date": None,
    }
    row.update(over)
    return row


@dataclass(frozen=True)
class FlagCase:
    d1: list[Row]
    event: Row = field(default_factory=dict)
    hit: int = 0
    without_stock: int | None = None
    siblings_other_way: int | None = None
    expected: tuple[str, ...] = ()


FLAG_CASES = {
    "nothing uncertain": FlagCase([_d1()]),
    "several lines on both sides of the arrival": FlagCase(
        [_d1(need_date_earliest=D(2026, 1, 25))], expected=(NEED_DATE_UNCERTAIN,)
    ),
    "several lines, both before the arrival": FlagCase(
        [
            _d1(
                need_date=D(2026, 1, 30),
                need_date_earliest=D(2026, 1, 20),
                need_date_latest=D(2026, 1, 30),
            )
        ]
    ),
    "the arrival day itself counts as on or after": FlagCase(
        [_d1(need_date_earliest=D(2026, 1, 25), need_date_latest=NEW_ARR, need_date=NEW_ARR)],
        expected=(NEED_DATE_UNCERTAIN,),
    ),
    "Cyberplan's move puts the need before the arrival, ours after": FlagCase(
        [_d1(mrp_need_date=D(2026, 2, 5))], expected=(MRP_MOVED,)
    ),
    "Cyberplan's move on the same side as ours": FlagCase([_d1(mrp_need_date=D(2026, 2, 20))]),
    "a hit Cyberplan moved after the arrival": FlagCase(
        [
            _d1(
                need_date=D(2026, 2, 1),
                need_date_earliest=D(2026, 2, 1),
                need_date_latest=D(2026, 2, 1),
                mrp_need_date=D(2026, 2, 20),
                delay_days=9,
            )
        ],
        hit=1,
        expected=(MRP_MOVED,),
    ),
    "the stock covers what would be hit without it": FlagCase(
        [_d1()], without_stock=1, expected=(STOCK_DECISIVE,)
    ),
    "stock given but nothing hit without it either": FlagCase([_d1()], without_stock=0),
    "the supplier's other lines decide the hit": FlagCase(
        [_d1()], siblings_other_way=1, expected=(SUPPLY_UNCERTAIN,)
    ),
    "order-level link": FlagCase(
        [_d1()], event={"event_scope": "order"}, expected=(LINK_UNCERTAIN,)
    ),
    "medium confidence link": FlagCase(
        [_d1()], event={"match_confidence": "medium"}, expected=(LINK_UNCERTAIN,)
    ),
    "all of them, in the fixed order": FlagCase(
        [_d1(need_date_earliest=D(2026, 1, 25), mrp_need_date=D(2026, 2, 5))],
        event={"event_scope": "order"},
        without_stock=2,
        siblings_other_way=1,
        expected=UNCERTAINTY_FLAGS,
    ),
}


@pytest.mark.parametrize("case", list(FLAG_CASES.values()), ids=list(FLAG_CASES))
def test_uncertainty_flags(case: FlagCase) -> None:
    event = {"event_scope": "line", "match_confidence": "high", **case.event}
    flags = uncertainty_flags(
        event, case.d1, NEW_ARR, case.hit, case.without_stock, case.siblings_other_way
    )
    assert flags == case.expected
    assert parse_flags(flags_text(flags)) == flags
    assert (flags_text(flags) is None) == (not flags)


# ---- 3. the per-event impact: siblings, stock, flags in the event row ----------------------------
BALANCE_DAY = AS_OF


@dataclass(frozen=True)
class ImpactCase:
    cfg: EngineConfig
    links: list[Row]
    other: list[Arrival]
    siblings: list[Arrival]
    stock: StockReading | None
    event: Row
    demands_hit: int
    proposal: str
    flags: tuple[str, ...]


NEED_25_JAN = [link(pn="A", need_date=D(2026, 1, 25), qty_needed=10.0)]
SIB_15_JAN = [(D(2026, 1, 15), 10.0)]  # the supplier's other line: 10 pieces due 15 Jan
OK_STOCK = StockReading(10.0, BALANCE_DAY, "ok")

IMPACT_CASES = {
    "sibling as planned: it covers the need, accept - but flagged": ImpactCase(
        replace(APP, sibling_supply="as_planned"),
        NEED_25_JAN,
        SIB_15_JAN,
        SIB_15_JAN,
        None,
        ev(),
        0,
        "accept",
        (SUPPLY_UNCERTAIN,),
    ),
    "sibling with the delay: it comes with the late line, the need is hit": ImpactCase(
        replace(APP, sibling_supply="with_delay"),
        NEED_25_JAN,
        SIB_15_JAN,
        SIB_15_JAN,
        None,
        ev(),
        1,
        "ask_partial",
        (SUPPLY_UNCERTAIN,),
    ),
    "another supplier's line is not a sibling: covered, no flag": ImpactCase(
        replace(APP, sibling_supply="with_delay"),
        NEED_25_JAN,
        SIB_15_JAN,
        [],
        None,
        ev(),
        0,
        "accept",
        (),
    ),
    "a sibling due after the new arrival stays where it is": ImpactCase(
        replace(APP, sibling_supply="with_delay"),
        NEED_25_JAN,
        [(D(2026, 2, 20), 10.0)],
        [(D(2026, 2, 20), 10.0)],
        None,
        ev(),
        1,
        "ask_partial",
        (),
    ),
    "the stock covers: accept, flagged stock decisive": ImpactCase(
        APP,
        NEED_25_JAN,
        [],
        [],
        OK_STOCK,
        ev(),
        0,
        "accept",
        (STOCK_DECISIVE,),
    ),
    "no demand, medium link: only the link flag": ImpactCase(
        APP, [], [], [], None, ev(match_confidence="medium"), 0, "accept", (LINK_UNCERTAIN,)
    ),
    "several-line order, latest line after the arrival: accept - check": ImpactCase(
        APP,
        [
            link(
                pn="A",
                need_date=D(2026, 3, 19),
                need_date_earliest=D(2026, 1, 29),
                need_date_latest=D(2026, 3, 19),
                d_plan_end=D(2026, 3, 20),
                qty_needed=10.0,
            )
        ],
        [],
        [],
        None,
        ev(),
        0,
        "accept",
        (NEED_DATE_UNCERTAIN,),
    ),
}


@pytest.mark.parametrize("case", list(IMPACT_CASES.values()), ids=list(IMPACT_CASES))
def test_impact_siblings_stock_and_flags(case: ImpactCase) -> None:
    _links, row = impact_event(
        case.event,
        case.links,
        case.other,
        case.cfg,
        None,
        stock=case.stock,
        siblings=case.siblings,
    )
    assert row["demands_hit"] == case.demands_hit
    assert row["proposal"] == case.proposal
    assert parse_flags(row["uncertainty"]) == case.flags


def test_siblings_change_only_the_run_with_the_delay() -> None:
    """With the delay, the sibling comes with the late line; in the baseline (delayed line on
    time) it keeps its own date, so the delay days are the extra days the slip causes."""
    cfg = replace(APP, sibling_supply="with_delay")
    _links, row = impact_event(ev(), NEED_25_JAN, SIB_15_JAN, cfg, None, siblings=SIB_15_JAN)
    assert row["max_delay_days"] == (NEW - D(2026, 1, 25)).days


# ---- 4. whole runs on the generated package keep every invariant -------------------------------
@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_package(tmp_path_factory)


@pytest.mark.parametrize(
    "cfg",
    [
        replace(APP, need_date_lines="earliest"),
        replace(APP, sibling_supply="with_delay"),
        replace(APP, need_date_moves="on"),
        replace(APP, need_date_lines="earliest", sibling_supply="with_delay", need_date_moves="on"),
    ],
    ids=["earliest", "with_delay", "moves", "all three"],
)
def test_new_need_settings_keep_every_invariant(package_dir: Path, cfg: EngineConfig) -> None:
    result: RunResult = run_reference(package_dir, cfg)
    assert result.invariant_problems == ()
    links = result.links.to_pylist()
    level1 = [r for r in links if r["level"] == 1 and r["demand_source"] == "as_built"]
    assert level1
    for r in level1:
        assert r["need_date_earliest"] <= r["need_date_latest"]
        assert r["need_date"] in (r["need_date_earliest"], r["need_date_latest"]) or (
            cfg.need_date_moves == "on"
        )
    flags = {f for e in result.impact_events.to_pylist() for f in parse_flags(e["uncertainty"])}
    assert flags <= set(UNCERTAINTY_FLAGS)


def test_defaults_leave_the_reference_need_dates(package_dir: Path) -> None:
    """The engine defaults (the reference) date a several-line order by its latest line, and the
    new columns never change a reference value."""
    result = run_reference(package_dir, APP)
    for r in result.links.to_pylist():
        if r["level"] == 1 and r["demand_source"] == "as_built":
            assert r["need_date"] == r["need_date_latest"]
            assert r["need_date"] == r["d_plan_end"] - timedelta(days=1)
