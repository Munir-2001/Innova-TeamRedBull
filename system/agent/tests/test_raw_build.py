"""The export's raw build (steps/s01_email_in/raw_build.py): the data machine's SQL, raw tables.

A small invented ERP world, in the Python types a SQL Server driver returns (datetime, Decimal, int,
str), goes through the same loading path as the export (every value to text, as the data machine's
`_clean` files hold it) and then through the build. Every derivation is checked against hand-worked
values; codes are invented (accounts from scripts/synthetic_codes.txt).
"""

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pytest

from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from steps.s01_email_in import raw_build
from steps.s01_email_in.package import write_package
from steps.shared.contract import schema as cs
from steps.shared.contract.reader import check_package

INTERNAL, SUPPLIER, CUSTOMER = "19010001", "19010095", "C000001"
AS_OF = date(2025, 6, 30)
YEAR = "2025"


def ts(y: int, m: int, d: int, hh: int = 0) -> datetime:
    return datetime(y, m, d, hh)


def q(x: int | str) -> Decimal:
    return Decimal(str(x)).quantize(Decimal("0.000000001"))


def code(kind: str, n: int, r: int | None = None) -> str:
    """An order code built in pieces (the real-data guard reads literal codes in the source)."""
    base = kind + YEAR + str(n).zfill(8)
    return base if r is None else f"{base} /{r}"


def _ord(t: str, n: int, r: int, item: str, qty: int, **kw: Any) -> dict[str, Any]:
    row = {
        "codditt": "FIRM",
        "mo_tipork": t,
        "mo_anno": 2025,
        "mo_serie": " ",
        "mo_numord": n,
        "mo_riga": r,
        "mo_codart": item,
        "mo_magaz": "1",
        "mo_unmis": "PZ",
        "mo_quant": q(qty),
        "mo_quaeva": q(0),
        "mo_flevas": "C",
        "mo_prezzo": q(2),
    }
    row.update(kw)
    return row


def _doc(t: str, n: int, day: datetime, created: datetime | None = None) -> dict[str, Any]:
    return {
        "codditt": "FIRM",
        "tm_tipork": t,
        "tm_anno": 2025 if day.year == 2025 else day.year,
        "tm_serie": " ",
        "tm_numdoc": n,
        "tm_datdoc": day,
        "tm_datcreaz": created or day,
    }


def _mov(
    t: str,
    n: int,
    year: int,
    item: str,
    qty: int,
    reason: str,
    wh: str = "1",
    order: tuple[str, int, int] | None = None,
    unit: str = "PZ",
    reason2: str | None = None,
    wh2: str | None = None,
) -> dict[str, Any]:
    ortipo, ornum, orriga = order or (None, None, None)
    return {
        "codditt": "FIRM",
        "mm_tipork": t,
        "mm_anno": year,
        "mm_serie": " ",
        "mm_numdoc": n,
        "mm_ortipo": ortipo,
        "mm_oranno": 2025 if order else None,
        "mm_orserie": " ",
        "mm_ornum": ornum,
        "mm_orriga": orriga,
        "mm_codart": item,
        "mm_unmis": unit,
        "mm_magaz": wh,
        "mm_magaz2": wh2,
        "mm_causale": reason,
        "mm_causale2": reason2,
        "mm_quant": q(qty),
        "mm_ultagg": ts(2025, 12, 1),
    }


