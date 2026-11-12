"""The agent's today is the Italian business date, the same clock the web app uses."""

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from innova_agent.api import ui
from steps.shared.workdays import today_in_rome
from tests import test_ui_api as base
from tests.test_ui_api import get

data_dir = base.data_dir  # same synthetic DATA_DIR fixture as the UI API tests
client = base.client

ROME = ZoneInfo("Europe/Rome")
HEADERS = base.HEADERS


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        (datetime(2025, 6, 30, 22, 30, tzinfo=UTC), date(2025, 7, 1)),  # CEST, UTC+2
        (datetime(2025, 12, 31, 23, 15, tzinfo=UTC), date(2026, 1, 1)),  # CET, UTC+1
        (datetime(2025, 12, 31, 22, 59, tzinfo=UTC), date(2025, 12, 31)),
    ],
)
def test_today_in_rome(now: datetime, expected: date) -> None:
    assert today_in_rome(now) == expected


def test_web_as_of_is_accepted_just_after_midnight_in_rome(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """00:30 in Rome is still the previous day in UTC: the web's as_of must be accepted."""
    rome_after_midnight = datetime(2025, 7, 1, 0, 30, tzinfo=ROME)
    assert rome_after_midnight.astimezone(UTC).date() == date(2025, 6, 30)
    monkeypatch.setattr(ui, "today_in_rome", lambda: today_in_rome(rome_after_midnight))
    ok = client.get("/lines", headers=HEADERS, params={"as_of": "2025-07-01"})
    assert ok.status_code == 200
    late = client.get("/lines", headers=HEADERS, params={"as_of": "2025-07-02"})
    assert late.status_code == 422
    assert get(client, "/ui/meta", as_of=None)["today"] == "2025-07-01"
