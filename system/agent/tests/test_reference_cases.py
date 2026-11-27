"""End-to-end cases of the reference engine on copies of the synthetic package.

The generator (seed 7) has no sub-assembly production order, no component issued or order
completed inside an event's window and no BOM version switch at an event's as_of, so those
cases are built on copies of the package: parquet rewritten with pyarrow under the contract
schema, the manifest's row counts kept true. Every test names the rule it pins; taking that
rule out of `reference.links` / `reference.impact` makes it fail. The named cases of
`truth/chain_cases.json` that no other test asserts (`forwarder_eta`, `ship_date`,
`medium_confidence`, `stock_covered`, `unit_mismatch`, `bom_version`) are pinned on the run
output. Assertions are on counts, keys and dates; nothing is printed.
"""

import json
import shutil
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from innova_agent.fixtures.chain_tables import ts
from innova_agent.fixtures.chain_world import ChainConfig, code
from innova_agent.fixtures.chain_writer import CASES_FILE, write_contract
from steps.pipeline.build_links import build_links
from steps.s03_po_line.events import build_events
from steps.s05_stock_and_other_supply.supply import other_supply
from steps.shared.contract import schema as cs
from steps.shared.contract.reader import open_contract
from steps.shared.engine.run import RunResult, run_reference
from steps.shared.engine.schema import CONFIDENCES, PROPOSALS, EngineConfig

Row = dict[str, Any]
Key3 = tuple[str, str, str]
CFG = EngineConfig(stock_mode="off")  # the reference engine reads no stock (parity)
DAY = timedelta(days=1)
LINK_KEY = ("event_id", "level", "demand_source", "pa", "ps", "pn", "ca", "cn", "cr")

# the parent (level-2) production order added on copies
P2_N = "29001"
P2_ITEM = "FP7900AA"  # invented top item: in no BOM, component of nothing
P2_QTY = 2.0
P2_COMPONENT_R = "100"
LATER_EMAIL = "90099"  # a second event on the fan-out line, sent after the first
NEW_PO_N = "1999"
NEW_CUSTOMER_N = "9901"
NEW_CUSTOMER = "2100199"


# ---------------------------------------------------------------- package copies
def _root(data: Path) -> Path:
    return data / cs.CONTRACT_DIR


def _read(data: Path, table: str) -> list[Row]:
    return pq.read_table(_root(data) / cs.BY_NAME[table].file).to_pylist()


def _write(data: Path, table: str, rows: list[Row]) -> None:
    """Rewrite one contract table under its schema; the manifest's row count follows."""
    spec = cs.BY_NAME[table]
    pq.write_table(pa.Table.from_pylist(rows, schema=spec.schema), _root(data) / spec.file)
    path = _root(data) / cs.MANIFEST
    manifest = json.loads(path.read_text("utf-8"))
    manifest["row_counts"] = {**manifest["row_counts"], table: len(rows)}
    path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def _edit(data: Path, table: str, change: Callable[[Row], Row | None]) -> None:
    """Row by row: `change` returns the new row, None = unchanged."""
    _write(data, table, [change(r) or r for r in _read(data, table)])


def _keep(data: Path, table: str, keep: Callable[[Row], bool]) -> None:
    _write(data, table, [r for r in _read(data, table) if keep(r)])


def _add(data: Path, table: str, *rows: Row) -> None:
    _write(data, table, [*_read(data, table), *rows])


def _remove_table(data: Path, table: str) -> None:
    (_root(data) / cs.BY_NAME[table].file).unlink()
    path = _root(data) / cs.MANIFEST
    manifest = json.loads(path.read_text("utf-8"))
    manifest["row_counts"].pop(table, None)
    path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def _blank(table: str, **values: Any) -> Row:
    """A row of `table` with every column None but `values`."""
    row: Row = dict.fromkeys(c for c, _ in cs.BY_NAME[table].columns)
    unknown = set(values) - set(row)
    assert not unknown, unknown
    return {**row, **values}


def _head(key: Key3) -> str:
    return f"H{key[0]}{int(key[2]):08d}"


