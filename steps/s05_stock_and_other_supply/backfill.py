# Step 5 · Stock and other supply: extends a package's reconstructed `stock_projection` back
#   before its anchor by rolling the opening balance backwards through the ERP movements.
# Input -> output: a contract package (with stock_projection) + the cleaned ERP movement files
#   (movmag, testmag, tabcaum) -> a NEW package folder with the extended table; the source
#   package and the movement files are only read.
# Called by: innova_agent/stock_backfill_cli.py (`innova-agent stock-backfill`).
"""Stock before the anchor ("our estimate (backfilled)", data-contract B15, 27 Nov 2026).

The 2025 table (silver's `build_stock_projection.py`) starts from one opening row per item x
warehouse on the anchor day A (31/12/2024) and rolls forward: a stock-moving leg counts on its
known day `eff = greatest(document date, creation day)`. This module rolls the same opening row
backwards with the same legs:

    on_hand(D) = on_hand(A) - sum(legs with D < eff <= A)          for every day D < A

one row per item x warehouse and per day a leg changed it, plus one start row on the day before
the first document date of the movements (the balance before any of them; documents dated
earlier are not in the files, so nothing earlier is claimed). Every row has `snapshot_on = day`
(as the 2025 table) and `source = 'backfilled'`; the rows already in the table get
`source = 'reconstructed'`.

Replay: on_hand(A) = (all legs with eff <= A) when the ERP balance is the sum of its movements
(silver's reconciliation by document date: every pair of the items created in 2024 equal), so
on_hand(D) = (legs with eff <= D): only movements known by D. A leg edited or deleted after D
shows as last edited, exactly as in the 2025 table ("ERP stock as last edited"); a gap between
the balance and its movements, if any, moves the whole series by the same amount. It is our
estimate, never "what the planner saw".

Scope: the item x warehouse pairs of the existing table only, so the same counted warehouses
and the same unit rule (items with a line in another unit are not in the table). Legs: both
legs of a movement line (`mm_magaz` with `mm_causale`, `mm_magaz2` with `mm_causale2`), signed
by `tabcaum.tb_esist`, as silver's build.

Check before writing: the same legs rolled forward from the opening row must give back the
existing table row for row (`forward_check`); a package that fails is not written.
"""

import hashlib
import json
import shutil
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import duckdb

from steps.shared.contract import schema as cs

QTY = "DECIMAL(28,9)"  # silver's exact sum: the export has 9 decimals
TOL = 1e-6
BACKFILLED = "backfilled"
RECONSTRUCTED = "reconstructed"
LABEL = "our estimate (backfilled): the opening balance rolled back through the ERP movements"
RAW_FILES = ("movmag", "testmag", "tabcaum")


class BackfillError(ValueError):
    """A check failed; the message names counts and columns, never a value from the data."""


@dataclass(frozen=True)
class Backfill:
    anchor: date
    first_day: date  # the start row's day: the day before the movements' first document date
    pairs: int
    rows_before: int  # rows of the source table
    rows_backfilled: int
    forward_rows: int  # rows of the source table recomputed from the opening + the legs
    forward_equal: int
    forward_missing: int  # source rows the recomputation does not produce
    forward_extra: int  # recomputed rows not in the source table
    legs: int  # stock-moving legs of the table's pairs
    legs_before_anchor: int  # of them known on or before the anchor (the backward roll)

    def manifest_block(self) -> dict[str, Any]:
        return {
            "label": LABEL,
            "first_day": self.first_day.isoformat(),
            "anchor": self.anchor.isoformat(),
            "rows_backfilled": self.rows_backfilled,
            "pairs": self.pairs,
            "legs": self.legs,
            "legs_before_anchor": self.legs_before_anchor,
            "forward_check": {
                "rows": self.forward_rows,
                "equal": self.forward_equal,
                "missing": self.forward_missing,
                "extra": self.forward_extra,
            },
            "snapshot_on": "= day (a row is readable from its own day on)",
            "source_column": f"'{BACKFILLED}' on these rows, '{RECONSTRUCTED}' on the others",
        }


def _day(text: str) -> str:
    return f"CAST(CAST({text} AS TIMESTAMP) AS DATE)"


def _one(con: duckdb.DuckDBPyConnection, sql: str) -> tuple[Any, ...]:
    rows = con.execute(sql).fetchall()
    if not rows:
        raise BackfillError("query returned nothing")
    return tuple(rows[0])


