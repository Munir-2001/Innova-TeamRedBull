"""`evidence replay` (#22): the pure scoring functions (table-driven on hand-made alerts), the
replay against `run_daily_triage`, and the hindsight guard: shuffling every truth-feeding date
after the window changes the truth but not one alert. Synthetic package only; assertions on
counts (no rows are printed)."""

import shutil
from collections import Counter
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from innova_agent.data.contract_data import ContractData
from innova_agent.evidence.replay import (
    Alert,
    ReplayResult,
    alerts_from_run,
    alerts_per_day,
    caught_split,
    first_caught,
    is_real,
    precision,
    replay_stats,
    run_replay,
    warning_days,
    working_days,
)
from innova_agent.evidence.truth import Truth, is_late, load_truth
from innova_agent.pipeline.options import PipelineOptions
from innova_agent.pipeline.run import run_daily_triage
from tests.tools_helpers import make_package

WINDOW = (date(2025, 5, 19), date(2025, 6, 13))  # 20 working days, announced and predicted items
OPTIONS = PipelineOptions()
D = date(2025, 6, 2)

# ---- hand-made alerts and truth ------------------------------------------------------------------
C1, C2, C3 = ("A", "1", "1"), ("A", "2", "1"), ("A", "3", "1")
P1, P2 = ("X", "", "10", "1"), ("X", "", "11", "1")
TRUTH = Truth(
    customer_due={C1: date(2025, 6, 20), C2: date(2025, 6, 10), C3: date(2025, 7, 1)},
    customer_late=frozenset({C1, C2}),
    po_late=frozenset({P1}),
)


def _alert(
    source: str,
    day: date = D,
    urgency: str = "High",
    customers: tuple[tuple[str, str, str], ...] = (),
    flagged: tuple[tuple[tuple[str, str, str], date], ...] = (),
    po: tuple[str, str, str, str] = P2,
    unit: str = "u",
) -> Alert:
    return Alert(
        day=day,
        source=source,  # type: ignore[arg-type]
        urgency=urgency,
        review_unit=unit,
        po_key=po,
        action="chase",
        customers=frozenset(customers),
        flagged=flagged,
    )


@pytest.mark.parametrize(
    ("alert", "real"),
    [
        (_alert("announced", customers=(C1,)), True),
        (_alert("announced", customers=(C3,)), False),
        (_alert("announced"), False),  # no customer line linked
        (_alert("announced", customers=(C3, C2)), True),
        (_alert("predicted", po=P1), True),
        (_alert("predicted", po=P2), False),
        (_alert("predicted", po=P2, customers=(C1,)), False),  # predicted = the PO-line truth
    ],
)
def test_is_real(alert: Alert, real: bool) -> None:
    assert is_real(alert, TRUTH) is real


@pytest.mark.parametrize(
    ("planned", "actual", "late"),
    [
        (date(2025, 1, 1), date(2025, 1, 8), False),  # exactly 7 days: not late
        (date(2025, 1, 1), date(2025, 1, 9), True),
        (date(2025, 1, 1), None, False),
        (None, date(2025, 1, 9), False),
    ],
)
def test_is_late(planned: date | None, actual: date | None, late: bool) -> None:
    assert is_late(planned, actual) is late


def test_precision_by_hand() -> None:
    alerts = [
        _alert("announced", customers=(C1,)),
        _alert("announced", customers=(C3,), urgency="Low"),
        _alert("predicted", po=P1),
        _alert("predicted", po=P2),
        _alert("predicted", po=P2, urgency="Medium"),
    ]
    assert precision(alerts, TRUTH) == (2, 5)
    assert precision([a for a in alerts if a.urgency == "High"], TRUTH) == (2, 3)
    assert precision([a for a in alerts if a.source == "announced"], TRUTH) == (1, 2)
    assert precision([], TRUTH) == (0, 0)


def test_alerts_per_day_counts_empty_days() -> None:
    days = [D, D + timedelta(days=1), D + timedelta(days=2)]
    alerts = [_alert("announced"), _alert("predicted"), _alert("predicted", day=days[2])]
    assert alerts_per_day(days, alerts, "announced") == [1, 0, 0]
    assert alerts_per_day(days, alerts, "predicted") == [1, 0, 1]
    assert alerts_per_day(days, alerts, "all") == [2, 0, 1]


def test_caught_needs_slack_before_due_and_truth() -> None:
    late = TRUTH.customer_late
    alerts = [
        _alert("announced", day=date(2025, 6, 1), flagged=((C1, date(2025, 6, 20)),)),
        _alert("predicted", day=date(2025, 6, 5), flagged=((C1, date(2025, 6, 20)),)),
        _alert("predicted", day=date(2025, 6, 10), flagged=((C2, date(2025, 6, 10)),)),  # on due
        _alert("predicted", day=date(2025, 6, 1), flagged=((C3, date(2025, 7, 1)),)),  # not late
    ]
    first = first_caught(alerts, late)
    assert first == {C1: date(2025, 6, 1)}
    assert warning_days(first, TRUTH) == [19]
    split = caught_split(alerts, late)
    assert (split.announced_only, split.predicted_only, split.both, split.neither) == (0, 0, 1, 1)
    assert split.total == 2 and split.caught == 1


