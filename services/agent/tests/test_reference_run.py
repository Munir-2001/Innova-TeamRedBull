"""Whole-package run of the reference engine (`reference.run`) on the synthetic package.

End to end: shapes, invariants, determinism, announced vs risk arrival, final-value dates never
read, nothing after as_of read, the CLI commands, and the invariant gate. Assertions are on
counts, keys and dates; the report is checked for the absence of codes and accounts.
"""

import json
import shutil
from collections.abc import Callable, Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
import pytest

from innova_agent import cli
from innova_agent.contract import schema as cs
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import CASES_FILE, write_contract
from innova_agent.reference import run as run_module
from innova_agent.reference.invariants import CHECKS, InvariantError, check_invariants
from innova_agent.reference.run import (
    IMPACT_FILES,
    OUTPUT_FILES,
    REPORT_FILE,
    RunResult,
    run_reference,
)
from innova_agent.reference.schema import (
    EVENT_COLUMNS,
    IMPACT_EVENT_COLUMNS,
    IMPACT_LINK_COLUMNS,
    LINK_COLUMNS,
    PROPOSALS,
    EngineConfig,
    arrow_schema,
)

Row = dict[str, Any]
LINK_KEY = ("event_id", "level", "demand_source", "pa", "ps", "pn", "ca", "cn", "cr")
DATE_SHIFT = timedelta(days=97)
FAR_DATE = date(2031, 1, 1)
INT_SHIFT = 1000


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
def result(package_dir: Path) -> RunResult:
    return run_reference(package_dir)


@pytest.fixture
def copy(package_dir: Path, tmp_path: Path) -> Iterator[Path]:
    shutil.copytree(package_dir, tmp_path / "data")
    yield tmp_path / "data"


def _root(data: Path) -> Path:
    return data / cs.CONTRACT_DIR


def _rewrite(data: Path, table: str, change: Callable[[pa.Table], pa.Table]) -> int:
    """Rewrite one contract table in place, keeping its schema; returns the new row count."""
    path = _root(data) / cs.BY_NAME[table].file
    table_in = pq.read_table(path)
    table_out = change(table_in)
    assert table_out.schema == table_in.schema
    pq.write_table(table_out, path)
    return int(table_out.num_rows)


def _set_manifest_counts(data: Path, counts: dict[str, int]) -> None:
    path = _root(data) / cs.MANIFEST
    manifest = json.loads(path.read_text("utf-8"))
    manifest["row_counts"] = {**manifest["row_counts"], **counts}
    path.write_text(json.dumps(manifest), encoding="utf-8")


def _impact_events_of(result: RunResult, email_id: str) -> list[Row]:
    ids = {e["event_id"] for e in result.events.to_pylist() if e["email_id"] == email_id}
    assert ids, "the synthetic package has no event for this case"
    return [e for e in result.impact_events.to_pylist() if e["event_id"] in ids]


def _link_key(row: Row) -> tuple[Any, ...]:
    return tuple(row[k] for k in LINK_KEY)


# ---------------------------------------------------------------- end to end
def test_end_to_end_shapes_and_invariants(result: RunResult) -> None:
    assert result.events.schema == arrow_schema(EVENT_COLUMNS)
    assert result.links.schema == arrow_schema(LINK_COLUMNS)
    assert result.impact_links.schema == arrow_schema(IMPACT_LINK_COLUMNS)
    assert result.impact_events.schema == arrow_schema(IMPACT_EVENT_COLUMNS)
    assert result.out_dir is None
    assert result.impact_events.num_rows == result.events.num_rows
    ids = result.impact_events.column("event_id").to_pylist()
    assert ids == sorted(set(ids)) == result.events.column("event_id").to_pylist()
    assert {e["proposal"] for e in result.impact_events.to_pylist()} <= set(PROPOSALS)
    assert (
        check_invariants(result.events, result.links, result.impact_links, result.impact_events)
        == []
    )


