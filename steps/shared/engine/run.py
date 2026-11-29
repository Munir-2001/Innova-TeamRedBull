# Shared (steps 3-9): runs the engine over a whole package: events -> links -> impact, with the
#   invariant checks.
# Input -> output: package -> events, supply_demand_links, impact_links, impact_events, report.md.
# Called by: make impact-run, shared/data/contract_data.py.
"""Whole-package run of the reference engine: package -> events -> links -> impact + checks.

Port of `main()` of silver's two scripts (docs/silver/2026-10-30/pipeline): the orchestration of
`build_impact_v0.py` (other supply, re-slip history, the per-event loop, the `bt` backtest list)
on top of the links step. Outputs are the four Arrow tables in the shapes of `schema.py`; the
invariants of CLAUDE.md are checked on every run. `report.md` holds the reference's `checks` and
`backtest` lists and the invariant results (aggregates only): never a row, a code or a name.

A broken invariant raises `InvariantError` **after** the outputs and the report are written, so
the run can be inspected (`RunResult.invariant_problems` carries the same list).
"""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from steps.pipeline.build_links import build_links
from steps.pipeline.impact_event import impact_event
from steps.s03_po_line.events import build_events
from steps.s04_new_date.arrival import Arrival, History, Reslip, reslip
from steps.s05_stock_and_other_supply.stock import (
    StockReading,
    kept_supply,
    stock_readings,
    stock_span,
)
from steps.s05_stock_and_other_supply.supply import other_supply
from steps.s07_customer_orders.margin import NO_TERMS, MarginTerms, load_margin_terms
from steps.shared.contract.reader import ContractPackage, open_contract
from steps.shared.engine.checks import link_checks
from steps.shared.engine.invariants import (
    CHECKS,
    InvariantError,
    check_invariants,
    checks_for,
)
from steps.shared.engine.schema import (
    IMPACT_EVENT_COLUMNS,
    IMPACT_LINK_COLUMNS,
    EngineConfig,
    arrow_schema,
)

Row = dict[str, Any]
Named = tuple[tuple[str, object], ...]

OUTPUT_FILES = {
    "events": "events.parquet",
    "links": "supply_demand_links.parquet",
    "impact_links": "impact_links.parquet",
    "impact_events": "impact_events.parquet",
}
IMPACT_FILES = ("impact_links", "impact_events")  # what `impact-compare` reads
REPORT_FILE = "report.md"


@dataclass(frozen=True)
class RunResult:
    events: pa.Table
    links: pa.Table
    impact_links: pa.Table
    impact_events: pa.Table
    checks: Named  # the links step's `checks` (reference names, counts and quantiles)
    backtest: Named  # `build_impact_v0.py`'s `bt` list
    invariant_problems: tuple[str, ...]  # "name: N rows" per broken invariant; empty = all hold
    synthetic: bool  # the package's manifest flag: false means the rows are real data
    out_dir: Path | None
    stock: Named = ()  # STOCK_MODE=on: the table's span and the events per stock_note; else empty


# Step 6 · Production orders:
def run_reference(
    data_dir: Path,
    cfg: EngineConfig | None = None,
    out_dir: Path | None = None,
    *,
    aggregates_only: bool = False,
) -> RunResult:
    """Run the reference engine on the contract package in `data_dir` (see the module doc).

    With `out_dir`, the four tables and `report.md` are written there (`aggregates_only` keeps
    only the two impact tables and the report). Raises `InvariantError` after writing when an
    invariant breaks."""
    cfg = cfg or EngineConfig()
    package, con = open_contract(data_dir)
    try:
        events = build_events(con)
        links = build_links(con, events, cfg)
        other = other_supply(
            con,
            events,
            flag_partly_received=cfg.stock_mode == "on",
            max_overdue_days=cfg.overdue_supply_max_days,
            flag_same_supplier=True,
        )
        checks = tuple(link_checks(con, events, links))
        history = _reslip_history(con) if cfg.arrival == "risk" else None
        margin = load_margin_terms(con, package.tables) if cfg.margin_t2 != "off" else NO_TERMS
        # the stock table is opened only in stock mode: `off` (parity) never reads it
        stock: dict[int, StockReading] | None = None
        span: tuple[date | None, date | None] = (None, None)
        if cfg.stock_mode == "on":
            stock = stock_readings(con, events, cfg, package.tables)
            span = stock_span(con, package.tables)
    finally:
        con.close()
    impact_links, impact_events = _impact_all(events, links, other, cfg, history, margin, stock)
    problems = tuple(check_invariants(events, links, impact_links, impact_events, cfg.stock_mode))
    backtest = _backtest(impact_links, impact_events)
    result = RunResult(
        events,
        links,
        impact_links,
        impact_events,
        checks,
        backtest,
        problems,
        package.synthetic,
        out_dir,
        _stock_facts(span, stock),
    )
    if out_dir is not None:
        _write(result, package, cfg, out_dir, aggregates_only)
    if problems:
        raise InvariantError(problems)
    return result


