"""`reference.margin`: the customer margin minus T2 (post-parity, #7), on hand-built rows and on
the whole synthetic package (MARGIN_T2=off is the reference slack exactly)."""

from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from steps.pipeline.impact_event import impact_event
from steps.s07_customer_orders.margin import (
    NO_TERMS,
    MarginTerms,
    TimeTerm,
    apply_t2,
    produced_item,
    t2_for,
)
from steps.shared.contract import schema as cs
from steps.shared.engine.invariants import check_invariants
from steps.shared.engine.run import run_reference
from steps.shared.engine.schema import IMPACT_LINK_COLUMNS, EngineConfig, MarginT2
from tests.test_reference_impact import ev, link

D = date
TERMS = MarginTerms(
    family_of={"UNIT-1": "HP", "UNIT-2": "CH", "UNIT-3": "ZZ", "SUB-1": "KT"},
    terms={"HP": TimeTerm(2.0, 8.0), "CH": TimeTerm(10.5, 30.0)},
)


@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("contract")
    write_contract(ChainConfig(), out)
    return out


def cfg(mode: MarginT2) -> EngineConfig:
    return EngineConfig(margin_t2=mode)


# ---- t2_for / produced_item / apply_t2 ----------------------------------------------------------


@pytest.mark.parametrize(
    ("item", "mode", "expected"),
    [
        ("UNIT-1", "median", (2, "median")),
        ("UNIT-1", "p80", (8, "p80")),
        ("UNIT-1", "off", (0, "none")),
        ("UNIT-2", "median", (11, "median")),  # 10.5 rounds up: the cautious side
        ("UNIT-2", "p80", (30, "p80")),
        ("UNIT-3", "median", (0, "none")),  # family without a time_terms row
        ("SUB-1", "p80", (0, "none")),  # same
        ("UNKNOWN", "median", (0, "none")),  # item without a family
        (None, "median", (0, "none")),
    ],
)
def test_t2_for(item: str | None, mode: MarginT2, expected: tuple[int, str]) -> None:
    assert t2_for(item, mode, TERMS) == expected


def test_t2_for_without_terms_is_zero() -> None:
    assert t2_for("UNIT-1", "median", NO_TERMS) == (0, "none")


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        ({"demand_source": "as_built", "prod_item": " unit-1 ", "customer_item": "X"}, "UNIT-1"),
        ({"demand_source": "bom", "prod_item": None, "customer_item": "unit-2"}, "UNIT-2"),
        ({"demand_source": "as_built", "prod_item": None}, None),
        ({"demand_source": "bom", "customer_item": "  "}, None),
    ],
)
def test_produced_item(row: dict[str, Any], expected: str | None) -> None:
    assert produced_item(row) == expected


@pytest.mark.parametrize(
    ("slack", "mode", "expected"),
    [
        (5, "off", (5, 0, "none")),
        (5, "median", (3, 2, "median")),
        (5, "p80", (-3, 8, "p80")),
        (None, "median", (None, 0, "none")),  # no customer slack: no T2 either
        (-1, "median", (-3, 2, "median")),
    ],
)
def test_apply_t2(slack: int | None, mode: MarginT2, expected: tuple[Any, ...]) -> None:
    row = {"demand_source": "as_built", "prod_item": "UNIT-1"}
    assert apply_t2(slack, row, mode, TERMS) == expected


# ---- impact_event: margin with and without T2 -------------------------------------------------


def _one(mode: MarginT2, terms: MarginTerms = TERMS, **over: Any) -> tuple[dict[str, Any], dict]:
    """One level-1 as-built demand of UNIT-1 (family HP), late by the delay: planned end 26 Jan,
    customer due 1 Feb; the delayed line arrives 28 Jan (need 25 Jan) -> 3 days late."""
    links = [link(**{"prod_item": "UNIT-1", **over})]
    out_links, out_event = impact_event(
        ev(new_date=D(2026, 1, 28)), links, [], cfg(mode), None, terms
    )
    return out_links[0], out_event


@pytest.mark.parametrize(
    ("mode", "slack", "t2", "source"),
    [
        ("off", 3.0, 0, "none"),  # due 1 Feb - new completion 29 Jan = the reference slack
        ("median", 1.0, 2, "median"),
        ("p80", -5.0, 8, "p80"),
    ],
)
def test_as_built_margin(mode: MarginT2, slack: float, t2: int, source: str) -> None:
    row, _ = _one(mode)
    assert row["new_completion"] == D(2026, 1, 29)
    assert (row["customer_slack"], row["t2_days"], row["t2_source"]) == (slack, t2, source)


