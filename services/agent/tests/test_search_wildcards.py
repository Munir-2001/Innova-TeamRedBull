"""Search terms are matched literally: LIKE wildcards in them match nothing special."""

from fastapi.testclient import TestClient

from tests import test_ui_api as base
from tests.test_ui_api import get

data_dir = base.data_dir  # same synthetic DATA_DIR fixture as the UI API tests
client = base.client


def test_search_treats_like_wildcards_literally(client: TestClient) -> None:
    assert get(client, "/search", q="CMP")["lines"]
    for q in ("%%", "__", "%_"):
        result = get(client, "/search", q=q)
        assert result["lines"] == [] and result["items"] == [], q
