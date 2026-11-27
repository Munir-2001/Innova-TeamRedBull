"""`evidence workload | whatif | value` and the CLI (#22): workload counts against a hand filter
of `risk_scores`, monotone rules, a seeded Monte Carlo, the value arithmetic, the costs loader,
and the CLI writing aggregates only. Synthetic package only."""

from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest

from innova_agent.cli import main
from innova_agent.evidence.report import CSV_HEADER, OutInsideDataError, check_out_dir
from innova_agent.evidence.stats import quantile, wilson
from innova_agent.evidence.truth import load_truth
from innova_agent.evidence.value import (
    COST_KEYS,
    Costs,
    CostsError,
    Workload,
    costs_label,
    load_costs,
    parse_costs,
    value_for,
)
from innova_agent.evidence.whatif import Simulation, rate_labels, simulate, simulate_all
from innova_agent.evidence.workload import rules, scoring_mondays, selected_per_week
from innova_agent.pipeline.options import PipelineOptions
from steps.shared.contract.reader import open_contract
from steps.shared.data.base import norm_key, open_qty
from steps.shared.data.contract_data import ContractData
from tests.tools_helpers import make_package

SET = "tuned_train_only"
WL_WINDOW = (date(2025, 4, 1), date(2025, 6, 30))
CLI_WINDOW = ["--from", "2025-06-02", "--to", "2025-06-13"]
COSTS = {
    "minutes_per_alert_review": 3,
    "minutes_saved_per_chase_automated": 10,
    "planner_hourly_eur": 40,
    "late_customer_line_cost_eur": 500,
    "working_days_per_year": 220,
}


@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_package(tmp_path_factory)


@pytest.fixture(scope="module")
def data(package_dir: Path) -> Iterator[ContractData]:
    with ContractData(package_dir) as adapter:
        yield adapter


# ---- stats ---------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("values", "q", "expected"),
    [
        ([1.0, 2.0, 3.0, 4.0], 0.5, 2.5),
        ([5.0], 0.9, 5.0),
        ([0.0, 10.0], 0.25, 2.5),
        ([], 0.5, None),
    ],
)
def test_quantile(values: list[float], q: float, expected: float | None) -> None:
    assert quantile(values, q) == expected


def test_wilson_bounds() -> None:
    assert wilson(0, 0) == (None, None)
    low, high = wilson(8, 10)
    assert low is not None and high is not None and 0.49 < low < 0.8 < high < 0.95
    assert wilson(0, 5)[0] == 0.0 and wilson(5, 5)[1] == 1.0


# ---- workload ------------------------------------------------------------------------------------
def _hand_filter(data: ContractData, monday: date, options: PipelineOptions) -> list[tuple]:
    rows = data.risk_scores(monday, SET)
    if options.risk_selection == "top_k":
        rows = rows[: options.risk_top_k]
    else:
        rows = [r for r in rows if r["p_late"] >= options.risk_p_min]
    announced = {
        norm_key((e["a"], e["s"] or "", e["n"], e["r"]))
        for e in data.events()
        if e["as_of"] <= monday and e["n"] is not None
    }
    kept = []
    for r in rows:
        key = norm_key((r["a"], r["s"] or "", r["n"], r["r"]))
        line = data.po_line(key, monday)
        if key in announced or line is None or line["received"] or open_qty(line) <= 0:
            continue
        kept.append(key)
    return kept


def test_workload_counts_equal_a_hand_filter(data: ContractData) -> None:
    mondays = scoring_mondays(data, *WL_WINDOW, SET)
    assert mondays and all(m.weekday() == 0 for m in mondays)
    for rule in rules(SET):
        weeks = selected_per_week(data, mondays, rule)
        for week in weeks:
            assert list(week.lines) == _hand_filter(data, week.monday, rule.options), rule.label


def test_workload_rules_are_monotone(data: ContractData) -> None:
    mondays = scoring_mondays(data, *WL_WINDOW, SET)
    counts = {
        r.label: [len(w.lines) for w in selected_per_week(data, mondays, r)] for r in rules(SET)
    }
    ordered = (
        ["top 20", "top 50", "top 100"],
        ["p_late >= 0.8", "p_late >= 0.7", "p_late >= 0.6", "p_late >= 0.5"],
    )
    for chain in ordered:
        for smaller, larger in zip(chain, chain[1:], strict=False):
            assert all(a <= b for a, b in zip(counts[smaller], counts[larger], strict=True))
    assert sum(counts["top 50"]) > 0