def test_p80_turns_a_held_customer_late_and_the_proposal_follows() -> None:
    _, off_event = _one("off")
    _, p80_event = _one("p80")
    assert off_event["customer_lines_hit"] == 0
    assert off_event["proposal"] == "chase"
    assert p80_event["customer_lines_hit"] == 1
    assert p80_event["worst_slack"] == -5
    assert p80_event["proposal"] in ("ask_partial", "chase_and_reconfirm_customers")
    assert p80_event["priority"] > off_event["priority"]


def test_missing_family_falls_back_to_the_reference_slack() -> None:
    row, _ = _one("p80", prod_item="NO-FAMILY")
    assert (row["customer_slack"], row["t2_days"], row["t2_source"]) == (3.0, 0, "none")
    row, _ = _one("p80", terms=NO_TERMS)  # no time_terms table at all
    assert (row["customer_slack"], row["t2_days"], row["t2_source"]) == (3.0, 0, "none")


def test_bom_margin_is_minus_delay_minus_t2() -> None:
    bom = link(
        demand_source="bom",
        customer_link_source="bom",
        customer_item="UNIT-2",
        pa=None, ps=None, pn=None, pr=None, prod_code=None, prod_item=None,
        d_plan_start=None, d_plan_end=None, need_date=D(2026, 1, 25),
    )  # fmt: skip
    for mode, slack, t2 in (("off", -3.0, 0), ("median", -14.0, 11), ("p80", -33.0, 30)):
        rows, _ = impact_event(ev(new_date=D(2026, 1, 28)), [bom], [], cfg(mode), None, TERMS)
        assert rows[0]["delay_days"] == 3
        assert (rows[0]["customer_slack"], rows[0]["t2_days"]) == (slack, t2)


def test_no_customer_link_carries_no_t2() -> None:
    row, _ = _one("p80", customer_link_source="none")
    assert (row["customer_slack"], row["t2_days"], row["t2_source"]) == (None, 0, "none")


def test_output_has_the_post_parity_columns_last() -> None:
    names = [c for c, _ in IMPACT_LINK_COLUMNS]
    assert names[-9:] == [
        "t2_days",
        "t2_source",
        "delay_working_days",
        "slack_working_days",
        "customer_line_value",
        "already_short",  # PAST_DUE_DEMAND=separate (25 Nov 2026)
        "need_date_earliest",  # need dates (29 Nov 2026)
        "need_date_latest",
        "mrp_need_date",
    ]
    row, _ = _one("median")
    assert list(row) == names


# ---- invariants include T2 --------------------------------------------------------------------


def _tables(mode: MarginT2) -> tuple[pa.Table, ...]:
    from steps.shared.engine.run import _to_table
    from steps.shared.engine.schema import (
        EVENT_COLUMNS,
        IMPACT_EVENT_COLUMNS,
        LINK_COLUMNS,
    )

    links = [link(prod_item="UNIT-1")]
    out_links, out_event = impact_event(
        ev(new_date=D(2026, 1, 28)), links, [], cfg(mode), None, TERMS
    )
    return (
        _to_table([ev()], EVENT_COLUMNS),
        _to_table(links, LINK_COLUMNS),
        _to_table(out_links, IMPACT_LINK_COLUMNS),
        _to_table([out_event], IMPACT_EVENT_COLUMNS),
    )


def _set(table: pa.Table, column: str, value: Any) -> pa.Table:
    i = table.schema.get_field_index(column)
    return table.set_column(
        i, column, pa.array([value] * table.num_rows, table.schema.field(i).type)
    )


@pytest.mark.parametrize("mode", ["off", "median", "p80"])
def test_invariants_hold_in_every_mode(mode: MarginT2) -> None:
    assert check_invariants(*_tables(mode)) == []


@pytest.mark.parametrize(
    ("column", "value", "broken"),
    [
        ("t2_days", 0, "customer_slack_as_built"),  # slack no longer recomputes from its parts
        ("customer_slack", 3.0, "customer_slack_as_built"),  # the T2 was not subtracted
        ("t2_days", -2, "t2_days"),
        ("t2_source", "mean", "t2_days"),
    ],
)
def test_invariants_catch_a_broken_t2(column: str, value: Any, broken: str) -> None:
    events, links, impact_links, impact_events = _tables("median")
    problems = check_invariants(events, links, _set(impact_links, column, value), impact_events)
    assert any(p.startswith(f"{broken}:") for p in problems), problems


