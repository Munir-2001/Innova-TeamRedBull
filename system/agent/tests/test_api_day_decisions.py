"""`GET /ui/day-decisions`: the latest planner action per item of the day, from the audit log
(synthetic package; the same rows the event's decision log reads)."""

from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from innova_agent.api import events as events_api
from innova_agent.api.main import create_app
from innova_agent.pipeline.models import DailyRun
from innova_agent.pipeline.run import run_daily_triage
from steps.shared.data.contract_data import ContractData
from tests.conftest import TEST_TOKEN
from tests.tools_helpers import make_package

ANCHOR = "2025-06-16"
HEADERS = {"X-Internal-Token": TEST_TOKEN}


@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_package(tmp_path_factory)


@pytest.fixture(scope="module")
def anchor_run(package_dir: Path) -> DailyRun:
    with ContractData(package_dir) as data:
        return run_daily_triage(data, date.fromisoformat(ANCHOR))


@pytest.fixture
def client(package_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("DATA_DIR", str(package_dir))
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    from tests.conftest import _clear_caches

    _clear_caches()
    events_api.clear_caches()
    yield TestClient(create_app())
    events_api.clear_caches()


def _latest(client: TestClient, **params: Any) -> dict[str, str]:
    response = client.get("/ui/day-decisions", headers=HEADERS, params={"as_of": ANCHOR, **params})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["as_of"] == ANCHOR
    return {row["key"]: row["planner_action"] for row in body["items"]}


def _decide(client: TestClient, key: str, event_key: str, action: str) -> None:
    response = client.post(
        f"/ui/events/{key}/decision",
        headers=HEADERS,
        params={"as_of": ANCHOR},
        json={"planner_action": action, "event_key": event_key, "reason": "t", "actor": "t"},
    )
    assert response.status_code == 200, response.text


@pytest.mark.db
def test_the_latest_decision_of_the_day_wins(
    clean_db: str, client: TestClient, anchor_run: DailyRun
) -> None:
    item = next(i for i in anchor_run.items if i.source == "announced")
    _decide(client, item.key, item.event_key, "accept")
    assert _latest(client)[item.key] == "accept"
    _decide(client, item.key, item.event_key, "reject")
    latest = _latest(client)
    assert latest[item.key] == "reject"
    # only decided items, and only keys of the day's run
    assert set(latest) <= {i.key for i in anchor_run.items}
    # another day reads its own rows: this day's decision is not there
    other = client.get("/ui/day-decisions", headers=HEADERS, params={"as_of": "2025-06-17"})
    assert other.status_code == 200
    assert all(row["event_key"] != item.event_key for row in other.json()["items"])


def test_needs_the_token_and_a_day_in_the_data(client: TestClient) -> None:
    assert client.get("/ui/day-decisions", params={"as_of": ANCHOR}).status_code == 401
    late = client.get("/ui/day-decisions", headers=HEADERS, params={"as_of": "2099-01-01"})
    assert late.status_code == 422
