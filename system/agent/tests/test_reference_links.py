"""Reference links (`reference.links`) on the synthetic package: events, demands, customer links.

Table-driven on `write_contract(ChainConfig())` (seed 7) and its truth file. Cases the generator
does not reach at any event's as_of (pegging that disagrees, pegging exported after as_of, a
non-phantom sub-assembly, an already-shipped customer line) are built on a copy of the package.
Assertions are on counts, keys and dates; nothing is printed.
"""

import json
import shutil
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import CASES_FILE, write_contract
from steps.pipeline.build_links import build_links
from steps.s03_po_line.events import build_events
from steps.s05_stock_and_other_supply.supply import OTHER_SUPPLY_COLUMNS, other_supply
from steps.shared.contract import schema as cs
from steps.shared.contract.reader import open_contract
from steps.shared.engine.checks import event_summary, link_checks
from steps.shared.engine.schema import (
    CONFIDENCES,
    CUSTOMER_LINK_SOURCES,
    DEMAND_SOURCES,
    EVENT_COLUMNS,
    LINK_COLUMNS,
    EngineConfig,
    arrow_schema,
)

Row = dict[str, Any]
CFG = EngineConfig()
CHECK_NAMES = [
    "events",
    "links rows / events with any link",
    "events with >=1 production order / >=1 customer line",
    "events with a need before the new date (potential shortage, stock unknown)",
    "prod orders per event p50/p90/max",
    "customer lines per event p50/p90/max",
    "links by demand_source / customer_link_source",
    "links by level",
    "MRP vs as-built agreement where both exist",
    "leak check: production orders created after as_of (must be 0)",
    "leak check: completed/shipped before as_of (must be 0)",
    "prod orders / customer lines needing the item BEFORE the new date, per event p50/p90/max",
    "confidence",
    "events with tied need dates among level-1/bom demands",
    "events sharing an event_key",
]


@dataclass(frozen=True)
class Run:
    con: duckdb.DuckDBPyConnection
    cases: dict[str, Any]
    events: list[Row]
    links: list[Row]
    events_table: pa.Table
    links_table: pa.Table

    def sql(self, query: str) -> list[tuple[Any, ...]]:
        return self.con.sql(query).fetchall()

    def event_ids(self, email_id: str) -> set[int]:
        return {e["event_id"] for e in self.events if e["email_id"] == email_id}

    def links_of(self, email_id: str) -> list[Row]:
        ids = self.event_ids(email_id)
        return [ln for ln in self.links if ln["event_id"] in ids]


def _run(data_dir: Path, cfg: EngineConfig = CFG) -> Run:
    cases = json.loads((data_dir / CASES_FILE).read_text("utf-8"))
    _package, con = open_contract(data_dir)
    events = build_events(con)
    links = build_links(con, events, cfg)
    return Run(con, cases, events.to_pylist(), links.to_pylist(), events, links)


@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("contract")
    write_contract(ChainConfig(), out)
    return out


@pytest.fixture(scope="module")
def run(package_dir: Path) -> Iterator[Run]:
    r = _run(package_dir)
    yield r
    r.con.close()


@pytest.fixture
def copy(package_dir: Path, tmp_path: Path) -> Path:
    shutil.copytree(package_dir, tmp_path / "data")
    return tmp_path / "data"


def _mutate(data: Path, table: str, change: Callable[[Row], Row | None]) -> None:
    """Rewrite one contract table row by row (`change` returns the new row, None = unchanged)."""
    spec = cs.BY_NAME[table]
    path = data / cs.CONTRACT_DIR / spec.file
    rows = [change(r) or r for r in pq.read_table(path).to_pylist()]
    pq.write_table(pa.Table.from_pylist(rows, schema=spec.schema), path)


def _po_key(row: Row, cols: tuple[str, ...] = cs.PO_KEY) -> tuple[str, ...]:
    return tuple(str(row[c]) for c in cols)


