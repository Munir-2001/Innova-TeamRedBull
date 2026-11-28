"""The real-scale synthetic generator (`fixtures.chain_scale`) on a tiny factor: the package passes
the contract check, the row ratios follow the real export's, the busy day and the weekly risk
lists are there, it is deterministic, and it refuses a folder holding a real package."""

import json
from pathlib import Path

import duckdb
import pytest

from innova_agent import cli
from innova_agent.fixtures.chain_scale import REAL, ScaleConfig, write_scaled_contract
from innova_agent.fixtures.writer import RealDataGuardError
from steps.shared.contract import schema as cs
from steps.shared.contract.reader import check_package

FACTOR = 0.01
REAL_COMPONENTS_PER_ORDER = 4_300_000 / 93_000
REAL_CUSTOMER_LINES_PER_ORDER = 131_000 / 93_000


@pytest.fixture(scope="module")
def scaled(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict[str, int]]:
    out = tmp_path_factory.mktemp("scaled")
    return out, write_scaled_contract(ScaleConfig(factor=FACTOR), out)


def _sql(out: Path, table: str, select: str, rest: str = "") -> list[tuple[object, ...]]:
    path = out / cs.CONTRACT_DIR / cs.BY_NAME[table].file
    with duckdb.connect() as con:
        sql = f"SELECT {select} FROM read_parquet(?) {rest}"
        return con.execute(sql, [str(path)]).fetchall()


def test_the_package_passes_the_contract_check(scaled: tuple[Path, dict[str, int]]) -> None:
    out, counts = scaled
    package = check_package(out)
    assert package.synthetic
    assert package.row_counts == counts
    # every table but the optional email_bodies (demo text, not generated at real scale) and
    # email_ids (the listener's dedup map, contract B17: not generated)
    assert set(counts) == {t.name for t in cs.TABLES} - {cs.EMAIL_BODIES.name, cs.EMAIL_IDS.name}
    assert package.warnings == ()  # every link points at a row


def test_row_counts_follow_the_real_ratios(scaled: tuple[Path, dict[str, int]]) -> None:
    _out, counts = scaled
    orders = counts["production_orders"]
    assert counts["customer_lines"] == round(REAL["customer_lines"] * FACTOR)
    assert counts["delay_events"] == round(REAL["delay_events"] * FACTOR)
    assert orders == pytest.approx(REAL["production_orders"] * FACTOR, rel=0.15)
    assert counts["po_lines"] == pytest.approx(REAL["po_lines"] * FACTOR, rel=0.25)
    per_order = counts["production_components"] / orders
    assert per_order == pytest.approx(REAL_COMPONENTS_PER_ORDER, rel=0.15)
    assert counts["customer_lines"] / orders == pytest.approx(
        REAL_CUSTOMER_LINES_PER_ORDER, rel=0.15
    )


def test_busy_day_and_weekly_risk_lists(scaled: tuple[Path, dict[str, int]]) -> None:
    out, _counts = scaled
    cfg = ScaleConfig(factor=FACTOR)
    days = _sql(out, "delay_events", "sent_date, count(*)", "GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 1")
    assert days[0] == (cfg.anchor, cfg.busy_count(cfg.counts()["delay_events"]))
    sets = dict(_sql(out, "risk_scores", "scored_by, min(as_of)", "GROUP BY 1"))
    assert set(sets) == cs.RISK_SCORED_BY
    assert sets["tuned_train_only"] >= cfg.honest_from
    mondays = _sql(out, "risk_scores", "DISTINCT dayofweek(as_of)")
    assert mondays == [(1,)]
    weeks = _sql(out, "risk_scores", "as_of, scored_by, count(*)", "GROUP BY 1, 2")
    assert 0 < max(int(str(c)) for _d, _s, c in weeks) <= round(REAL["risk_per_week"] * FACTOR)


def test_common_parts_feed_many_orders(scaled: tuple[Path, dict[str, int]]) -> None:
    out, counts = scaled
    top = _sql(
        out,
        "production_components",
        "component, count(DISTINCT n)",
        "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
    )
    assert int(str(top[0][1])) > 0.5 * counts["production_orders"]


def test_same_seed_same_package(tmp_path: Path, scaled: tuple[Path, dict[str, int]]) -> None:
    out, counts = scaled
    again = write_scaled_contract(ScaleConfig(factor=FACTOR), tmp_path)
    assert again == counts
    for table in ("po_lines", "delay_events", "risk_scores"):
        assert _sql(tmp_path, table, "*") == _sql(out, table, "*")


def test_refuses_a_real_package(tmp_path: Path) -> None:
    root = tmp_path / cs.CONTRACT_DIR
    root.mkdir()
    (root / cs.MANIFEST).write_text(json.dumps({"synthetic": False}), encoding="utf-8")
    with pytest.raises(RealDataGuardError):
        write_scaled_contract(ScaleConfig(factor=FACTOR), tmp_path)


def test_cli_seed_real_scale(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    args = ["seed-synthetic", "--scale", "real", "--scale-factor", "0.005", "--out", str(tmp_path)]
    assert cli.main(args) == 0
    manifest = json.loads((tmp_path / cs.CONTRACT_DIR / cs.MANIFEST).read_text("utf-8"))
    assert manifest["synthetic"] is True and manifest["scale_factor"] == 0.005
    assert not (tmp_path / "innova_analytics.duckdb").exists()  # contract package only
    assert "production_components" in capsys.readouterr().out