# ---------------------------------------------------------------- runs
@dataclass(frozen=True)
class Links:
    con: duckdb.DuckDBPyConnection
    events: list[Row]
    links: list[Row]
    events_table: pa.Table

    def event_ids(self, email_id: str) -> set[int]:
        return {e["event_id"] for e in self.events if e["email_id"] == email_id}

    def links_of(self, email_id: str) -> list[Row]:
        ids = self.event_ids(email_id)
        return [ln for ln in self.links if ln["event_id"] in ids]


@contextmanager
def _links(data: Path) -> Iterator[Links]:
    _package, con = open_contract(data)
    try:
        events = build_events(con)
        links = build_links(con, events, CFG)
        yield Links(con, events.to_pylist(), links.to_pylist(), events)
    finally:
        con.close()


def _events_of(result: RunResult, email_id: str) -> list[Row]:
    rows = [e for e in result.events.to_pylist() if e["email_id"] == email_id]
    assert rows, "the synthetic package has no event for this case"
    return rows


def _rows_of(table: pa.Table, event_ids: set[int]) -> list[Row]:
    return [r for r in table.to_pylist() if r["event_id"] in event_ids]


def _event_on(run: Links, email_id: str, item: str) -> int:
    (event_id,) = {
        e["event_id"] for e in run.events if e["email_id"] == email_id and e["item"] == item
    }
    return int(event_id)


def _order_key(row: Row) -> Key3:
    return (str(row["pa"]), str(row["ps"]), str(row["pn"]))


def _customer_key(row: Row) -> Key3:
    return (str(row["ca"]), str(row["cn"]), str(row["cr"]))


def _link_key(row: Row) -> tuple[Any, ...]:
    return tuple(row[k] for k in LINK_KEY)


def _level2(links: list[Row]) -> list[Row]:
    return [ln for ln in links if ln["level"] == 2 and ln["demand_source"] == "as_built"]


def _confidence_rule(ln: Row) -> str:
    if ln["demand_source"] == "bom":
        return "low"
    if ln["customer_link_source"] == "mrp" and ln["level"] == 1:
        return "high"
    if ln["customer_link_source"] in ("mrp", "as_built"):
        return "medium"
    return "low"


# ---------------------------------------------------------------- fixtures
@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("contract")
    write_contract(ChainConfig(), out)
    return out


@pytest.fixture(scope="module")
def cases(package_dir: Path) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads((package_dir / CASES_FILE).read_text("utf-8"))
    return loaded


@pytest.fixture(scope="module")
def result(package_dir: Path) -> RunResult:
    return run_reference(package_dir, CFG)


@pytest.fixture
def copy(package_dir: Path, tmp_path: Path) -> Path:
    shutil.copytree(package_dir, tmp_path / "data")
    return tmp_path / "data"


@dataclass(frozen=True)
class FanOut:
    """The fan-out case as the package has it: its first level-1 production order P1."""

    email_id: str
    as_of: date
    supplier: str
    p1: Key3
    p1_item: str
    p1_plan_end: date  # d_original of P1
    p1_customer: Key3  # (a, n, r) of P1's customer line

    @property
    def p2(self) -> Key3:
        return (str(self.as_of.year), "", P2_N)


@pytest.fixture(scope="module")
def fan(package_dir: Path, cases: dict[str, Any], result: RunResult) -> FanOut:
    case = cases["fan_out"]
    p1: Key3 = tuple(case["production_orders"][0][:3])  # type: ignore[assignment]
    order = next(r for r in _read(package_dir, "production_orders") if _po_key3(r) == p1)
    line = case["customer_lines"][0]
    as_of = {e["as_of"] for e in _events_of(result, case["email_id"])}
    assert len(as_of) == 1
    return FanOut(
        email_id=case["email_id"],
        as_of=as_of.pop(),
        supplier=case["supplier"],
        p1=p1,
        p1_item=order["item"],
        p1_plan_end=order["d_original"],
        p1_customer=(line[0], line[2], line[3]),
    )


def _po_key3(row: Row) -> Key3:
    return (str(row["a"]), str(row["s"]), str(row["n"]))