def _order_key(row: Row) -> tuple[str, str, str]:
    return (str(row["pa"]), str(row["ps"]), str(row["pn"]))


def _customer_key(row: Row) -> tuple[str, str, str]:
    return (str(row["ca"]), str(row["cn"]), str(row["cr"]))


def _head(key: list[str]) -> str:
    return f"H{key[0]}{int(key[2]):08d}"


# ---------------------------------------------------------------- shapes
def test_output_schemas(run: Run) -> None:
    assert run.events_table.schema == arrow_schema(EVENT_COLUMNS)
    assert run.links_table.schema == arrow_schema(LINK_COLUMNS)
    other = other_supply(run.con, run.events_table)
    assert other.schema == arrow_schema(OTHER_SUPPLY_COLUMNS)
    summary = event_summary(run.con, run.events_table, run.links_table)
    assert summary.column_names[:5] == [
        "event_id",
        "as_of",
        "item",
        "new_date",
        "slip_days_vs_original",
    ]
    assert summary.num_rows == len(run.events)


def test_one_event_per_delay_event_with_dense_ordered_ids(run: Run) -> None:
    (count,) = run.sql("SELECT count(*) FROM delay_events")[0]
    assert len(run.events) == count
    assert [e["event_id"] for e in run.events] == list(range(1, count + 1))
    keys = [(e["as_of"], e["email_id"], e["line_no"], e["a"], e["n"], e["r"]) for e in run.events]
    assert keys == sorted(keys)
    assert all(e["item"] is not None for e in run.events)


def test_determinism(package_dir: Path, run: Run) -> None:
    again = _run(package_dir)
    try:
        assert again.events_table.equals(run.events_table)
        assert again.links_table.equals(run.links_table)
    finally:
        again.con.close()


# ---------------------------------------------------------------- cases
def test_order_level_event_gives_one_event_per_po_line(run: Run) -> None:
    case = run.cases["order_level"]
    events = [e for e in run.events if e["email_id"] == case["email_id"]]
    expected = {tuple(k) for k in case["po_lines"]}
    assert {_po_key(e) for e in events} == expected
    assert {e["event_scope"] for e in events} == {"order"}
    items = dict(run.sql("SELECT (a, s, n, r), item FROM po_lines"))
    assert [e["item"] for e in events] == [items[_po_key(e)] for e in events]  # filled from the PO


def test_fan_out(run: Run) -> None:
    """3 components -> 4 production orders at level 1 -> 4 customer lines, all via pegging."""
    case = run.cases["fan_out"]
    events = [e for e in run.events if e["email_id"] == case["email_id"]]
    assert sorted(e["item"] for e in events) == case["components"]
    links = run.links_of(case["email_id"])
    assert len(links) == 6 and {ln["demand_source"] for ln in links} == {"as_built"}
    assert {ln["level"] for ln in links} == {1}
    for e in events:  # every component feeds two orders
        assert len([ln for ln in links if ln["event_id"] == e["event_id"]]) == 2
    assert {_order_key(ln) for ln in links} == {tuple(k[:3]) for k in case["production_orders"]}
    expected_lines = {(k[0], k[2], k[3]) for k in case["customer_lines"]}
    assert {_customer_key(ln) for ln in links} == expected_lines
    assert {ln["customer"] for ln in links} == set(case["customers"])
    for ln in links:
        assert ln["delayed_item"] == ln["need_item"]
        assert ln["customer_link_source"] == "mrp" and ln["confidence"] == "high"
        assert ln["mrp_agrees_as_built"] is True and ln["both_links"] is True
        assert ln["need_date"] == ln["d_plan_end"] - timedelta(days=1)
        assert ln["p_order"] <= ln["as_of"] < ln["need_date"] < ln["customer_due"]
    dues = dict(run.sql("SELECT (a, n, r), d_original FROM customer_lines"))
    assert all(ln["customer_due"] == dues[_customer_key(ln)] for ln in links)


