"""system/silver/export_results.py on a tiny synthetic analytics store (no Innova data)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import duckdb
import pytest

ROOT = Path(__file__).resolve().parents[3]
_spec = importlib.util.spec_from_file_location(
    "export_results", ROOT / "system" / "silver" / "export_results.py"
)
assert _spec and _spec.loader
export_results = importlib.util.module_from_spec(_spec)
sys.modules["export_results"] = export_results  # dataclasses look the module up while it loads
_spec.loader.exec_module(export_results)


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    """Minimal $DATA_DIR with the tables and files the export reads. All values invented."""
    root = tmp_path / "data"
    for sub in ("tables", "emails", "model"):
        (root / sub).mkdir(parents=True)
    con = duckdb.connect(str(root / "innova_analytics.duckdb"))
    con.execute("""
        CREATE TABLE supplier_scorecard AS SELECT * FROM (VALUES
          ('19010001','1901',10,9,3,1234.0,20.0,10.0,1.0,8.5,30.0,10.0,7.0,9.0),
          ('19010002','1901',10,8,2,999.0,10.0,5.0,0.0,4.0,20.0,0.0,5.0,6.0),
          ('19020001','1902',4,4,1,50.0,50.0,25.0,4.5,26.5,25.0,25.0,9.0,20.5))
        t(supplier,supplier_group,lines,received_lines,items,total_value,pct_late_vs_original,pct_late_vs_due,
          median_days_late,p90_days_late,pct_date_changed,pct_partial,median_lt_planned,median_lt_actual);
        CREATE TABLE supplier_item_leadtimes AS SELECT * FROM (VALUES
          ('19010001','A100001B',5,10.0,12.0,15.2,2.0,20.0),
          ('19010002','D',3,0.0,8.0,11.2,8.0,66.7))
        t(supplier,item,received_lines,median_lt_planned,median_lt_actual,p80_lt_actual,lt_gap_days,pct_late);
        CREATE TABLE po_lines AS SELECT * FROM (VALUES
          ('19010001','1901',DATE '2025-01-10',true,false,false,true,10,12,2),
          ('19010001','1901',DATE '2025-01-20',true,true,true,false,10,25,15),
          ('19010002','1901',DATE '2025-02-03',false,NULL,NULL,false,5,NULL,NULL))
        t(supplier,supplier_group,d_order,received,late_vs_original,late_vs_due,date_changed,lt_planned_days,
          lt_actual_days,days_late_vs_original);
        CREATE TABLE customer_lines AS SELECT * FROM (VALUES
          (DATE '2025-01-05',true,-1,false),
          (DATE '2025-01-06',true,9,true),
          (DATE '2025-01-07',false,NULL,NULL))
        t(d_order,shipped,days_late_vs_requested,late_vs_confirmed);
        CREATE TABLE po_errors AS SELECT * FROM (VALUES
          ('zero planned lead time'),('zero planned lead time'),
          ('missing original date'),('quantity <= 0')) t(issue);
    """)
    con.execute(f"""
        COPY (SELECT * FROM (VALUES (false,0,true,false),(false,2,false,true),(true,1,true,NULL))
              t(subcontracted,n_components_late_supply,prod_late7,cust_late7_confirmed))
          TO '{root / "tables/prod_customer_chain.parquet"}' (FORMAT parquet);
        COPY (SELECT * FROM (VALUES (1,'order_word_number','high'),(1,'order_word_number','high'),
                                    (2,'thread_inheritance','medium'))
              t(email_id,method,confidence))
          TO '{root / "emails/email_order_links.parquet"}' (FORMAT parquet);
        COPY (SELECT * FROM (VALUES (1,0,2,DATE '2025-01-01',true,9),
                                    (0,0,0,DATE '2025-01-02',false,0),
                                    (0,0,0,NULL,NULL,NULL))
              t(n_delay_notices,n_solicitations_by_innova,n_emails,d_received,
                late_vs_original,days_late_vs_original))
          TO '{root / "emails/po_email_features.parquet"}' (FORMAT parquet);
        COPY (SELECT * FROM (VALUES ('delay_notice','production_capacity'),
                                    ('order_confirmation',NULL),
                                    ('new_delivery_date','logistics_transport'),(NULL,NULL))
              t(event_type,reason_category))
          TO '{root / "emails/email_llm_notes.parquet"}' (FORMAT parquet);
    """)
    con.close()
    (root / "model/metrics.json").write_text(json.dumps({"xgb_order_time": {"pr_auc": 0.62}}))
    for name in (
        "importance_order_time",
        "importance_order_time_supplier_id",
        "importance_with_emails",
    ):
        (root / f"model/{name}.csv").write_text(",gain\nsup_late_rate_180,1.5\nline_value,0.4\n")
    return root


def test_build_pack_writes_every_file_and_leaves_out_spend(data_dir: Path) -> None:
    pack = export_results.build_pack(data_dir)

    assert len(pack) == 15
    scorecard = pack["supplier_scorecard.csv"]
    assert "total_value" not in scorecard and "1234" not in scorecard
    assert scorecard.splitlines()[0].startswith("supplier,supplier_group,lines")
    assert pack["model_metrics.json"] == (data_dir / "model/metrics.json").read_text()


def test_aggregates_follow_the_documented_definitions(data_dir: Path) -> None:
    pack = export_results.build_pack(data_dir)

    assert pack["po_lateness_by_month.csv"].splitlines()[1:] == [
        "2025-01,2,50.0,8.5",
        "2025-02,1,,",
    ]
    assert pack["customer_lateness_by_month.csv"].splitlines()[1] == "2025-01,3,50.0,50.0"
    assert "missing original date" not in pack["po_data_issues.csv"]
    assert pack["llm_reason_mix_change_emails.csv"].splitlines()[1:] == [
        "logistics_transport,1",
        "production_capacity,1",
    ]
    assert pack["email_link_coverage.csv"].splitlines()[1] == "order_word_number,high,1"
    assert pack["email_signals_vs_lateness.csv"].splitlines()[1:] == [
        "no linked email,1,0.0,0.0",
        "supplier delay notice,1,100.0,9.0",
    ]
    assert pack["impact_chain_summary.csv"].splitlines()[1:] == [
        "false,false,1,100.0,0.0",
        "false,true,1,0.0,100.0",
        "true,true,1,100.0,",
    ]


def test_export_opens_the_store_read_only(data_dir: Path) -> None:
    db = data_dir / "innova_analytics.duckdb"
    before = db.stat().st_mtime_ns
    export_results.build_pack(data_dir)
    assert db.stat().st_mtime_ns == before


@pytest.mark.parametrize(
    ("header", "text"),
    [
        (["supplier", "price"], "x"),
        (["supplier", "total_value"], "x"),
        (["supplier"], "write to a.b@example.com"),
    ],
)
def test_assert_shareable_refuses_prices_spend_and_addresses(header: list[str], text: str) -> None:
    with pytest.raises(ValueError):
        export_results.assert_shareable("f.csv", header, text)


def test_check_pack_tolerates_tie_order_and_snapshot_drift(data_dir: Path, tmp_path: Path) -> None:
    pack = export_results.build_pack(data_dir)
    out = tmp_path / "results"
    export_results.write_pack(pack, out)
    lines = (out / "supplier_scorecard.csv").read_text().splitlines()
    (out / "supplier_scorecard.csv").write_text(
        "\n".join([lines[0], lines[2], lines[1], *lines[3:]]) + "\n"
    )
    (out / "llm_reason_mix_change_emails.csv").write_text("reason_category,n_emails\nstrike,1\n")

    messages: list[str] = []
    assert export_results.check_pack(pack, out, messages.append) is True
    assert any(m.startswith("DRIFT") for m in messages)


def test_check_pack_fails_on_changed_or_missing_files(data_dir: Path, tmp_path: Path) -> None:
    pack = export_results.build_pack(data_dir)
    out = tmp_path / "results"
    export_results.write_pack(pack, out)
    (out / "po_data_issues.csv").write_text("issue,n_lines\nother,1\n")
    (out / "llm_event_mix.csv").unlink()

    messages: list[str] = []
    assert export_results.check_pack(pack, out, messages.append) is False
    assert "DIFF    po_data_issues.csv" in messages and "MISSING llm_event_mix.csv" in messages


def test_main_writes_and_checks(
    data_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "results"
    assert export_results.main(["--data-dir", str(data_dir), "--out", str(out)]) == 0
    assert export_results.main(["--data-dir", str(data_dir), "--check", str(out)]) == 0
    assert "wrote 15 files" in capsys.readouterr().out


def test_main_requires_a_data_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("DATA_DIR", raising=False)
    with pytest.raises(SystemExit):
        export_results.main(["--out", str(tmp_path)])
    with pytest.raises(FileNotFoundError):
        export_results.build_pack(tmp_path / "missing")


def test_format_cell() -> None:
    assert [export_results.format_cell(v) for v in (None, True, False, 3, 1.5)] == [
        "",
        "true",
        "false",
        "3",
        "1.5",
    ]