def world() -> dict[str, list[dict[str, Any]]]:
    """One PO (two lines), one customer order, two production orders (internal, subcontracted)."""
    return {
        "tabcaum": [
            {"tb_codcaum": c, "tb_esist": s}
            for c, s in [("CAR", 1), ("SCA", -1), ("TRA", -1), ("NUL", 0)]
        ],
        "testord": [
            {
                "codditt": "FIRM",
                "td_tipork": t,
                "td_anno": 2025,
                "td_serie": " ",
                "td_numord": n,
                "td_conto": acc,
                "td_datord": day,
            }
            for t, n, acc, day in [
                ("O", 1, SUPPLIER, ts(2025, 1, 2)),
                ("R", 2, CUSTOMER, ts(2025, 1, 3)),
                ("H", 3, INTERNAL, ts(2025, 1, 4)),
                ("H", 4, SUPPLIER, ts(2025, 1, 4)),
            ]
        ],
        "movord": [
            _ord(
                "O",
                1,
                1,
                "ITEM-A",
                10,
                mo_datconsor=ts(2025, 2, 1),
                mo_datcons=ts(2025, 2, 5),
                mo_flevas="S",
            ),
            _ord("O", 1, 2, "ITEM-B", 5, mo_datconsor=ts(2025, 3, 1), mo_datcons=ts(2025, 3, 1)),
            _ord(
                "R",
                2,
                1,
                "PROD-X",
                1,
                mo_datconsor=ts(2025, 4, 1),
                mo_datcons=ts(2025, 4, 1),
                mo_qqdatconsrich=ts(2025, 3, 25),
                mo_qqdatconsconf=ts(2025, 3, 28),
            ),
            _ord(
                "H",
                3,
                1,
                "PROD-X",
                1,
                mo_datconsor=ts(2025, 3, 20),
                mo_datcons=ts(2025, 3, 20),
                mo_hhicoptipork="R",
                mo_hhicopanno=2025,
                mo_hhicopnumdoc=2,
                mo_hhicopriga=1,
            ),
            _ord(
                "H",
                3,
                2,
                "PROD-X",
                1,
                mo_datconsor=ts(2025, 3, 20),
                mo_datcons=ts(2025, 3, 20),
                mo_hhicoptipork="",
                mo_hhicopnumdoc=0,
            ),
            _ord("H", 4, 1, "SUB-Y", 2, mo_datconsor=ts(2025, 3, 10), mo_datcons=ts(2025, 3, 10)),
            _ord("Y", 3, 1, "ITEM-A", 4, mo_datcons=ts(2025, 3, 15)),
            _ord("Y", 3, 2, "ITEM-B", 1, mo_datcons=ts(2025, 3, 15)),
            _ord("Y", 4, 1, "ITEM-A", 1, mo_datcons=ts(2025, 3, 5), mo_magaz="2001"),
        ],
        "testmag": [
            _doc("M", 9, ts(2024, 7, 1)),
            _doc("M", 10, ts(2025, 2, 7, 9)),
            _doc("M", 11, ts(2025, 2, 20), created=ts(2025, 2, 21)),
            _doc("U", 12, ts(2025, 3, 16)),
            _doc("T", 13, ts(2025, 3, 22)),
            _doc("B", 14, ts(2025, 4, 10)),
            _doc("M", 15, ts(2025, 4, 1)),
            _doc("X", 16, ts(2025, 3, 1)),
        ],
        "movmag": [
            _mov("M", 9, 2024, "ITEM-A", 3, "CAR"),
            _mov("M", 10, 2025, "ITEM-A", 6, "CAR", order=("O", 1, 1)),
            _mov("M", 11, 2025, "ITEM-A", 4, "CAR", order=("O", 1, 1)),
            _mov("U", 12, 2025, "ITEM-A", 4, "SCA", order=("Y", 3, 1)),
            _mov("T", 13, 2025, "PROD-X", 1, "CAR", order=("H", 3, 1)),
            _mov("B", 14, 2025, "PROD-X", 1, "SCA", order=("R", 2, 1)),
            _mov("M", 15, 2025, "ITEM-B", 2, "CAR", unit="KG"),  # other unit: no ITEM-B stock
            _mov("X", 16, 2025, "ITEM-A", 1, "TRA", reason2="CAR", wh2="2001"),  # 1 -> 2001
        ],
        "artico": [
            {
                "codditt": "FIRM",
                "ar_codart": item,
                "ar_coddb": db,
                "ar_tipo": "P",
                "ar_makebuy": mb,
                "ar_forn": SUPPLIER,
                "ar_forn2": None,
                "ar_codappr": "B1",
                "ar_unmis": "PZ",
                "ar_famprod": "F1",
                "ar_datins": born,
            }
            for item, db, mb, born in [
                ("ITEM-A", None, "B", ts(2024, 6, 1)),
                ("ITEM-B", None, "B", ts(2023, 1, 1)),
                ("PROD-X", "DB-X", "M", ts(2023, 1, 1)),
                ("SUB-Y", None, "M", ts(2023, 1, 1)),
            ]
        ],
        "distbas": [{"codditt": "FIRM", "db_coddb": "DB-X", "db_fantasma": "N", "db_verscorr": 1}],
        "movdis": [
            {
                "codditt": "FIRM",
                "md_coddb": "DB-X",
                "md_riga": q(1),
                "md_codfigli": "ITEM-A",
                "md_quant": q(4),
                "md_unmis": "PZ",
                "md_sfrido": q(0),
                "md_dtinval": ts(2000, 1, 1),
                "md_dtfival": ts(2099, 12, 31),
                "md_ritardo": 0,
            }
        ],
        "giacenze": [{"codditt": "FIRM", "ad_codart": "ITEM-A", "ad_magaz": "1", "ad_esist": q(3)}],
        "mrp_new": [
            {
                "ID": i,
                "ERPDOC": None,
                "CORDER": None,
                "ITEM_CODE": "ITEM-A",
                "M_B": "M",
                "QTY": Decimal("4.0000"),
                "STDATE": ts(2025, 3, 1),
                "DUEDATE": ts(2025, 3, 14),
                "EXPDATE": exported,
            }
            for i, exported in [(1, ts(2025, 1, 10)), (2, ts(2025, 8, 1))]
        ],
        "mrp_mod": [
            {
                "ID": 1,
                "CODE": "X1",
                "CORDER": None,
                "ITEM_CODE": "ITEM-A",
                "QTY": Decimal("4.0000"),
                "STDATE": ts(2025, 3, 1),
                "DUEDATE": ts(2025, 3, 20),
                "EXPDATE": ts(2025, 2, 1),
            }
        ],
    }