def test_pegging_disagrees_keeps_both_links_and_prefers_mrp(copy: Path, run: Run) -> None:
    """Pegging exported on or before as_of that names another customer line: both links kept,
    `mrp_agrees_as_built` false, the MRP line is the customer link (generator case
    `pegging_disagrees` is out of every event's window, so it is rebuilt on the fan-out)."""
    case = run.cases["fan_out"]
    order, other_line = case["production_orders"][0], case["customer_lines"][1]
    (other_code,) = run.sql(
        f"SELECT order_code FROM customer_lines WHERE a = '{other_line[0]}' "
        f"AND n = '{other_line[2]}' AND r = '{other_line[3]}'"
    )[0]
    _mutate(
        copy,
        "mrp_pegging",
        lambda r: {**r, "CORDER": other_code} if r["ERPDOC"] == _head(order) else None,
    )
    changed = _run(copy)
    try:
        links = [
            ln for ln in changed.links_of(case["email_id"]) if _order_key(ln) == tuple(order[:3])
        ]
        assert len(links) == 2
        for ln in links:
            assert ln["both_links"] is True and ln["mrp_agrees_as_built"] is False
            assert ln["customer_link_source"] == "mrp" and ln["confidence"] == "high"
            assert _customer_key(ln) == (other_line[0], other_line[2], other_line[3])
        assert len(changed.links) == len(run.links)
    finally:
        changed.con.close()


def test_pegging_exported_after_as_of_falls_back_to_as_built(copy: Path, run: Run) -> None:
    case = run.cases["fan_out"]
    order = case["production_orders"][0]
    _mutate(
        copy,
        "mrp_pegging",
        lambda r: (
            {**r, "EXPDATE": "2025-12-31 00:00:00.000"} if r["ERPDOC"] == _head(order) else None
        ),
    )
    changed = _run(copy)
    try:
        links = [
            ln for ln in changed.links_of(case["email_id"]) if _order_key(ln) == tuple(order[:3])
        ]
        assert len(links) == 2
        line = case["customer_lines"][0]
        for ln in links:
            assert ln["customer_link_source"] == "as_built" and ln["confidence"] == "medium"
            assert ln["both_links"] is False and ln["mrp_agrees_as_built"] is False
            assert _customer_key(ln) == (line[0], line[2], line[3])
    finally:
        changed.con.close()


def test_bom_only_customer_line(run: Run) -> None:
    """A customer line whose production order is created after as_of is BOM demand: confidence
    low, need date = customer due - the item's median production lead time over the on-time
    orders completed by as_of (post-parity prodlt fix), or the default when there is none."""
    case, event = run.cases["bom_only"], run.cases["stock_short"]
    assert event["in_bom_of"] == "PD0812AA"
    key = (case["customer_line"][0], case["customer_line"][2], case["customer_line"][3])
    links = [ln for ln in run.links_of(event["email_id"]) if _customer_key(ln) == key]
    assert len(links) == 1
    ln = links[0]
    assert ln["demand_source"] == "bom" and ln["customer_link_source"] == "bom"
    assert ln["confidence"] == "low" and ln["level"] == 1
    assert ln["customer_item"] == event["in_bom_of"]
    assert ln["pa"] is None and ln["path"] is None and ln["mrp_agrees_as_built"] is None
    created = date.fromisoformat(case["production_created"])
    assert created > ln["as_of"]
    (lead_time,) = run.sql(
        "SELECT CAST(median(d_original - d_plan_start) AS INT) FROM production_orders "
        "WHERE d_original >= d_plan_start AND d_completed <= d_original + 7 AND item = 'PD0812AA' "
        f"AND d_completed <= DATE '{ln['as_of']}'"
    )[0]
    if lead_time is None:
        lead_time = CFG.bom_lead_time_default
    assert ln["need_date"] == ln["customer_due"] - timedelta(days=int(lead_time))
    order = tuple(case["production_order"][:3])  # not a demand before it exists
    assert all(_order_key(x) != order for x in run.links if x["as_of"] < created)


