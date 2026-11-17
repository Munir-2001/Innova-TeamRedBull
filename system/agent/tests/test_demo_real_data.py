"""Demo mode on a real package (#12, DEMO_REAL_DATA): tested on a COPY of the synthetic package
whose manifest is marked non-synthetic, never on real data.

Refused (409) by default; with DEMO_REAL_DATA=true the same demo works: cases from the data-driven
rules, the busiest 2025 day or DEMO_ANCHOR_DAY as anchor, the reset marker hides the cases'
decisions (append-only), and the logs carry counts and keys only.
"""

import json
import logging
import re
import shutil
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from innova_agent import demo
from innova_agent.api import demo as demo_api
from innova_agent.api import events as events_api
from innova_agent.api.main import create_app
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from innova_agent.pipeline.models import DailyRun, RunSummary
from steps.shared.contract import schema as cs
from tests.conftest import TEST_TOKEN

HEADERS = {"X-Internal-Token": TEST_TOKEN}
BUSIEST = "2025-06-16"  # the synthetic package's busiest 2025 day


@pytest.fixture(scope="module")
def real_copy(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A synthetic package copied to a temp dir and marked non-synthetic in its manifest."""
    src = tmp_path_factory.mktemp("synthetic")
    write_contract(ChainConfig(), src)
    out = tmp_path_factory.mktemp("marked-real") / "data"
    shutil.copytree(src, out)
    manifest = out / cs.CONTRACT_DIR / cs.MANIFEST
    loaded = json.loads(manifest.read_text("utf-8"))
    manifest.write_text(json.dumps({**loaded, "synthetic": False}), encoding="utf-8")
    return out


def _client(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, *, real: bool, anchor: str | None = None
) -> TestClient:
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    monkeypatch.setenv("DEMO_REAL_DATA", "true" if real else "false")
    if anchor:
        monkeypatch.setenv("DEMO_ANCHOR_DAY", anchor)
    else:
        monkeypatch.delenv("DEMO_ANCHOR_DAY", raising=False)
    from tests.conftest import _clear_caches

    _clear_caches()
    events_api.clear_caches()
    demo_api.clear_cache()
    return TestClient(create_app())


pytestmark = pytest.mark.usefixtures("silver")  # a package marked real opens only on silver


@pytest.fixture(autouse=True)
def _drop_caches() -> Iterator[None]:
    yield
    events_api.clear_caches()
    demo_api.clear_cache()


def test_refused_on_a_real_package_by_default(
    real_copy: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(real_copy, monkeypatch, real=False)
    assert client.get("/ui/demo-cases", headers=HEADERS).status_code == 409
    reset = client.post("/ui/demo/reset", headers=HEADERS, json={"actor": "t"})
    assert reset.status_code == 409
    meta = client.get("/ui/events-meta", headers=HEADERS).json()
    assert meta["synthetic"] is False and meta["demo_available"] is False


def test_real_data_demo_picks_cases_from_the_data(
    real_copy: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(real_copy, monkeypatch, real=True)
    meta = client.get("/ui/events-meta", headers=HEADERS).json()
    assert meta["synthetic"] is False and meta["demo_available"] is True
    seen: list[logging.LogRecord] = []
    handler = logging.Handler()
    handler.emit = seen.append  # type: ignore[method-assign]
    logger = logging.getLogger("innova_agent.api.demo")
    level = logger.level  # other tests may have configured logging at WARNING
    disabled = logger.disabled  # a logging (re)configuration may have disabled it
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.disabled = False
    try:
        body = client.get("/ui/demo-cases", headers=HEADERS).json()
    finally:
        logger.removeHandler(handler)
        logger.setLevel(level)
        logger.disabled = disabled
    records = [r for r in seen if r.getMessage() == "demo plan"]
    assert records
    logged = records[-1].__dict__
    assert logged["cases"] == 4 and logged["keys"] == [c["key"] for c in body["cases"]]
    assert logged["real_data"] is True
    # labels and logs: fixed templates with counts, event keys only (no supplier, no customer)
    templates = re.compile(
        r"^(Announced by the supplier: .*|Predicted late before any email \(our estimate\)"
        r"|High: \d+ customer lines? late|Accept: the delay hits no demand)$"
    )
    assert all(templates.match(c["label"]) for c in body["cases"])
    assert all(re.fullmatch(r"(announced|predicted)-\d+", k) for k in logged["keys"])


def test_anchor_day_from_the_setting(real_copy: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(real_copy, monkeypatch, real=True, anchor="2025-06-19")
    body = client.get("/ui/demo-cases", headers=HEADERS).json()
    assert body["anchor"] == "2025-06-19"
    outside = _client(real_copy, monkeypatch, real=True, anchor="2024-12-31")
    response = outside.get("/ui/demo-cases", headers=HEADERS)
    assert response.status_code == 409 and "outside the replay window" in response.text


def test_reset_on_real_data_is_an_appended_marker(
    real_copy: Path, monkeypatch: pytest.MonkeyPatch, clean_db: str
) -> None:
    client = _client(real_copy, monkeypatch, real=True)
    case = client.get("/ui/demo-cases", headers=HEADERS).json()["cases"][0]
    url = f"/ui/events/{case['key']}"
    params = {"as_of": case["as_of"]}

    def shown() -> int:
        out = client.get(f"{url}/decisions", headers=HEADERS, params=params).json()["items"]
        return len(out)

    before = shown()  # the audit log is shared and append-only: other tests' rows may be there
    logged = client.post(
        f"{url}/decision",
        headers=HEADERS,
        params=params,
        json={
            "planner_action": "accept",
            "event_key": case["event_key"],
            "reason": "demo",
            "actor": "t",
        },
    )
    assert logged.status_code == 200
    assert shown() == before + 1
    reset = client.post("/ui/demo/reset", headers=HEADERS, json={"actor": "t"}).json()
    assert reset["hidden"] >= 1 and case["key"] in reset["keys"]
    assert shown() == 0
    # with the setting off again the marker no longer hides anything on the real package
    off = _client(real_copy, monkeypatch, real=False)
    hidden_off = off.get(f"{url}/decisions", headers=HEADERS, params=params).json()["items"]
    assert len(hidden_off) >= 1


def test_a_role_without_a_match_is_reported_missing() -> None:
    """No predicted item on the scanned days: the plan lists the role as missing, no failure."""

    def run_of(day: date) -> DailyRun:
        summary = RunSummary(
            as_of=day,
            announced=0,
            predicted=0,
            link_by_hand=0,
            by_urgency={},
            by_proposal={},
            by_group={"late": 0, "confirmed": 0, "open_question": 0},
            risk_scoring_date=None,
            risk_selection="top_k=50",
        )
        return DailyRun(day, (), (), summary, None, None)  # type: ignore[arg-type]

    events = [{"event_id": 1, "as_of": date(2025, 6, 16)}]
    found = demo.plan(events, date(2025, 12, 31), date(2026, 11, 3), run_of)
    assert found.cases == () and found.missing == demo.ROLE_ORDER
    anchored = demo.plan(events, date(2025, 12, 31), date(2026, 11, 3), run_of, date(2025, 3, 3))
    assert anchored.anchor == date(2025, 3, 3)
    with pytest.raises(demo.DemoError):
        demo.plan(events, date(2025, 12, 31), date(2026, 11, 3), run_of, date(2026, 1, 2))


def test_an_empty_anchor_setting_means_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    from innova_agent.config import Settings

    monkeypatch.setenv("DEMO_ANCHOR_DAY", " ")
    assert Settings().demo_anchor_day is None
    monkeypatch.setenv("DEMO_ANCHOR_DAY", "2025-06-19")
    assert Settings().demo_anchor_day == date(2025, 6, 19)
    monkeypatch.delenv("DEMO_REAL_DATA", raising=False)
    assert Settings().demo_real_data is False
