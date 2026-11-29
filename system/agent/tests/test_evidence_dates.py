"""`evidence dates`: the strict date-error scoring (table-driven on hand-made predictions), the
predictions read from `run_daily_triage` on the synthetic package, the hindsight guard (moving every
actual date after the window changes the actuals, not one prediction) and the CLI writing
aggregates only. Synthetic package only; invented codes."""

import csv as csv_module
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path

import pytest

from innova_agent.cli import main
from innova_agent.evidence.dates import (
    CENSOR_DAYS,
    Actuals,
    Confusion,
    CustomerPrediction,
    EventPrediction,
    ProdPrediction,
    Scored,
    arrival_pairs,
    confusion,
    customer_pairs,
    dates_stats,
    error_stats,
    event_days,
    load_actuals,
    production_pairs,
    run_predictions,
    score_pairs,
    truly_late_event,
)
from innova_agent.evidence.dates import (
    _last_or_none as last_or_none,
)
from innova_agent.evidence.report import CSV_HEADER
from steps.shared.data.contract_data import ContractData
from tests.test_evidence_replay import _shuffled_copy
from tests.tools_helpers import make_package

EXPORT = date(2025, 12, 31)
CUT = EXPORT - timedelta(days=CENSOR_DAYS)
D = date(2025, 7, 1)
WINDOW = (date(2025, 5, 19), date(2025, 6, 13))


# ---- pairs and censoring -------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("pair", "outcome"),
    [
        ((date(2025, 7, 19), date(2025, 7, 19)), 0),  # the 19th is the 19th: a match
        ((date(2025, 7, 19), date(2025, 7, 20)), 1),  # one day later: an error of +1
        ((date(2025, 7, 19), date(2025, 7, 12)), -7),  # a week early: -7
        ((None, date(2025, 7, 19)), "no_prediction"),
        ((date(2025, 7, 19), None), "no_actual"),
        ((CUT, None), "no_actual"),  # on the cut: still scored as missing, not near export
        ((CUT + timedelta(days=1), CUT + timedelta(days=1)), "near_export"),
        ((date(2026, 2, 1), None), "near_export"),  # after the export
    ],
)
def test_score_pairs_one_pair(pair: tuple[date | None, date | None], outcome: object) -> None:
    scored = score_pairs([pair], EXPORT)
    assert scored.total == 1
    if isinstance(outcome, int):
        assert scored.errors == (outcome,)
    else:
        assert scored.errors == ()
        assert getattr(scored, outcome) == 1


def test_error_stats_by_hand() -> None:
    scored = Scored(total=7, no_prediction=1, no_actual=1, near_export=0, errors=(0, 0, 1, -3, 10))
    stats = {s.metric: s for s in error_stats("s", "g", scored)}
    assert stats["scored"].value == 5 and stats["pairs"].value == 7
    assert stats["exact match (error = 0)"].value == pytest.approx(0.4)
    low, high = stats["exact match (error = 0)"].ci_low, stats["exact match (error = 0)"].ci_high
    assert low is not None and high is not None and low < 0.4 < high
    assert stats["within 1 d"].value == pytest.approx(0.6)
    assert stats["within 3 d"].value == pytest.approx(0.8)
    assert stats["within 7 d"].value == pytest.approx(0.8)
    assert stats["signed error median"].value == 0
    assert stats["signed error mean"].value == pytest.approx(1.6)
    assert stats["abs error mean"].value == pytest.approx(2.8)
    assert stats["abs error p50"].value == 1
    assert stats["actual later than predicted"].value == pytest.approx(0.4)
    assert stats["actual earlier than predicted"].value == pytest.approx(0.2)


def test_error_stats_empty() -> None:
    stats = {s.metric: s for s in error_stats("s", "g", Scored(0, 0, 0, 0, ()))}
    assert stats["scored"].value == 0 and stats["exact match (error = 0)"].value is None


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ([date(2025, 1, 2)], date(2025, 1, 2)),
        ([date(2025, 1, 2), date(2025, 1, 9)], date(2025, 1, 9)),
        ([date(2025, 1, 2), None], None),  # one export row still open: not happened in full
        ([], None),
    ],
)
def test_last_or_none(values: list[date | None], expected: date | None) -> None:
    assert last_or_none(values) == expected