def _children(run: Run, bom: str) -> set[str]:
    return {c for (c,) in run.sql(f"SELECT md_codfigli FROM bom_line WHERE md_coddb = '{bom}'")}


def _bom_reach(run: Run, items: set[str]) -> dict[int, set[tuple[str, int]]]:
    """Per event on one of `items`: the (customer item, level) pairs of its BOM demand."""
    ids = {e["event_id"] for e in run.events if e["item"] in items}
    assert ids, "the synthetic package has no event on these components"
    out: dict[int, set[tuple[str, int]]] = {i: set() for i in ids}
    for ln in run.links:
        if ln["event_id"] in ids and ln["demand_source"] == "bom":
            out[ln["event_id"]].add((ln["customer_item"], ln["level"]))
    return out


def test_shared_bom_reaches_both_items(run: Run) -> None:
    case = run.cases["shared_bom"]
    reach = _bom_reach(run, _children(run, case["bom"]))
    seen = {item for pairs in reach.values() for item, _lvl in pairs}
    assert set(case["items"]) <= seen
    assert all(lvl == 1 for pairs in reach.values() for item, lvl in pairs if item in case["items"])


def test_phantom_bom_is_climbed_through(run: Run) -> None:
    case = run.cases["phantom_bom"]
    reach = _bom_reach(run, _children(run, case["kit"]))
    assert all(pairs == {(case["item"], 2)} for pairs in reach.values()), reach


def test_non_phantom_bom_is_climbed_through_too(copy: Path, run: Run) -> None:
    """reference: the where-used ignores db_fantasma, so an 'N' sub-assembly is climbed like a
    kit (built on a copy: the generator has no PO line on the sub-assembly's components)."""
    case, event = run.cases["non_phantom_bom"], run.cases["stock_short"]
    child = sorted(_children(run, case["sub"]))[0]
    _mutate(
        copy,
        "delay_events",
        lambda r: {**r, "item": child} if r["email_id"] == event["email_id"] else None,
    )
    changed = _run(copy)
    try:
        links = changed.links_of(event["email_id"])
        assert links and {ln["demand_source"] for ln in links} == {"bom"}
        assert {(ln["customer_item"], ln["level"]) for ln in links} == {(case["item"], 2)}
    finally:
        changed.con.close()


def test_already_shipped_customer_line(copy: Path, run: Run) -> None:
    case = run.cases["fan_out"]
    order, line = case["production_orders"][0], case["customer_lines"][0]
    as_of = min(e["as_of"] for e in run.events if e["email_id"] == case["email_id"])
    shipped = as_of - timedelta(days=1)
    _mutate(
        copy,
        "customer_lines",
        lambda r: (
            {**r, "d_shipped": shipped, "d_first_shipment": shipped}
            if _po_key(r) == tuple(line)
            else None
        ),
    )
    changed = _run(copy)
    try:
        links = [
            ln for ln in changed.links_of(case["email_id"]) if _order_key(ln) == tuple(order[:3])
        ]
        assert len(links) == 2  # the production-order demand is kept
        for ln in links:
            assert ln["customer_link_source"] == "already_shipped" and ln["confidence"] == "low"
            assert ln["t_customer_shipped"] == shipped
        checks = dict(link_checks(changed.con, changed.events_table, changed.links_table))
        assert checks[CHECK_NAMES[10]] == 0
        summary = event_summary(changed.con, changed.events_table, changed.links_table).to_pylist()
        hit = [s for s in summary if s["event_id"] in changed.event_ids(case["email_id"])]
        shipped_key = (line[0], line[2], line[3])  # the shipped line no longer counts
        expected = [
            len(
                {_customer_key(ln) for ln in run.links if ln["event_id"] == s["event_id"]}
                - {shipped_key}
            )
            for s in hit
        ]
        assert [s["customer_lines"] for s in hit] == expected == [1, 1, 2]
    finally:
        changed.con.close()