def chunks(name: str, rows: list[dict[str, Any]], size: int = 3) -> list[tuple[list[str], list]]:
    """Rows as a driver returns them, in chunks, with the table's columns (+ one extra)."""
    columns = [*raw_build.RAW_COLUMNS[name], "extra_col"]
    tuples = [tuple(r.get(c) for c in columns) for r in rows]
    out = [(columns, tuples[i : i + size]) for i in range(0, len(tuples), size)]
    return [*out, (columns, [])]


def built(
    w: dict[str, list[dict[str, Any]]] | None = None,
    options: raw_build.RawOptions | None = None,
    wanted: tuple[str, ...] = tuple(raw_build.NEEDS),
) -> tuple[raw_build.RawResult, duckdb.DuckDBPyConnection]:
    w = w or world()
    con = duckdb.connect()
    for name, rows in w.items():
        raw_build.load_raw(con, name, chunks(name, rows))
    opts = options or raw_build.RawOptions(stock_source_date=date(2025, 12, 31))
    return raw_build.build(con, wanted, AS_OF, opts, set(w)), con


def rows_of(table: pa.Table, **match: Any) -> list[dict[str, Any]]:
    return [r for r in table.to_pylist() if all(r[k] == v for k, v in match.items())]


@pytest.fixture(scope="module")
def result() -> raw_build.RawResult:
    return built()[0]


# ---- loading: the values as the data machine's _clean files hold them ------------------------
@pytest.mark.parametrize(
    ("value", "text"),
    [
        (ts(2025, 2, 7, 9), "2025-02-07 09:00:00.000"),
        (date(2025, 2, 7), "2025-02-07 00:00:00.000"),
        (q(0), "0.000000000"),
        (q("12.5"), "12.500000000"),
        (Decimal("4.0000"), "4.0000"),
        (2025, "2025"),
        (" ", " "),
        (None, None),
    ],
)
def test_values_load_as_the_clean_files_text(value: Any, text: str | None) -> None:
    con = duckdb.connect()
    raw_build.load_raw(con, "tabcaum", [(["TB_CODCAUM", "tb_esist"], [("A", value)])])
    assert con.execute("SELECT tb_esist FROM src_tabcaum").fetchone() == (text,)


