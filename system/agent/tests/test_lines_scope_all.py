"""/lines?scope=all shows the same downstream counts as scope=open for open lines."""

from fastapi.testclient import TestClient

from tests import test_ui_api as base
from tests.test_ui_api import get

data_dir = base.data_dir  # same synthetic DATA_DIR fixture as the UI API tests
client = base.client


def test_scope_all_keeps_the_downstream_counts_of_open_lines(client: TestClient) -> None:
    open_rows = {r["key"]: r for r in get(client, "/lines", scope="open", limit=5000)["items"]}
    assert any(r["downstream"]["prod_orders"] for r in open_rows.values())
    all_rows = get(client, "/lines", scope="all", limit=5000)["items"]
    for row in all_rows:
        if row["key"] in open_rows:
            assert row["downstream"] == open_rows[row["key"]]["downstream"], row["key"]