# ---------------------------------------------------------------- rules on every link
def test_enum_values_and_confidence_rule(run: Run) -> None:
    assert {ln["confidence"] for ln in run.links} <= set(CONFIDENCES)
    assert {ln["customer_link_source"] for ln in run.links} <= set(CUSTOMER_LINK_SOURCES)
    assert {ln["demand_source"] for ln in run.links} == set(DEMAND_SOURCES)
    for ln in run.links:
        if ln["demand_source"] == "bom":
            expected = "low"
        elif ln["customer_link_source"] == "mrp" and ln["level"] == 1:
            expected = "high"
        elif ln["customer_link_source"] in ("mrp", "as_built"):
            expected = "medium"
        else:
            expected = "low"
        assert ln["confidence"] == expected


def test_nothing_after_as_of_is_read(run: Run) -> None:
    checks = dict(link_checks(run.con, run.events_table, run.links_table))
    assert checks[CHECK_NAMES[9]] == 0 and checks[CHECK_NAMES[10]] == 0
    new_dates = {e["event_id"]: e["new_date"] for e in run.events}
    for ln in run.links:
        assert ln["need_before_new_date"] == (ln["need_date"] < new_dates[ln["event_id"]])
        as_of = ln["as_of"]
        if ln["demand_source"] == "as_built":
            assert ln["p_order"] <= as_of
            assert ln["t_prod_completed"] is None or ln["t_prod_completed"] > as_of
            lookback, horizon = timedelta(CFG.lookback_days), timedelta(CFG.horizon_days)
            assert as_of - lookback <= ln["need_date"] <= as_of + horizon
        else:
            window = timedelta(CFG.horizon_days + CFG.bom_due_extra_days)
            assert as_of <= ln["customer_due"] <= as_of + window
        if ln["t_customer_shipped"] is not None and ln["t_customer_shipped"] <= as_of:
            assert ln["customer_link_source"] == "already_shipped"


def test_levels(run: Run) -> None:
    assert {ln["level"] for ln in run.links if ln["demand_source"] == "as_built"} == {1}
    assert {ln["level"] for ln in run.links if ln["demand_source"] == "bom"} == {1, 2}


def test_horizon_from_config(package_dir: Path, run: Run) -> None:
    short = _run(package_dir, EngineConfig(horizon_days=10))
    try:
        as_built = [ln for ln in short.links if ln["demand_source"] == "as_built"]
        assert as_built and len(as_built) < len(run.links)
        assert all(ln["need_date"] <= ln["as_of"] + timedelta(days=10) for ln in as_built)
    finally:
        short.con.close()


# ---------------------------------------------------------------- other supply, summary, checks
def test_other_supply_two_pos_for_one_item(run: Run) -> None:
    case = run.cases["two_pos_one_item"]
    (event_id,) = run.event_ids(case["email_id"])
    rows = [
        r for r in other_supply(run.con, run.events_table).to_pylist() if r["event_id"] == event_id
    ]
    event = next(e for e in run.events if e["event_id"] == event_id)
    (other_date, other_qty) = run.sql(
        f"SELECT d_original, qty FROM po_lines WHERE a = '{case['other_po_line'][0]}' "
        f"AND n = '{case['other_po_line'][2]}' AND r = '{case['other_po_line'][3]}'"
    )[0]
    assert {"arr": other_date, "qty": other_qty, "event_id": event_id} in rows
    key = " AND ".join(f"{c} = '{event[c]}'" for c in cs.PO_KEY)
    expected = run.sql(
        f"SELECT count(*) FROM po_lines WHERE item = '{event['item']}' "
        f"AND d_order <= DATE '{event['as_of']}' "
        f"AND (d_received IS NULL OR d_received > DATE '{event['as_of']}' "
        "OR (coalesce(closed_flag, '') <> 'S' AND coalesce(qty_received, 0) < qty)) "
        f"AND NOT ({key})"
    )[0][0]
    assert len(rows) == expected and all(r["qty"] > 0 for r in rows)


