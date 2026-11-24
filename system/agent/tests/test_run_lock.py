"""The nightly run lock (`steps/shared/stores/lock.py`) and the CLI's Rome default day."""

import argparse
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import yaml

from innova_agent.nightly import cli as nightly_cli
from innova_agent.nightly.runner import RunOutcome, run_nightly
from steps.shared.nightly.config import NightlyConfig
from steps.shared.stores.lock import LOCK_FILE, RunLockedError, exclusive

AS_OF = date(2025, 6, 16)


def test_a_second_holder_is_refused_and_the_lock_is_freed(tmp_path: Path) -> None:
    lock = tmp_path / "root" / LOCK_FILE
    with (
        exclusive(lock),
        pytest.raises(RunLockedError, match="another run holds"),
        exclusive(lock),
    ):
        pass
    with exclusive(lock):  # freed on exit
        pass


def test_the_lock_is_freed_after_an_exception(tmp_path: Path) -> None:
    lock = tmp_path / LOCK_FILE
    with pytest.raises(ValueError), exclusive(lock):
        raise ValueError("boom")
    with exclusive(lock):
        pass


def _cfg(tmp_path: Path) -> NightlyConfig:
    # no export section: a score-only night fails at once (no current package), without data
    return NightlyConfig.model_validate(
        {"output_root": str(tmp_path / "out"), "score": {"model_card": str(tmp_path / "c")}}
    )


def test_a_second_nightly_is_refused_and_writes_nothing(tmp_path: Path) -> None:
    cfg = _cfg(tmp_path)
    with exclusive(cfg.output_root / LOCK_FILE), pytest.raises(RunLockedError):
        run_nightly(cfg, ("score",), AS_OF)
    assert sorted(p.name for p in cfg.output_root.iterdir()) == [LOCK_FILE]


def test_the_nightly_frees_the_lock_after_a_failed_run(tmp_path: Path) -> None:
    cfg = _cfg(tmp_path)
    assert not run_nightly(cfg, ("score",), AS_OF).ok  # no current package to score
    with exclusive(cfg.output_root / LOCK_FILE):  # free again
        pass


def test_the_cli_reports_a_locked_run(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cfg = _cfg(tmp_path)
    path = tmp_path / "nightly.yaml"
    path.write_text(yaml.safe_dump(cfg.model_dump(mode="json")), encoding="utf-8")
    with exclusive(cfg.output_root / LOCK_FILE):
        code = nightly_cli._run(argparse.Namespace(config=str(path), steps="score", as_of=None))
    assert code == 2 and "another run holds" in capsys.readouterr().err


def test_the_default_day_is_today_in_rome(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def fake_run(cfg: NightlyConfig, steps: tuple[str, ...], as_of: date) -> RunOutcome:
        seen["as_of"] = as_of
        return RunOutcome(run_id="r", ok=True)

    monkeypatch.setattr("steps.shared.workdays.today_in_rome", lambda: date(2026, 11, 17))
    monkeypatch.setattr("innova_agent.nightly.runner.run_nightly", fake_run)
    path = tmp_path / "nightly.yaml"
    path.write_text(yaml.safe_dump(_cfg(tmp_path).model_dump(mode="json")), encoding="utf-8")
    assert nightly_cli._run(argparse.Namespace(config=str(path), steps="score", as_of=None)) == 0
    assert seen["as_of"] == date(2026, 11, 17)