# ---- the three comparisons and the event level, on hand-made predictions ------------------------
PO1, PO2 = ("X", "", "10", "1"), ("X", "", "11", "1")
H1, H2 = ("H", "", "20", "1"), ("H", "", "21", "1")
C1, C2 = ("C", "30", "1"), ("C", "31", "1")


def _cust(
    key: tuple[str, str, str], due: date, slack: float | None, late: bool
) -> CustomerPrediction:
    margin = due - timedelta(days=int(slack)) if slack is not None else None
    return CustomerPrediction(key, due, margin, margin, slack, late, "as_built")


def _pred(
    po: tuple[str, str, str, str] = PO1,
    arrival: date = date(2025, 7, 10),
    announced: date = date(2025, 7, 7),
    hit: int = 0,
    customers: tuple[CustomerPrediction, ...] = (),
    production: tuple[ProdPrediction, ...] = (),
    urgency: str = "Low",
    demands: int = 1,
) -> EventPrediction:
    return EventPrediction(
        day=D,
        event_id=1,
        event_key="k",
        po_key=po,
        date_kind="ship",
        split=False,
        announced=announced,
        arrival=arrival,
        clamped=False,
        demands=demands,
        customer_lines_hit=hit,
        proposal="accept" if hit == 0 else "chase",
        urgency=urgency,
        production=production,
        customers=customers,
    )


ACTUALS = Actuals(
    received={PO1: date(2025, 7, 10), PO2: None},
    completed={H1: date(2025, 7, 20), H2: date(2025, 7, 25)},
    shipped={C1: date(2025, 8, 20), C2: date(2025, 8, 2)},  # C1 is 19 days after due, C2 on time
    export_date=EXPORT,
)


def test_arrival_pairs_use_the_engine_arrival_or_the_written_date() -> None:
    preds = [_pred(), _pred(po=PO2)]
    assert arrival_pairs(preds, ACTUALS) == [
        (date(2025, 7, 10), date(2025, 7, 10)),
        (date(2025, 7, 10), None),
    ]
    assert arrival_pairs(preds, ACTUALS, baseline=True)[0] == (date(2025, 7, 7), date(2025, 7, 10))
    assert score_pairs(arrival_pairs(preds, ACTUALS), EXPORT).errors == (0,)


def test_production_pairs_hit_only_and_baseline() -> None:
    orders = (
        ProdPrediction(H1, 1, date(2025, 7, 15), date(2025, 7, 20), 5),
        ProdPrediction(H2, 1, date(2025, 7, 25), date(2025, 7, 25), 0),
    )
    preds = [_pred(production=orders)]
    assert score_pairs(production_pairs(preds, ACTUALS), EXPORT).errors == (0, 0)
    assert production_pairs(preds, ACTUALS, hit_only=True) == [
        (date(2025, 7, 20), date(2025, 7, 20))
    ]
    assert score_pairs(production_pairs(preds, ACTUALS, baseline=True), EXPORT).errors == (5, 0)


def test_customer_pairs_margin_date_and_filter() -> None:
    late = _cust(C1, date(2025, 8, 1), -19, True)  # margin date = due + 19 = the actual ship day
    ok = _cust(C2, date(2025, 8, 1), 3, False)  # margin date = due - 3
    preds = [_pred(hit=1, customers=(late, ok))]
    margin = customer_pairs(preds, ACTUALS, lambda c: c.margin_date)
    assert score_pairs(margin, EXPORT).errors == (0, 4)
    flagged = customer_pairs(preds, ACTUALS, lambda c: c.margin_date, lambda c: c.late)
    assert flagged == [(date(2025, 8, 20), date(2025, 8, 20))]


@pytest.mark.parametrize(
    ("pred", "truth"),
    [
        (_pred(customers=(_cust(C1, date(2025, 8, 1), 0, False),)), True),  # 19 days late
        (_pred(customers=(_cust(C2, date(2025, 8, 1), 0, False),)), False),  # one day late: on time
        (
            _pred(customers=(_cust(("C", "99", "1"), date(2025, 8, 1), 0, False),)),
            None,
        ),  # unshipped
        (_pred(), None),  # no customer line
    ],
)
def test_truly_late_event(pred: EventPrediction, truth: bool | None) -> None:
    assert truly_late_event(pred, ACTUALS) is truth


