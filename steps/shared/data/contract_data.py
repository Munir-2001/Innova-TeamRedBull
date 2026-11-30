# Shared (steps 2-9): ChainData over a contract package: builds the engine tables once and serves
#   them per event, as of a day.
# Input -> output: package folder -> as_of-safe reads.
# Called by: innova_agent/pipeline/run.py, the tools, the API.
"""`ContractData`: `ChainData` over a contract package (`$DATA_DIR/contract/`).

Opens the package read-only through `contract.reader.open_contract` (the whole package is
checked first). The reference engine's event, demand and other-supply tables are built once,
lazily, with `reference.links` and served per event: this adapter adds no engine logic, it only
slices what the ported engine computes. The per-line reads are SQL on the contract views with
the as_of rules of `base.py`.

Speed (docs/reference/perf.md): by default (`fast=True`) the package is loaded into DuckDB memory,
the per-line reads go to normalised, sorted copies of `po_lines` and `stock_projection`
(`data.lookup`), and answers that cannot change for a package are memoised (a supplier's received
lines, stock per item and day, the week's risk list, the engine tables of a set of pseudo-events).
`fast=False` is the former path (parquet views, `upper(trim())` on every row, no memo): the
output-equality tests compare the two.

`reload_delay_events()` reads a rewritten `delay_events` again (`simulate --source store` rebuilds
it every simulated day) without opening the whole package again. The engine tables of the new
events are then built only for events whose row is new: an event's links, other supply and stock
reading depend on its own row and the other tables, never on another event (every engine step
joins and groups by `event_id`), so the rows of an unchanged event are kept from the build before.
"""

from bisect import bisect_left
from collections import OrderedDict, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pyarrow as pa

from innova_agent.config import get_settings
from steps.pipeline.build_links import build_links
from steps.s03_po_line.events import build_events
from steps.s04_new_date.arrival import Arrival, History, parse_ship_days
from steps.s05_stock_and_other_supply.stock import (
    StockReading,
    kept_supply,
    parse_warehouses,
    stock_readings,
)
from steps.s05_stock_and_other_supply.supply import other_supply
from steps.s07_customer_orders.margin import MarginTerms, load_margin_terms
from steps.shared.contract import schema as cs
from steps.shared.contract.reader import ContractPackage, load_table, open_contract
from steps.shared.data.base import HONEST_SET, AsOfError, PoLineKey, Row, norm, norm_key
from steps.shared.data.lookup import BASELINE, INDEXED, Lookup, build_indexes
from steps.shared.engine.schema import EVENT_COLUMNS, EngineConfig, arrow_schema

RECEIPT_COLUMNS = (
    "d_first_receipt",
    "d_received",
    "n_receipts",
    "qty_received",
    "lt_actual_days",
    "days_late_vs_original",
    "days_late_vs_due",
    "received",
    "late_vs_original",
    "late_vs_due",
    "partial_delivery",
    "short_quantity",
    "closed_flag",  # the export closes a line on its receipt: unknown until then
)
"""`po_lines` columns that describe the receipt: blanked while `d_received > as_of`."""

FINAL_DATE_COLUMNS = ("d_due", "date_changed", "date_pushed_out", "days_moved")
"""End-state fields (CLAUDE.md "Stable dates only"): never served, whatever the as_of."""


MEMO_SIZE = 64
"""Entries kept per memo of pseudo-event engine tables and risk lists (LRU)."""

EngineTables = tuple[list[Row], dict[int, list[Row]], dict[int, list[Arrival]]]
EventTables = tuple[list[Row], list[Arrival], StockReading | None, list[Arrival]]
"""One event's links, other supply, stock reading and the other supply from the delayed line's
supplier (the memo per package event)."""