# ---- what-if -------------------------------------------------------------------------------------
def test_whatif_is_deterministic_and_centred() -> None:
    a = simulate(80, 100, 0.3, 1000, 7, "mid")
    assert a == simulate(80, 100, 0.3, 1000, 7, "mid")
    assert a != simulate(80, 100, 0.3, 1000, 8, "mid")
    assert abs(a.mean_avoided - 0.3 * 80) < 1.0
    lines = [float(x) for x in a.avoided]
    p5, p50, p95 = (quantile(lines, q) for q in (0.05, 0.5, 0.95))
    assert p5 is not None and p50 is not None and p95 is not None and p5 <= p50 <= p95
    assert all(0 <= x <= 80 for x in a.avoided)


def test_whatif_nothing_caught_gives_zeros() -> None:
    for sim in simulate_all(0, 0, (0.2, 0.3, 0.5), 50, 7):
        assert set(sim.avoided) == {0} and sim.mean_avoided == 0.0 and set(sim.shares) == {0.0}


@pytest.mark.parametrize(
    ("rates", "labels"),
    [
        ((0.2, 0.3, 0.5), ["low", "mid", "high"]),
        ((0.5, 0.2, 0.3), ["high", "low", "mid"]),
        ((0.4,), ["rate=0.4"]),
    ],
)
def test_rate_labels(rates: tuple[float, ...], labels: list[str]) -> None:
    assert rate_labels(rates) == labels


def test_simulate_rejects_bad_rate() -> None:
    with pytest.raises(ValueError, match="save rate"):
        simulate(1, 1, 1.5, 10, 7, "x")


# ---- value ---------------------------------------------------------------------------------------
def _sim(mean_avoided: int) -> Simulation:
    return Simulation("mid", 0.3, 10, 20, (mean_avoided,) * 4)


@pytest.mark.parametrize(
    ("work", "avoided", "review_h", "saved_h", "lines", "eur", "net"),
    [
        # 6 reviews/day * 220 d * 3 min / 60 = 66 h; 3 chases * 220 * 10 / 60 = 110 h
        # 10 lines over 220 window days -> 10/yr * 500 = 5000; net = (110 - 66) * 40 + 5000
        (Workload(6.0, 3.0, 220), 10, 66.0, 110.0, 10.0, 5000.0, 6760.0),
        # half a year of window: lines doubled
        (Workload(0.0, 0.0, 110), 4, 0.0, 0.0, 8.0, 4000.0, 4000.0),
        # empty window: no lines scaled
        (Workload(2.0, 0.0, 0), 4, 22.0, 0.0, 0.0, 0.0, -880.0),
    ],
)
def test_value_arithmetic(
    work: Workload,
    avoided: int,
    review_h: float,
    saved_h: float,
    lines: float,
    eur: float,
    net: float,
) -> None:
    v = value_for(parse_costs(COSTS), work, _sim(avoided))
    assert (v.review_hours, v.saved_hours, v.avoided_lines) == pytest.approx(
        (review_h, saved_h, lines)
    )
    assert (v.avoided_eur, v.net_eur) == pytest.approx((eur, net))


@pytest.mark.parametrize("missing", COST_KEYS)
def test_costs_missing_key_is_named(missing: str) -> None:
    raw = {k: v for k, v in COSTS.items() if k != missing}
    with pytest.raises(CostsError, match=f"missing: {missing}"):
        parse_costs(raw)


@pytest.mark.parametrize("bad", ["three", -1, True, None])
def test_costs_rejects_bad_values(bad: object) -> None:
    with pytest.raises(CostsError, match="minutes_per_alert_review"):
        parse_costs({**COSTS, "minutes_per_alert_review": bad})


def test_costs_example_file_loads(tmp_path: Path) -> None:
    example = Path(__file__).resolve().parents[1] / "config" / "costs.example.yaml"
    assert isinstance(load_costs(example), Costs)
    assert "placeholders: Innova supplies the real costs (#15)" in example.read_text("utf-8")
    broken = tmp_path / "costs.yaml"
    broken.write_text("planner_hourly_eur: 40\n", encoding="utf-8")
    with pytest.raises(CostsError, match="missing: minutes_per_alert_review"):
        load_costs(broken)
    assert load_costs(example).is_placeholder