# ---- per-event loop ----------------------------------------------------------------------------
# Step 8 · Supplier score:
def _reslip_history(con: duckdb.DuckDBPyConnection) -> tuple[History, ...]:
    """(po_supplier, new_date, d_received) of every delay event; `reslip` keeps what was received
    before each event's as_of."""
    rows = con.execute("SELECT po_supplier, new_date, d_received FROM delay_events").fetchall()
    return tuple((supplier, new_date, received) for supplier, new_date, received in rows)


def _group(rows: Iterable[Row]) -> dict[int, list[Row]]:
    out: dict[int, list[Row]] = defaultdict(list)
    for row in rows:
        out[int(row["event_id"])].append(row)
    return out


def _arrivals(rows: Iterable[Row]) -> list[Arrival]:
    # reference: `if pd.notna(r.arr)`
    return [(r["arr"], float(r["qty"])) for r in rows if r["arr"] is not None]


# Step 5 · Stock and other supply:
def _impact_all(
    events: pa.Table,
    links: pa.Table,
    other: pa.Table,
    cfg: EngineConfig,
    history: tuple[History, ...] | None,
    margin: MarginTerms = NO_TERMS,
    stock: dict[int, StockReading] | None = None,
) -> tuple[pa.Table, pa.Table]:
    links_by = _group(links.to_pylist())
    other_by = _group(other.to_pylist())
    link_rows: list[Row] = []
    event_rows: list[Row] = []
    for event in sorted(events.to_pylist(), key=lambda e: int(e["event_id"])):
        event_id = int(event["event_id"])
        slip: Reslip | None = None
        if history is not None:
            slip = reslip(history, event["po_supplier"], event["as_of"])
        reading = stock.get(event_id) if stock is not None else None
        kept = kept_supply(other_by.get(event_id, []), reading)
        out_links, out_event = impact_event(
            event,
            links_by.get(event_id, []),
            _arrivals(kept),
            cfg,
            slip,
            margin,
            reading,
            _arrivals(r for r in kept if r.get("same_supplier")),
        )
        link_rows.extend(out_links)
        event_rows.append(out_event)
    return (
        _to_table(link_rows, IMPACT_LINK_COLUMNS),
        _to_table(event_rows, IMPACT_EVENT_COLUMNS),
    )


# Step 5 · Stock and other supply:
def _stock_facts(
    span: tuple[date | None, date | None], stock: dict[int, StockReading] | None
) -> Named:
    """The report's stock lines: the table's span and the number of events per note."""
    if stock is None:
        return ()
    counts: dict[str, int] = defaultdict(int)
    basis: dict[str, int] = defaultdict(int)
    for reading in stock.values():
        counts[reading.note] += 1
        for flag in (reading.basis or "").split(","):
            if flag:
                basis[flag] += 1
    return (
        ("stock table: first snapshot", span[0]),
        ("stock table: last day", span[1]),
        ("events with stock known", sum(r.known for r in stock.values())),
        ("events with stock known and positive", sum((r.on_hand or 0) > 0 for r in stock.values())),
        (
            "events with stock reduced by overdue demand",
            sum(r.known and r.overdue > 0 and (r.on_hand or 0) > 0 for r in stock.values()),
        ),
        *((f"stock_note = {note}", n) for note, n in sorted(counts.items())),
        *((f"stock_basis has {flag}", n) for flag, n in sorted(basis.items())),
    )


def _to_table(rows: list[Row], columns: tuple[tuple[str, pa.DataType], ...]) -> pa.Table:
    """Rows -> Arrow table in the schema's column order; ints become floats where the schema says
    so (slack values are day counts, the reference writes them as doubles)."""
    schema = arrow_schema(columns)
    floats = {name for name, kind in columns if pa.types.is_floating(kind)}
    shaped = [
        {
            name: (
                float(row[name]) if name in floats and row.get(name) is not None else row.get(name)
            )
            for name in schema.names
        }
        for row in rows
    ]
    return pa.Table.from_pylist(shaped, schema=schema)