def test_invariant_none_source_means_zero_days() -> None:
    events, links, impact_links, impact_events = _tables("off")
    bad = _set(_set(impact_links, "t2_days", 4), "customer_slack", -1.0)
    problems = check_invariants(events, links, bad, impact_events)
    assert any(p.startswith("t2_days:") for p in problems), problems


# ---- the whole synthetic engine both ways -----------------------------------------------------


@pytest.mark.parametrize("arrival", ["announced", "risk"])
def test_off_equals_the_reference_on_the_whole_package(
    package_dir: Path, tmp_path: Path, arrival: str
) -> None:
    """MARGIN_T2=off gives the reference slack: the same tables as a package without
    time_terms (no T2 anywhere), byte for byte, with T2 = 0 / 'none' on every link."""
    base = EngineConfig(arrival=arrival)  # type: ignore[arg-type]
    off = run_reference(package_dir, replace(base, margin_t2="off"))
    bare = _without_time_terms(package_dir, tmp_path)
    median_bare = run_reference(bare, replace(base, margin_t2="median"))
    assert off.impact_links.equals(median_bare.impact_links)
    assert off.impact_events.equals(median_bare.impact_events)
    assert set(off.impact_links.column("t2_days").to_pylist()) == {0}
    assert set(off.impact_links.column("t2_source").to_pylist()) == {"none"}


@pytest.mark.parametrize("arrival", ["announced", "risk"])
def test_median_changes_only_the_margin_and_what_reads_it(package_dir: Path, arrival: str) -> None:
    base = EngineConfig(arrival=arrival)  # type: ignore[arg-type]
    off = run_reference(package_dir, replace(base, margin_t2="off"))
    med = run_reference(package_dir, replace(base, margin_t2="median"))
    assert med.invariant_problems == ()
    keep = [
        c
        for c, _ in IMPACT_LINK_COLUMNS
        if c not in ("customer_slack", "t2_days", "t2_source", "slack_working_days")
    ]
    assert off.impact_links.select(keep).equals(med.impact_links.select(keep))
    off_rows, med_rows = off.impact_links.to_pylist(), med.impact_links.to_pylist()
    for a, b in zip(off_rows, med_rows, strict=True):
        if a["customer_slack"] is None:
            assert b["customer_slack"] is None
        else:
            assert b["customer_slack"] == a["customer_slack"] - b["t2_days"]
    assert any(r["t2_days"] > 0 for r in med_rows)
    events = ("short_qty", "max_delay_days", "partial_qty", "partial_by", "demands_hit")
    assert off.impact_events.select(events).equals(med.impact_events.select(events))
    off_late = sum(off.impact_events.column("customer_lines_hit").to_pylist())
    med_late = sum(med.impact_events.column("customer_lines_hit").to_pylist())
    assert med_late >= off_late  # T2 only takes margin away


def _without_time_terms(package_dir: Path, tmp_path: Path) -> Path:
    """A copy of the package without the time_terms table (manifest updated)."""
    import json
    import shutil

    out = tmp_path / "bare"
    shutil.copytree(package_dir, out)
    root = out / cs.CONTRACT_DIR
    (root / cs.TIME_TERMS.file).unlink()
    manifest = json.loads((root / cs.MANIFEST).read_text("utf-8"))
    manifest["row_counts"].pop(cs.TIME_TERMS.name)
    (root / cs.MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")
    return out


def test_package_without_ar_famprod_reads_as_no_family(package_dir: Path, tmp_path: Path) -> None:
    """An item master exported without the optional ar_famprod column passes the check and gives
    T2 = 0 everywhere."""
    import shutil

    out = tmp_path / "nofam"
    shutil.copytree(package_dir, out)
    path = out / cs.CONTRACT_DIR / cs.ITEM_MASTER.file
    table = pq.read_table(path)
    pq.write_table(table.drop_columns(["ar_famprod"]), path)
    result = run_reference(out, EngineConfig(margin_t2="median"))
    assert set(result.impact_links.column("t2_source").to_pylist()) == {"none"}