# ---------------------------------------------------------------- copy builders
def _unlink_p1(
    data: Path,
    fan: FanOut,
    *,
    keep_as_built: bool = False,
    keep_pegging: bool = False,
    pegging_exported: date | None = None,
) -> None:
    """Take P1's customer links away (as-built and pegging), or keep one of them."""
    if not keep_as_built:
        _keep(data, "prod_to_customer", lambda r: _po_key3(r) != fan.p1)
    head = _head(fan.p1)
    if not keep_pegging:
        _keep(data, "mrp_pegging", lambda r: r["ERPDOC"] != head)
    elif pegging_exported is not None:
        _edit(
            data,
            "mrp_pegging",
            lambda r: {**r, "EXPDATE": ts(pegging_exported)} if r["ERPDOC"] == head else None,
        )


def _add_parent_order(
    data: Path,
    fan: FanOut,
    *,
    plan_end: date,
    released: date | None = None,
    completed: date | None = None,
    issued: date | None = None,
    customer: Key3 | None = None,
) -> Key3:
    """P2: a production order needing P1's item, released before as_of unless told otherwise."""
    a, s, n = fan.p2
    released = released or fan.as_of - 3 * DAY
    _add(
        data,
        "production_orders",
        _blank(
            "production_orders",
            order_code=code("H", a, n, "1"),
            a=a,
            s=s,
            n=n,
            r="1",
            account="19010001",
            subcontracted=False,
            item=P2_ITEM,
            warehouse="1",
            qty=P2_QTY,
            closed_flag="S" if completed else "C",
            d_order=released,
            d_plan_start=released,
            d_plan_end=released,
            d_original=plan_end,
            d_due=completed or plan_end,
            d_first_receipt=completed,
            d_completed=completed,
            qty_produced=P2_QTY if completed else None,
            date_changed=False,
        ),
    )
    _add(
        data,
        "production_components",
        _blank(
            "production_components",
            a=a,
            s=s,
            n=n,
            r=P2_COMPONENT_R,
            production_order=code("H", a, n),
            component=fan.p1_item,
            qty_required=P2_QTY,
            d_needed=plan_end - DAY,
            d_first_issue=issued,
            d_issued=issued,
            qty_issued=P2_QTY if issued else None,
        ),
    )
    if customer is not None:
        _add(
            data,
            "prod_to_customer",
            _blank(
                "prod_to_customer",
                a=a,
                s=s,
                n=n,
                r="1",
                ic_type="R",
                ic_a=customer[0],
                ic_n=customer[1],
                ic_r=customer[2],
            ),
        )
    return (a, s, n)


def _add_later_event(data: Path, fan: FanOut, sent: date) -> str:
    """A second delay event on the fan-out's first PO line, sent on `sent`; returns its item."""
    rows = _read(data, "delay_events")
    base = next(r for r in rows if r["email_id"] == fan.email_id and r["line_no"] == 1)
    _add(data, "delay_events", {**base, "email_id": LATER_EMAIL, "sent_date": sent})
    return str(base["item"])


def _add_po_line(data: Path, fan: FanOut, item: str, ordered: date, promised: date) -> Row:
    a, n, r = str(ordered.year), NEW_PO_N, "1"
    row = _blank(
        "po_lines",
        order_code=code("O", a, n, r),
        a=a,
        s="",
        n=n,
        r=r,
        supplier=fan.supplier,
        supplier_group=fan.supplier[:4],
        item=item,
        warehouse="1",
        qty=5.0,
        price=1.0,
        line_value=5.0,
        closed_flag="C",
        d_order=ordered,
        d_original=promised,
        d_due=promised,
        lt_planned_days=(promised - ordered).days,
        received=False,
        date_changed=False,
        date_pushed_out=False,
        days_moved=0,
        partial_delivery=False,
    )
    _add(data, "po_lines", row)
    return row


def _add_customer_line(data: Path, item: str, ordered: date, due: date) -> Key3:
    """An open customer line with no production order; returns its (a, n, r)."""
    a, n, r = str(ordered.year), NEW_CUSTOMER_N, "1"
    _add(
        data,
        "customer_lines",
        _blank(
            "customer_lines",
            order_code=code("R", a, n, r),
            a=a,
            s="",
            n=n,
            r=r,
            customer=NEW_CUSTOMER,
            item=item,
            warehouse="1",
            qty=2.0,
            price=1.0,
            line_value=2.0,
            closed_flag="C",
            d_order=ordered,
            d_requested=due,
            d_confirmed=due,
            d_original=due,
            d_due=due,
            confirmed_minus_requested=0,
            shipped=False,
            date_changed=False,
            date_pushed_out=False,
            partial_delivery=False,
        ),
    )
    return (a, n, r)