# ---- backtest (the reference's `bt` list, verbatim) ----------------------------------------------
_TRUTH_LATE = """
    WITH t AS (SELECT event_id, bool_or(t_customer_shipped > customer_due + INTERVAL 7 DAY) AS late
               FROM impact_links WHERE customer_due IS NOT NULL AND t_customer_shipped IS NOT NULL
               AND customer_link_source NOT IN ('already_shipped', 'none') GROUP BY 1)
    SELECT count(*) FILTER (WHERE e.customer_lines_hit > 0 AND t.late),
           count(*) FILTER (WHERE e.customer_lines_hit > 0 AND NOT t.late),
           count(*) FILTER (WHERE e.customer_lines_hit = 0 AND t.late),
           count(*) FILTER (WHERE e.customer_lines_hit = 0 AND NOT t.late)
    FROM impact_events e JOIN t USING (event_id)"""

BACKTEST_QUERIES: tuple[tuple[str, str, bool], ...] = (
    # (name, sql, first_row_only)
    (
        "events / with any demand hit / with customer lines late",
        "SELECT count(*), count(*) FILTER (WHERE demands_hit > 0), "
        "count(*) FILTER (WHERE customer_lines_hit > 0) FROM impact_events",
        True,
    ),
    (
        "proposals",
        "SELECT proposal, count(*) FROM impact_events GROUP BY 1 ORDER BY 2 DESC, 1",
        False,
    ),
    (
        "per hit event: prod orders hit p50/p90, customer lines late p50/p90, "
        "max delay days p50/p90",
        "SELECT quantile_cont(prod_orders_hit, 0.5), quantile_cont(prod_orders_hit, 0.9), "
        "quantile_cont(customer_lines_hit, 0.5), quantile_cont(customer_lines_hit, 0.9), "
        "quantile_cont(max_delay_days, 0.5), quantile_cont(max_delay_days, 0.9) "
        "FROM impact_events WHERE demands_hit > 0",
        True,
    ),
    (
        "backtest production orders (level 1, completed): flagged hit -> share > 7 d late; "
        "not hit -> share",
        "SELECT hit, count(*), round(avg((t_prod_completed > d_plan_end + INTERVAL 7 DAY)::INT), 3)"
        " FROM (SELECT DISTINCT event_id, pa, pn, hit, t_prod_completed, d_plan_end"
        " FROM impact_links WHERE demand_source = 'as_built' AND level = 1"
        " AND t_prod_completed IS NOT NULL) GROUP BY 1 ORDER BY 1",
        False,
    ),
    (
        "backtest customer lines (shipped): predicted late (slack < 0) -> share shipped > 7 d "
        "after due; others",
        "SELECT customer_slack < 0, count(*), "
        "round(avg((t_customer_shipped > customer_due + INTERVAL 7 DAY)::INT), 3) "
        "FROM (SELECT DISTINCT event_id, ca, cn, cr, customer_slack, t_customer_shipped, "
        "customer_due FROM impact_links WHERE customer_slack IS NOT NULL "
        "AND t_customer_shipped IS NOT NULL) GROUP BY 1 ORDER BY 1",
        False,
    ),
    (
        "backtest production orders hit, days late predicted vs actual (p50 predicted, p50 actual)",
        "SELECT median(delay_days), median(date_diff('day', d_plan_end, t_prod_completed)) FROM "
        "(SELECT DISTINCT event_id, pa, pn, delay_days, t_prod_completed, d_plan_end "
        "FROM impact_links WHERE hit AND demand_source = 'as_built' AND level = 1 "
        "AND t_prod_completed IS NOT NULL)",
        True,
    ),
    (
        "event level: predicted customer impact (customer_lines_hit > 0) vs truth (any linked "
        "customer line > 7 d late): TP, FP, FN, TN",
        _TRUTH_LATE,
        True,
    ),
    (
        "event level, specific parts only (<= 20 demands): TP, FP, FN, TN",
        _TRUTH_LATE + " WHERE e.demands <= 20",
        True,
    ),
)