def test_checks_and_backtest_lists(result: RunResult) -> None:
    checks = dict(result.checks)
    assert checks["events"] == result.events.num_rows
    assert checks["links rows / events with any link"][0] == result.links.num_rows
    names = [name for name, _ in result.backtest]
    assert len(names) == 8 and names[0].startswith("events / with any demand hit")
    assert names[1] == "proposals" and names[-1].endswith("TP, FP, FN, TN")
    backtest = dict(result.backtest)
    events = result.impact_events.to_pylist()
    assert backtest[names[0]] == (
        len(events),
        len([e for e in events if e["demands_hit"] > 0]),
        len([e for e in events if e["customer_lines_hit"] > 0]),
    )
    assert sum(n for _, n in backtest["proposals"]) == len(events)
    tp, fp, fn, tn = backtest[names[6]]
    assert tp + fp + fn + tn <= len(events) and tp + fp + fn + tn > 0


def test_fan_out_hurts_customers(result: RunResult, cases: dict[str, Any]) -> None:
    events = _impact_events_of(result, cases["fan_out"]["email_id"])
    assert len(events) == len(cases["fan_out"]["components"])
    for e in events:
        assert e["demands_hit"] > 0 and e["customer_lines_hit"] > 0
        assert e["proposal"] in ("chase_and_reconfirm_customers", "ask_partial")
        assert e["priority"] > 0 and e["worst_slack"] < 0 and e["earliest_due_hit"] is not None


@pytest.mark.parametrize("case", ["on_time_confirmation", "anticipation"])
def test_events_without_a_delay_are_accepted(
    result: RunResult, cases: dict[str, Any], case: str
) -> None:
    for e in _impact_events_of(result, cases[case]["email_id"]):
        assert e["proposal"] == "accept" and e["demands_hit"] == 0 and e["max_delay_days"] == 0


@pytest.mark.parametrize("case", ["two_pos_one_item", "stock_unknown", "partial_split"])
def test_named_cases_have_an_event_with_a_known_proposal(
    result: RunResult, cases: dict[str, Any], case: str
) -> None:
    events = _impact_events_of(result, cases[case]["email_id"])
    assert len(events) == 1 and events[0]["proposal"] in PROPOSALS
    assert events[0]["item"] == cases[case]["item"]


def test_determinism(package_dir: Path, result: RunResult) -> None:
    again = run_reference(package_dir)
    for name in ("events", "links", "impact_links", "impact_events"):
        assert getattr(again, name).equals(getattr(result, name))
    assert again.checks == result.checks and again.backtest == result.backtest


# ---------------------------------------------------------------- arrival mode
def test_risk_mode_never_covers_earlier_than_announced(
    package_dir: Path, result: RunResult
) -> None:
    risk = run_reference(package_dir, EngineConfig(arrival="risk"))
    announced_links = {_link_key(r): r for r in result.impact_links.to_pylist()}
    risk_links = {_link_key(r): r for r in risk.impact_links.to_pylist()}
    assert risk_links.keys() == announced_links.keys()
    for key, r in risk_links.items():
        a = announced_links[key]
        assert r["cover_base"] == a["cover_base"]
        if a["cover_new"] is None:
            assert r["cover_new"] is None
        elif r["cover_new"] is not None:
            assert r["cover_new"] >= a["cover_new"]
        assert r["delay_days"] >= a["delay_days"]
    announced_events = {e["event_id"]: e for e in result.impact_events.to_pylist()}
    for e in risk.impact_events.to_pylist():
        assert e["max_delay_days"] >= announced_events[e["event_id"]]["max_delay_days"]
    assert risk.impact_links.num_rows == result.impact_links.num_rows


# ---------------------------------------------------------------- final-value dates
def _scramble(value: Any) -> Any:
    """A different value of the same type (None stays None)."""
    if value is None:
        return None
    if isinstance(value, bool):
        return not value
    if isinstance(value, date):
        return value + DATE_SHIFT
    if isinstance(value, int):
        return value + INT_SHIFT
    raise TypeError(type(value).__name__)


def _scramble_columns(
    table: pa.Table, columns: tuple[str, ...], where: Callable[[Row], bool] = lambda _r: True
) -> pa.Table:
    rows = table.to_pylist()
    out = [{**r, **{c: _scramble(r[c]) for c in columns}} if where(r) else r for r in rows]
    return pa.Table.from_pylist(out, schema=table.schema)


def _final_columns(
    table: str, prefixes: tuple[str, ...], exact: tuple[str, ...]
) -> tuple[str, ...]:
    names = [c for c, _ in cs.BY_NAME[table].columns]
    return tuple(c for c in names if c in exact or c.startswith(prefixes))


