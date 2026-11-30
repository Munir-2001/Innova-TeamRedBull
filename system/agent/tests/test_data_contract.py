"""`ContractData` (`data/contract_data.py`), the `ChainData` adapter over a contract package.

One test per rule of `data/base.py`: package facts, parity with the reference run (events,
links, other supply), the re-slip history, the as_of rules of every per-line read (ordered by
as_of, receipts blanked until known, final-value dates never served), stock from the latest
snapshot and day, the optional tables, the context manager and determinism. Cases that the
synthetic package cannot show (day-varying stock, a missing stock table) run on copies of the
package: parquet rewritten with pyarrow under the contract schema, the manifest's row counts
kept true. Assertions are on counts, keys and dates; nothing is printed.
"""

import json
import shutil
from collections import Counter
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from duckdb import Error as DuckDBError

from innova_agent.config import get_settings
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import CASES_FILE, write_contract
from steps.s04_new_date.arrival import reslip
from steps.s05_stock_and_other_supply.supply import other_supply
from steps.shared.contract import schema as cs
from steps.shared.contract.reader import open_contract
from steps.shared.data.base import AsOfError, PoLineKey
from steps.shared.data.contract_data import (
    FINAL_DATE_COLUMNS,
    RECEIPT_COLUMNS,
    ContractData,
    open_data,
)
from steps.shared.engine.run import RunResult, run_reference
from steps.shared.engine.schema import LINK_COLUMNS, EngineConfig

Row = dict[str, Any]
DAY = timedelta(days=1)
STOCK_BASE = 100.0  # the day-varying stock of the copy: base + day offset, plus a 2nd warehouse
STOCK_OTHER_WAREHOUSE = 0.5


# ---------------------------------------------------------------- package and copies

# what ContractData builds from the settings (MARGIN_T2, and the planner-case rules of 25 Nov 2026)
APP_CFG = EngineConfig(
    margin_t2=get_settings().margin_t2,
    past_due_demand=get_settings().past_due_demand,
    overdue_supply=get_settings().overdue_supply,
    need_date_basis=get_settings().need_date_basis,
    overdue_supply_max_days=get_settings().overdue_supply_max_days or None,
    need_date_moves=get_settings().need_date_moves,
    need_date_lines=get_settings().need_date_lines,
    sibling_supply=get_settings().sibling_supply,
    ship_days=get_settings().ship_days,
)


def _root(data: Path) -> Path:
    return data / cs.CONTRACT_DIR


def _read(data: Path, table: str) -> list[Row]:
    rows: list[Row] = pq.read_table(_root(data) / cs.BY_NAME[table].file).to_pylist()
    return rows


def _manifest(data: Path) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads((_root(data) / cs.MANIFEST).read_text("utf-8"))
    return loaded