def test_a_missing_raw_column_stops_the_build_naming_it() -> None:
    con = duckdb.connect()
    with pytest.raises(raw_build.RawBuildError, match="tb_esist"):
        raw_build.load_raw(con, "tabcaum", [(["tb_codcaum"], [("A",)])])


def test_an_empty_table_still_loads_its_columns() -> None:
    con = duckdb.connect()
    assert raw_build.load_raw(con, "tabcaum", [(["tb_codcaum", "tb_esist"], [])]) == 0
    assert con.execute("SELECT count(*) FROM src_tabcaum").fetchone() == (0,)


def test_raw_query_selects_only_the_columns_read_and_refuses_odd_names() -> None:
    assert raw_build.raw_query("innova.tabcaum", "tabcaum") == (
        "SELECT tb_codcaum, tb_esist FROM innova.tabcaum"
    )
    with pytest.raises(ValueError):
        raw_build.raw_query("innova.tabcaum; DROP TABLE x", "tabcaum")


# ---- build.py: orders, receipts, lateness ------------------------------------------------------
PO_CASES = [
    # line, column, expected
    (1, "order_code", code("O", 1, 1)),
    (1, "s", ""),  # serie trimmed
    (1, "supplier", SUPPLIER),
    (1, "supplier_group", SUPPLIER[:4]),
    (1, "d_first_receipt", date(2025, 2, 7)),
    (1, "d_received", date(2025, 2, 20)),  # done at the LAST receipt (document date)
    (1, "n_receipts", 2),
    (1, "qty_received", 10.0),
    (1, "days_late_vs_original", 19),
    (1, "late_vs_original", True),  # > 7 days
    (1, "days_late_vs_due", 15),
    (1, "date_changed", True),
    (1, "days_moved", 4),
    (1, "partial_delivery", True),
    (1, "short_quantity", False),
    (1, "line_value", 20.0),
    (1, "lt_planned_days", 30),
    (2, "received", False),
    (2, "d_received", None),
    (2, "short_quantity", None),
]


@pytest.mark.parametrize(("line", "column", "expected"), PO_CASES)
def test_po_lines(result: raw_build.RawResult, line: int, column: str, expected: Any) -> None:
    (row,) = rows_of(result.tables["po_lines"], r=str(line))
    assert row[column] == expected


def test_customer_lines(result: raw_build.RawResult) -> None:
    (row,) = result.tables["customer_lines"].to_pylist()
    assert row["customer"] == CUSTOMER and row["d_shipped"] == date(2025, 4, 10)
    assert row["days_late_vs_requested"] == 16 and row["late_vs_requested"]
    assert row["days_late_vs_confirmed"] == 13 and row["confirmed_minus_requested"] == 3
    assert row["shipped"] and row["n_shipments"] == 1


@pytest.mark.parametrize(
    ("account", "internal_sub", "outside_sub", "how"),
    [
        ("", False, True, "derived"),  # the account of most production order lines
        (SUPPLIER, True, False, "setting"),
    ],
)
def test_subcontracted_follows_the_production_account(
    account: str, internal_sub: bool, outside_sub: bool, how: str
) -> None:
    res, _ = built(
        options=raw_build.RawOptions(production_account=account), wanted=("production_orders",)
    )
    po = res.tables["production_orders"]
    assert {r["subcontracted"] for r in rows_of(po, n="3")} == {internal_sub}
    assert {r["subcontracted"] for r in rows_of(po, n="4")} == {outside_sub}
    assert res.notes["production_account"] == how


def test_production_orders_complete_at_the_t_document(result: raw_build.RawResult) -> None:
    (row,) = rows_of(result.tables["production_orders"], n="3", r="1")
    assert row["d_completed"] == date(2025, 3, 22) and row["days_late_vs_original"] == 2
    assert row["late_vs_original"] is False and row["order_code"] == code("H", 3, 1)