# Step 5 · Stock and other supply:
def load_legs(con: duckdb.DuckDBPyConnection, raw: dict[str, str]) -> None:
    """Temp table `legs` (item, warehouse, d, eff, qty): the stock-moving legs of the pairs in
    `stock_projection` (already on `con`), dated by the day they were known. `raw` maps
    movmag / testmag / tabcaum to a DuckDB source (a `read_parquet(...)` or a table name)."""
    con.execute("""
        CREATE OR REPLACE TEMP TABLE pairs AS
        SELECT DISTINCT item, warehouse FROM stock_projection""")  # noqa: S608
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE legs AS
        WITH hdr AS (
            SELECT codditt, tm_tipork, tm_anno, tm_serie, tm_numdoc,
                   {_day("tm_datdoc")} AS d, {_day("tm_datcreaz")} AS c
            FROM {raw["testmag"]}),
        sign AS (SELECT tb_codcaum AS code, CAST(tb_esist AS INTEGER) AS sgn FROM {raw["tabcaum"]}),
        line AS (
            SELECT upper(trim(m.mm_codart)) AS item, trim(m.mm_magaz) AS wh1,
                   trim(coalesce(m.mm_magaz2, '')) AS wh2, s1.sgn AS sgn1, s2.sgn AS sgn2,
                   CAST(m.mm_quant AS {QTY}) AS q, h.d, greatest(h.d, coalesce(h.c, h.d)) AS eff,
                   h.d IS NULL AS no_header
            FROM {raw["movmag"]} m
            LEFT JOIN hdr h ON h.codditt = m.codditt AND h.tm_tipork = m.mm_tipork
                           AND h.tm_anno = m.mm_anno AND h.tm_serie = m.mm_serie
                           AND h.tm_numdoc = m.mm_numdoc
            LEFT JOIN sign s1 ON s1.code = m.mm_causale
            LEFT JOIN sign s2 ON s2.code = m.mm_causale2),
        leg AS (
            SELECT item, wh1 AS warehouse, d, eff, sgn1 * q AS qty, no_header FROM line
            WHERE sgn1 <> 0 OR sgn1 IS NULL
            UNION ALL
            SELECT item, wh2, d, eff, sgn2 * q, no_header FROM line WHERE wh2 <> '' AND sgn2 <> 0)
        SELECT l.* FROM leg l JOIN pairs p USING (item, warehouse)""")  # noqa: S608
    no_header, no_sign, no_qty = _one(
        con,
        "SELECT count(*) FILTER (no_header), count(*) FILTER (qty IS NULL AND NOT no_header),"
        " count(*) FILTER (eff IS NULL) FROM legs",
    )
    if no_header or no_sign or no_qty:
        raise BackfillError(
            f"movements of the table's items: {no_header} legs without a header, {no_sign} without"
            f" a sign or quantity, {no_qty} without a date"
        )


# Step 5 · Stock and other supply:
def anchor_day(con: duckdb.DuckDBPyConnection) -> date:
    """The table's first day: every pair must have its opening row on it."""
    anchor, pairs, opening, untrue, earlier = _one(
        con,
        """
        WITH a AS (SELECT min(day) AS anchor FROM stock_projection)
        SELECT a.anchor,
               (SELECT count(DISTINCT (item, warehouse)) FROM stock_projection),
               (SELECT count(*) FROM stock_projection, a WHERE day = a.anchor),
               (SELECT count(*) FROM stock_projection WHERE snapshot_on IS DISTINCT FROM day),
               (SELECT count(*) FROM stock_projection, a WHERE snapshot_on < a.anchor)
        FROM a""",
    )
    if anchor is None:
        raise BackfillError("stock_projection is empty")
    if pairs != opening:
        raise BackfillError(f"{pairs} item x warehouse pairs but {opening} opening rows")
    if untrue or earlier:
        raise BackfillError(f"{untrue} rows with snapshot_on <> day, {earlier} before the anchor")
    return date.fromisoformat(str(anchor))