def test_final_value_dates_are_never_read(copy: Path, result: RunResult) -> None:
    """Every end-state field of the four order tables is overwritten; the engine's outputs do not
    move. `need_date_final` and `d_confirmed` are reported in `links` as they are (final values
    carried for the backtest / display), so they are left out of the comparison."""
    export_date = date.fromisoformat(
        json.loads((_root(copy) / cs.MANIFEST).read_text("utf-8"))["export_date"]
    )
    po_cols = _final_columns(
        "po_lines",
        ("late_", "days_late_"),
        ("d_due", "date_changed", "date_pushed_out", "days_moved"),
    )
    prod_cols = _final_columns(
        "production_orders",
        ("days_late_",),
        ("d_due", "d_plan_end", "date_changed", "late_vs_original"),
    )
    cust_cols = _final_columns(
        "customer_lines", ("late_", "days_late_"), ("d_due", "date_changed", "date_pushed_out")
    )
    assert len(po_cols) >= 8 and len(prod_cols) >= 6 and len(cust_cols) >= 8
    _rewrite(copy, "po_lines", lambda t: _scramble_columns(t, po_cols))
    _rewrite(copy, "production_orders", lambda t: _scramble_columns(t, prod_cols))
    _rewrite(
        copy,
        "production_components",
        lambda t: t.set_column(
            t.schema.get_field_index("d_needed"),
            "d_needed",
            pa.array([FAR_DATE] * t.num_rows, type=pa.date32()),
        ),
    )

    def unshipped(r: Row) -> bool:
        return r["d_shipped"] is None or r["d_shipped"] > export_date

    _rewrite(
        copy,
        "customer_lines",
        lambda t: _scramble_columns(_scramble_columns(t, cust_cols), ("d_confirmed",), unshipped),
    )

    changed = run_reference(copy)

    assert changed.impact_links.equals(result.impact_links)
    assert changed.impact_events.equals(result.impact_events)
    assert changed.events.equals(result.events)
    reported = ["need_date_final", "d_confirmed"]
    assert changed.links.drop_columns(reported).equals(result.links.drop_columns(reported))
    assert not changed.links["need_date_final"].equals(result.links["need_date_final"])


# ---------------------------------------------------------------- as_of guard
def _cutoff(result: RunResult) -> date:
    return max(result.events.column("as_of").to_pylist()) + timedelta(days=1)


def _drop_rows(data: Path, table: str, keep: Callable[[Row], bool]) -> int:
    """Remove the rows `keep` rejects; returns how many were removed (manifest updated)."""
    before = pq.read_metadata(_root(data) / cs.BY_NAME[table].file).num_rows
    after = _rewrite(
        data,
        table,
        lambda t: pa.Table.from_pylist([r for r in t.to_pylist() if keep(r)], schema=t.schema),
    )
    _set_manifest_counts(data, {table: after})
    return before - after


def _by_source(table: pa.Table, source: str) -> pa.Table:
    return table.filter(pc.equal(table["demand_source"], source))


def test_rows_after_the_last_as_of_are_never_read(copy: Path, result: RunResult) -> None:
    """PO lines and customer lines ordered, and pegging exported, after the latest as_of (+1 day)
    are removed from a copy: the outputs do not move. The generator has such rows, so this
    proves the engine ignores them."""
    cutoff = _cutoff(result)
    removed = _drop_rows(copy, "po_lines", lambda r: r["d_order"] <= cutoff)
    removed += _drop_rows(copy, "customer_lines", lambda r: r["d_order"] <= cutoff)
    removed += _drop_rows(
        copy, "mrp_pegging", lambda r: date.fromisoformat(str(r["EXPDATE"])[:10]) <= cutoff
    )
    assert removed > 0, "the synthetic package should have rows after the last as_of"

    changed = run_reference(copy)

    assert changed.events.equals(result.events)
    assert changed.links.equals(result.links)
    assert changed.impact_links.equals(result.impact_links)
    assert changed.impact_events.equals(result.impact_events)


