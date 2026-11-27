"""`s05.backfill` (27 Nov 2026): the reconstructed stock rolled back before its anchor through
the ERP movements. Generated movement files (the cleaned-export column names, invented codes)
and a tiny package; the expected balances are worked out by hand in each case."""

import json
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from innova_agent import cli
from steps.s05_stock_and_other_supply.backfill import (
    BACKFILLED,
    RECONSTRUCTED,
    BackfillError,
    backfill,
    write_package,
)
from steps.shared.contract import schema as cs

D = date
ANCHOR = D(2024, 12, 31)
ITEM, OTHER = "CP0001AA", "CP0002BB"
MAIN, SUB = "1", "T001"
IN, OUT = "C01", "S01"  # movement reasons: +1 / -1 (tabcaum.tb_esist)
TRANSFER = "T01"  # +1 on the second warehouse
NONE = "X00"  # 0: does not move stock

Move = tuple[str, str, str, float, date, date | None, str]  # doc, item, wh1, qty, d, c, reason


def _movements(
    moves: list[Move], wh2: dict[str, tuple[str, str]] | None = None
) -> dict[str, pa.Table]:
    """movmag / testmag / tabcaum as the cleaned export (all VARCHAR). `wh2` gives a document a
    second leg (warehouse, reason)."""
    wh2 = wh2 or {}
    head, lines = {}, []
    for i, (doc, item, wh, qty, d, c, reason) in enumerate(moves):
        head[doc] = (d, c)
        second = wh2.get(doc, ("", ""))
        lines.append(
            {
                "codditt": "X", "mm_tipork": "A", "mm_anno": "2024", "mm_serie": "",
                "mm_numdoc": doc, "mm_riga": str(i), "mm_magaz": wh, "mm_magaz2": second[0],
                "mm_causale": reason, "mm_causale2": second[1], "mm_codart": item,
                "mm_quant": f"{qty:.9f}",
            }
        )  # fmt: skip
    testmag = [
        {
            "codditt": "X", "tm_tipork": "A", "tm_anno": "2024", "tm_serie": "", "tm_numdoc": doc,
            "tm_datdoc": f"{d} 00:00:00", "tm_datcreaz": f"{c} 00:00:00" if c else None,
        }
        for doc, (d, c) in head.items()
    ]  # fmt: skip
    tabcaum = [
        {"tb_codcaum": code, "tb_esist": sign}
        for code, sign in ((IN, "1"), (OUT, "-1"), (TRANSFER, "1"), (NONE, "0"))
    ]
    return {
        "movmag": pa.Table.from_pylist(lines),
        "testmag": pa.Table.from_pylist(testmag),
        "tabcaum": pa.Table.from_pylist(tabcaum),
    }


def _stock(rows: list[tuple[str, str, date, float]]) -> pa.Table:
    return pa.Table.from_pylist(
        [
            {"snapshot_on": day, "item": item, "warehouse": wh, "day": day, "on_hand": qty,
             "safety_stock": None}
            for item, wh, day, qty in rows
        ],
        schema=cs.STOCK_PROJECTION.schema.remove(cs.STOCK_PROJECTION.schema.get_field_index("source")),
    )  # fmt: skip


def _run(stock: pa.Table, tables: dict[str, pa.Table]) -> tuple[Any, list[tuple[Any, ...]]]:
    with duckdb.connect() as con:
        con.register("stock_src", stock)
        con.execute("CREATE TEMP TABLE stock_projection AS SELECT * FROM stock_src")
        for name, table in tables.items():
            con.register(name, table)
        result = backfill(con, {name: name for name in tables})
        rows = con.execute(
            "SELECT item, warehouse, day, on_hand, source, snapshot_on = day FROM stock_out"
            " ORDER BY item, warehouse, day"
        ).fetchall()
    return result, rows


