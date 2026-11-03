"""DATA_DIR paths are SQL literals: a quote in the path must not break the store."""

import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from innova_agent.api import ui
from innova_agent.api.main import create_app
from tests import test_ui_api as base
from tests.test_ui_api import get

data_dir = base.data_dir  # same synthetic DATA_DIR fixture as the UI API tests
client = base.client


def test_data_dir_with_a_quote_in_its_path(
    data_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    quoted = tmp_path / "o'neil data"
    shutil.copytree(data_dir, quoted)
    monkeypatch.setenv("DATA_DIR", str(quoted))
    from tests.conftest import _clear_caches

    _clear_caches()
    ui._services.clear()
    try:
        assert get(TestClient(create_app()), "/lines", scope="open")["total"] > 0
    finally:
        ui._services.clear()