def test_production_components_issue_at_the_u_document(result: raw_build.RawResult) -> None:
    (row,) = rows_of(result.tables["production_components"], n="3", r="1")
    assert row["production_order"] == code("H", 3) and row["component"] == "ITEM-A"
    assert row["d_needed"] == date(2025, 3, 15) and row["d_issued"] == date(2025, 3, 16)
    assert row["days_issue_vs_needed"] == 1 and row["qty_issued"] == 4.0
    assert len(rows_of(result.tables["production_components"], d_issued=None)) == 2


def test_prod_to_customer_keeps_only_real_customer_links(result: raw_build.RawResult) -> None:
    assert result.tables["prod_to_customer"].to_pylist() == [
        {
            "a": "2025",
            "s": "",
            "n": "3",
            "r": "1",
            "ic_type": "R",
            "ic_a": "2025",
            "ic_n": "2",
            "ic_r": "1",
        }
    ]


def test_leadtimes_need_three_receipts(result: raw_build.RawResult) -> None:
    assert result.tables["supplier_item_leadtimes"].num_rows == 0


# ---- export_contract_v3: text tables, the export date ------------------------------------------
def test_cyberplan_history_stops_at_the_export_day(result: raw_build.RawResult) -> None:
    peg = result.tables["mrp_pegging"].to_pylist()
    assert [r["ID"] for r in peg] == ["1"]
    assert peg[0]["DUEDATE"] == "2025-03-14 00:00:00.000" and peg[0]["QTY"] == "4.0000"
    assert result.tables["mrp_moves"].num_rows == 1


def test_master_and_bom_tables_are_copied_as_text(result: raw_build.RawResult) -> None:
    assert result.tables["item_master"].num_rows == 4
    (line,) = result.tables["bom_line"].to_pylist()
    assert line["md_quant"] == "4.000000000" and line["md_dtinval"] == "2000-01-01 00:00:00.000"
    assert result.tables["bom_header"].to_pylist()[0]["db_fantasma"] == "N"


def test_every_table_has_the_contract_schema(result: raw_build.RawResult) -> None:
    for name, table in result.tables.items():
        assert table.schema == cs.BY_NAME[name].schema, name


# ---- build_stock_projection.py ------------------------------------------------------------------
STOCK_CASES = [
    # item, warehouse, day, on_hand
    ("ITEM-A", "1", date(2024, 12, 31), 3.0),  # the anchor balance
    ("ITEM-A", "1", date(2025, 2, 7), 9.0),
    ("ITEM-A", "1", date(2025, 2, 21), 13.0),  # dated by the creation day (doc 20 Feb)
    ("ITEM-A", "1", date(2025, 3, 1), 12.0),  # first leg of the transfer
    ("ITEM-A", "1", date(2025, 3, 16), 8.0),  # issue to production
    ("ITEM-A", "2001", date(2024, 12, 31), 0.0),
    ("ITEM-A", "2001", date(2025, 3, 1), 1.0),  # second leg: subcontractor warehouse
    ("PROD-X", "1", date(2025, 3, 22), 1.0),
    ("PROD-X", "1", date(2025, 4, 10), 0.0),
]


@pytest.mark.parametrize(("item", "wh", "day", "on_hand"), STOCK_CASES)
def test_stock_rolls_the_anchor_forward(
    result: raw_build.RawResult, item: str, wh: str, day: date, on_hand: float
) -> None:
    (row,) = rows_of(result.tables["stock_projection"], item=item, warehouse=wh, day=day)
    assert row["on_hand"] == on_hand and row["snapshot_on"] == day
    assert row["source"] == "reconstructed"


