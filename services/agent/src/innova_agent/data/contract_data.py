"""`ContractData`: `ChainData` over a contract package (`$DATA_DIR/contract/`).

Opens the package read-only through `contract.reader.open_contract` (the whole package is
checked first). The reference engine's event, demand and other-supply tables are built once,
lazily, with `reference.links` and served per event: this adapter adds no engine logic, it only
slices what the ported engine computes. The per-line reads are SQL on the contract views with
the as_of rules of `base.py`.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import pyarrow as pa

from innova_agent.contract import schema as cs
from innova_agent.contract.reader import ContractPackage, open_contract
from innova_agent.data.base import HONEST_SET, AsOfError, PoLineKey, Row, norm, norm_key
from innova_agent.reference.impact import Arrival, History
from innova_agent.reference.links import build_events, build_links, other_supply
from innova_agent.reference.schema import EVENT_COLUMNS, EngineConfig, arrow_schema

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


def _key_sql(alias: str) -> str:
    return " AND ".join(f"upper(trim({alias}.{c})) = ?" for c in cs.PO_KEY)


@dataclass
class _Engine:
    """The reference engine's tables for the whole package, built on first use."""

    events: list[Row] = field(default_factory=list)
    by_id: dict[int, Row] = field(default_factory=dict)
    links: dict[int, list[Row]] = field(default_factory=lambda: defaultdict(list))
    other: dict[int, list[Arrival]] = field(default_factory=lambda: defaultdict(list))


class ContractData:
    """See the module doc. Use as a context manager or call `close()`."""

    def __init__(self, data_dir: Path, cfg: EngineConfig | None = None) -> None:
        self._cfg = cfg or EngineConfig()
        self._package, self._con = open_contract(Path(data_dir))
        self._engine: _Engine | None = None
        self._history: tuple[History, ...] | None = None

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

    @property
    def config(self) -> EngineConfig:
        return self._cfg

    @property
    def tables(self) -> tuple[str, ...]:
        return self._package.tables

    # ---- SQL helpers --------------------------------------------------------------------------
    def _rows(self, sql: str, params: list[Any] | None = None) -> list[Row]:
        table: pa.Table = self._con.sql(sql, params=params or []).to_arrow_table()
        rows: list[Row] = table.to_pylist()
        return rows

    # ---- delay events and the engine tables ---------------------------------------------------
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
        other = other_supply(self._con, events)
        built = _Engine(events=events.to_pylist())
        built.by_id = {int(e["event_id"]): e for e in built.events}
        for row in links.to_pylist():
            built.links[int(row["event_id"])].append(row)
        for row in other.to_pylist():
            if row["arr"] is not None:  # reference: `if pd.notna(r.arr)`
                built.other[int(row["event_id"])].append((row["arr"], float(row["qty"])))
        return built

    def _built(self) -> _Engine:
        if self._engine is None:
            self._engine = self._run_engine(build_events(self._con))
        return self._engine

    def engine_tables_for(
        self, events: list[Row]
    ) -> tuple[list[Row], dict[int, list[Row]], dict[int, list[Arrival]]]:
        self._built()  # the package's own events first: cached before the views are reused
        if not events:
            return [], {}, {}
        schema = arrow_schema(EVENT_COLUMNS)
        table = pa.Table.from_pylist(
            [{name: e.get(name) for name in schema.names} for e in events], schema=schema
        )
        built = self._run_engine(table)
        return built.events, dict(built.links), dict(built.other)

    def events(self) -> list[Row]:
        return [dict(e) for e in self._built().events]

    def event(self, event_id: int) -> Row | None:
        row = self._built().by_id.get(int(event_id))
        return dict(row) if row is not None else None

    def links(self, event_id: int) -> list[Row]:
        return [dict(r) for r in self._built().links.get(int(event_id), [])]

    def other_supply(self, event_id: int) -> list[Arrival]:
        return list(self._built().other.get(int(event_id), []))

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

    def po_line(self, key: PoLineKey, as_of: date) -> Row | None:
        rows = self._rows(
            f"SELECT * FROM po_lines p WHERE {_key_sql('p')} AND p.d_order <= ?",  # noqa: S608
            [*norm_key(key), as_of],
        )
        return self._as_of_line(rows[0], as_of) if rows else None

    def open_po_lines(self, item: str, as_of: date) -> list[Row]:
        rows = self._rows(
            """SELECT * FROM po_lines p
               WHERE upper(trim(p.item)) = ? AND p.d_order <= ?
                 AND (p.d_received IS NULL OR p.d_received > ?)
               ORDER BY p.d_original, p.a, p.s, p.n, p.r""",
            [norm(item), as_of, as_of],
        )
        return [self._as_of_line(r, as_of) for r in rows]

    def find_po_lines(self, order_n: str, item: str | None, as_of: date) -> list[Row]:
        sql = "SELECT * FROM po_lines p WHERE upper(trim(p.n)) = ? AND p.d_order <= ?"
        params: list[Any] = [norm(order_n), as_of]
        if item is not None:
            sql += " AND upper(trim(p.item)) = ?"
            params.append(norm(item))
        rows = self._rows(sql + " ORDER BY p.a, p.s, p.n, p.r", params)
        return [self._as_of_line(r, as_of) for r in rows]

    def received_lines(self, supplier: str, as_of: date) -> list[tuple[date, date]]:
        rows = self._con.execute(
            """SELECT d_original, d_received FROM po_lines
               WHERE upper(trim(supplier)) = ? AND d_received IS NOT NULL AND d_received < ?
               ORDER BY d_received, d_original""",
            [norm(supplier), as_of],
        ).fetchall()
        return [(original, received) for original, received in rows]

    # ---- stock and risk -----------------------------------------------------------------------
    def stock(self, item: str, as_of: date) -> float | None:
        if cs.STOCK_PROJECTION.name not in self._package.tables:
            return None
        rows = self._con.execute(
            """WITH snap AS (SELECT max(snapshot_on) AS s FROM stock_projection
                            WHERE snapshot_on <= ? AND upper(trim(item)) = ?),
                    day AS (SELECT max(day) AS d FROM stock_projection, snap
                            WHERE snapshot_on = snap.s AND upper(trim(item)) = ? AND day <= ?)
               SELECT sum(on_hand) FROM stock_projection, snap, day
               WHERE snapshot_on = snap.s AND day = day.d AND upper(trim(item)) = ?""",
            [as_of, norm(item), norm(item), as_of, norm(item)],
        ).fetchall()
        value = rows[0][0] if rows else None
        return float(value) if value is not None else None

    def risk_scores(self, as_of: date, scored_by: str = HONEST_SET) -> list[Row]:
        if "risk_scores" not in self._package.tables:
            return []
        return self._rows(
            """SELECT * FROM risk_scores
               WHERE scored_by = ?
                 AND as_of = (SELECT max(as_of) FROM risk_scores
                              WHERE scored_by = ? AND as_of <= ?)
               ORDER BY p_late DESC, a, s, n, r""",
            [scored_by, scored_by, as_of],
        )


def open_data(data_dir: Path, cfg: EngineConfig | None = None) -> ContractData:
    """The package at `data_dir` as `ChainData` (checked first; raises `ContractError`)."""
    return ContractData(data_dir, cfg)
