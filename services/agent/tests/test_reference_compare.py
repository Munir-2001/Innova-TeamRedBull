"""Run comparison: identical runs give PARITY, changes are counted, DuckDB input works, and the
report shows no codes or names (ids and counts only)."""

from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from innova_agent.reference.compare import compare_runs, load_outputs
from innova_agent.reference.schema import (
    IMPACT_EVENT_COLUMNS,
    IMPACT_LINK_COLUMNS,
    arrow_schema,
)

AS_OF = date(2026, 3, 1)
CODES = ("ITEM-ZZ", "H2026ZZ", "CUST-ZZ", "99990001", "1234567")


def _table(columns: tuple[tuple[str, pa.DataType], ...], rows: list[dict[str, Any]]) -> pa.Table:
    schema = arrow_schema(columns)
    return pa.Table.from_pylist(
        [{name: row.get(name) for name in schema.names} for row in rows], schema=schema
    )


def _impact_links() -> pa.Table:
    base = {
        "as_of": AS_OF,
        "need_item": "ITEM-ZZ",
        "prod_code": "H2026ZZ",
        "customer": "CUST-ZZ",
        "pa": "99990001",
        "ca": "1234567",
        "qty_needed": 10.0,
    }
    return _table(
        IMPACT_LINK_COLUMNS,
        [
            {
                **base,
                "event_id": 1,
                "level": 1,
                "demand_source": "as_built",
                "pn": "1",
                "cn": "1",
                "delay_days": 5,
                "customer_slack": -2.0,
                "hit": True,
                "need_date": date(2026, 3, 10),
            },
            {
                **base,
                "event_id": 1,
                "level": 2,
                "demand_source": "as_built",
                "pn": "2",
                "cn": "2",
                "delay_days": 1,
                "customer_slack": 4.0,
                "hit": True,
                "need_date": date(2026, 3, 20),
            },
            {
                **base,
                "event_id": 2,
                "level": 1,
                "demand_source": "bom",
                "delay_days": 0,
                "customer_slack": 0.0,
                "hit": False,
                "need_date": date(2026, 3, 25),
            },
        ],
    )


def _impact_events() -> pa.Table:
    base = {"as_of": AS_OF, "item": "ITEM-ZZ", "prod_orders_hit": 0, "customers_hit": 0}
    return _table(
        IMPACT_EVENT_COLUMNS,
        [
            {
                **base,
                "event_id": 1,
                "demands": 2,
                "demands_hit": 2,
                "customer_lines_hit": 1,
                "short_qty": 10.0,
                "max_delay_days": 5,
                "proposal": "chase_and_reconfirm_customers",
                "priority": 1.333,
            },
            {
                **base,
                "event_id": 2,
                "demands": 1,
                "demands_hit": 0,
                "customer_lines_hit": 0,
                "short_qty": 0.0,
                "max_delay_days": 0,
                "proposal": "accept",
                "priority": 0.0,
            },
        ],
    )


def _set(table: pa.Table, index: int, column: str, value: object) -> pa.Table:
    rows = table.to_pylist()
    rows[index] = {**rows[index], column: value}
    return pa.Table.from_pylist(rows, schema=table.schema)


def _write_parquet(folder: Path, links: pa.Table, events: pa.Table) -> Path:
    folder.mkdir()
    pq.write_table(links, folder / "impact_links.parquet")
    pq.write_table(events, folder / "impact_events.parquet")
    return folder


def _write_duckdb(path: Path, links: pa.Table, events: pa.Table) -> Path:
    """Tables as the reference writes them: TIMESTAMP dates and BIGINT ints."""
    con = duckdb.connect(str(path))
    try:
        con.register("links_in", links)
        con.register("events_in", events)
        con.execute(
            "CREATE TABLE impact_links AS SELECT * REPLACE (as_of::TIMESTAMP AS as_of,"
            " need_date::TIMESTAMP_NS AS need_date, level::BIGINT AS level) FROM links_in"
        )
        con.execute(
            "CREATE TABLE impact_events AS SELECT * REPLACE (as_of::TIMESTAMP AS as_of)"
            " FROM events_in"
        )
    finally:
        con.close()
    return path


def test_identical_runs_are_parity(tmp_path: Path) -> None:
    ours = _write_parquet(tmp_path / "ours", _impact_links(), _impact_events())
    reference = _write_parquet(tmp_path / "ref", _impact_links(), _impact_events())

    report = compare_runs(ours, reference)

    assert report.rstrip().endswith("Verdict: PARITY")
    assert "- ours: 2 events, reference: 2 events" in report
    assert "- only in ours: 0 (first ids: -)" in report
    assert "- agree: 2, differ: 0" in report
    assert "- joined rows: 3; only in ours: 0; only in reference: 0" in report
    assert "- delay_days differs: 0 rows; customer_slack differs: 0 rows" in report
    assert "| 0 | 3 |" in report  # every joined row in the zero bin


def test_changed_proposal_and_delay_are_counted(tmp_path: Path) -> None:
    ours_events = _set(_impact_events(), 0, "proposal", "chase")
    ours_links = _set(_impact_links(), 0, "delay_days", 9)
    ours = _write_parquet(tmp_path / "ours", ours_links, ours_events)
    reference = _write_parquet(tmp_path / "ref", _impact_links(), _impact_events())

    report = compare_runs(ours, reference)

    assert report.rstrip().endswith("Verdict: DIFFERENCES")
    assert "- agree: 1, differ: 1" in report
    assert "| chase | chase_and_reconfirm_customers | 1 |" in report
    assert "| demands | 2 | 0 |" in report
    assert "| priority | 2 | 0 |" in report
    assert "- delay_days differs: 1 rows; customer_slack differs: 0 rows" in report
    assert "| 4-7 | 1 |" in report
    assert "First differing event ids: 1" in report


def test_missing_events_and_link_rows_are_counted(tmp_path: Path) -> None:
    ours = _write_parquet(
        tmp_path / "ours", _impact_links().slice(0, 2), _impact_events().slice(0, 1)
    )
    reference = _write_parquet(tmp_path / "ref", _impact_links(), _impact_events())

    report = compare_runs(ours, reference)

    assert "- ours: 1 events, reference: 2 events" in report
    assert "- only in reference: 1 (first ids: 2)" in report
    assert "| bom | 1 | 0 | 1 |" in report
    assert "- joined rows: 2; only in ours: 0; only in reference: 1" in report
    assert report.rstrip().endswith("Verdict: DIFFERENCES")


def test_duckdb_reference_with_timestamps(tmp_path: Path) -> None:
    ours = _write_parquet(tmp_path / "ours", _impact_links(), _impact_events())
    reference = _write_duckdb(tmp_path / "impact_v0.duckdb", _impact_links(), _impact_events())

    links, events = load_outputs(reference)
    report = compare_runs(ours, reference)

    assert links.schema.field("as_of").type == pa.date32()
    assert links.schema.field("need_date").type == pa.date32()
    assert links.schema.field("level").type == pa.int64()
    assert events.schema.field("as_of").type == pa.date32()
    assert report.rstrip().endswith("Verdict: PARITY")


def test_report_has_no_codes_or_names(tmp_path: Path) -> None:
    ours = _write_parquet(
        tmp_path / "ours", _set(_impact_links(), 1, "delay_days", 40), _impact_events()
    )
    reference = _write_parquet(tmp_path / "ref", _impact_links(), _impact_events())

    report = compare_runs(ours, reference)

    assert "| >30 | 1 |" in report
    for code in CODES:
        assert code not in report


def test_missing_run_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_outputs(tmp_path / "nowhere")
