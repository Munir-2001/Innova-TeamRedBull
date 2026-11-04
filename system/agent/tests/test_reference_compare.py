"""Run comparison: identical runs give PARITY, a change in any shared column is counted in its
section, misaligned event ids are detected, float noise is tolerated, DuckDB input works, and the
report shows no codes or names (ids and counts only)."""

import math
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from innova_agent import cli
from innova_agent.reference.compare import LINK_KEY, compare_runs, load_outputs
from innova_agent.reference.schema import (
    IMPACT_EVENT_COLUMNS,
    IMPACT_LINK_COLUMNS,
    arrow_schema,
)

AS_OF = date(2026, 3, 1)
OTHER_ITEM = "ITEM-YY"
CODES = ("ITEM-ZZ", OTHER_ITEM, "H2026ZZ", "CUST-ZZ", "99990001", "1234567")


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
                "item": OTHER_ITEM,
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


def _section(report: str, heading: str) -> str:
    """The text of one `## ` section of the report."""
    body = report.split(f"## {heading}", 1)[1]
    return body.split("\n## ", 1)[0]


def _column_rows(section: str) -> dict[str, tuple[int, int]]:
    """column -> (equal, different) from a section's `| column | equal | different |` table."""
    out: dict[str, tuple[int, int]] = {}
    for line in section.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 3 and cells[1].isdigit() and cells[2].isdigit():
            out[cells[0]] = (int(cells[1]), int(cells[2]))
    return out


EVENTS_SECTION = "Event columns (joined events)"
LINKS_SECTION = "Impact links joined on"


def _differences(report: str) -> dict[str, dict[str, int]]:
    """Per section, the columns with a non-zero `different` count."""
    return {
        name: {col: d for col, (_, d) in _column_rows(_section(report, name)).items() if d}
        for name in (EVENTS_SECTION, LINKS_SECTION)
    }


def test_identical_runs_are_parity(tmp_path: Path) -> None:
    ours = _write_parquet(tmp_path / "ours", _impact_links(), _impact_events())
    reference = _write_parquet(tmp_path / "ref", _impact_links(), _impact_events())

    report = compare_runs(ours, reference)

    assert report.rstrip().endswith("Verdict: PARITY")
    assert "- ours: 2 events, reference: 2 events" in report
    assert "- only in ours: 0 (first ids: -)" in report
    assert "- as_of differs: 0 events; item differs: 0 events" in report
    assert "- agree: 2, differ: 0" in report
    assert "- joined rows: 3; only in ours: 0; only in reference: 0" in report
    assert "- delay_days differs: 0 rows; customer_slack differs: 0 rows" in report
    assert "| 0 | 3 |" in report  # every joined row in the zero bin
    assert _differences(report) == {EVENTS_SECTION: {}, LINKS_SECTION: {}}


def test_every_shared_column_is_compared(tmp_path: Path) -> None:
    ours = _write_parquet(tmp_path / "ours", _impact_links(), _impact_events())
    reference = _write_parquet(tmp_path / "ref", _impact_links(), _impact_events())

    report = compare_runs(ours, reference)

    event_columns = set(_column_rows(_section(report, EVENTS_SECTION)))
    link_columns = set(_column_rows(_section(report, LINKS_SECTION)))
    assert event_columns == {name for name, _ in IMPACT_EVENT_COLUMNS} - {"event_id"}
    assert "need_item" in LINK_KEY  # 2 Nov (#10)
    assert link_columns == {name for name, _ in IMPACT_LINK_COLUMNS} - set(LINK_KEY)
    for name in ("reason", "need_date", "confidence", "cover_new", "prod_code", "customer"):
        assert name in event_columns | link_columns