def test_working_days_skip_weekends_export_and_step() -> None:
    days = working_days(date(2025, 6, 2), date(2025, 6, 15), date(2025, 6, 12))
    assert days[0] == date(2025, 6, 2) and days[-1] == date(2025, 6, 12)
    assert all(d.weekday() < 5 for d in days) and len(days) == 9
    assert working_days(date(2025, 6, 2), date(2025, 6, 15), date(2025, 6, 12), 3) == days[::3]
    with pytest.raises(ValueError, match="step_days"):
        working_days(D, D, D, 0)


# ---- on the synthetic package ------------------------------------------------------------------
@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_package(tmp_path_factory)


@pytest.fixture(scope="module")
def data(package_dir: Path) -> Iterator[ContractData]:
    with ContractData(package_dir) as adapter:
        yield adapter


@pytest.fixture(scope="module")
def days(data: ContractData) -> list[date]:
    return working_days(*WINDOW, data.export_date)


@pytest.fixture(scope="module")
def replayed(data: ContractData, days: list[date]) -> ReplayResult:
    return run_replay(data, days, OPTIONS)


def test_replay_counts_equal_the_daily_runs(
    data: ContractData, days: list[date], replayed: ReplayResult
) -> None:
    by_day = Counter((a.day, a.source) for a in replayed.alerts)
    sources: Counter[str] = Counter()
    for day in days:
        run = run_daily_triage(data, day, OPTIONS)
        for source in ("announced", "predicted"):
            expected = sum(i.source == source for i in run.items)
            assert by_day[(day, source)] == expected
            sources[source] += expected
        assert len(alerts_from_run(run)) == len(run.items)
    assert sources["announced"] > 0 and sources["predicted"] > 0


def test_replay_stats_are_consistent(
    package_dir: Path, days: list[date], replayed: ReplayResult
) -> None:
    stats = {
        (s.section, s.group, s.metric): s for s in replay_stats(replayed, load_truth(package_dir))
    }
    assert stats[("run", "all", "days replayed")].value == len(days)
    total = stats[("truly-late customer lines", "all", "lines (due in window)")].value
    parts = ("announced only", "predicted only", "both", "neither")
    counts = [stats[("truly-late customer lines", p, "lines")].value for p in parts]
    assert sum(c or 0 for c in counts) == total
    for group in ("announced", "predicted", "all"):
        prec = stats[("precision", group, "all alerts")]
        assert prec.ci_low is not None and prec.ci_high is not None and prec.value is not None
        assert prec.ci_low <= prec.value <= prec.ci_high


# ---- hindsight guard ---------------------------------------------------------------------------
TRUTH_FEEDING = {
    "delay_events": ("d_received",),
    "po_lines": ("d_first_receipt", "d_received"),
    # `d_completed` is left out on purpose: the reference engine's BOM lead time filters on it
    # (`reference.links._prod_lead_time`, a hindsight kept for parity with silver). Shifting it
    # moves BOM need dates; that is the reference's known exception, not this replay's.
    "production_orders": ("d_first_receipt",),
    "customer_lines": ("d_first_shipment", "d_shipped"),
}


def _shift_after(column: pa.ChunkedArray, after: date) -> pa.Array:
    """Every date after `after` moves later by 0, 9 or 18 days (by row): nothing known within
    the window changes, the lateness of the end state does."""
    shifted = [
        v + timedelta(days=9 * (i % 3)) if v is not None and v > after else v
        for i, v in enumerate(column.to_pylist())
    ]
    return pa.array(shifted, type=column.type)


def _shuffled_copy(package_dir: Path, target: Path, after: date) -> Path:
    shutil.copytree(package_dir, target)
    for name, columns in TRUTH_FEEDING.items():
        path = target / "contract" / f"{name}.parquet"
        table = pq.read_table(path)
        for column in columns:
            index = table.schema.get_field_index(column)
            table = table.set_column(index, column, _shift_after(table[column], after))
        pq.write_table(table, path)
    return target


def test_truth_never_feeds_the_run(
    package_dir: Path,
    tmp_path: Path,
    days: list[date],
    replayed: ReplayResult,
) -> None:
    copy = _shuffled_copy(package_dir, tmp_path / "shuffled", days[-1])
    assert load_truth(copy) != load_truth(package_dir)  # the end state did change
    with ContractData(copy) as shuffled:
        again = run_replay(shuffled, days, OPTIONS)
    assert again.alerts == replayed.alerts