def test_production_orders_after_the_last_as_of_only_move_the_bom_lead_time(
    copy: Path, result: RunResult
) -> None:
    """Production orders released after the latest as_of (+1 day), with their components, are
    removed from a copy. As-built demand does not move. BOM demand keeps its rows and customer
    lines; only its need date may move, because the reference's median production lead time
    (`prodlt`) is taken over every production order, released after as_of or not (the hindsight
    listed in docs/phase0-plan.md, kept for parity)."""
    cutoff = _cutoff(result)
    kept: set[tuple[str, str, str]] = set()

    def keep_order(r: Row) -> bool:
        if r["d_order"] <= cutoff:
            kept.add((r["a"], r["s"], r["n"]))
            return True
        return False

    removed = _drop_rows(copy, "production_orders", keep_order)
    _drop_rows(copy, "production_components", lambda r: (r["a"], r["s"], r["n"]) in kept)
    assert removed > 0, "the synthetic package should have production orders after the last as_of"

    changed = run_reference(copy)

    assert changed.events.equals(result.events)
    assert _by_source(changed.links, "as_built").equals(_by_source(result.links, "as_built"))
    lead_time_columns = ["need_date", "need_before_new_date"]
    assert (
        _by_source(changed.links, "bom")
        .drop_columns(lead_time_columns)
        .equals(_by_source(result.links, "bom").drop_columns(lead_time_columns))
    )
    assert changed.impact_links.num_rows == result.impact_links.num_rows
    assert changed.impact_events["demands"].equals(result.impact_events["demands"])
    assert changed.impact_events["event_id"].equals(result.impact_events["event_id"])