def test_event_summary_fan_out(run: Run) -> None:
    case = run.cases["fan_out"]
    summary = event_summary(run.con, run.events_table, run.links_table).to_pylist()
    hit = [s for s in summary if s["event_id"] in run.event_ids(case["email_id"])]
    assert len(hit) == 3
    for s in hit:
        assert (s["prod_orders"], s["customer_lines"], s["customers"], s["bom_demands"]) == (
            2,
            2,
            2,
            0,
        )
        assert s["max_level"] == 1 and s["earliest_need"] < s["earliest_customer_due"]
        assert s["needs_before_new_date"] == 2 and s["customer_lines_before_new_date"] == 2


def test_link_checks_names_and_values(run: Run) -> None:
    checks = link_checks(run.con, run.events_table, run.links_table)
    assert [name for name, _ in checks] == CHECK_NAMES
    values = dict(checks)
    assert values["events"] == len(run.events)
    assert values[CHECK_NAMES[1]] == (len(run.links), len({ln["event_id"] for ln in run.links}))
    by_source = {(src, cls): n for src, cls, n in values[CHECK_NAMES[6]]}
    assert sum(by_source.values()) == len(run.links)
    assert dict(values[CHECK_NAMES[7]]) == {
        lvl: len([ln for ln in run.links if ln["level"] == lvl]) for lvl in (1, 2)
    }
    both, agree = values[CHECK_NAMES[8]]
    assert both == agree == len([ln for ln in run.links if ln["both_links"]])
    assert dict(values["confidence"]).keys() <= set(CONFIDENCES)
    # tie-break exposure: events where two allocated demands share a need date
    allocated = [ln for ln in run.links if ln["level"] == 1 or ln["demand_source"] == "bom"]
    pairs = Counter((ln["event_id"], ln["need_date"]) for ln in allocated)
    tied = {event_id for (event_id, _need), n in pairs.items() if n >= 2}
    assert values[CHECK_NAMES[13]] == len(tied) > 0


def test_engine_reads_every_bom_row_no_dedup(run: Run, copy: Path) -> None:
    """Real data holds the same child twice in one BOM (#20). The reference reads every row and
    the where-used keeps the largest quantity per top item; a duplicate row must not be dropped."""
    event = run.cases["stock_short"]
    before = [
        ln
        for ln in run.links_of(event["email_id"])
        if ln["demand_source"] == "bom" and ln["customer_item"] == event["in_bom_of"]
    ]
    assert before, "the BOM-only case must give BOM demand"
    (bom,) = run.sql(f"SELECT ar_coddb FROM item_master WHERE ar_codart = '{event['in_bom_of']}'")[
        0
    ]
    path = copy / cs.CONTRACT_DIR / cs.BOM_LINE.file
    rows = pq.read_table(path).to_pylist()
    extra = [
        {**r, "md_riga": "900", "md_quant": f"{float(r['md_quant']) * 3:.9f}"}
        for r in rows
        if r["md_coddb"] == bom and r["md_codfigli"] == event["item"]
    ]
    assert len(extra) == 1
    pq.write_table(pa.Table.from_pylist([*rows, *extra], schema=cs.BOM_LINE.schema), path)
    manifest = json.loads((copy / cs.CONTRACT_DIR / cs.MANIFEST).read_text("utf-8"))
    manifest["row_counts"]["bom_line"] += 1
    (copy / cs.CONTRACT_DIR / cs.MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")
    after_run = _run(copy)
    try:
        after = [
            ln
            for ln in after_run.links_of(event["email_id"])
            if ln["demand_source"] == "bom" and ln["customer_item"] == event["in_bom_of"]
        ]
    finally:
        after_run.con.close()
    assert len(after) == len(before)
    assert sorted(ln["qty_needed"] for ln in after) == sorted(3 * ln["qty_needed"] for ln in before)