def _save_manifest(data: Path, manifest: dict[str, Any]) -> None:
    (_root(data) / cs.MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n", "utf-8")


def _write(data: Path, table: str, rows: list[Row]) -> None:
    """Rewrite one contract table under its schema; the manifest's row count follows."""
    spec = cs.BY_NAME[table]
    pq.write_table(pa.Table.from_pylist(rows, schema=spec.schema), _root(data) / spec.file)
    manifest = _manifest(data)
    manifest["row_counts"] = {**manifest["row_counts"], table: len(rows)}
    _save_manifest(data, manifest)


def _remove_table(data: Path, table: str) -> None:
    (_root(data) / cs.BY_NAME[table].file).unlink()
    manifest = _manifest(data)
    manifest["row_counts"].pop(table, None)
    _save_manifest(data, manifest)


@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("contract")
    write_contract(ChainConfig(), out)
    return out


@pytest.fixture(scope="module")
def cases(package_dir: Path) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads((package_dir / CASES_FILE).read_text("utf-8"))
    return loaded


@pytest.fixture(scope="module")
def data(package_dir: Path) -> Iterator[ContractData]:
    with ContractData(package_dir) as adapter:
        yield adapter


@pytest.fixture(scope="module")
def result(package_dir: Path) -> RunResult:
    return run_reference(package_dir)


@pytest.fixture(scope="module")
def engine_other(package_dir: Path, result: RunResult) -> list[Row]:
    """`reference.links.other_supply` rows of the whole package, as the engine builds them."""
    _package, con = open_contract(package_dir)
    try:
        rows: list[Row] = other_supply(con, result.events).to_pylist()
        return rows
    finally:
        con.close()


@pytest.fixture(scope="module")
def po_lines(package_dir: Path) -> list[Row]:
    return _read(package_dir, "po_lines")


@pytest.fixture(scope="module")
def delay_rows(package_dir: Path) -> list[Row]:
    return _read(package_dir, "delay_events")


@pytest.fixture(scope="module")
def stock_copy(package_dir: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A copy where one item's stock varies by day (base + offset) and has a second warehouse,
    so the latest-snapshot, latest-day and sum-over-warehouses rules are each visible."""
    data = tmp_path_factory.mktemp("stock") / "data"
    shutil.copytree(package_dir, data)
    rows = _read(data, "stock_projection")
    item = rows[0]["item"]
    varied = [
        {**r, "on_hand": STOCK_BASE + (r["day"] - r["snapshot_on"]).days}
        for r in rows
        if r["item"] == item
    ]
    other = [{**r, "warehouse": "2", "on_hand": STOCK_OTHER_WAREHOUSE} for r in varied]
    rest = [r for r in rows if r["item"] != item]
    _write(data, "stock_projection", varied + other + rest)  # the varied item stays first
    return data


@pytest.fixture
def copy(package_dir: Path, tmp_path: Path) -> Path:
    shutil.copytree(package_dir, tmp_path / "data")
    return tmp_path / "data"


# ---------------------------------------------------------------- helpers
def _key(row: Row) -> PoLineKey:
    return (row["a"], row["s"], row["n"], row["r"])


def _most_common(rows: list[Row], column: str) -> str:
    value, _count = Counter(r[column] for r in rows).most_common(1)[0]
    return str(value)


def _link_tuples(rows: list[Row]) -> set[tuple[Any, ...]]:
    return {tuple(r[c] for c, _ in LINK_COLUMNS) for r in rows}


def _expected_open(po: list[Row], item: str, as_of: date) -> list[PoLineKey]:
    kept = [
        r
        for r in po
        if r["item"] == item
        and r["d_order"] <= as_of
        and (r["d_received"] is None or r["d_received"] > as_of)
    ]
    return [_key(r) for r in sorted(kept, key=lambda r: (r["d_original"], *_key(r)))]


def _as_of_showing_every_rule(po: list[Row], item: str) -> date:
    """A date with lines ordered after it, received on or before it, and received after it."""
    rows = [r for r in po if r["item"] == item]
    candidates: list[date] = sorted({r["d_order"] for r in rows})
    for as_of in candidates:
        after = any(r["d_order"] > as_of for r in rows)
        received = any(r["d_received"] is not None and r["d_received"] <= as_of for r in rows)
        pending = any(r["d_received"] is not None and r["d_received"] > as_of for r in rows)
        if after and received and pending:
            return as_of
    pytest.fail("the synthetic package shows no as_of with every open-line rule")


def _received_line(po: list[Row]) -> Row:
    """A received line whose receipt is at least two days after the order."""
    for r in po:
        if r["d_received"] is not None and r["d_received"] - r["d_order"] >= 2 * DAY:
            return r
    pytest.fail("the synthetic package has no received line")


def _expected_stock(rows: list[Row], item: str, as_of: date) -> float | None:
    """The `ChainData.stock` rule on the parquet rows, in plain Python."""
    mine = [r for r in rows if r["item"] == item and r["snapshot_on"] <= as_of]
    if not mine:
        return None
    snapshot = max(r["snapshot_on"] for r in mine)
    days = [r for r in mine if r["snapshot_on"] == snapshot and r["day"] <= as_of]
    if not days:
        return None
    day = max(r["day"] for r in days)
    return float(sum(r["on_hand"] for r in days if r["day"] == day))


# ---------------------------------------------------------------- 1. package facts
def test_package_facts(data: ContractData, package_dir: Path) -> None:
    manifest = _manifest(package_dir)
    assert data.synthetic is True
    assert data.export_date == date.fromisoformat(manifest["export_date"])
    present = tuple(t.name for t in cs.TABLES if (_root(package_dir) / t.file).is_file())
    assert data.tables == present and "stock_projection" in data.tables
    # the app default: the reference constants, with the T2 margin from MARGIN_T2 (#7)
    assert data.config == APP_CFG
    cfg = EngineConfig(arrival="risk", horizon_days=90)
    with ContractData(package_dir, cfg) as adapter:
        assert adapter.config is cfg
    with open_data(package_dir) as adapter:
        assert adapter.config == APP_CFG


# ---------------------------------------------------------------- 2. engine parity
def test_events_equal_the_reference_run(data: ContractData, result: RunResult) -> None:
    events = data.events()
    assert events == result.events.to_pylist()
    ids = [e["event_id"] for e in events]
    assert ids == sorted(set(ids)) and len(ids) > 0


def test_links_equal_the_reference_run_per_event(data: ContractData, result: RunResult) -> None:
    reference = result.links.to_pylist()
    seen = 0
    for e in data.events():
        mine = data.links(e["event_id"])
        theirs = [r for r in reference if r["event_id"] == e["event_id"]]
        assert len(mine) == len(theirs)
        assert _link_tuples(mine) == _link_tuples(theirs)
        assert [r["event_id"] for r in mine] == [e["event_id"]] * len(mine)
        seen += len(mine)
    assert seen == result.links.num_rows


def test_other_supply_equals_the_reference_run_per_event(
    data: ContractData, engine_other: list[Row]
) -> None:
    seen = 0
    for e in data.events():
        theirs = [
            (r["arr"], float(r["qty"]))
            for r in engine_other
            if r["event_id"] == e["event_id"] and r["arr"] is not None
        ]
        assert data.other_supply(e["event_id"]) == theirs
        seen += len(theirs)
    assert seen == len([r for r in engine_other if r["arr"] is not None]) > 0


def test_event_returns_a_copy(data: ContractData) -> None:
    first = data.events()[0]
    event = data.event(first["event_id"])
    assert event == first
    event["item"] = "CHANGED"
    event["as_of"] = date(2031, 1, 1)
    again = data.event(first["event_id"])
    assert again == first and again is not event


def test_unknown_event_id(data: ContractData) -> None:
    unknown = max(e["event_id"] for e in data.events()) + 1
    assert data.event(unknown) is None
    assert data.links(unknown) == []
    assert data.other_supply(unknown) == []


# ---------------------------------------------------------------- 3. re-slip history
def test_reslip_history_has_one_row_per_delay_event(
    data: ContractData, delay_rows: list[Row]
) -> None:
    history = data.reslip_history()
    assert len(history) == len(delay_rows)
    expected = Counter((r["po_supplier"], r["new_date"], r["d_received"]) for r in delay_rows)
    assert Counter(history) == expected


def test_reslip_counts_only_receipts_before_as_of(
    data: ContractData, delay_rows: list[Row]
) -> None:
    history = data.reslip_history()
    supplier = _most_common(delay_rows, "po_supplier")
    received = sorted(
        r["d_received"] for r in delay_rows if r["po_supplier"] == supplier and r["d_received"]
    )
    assert len(received) >= 3
    as_of = received[len(received) // 2]  # a receipt date: rows received on it are not known

    def known(rows: list[Row], when: date) -> int:
        return len([r for r in rows if r["d_received"] is not None and r["d_received"] < when])

    mine = [r for r in delay_rows if r["po_supplier"] == supplier]
    slip = reslip(history, supplier, as_of)
    assert slip.supplier_n == known(mine, as_of) < len(mine)
    assert reslip(history, supplier, as_of + DAY).supplier_n == known(mine, as_of + DAY)
    assert known(mine, as_of + DAY) > known(mine, as_of)
    first = min(r["d_received"] for r in delay_rows if r["d_received"] is not None)
    none_known = reslip(history, supplier, first)
    assert none_known.supplier_n == 0 and none_known.all_p80 is None
    assert slip.all_p80 is not None and known(delay_rows, as_of) > 0


# ---------------------------------------------------------------- 4. delay events
def test_delay_events_of_an_email(
    data: ContractData, cases: dict[str, Any], delay_rows: list[Row]
) -> None:
    email_id = cases["fan_out"]["email_id"]
    rows = data.delay_events(email_id)
    expected = [r for r in delay_rows if r["email_id"] == email_id]
    assert len(rows) == len(expected) == len(cases["fan_out"]["components"])
    assert Counter(map(_key, rows)) == Counter(map(_key, expected))
    assert all(r["email_id"] == email_id for r in rows)
    assert set(rows[0]) == {c for c, _ in cs.DELAY_EVENTS.columns}
    assert data.delay_events("no-such-email") == []


def test_delay_events_as_of_guard(data: ContractData, cases: dict[str, Any]) -> None:
    email_id = cases["fan_out"]["email_id"]
    sent = data.delay_events(email_id)[0]["sent_date"]
    with pytest.raises(AsOfError):
        data.delay_events(email_id, as_of=sent - DAY)
    assert len(data.delay_events(email_id, as_of=sent)) == len(data.delay_events(email_id))
    assert len(data.delay_events(email_id, as_of=sent + DAY)) == len(data.delay_events(email_id))


def test_delay_events_code_normalisation(data: ContractData, cases: dict[str, Any]) -> None:
    email_id = cases["fan_out"]["email_id"]
    rows = data.delay_events(email_id)
    assert data.delay_events(f"  {email_id.lower()} ") == rows


# ---------------------------------------------------------------- 5. one PO line
def test_po_line_is_none_before_its_order_date(data: ContractData, po_lines: list[Row]) -> None:
    line = _received_line(po_lines)
    assert data.po_line(_key(line), line["d_order"] - DAY) is None
    found = data.po_line(_key(line), line["d_order"])
    assert found is not None and _key(found) == _key(line)
    assert data.po_line(("0000", "", "0", "0"), line["d_order"]) is None


def test_po_line_blanks_the_receipt_until_it_is_known(
    data: ContractData, po_lines: list[Row]
) -> None:
    line = _received_line(po_lines)
    as_of = line["d_received"] - DAY
    found = data.po_line(_key(line), as_of)
    assert found is not None
    assert all(found[c] is None for c in RECEIPT_COLUMNS if c != "received")
    assert found["received"] is False and found["closed_flag"] is None
    assert found["qty"] == line["qty"] and found["d_original"] == line["d_original"]


def test_po_line_keeps_the_receipt_once_known(data: ContractData, po_lines: list[Row]) -> None:
    line = _received_line(po_lines)
    found = data.po_line(_key(line), line["d_received"] + DAY)
    assert found is not None
    assert all(found[c] == line[c] for c in RECEIPT_COLUMNS)
    assert found["received"] is True and found["d_received"] == line["d_received"]
    on_the_day = data.po_line(_key(line), line["d_received"])
    assert on_the_day is not None and on_the_day["d_received"] == line["d_received"]


def test_po_line_never_serves_final_value_dates(data: ContractData, po_lines: list[Row]) -> None:
    line = _received_line(po_lines)
    served = {c for c, _ in cs.PO_LINES.columns} - set(FINAL_DATE_COLUMNS)
    for as_of in (line["d_order"], line["d_received"] - DAY, line["d_received"] + DAY):
        found = data.po_line(_key(line), as_of)
        assert found is not None and set(found) == served
        assert not any(c in found for c in FINAL_DATE_COLUMNS)
    assert FINAL_DATE_COLUMNS == ("d_due", "date_changed", "date_pushed_out", "days_moved")


def test_po_line_key_is_normalised(data: ContractData, po_lines: list[Row]) -> None:
    line = _received_line(po_lines)
    a, s, n, r = _key(line)
    padded: PoLineKey = (f" {a.lower()} ", f" {s} ", f"{n.lower()}  ", f"  {r}")
    assert data.po_line(padded, line["d_order"]) == data.po_line(_key(line), line["d_order"])


# ---------------------------------------------------------------- 6. open PO lines
def test_open_po_lines_follow_the_as_of_rules(data: ContractData, po_lines: list[Row]) -> None:
    item = _most_common(po_lines, "item")
    as_of = _as_of_showing_every_rule(po_lines, item)
    rows = data.open_po_lines(item, as_of)
    expected = _expected_open(po_lines, item, as_of)
    assert [_key(r) for r in rows] == expected and len(expected) > 0
    assert [r["d_original"] for r in rows] == sorted(r["d_original"] for r in rows)
    assert all(r["d_order"] <= as_of for r in rows)
    assert all(r["d_received"] is None and r["received"] is False for r in rows)
    assert len(rows) < len([r for r in po_lines if r["item"] == item])
    assert data.open_po_lines(f" {item.lower()} ", as_of) == rows


def test_open_po_lines_equal_the_engine_other_supply_plus_the_delayed_line(
    data: ContractData,
) -> None:
    event = next(e for e in data.events() if len(data.other_supply(e["event_id"])) >= 2)
    rows = data.open_po_lines(event["item"], event["as_of"])
    own = [r for r in rows if _key(r) == _key(event)]
    assert len(own) == 1, "the delayed line is open at its email date"
    others = sorted((r["d_original"], r["qty"]) for r in rows if _key(r) != _key(event))
    assert others == sorted(data.other_supply(event["event_id"]))


# ---------------------------------------------------------------- 7. find PO lines
def test_find_po_lines_with_and_without_item(data: ContractData, po_lines: list[Row]) -> None:
    order_n = _most_common(po_lines, "n")
    lines = [r for r in po_lines if r["n"] == order_n]
    assert len(lines) >= 2
    as_of = max(r["d_order"] for r in lines)
    found = data.find_po_lines(order_n, None, as_of)
    assert Counter(map(_key, found)) == Counter(map(_key, lines))
    assert [_key(r) for r in found] == sorted(_key(r) for r in lines)
    item = lines[0]["item"]
    with_item = data.find_po_lines(f" {order_n} ", item.lower(), as_of)
    assert [_key(r) for r in with_item] == sorted(_key(r) for r in lines if r["item"] == item)
    assert 0 < len(with_item) <= len(found)
    assert data.find_po_lines(order_n, "NO-SUCH-ITEM", as_of) == []


def test_find_po_lines_respects_the_order_date(data: ContractData, po_lines: list[Row]) -> None:
    line = _received_line(po_lines)
    assert data.find_po_lines(line["n"], line["item"], line["d_order"] - DAY) == []
    found = data.find_po_lines(line["n"], line["item"], line["d_received"] - DAY)
    assert [_key(r) for r in found] == [_key(line)]
    assert found[0]["d_received"] is None and not any(c in found[0] for c in FINAL_DATE_COLUMNS)


# ---------------------------------------------------------------- 8. received lines
def _received_of(po: list[Row], supplier: str, as_of: date) -> list[tuple[date, date]]:
    rows = [
        r
        for r in po
        if r["supplier"] == supplier and r["d_received"] is not None and r["d_received"] < as_of
    ]
    return [
        (r["d_original"], r["d_received"])
        for r in sorted(rows, key=lambda r: (r["d_received"], r["d_original"]))
    ]


def test_received_lines_strictly_before_as_of(data: ContractData, po_lines: list[Row]) -> None:
    supplier = _most_common(po_lines, "supplier")
    received = sorted(
        r["d_received"] for r in po_lines if r["supplier"] == supplier and r["d_received"]
    )
    as_of = received[len(received) // 2]
    rows = data.received_lines(supplier, as_of)
    assert rows == _received_of(po_lines, supplier, as_of)
    assert as_of not in {d_received for _, d_received in rows}
    assert as_of in {d_received for _, d_received in data.received_lines(supplier, as_of + DAY)}
    assert data.received_lines(f" {supplier} ", as_of) == rows


def test_received_lines_grow_to_the_export_date(data: ContractData, po_lines: list[Row]) -> None:
    supplier = _most_common(po_lines, "supplier")
    export = data.export_date
    counts = [len(data.received_lines(supplier, export - timedelta(days=d))) for d in (300, 150, 0)]
    assert counts == sorted(counts) and counts[0] < counts[-1]
    everything = len([r for r in po_lines if r["supplier"] == supplier and r["d_received"]])
    assert len(data.received_lines(supplier, export + DAY)) == everything > 0
    assert data.received_lines("00000000", export) == []


# ---------------------------------------------------------------- 9. stock
def test_stock_uses_the_latest_snapshot_and_day(stock_copy: Path) -> None:
    rows = _read(stock_copy, "stock_projection")
    item = rows[0]["item"]
    snapshots = sorted({r["snapshot_on"] for r in rows if r["item"] == item})
    assert len(snapshots) >= 3
    probes = [
        snapshots[1] - DAY,  # the last day before a snapshot: still the earlier snapshot
        snapshots[1],  # the snapshot day: offset 0
        snapshots[1] + timedelta(days=5),  # inside the snapshot: offset 5
        snapshots[-1] + timedelta(days=400),  # past the horizon: the snapshot's last day
    ]
    with ContractData(stock_copy) as adapter:
        values = [adapter.stock(item, as_of) for as_of in probes]
        assert values == [_expected_stock(rows, item, as_of) for as_of in probes]
        assert values[1] == STOCK_BASE + STOCK_OTHER_WAREHOUSE
        assert values[2] == STOCK_BASE + 5 + STOCK_OTHER_WAREHOUSE
        assert values[0] is not None and values[0] > values[2]
        assert values[3] is not None and values[3] > values[2]
        assert adapter.stock(f" {item.lower()} ", probes[2]) == values[2]
        assert adapter.stock(item, snapshots[0] - DAY) is None


def test_stock_is_none_when_unknown(
    data: ContractData, cases: dict[str, Any], package_dir: Path
) -> None:
    rows = _read(package_dir, "stock_projection")
    first = min(r["snapshot_on"] for r in rows)
    known_item = rows[0]["item"]
    unknown_item = cases["stock_unknown"]["item"]
    assert unknown_item not in {r["item"] for r in rows}
    assert data.stock(unknown_item, data.export_date) is None
    assert data.stock(known_item, first - DAY) is None
    assert data.stock(known_item, first) == _expected_stock(rows, known_item, first)
    assert data.stock(known_item, first) is not None
    assert data.stock("NO-SUCH-ITEM", data.export_date) is None


def test_stock_is_none_without_the_table(copy: Path) -> None:
    _remove_table(copy, "stock_projection")
    rows = _read(copy, "po_lines")
    with ContractData(copy) as adapter:
        assert "stock_projection" not in adapter.tables
        assert adapter.stock(rows[0]["item"], adapter.export_date) is None
        assert len(adapter.events()) > 0  # the rest of the package still reads


# ---------------------------------------------------------------- 10. risk scores
def test_risk_scores_empty_without_the_table(copy: Path) -> None:
    """The table is optional (contract B6); a package without it scores nothing. Its content,
    once the generator writes it, is another test's job."""
    if (_root(copy) / cs.BY_NAME["risk_scores"].file).is_file():
        _remove_table(copy, "risk_scores")
    with ContractData(copy) as adapter:
        assert "risk_scores" not in adapter.tables
        assert adapter.risk_scores(adapter.export_date) == []
        assert adapter.risk_scores(adapter.export_date, "v2_final_in_sample") == []


# ---------------------------------------------------------------- 11. context manager
def test_context_manager_closes_the_connection(package_dir: Path, po_lines: list[Row]) -> None:
    with ContractData(package_dir) as adapter:
        assert adapter.po_line(_key(po_lines[0]), po_lines[0]["d_order"]) is not None
    with pytest.raises(DuckDBError):
        adapter.po_line(_key(po_lines[0]), po_lines[0]["d_order"])
    with pytest.raises(DuckDBError):
        adapter.events()


# ---------------------------------------------------------------- 12. determinism
def test_two_adapters_agree(package_dir: Path, data: ContractData) -> None:
    with ContractData(package_dir) as again:
        assert again.events() == data.events()
        assert again.reslip_history() == data.reslip_history()
        for e in data.events()[:5]:
            assert again.links(e["event_id"]) == data.links(e["event_id"])
            assert again.other_supply(e["event_id"]) == data.other_supply(e["event_id"])
