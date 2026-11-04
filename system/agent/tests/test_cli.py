import json
from pathlib import Path

import pytest

from innova_agent import cli
from innova_agent.db import session_scope
from innova_agent.users import verify_credentials


def test_seed_synthetic_writes_manifest(tmp_path: Path) -> None:
    code = cli.main(
        [
            "seed-synthetic",
            "--out",
            str(tmp_path),
            "--suppliers",
            "3",
            "--lines",
            "20",
            "--emails",
            "120",
        ]
    )
    assert code == 0
    assert json.loads((tmp_path / "MANIFEST.json").read_text())["counts"]["po_lines"] == 20


@pytest.mark.db
def test_create_user_from_env_password(clean_db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("INNOVA_NEW_USER_PASSWORD", "a long enough password")
    assert (
        cli.main(
            ["create-user", "--email", "admin@innova.example", "--name", "Admin", "--role", "admin"]
        )
        == 0
    )
    with session_scope() as s:
        assert verify_credentials(s, "admin@innova.example", "a long enough password")


@pytest.mark.db
def test_create_user_reports_validation_errors(
    clean_db: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("INNOVA_NEW_USER_PASSWORD", "short")
    assert (
        cli.main(["create-user", "--email", "a@innova.example", "--name", "A", "--role", "planner"])
        == 1
    )
    assert "at least" in capsys.readouterr().err