@pytest.mark.parametrize(
    ("column", "value"),
    [("reason", "another reason"), ("short_qty", 11.0), ("partial_by", date(2026, 4, 1))],
)
def test_one_changed_event_column_is_counted_in_its_section(
    tmp_path: Path, column: str, value: object
) -> None:
    ours = _write_parquet(
        tmp_path / "ours", _impact_links(), _set(_impact_events(), 0, column, value)
    )
    reference = _write_parquet(tmp_path / "ref", _impact_links(), _impact_events())

    report = compare_runs(ours, reference)

    assert report.rstrip().endswith("Verdict: DIFFERENCES")
    assert _differences(report) == {EVENTS_SECTION: {column: 1}, LINKS_SECTION: {}}
    assert "- agree: 2, differ: 0" in report
    assert "- delay_days differs: 0 rows; customer_slack differs: 0 rows" in report


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("need_date", date(2026, 3, 11)),
        ("confidence", "high"),
        ("cover_new", date(2026, 3, 15)),
        ("qty_needed", 10.5),
        ("hit", False),
    ],
)
def test_one_changed_link_column_is_counted_in_its_section(
    tmp_path: Path, column: str, value: object
) -> None:
    ours = _write_parquet(
        tmp_path / "ours", _set(_impact_links(), 0, column, value), _impact_events()
    )
    reference = _write_parquet(tmp_path / "ref", _impact_links(), _impact_events())

    report = compare_runs(ours, reference)

    assert report.rstrip().endswith("Verdict: DIFFERENCES")
    assert _differences(report) == {EVENTS_SECTION: {}, LINKS_SECTION: {column: 1}}
    assert "- joined rows: 3; only in ours: 0; only in reference: 0" in report
    assert "First differing event ids: 1" in report


def test_misaligned_event_ids_are_detected(tmp_path: Path) -> None:
    """The same two events under swapped ids on one side: the alignment detector counts both."""
    events = _impact_events()
    first, second = events.column("item").to_pylist()
    swapped = _set(_set(events, 0, "item", second), 1, "item", first)
    ours = _write_parquet(tmp_path / "ours", _impact_links(), swapped)
    reference = _write_parquet(tmp_path / "ref", _impact_links(), _impact_events())

    report = compare_runs(ours, reference)

    assert "- as_of differs: 0 events; item differs: 2 events" in report
    assert _differences(report)[EVENTS_SECTION] == {"item": 2}
    assert report.rstrip().endswith("Verdict: DIFFERENCES")


def test_float_noise_is_still_parity(tmp_path: Path) -> None:
    events = _impact_events()
    noisy = _set(events, 0, "short_qty", math.nextafter(10.0, math.inf))
    noisy = _set(noisy, 0, "priority", 1.333 + 1e-7)
    links = _set(_impact_links(), 0, "customer_slack", math.nextafter(-2.0, 0.0))
    ours = _write_parquet(tmp_path / "ours", links, noisy)
    reference = _write_parquet(tmp_path / "ref", _impact_links(), _impact_events())

    report = compare_runs(ours, reference)

    assert report.rstrip().endswith("Verdict: PARITY")
    assert _differences(report) == {EVENTS_SECTION: {}, LINKS_SECTION: {}}


def test_null_against_a_value_is_a_difference(tmp_path: Path) -> None:
    ours = _write_parquet(
        tmp_path / "ours", _impact_links(), _set(_impact_events(), 1, "partial_qty", 3.0)
    )
    reference = _write_parquet(tmp_path / "ref", _impact_links(), _impact_events())

    report = compare_runs(ours, reference)

    assert _differences(report) == {EVENTS_SECTION: {"partial_qty": 1}, LINKS_SECTION: {}}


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


def test_cli_refuses_an_out_dir_under_the_data_dir(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Refused before the package is opened: the data dir is read-only, nothing is written."""
    data = tmp_path / "data"
    data.mkdir()
    for out in (data, data / "out", data / "deeper" / "out"):
        code = cli.main(["impact-run", "--data-dir", str(data), "--out", str(out)])
        assert code == 1 and "impact run refused" in capsys.readouterr().err
    assert list(data.iterdir()) == []


def test_level2_rows_of_one_parent_are_joined_on_need_item(tmp_path: Path) -> None:
    """2 Nov (#10): a parent order needing two children gives two level-2 rows that differ only
    in need_item (and their numbers). With need_item in the key they pair one to one, so
    identical runs are PARITY; crosswise pairing would count delay_days differences."""
    links = _impact_links()
    second = {
        **links.slice(1, 1).to_pylist()[0],
        "need_item": OTHER_ITEM,
        "delay_days": 9,
        "customer_slack": -4.0,
    }
    links = pa.concat_tables([links, _table(IMPACT_LINK_COLUMNS, [second])])
    ours = _write_parquet(tmp_path / "ours", links, _impact_events())
    reference = _write_parquet(tmp_path / "ref", links, _impact_events())

    report = compare_runs(ours, reference)

    assert "- joined rows: 4; only in ours: 0; only in reference: 0" in report
    assert "- delay_days differs: 0 rows" in report
    assert report.rstrip().endswith("Verdict: PARITY")