# ================================================================ 1. the level-2 climb
def test_level2_climb_reaches_the_parent_order(copy: Path, fan: FanOut) -> None:
    """P1 lost its customer links; P2 needs P1's item -> one level-2 row per event that hits
    P1, with P2's own as-built customer link (confidence medium at level 2)."""
    _unlink_p1(copy, fan)
    plan_end = fan.p1_plan_end + 3 * DAY
    p2 = _add_parent_order(copy, fan, plan_end=plan_end, customer=fan.p1_customer)
    with _links(copy) as run:
        links = run.links_of(fan.email_id)
        on_p1 = [ln for ln in links if ln["level"] == 1 and _order_key(ln) == fan.p1]
        assert on_p1 and all(ln["customer_link_source"] == "none" for ln in on_p1)
        assert all(ln["confidence"] == "low" and ln["ca"] is None for ln in on_p1)
        rows = _level2(links)
        assert len(rows) == len(on_p1) >= 1
        assert {ln["event_id"] for ln in rows} == {ln["event_id"] for ln in on_p1}
        for ln in rows:
            assert ln["need_item"] == fan.p1_item != ln["delayed_item"]
            assert _order_key(ln) == p2 and ln["prod_item"] == P2_ITEM
            assert ln["path"] == fan.p1_item
            assert ln["need_date"] == plan_end - DAY and ln["d_plan_end"] == plan_end
            assert ln["qty_needed"] == P2_QTY and ln["partly_issued"] is False
            assert _customer_key(ln) == fan.p1_customer
            assert ln["customer_link_source"] == "as_built" and ln["confidence"] == "medium"
            assert ln["both_links"] is False and ln["mrp_agrees_as_built"] is False


Builder = Callable[[Path, FanOut], None]


def _climb_variant(
    *,
    need_offset: int = 2,
    unlink: dict[str, Any] | None = None,
    parent: dict[str, Any] | None = None,
) -> Builder:
    """P2's need date = P1's planned end + `need_offset` days; P1 unlinked as `unlink` says."""

    def build(data: Path, fan: FanOut) -> None:
        _unlink_p1(data, fan, **{k: _on(fan, v) for k, v in (unlink or {}).items()})
        extra = {k: fan.as_of + v * DAY for k, v in (parent or {}).items()}
        plan_end = fan.p1_plan_end + (need_offset + 1) * DAY
        _add_parent_order(data, fan, plan_end=plan_end, **extra)

    return build


def _on(fan: FanOut, value: Any) -> Any:
    """An int offset in the variant tables means as_of + that many days."""
    return fan.as_of + value * DAY if isinstance(value, int) else value


CLIMB_VARIANTS: dict[str, tuple[Builder, bool]] = {
    # (builder, a level-2 row is expected)
    "p1 keeps its as-built customer link": (_climb_variant(unlink={"keep_as_built": True}), False),
    "p1 pegging exported on as_of": (
        _climb_variant(unlink={"keep_pegging": True, "pegging_exported": 0}),
        False,
    ),
    "p1 pegging exported after as_of": (
        _climb_variant(unlink={"keep_pegging": True, "pegging_exported": 1}),
        True,
    ),
    "p2 released after as_of": (_climb_variant(parent={"released": 1}), False),
    "p2 completed on as_of": (_climb_variant(parent={"completed": 0}), False),
    "p2 component issued on as_of": (_climb_variant(parent={"issued": 0}), False),
    "p2 need 8 days before p1 end": (_climb_variant(need_offset=-8), False),
    "p2 need 7 days before p1 end": (_climb_variant(need_offset=-7), True),
    "p2 need 60 days after p1 end": (_climb_variant(need_offset=60), True),
    "p2 need 61 days after p1 end": (_climb_variant(need_offset=61), False),
}