@dataclass
class _Engine:
    """The reference engine's tables for the whole package, built on first use."""

    events: list[Row] = field(default_factory=list)
    by_id: dict[int, Row] = field(default_factory=dict)
    links: dict[int, list[Row]] = field(default_factory=lambda: defaultdict(list))
    other: dict[int, list[Arrival]] = field(default_factory=lambda: defaultdict(list))
    stock: dict[int, StockReading] = field(default_factory=dict)  # empty with STOCK_MODE=off
    # the part of `other` from the delayed line's supplier (`EngineConfig.sibling_supply`)
    siblings: dict[int, list[Arrival]] = field(default_factory=lambda: defaultdict(list))


class ContractData:
    """See the module doc. Use as a context manager or call `close()`."""

    def __init__(
        self, data_dir: Path, cfg: EngineConfig | None = None, *, fast: bool = True
    ) -> None:
        # the app's engine settings: the T2 margin from MARGIN_T2 (default median, #7), the
        # ship days from SHIP_DAYS (default 0, 30 Nov 2026), SHIP_DAYS_BY_SUPPLIER and WORKDAYS
        # (default off), the stock from STOCK_MODE (default on, with
        # STOCK_OVERLAP, STOCK_ITEM, STOCK_BACKFILL), and the
        # planner-case rules (25 Nov 2026): PAST_DUE_DEMAND (default separate), OVERDUE_SUPPLY
        # (default at_as_of), NEED_DATE_BASIS (default completion_minus_1); the need dates
        # (29 Nov 2026): NEED_DATE_MOVES (default off), NEED_DATE_LINES (default latest)
        settings = get_settings()
        self._cfg = cfg or EngineConfig(
            margin_t2=settings.margin_t2,
            workdays=settings.workdays,
            stock_mode=settings.stock_mode,
            stock_max_age_days=settings.stock_max_age_days,
            stock_max_age_basis=settings.stock_max_age_basis,
            stock_overdue_max_days=settings.stock_overdue_max_days or None,
            overdue_supply_max_days=settings.overdue_supply_max_days or None,
            stock_overlap=settings.stock_overlap,
            stock_item=settings.stock_item,
            stock_backfill=settings.stock_backfill,
            stock_warehouses=parse_warehouses(settings.stock_warehouses),
            past_due_demand=settings.past_due_demand,
            overdue_supply=settings.overdue_supply,
            need_date_basis=settings.need_date_basis,
            need_date_moves=settings.need_date_moves,
            need_date_lines=settings.need_date_lines,
            sibling_supply=settings.sibling_supply,
            ship_days=settings.ship_days,
            ship_days_by_supplier=parse_ship_days(settings.ship_days_by_supplier),
        )
        self._fast = fast
        self._package, self._con = open_contract(Path(data_dir), materialize=fast)
        self._engine: _Engine | None = None
        # the engine tables per package event row, kept over `reload_delay_events`
        self._by_event: dict[tuple[Any, ...], EventTables] = {}
        self._history: tuple[History, ...] | None = None
        self._lookup: Lookup | None = None if fast else BASELINE
        self._received: dict[str | None, tuple[list[date], list[tuple[date, date]]]] = {}
        self._stock: dict[tuple[str | None, date], float | None] = {}
        self._readings: dict[tuple[Any, ...], StockReading] = {}
        self._risk: OrderedDict[tuple[date, str], list[Row]] = OrderedDict()
        self._pseudo: OrderedDict[tuple[tuple[Any, ...], ...], EngineTables] = OrderedDict()
        self._supplier_languages: dict[str, str] | None = None
        self._margin: MarginTerms | None = None

    def __enter__(self) -> "ContractData":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self._con.close()

    # ---- package facts ------------------------------------------------------------------------
    @property
    def package(self) -> ContractPackage:
        return self._package

    @property
    def synthetic(self) -> bool:
        return self._package.synthetic

    @property
    def export_date(self) -> date:
        return date.fromisoformat(str(self._package.manifest["export_date"]))

    def _manifest_day(self, field: str) -> date | None:
        value = self._package.manifest.get(field)
        return date.fromisoformat(str(value)) if value else None

    @property
    def data_through(self) -> date | None:
        """The latest business date of the export (nightly packages since 17 Nov 2026)."""
        return self._manifest_day("data_through")

    @property
    def last_complete_day(self) -> date:
        """The last day the package holds in full: the day before the run while the export is
        fresh, the data's end when it is not (`export_date` then equals it). A package without
        `run_date` (older nightlies, fixtures, silver's exports): `export_date`."""
        run = self._manifest_day("run_date")
        if run is None:
            return self.export_date
        return min(self.export_date, run - timedelta(days=1))

    @property
    def config(self) -> EngineConfig:
        return self._cfg

    @property
    def tables(self) -> tuple[str, ...]:
        return self._package.tables

    # ---- SQL helpers --------------------------------------------------------------------------
    def _src(self) -> Lookup:
        """The lookup source of the per-line reads; the indexed copies are built on first use."""
        if self._lookup is None:
            build_indexes(self._con, self._package.tables)
            self._lookup = INDEXED
        return self._lookup

    def _rows(self, sql: str, params: list[Any] | None = None) -> list[Row]:
        table: pa.Table = self._con.sql(sql, params=params or []).to_arrow_table()
        rows: list[Row] = table.to_pylist()
        return rows

    # ---- delay events and the engine tables ---------------------------------------------------
    # Step 2 · Delay event:
    def delay_events(self, email_id: str, as_of: date | None = None) -> list[Row]:
        rows = self._rows(
            "SELECT * FROM delay_events WHERE upper(trim(email_id)) = ? ORDER BY line_no, a, n, r",
            [norm(email_id)],
        )
        if as_of is not None and any(r["sent_date"] > as_of for r in rows):
            raise AsOfError(f"email {email_id} was sent after {as_of.isoformat()}")
        return rows

    def _run_engine(self, events: pa.Table) -> _Engine:
        """The links step and the other supply of the ported engine for `events`. Both register
        `events` and rebuild their temp tables on the package connection: the results are kept
        as rows, so a later call never changes an earlier answer."""
        links = build_links(self._con, events, self._cfg)
        other = other_supply(
            self._con,
            events,
            flag_partly_received=self._cfg.stock_mode == "on",
            max_overdue_days=self._cfg.overdue_supply_max_days,
            flag_same_supplier=True,
        )
        built = _Engine(events=events.to_pylist())
        built.by_id = {int(e["event_id"]): e for e in built.events}
        for row in links.to_pylist():
            built.links[int(row["event_id"])].append(row)
        built.stock = self._stock_readings(events)
        for row in other.to_pylist():
            event_id = int(row["event_id"])
            # STOCK_OVERLAP=net with the stock known: a partly received line leaves the supply
            if row["arr"] is not None and kept_supply([row], built.stock.get(event_id)):
                built.other[event_id].append((row["arr"], float(row["qty"])))
                if row.get("same_supplier"):
                    built.siblings[event_id].append((row["arr"], float(row["qty"])))
        return built

    def _stock_readings(self, events: pa.Table) -> dict[int, StockReading]:
        """The stock table is opened only in stock mode: `off` never reads it."""
        if self._cfg.stock_mode != "on" or events.num_rows == 0:
            return {}
        out = stock_readings(self._con, events, self._cfg, self._package.tables)
        if self._fast:
            # a reading depends on (item, day, PO line) alone: the tool's later read of the
            # same event (`stock_reading`) is answered from here, not by one query per event
            for e in events.select(["event_id", "item", "as_of", "a", "s", "n", "r"]).to_pylist():
                self._readings[_reading_key(e["item"], e["as_of"], e)] = out[int(e["event_id"])]
        return out

    def _built(self) -> _Engine:
        if self._engine is None:
            events = build_events(self._con)
            run = self._run_engine_by_event if self._fast else self._run_engine
            self._engine = run(events)
        return self._engine

    def _run_engine_by_event(self, events: pa.Table) -> _Engine:
        """`_run_engine(events)`, run only on the events whose row has no tables yet (all of them
        on the first build); the others come from the build before (see the module doc)."""
        rows = events.to_pylist()
        keys = [tuple(row.values()) for row in rows]
        new = [i for i, key in enumerate(keys) if key not in self._by_event]
        if new:
            fresh = self._run_engine(events.take(new))
            for i in new:
                event_id = int(rows[i]["event_id"])
                self._by_event[keys[i]] = (
                    fresh.links.get(event_id, []),
                    fresh.other.get(event_id, []),
                    fresh.stock.get(event_id),
                    fresh.siblings.get(event_id, []),
                )
        self._by_event = {key: self._by_event[key] for key in keys}  # drop rows that are gone
        built = _Engine(events=rows)
        built.by_id = {int(e["event_id"]): e for e in rows}
        for row, key in zip(rows, keys, strict=True):
            event_id = int(row["event_id"])
            links, other, stock, siblings = self._by_event[key]
            if links:
                built.links[event_id] = links
            if other:
                built.other[event_id] = other
            if stock is not None:
                built.stock[event_id] = stock
            if siblings:
                built.siblings[event_id] = siblings
        return built

    def reload_delay_events(self) -> None:
        """`delay_events` of the package was rewritten: read it again, and drop what was built on
        it (the engine tables, kept per event row, and the re-slip history). The caller checked
        the package (`package_events.write_delay_events` does)."""
        name = cs.DELAY_EVENTS.name
        if self._fast:
            self._con.execute(f"DROP TABLE {name}")
        load_table(self._con, self._package, name, materialize=self._fast)
        self._engine = None
        self._history = None

    # Step 6 · Production orders:
    def engine_tables_for(self, events: list[Row]) -> EngineTables:
        self._built()  # the package's own events first: cached before the views are reused
        if not events:
            return [], {}, {}
        schema = arrow_schema(EVENT_COLUMNS)
        shaped = [{name: e.get(name) for name in schema.names} for e in events]
        key = tuple(tuple(row.values()) for row in shaped)
        if self._fast and key in self._pseudo:
            self._pseudo.move_to_end(key)
            return _copy_tables(self._pseudo[key])
        built = self._run_engine(pa.Table.from_pylist(shaped, schema=schema))
        tables: EngineTables = (built.events, dict(built.links), dict(built.other))
        if self._fast:
            _remember(self._pseudo, key, tables)
            return _copy_tables(tables)
        return tables

    # Step 3 · PO line:
    def events(self) -> list[Row]:
        return [dict(e) for e in self._built().events]

    # Step 3 · PO line:
    def event(self, event_id: int) -> Row | None:
        row = self._built().by_id.get(int(event_id))
        return dict(row) if row is not None else None

    # Step 6 · Production orders:
    def links(self, event_id: int) -> list[Row]:
        return [dict(r) for r in self._built().links.get(int(event_id), [])]

    # Step 5 · Stock and other supply:
    def other_supply(self, event_id: int) -> list[Arrival]:
        return list(self._built().other.get(int(event_id), []))

    # Step 5 · Stock and other supply:
    def sibling_supply(self, event_id: int) -> list[Arrival]:
        return list(self._built().siblings.get(int(event_id), []))

    # Step 5 · Stock and other supply:
    def stock_supply(self, event_id: int) -> StockReading | None:
        return self._built().stock.get(int(event_id))

    # Step 5 · Stock and other supply:
    def stock_reading(self, item: str, as_of: date, key: PoLineKey | None) -> StockReading | None:
        if self._cfg.stock_mode != "on":
            return None
        a, s, n, r = key if key is not None else (None, None, None, None)
        row = {"event_id": 0, "as_of": as_of, "item": item, "a": a, "s": s, "n": n, "r": r}
        memo = _reading_key(item, as_of, row)
        if self._fast and memo in self._readings:
            return self._readings[memo]
        return self.stock_readings_for([row])[0]

    # Step 5 · Stock and other supply:
    def stock_readings_for(self, events: list[Row]) -> dict[int, StockReading]:
        if self._cfg.stock_mode != "on" or not events:
            return {}
        self._built()  # the package's own events first: cached before the views are reused
        schema = arrow_schema(EVENT_COLUMNS)
        shaped = [{name: e.get(name) for name in schema.names} for e in events]
        return self._stock_readings(pa.Table.from_pylist(shaped, schema=schema))

    # Step 8 · Supplier score:
    def reslip_history(self) -> tuple[History, ...]:
        if self._history is None:
            rows = self._con.execute(
                "SELECT po_supplier, new_date, d_received FROM delay_events"
            ).fetchall()
            self._history = tuple((s, n, r) for s, n, r in rows)
        return self._history

    # ---- PO lines -----------------------------------------------------------------------------
    @staticmethod
    def _as_of_line(row: Row, as_of: date) -> Row:
        out = {k: v for k, v in row.items() if k not in FINAL_DATE_COLUMNS}
        received = out.get("d_received")
        if received is not None and received > as_of:
            for column in RECEIPT_COLUMNS:
                out[column] = None
            out["received"] = False
        return out

    # Step 3 · PO line:
    def po_line(self, key: PoLineKey, as_of: date) -> Row | None:
        src = self._src()
        rows = self._rows(
            f"SELECT {src.po_cols} FROM {src.po} p WHERE {src.key_sql()} AND p.d_order <= ? "  # noqa: S608
            f"{src.po_tie}",
            [*norm_key(key), as_of],
        )
        return self._as_of_line(rows[0], as_of) if rows else None

    # Step 5 · Stock and other supply:
    def open_po_lines(self, item: str, as_of: date) -> list[Row]:
        src = self._src()
        rows = self._rows(
            f"""SELECT {src.po_cols} FROM {src.po} p
               WHERE {src.item} = ? AND p.d_order <= ?
                 AND (p.d_received IS NULL OR p.d_received > ?)
               ORDER BY p.d_original, p.a, p.s, p.n, p.r""",  # noqa: S608
            [norm(item), as_of, as_of],
        )
        return [self._as_of_line(r, as_of) for r in rows]

    # Step 3 · PO line:
    def find_po_lines(self, order_n: str, item: str | None, as_of: date) -> list[Row]:
        src = self._src()
        sql = f"SELECT {src.po_cols} FROM {src.po} p WHERE {src.n} = ? AND p.d_order <= ?"  # noqa: S608
        params: list[Any] = [norm(order_n), as_of]
        if item is not None:
            sql += f" AND {src.item} = ?"
            params.append(norm(item))
        rows = self._rows(sql + " ORDER BY p.a, p.s, p.n, p.r", params)
        return [self._as_of_line(r, as_of) for r in rows]

    def _received_sql(self, supplier: str | None, as_of: date | None) -> list[tuple[date, date]]:
        src = self._src()
        before = "" if as_of is None else "AND p.d_received < ?"
        rows = self._con.execute(
            f"""SELECT p.d_original, p.d_received FROM {src.po} p
               WHERE {src.supplier} = ? AND p.d_received IS NOT NULL {before}
               ORDER BY p.d_received, p.d_original""",  # noqa: S608
            [supplier] if as_of is None else [supplier, as_of],
        ).fetchall()
        return [(original, received) for original, received in rows]

    # Step 8 · Supplier score:
    def received_lines(self, supplier: str, as_of: date) -> list[tuple[date, date]]:
        if not self._fast:
            return self._received_sql(norm(supplier), as_of)
        key = norm(supplier)
        if key not in self._received:  # every received line of the supplier, by receipt date
            rows = self._received_sql(key, None)
            self._received[key] = ([received for _o, received in rows], rows)
        dates, rows = self._received[key]
        return rows[: bisect_left(dates, as_of)]  # received strictly before as_of

    # ---- stock and risk -----------------------------------------------------------------------
    # Step 5 · Stock and other supply:
    def stock(self, item: str, as_of: date) -> float | None:
        if cs.STOCK_PROJECTION.name not in self._package.tables:
            return None
        key = (norm(item), as_of)
        if self._fast and key in self._stock:
            return self._stock[key]
        src, code = self._src(), norm(item)
        rows = self._con.execute(
            f"""WITH snap AS (SELECT max(snapshot_on) AS s FROM {src.stock}
                            WHERE snapshot_on <= ? AND {src.stock_item} = ?),
                    day AS (SELECT max(day) AS d FROM {src.stock}, snap
                            WHERE snapshot_on = snap.s AND {src.stock_item} = ? AND day <= ?)
               SELECT sum(on_hand) FROM {src.stock}, snap, day
               WHERE snapshot_on = snap.s AND day = day.d AND {src.stock_item} = ?""",  # noqa: S608
            [as_of, code, code, as_of, code],
        ).fetchall()
        value = rows[0][0] if rows else None
        out = float(value) if value is not None else None
        if self._fast:
            self._stock[key] = out
        return out

    # Step 8 · Supplier score:
    def risk_scores(self, as_of: date, scored_by: str = HONEST_SET) -> list[Row]:
        if "risk_scores" not in self._package.tables:
            return []
        key = (as_of, scored_by)
        if self._fast and key in self._risk:
            self._risk.move_to_end(key)
            return [dict(r) for r in self._risk[key]]
        rows = self._rows(
            """SELECT * FROM risk_scores
               WHERE scored_by = ?
                 AND as_of = (SELECT max(as_of) FROM risk_scores
                              WHERE scored_by = ? AND as_of <= ?)
               ORDER BY p_late DESC, a, s, n, r""",
            [scored_by, scored_by, as_of],
        )
        if self._fast:
            _remember(self._risk, key, rows)
            return [dict(r) for r in rows]
        return rows

    # ---- reference data (as-of agnostic) -------------------------------------------------------
    def _languages(self) -> dict[str, str]:
        if self._supplier_languages is None:
            rows = (
                self._rows("SELECT upper(trim(supplier)) AS s, language FROM supplier_profile")
                if "supplier_profile" in self._package.tables
                else []
            )
            self._supplier_languages = {str(r["s"]): str(r["language"]) for r in rows}
        return self._supplier_languages

    # Step 7 · Customer orders:
    def margin_terms(self) -> MarginTerms:
        if self._margin is None:
            self._margin = load_margin_terms(self._con, self._package.tables)
        return self._margin

    # Step 10 · Planner decides:
    def email_body(self, email_id: str) -> str | None:
        if "email_bodies" not in self._package.tables:
            return None
        rows = self._con.execute(
            "SELECT body FROM email_bodies WHERE upper(trim(email_id)) = ?", [norm(email_id)]
        ).fetchall()
        return str(rows[0][0]) if rows else None

    # Step 1 · Email in (the mail listener's copy of a package email):
    def email_ids_of_message(self, message_key: str) -> tuple[str, ...]:
        if cs.EMAIL_IDS.name not in self._package.tables:
            return ()
        rows = self._con.execute(
            "SELECT DISTINCT trim(email_id) FROM email_ids WHERE trim(message_key) = ? ORDER BY 1",
            [message_key.strip()],
        ).fetchall()
        return tuple(str(r[0]) for r in rows)

    # Step 6 · Production orders (the MRP's own proposal, beside our estimate):
    def mrp_moves(self, codes: Iterable[str | None], as_of: date) -> dict[str, Row]:
        """The latest Cyberplan move message (`mrp_moves`, ORDER_MOD_HIS) per production-order
        code, among those exported on or before `as_of` (`EXPDATE <= as_of`, contract B2): the
        MRP's proposed start, due date and quantity, by normalised code. A code without one is
        left out. The engine never reads it: the event detail shows it next to our estimate."""
        wanted = sorted({c for c in (norm(x) for x in codes) if c})
        if not wanted:
            return {}
        rows = self._rows(
            """WITH m AS (
                   SELECT upper(trim(CODE)) AS code, ID,
                          try_cast(STDATE AS TIMESTAMP)::DATE AS proposed_start,
                          try_cast(DUEDATE AS TIMESTAMP)::DATE AS proposed_due,
                          try_cast(QTY AS DOUBLE) AS qty,
                          try_cast(EXPDATE AS TIMESTAMP)::DATE AS exported_on
                   FROM mrp_moves
                   WHERE upper(trim(CODE)) IN (SELECT unnest(?::VARCHAR[])))
               SELECT code, proposed_start, proposed_due, qty, exported_on FROM m
               WHERE exported_on <= ? AND proposed_due IS NOT NULL
               QUALIFY row_number() OVER (
                   PARTITION BY code
                   ORDER BY exported_on DESC, try_cast(ID AS BIGINT) DESC NULLS LAST,
                            ID DESC) = 1""",
            [wanted, as_of],
        )
        return {str(r["code"]): r for r in rows}

    # Step 8 · Supplier score (Supplier analysis screen):
    def supplier_stats(self, as_of: date, window_days: int = 90, p_min: float = 0.6) -> list[Row]:
        """Per supplier account, what is known at `as_of`: PO lines ordered by then, open lines,
        lines received by then and how many within 7 days of `d_original` (the late rule of
        the risk model), mean days late of those received, the same on-time share over the last
        `window_days` and the window before it (trend), delay-email events sent by then (all and
        in the window), and open lines the week's risk scores (honest set) put at
        `p_late >= p_min`. A receipt after `as_of` is not known: the line is open. Never reads
        `d_due` or other final-value dates."""
        start, prev = as_of - timedelta(days=window_days), as_of - timedelta(days=2 * window_days)
        risk = self.risk_scores(as_of)
        risk_keys = sorted(
            {norm_key((r["a"], r["s"], r["n"], r["r"])) for r in risk if r["p_late"] >= p_min}
        )
        rows = self._rows(
            """WITH p AS (
                   SELECT upper(trim(supplier)) AS supplier, d_original,
                          CASE WHEN d_received <= ? THEN d_received END AS d_received,
                          upper(trim(a)) AS a, coalesce(upper(trim(s)), '') AS s,
                          upper(trim(n)) AS n, upper(trim(r)) AS r
                   FROM po_lines WHERE d_order <= ? AND supplier IS NOT NULL),
               risk AS (SELECT unnest(?::VARCHAR[][]) AS k),
               e AS (
                   SELECT upper(trim(po_supplier)) AS supplier, count(DISTINCT email_id) AS emails,
                          count(DISTINCT email_id) FILTER (sent_date > ?) AS emails_window
                   FROM delay_events WHERE sent_date <= ? AND po_supplier IS NOT NULL GROUP BY 1)
               SELECT p.supplier,
                      count(*) AS lines,
                      count(*) FILTER (d_received IS NULL) AS open_lines,
                      count(d_received) AS received,
                      count(*) FILTER (d_received <= d_original + 7) AS on_time,
                      avg(greatest(d_received - d_original, 0)) FILTER (d_received IS NOT NULL)
                          AS mean_days_late,
                      count(*) FILTER (d_received > ?) AS received_window,
                      count(*) FILTER (d_received > ? AND d_received <= d_original + 7)
                          AS on_time_window,
                      count(*) FILTER (d_received > ? AND d_received <= ?) AS received_prev,
                      count(*) FILTER (d_received > ? AND d_received <= ?
                                       AND d_received <= d_original + 7) AS on_time_prev,
                      count(*) FILTER (d_received IS NULL
                                       AND [p.a, p.s, p.n, p.r] IN (SELECT k FROM risk)) AS at_risk,
                      coalesce(any_value(e.emails), 0) AS delay_emails,
                      coalesce(any_value(e.emails_window), 0) AS delay_emails_window
               FROM p LEFT JOIN e USING (supplier)
               GROUP BY p.supplier ORDER BY open_lines DESC, lines DESC, p.supplier""",
            [as_of, as_of, [list(k) for k in risk_keys], start, as_of,
             start, start, prev, start, prev, start],
        )  # fmt: skip
        return rows

    def supplier_items(
        self, as_of: date, suppliers: Iterable[str], top: int = 3
    ) -> dict[str, list[Row]]:
        """The `top` items of each supplier by PO lines ordered by `as_of`, with how many of
        their lines were received by then and how many within 7 days of `d_original`."""
        wanted = sorted({c for c in (norm(x) for x in suppliers) if c})
        if not wanted:
            return {}
        rows = self._rows(
            """SELECT upper(trim(supplier)) AS supplier, upper(trim(item)) AS item,
                      count(*) AS lines,
                      count(*) FILTER (d_received <= ?) AS received,
                      count(*) FILTER (d_received <= ? AND d_received <= d_original + 7) AS on_time
               FROM po_lines
               WHERE d_order <= ? AND item IS NOT NULL
                 AND upper(trim(supplier)) IN (SELECT unnest(?::VARCHAR[]))
               GROUP BY 1, 2
               QUALIFY row_number() OVER (
                   PARTITION BY upper(trim(supplier)) ORDER BY count(*) DESC, upper(trim(item))
               ) <= ?
               ORDER BY 1, lines DESC, 2""",
            [as_of, as_of, as_of, wanted, top],
        )
        out: dict[str, list[Row]] = defaultdict(list)
        for row in rows:
            out[str(row["supplier"])].append(row)
        return dict(out)

    # Step 9 · Proposal:
    def supplier_language(self, supplier: str) -> str | None:
        return self._languages().get(norm(supplier) or "")

    def items_of_buyer_codes(self, codes: frozenset[str]) -> frozenset[str]:
        wanted = sorted({c for c in (norm(x) for x in codes) if c})
        if not wanted:
            return frozenset()
        rows = self._rows(
            "SELECT DISTINCT upper(trim(ar_codart)) AS item FROM item_master "
            "WHERE upper(trim(ar_codappr)) IN (SELECT unnest(?::VARCHAR[]))",
            [wanted],
        )
        return frozenset(str(r["item"]) for r in rows)

    def buyer_codes(self) -> tuple[str, ...]:
        rows = self._rows(
            "SELECT DISTINCT upper(trim(ar_codappr)) AS c FROM item_master "
            "WHERE ar_codappr IS NOT NULL AND trim(ar_codappr) <> '' ORDER BY 1"
        )
        return tuple(str(r["c"]) for r in rows)

    def supplier_accounts(self) -> tuple[str, ...]:
        rows = self._rows(
            "SELECT DISTINCT upper(trim(supplier)) AS s FROM po_lines WHERE supplier IS NOT NULL "
            "ORDER BY 1"
        )
        return tuple(str(r["s"]) for r in rows)


def _reading_key(item: str | None, as_of: date, line: Row) -> tuple[Any, ...]:
    # a missing series is '' on a PO line ref and may be null on an event row: one key for both
    return (norm(item), as_of, *(norm(line[c]) or "" for c in ("a", "s", "n", "r")))


def _remember[K, V](memo: "OrderedDict[K, V]", key: K, value: V) -> None:
    memo[key] = value
    while len(memo) > MEMO_SIZE:
        memo.popitem(last=False)


def _copy_tables(tables: EngineTables) -> EngineTables:
    events, links, other = tables
    return (
        [dict(e) for e in events],
        {k: [dict(r) for r in v] for k, v in links.items()},
        {k: list(v) for k, v in other.items()},
    )


def open_data(data_dir: Path, cfg: EngineConfig | None = None) -> ContractData:
    """The package at `data_dir` as `ChainData` (checked first; raises `ContractError`)."""
    return ContractData(data_dir, cfg)