def test_judged_only_leaves_out_already_short_lines() -> None:
    short = CustomerPrediction(C1, date(2025, 8, 1), None, None, None, False, "as_built", True)
    pred = _pred(customers=(short, _cust(C2, date(2025, 8, 1), 5, False)))
    assert truly_late_event(pred, ACTUALS) is True  # C1 shipped 19 days late
    assert truly_late_event(pred, ACTUALS, judged_only=True) is False  # only C2 is judged
    alone = _pred(customers=(short,))
    assert truly_late_event(alone, ACTUALS, judged_only=True) is None


def test_confusion_counts() -> None:
    late_line = (_cust(C1, date(2025, 8, 1), -5, True),)
    ok_line = (_cust(C2, date(2025, 8, 1), 5, False),)
    preds = [
        _pred(hit=1, customers=late_line),  # TP
        _pred(hit=1, customers=ok_line),  # FP
        _pred(hit=0, customers=late_line),  # FN
        _pred(hit=0, customers=ok_line),  # TN
        _pred(hit=0, customers=ok_line),  # TN
        _pred(hit=1),  # not scored: no shipped line
    ]
    assert confusion(preds, ACTUALS) == Confusion(1, 1, 1, 2)
    stats = {(s.group, s.metric): s.value for s in dates_stats(preds, ACTUALS, 6)}
    assert stats[("all events", "precision")] == pytest.approx(0.5)
    assert stats[("all events", "recall")] == pytest.approx(0.5)
    assert stats[("all", "events replayed")] == 6


# ---- on the synthetic package --------------------------------------------------------------------
@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_package(tmp_path_factory)


@pytest.fixture(scope="module")
def data(package_dir: Path) -> Iterator[ContractData]:
    with ContractData(package_dir) as adapter:
        yield adapter


@pytest.fixture(scope="module")
def preds(data: ContractData) -> list[EventPrediction]:
    return run_predictions(data, event_days(data, *WINDOW))


def test_predictions_follow_the_engine(data: ContractData, preds: list[EventPrediction]) -> None:
    assert preds, "the synthetic window should hold announced events"
    in_window = [e for e in data.events() if WINDOW[0] <= e["as_of"] <= WINDOW[1]]
    assert len(preds) == len(in_window)  # weekends included: every event is replayed once
    for p in preds:
        assert p.arrival >= p.day
        if not p.clamped and not p.split:
            shift = 3 if p.date_kind == "ship" else 0  # WORKDAYS=off: calendar ship days
            assert p.arrival == p.announced + timedelta(days=shift)
        for c in p.customers:
            if c.due is not None and c.slack is not None:
                assert c.margin_date == c.due - timedelta(days=int(c.slack))
        for o in p.production:
            if o.level == 1 and o.plan_end is not None:
                assert o.new_completion == o.plan_end + timedelta(days=o.delay_days)
    assert any(p.customers for p in preds) and any(p.production for p in preds)


def test_actuals_never_feed_the_predictions(
    package_dir: Path, tmp_path: Path, preds: list[EventPrediction]
) -> None:
    copy = _shuffled_copy(package_dir, tmp_path / "shuffled", WINDOW[1])
    assert load_actuals(copy) != load_actuals(package_dir)  # the actual dates did change
    with ContractData(copy) as shuffled:
        again = run_predictions(shuffled, event_days(shuffled, *WINDOW))
    assert again == preds


def test_cli_dates_writes_aggregates_only(package_dir: Path, tmp_path: Path) -> None:
    out = tmp_path / "out"
    args = ["evidence", "dates", "--data-dir", str(package_dir), "--out", str(out)]
    assert main([*args, "--from", WINDOW[0].isoformat(), "--to", WINDOW[1].isoformat()]) == 0
    md, csv = (out / "dates.md").read_text("utf-8"), (out / "dates.csv").read_text("utf-8")
    assert md.startswith("# Evidence") and "strict" in md and "synthetic" in md
    assert csv.splitlines()[0] == ",".join(CSV_HEADER)
    assert "PO line arrival vs d_received" in md and "customer line vs d_shipped" in md
    data_rows = list(csv_module.reader(csv.splitlines()[1:]))
    # every value is a number or empty: no code or date of a row reaches the output
    for row in data_rows:
        for cell in row[3:]:
            if cell:
                float(cell)