@pytest.mark.parametrize("variant", list(CLIMB_VARIANTS), ids=list(CLIMB_VARIANTS))
def test_level2_climb_guards(copy: Path, fan: FanOut, variant: str) -> None:
    build, expected = CLIMB_VARIANTS[variant]
    build(copy, fan)
    with _links(copy) as run:
        links = run.links_of(fan.email_id)
        hits = {ln["event_id"] for ln in links if ln["level"] == 1 and _order_key(ln) == fan.p1}
        assert hits, "P1 must stay a level-1 demand in every variant"
        rows = _level2(links)
        assert {ln["event_id"] for ln in rows} == (hits if expected else set())
        assert all(_order_key(ln) == fan.p2 for ln in rows)


def test_level2_impact_is_the_child_overshoot_minus_the_baseline(copy: Path, fan: FanOut) -> None:
    """P2 needs P1's item two days before P1's planned end (so P1 already overshoots it by two
    days in the baseline); P1 finishes late by its own delay -> P2 is late by the extra
    overshoot only, with no cover dates of its own."""
    _unlink_p1(copy, fan)
    plan_end = fan.p1_plan_end - DAY
    _add_parent_order(copy, fan, plan_end=plan_end, customer=fan.p1_customer)
    need = plan_end - DAY

    changed = run_reference(copy, CFG)

    ids = {e["event_id"] for e in _events_of(changed, fan.email_id)}
    links = _rows_of(changed.impact_links, ids)
    parents = [r for r in links if r["level"] == 2]
    assert parents and {_order_key(r) for r in parents} == {fan.p2}
    for parent in parents:
        child = next(
            r
            for r in links
            if r["event_id"] == parent["event_id"] and r["level"] == 1 and _order_key(r) == fan.p1
        )
        overshoot = max((child["new_completion"] - need).days, 0)
        baseline = max((child["d_plan_end"] - need).days, 0)
        assert child["delay_days"] > 0 and overshoot > baseline > 0  # the case is live
        assert child["customer_slack"] is None  # P1 has no customer any more
        assert parent["cover_new"] is None and parent["cover_base"] is None
        assert parent["delay_days"] == overshoot - baseline
        assert parent["new_completion"] == plan_end + (overshoot - baseline) * DAY
        assert parent["customer_slack"] == (parent["customer_due"] - parent["new_completion"]).days
        assert parent["hit"] is True and parent["need_date"] == need
    for event in _rows_of(changed.impact_events, ids):
        mine = [r for r in links if r["event_id"] == event["event_id"]]
        assert event["demands"] == len(mine)
        assert event["max_delay_days"] == max(r["delay_days"] for r in mine)


# ================================================================ 2. level-1 as_of filters
@pytest.mark.parametrize(
    ("fully_issued", "kept"),
    [(True, False), (False, True)],
    ids=["issued on as_of: no demand", "first issue only: demand kept, partly_issued"],
)
def test_component_issued_on_as_of_is_no_demand_for_that_item_only(
    copy: Path, fan: FanOut, result: RunResult, fully_issued: bool, kept: bool
) -> None:
    events = {e["item"]: e["event_id"] for e in _events_of(result, fan.email_id)}
    comps = [r for r in _read(copy, "production_components") if _po_key3(r) == fan.p1]
    issued_item, other_item = (r["component"] for r in comps[:2])
    assert {issued_item, other_item} <= set(events) and issued_item != other_item
    before = _rows_of(result.links, {events[issued_item]})
    assert fan.p1 in {_order_key(ln) for ln in before}

    def change(r: Row) -> Row | None:
        if _po_key3(r) != fan.p1 or r["component"] != issued_item:
            return None
        issued = {"d_issued": fan.as_of, "qty_issued": r["qty_required"]} if fully_issued else {}
        return {**r, "d_first_issue": fan.as_of, **issued}

    _edit(copy, "production_components", change)
    with _links(copy) as run:
        on_item = [ln for ln in run.links if ln["event_id"] == events[issued_item]]
        on_other = [ln for ln in run.links if ln["event_id"] == events[other_item]]
        mine = [ln for ln in on_item if _order_key(ln) == fan.p1]
        assert bool(mine) is kept
        assert all(ln["partly_issued"] is True for ln in mine)
        assert fan.p1 in {_order_key(ln) for ln in on_other}
        assert all(ln["partly_issued"] is False for ln in on_other if _order_key(ln) == fan.p1)