def _backtest(impact_links: pa.Table, impact_events: pa.Table) -> Named:
    con = duckdb.connect()
    try:
        con.register("impact_links", impact_links)
        con.register("impact_events", impact_events)
        out: list[tuple[str, object]] = []
        for name, sql, first_row in BACKTEST_QUERIES:
            rows = [tuple(r) for r in con.execute(sql).fetchall()]
            out.append((name, rows[0] if first_row else rows))
    finally:
        con.close()
    return tuple(out)


# ---- outputs ---------------------------------------------------------------------------------
def _write(
    result: RunResult,
    package: ContractPackage,
    cfg: EngineConfig,
    out_dir: Path,
    aggregates_only: bool,
) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    for attr, file in OUTPUT_FILES.items():
        if aggregates_only and attr not in IMPACT_FILES:
            continue
        pq.write_table(getattr(result, attr), out_dir / file)
    (out_dir / REPORT_FILE).write_text(render_report(result, package, cfg), encoding="utf-8")


def _md_table(header: tuple[str, str], rows: Iterable[tuple[str, object]]) -> list[str]:
    lines = [f"| {header[0]} | {header[1]} |", "|---|---|"]
    lines += [f"| {name} | {_cell(value)} |" for name, value in rows]
    return lines


def _cell(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def _invariant_lines(problems: tuple[str, ...], stock_mode: str) -> list[str]:
    if not problems:
        stock = len(checks_for(stock_mode)) - len(CHECKS)
        return [f"all {len(CHECKS)} passed, and the {stock} stock checks"]
    return [f"- {problem}" for problem in problems]


def _stock_line(cfg: EngineConfig) -> str:
    if cfg.stock_mode != "on":
        return "off (never read: stock unknown = worst case, parity)"
    overdue = "served first" if cfg.stock_overdue else "ignored"
    return (
        f"on (reconstructed stock, our estimate; max age {cfg.stock_max_age_days} "
        f"{cfg.stock_max_age_basis} days; overdue demand limit {cfg.stock_overdue_max_days} days; "
        f"overdue open demand {overdue}; overlap {cfg.stock_overlap}; item {cfg.stock_item}; "
        f"backfilled rows {'read' if cfg.stock_backfill == 'on' else 'skipped'}; "
        f"warehouses {len(cfg.stock_warehouses) or 'all'})"
    )


def _stock_section(result: RunResult) -> list[str]:
    if not result.stock:
        return []
    return ["## Stock (our estimate)", "", *_md_table(("name", "value"), result.stock), ""]


def render_report(result: RunResult, package: ContractPackage, cfg: EngineConfig) -> str:
    """Markdown: run facts, row counts, the checks, the backtest list and the invariants.
    Aggregates only."""
    kind = "synthetic" if package.synthetic else "real"
    counts = [(name, getattr(result, name).num_rows) for name in OUTPUT_FILES]
    lines = [
        "# Reference impact run",
        "",
        f"- arrival mode: {cfg.arrival}",
        f"- margin T2: {cfg.margin_t2}"
        + (" (reference slack, parity)" if cfg.margin_t2 == "off" else ""),
        f"- ship days: {'working days' if cfg.workdays == 'on' else 'calendar days (parity)'}",
        f"- stock: {_stock_line(cfg)}",
        f"- past-due demand: {cfg.past_due_demand}"
        + (" (parity)" if cfg.past_due_demand == "include" else ""),
        f"- overdue supply: {cfg.overdue_supply}"
        + (" (parity)" if cfg.overdue_supply == "as_planned" else "")
        + (
            f"; open lines more than {cfg.overdue_supply_max_days} days past their date not counted"
            if cfg.overdue_supply_max_days is not None
            else ""
        ),
        f"- need date basis: {cfg.need_date_basis}"
        + (" (parity)" if cfg.need_date_basis == "completion_minus_1" else ""),
        f"- ship days: {cfg.ship_days} default, {len(cfg.ship_days_by_supplier)} suppliers with "
        "their own",
        f"- contract version: {package.manifest.get('contract_version')} ({kind})",
        f"- export date: {package.manifest.get('export_date')}",
        f"- run date: {date.today().isoformat()}",
        "",
        "## Row counts",
        "",
        *_md_table(("table", "rows"), counts),
        "",
        "## Checks (links step)",
        "",
        *_md_table(("check", "value"), result.checks),
        "",
        "## Backtest",
        "",
        *_md_table(("name", "value"), result.backtest),
        "",
        *_stock_section(result),
        "## Invariants",
        "",
        *_invariant_lines(result.invariant_problems, cfg.stock_mode),
        "",
    ]
    return "\n".join(lines)
