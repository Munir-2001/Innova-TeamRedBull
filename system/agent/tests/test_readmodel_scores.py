"""Model scores join PO lines on the full key (a, s, n, r); order_code is display-only."""

from datetime import date
from pathlib import Path

import duckdb
import pytest

from innova_agent.fixtures.scenario import GeneratorConfig
from innova_agent.fixtures.writer import write_dataset
from innova_agent.readmodel.store import DataStore, DataUnavailableError

AS_OF = date(2025, 9, 30)
PREDICTIONS = "model/predictions_test.parquet"


@pytest.fixture(scope="module")
def data_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("scores")
    write_dataset(GeneratorConfig(), out)
    return out


def _expected_scores(path: Path) -> dict[str, float]:
    rows = duckdb.sql(
        f"SELECT a, s, n, r, p_late_order_time FROM read_parquet('{path}')"  # noqa: S608
    ).fetchall()
    return {f"{a}-{s}-{n}-{r}": float(p) for a, s, n, r, p in rows}


def _scores(data_dir: Path) -> dict[str, float | None]:
    return {f.key: f.score for f in DataStore(data_dir).load_facts(AS_OF, with_downstream=False)}


def test_every_score_lands_on_its_own_line(data_dir: Path) -> None:
    expected = _expected_scores(data_dir / PREDICTIONS)
    scores = _scores(data_dir)

    assert expected, "synthetic data must contain scored lines"
    for key, p in expected.items():
        if key in scores:  # lines ordered after AS_OF are not loaded
            assert scores[key] == pytest.approx(p, abs=1e-6)
    unscored = [k for k, v in scores.items() if k not in expected]
    assert all(scores[k] is None for k in unscored)


def test_join_ignores_order_code_and_item(data_dir: Path, tmp_path: Path) -> None:
    scrambled = tmp_path / "scrambled"
    write_dataset(GeneratorConfig(), scrambled)
    path = scrambled / PREDICTIONS
    duckdb.sql(
        f"COPY (SELECT * REPLACE ('X' AS order_code, 'X' AS item) FROM read_parquet('{path}')) "  # noqa: S608
        f"TO '{path}.tmp' (FORMAT parquet)"
    )
    Path(f"{path}.tmp").replace(path)

    assert _scores(scrambled) == _scores(data_dir)


def test_predictions_without_the_full_key_are_rejected(tmp_path: Path) -> None:
    old = tmp_path / "old"
    write_dataset(GeneratorConfig(), old)
    path = old / PREDICTIONS
    duckdb.sql(
        f"COPY (SELECT * EXCLUDE (a, s, n, r) FROM read_parquet('{path}')) "  # noqa: S608
        f"TO '{path}.tmp' (FORMAT parquet)"
    )
    Path(f"{path}.tmp").replace(path)

    with pytest.raises(DataUnavailableError, match=r"\(a, s, n, r\)"):
        DataStore(old)


def test_only_the_current_predictions_file_is_read(data_dir: Path, tmp_path: Path) -> None:
    with_old = tmp_path / "with_old"
    write_dataset(GeneratorConfig(), with_old)
    current = with_old / PREDICTIONS
    old = with_old / "model/predictions_test_v1_ordercode_only.parquet"
    # The old export: same scores, no (a, s, n, r) key, scores shifted so a mix-up would show.
    duckdb.sql(
        "COPY (SELECT * EXCLUDE (a, s, n, r) REPLACE (0.999 AS p_late_order_time) "  # noqa: S608
        f"FROM read_parquet('{current}')) TO '{old}' (FORMAT parquet)"
    )

    assert _scores(with_old) == _scores(data_dir)