@pytest.mark.parametrize(
    ("source", "placeholder", "label_part"),
    [
        (None, True, "PLACEHOLDER costs, not Innova figures"),  # no source: placeholder by default
        ("placeholder", True, "PLACEHOLDER costs, not Innova figures"),
        (" Placeholder ", True, "PLACEHOLDER costs, not Innova figures"),
        ("Innova, 2026-12-01", False, "costs.yaml: source Innova, 2026-12-01"),
    ],
)
def test_costs_source_marks_placeholders(
    source: str | None, placeholder: bool, label_part: str
) -> None:
    raw = COSTS if source is None else {**COSTS, "source": source}
    costs = parse_costs(raw)
    assert costs.is_placeholder is placeholder
    assert label_part in costs_label(costs, "costs.yaml")
    assert ("PLACEHOLDER" in costs_label(costs, "costs.yaml")) is placeholder


@pytest.mark.parametrize("bad", ["", "  ", 7, True])
def test_costs_rejects_a_bad_source(bad: object) -> None:
    with pytest.raises(CostsError, match="source"):
        parse_costs({**COSTS, "source": bad})


# ---- CLI -----------------------------------------------------------------------------------------
def test_out_inside_data_dir_is_refused(package_dir: Path, tmp_path: Path) -> None:
    with pytest.raises(OutInsideDataError):
        check_out_dir(package_dir, package_dir / "evidence")
    with pytest.raises(OutInsideDataError):
        check_out_dir(package_dir, package_dir)
    check_out_dir(package_dir, tmp_path / "out")
    rc = main(
        ["evidence", "workload", "--data-dir", str(package_dir), "--out", str(package_dir / "x")]
    )
    assert rc == 1 and not (package_dir / "x").exists()


def _codes(package_dir: Path) -> set[str]:
    """A sample of codes and accounts of the package that must never reach an output."""
    _, con = open_contract(package_dir)
    try:
        rows = con.execute(
            "SELECT order_code, n, item, supplier FROM po_lines ORDER BY order_code LIMIT 40"
        ).fetchall()
        customers = con.execute(
            "SELECT order_code, customer FROM customer_lines ORDER BY order_code LIMIT 20"
        ).fetchall()
    finally:
        con.close()
    codes = {str(v) for row in [*rows, *customers] for v in row if v is not None}
    return {c for c in codes if len(c) >= 5}  # short values (e.g. "1") also occur as numbers


@pytest.mark.parametrize(
    ("command", "extra"),
    [
        ("replay", ["--step-days", "2"]),
        ("workload", []),
        ("whatif", ["--step-days", "5", "--runs", "50"]),
        ("value", ["--step-days", "5", "--runs", "50", "--costs", "COSTS"]),
    ],
)
def test_cli_writes_aggregates_only(
    package_dir: Path, tmp_path: Path, command: str, extra: list[str]
) -> None:
    costs = tmp_path / "costs.yaml"
    costs.write_text("".join(f"{k}: {v}\n" for k, v in COSTS.items()), encoding="utf-8")
    extra = [str(costs) if e == "COSTS" else e for e in extra]
    out = tmp_path / "out"
    args = ["evidence", command, "--data-dir", str(package_dir), "--out", str(out)]
    assert main([*args, *CLI_WINDOW, *extra]) == 0
    md, csv = (
        (out / f"{command}.md").read_text("utf-8"),
        (out / f"{command}.csv").read_text("utf-8"),
    )
    assert md.startswith("# Evidence") and "synthetic" in md
    assert csv.splitlines()[0] == ",".join(CSV_HEADER) and len(csv.splitlines()) > 2
    leaked = [c for c in _codes(package_dir) if c in md or c in csv]
    assert leaked == []
    if command == "value":  # a costs file without a source is reported as placeholder costs
        assert "PLACEHOLDER costs, not Innova figures" in md


def test_cli_value_refuses_a_bad_costs_file(package_dir: Path, tmp_path: Path) -> None:
    bad = tmp_path / "costs.yaml"
    bad.write_text("planner_hourly_eur: 40\n", encoding="utf-8")
    args = ["evidence", "value", "--data-dir", str(package_dir), "--out", str(tmp_path / "o")]
    assert main([*args, "--costs", str(bad)]) == 1


def test_truth_loader_counts(package_dir: Path) -> None:
    truth = load_truth(package_dir)
    assert truth.customer_late <= set(truth.customer_due)
    assert truth.po_late and truth.customer_late