def test_stock_scope_units_and_anchor(result: raw_build.RawResult) -> None:
    stock = result.tables["stock_projection"]
    assert not rows_of(stock, item="ITEM-B")  # a line in another unit: stock unknown
    assert {r["warehouse"] for r in stock.to_pylist()} == {"1", "2001"}
    # the view is named 20251231 (after as_of): the year end before it reconciles
    assert result.notes["stock"]["anchor"] == "2024-12-31"
    assert result.notes["stock"]["through"] == AS_OF.isoformat()
    assert max(r["day"] for r in stock.to_pylist()) <= AS_OF


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ({"anchor": date(2025, 1, 31)}, "does not reconcile"),  # nothing created in 2025 to check
        ({"giacenze": 5}, "does not reconcile"),  # the balance disagrees with the movements
        ({"tabcaum": True}, "movement reason"),  # a reason missing in tabcaum
    ],
)
def test_stock_is_left_out_with_a_reason_never_guessed(change: dict[str, Any], why: str) -> None:
    w = world()
    options = raw_build.RawOptions(stock_source_date=date(2025, 12, 31))
    if "anchor" in change:
        options = raw_build.RawOptions(stock_anchor=change["anchor"])
    if "giacenze" in change:
        w["giacenze"][0]["ad_esist"] = q(change["giacenze"])
    if "tabcaum" in change:
        w["tabcaum"] = [r for r in w["tabcaum"] if r["tb_codcaum"] != "TRA"]
    res, _ = built(w, options)
    assert "stock_projection" not in res.tables
    assert any(why in warning for warning in res.warnings)
    assert "po_lines" in res.tables  # the other tables are still built


@pytest.mark.parametrize(
    ("named", "expected"),
    [
        (date(2025, 12, 31), (date(2024, 12, 31), date(2025, 6, 30))),
        (date(2025, 3, 31), (date(2025, 3, 31), date(2024, 12, 31), date(2025, 6, 30))),
        (None, (date(2024, 12, 31), date(2025, 6, 30))),
    ],
)
def test_anchor_candidates(named: date | None, expected: tuple[date, ...]) -> None:
    assert raw_build.anchors(AS_OF, None, named) == expected
    assert raw_build.anchors(AS_OF, date(2025, 1, 1), named) == (date(2025, 1, 1),)


def test_the_view_name_gives_its_date() -> None:
    assert raw_build.source_date("innova.giacenze_20251231") == date(2025, 12, 31)
    assert raw_build.source_date("innova.giacenze") is None


# ---- companies ----------------------------------------------------------------------------------
def test_several_companies_in_the_transactions_need_the_setting() -> None:
    w = world()
    w["movord"].append({**w["movord"][0], "codditt": "OTHER", "mo_numord": 9})
    with pytest.raises(raw_build.RawBuildError, match="ERP_COMPANY"):
        built(w)
    res, _ = built(w, raw_build.RawOptions(company="FIRM", stock_source_date=date(2025, 12, 31)))
    assert res.tables["po_lines"].num_rows == 2


def test_master_tables_keep_every_company_unless_one_is_set() -> None:
    w = world()
    w["artico"].append({**w["artico"][0], "codditt": "OTHER", "ar_codart": "ZZ"})
    assert built(w)[0].tables["item_master"].num_rows == 5  # as the data machine kept them
    res, _ = built(w, raw_build.RawOptions(company="FIRM", stock_source_date=date(2025, 12, 31)))
    assert res.tables["item_master"].num_rows == 4


def test_a_contract_table_without_its_raw_tables_is_refused() -> None:
    con = duckdb.connect()
    with pytest.raises(raw_build.RawBuildError, match="not loaded"):
        raw_build.build(con, ["po_lines"], AS_OF, raw_build.RawOptions(), set())


# ---- end to end: a package the contract reader accepts ------------------------------------------
def test_the_built_tables_make_a_valid_package(result: raw_build.RawResult, tmp_path: Path) -> None:
    pipeline = tmp_path / "pipeline"
    write_contract(ChainConfig(), pipeline)
    tables = {
        n: pa.parquet.read_table(pipeline / cs.CONTRACT_DIR / cs.BY_NAME[n].file)
        for n in ("delay_events", "risk_scores")
    }
    out = tmp_path / "package"
    write_package(
        out,
        {**tables, **result.tables},
        synthetic=True,
        export_date=AS_OF,
        source="erp-export",
        extra={"stock": result.notes["stock"]},
    )
    package = check_package(out)
    assert package.row_counts["po_lines"] == 2
    assert package.manifest["stock"]["anchor"] == "2024-12-31"