# Step 5 · Stock and other supply:
def forward_check(con: duckdb.DuckDBPyConnection, anchor: date) -> tuple[int, int, int, int]:
    """(rows, equal, missing, extra): the table recomputed from its opening rows and the legs
    known after the anchor, one row per pair and day a leg changed it, against the table."""
    rows, equal, missing, extra = _one(
        con,
        f"""
        WITH opening AS (
            SELECT item, warehouse, day, CAST(on_hand AS {QTY}) AS qty FROM stock_projection
            WHERE day = DATE '{anchor}'),
        last AS (SELECT max(day) AS through FROM stock_projection),
        change AS (
            SELECT item, warehouse, eff AS day, sum(qty) AS qty FROM legs, last
            WHERE eff > DATE '{anchor}' AND eff <= last.through GROUP BY 1, 2, 3),
        ours AS (
            SELECT item, warehouse, day,
                   CAST(sum(qty) OVER (PARTITION BY item, warehouse ORDER BY day) AS DOUBLE)
                   AS on_hand
            FROM (SELECT * FROM opening UNION ALL SELECT * FROM change)),
        cmp AS (
            SELECT t.on_hand AS theirs, o.on_hand AS mine
            FROM stock_projection t FULL JOIN ours o USING (item, warehouse, day))
        SELECT count(theirs), count(*) FILTER (abs(theirs - mine) <= {TOL}),
               count(*) FILTER (mine IS NULL), count(*) FILTER (theirs IS NULL)
        FROM cmp""",  # noqa: S608
    )  # noqa: S608
    return int(rows), int(equal), int(missing), int(extra)