# ---------------------------------------------------------------- CLI
def test_cli_impact_run_and_compare(
    package_dir: Path, cases: dict[str, Any], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "out"
    assert cli.main(["impact-run", "--data-dir", str(package_dir), "--out", str(out)]) == 0
    printed = capsys.readouterr().out
    assert printed.rstrip().endswith(f"wrote {out}")
    assert "events: " in printed and "proposals: " in printed
    for file in OUTPUT_FILES.values():
        assert (out / file).is_file()
    for name, file in OUTPUT_FILES.items():
        assert pq.read_metadata(out / file).num_rows > 0, name

    report = (out / REPORT_FILE).read_text("utf-8")
    assert "arrival mode: announced" in report and "contract version: 3 (synthetic)" in report
    assert "| impact_events |" in report and "## Backtest" in report
    assert cases["fan_out"]["components"][0] not in report
    customers = pq.read_table(_root(package_dir) / cs.CUSTOMER_LINES.file).column("customer")
    accounts = {str(c) for c in customers.to_pylist() if c}
    assert accounts and all(account not in report for account in accounts)
    assert all(account not in printed for account in accounts)

    assert cli.main(["impact-compare", "--ours", str(out), "--reference", str(out)]) == 0
    assert capsys.readouterr().out.rstrip().endswith("Verdict: PARITY")

    other = tmp_path / "other"
    shutil.copytree(out, other)
    events = pq.read_table(other / OUTPUT_FILES["impact_events"])
    rows = events.to_pylist()
    rows[0] = {**rows[0], "proposal": "chase" if rows[0]["proposal"] != "chase" else "accept"}
    pq.write_table(
        pa.Table.from_pylist(rows, schema=events.schema), other / "impact_events.parquet"
    )
    assert cli.main(["impact-compare", "--ours", str(out), "--reference", str(other)]) == 0
    compared = capsys.readouterr().out
    assert compared.rstrip().endswith("Verdict: DIFFERENCES")
    assert "- agree: " in compared and ", differ: 1" in compared


def test_cli_impact_run_risk_mode_writes_its_mode(package_dir: Path, tmp_path: Path) -> None:
    out = tmp_path / "risk"
    args = ["impact-run", "--data-dir", str(package_dir), "--out", str(out), "--arrival", "risk"]
    assert cli.main(args) == 0
    report = (out / REPORT_FILE).read_text("utf-8")
    assert "arrival mode: risk" in report
    assert "## Invariants" in report and f"all {len(CHECKS)} passed" in report


def test_cli_aggregates_only_writes_the_two_impact_files_and_the_report(
    package_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "agg"
    args = ["impact-run", "--data-dir", str(package_dir), "--out", str(out), "--aggregates-only"]
    assert cli.main(args) == 0
    assert capsys.readouterr().out.rstrip().endswith(f"wrote {out}")
    assert sorted(p.name for p in out.iterdir()) == sorted(
        [OUTPUT_FILES[name] for name in IMPACT_FILES] + [REPORT_FILE]
    )
    assert cli.main(["impact-compare", "--ours", str(out), "--reference", str(out)]) == 0
    assert capsys.readouterr().out.rstrip().endswith("Verdict: PARITY")


def test_cli_notes_real_rows_when_the_package_is_not_synthetic(
    copy: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A copy of the synthetic package flagged `synthetic: false` (no real data involved)."""
    path = _root(copy) / cs.MANIFEST
    manifest = json.loads(path.read_text("utf-8"))
    path.write_text(json.dumps({**manifest, "synthetic": False}), encoding="utf-8")
    out = tmp_path / "real"
    assert cli.main(["impact-run", "--data-dir", str(copy), "--out", str(out)]) == 0
    printed = capsys.readouterr().out
    assert f"note: {out} holds real rows" in printed and "share only report.md" in printed
    assert "contract version: 3 (real)" in (out / REPORT_FILE).read_text("utf-8")


def test_cli_refuses_an_out_dir_inside_the_data_dir(
    package_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for out in (package_dir, package_dir / "out", package_dir / "contract" / "x"):
        before = sorted(package_dir.rglob("*"))
        code = cli.main(["impact-run", "--data-dir", str(package_dir), "--out", str(out)])
        assert code == 1 and "impact run refused" in capsys.readouterr().err
        assert sorted(package_dir.rglob("*")) == before  # nothing written under the data dir


def test_cli_reports_a_broken_package(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    data = tmp_path / "data"
    data.mkdir()
    code = cli.main(["impact-run", "--data-dir", str(data), "--out", str(tmp_path / "o")])
    assert code == 1 and "impact run failed" in capsys.readouterr().err
    code = cli.main(["impact-compare", "--ours", str(tmp_path / "a"), "--reference", str(tmp_path)])
    assert code == 1 and "impact compare failed" in capsys.readouterr().err


def test_cli_withholds_table_error_details(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A folder with unreadable parquet files: the error line names the class, never the text."""
    for side in ("a", "b"):
        folder = tmp_path / side
        folder.mkdir()
        for name in ("impact_links", "impact_events"):
            (folder / f"{name}.parquet").write_text("SECRET-VALUE-123", encoding="utf-8")
    code = cli.main(
        ["impact-compare", "--ours", str(tmp_path / "a"), "--reference", str(tmp_path / "b")]
    )
    err = capsys.readouterr().err
    assert code == 1 and "impact compare failed" in err and "details withheld" in err
    assert "SECRET-VALUE-123" not in err and len(err.splitlines()) == 1


# ---------------------------------------------------------------- invariant gate
def test_run_raises_when_an_invariant_breaks(
    package_dir: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    real = run_module.impact_event

    def broken(*args: Any, **kwargs: Any) -> tuple[list[Row], Row]:
        links, event = real(*args, **kwargs)
        return links, {**event, "short_qty": -1.0}

    monkeypatch.setattr(run_module, "impact_event", broken)
    out = tmp_path / "broken"
    with pytest.raises(InvariantError) as excinfo:
        run_reference(package_dir, out_dir=out)
    problems = excinfo.value.problems
    assert any(p.startswith("short_qty_negative") for p in problems)

    # the outputs and the report are written before the gate, so the run can be inspected
    for file in OUTPUT_FILES.values():
        assert (out / file).is_file()
    report = (out / REPORT_FILE).read_text("utf-8")
    assert "## Invariants" in report and "all " not in report.split("## Invariants")[1]
    for problem in problems:
        assert f"- {problem}" in report


def test_cli_prints_broken_invariants_and_keeps_the_files(
    package_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    real = run_module.impact_event

    def broken(*args: Any, **kwargs: Any) -> tuple[list[Row], Row]:
        links, event = real(*args, **kwargs)
        return links, {**event, "short_qty": -1.0}

    monkeypatch.setattr(run_module, "impact_event", broken)
    out = tmp_path / "broken"
    assert cli.main(["impact-run", "--data-dir", str(package_dir), "--out", str(out)]) == 1
    err = capsys.readouterr().err
    assert "invariants broken" in err and "short_qty_negative" in err and str(out) in err
    assert (out / REPORT_FILE).is_file() and (out / OUTPUT_FILES["impact_events"]).is_file()