def test_order_completed_on_as_of_is_no_demand(copy: Path, fan: FanOut, result: RunResult) -> None:
    before = result.links.to_pylist()
    ids = {e["event_id"] for e in _events_of(result, fan.email_id)}
    was = [ln for ln in before if ln["event_id"] in ids and _order_key(ln) == fan.p1]
    assert len(was) >= 1

    def change(r: Row) -> Row | None:
        if _po_key3(r) != fan.p1:
            return None
        done = {"d_completed": fan.as_of, "d_first_receipt": fan.as_of, "d_due": fan.as_of}
        return {**r, **done, "closed_flag": "S", "qty_produced": r["qty"]}

    _edit(copy, "production_orders", change)
    with _links(copy) as run:
        links = run.links_of(fan.email_id)
        assert all(_order_key(ln) != fan.p1 for ln in links)
        assert len(links) == len([ln for ln in before if ln["event_id"] in ids]) - len(was)


# ================================================================ 3. BOM validity window
def _bom_switch(package_dir: Path, cases: dict[str, Any]) -> date:
    bv = cases["bom_version"]
    (line,) = [
        r
        for r in _read(package_dir, "bom_line")
        if r["md_coddb"] == bv["bom"] and r["md_codfigli"] == bv["until"]
    ]
    return date.fromisoformat(str(line["md_dtfival"])[:10])


def _products_with_bom(package_dir: Path, bom: str) -> set[str]:
    return {r["ar_codart"] for r in _read(package_dir, "item_master") if r["ar_coddb"] == bom}


def test_event_before_the_bom_switch_reaches_the_old_parent(
    package_dir: Path, result: RunResult, cases: dict[str, Any]
) -> None:
    """What the generator provides: the `until` child has an event before the switch date, and
    its BOM demand is on the product whose BOM changed."""
    bv = cases["bom_version"]
    switch = _bom_switch(package_dir, cases)
    products = _products_with_bom(package_dir, bv["bom"])
    ids = {
        e["event_id"]
        for e in result.events.to_pylist()
        if e["item"] == bv["until"] and e["as_of"] < switch
    }
    assert ids, "the synthetic package should have an event on the old child before the switch"
    reached = {
        ln["customer_item"] for ln in _rows_of(result.links, ids) if ln["demand_source"] == "bom"
    }
    assert reached & products


@pytest.mark.parametrize(
    ("switch_offset", "valid"),
    [(None, "from"), (0, "from"), (1, "until")],
    ids=["switch before as_of", "switch on as_of", "switch after as_of"],
)
def test_where_used_takes_only_the_bom_line_valid_on_as_of(
    copy: Path,
    package_dir: Path,
    cases: dict[str, Any],
    result: RunResult,
    switch_offset: int | None,
    valid: str,
) -> None:
    """Two events on the same day, one on each child of the versioned BOM; a customer line on
    the product with no production order. Only the child valid on as_of (d_in <= as_of < d_fi)
    reaches it: at the switch date itself the new line is valid and the old one is not."""
    bv = cases["bom_version"]
    emails = {"until": cases["stock_short"]["email_id"], "from": cases["stock_covered"]["email_id"]}
    as_of = {e["as_of"] for name in emails for e in _events_of(result, emails[name])}
    assert len(as_of) == 1
    day = as_of.pop()
    items = {emails[name]: bv[name] for name in emails}
    _edit(
        copy,
        "delay_events",
        lambda r: {**r, "item": items[r["email_id"]]} if r["email_id"] in items else None,
    )
    product = sorted(_products_with_bom(package_dir, bv["bom"]))[0]
    line = _add_customer_line(copy, product, day - 5 * DAY, day + 30 * DAY)
    if switch_offset is not None:
        switch = ts(day + switch_offset * DAY)

        def change(r: Row) -> Row | None:
            if r["md_coddb"] != bv["bom"]:
                return None
            if r["md_codfigli"] == bv["until"]:
                return {**r, "md_dtfival": switch}
            if r["md_codfigli"] == bv["from"]:
                return {**r, "md_dtinval": switch}
            return None

        _edit(copy, "bom_line", change)
    with _links(copy) as run:
        for name, email in emails.items():
            bom_rows = [ln for ln in run.links_of(email) if ln["demand_source"] == "bom"]
            reached = {_customer_key(ln) for ln in bom_rows}
            assert (line in reached) is (name == valid), name