# The movements: two in 2024 on the main warehouse, one dated 2024 but created after the anchor
# (in the opening's future: it is the 2025 table's), and 2025 movements the forward check
# replays. Opening on the anchor = 100.
MOVES: list[Move] = [
    ("1", ITEM, MAIN, 40.0, D(2024, 3, 4), D(2024, 3, 4), IN),
    ("2", ITEM, MAIN, 15.0, D(2024, 6, 10), D(2024, 6, 12), OUT),  # known on its creation day
    ("3", ITEM, MAIN, 5.0, D(2024, 12, 20), D(2025, 1, 3), IN),  # created after the anchor
    ("4", ITEM, MAIN, 7.0, D(2025, 2, 1), D(2025, 2, 1), OUT),
    ("5", ITEM, MAIN, 99.0, D(2024, 5, 1), D(2024, 5, 1), NONE),  # moves no stock
    ("6", OTHER, MAIN, 9.0, D(2024, 1, 2), D(2024, 1, 2), IN),  # an item not in the table
]
STOCK = _stock(
    [
        (ITEM, MAIN, ANCHOR, 100.0),
        (ITEM, MAIN, D(2025, 1, 3), 105.0),
        (ITEM, MAIN, D(2025, 2, 1), 98.0),
    ]
)


def test_the_balance_is_rolled_back_by_the_day_each_movement_was_known() -> None:
    result, rows = _run(STOCK, _movements(MOVES))
    backfilled = [(r[2], r[3]) for r in rows if r[4] == BACKFILLED]
    # 100 at the anchor; doc 2 (-15) known on 12 Jun; doc 1 (+40) on 4 Mar. Start row: the day
    # before the first document date (2 Jan, doc 6 of another item): 100 + 15 - 40 = 75.
    assert backfilled == [(D(2024, 1, 1), 75.0), (D(2024, 3, 4), 115.0), (D(2024, 6, 12), 100.0)]
    assert [r[3] for r in rows if r[4] == RECONSTRUCTED] == [100.0, 105.0, 98.0]
    assert all(r[5] for r in rows)  # snapshot_on = day: readable from its own day only
    assert (result.anchor, result.first_day) == (ANCHOR, D(2024, 1, 1))
    assert (result.forward_rows, result.forward_equal) == (3, 3)
    assert (result.forward_missing, result.forward_extra) == (0, 0)
    assert (result.rows_before, result.rows_backfilled, result.pairs) == (3, 3, 1)


def test_a_late_document_is_not_known_before_it_exists() -> None:
    """Doc 3, dated 20 Dec 2024 and created 3 Jan 2025, is outside the 2024 rows."""
    _, rows = _run(STOCK, _movements(MOVES))
    assert D(2024, 12, 20) not in [r[2] for r in rows]


def test_both_legs_of_a_transfer() -> None:
    moves: list[Move] = [("7", ITEM, MAIN, 10.0, D(2024, 8, 1), D(2024, 8, 1), OUT)]
    stock = _stock([(ITEM, MAIN, ANCHOR, 50.0), (ITEM, SUB, ANCHOR, 30.0)])
    _, rows = _run(stock, _movements(moves, {"7": (SUB, TRANSFER)}))
    back = {(r[1], r[2]): r[3] for r in rows if r[4] == BACKFILLED}
    # main: 50 + 10 before the transfer; subcontractor: 30 - 10
    assert back == {
        (MAIN, D(2024, 7, 31)): 60.0, (MAIN, D(2024, 8, 1)): 50.0,
        (SUB, D(2024, 7, 31)): 20.0, (SUB, D(2024, 8, 1)): 30.0,
    }  # fmt: skip


def test_a_table_the_movements_do_not_give_back_is_refused() -> None:
    wrong = _stock([(ITEM, MAIN, ANCHOR, 100.0), (ITEM, MAIN, D(2025, 2, 1), 90.0)])
    with pytest.raises(BackfillError, match="forward check"):
        _run(wrong, _movements(MOVES))


def test_a_pair_without_an_opening_row_is_refused() -> None:
    stock = _stock([(ITEM, MAIN, ANCHOR, 100.0), (OTHER, MAIN, D(2025, 2, 1), 9.0)])
    with pytest.raises(BackfillError, match="opening rows"):
        _run(stock, _movements(MOVES))


# ---- the new package ---------------------------------------------------------------------------
def _package(root: Path) -> Path:
    data = root / "data"
    contract = data / cs.CONTRACT_DIR
    contract.mkdir(parents=True)
    pq.write_table(STOCK, contract / cs.STOCK_PROJECTION.file)
    manifest = {"contract_version": cs.CONTRACT_VERSION, "synthetic": True,
                "export_date": "2025-12-31", "row_counts": {"stock_projection": 3}, "notes": {},
                "stock": {"anchor": "2024-12-31"}}  # fmt: skip
    (contract / cs.MANIFEST).write_text(json.dumps(manifest), "utf-8")
    (data / "emails").mkdir()
    (data / "emails" / "other.txt").write_text("unchanged", "utf-8")
    return data


