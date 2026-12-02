"""Parity of the export's raw build with a package the data machine built (counts only).

Builds every `build: raw` contract table from a folder of raw `<table>_clean.parquet` files (the
data machine's NTS / Cyberplan export, every column text) with `steps/s01_email_in/raw_build.py`,
then compares each table with the reference package: rows on each side, rows only in one of them,
and the share of reference rows reproduced exactly (every contract column). Prints table names and
counts only, never a value. Writes only a scratch DuckDB file under --work (outside the repo and
outside DATA_DIR); real data needs MACHINE=silver.

usage: MACHINE=silver uv run python scripts/check_raw_build_parity.py \
         --raw-dir DIR --reference PACKAGE/contract --as-of 2025-12-31 --work SCRATCH_DIR
"""

import argparse
import sys
import tempfile
from datetime import date
from pathlib import Path

import duckdb

from innova_agent.machine import current_machine
from steps.s01_email_in import raw_build
from steps.shared.contract import schema as cs

FILES = {
    "mrp_new": "CYB_EXP_ORDER_NEW_HIS",
    "mrp_mod": "CYB_EXP_ORDER_MOD_HIS",
    "giacenze": "giacenze_20251231",
}


def load(con: duckdb.DuckDBPyConnection, raw_dir: Path) -> set[str]:
    """The raw files as src_ tables: the columns the build reads, as the files hold them (text)."""
    loaded = set()
    for name, columns in raw_build.RAW_COLUMNS.items():
        path = raw_dir / f"{FILES.get(name, name)}_clean.parquet"
        if not path.is_file():
            print(f"{name}: file missing")
            continue
        present = {c for (c, *_) in con.execute(f"DESCRIBE SELECT * FROM '{path}'").fetchall()}
        select = ", ".join(
            f'CAST("{c}" AS VARCHAR) AS "{c}"'
            if c in present
            else f'CAST(NULL AS VARCHAR) AS "{c}"'
            for c in columns
        )
        con.execute(f"CREATE TABLE src_{name} AS SELECT {select} FROM '{path}'")
        missing = sorted(set(columns) - present)
        if missing:
            print(f"{name}: columns missing in the file, loaded as null: {len(missing)}")
        loaded.add(name)
    return loaded


def compare(
    con: duckdb.DuckDBPyConnection, name: str, ref: Path, where: str = "TRUE"
) -> tuple[str, list[str]]:
    """The table's line, and per column the rows that differ on the same key (names, counts)."""
    spec = cs.BY_NAME[name]
    in_ref = {c for (c, *_) in con.execute(f"DESCRIBE SELECT * FROM '{ref}'").fetchall()}
    names = [c for c, _ in spec.columns if c in in_ref]
    cols = ", ".join(f'CAST("{c}" AS VARCHAR) AS "{c}"' for c in names)
    con.execute(f"CREATE OR REPLACE TABLE ref_t AS SELECT {cols} FROM '{ref}' WHERE {where}")
    con.execute(f"CREATE OR REPLACE TABLE new_t AS SELECT {cols} FROM new_{name} WHERE {where}")
    n_ref, n_new, only_ref, only_new = con.execute("""
        SELECT (SELECT count(*) FROM ref_t), (SELECT count(*) FROM new_t),
               (SELECT count(*) FROM (SELECT * FROM ref_t EXCEPT ALL SELECT * FROM new_t)),
               (SELECT count(*) FROM (SELECT * FROM new_t EXCEPT ALL SELECT * FROM ref_t))""").fetchall()[0]
    share = (n_ref - only_ref) / n_ref if n_ref else 1.0
    line = f"| {name} | {n_ref} | {n_new} | {only_ref} | {only_new} | {share:.4%} |"
    detail: list[str] = []
    skipped = [c for c, _ in spec.columns if c not in in_ref]
    if skipped:
        detail.append(f"{name}: columns not in the reference, not compared: {skipped}")
    key = [k for k in spec.key if k in in_ref]
    if only_ref and key:
        on = " AND ".join(f'r."{k}" IS NOT DISTINCT FROM b."{k}"' for k in key)
        diffs = ", ".join(
            f'count(*) FILTER (r."{c}" IS DISTINCT FROM b."{c}")' for c in names if c not in key
        )
        counts = con.execute(
            f"SELECT count(*), {diffs} FROM ref_t r JOIN new_t b ON {on}"
        ).fetchall()[0]
        differing = {
            c: n for c, n in zip([c for c in names if c not in key], counts[1:], strict=True) if n
        }
        detail.append(
            f"{name}: key-matched pairs {counts[0]}; columns differing (rows): {differing}"
        )
        for c in differing:
            (beyond,) = con.execute(f"""SELECT count(*) FROM ref_t r JOIN new_t b ON {on}
                WHERE abs(TRY_CAST(r."{c}" AS DOUBLE) - TRY_CAST(b."{c}" AS DOUBLE)) > 1e-9
                   OR (TRY_CAST(r."{c}" AS DOUBLE) IS NULL) <> (TRY_CAST(b."{c}" AS DOUBLE) IS NULL)""").fetchall()[0]
            detail.append(f"{name}.{c}: rows differing by more than 1e-9: {beyond}")
    return line, detail


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", type=Path, required=True)
    ap.add_argument("--reference", type=Path, required=True, help="the package's contract folder")
    ap.add_argument("--as-of", type=date.fromisoformat, required=True)
    ap.add_argument("--work", type=Path, required=True, help="scratch folder for the DuckDB file")
    ap.add_argument("--stock-anchor", type=date.fromisoformat, default=None)
    args = ap.parse_args()
    if current_machine() != "silver":
        print("refused: real raw files need MACHINE=silver")
        return 2
    args.work.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.work) as scratch:
        con = duckdb.connect(str(Path(scratch) / "parity.duckdb"))
        con.execute(f"SET temp_directory = '{Path(scratch) / 'spill'}'")
        loaded = load(con, args.raw_dir)
        wanted = [n for n in raw_build.NEEDS if (args.reference / cs.BY_NAME[n].file).is_file()]
        result = raw_build.build(
            con, wanted, args.as_of, raw_build.RawOptions(stock_anchor=args.stock_anchor), loaded
        )
        print("notes:", {k: v for k, v in result.notes.items() if k != "stock"})
        if "stock" in result.notes:
            stock = result.notes["stock"]
            print("stock anchor:", stock["anchor"], "through:", stock["through"])
        for warning in result.warnings:
            print("warning:", warning)
        notes: list[str] = []
        print("\n| table | rows reference | rows built | only in reference | only built | "
              "reference rows reproduced |\n|---|---|---|---|---|---|")  # fmt: skip
        for name in wanted:
            if name not in result.tables:
                print(f"| {name} | not built | | | | |")
                continue
            con.register(f"new_{name}", result.tables[name])
            ref = args.reference / cs.BY_NAME[name].file
            where = "TRUE"
            if name == cs.STOCK_PROJECTION.name:
                # the reference also holds the app's backfilled rows (before the anchor)
                where = "coalesce(source, 'reconstructed') = 'reconstructed'"
            line, detail = compare(con, name, ref, where)
            print(line)
            notes.extend(detail)
        for note in notes:
            print(note)
        con.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