# ================================================================ 4. named cases
@pytest.mark.parametrize(
    ("case", "shift_days"),
    [("forwarder_eta", 0), ("ship_date", CFG.ship_days)],
    ids=["forwarder ETA is an arrival date", "ship date + ship days"],
)
def test_announced_date_kind_sets_the_arrival(
    result: RunResult, cases: dict[str, Any], case: str, shift_days: int
) -> None:
    """A forwarder's ETA is an arrival (date_kind arrival): the cover moves to the new date
    itself; a ship date moves it by the ship days."""
    (event,) = _events_of(result, cases[case]["email_id"])
    assert event["item"] == cases[case]["item"]
    assert event["date_kind"] == ("arrival" if shift_days == 0 else "ship")
    rows = _rows_of(result.impact_links, {event["event_id"]})
    moved = [r for r in rows if r["cover_new"] != r["cover_base"]]
    assert moved, "the announced date must move at least one cover"
    for r in moved:
        assert r["cover_base"] == event["d_original"]
        assert r["cover_new"] == event["new_date"] + shift_days * DAY
        assert r["delay_days"] == (r["cover_new"] - max(r["cover_base"], r["need_date"])).days


def test_medium_confidence_event_runs_and_its_links_keep_the_link_rule(
    result: RunResult, cases: dict[str, Any]
) -> None:
    """The email -> PO match confidence is carried on the event; the engine runs the event like
    any other and the link confidence follows the demand / customer-link rule alone (the
    reference does not fold the match confidence in). Nothing else is engine-observable."""
    case = cases["medium_confidence"]
    (event,) = _events_of(result, case["email_id"])
    assert event["match_confidence"] == "medium" and event["item"] == case["item"]
    links = _rows_of(result.links, {event["event_id"]})
    assert links and {ln["confidence"] for ln in links} <= set(CONFIDENCES)
    assert all(ln["confidence"] == _confidence_rule(ln) for ln in links)
    (impact,) = _rows_of(result.impact_events, {event["event_id"]})
    assert impact["proposal"] in PROPOSALS and impact["demands"] == len(links)


def test_stock_covered_is_still_short_because_phase_0_reads_no_stock(
    copy: Path, result: RunResult, cases: dict[str, Any]
) -> None:
    """The generator puts more stock on hand than every demand of the item; the reference
    allocates supply only, so the event is still hit. Removing the stock table changes
    nothing."""
    case = cases["stock_covered"]
    (event,) = _events_of(result, case["email_id"])
    stock = [
        r
        for r in _read(copy, "stock_projection")
        if r["item"] == case["item"] and r["snapshot_on"] <= event["as_of"]
    ]
    on_hand = max(r["on_hand"] for r in stock)
    links = _rows_of(result.links, {event["event_id"]})
    assert links and on_hand >= sum(ln["qty_needed"] for ln in links)
    (impact,) = _rows_of(result.impact_events, {event["event_id"]})
    assert impact["demands_hit"] > 0 and impact["short_qty"] > 0

    _remove_table(copy, "stock_projection")
    changed = run_reference(copy, CFG)

    assert changed.links.equals(result.links)
    assert changed.impact_links.equals(result.impact_links)
    assert changed.impact_events.equals(result.impact_events)


