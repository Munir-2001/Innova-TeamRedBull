"""Customer deliveries at risk (`GET /ui/customer-impact`, the review's B6) on the synthetic
package: the lines are exactly the day run's links grouped by customer line, "late" is the
engine's rule, the order is late first and tightest margin first, and the as_of and token rules
of the events API hold. Assertions on counts, keys and dates only."""

from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from innova_agent.api import events as events_api
from innova_agent.api.customers import _later, _tighter, _weakest, customer_lines
from innova_agent.api.main import create_app
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from innova_agent.pipeline.models import DailyRun
from innova_agent.pipeline.run import run_daily_triage
from steps.s09_proposal.value import late_links
from steps.shared.data.contract_data import ContractData
from tests.conftest import TEST_TOKEN

ANCHOR = "2025-06-16"
HEADERS = {"X-Internal-Token": TEST_TOKEN}


@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("customers-contract")
    write_contract(ChainConfig(), out)
    return out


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


def get(client: TestClient, **params: Any) -> Any:
    response = client.get(
        "/ui/customer-impact", headers=HEADERS, params={"as_of": ANCHOR, **params}
    )
    assert response.status_code == 200, response.text
    return response.json()


def _rows(run: DailyRun) -> list[dict[str, Any]]:
    return [link.model_dump() for item in run.items for link in item.impact.links]


def test_needs_the_token_and_a_day_in_the_data(client: TestClient) -> None:
    assert client.get("/ui/customer-impact", params={"as_of": ANCHOR}).status_code == 401
    assert client.get("/ui/customer-impact", headers=HEADERS).status_code == 422
    after = ChainConfig().export_date.replace(year=ChainConfig().export_date.year + 1)
    response = client.get("/ui/customer-impact", headers=HEADERS, params={"as_of": str(after)})
    assert response.status_code == 422


def test_lines_are_the_runs_links_grouped_by_customer_line(
    client: TestClient, anchor_run: DailyRun
) -> None:
    body = get(client)
    rows = _rows(anchor_run)
    linked = {(r["ca"], r["cn"], r["cr"]) for r in rows if r["cn"] is not None}
    late = {(r["ca"], r["cn"], r["cr"]) for r in late_links(rows) if r["cn"] is not None}
    assert body["total"] == len(linked) == len(body["items"])
    assert body["late"] == len(late) > 0
    assert {(c["ca"], c["cn"], c["cr"]) for c in body["items"] if c["late"]} == late
    assert sum(c["links"] for c in body["items"]) == sum(1 for r in rows if r["cn"] is not None)


def test_each_items_late_lines_match_its_customer_lines_hit(anchor_run: DailyRun) -> None:
    lines = customer_lines(anchor_run)
    for item in anchor_run.items:
        late_here = [c for c in lines if any(i.key == item.key and i.late for i in c.items)]
        assert len(late_here) == item.impact.summary.customer_lines_hit, item.key


def test_order_is_late_first_then_tightest_margin(client: TestClient) -> None:
    items = get(client)["items"]
    flags = [c["late"] for c in items]
    assert flags == sorted(flags, reverse=True)
    late = [c["worst_slack"] for c in items if c["late"]]
    assert late == sorted(late) and all(s < 0 for s in late)


def test_a_line_carries_its_worst_margin_and_latest_completion(anchor_run: DailyRun) -> None:
    rows = _rows(anchor_run)
    for line in customer_lines(anchor_run):
        mine = [r for r in rows if (r["ca"], r["cn"], r["cr"]) == (line.ca, line.cn, line.cr)]
        slacks = [r["customer_slack"] for r in mine if r["customer_slack"] is not None]
        ends = [r["new_completion"] for r in mine if r["new_completion"] is not None]
        assert line.links == len(mine)
        assert line.worst_slack == (min(slacks) if slacks else None)
        assert line.new_completion == (max(ends) if ends else None)
        assert line.items, "every line names the items that reach it"


def test_limit_keeps_the_totals(client: TestClient) -> None:
    full = get(client)
    cut = get(client, limit=1)
    assert len(cut["items"]) == 1 and cut["total"] == full["total"] and cut["late"] == full["late"]
    assert cut["items"][0] == full["items"][0]


@pytest.mark.parametrize(
    ("fn", "a", "b", "want"),
    [
        (_weakest, "high", "low", "low"),
        (_weakest, "medium", "high", "medium"),
        (_weakest, None, "high", "high"),
        (_weakest, "low", None, "low"),
        (_tighter, -2.0, 3.0, -2.0),
        (_tighter, None, 3.0, 3.0),
        (_tighter, 1.0, None, 1.0),
        (_later, date(2025, 1, 2), date(2025, 1, 1), date(2025, 1, 2)),
        (_later, None, date(2025, 1, 1), date(2025, 1, 1)),
        (_later, None, None, None),
    ],
)
def test_merge_rules(fn: Any, a: Any, b: Any, want: Any) -> None:
    assert fn(a, b) == want
