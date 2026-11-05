"""Nightly step 3: weekly risk scores from a saved xgboost model (trained here, synthetic)."""

import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq
import pytest

from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from steps.s08_supplier_score.features import FEATURES, build_features
from steps.s08_supplier_score.score import ScoreError, encode, load_card, run_score
from steps.shared.contract import schema as cs
from steps.shared.contract.reader import check_package
from steps.shared.nightly.config import ScoreConfig
from steps.shared.nightly.package import copy_package
from tests.nightly_helpers import train_card

MONDAY = date(2025, 6, 16)
HONEST = "tuned_train_only"


@pytest.fixture(scope="module")
def original(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("synthetic")
    write_contract(ChainConfig(), out)
    return out


@pytest.fixture(scope="module")
def card(original: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    return train_card(original, tmp_path_factory.mktemp("model"))


@pytest.fixture
def package(original: Path, tmp_path: Path) -> Path:
    copy_package(original, tmp_path)
    return tmp_path


def _scores(package: Path) -> list[dict[str, Any]]:
    rows = pq.read_table(package / "contract" / cs.RISK_SCORES.file).to_pylist()
    return sorted(rows, key=lambda r: (r["as_of"], r["scored_by"], r["a"], r["s"], r["n"], r["r"]))


def _week(rows: list[dict[str, Any]], day: date = MONDAY, by: str = HONEST) -> list[dict[str, Any]]:
    return [r for r in rows if r["as_of"] == day and r["scored_by"] == by]


def test_scores_the_open_lines_of_the_week(original: Path, card: Path, package: Path) -> None:
    before = _scores(package)
    open_keys = build_features(package, MONDAY, include_overdue=False, live=False).keys

    result = run_score(ScoreConfig(model_card=card), package, MONDAY)

    after = _scores(package)
    week = _week(after)
    assert not result.skipped and result.as_of == MONDAY
    assert result.counts == {
        "scored": len(open_keys),
        "replaced": len(_week(before)),
        "risk_rows": len(after),
    }
    assert [(r["a"], r["s"], r["n"], r["r"]) for r in week] == sorted(open_keys)
    assert all(0.0 <= r["p_late"] <= 1.0 for r in week)
    assert all(r["expected_slip_days"] is not None and r["expected_slip_days"] >= 0 for r in week)
    assert all(r["model_version"] == "risk_test_v1" for r in week)
    for r in week:
        reasons = (r["top_reasons"] or "").split(";") if r["top_reasons"] else []
        assert len(reasons) <= 3 and set(reasons) <= set(FEATURES)
    assert any(r["top_reasons"] for r in week)
    untouched = [r for r in before if not (r["as_of"] == MONDAY and r["scored_by"] == HONEST)]
    assert [
        r for r in after if not (r["as_of"] == MONDAY and r["scored_by"] == HONEST)
    ] == untouched
    assert check_package(package).row_counts["risk_scores"] == len(after)


def test_scoring_is_idempotent_per_week_and_set(card: Path, package: Path) -> None:
    cfg = ScoreConfig(model_card=card)
    run_score(cfg, package, MONDAY)
    first = _scores(package)

    again = run_score(cfg, package, MONDAY)

    assert _scores(package) == first and again.counts["replaced"] == again.counts["scored"]


def test_another_weekday_reuses_the_weeks_scores(card: Path, package: Path) -> None:
    cfg = ScoreConfig(model_card=card)
    run_score(cfg, package, MONDAY)
    before = _scores(package)

    wednesday = run_score(cfg, package, date(2025, 6, 18))

    assert wednesday.skipped and wednesday.as_of == MONDAY and _scores(package) == before


def test_a_week_without_scores_is_caught_up(card: Path, package: Path) -> None:
    other = ScoreConfig(model_card=card, scored_by="v2_final_in_sample", model_version="override")
    (package / "contract" / cs.RISK_SCORES.file).unlink()  # no risk table at all yet

    result = run_score(other, package, date(2025, 6, 19))

    rows = _scores(package)
    assert not result.skipped and result.as_of == MONDAY and len(rows) == result.counts["scored"]
    assert {r["scored_by"] for r in rows} == {"v2_final_in_sample"}
    assert {r["model_version"] for r in rows} == {"override"}


def test_without_a_regressor_slip_days_stay_null(
    original: Path, package: Path, tmp_path: Path
) -> None:
    plain = train_card(original, tmp_path / "plain", regressor=False)

    run_score(ScoreConfig(model_card=plain), package, MONDAY)

    assert all(r["expected_slip_days"] is None for r in _week(_scores(package)))


def test_live_week_uses_the_current_receipts(card: Path, package: Path) -> None:
    live_monday = date(2026, 1, 5)  # after the export date (2025-12-31)

    result = run_score(ScoreConfig(model_card=card, include_overdue=True), package, live_monday)

    assert result.counts["scored"] == len(
        build_features(package, live_monday, include_overdue=True, live=True).keys
    )
    assert result.counts["scored"] > 0


def test_no_open_lines_scores_nothing(card: Path, package: Path) -> None:
    result = run_score(ScoreConfig(model_card=card), package, date(2031, 1, 6))

    assert result.counts["scored"] == 0


def test_features_exclude_overdue_lines_unless_asked(package: Path) -> None:
    without = build_features(package, MONDAY, include_overdue=False, live=False)
    with_overdue = build_features(package, MONDAY, include_overdue=True, live=False)
    assert set(without.keys) <= set(with_overdue.keys)
    assert without.table.column_names == list(FEATURES)


def test_unknown_categories_become_missing(card: Path, package: Path) -> None:
    loaded = load_card(card)
    rows = build_features(package, MONDAY, include_overdue=False, live=False)
    odd = loaded.model_copy(update={"categories": {"supplier_group": ["no-such-group"]}})

    matrix = encode(rows, odd)

    assert matrix.shape == (len(rows.keys), len(FEATURES))
    assert all(v != v for v in matrix[:, 0])  # NaN


def _card_with(card: Path, tmp_path: Path, **changes: Any) -> Path:
    raw = json.loads(card.read_text("utf-8"))
    raw = {k: v for k, v in {**raw, **changes}.items() if v is not None}
    for name in ("booster", "calibrator", "regressor"):
        if name in raw:
            raw[name] = str(card.parent / raw[name])
    out = tmp_path / "card.json"
    out.write_text(json.dumps(raw), encoding="utf-8")
    return out


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"features": ["qty", "em_n_delay"]}, "features not built by the nightly job"),
        ({"categories": {}}, "categorical features without categories"),
        ({"booster": "missing.json"}, "model file missing"),
    ],
)
def test_bad_cards_are_refused(
    card: Path, tmp_path: Path, changes: dict[str, Any], message: str
) -> None:
    with pytest.raises(ScoreError, match=message):
        load_card(_card_with(card, tmp_path, **changes))


def test_unreadable_card_is_refused(tmp_path: Path) -> None:
    bad = tmp_path / "card.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(ScoreError, match="unreadable"):
        load_card(bad)


def test_model_files_writable_by_others_are_refused(original: Path, tmp_path: Path) -> None:
    card = train_card(original, tmp_path / "m", regressor=False)
    (tmp_path / "m" / "risk_isotonic.joblib").chmod(0o666)
    with pytest.raises(ScoreError, match="writable by group or others"):
        load_card(card)


def test_a_model_version_is_required(original: Path, package: Path, tmp_path: Path) -> None:
    card = train_card(original, tmp_path / "m", regressor=False, version=None)
    with pytest.raises(ScoreError, match="model_version missing"):
        run_score(ScoreConfig(model_card=card), package, MONDAY)


def test_scored_by_must_be_a_contract_set(card: Path) -> None:
    with pytest.raises(ValueError, match="scored_by must be one of"):
        ScoreConfig(model_card=card, scored_by="my_set")


def test_missing_xgboost_is_reported(
    card: Path, package: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "xgboost", None)
    with pytest.raises(ScoreError, match="uv sync --extra risk"):
        run_score(ScoreConfig(model_card=card), package, MONDAY)