def test_unit_mismatch_quantities_are_taken_as_exported(
    package_dir: Path, result: RunResult, cases: dict[str, Any]
) -> None:
    """The item is bought in one unit and used per piece in a BOM (what the case provides). The
    reference does not convert: as-built demand = the component line's qty_required, BOM demand
    = qty per top item x customer qty, both as exported."""
    case = cases["unit_mismatch"]
    (item,) = [r for r in _read(package_dir, "item_master") if r["ar_codart"] == case["item"]]
    assert item["ar_unmis"] == case["item_unit"]
    bom_lines = [r for r in _read(package_dir, "bom_line") if r["md_codfigli"] == case["item"]]
    assert bom_lines and {r["md_unmis"] for r in bom_lines} == {case["bom_unit"]}
    qty_per = {r["md_coddb"]: float(r["md_quant"]) for r in bom_lines}
    bom_of = {r["ar_codart"]: r["ar_coddb"] for r in _read(package_dir, "item_master")}
    required: dict[Key3, float] = {}
    for r in _read(package_dir, "production_components"):
        if r["component"] == case["item"]:
            required[_po_key3(r)] = required.get(_po_key3(r), 0.0) + r["qty_required"]

    ids = {e["event_id"] for e in result.events.to_pylist() if e["item"] == case["item"]}
    assert ids, "the synthetic package should have an event on the unit-mismatch item"
    links = _rows_of(result.links, ids)
    assert links and {ln["demand_source"] for ln in links} == {"as_built", "bom"}
    for ln in links:
        if ln["demand_source"] == "as_built":
            assert ln["qty_needed"] == required[_order_key(ln)]
        else:
            assert ln["qty_needed"] == qty_per[bom_of[ln["customer_item"]]] * ln["customer_qty"]
    assert _rows_of(result.impact_events, ids)


# ================================================================ 5. as_of is per event
def test_other_supply_is_read_as_of_each_event(copy: Path, fan: FanOut) -> None:
    """A PO line ordered between two events on the same item is other supply for the later
    event only."""
    later = fan.as_of + 4 * DAY
    item = _add_later_event(copy, fan, later)
    ordered = fan.as_of + 2 * DAY
    promised = ordered + 30 * DAY
    _add_po_line(copy, fan, item, ordered, promised)
    with _links(copy) as run:
        other = other_supply(run.con, run.events_table).to_pylist()
        first, second = _event_on(run, fan.email_id, item), _event_on(run, LATER_EMAIL, item)
        assert next(e for e in run.events if e["event_id"] == second)["as_of"] == later

        def arrivals(event_id: int) -> set[tuple[date, float]]:
            return {(r["arr"], r["qty"]) for r in other if r["event_id"] == event_id}

        assert (promised, 5.0) not in arrivals(first)
        assert arrivals(second) == arrivals(first) | {(promised, 5.0)}


def test_customer_line_shipped_between_two_events_is_shipped_for_the_later_one_only(
    copy: Path, fan: FanOut
) -> None:
    later = fan.as_of + 4 * DAY
    item = _add_later_event(copy, fan, later)
    shipped = fan.as_of + 2 * DAY
    _edit(
        copy,
        "customer_lines",
        lambda r: (
            {
                **r,
                "d_shipped": shipped,
                "d_first_shipment": shipped,
                "shipped": True,
                "closed_flag": "S",
                "qty_shipped": r["qty"],
                "n_shipments": 1,
            }
            if (r["a"], r["n"], r["r"]) == fan.p1_customer
            else None
        ),
    )
    with _links(copy) as run:
        first, second = _event_on(run, fan.email_id, item), _event_on(run, LATER_EMAIL, item)
        rows = {
            e: [ln for ln in run.links if ln["event_id"] == e and _order_key(ln) == fan.p1]
            for e in (first, second)
        }
        assert len(rows[first]) == len(rows[second]) == 1
        assert rows[first][0]["customer_link_source"] == "mrp"
        assert rows[first][0]["confidence"] == "high"
        assert rows[second][0]["customer_link_source"] == "already_shipped"
        assert rows[second][0]["confidence"] == "low"
        assert all(r[0]["t_customer_shipped"] == shipped for r in rows.values())
        assert all(_customer_key(r[0]) == fan.p1_customer for r in rows.values())


# ================================================================ 6. risk mode on the package
def test_risk_mode_moves_at_least_one_cover_on_the_package(
    package_dir: Path, result: RunResult
) -> None:
    risk = run_reference(package_dir, EngineConfig(arrival="risk", stock_mode="off"))
    announced = {_link_key(r): r for r in result.impact_links.to_pylist()}
    moved, later_delay = 0, 0
    for r in risk.impact_links.to_pylist():
        a = announced[_link_key(r)]
        if r["cover_new"] is not None and a["cover_new"] is not None:
            moved += r["cover_new"] > a["cover_new"]
        later_delay += r["delay_days"] > a["delay_days"]
    assert moved > 0 and later_delay > 0
