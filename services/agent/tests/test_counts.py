"""/counts: the sidebar badges equal the /today KPIs and the inbox length."""

from fastapi.testclient import TestClient

from tests import test_ui_api as base
from tests.test_ui_api import get

data_dir = base.data_dir  # same synthetic DATA_DIR fixture as the UI API tests
client = base.client


def test_counts_match_the_today_kpis(client: TestClient) -> None:
    for as_of in (base.AS_OF, "2025-03-14"):
        kpis = get(client, "/today", as_of=as_of)["kpis"]
        counts = get(client, "/counts", as_of=as_of)
        assert counts == {
            "as_of": as_of,
            "followups": kpis["to_approve"]["value"],
            "inbox": kpis["waiting_on_us"]["value"],
        }
        assert counts["inbox"] == len(get(client, "/inbox", as_of=as_of)["items"])
