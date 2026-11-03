"""`innova-agent bench` (`innova_agent.bench`): the steps run in-process on a tiny real-scale
package, the whole bench with an in-process runner, the report (aggregates only) and the CLI."""

from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import pytest

from innova_agent import bench, cli
from innova_agent.api import events as events_api
from innova_agent.fixtures.chain_scale import ScaleConfig, write_scaled_contract

CFG = ScaleConfig(factor=0.005)
ENV = {
    "DATA_DIR": "unset",
    "INTERNAL_API_TOKEN": "unset",
    "LLM_PROVIDER": "fake",
    "ASSISTANT_MODE": "rules",
    "LOG_LEVEL": "WARNING",
}


@pytest.fixture(scope="module")
def tiny(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("bench")
    write_scaled_contract(CFG, out)
    return out


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The API steps set environment variables: restore them afterwards."""
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    yield
    events_api.clear_caches()


def in_process(step: str, args: dict[str, Any]) -> bench.Result:
    return bench.child(step, {**args, "repeat": 2} if "repeat" in args else args)


def test_helpers(tiny: Path) -> None:
    assert bench.busiest_day(tiny) == CFG.anchor
    assert bench.week_of(date(2025, 6, 18), date(2025, 12, 31)) == [
        date(2025, 6, d) for d in range(16, 21)
    ]
    assert bench.week_of(date(2025, 12, 31), date(2025, 12, 31)) == [
        date(2025, 12, 29),
        date(2025, 12, 30),
        date(2025, 12, 31),
    ]
    assert bench.percentile([], 0.95) == 0.0
    assert bench.percentile([3.0, 1.0, 2.0], 0.5) == 2.0
    assert bench.percentile([float(k) for k in range(1, 21)], 0.95) == 19.0
    assert bench.peak_rss_mb() > 0


def test_busiest_day_needs_events(tmp_path: Path) -> None:
    (tmp_path / "contract").mkdir()
    path = tmp_path / "contract" / "delay_events.parquet"
    with duckdb.connect() as con:
        con.execute(f"COPY (SELECT DATE '2025-01-01' AS sent_date WHERE false) TO '{path}'")
    with pytest.raises(ValueError, match="no delay events"):
        bench.busiest_day(tmp_path)


def test_impact_and_daily_steps(tiny: Path) -> None:
    impact = bench.child("impact", {"data_dir": str(tiny), "mode": "risk"})
    assert impact["mode"] == "risk" and impact["events"] > 0 and impact["wall_s"] >= 0
    daily = bench.child("daily", {"data_dir": str(tiny), "day": CFG.anchor.isoformat()})
    assert daily["busy_day_items"] > 0 and daily["week_days"] == 5
    assert daily["week_total_s"] >= daily["week_max_day_s"] >= 0


def test_child_refuses_unknown_steps(tiny: Path) -> None:
    with pytest.raises(ValueError, match="needs a day"):
        bench.child("daily", {"data_dir": str(tiny)})
    with pytest.raises(ValueError, match="unknown bench step"):
        bench.child("nope", {"data_dir": str(tiny), "day": "2025-06-16"})


def test_api_step_fails_loudly_on_an_error(tiny: Path, env: None) -> None:
    args = {"data_dir": str(tiny), "day": "2025-06-16", "endpoint": "detail", "repeat": 1}
    with pytest.raises(RuntimeError, match="detail: HTTP 404"):
        bench.child("api", {**args, "keys": ["announced-0"]})


def test_whole_bench_in_process(tiny: Path, env: None) -> None:
    result = bench.run_bench(bench.BenchConfig(tiny, repeat=2), runner=in_process)
    assert result["day"] == CFG.anchor.isoformat()
    assert set(result["api"]) == set(bench.ENDPOINTS)
    assert all(a["n"] == 2 for a in result["api"].values())
    assert "_keys" not in result["api"]["events"]  # no key leaves the bench
    assert result["targets"] == {"nightly_under_120s": True, "api_warm_p95_under_1s": True}
    text = bench.render(result, {"po_lines": 10})
    assert "| impact-run announced: wall / peak RSS |" in text and "met" in text


def test_bench_without_items_skips_the_item_endpoints(tiny: Path, env: None) -> None:
    def runner(step: str, args: dict[str, Any]) -> bench.Result:
        out = in_process(step, args)
        out.pop("_keys", None)
        return out

    result = bench.run_bench(bench.BenchConfig(tiny, date(2025, 6, 16), 2), runner=runner)
    assert result["api"]["detail"] == {"endpoint": "detail", "skipped": True}
    assert "API detail" not in bench.render(result, {})


def test_cli_bench(tiny: Path, tmp_path: Path, env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    real = bench.run_bench
    monkeypatch.setattr(bench, "run_bench", lambda cfg: real(cfg, runner=in_process))
    out = tmp_path / "out"
    assert cli.main(["bench", "--data-dir", str(tiny), "--out", str(out), "--repeat", "2"]) == 0
    assert (out / "bench.json").is_file() and (out / "bench.md").is_file()
    inside = ["bench", "--data-dir", str(tiny), "--out", str(tiny / "x")]
    assert cli.main(inside) == 1  # never writes into the data dir
    assert cli.main(["bench", "--data-dir", str(tmp_path / "none"), "--out", str(out)]) == 1


def test_cli_bench_reports_a_failed_step(
    tiny: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(_cfg: bench.BenchConfig) -> bench.Result:
        raise RuntimeError("bench step impact failed (exit 1)")

    monkeypatch.setattr(bench, "run_bench", broken)
    args = ["bench", "--data-dir", str(tiny), "--out", str(tmp_path), "--day", "2025-06-16"]
    assert cli.main(args) == 1
