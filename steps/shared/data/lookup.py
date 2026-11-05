# Shared (steps 3, 5, 8): fast per-line lookups (sorted, normalised copies of PO lines and stock).
# Input -> output: package tables -> Lookup.
# Called by: shared/data/contract_data.py.
"""Where `ContractData`'s per-line reads look (docs/reference/perf.md).

`BASELINE` reads the contract relations directly and normalises every row of the scanned table
on each call (`upper(trim(col)) = ?`). `INDEXED` reads copies built once per package
(`build_indexes`) that carry the normalised codes as columns and are sorted on the lookup
column, so a call compares plain values and DuckDB's zone maps skip most of the table. The SQL of
each read is the same text for both (only the relation and the column expressions change), so
both return the same rows in the same order; `ContractData(fast=False)` keeps `BASELINE` and the
output-equality tests compare the two.
"""

from dataclasses import dataclass

import duckdb

from steps.shared.contract import schema as cs

PO_IX, STOCK_IX = "po_lines_ix", "stock_projection_ix"
_PO_NORM = ("a", "s", "n", "r", "item", "supplier")


@dataclass(frozen=True)
class Lookup:
    po: str  # relation read by the PO-line queries (aliased p)
    po_cols: str  # select list giving exactly the po_lines columns
    po_tie: str  # ORDER BY of the single-line read (file order)
    a: str
    s: str
    n: str
    r: str
    item: str
    supplier: str
    stock: str
    stock_item: str

    def key_sql(self) -> str:
        return " AND ".join(f"{col} = ?" for col in (self.a, self.s, self.n, self.r))


BASELINE = Lookup(
    po="po_lines",
    po_cols="*",
    po_tie="",
    **{c: f"upper(trim(p.{c}))" for c in _PO_NORM},
    stock="stock_projection",
    stock_item="upper(trim(item))",
)

INDEXED = Lookup(
    po=PO_IX,
    po_cols="* EXCLUDE (" + ", ".join(f"_{c}" for c in (*_PO_NORM, "row")) + ")",
    po_tie="ORDER BY p._row",
    **{c: f"p._{c}" for c in _PO_NORM},
    stock=STOCK_IX,
    stock_item="_item",
)


def build_indexes(con: duckdb.DuckDBPyConnection, tables: tuple[str, ...]) -> None:
    """The `INDEXED` copies, as temp tables on the package connection (read-only data: built
    once). `_row` is the row's position in the contract table (its file order)."""
    norm = ", ".join(f"upper(trim({c})) AS _{c}" for c in _PO_NORM)
    con.execute(
        f"CREATE OR REPLACE TEMP TABLE {PO_IX} AS SELECT {norm}, rowid AS _row, * "  # noqa: S608
        f"FROM {cs.PO_LINES.name} ORDER BY _item, _supplier, _n, _row"
    )
    if cs.STOCK_PROJECTION.name in tables:
        con.execute(
            f"CREATE OR REPLACE TEMP TABLE {STOCK_IX} AS "  # noqa: S608
            "SELECT upper(trim(item)) AS _item, snapshot_on, day, on_hand "
            f"FROM {cs.STOCK_PROJECTION.name} ORDER BY _item, snapshot_on, day"
        )