def _raw(root: Path) -> Path:
    raw = root / "raw"
    raw.mkdir()
    for name, table in _movements(MOVES).items():
        pq.write_table(table, raw / f"{name}_clean.parquet")
    return raw


def test_write_package_copies_everything_and_extends_only_the_stock(tmp_path: Path) -> None:
    data, raw = _package(tmp_path), _raw(tmp_path)
    before = {p: p.read_bytes() for p in data.rglob("*") if p.is_file()}
    result = write_package(data, raw, tmp_path / "new")

    new = tmp_path / "new"
    assert {p: p.read_bytes() for p in data.rglob("*") if p.is_file()} == before  # source kept
    assert (new / "emails" / "other.txt").read_text("utf-8") == "unchanged"
    assert not any(p.is_symlink() for p in new.rglob("*"))
    table = pq.read_table(new / cs.CONTRACT_DIR / cs.STOCK_PROJECTION.file)
    assert table.num_rows == 6 and set(table.column("source").to_pylist()) == {
        BACKFILLED,
        RECONSTRUCTED,
    }
    manifest = json.loads((new / cs.CONTRACT_DIR / cs.MANIFEST).read_text("utf-8"))
    assert manifest["row_counts"]["stock_projection"] == 6
    block = manifest["stock"]["backfill"]
    assert block["first_day"] == "2024-01-01" and block["rows_backfilled"] == result.rows_backfilled
    assert block["forward_check"] == {"rows": 3, "equal": 3, "missing": 0, "extra": 0}
    assert "our estimate (backfilled)" in manifest["notes"]["stock_backfill"]
    assert manifest["stock"]["anchor"] == "2024-12-31"  # the source block is kept


def test_write_package_refuses_an_existing_or_nested_out(tmp_path: Path) -> None:
    data, raw = _package(tmp_path), _raw(tmp_path)
    (tmp_path / "taken").mkdir()
    with pytest.raises(BackfillError, match="exists"):
        write_package(data, raw, tmp_path / "taken")
    with pytest.raises(BackfillError, match="inside the source"):
        write_package(data, raw, data / "new")
    assert not (tmp_path / ".new.tmp").exists()


def test_a_failed_check_writes_nothing(tmp_path: Path) -> None:
    data, raw = _package(tmp_path), _raw(tmp_path)
    wrong = _stock([(ITEM, MAIN, ANCHOR, 100.0), (ITEM, MAIN, D(2025, 2, 1), 90.0)])
    pq.write_table(wrong, data / cs.CONTRACT_DIR / cs.STOCK_PROJECTION.file)
    with pytest.raises(BackfillError):
        write_package(data, raw, tmp_path / "new")
    assert not (tmp_path / "new").exists() and not (tmp_path / ".new.tmp").exists()


def test_the_cli_prints_counts_only(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    data, raw = _package(tmp_path), _raw(tmp_path)
    argv = ["stock-backfill", "--data-dir", str(data), "--raw-dir", str(raw)]
    assert cli.main([*argv, "--out", str(tmp_path / "new")]) == 0
    out = capsys.readouterr().out
    assert "3 of 3 rows equal" in out and ITEM not in out
    assert cli.main([*argv, "--out", str(tmp_path / "new")]) == 1  # exists


def test_the_backfilled_package_passes_the_contract_reader_rules(tmp_path: Path) -> None:
    """The extended table keeps the contract's key unique and its `source` values known."""
    data, raw = _package(tmp_path), _raw(tmp_path)
    write_package(data, raw, tmp_path / "new")
    rel = duckdb.read_parquet(str(tmp_path / "new" / cs.CONTRACT_DIR / cs.STOCK_PROJECTION.file))
    ((n, keys),) = rel.aggregate(
        "count(*), count(DISTINCT (snapshot_on, item, warehouse, day))"
    ).fetchall()
    assert n == keys
    sources = {r[0] for r in rel.project("source").distinct().fetchall()}
    assert sources <= cs.STOCK_PROJECTION.enums["source"]