# Step 5 · Stock and other supply:
def backfill(con: duckdb.DuckDBPyConnection, raw: dict[str, str]) -> Backfill:
    """Temp table `stock_out`: the source rows (`source = 'reconstructed'`) and the backfilled
    rows before the anchor (`source = 'backfilled'`), in the contract's columns + `source`.
    Raises `BackfillError` when the forward check does not give back the table."""
    anchor = anchor_day(con)
    load_legs(con, raw)
    fw_rows, fw_equal, fw_missing, fw_extra = forward_check(con, anchor)
    if not (fw_rows == fw_equal and fw_missing == 0 and fw_extra == 0):
        raise BackfillError(
            f"forward check: {fw_equal} of {fw_rows} rows equal, {fw_missing} missing, "
            f"{fw_extra} extra: the movements do not give back the table"
        )
    # the files' first document date (any item): every document dated from it on is in them
    (first_doc,) = _one(con, f"SELECT min({_day('tm_datdoc')}) FROM {raw['testmag']}")  # noqa: S608
    n_legs, n_before = _one(
        con,
        f"SELECT count(*), count(*) FILTER (eff <= DATE '{anchor}') FROM legs",  # noqa: S608
    )
    if first_doc is None or first_doc > anchor:
        raise BackfillError("no movement on or before the anchor: nothing to roll back")
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE stock_out AS
        WITH opening AS (
            SELECT item, warehouse, CAST(on_hand AS {QTY}) AS qty FROM stock_projection
            WHERE day = DATE '{anchor}'),
        change AS (  -- what each day up to the anchor adds to the balance at its end
            SELECT item, warehouse, eff AS day, sum(qty) AS qty FROM legs
            WHERE eff <= DATE '{anchor}' GROUP BY 1, 2, 3),
        total AS (SELECT item, warehouse, sum(qty) AS qty FROM change GROUP BY 1, 2),
        days AS (  -- the start row (nothing added yet), then every changed day before the anchor
            SELECT item, warehouse, DATE '{first_doc}' - 1 AS day, CAST(0 AS {QTY}) AS qty
            FROM opening
            UNION ALL
            SELECT item, warehouse, day, qty FROM change WHERE day < DATE '{anchor}'),
        back AS (  -- on_hand(D) = on_hand(A) - (legs in (D, A]) = on_hand(A) - total + legs <= D
            SELECT d.item, d.warehouse, d.day,
                   o.qty - coalesce(t.qty, 0)
                   + sum(d.qty) OVER (PARTITION BY d.item, d.warehouse ORDER BY d.day) AS qty
            FROM days d JOIN opening o USING (item, warehouse)
            LEFT JOIN total t USING (item, warehouse))
        SELECT day AS snapshot_on, item, warehouse, day, CAST(qty AS DOUBLE) AS on_hand,
               CAST(NULL AS DOUBLE) AS safety_stock, '{BACKFILLED}' AS source
        FROM back
        UNION ALL
        SELECT snapshot_on, item, warehouse, day, on_hand, safety_stock,
               '{RECONSTRUCTED}' AS source
        FROM stock_projection""")  # noqa: S608
    pairs, before, backfilled, keys, n = _one(
        con,
        f"""
        SELECT count(DISTINCT (item, warehouse)), count(*) FILTER (source = '{RECONSTRUCTED}'),
               count(*) FILTER (source = '{BACKFILLED}'),
               count(DISTINCT (snapshot_on, item, warehouse, day)), count(*)
        FROM stock_out""",  # noqa: S608
    )  # noqa: S608
    if keys != n:
        raise BackfillError(f"{n - keys} duplicated keys after the backfill")
    return Backfill(
        anchor=anchor,
        first_day=first_doc - timedelta(days=1),
        pairs=int(pairs),
        rows_before=int(before),
        rows_backfilled=int(backfilled),
        forward_rows=fw_rows,
        forward_equal=fw_equal,
        forward_missing=fw_missing,
        forward_extra=fw_extra,
        legs=int(n_legs),
        legs_before_anchor=int(n_before),
    )


# ---- the new package --------------------------------------------------------------------------
def _md5(path: Path) -> str:
    h = hashlib.md5()  # noqa: S324 - a file fingerprint for the manifest, not security
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _copy_tree(src: Path, dst: Path) -> int:
    """Every file of `src` copied (never linked) into `dst`, checked by md5; returns the count."""
    n = 0
    for path in sorted(src.rglob("*")):
        if path.is_symlink():
            raise BackfillError(f"{path.relative_to(src)} is a symlink: copy refused")
        target = dst / path.relative_to(src)
        if path.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        if _md5(path) != _md5(target):
            raise BackfillError(f"{path.relative_to(src)}: the copy differs")
        n += 1
    return n


# Step 5 · Stock and other supply:
def write_package(data_dir: Path, raw_dir: Path, out_dir: Path) -> Backfill:
    """Copy the data folder `data_dir` (holding `contract/`) to the new folder `out_dir`, with
    `contract/stock_projection.parquet` replaced by the backfilled table and the contract
    manifest's row count, `stock.backfill` block and notes updated. `raw_dir` holds the
    `<name>_clean.parquet` movement files. `out_dir` must not exist; nothing is written when a
    check fails. The source folder and the movement files are only read."""
    data_dir, out_dir = Path(data_dir).expanduser(), Path(out_dir).expanduser()
    src = data_dir / cs.CONTRACT_DIR / cs.STOCK_PROJECTION.file
    if not src.is_file():
        raise BackfillError(f"{cs.STOCK_PROJECTION.file} missing in {data_dir / cs.CONTRACT_DIR}")
    resolved_src, resolved_out = data_dir.resolve(), out_dir.resolve()
    if (
        resolved_out == resolved_src
        or resolved_src in resolved_out.parents
        or (resolved_out in resolved_src.parents)
    ):
        raise BackfillError("--out must not be, hold or sit inside the source folder")
    if out_dir.exists():
        raise BackfillError(f"{out_dir} exists: refusing to overwrite")
    raw = {}
    for name in RAW_FILES:
        path = Path(raw_dir).expanduser() / f"{name}_clean.parquet"
        if not path.is_file():
            raise BackfillError(f"{path.name} missing in {raw_dir}")
        raw[name] = f"read_parquet('{path}')"
    with duckdb.connect() as con:
        con.execute(
            f"CREATE TEMP TABLE stock_projection AS SELECT * FROM read_parquet('{src}')"  # noqa: S608
        )
        result = backfill(con, raw)
        tmp = out_dir.parent / f".{out_dir.name}.tmp"
        if tmp.exists():
            raise BackfillError(f"{tmp} exists (an earlier run stopped): remove it first")
        try:
            _copy_tree(data_dir, tmp)
            target = tmp / cs.CONTRACT_DIR / cs.STOCK_PROJECTION.file
            target.unlink()
            con.execute(
                f"COPY (SELECT * FROM stock_out ORDER BY item, warehouse, day) TO '{target}'"  # noqa: S608
                " (FORMAT parquet)"
            )
            _update_manifest(tmp / cs.CONTRACT_DIR / cs.MANIFEST, result, data_dir)
            tmp.rename(out_dir)
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
    return result


def _update_manifest(path: Path, result: Backfill, data_dir: Path) -> None:
    manifest = json.loads(path.read_text("utf-8"))
    manifest["row_counts"][cs.STOCK_PROJECTION.name] = result.rows_before + result.rows_backfilled
    stock = manifest.setdefault("stock", {})
    stock["backfill"] = result.manifest_block()
    notes = manifest.setdefault("notes", {})
    source_md5 = _md5(data_dir / cs.CONTRACT_DIR / cs.MANIFEST)[:8]
    notes["stock_backfill"] = (
        f"{LABEL}; rows before {result.anchor.isoformat()} added by the app's stock-backfill "
        f"from {data_dir.name} (source MANIFEST md5 {source_md5})"
    )
    path.write_text(json.dumps(manifest, indent=2) + "\n", "utf-8")
