"""Impact-events API (#11) over the synthetic contract package: auth and as_of rules, the cards
equal the daily run, filters, modes, detail and links, no truth column and no email text, the
decision write (one audit row) and the run cache. Assertions on counts, keys and dates only."""

import threading
import time
from collections.abc import Iterator
from dataclasses import replace as dc_replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from innova_agent import db
from innova_agent.api import events as events_api
from innova_agent.api.localize import reason_text, trace_text
from innova_agent.api.main import create_app
from innova_agent.config import Settings
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from innova_agent.models import AuditLog
from innova_agent.pipeline.models import DailyRun
from innova_agent.pipeline.run import last_day_with_items, run_daily_triage
from innova_agent.tools.context import DECISION_ACTION
from steps.s03_po_line.groups import PLANNER_GROUPS, planner_group
from steps.shared.data.contract_data import ContractData
from steps.shared.workdays import add_working_days
from tests.conftest import TEST_TOKEN

ANCHOR = "2025-06-16"
HEADERS = {"X-Internal-Token": TEST_TOKEN}
CARD_FIELDS = ("urgency", "priority", "worst_slack", "short_qty")


@pytest.fixture(scope="session")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("events-contract")
    write_contract(ChainConfig(), out)
    return out


@pytest.fixture(scope="session")
def anchor_run(package_dir: Path) -> DailyRun:
    with ContractData(package_dir) as data:
        return run_daily_triage(data, date.fromisoformat(ANCHOR))


def _client(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    from tests.conftest import _clear_caches

    _clear_caches()
    events_api.clear_caches()
    yield TestClient(create_app())
    events_api.clear_caches()


@pytest.fixture
def client(package_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    yield from _client(package_dir, monkeypatch)


def get(client: TestClient, path: str, as_of: str | None = ANCHOR, **params: Any) -> Any:
    query = {**params, **({"as_of": as_of} if as_of else {})}
    response = client.get(path, headers=HEADERS, params=query)
    assert response.status_code == 200, response.text
    return response.json()


def _paths(value: Any, path: tuple[str, ...] = ()) -> list[tuple[str, ...]]:
    """Every key of a JSON value, with the keys above it."""
    if isinstance(value, dict):
        out = []
        for k, inner in value.items():
            out += [(*path, k), *_paths(inner, (*path, k))]
        return out
    if isinstance(value, list):
        return [p for inner in value for p in _paths(inner, path)]
    return []


def assert_clean(payload: Any) -> None:
    """No truth column at any depth; the only `body` is our own draft (never an email text)."""
    paths = _paths(payload)
    assert not [p for p in paths if p[-1].startswith("t_")]
    assert all("draft" in p[:-1] for p in paths if p[-1] == "body")
    assert not [p for p in paths if p[-1] in ("email_body", "body_text", "subject_raw")]


def _first(run: DailyRun, source: str) -> str:
    return next(i.key for i in run.items if i.source == source)


# ---------------------------------------------------------------- auth, as_of, data
def test_every_endpoint_requires_the_internal_token(client: TestClient) -> None:
    paths = ("/ui/events", "/ui/events/x", "/ui/events/x/links", "/ui/events/x/decisions")
    for path in (*paths, "/ui/events-meta"):
        assert client.get(path).status_code == 401, path
    assert client.post("/ui/events/x/decision", json={}).status_code == 401


def test_as_of_in_the_future_or_after_the_export_is_refused(client: TestClient) -> None:
    future = (date.today() + timedelta(days=1)).isoformat()
    after_export = (ChainConfig().export_date + timedelta(days=1)).isoformat()
    for as_of in (future, after_export):
        response = client.get("/ui/events", headers=HEADERS, params={"as_of": as_of})
        assert response.status_code == 422, as_of


def test_no_contract_package_is_503(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for c in _client(tmp_path, monkeypatch):
        response = c.get("/ui/events", headers=HEADERS, params={"as_of": ANCHOR})
        assert response.status_code == 503
        assert response.json()["detail"] == "contract package unavailable"


def test_meta(client: TestClient) -> None:
    meta = get(client, "/ui/events-meta", as_of=None)
    assert meta["export_date"] == ChainConfig().export_date.isoformat()
    # the fixtures carry no run_date: the last complete day is the export date
    assert meta["data_through"] is None and meta["last_complete_day"] == meta["export_date"]
    assert meta["synthetic"] is True and "delay_events" in meta["tables"]
    assert meta["risk"] == {"scored_by": "tuned_train_only", "selection": "top_k=50"}
    # the fixtures' last day still has open predicted lines: Today opens on it
    assert meta["last_day_with_items"] == meta["last_complete_day"]


def test_meta_is_a_replay_unless_app_mode_is_live(
    package_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for c in _client(package_dir, monkeypatch):
        meta = get(c, "/ui/events-meta", as_of=None)
        assert meta["mode"] == "replay" and meta["live"] is None
    monkeypatch.setenv("APP_MODE", "live")
    for c in _client(package_dir, monkeypatch):
        live = get(c, "/ui/events-meta", as_of=None)["live"]
        assert set(live) == {"updated_at", "age_workdays", "stale_feeds", "stale"}
        # the fixtures' export lies in the past: many working days old, so stale
        assert live["age_workdays"] > 1 and live["stale"] is True
        assert all(":" not in feed for feed in live["stale_feeds"])


@pytest.mark.parametrize(
    ("age", "feeds", "limit", "stale"),
    [(0, (), 1, False), (1, (), 1, False), (2, (), 1, True), (0, ("mrp_pegging: x",), 1, True)],
)
def test_live_status_rules(
    package_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    age: int,
    feeds: tuple[str, ...],
    limit: int,
    stale: bool,
) -> None:
    with ContractData(package_dir) as data:
        today = add_working_days(data.export_date, age)
        monkeypatch.setattr(events_api, "today_in_rome", lambda: today)
        monkeypatch.setattr(data, "_package", dc_replace(data.package, stale=feeds))
        settings = Settings(_env_file=None, live_stale_workdays=limit)
        status = events_api._live_status(data, settings)
    assert (status.age_workdays, status.stale) == (age, stale)
    assert status.stale_feeds == tuple(f.split(":")[0] for f in feeds)


def test_meta_default_day_is_the_last_day_with_items(
    package_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No predicted line (top_k=0): the last complete day is empty, the default day is the last
    email day before it, computed once per data version."""
    monkeypatch.setenv("RISK_TOP_K", "0")
    calls: list[date] = []

    def counted(data: Any, through: date, options: Any) -> date | None:
        calls.append(through)
        return last_day_with_items(data, through, options)

    monkeypatch.setattr(events_api, "last_day_with_items", counted)
    for c in _client(package_dir, monkeypatch):
        first = get(c, "/ui/events-meta", as_of=None)
        again = get(c, "/ui/events-meta", as_of=None)
        day = first["last_day_with_items"]
        assert day is not None and day < first["last_complete_day"] and again == first
        assert get(c, "/ui/events", as_of=day)["items"]
        assert not get(c, "/ui/events", as_of=first["last_complete_day"])["items"]
        assert calls == [date.fromisoformat(first["last_complete_day"])]


# ---------------------------------------------------------------- the list equals the run
def test_cards_equal_the_daily_run(client: TestClient, anchor_run: DailyRun) -> None:
    body = get(client, "/ui/events")
    assert len(body["items"]) == len(anchor_run.items)
    assert [c["key"] for c in body["items"]] == [i.key for i in anchor_run.items]
    assert {c["source"] for c in body["items"]} == {"announced", "predicted"}
    assert body["summary"] == anchor_run.summary.model_dump(mode="json")
    for card, item in zip(body["items"], anchor_run.items, strict=True):
        assert card["urgency"] == item.urgency and card["action"] == item.proposal.action
        assert card["priority"] == item.priority and card["worst_slack"] == item.margin
        assert card["short_qty"] == item.impact.summary.short_qty
        assert card["estimated"] is (item.source == "predicted" or item.arrival.estimated)
        assert (card["p_late"] is None) is (item.source == "announced")
    assert_clean(body)


def test_source_filter_and_limit(client: TestClient, anchor_run: DailyRun) -> None:
    predicted = get(client, "/ui/events", source="predicted")["items"]
    expected = [i.key for i in anchor_run.items if i.source == "predicted"]
    assert [c["key"] for c in predicted] == expected
    assert [c["key"] for c in get(client, "/ui/events", limit=3)["items"]] == [
        i.key for i in anchor_run.items[:3]
    ]
    bad = client.get("/ui/events", headers=HEADERS, params={"as_of": ANCHOR, "source": "x"})
    assert bad.status_code == 422


def test_with_slip_never_arrives_earlier(client: TestClient) -> None:
    announced = {c["key"]: c for c in get(client, "/ui/events")["items"]}
    slipped = {c["key"]: c for c in get(client, "/ui/events", mode="with_slip")["items"]}
    assert set(announced) == set(slipped)
    for key, card in announced.items():
        assert slipped[key]["new_arrival"] >= card["new_arrival"], key
    assert any(slipped[k]["delay_days"] != c["delay_days"] for k, c in announced.items())


def test_planner_group_on_cards_counts_and_filter(client: TestClient, anchor_run: DailyRun) -> None:
    body = get(client, "/ui/events")
    for card, item in zip(body["items"], anchor_run.items, strict=True):
        event = item.event
        assert card["group"] == item.group
        # the default run is announced: its arrival is the one the group compares
        arrives = max(part.on for part in item.arrival.arrivals)
        assert item.group == planner_group(event.event_type, arrives, event.d_original)
    counts = {g: sum(c["group"] == g for c in body["items"]) for g in PLANNER_GROUPS}
    assert body["summary"]["by_group"] == counts
    assert counts["late"] > 0 and counts["confirmed"] > 0  # the synthetic day has both
    late = get(client, "/ui/events", group="late")
    assert [c["key"] for c in late["items"]] == [
        i.key for i in anchor_run.items if i.group == "late"
    ]
    assert late["summary"]["by_group"] == counts  # counted before the filter
    both = get(client, "/ui/events", group="confirmed", source="announced")["items"]
    assert [c["key"] for c in both] == [
        i.key for i in anchor_run.items if i.group == "confirmed" and i.source == "announced"
    ]
    bad = client.get("/ui/events", headers=HEADERS, params={"as_of": ANCHOR, "group": "x"})
    assert bad.status_code == 422


# ---------------------------------------------------------------- detail and links
@pytest.mark.parametrize("source", ["announced", "predicted"])
def test_detail_and_links(client: TestClient, anchor_run: DailyRun, source: str) -> None:
    key = _first(anchor_run, source)
    item = next(i for i in anchor_run.items if i.key == key)
    detail = get(client, f"/ui/events/{key}")
    assert detail["key"] == key and detail["source"] == source
    assert tuple(detail["tools_called"]) == item.tools_called
    # the machine fields are byte-identical to the run's item; `text` and `item_descriptions`
    # only add display text (no item reference in the synthetic package: no description)
    text = detail.pop("text")
    assert detail.pop("item_descriptions") == {}
    assert detail == item.model_dump(mode="json")
    assert text["reason"] == reason_text(item.proposal.reason).model_dump()
    assert text["trace"] == [trace_text(line).model_dump() for line in item.proposal.trace]
    assert text["reason"]["it"] != item.proposal.reason  # a known template: really translated
    assert all(t["it"] != line for t, line in zip(text["trace"], item.proposal.trace, strict=True))
    if source == "predicted":
        assert item.predicted is not None
        assert [r["en"] for r in text["top_reasons"]] != list(item.predicted.top_reasons)
    else:
        assert text["top_reasons"] is None
    # post-parity: the working-day and value fields reach the detail
    summary = detail["impact"]["summary"]
    for field in ("max_delay_working_days", "value_customers_late", "value_po_delayed"):
        assert field in summary
    assert summary["value_po_delayed"] is not None  # the synthetic PO lines carry a value
    assert all(
        {"delay_working_days", "slack_working_days", "customer_line_value"} <= set(link)
        for link in detail["impact"]["links"]
    )
    links = get(client, f"/ui/events/{key}/links")
    assert links["event_id"] == item.event_id
    assert links["items"] == [link.model_dump(mode="json") for link in item.impact.links]
    assert_clean(detail)
    assert_clean(links)


def test_unknown_key_is_404(client: TestClient) -> None:
    for path in ("/ui/events/announced-999999", "/ui/events/announced-999999/links"):
        response = client.get(path, headers=HEADERS, params={"as_of": ANCHOR})
        assert response.status_code == 404, path


def test_a_day_before_the_email_has_none_of_its_events(
    client: TestClient, anchor_run: DailyRun
) -> None:
    announced = {i.key for i in anchor_run.items if i.source == "announced"}
    before = (date.fromisoformat(ANCHOR) - timedelta(days=1)).isoformat()
    keys = {c["key"] for c in get(client, "/ui/events", as_of=before)["items"]}
    assert announced and not announced & keys


# ---------------------------------------------------------------- decision
def _decisions(event_key: str) -> int:
    with db.session_scope() as session:
        return (
            session.scalar(
                select(func.count())
                .select_from(AuditLog)
                .where(AuditLog.action == DECISION_ACTION, AuditLog.entity_id == event_key)
            )
            or 0
        )


def test_decision_writes_one_audit_row(
    clean_db: str, client: TestClient, anchor_run: DailyRun
) -> None:
    item = next(i for i in anchor_run.items if i.source == "announced")
    before = _decisions(item.event_key)
    response = client.post(
        f"/ui/events/{item.key}/decision",
        headers=HEADERS,
        params={"as_of": ANCHOR},
        json={
            "planner_action": "accept",
            "event_key": item.event_key,
            "reason": "ok",
            "actor": "planner-test",
        },
    )
    assert response.status_code == 200, response.text
    out = response.json()
    assert out["event_id"] == item.event_id and out["proposal"] == item.proposal.action
    assert out["event_key"] == item.event_key
    assert _decisions(item.event_key) == before + 1
    with db.session_scope() as session:
        row = session.scalars(
            select(AuditLog)
            .where(AuditLog.action == DECISION_ACTION, AuditLog.entity_id == item.event_key)
            .order_by(AuditLog.id.desc())
        ).first()
        assert row is not None and row.id == out["entry_id"]
        assert set(row.details) == {
            "proposal",
            "planner_action",
            "reason",
            "as_of",
            "event_id",
            "event_key",
            "po_line",
        }
        assert row.details["as_of"] == ANCHOR
        assert set(row.details["po_line"]) == {"a", "s", "n", "r"}


def test_decision_refusals(clean_db: str, client: TestClient, anchor_run: DailyRun) -> None:
    key = _first(anchor_run, "predicted")
    bad = {"planner_action": "send", "reason": "", "actor": "planner-test"}
    url = f"/ui/events/{key}/decision"
    params = {"as_of": ANCHOR}
    assert client.post(url, headers=HEADERS, params=params, json=bad).status_code == 422
    long = {"planner_action": "edit", "reason": "x" * 501, "actor": "planner-test"}
    assert client.post(url, headers=HEADERS, params=params, json=long).status_code == 422
    ok = {"planner_action": "reject", "event_key": "x", "reason": "", "actor": "planner-test"}
    unknown = client.post(
        "/ui/events/announced-999999/decision", headers=HEADERS, params=params, json=ok
    )
    assert unknown.status_code == 404


@pytest.mark.parametrize(
    ("event_key", "expected"),
    [("same", 200), ("stale", 409), ("missing", 422), ("empty", 422)],
)
def test_decision_checks_the_event_key(
    clean_db: str, client: TestClient, anchor_run: DailyRun, event_key: str, expected: int
) -> None:
    """The page's event_key must still be the route key's event: a stale page logs nothing."""
    item = next(i for i in anchor_run.items if i.source == "announced")
    sent = {"same": item.event_key, "stale": item.event_key + "-other", "empty": ""}
    body: dict[str, str] = {"planner_action": "accept", "reason": "", "actor": "planner-test"}
    if event_key in sent:
        body["event_key"] = sent[event_key]
    before = _decisions(item.event_key)
    response = client.post(
        f"/ui/events/{item.key}/decision", headers=HEADERS, params={"as_of": ANCHOR}, json=body
    )
    assert response.status_code == expected, response.text
    assert _decisions(item.event_key) == before + (1 if expected == 200 else 0)


def _event_key(client: TestClient, key: str, as_of: str) -> str:
    response = client.get(f"/ui/events/{key}", headers=HEADERS, params={"as_of": as_of})
    assert response.status_code == 200, response.text
    return str(response.json()["event_key"])


def _decide(client: TestClient, key: str, action: str, reason: str, as_of: str = ANCHOR) -> Any:
    response = client.post(
        f"/ui/events/{key}/decision",
        headers=HEADERS,
        params={"as_of": as_of},
        json={
            "planner_action": action,
            "event_key": _event_key(client, key, as_of),
            "reason": reason,
            "actor": "planner-test",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_decisions_read_back_oldest_first(
    clean_db: str, client: TestClient, anchor_run: DailyRun
) -> None:
    item = next(i for i in anchor_run.items if i.source == "announced")
    url = f"/ui/events/{item.key}/decisions"
    before = len(get(client, url)["items"])  # the audit log is append-only: earlier tests stay
    first = _decide(client, item.key, "accept", "covered by stock")
    second = _decide(client, item.key, "reject", "wrong line")
    body = get(client, url)
    assert body["key"] == item.key and body["event_id"] == item.event_id
    assert body["as_of"] == ANCHOR
    new = body["items"][before:]
    assert [d["id"] for d in new] == [first["entry_id"], second["entry_id"]]
    assert [d["planner_action"] for d in new] == ["accept", "reject"]
    assert new[0]["reason"] == "covered by stock"
    assert new[0]["proposal"] == item.proposal.action
    assert new[0]["actor"] == "planner-test"
    assert set(new[0]) == {"id", "at", "actor", "planner_action", "reason", "proposal", "sim_id"}
    assert new[0]["sim_id"] is None  # live: no simulation configured


def test_decisions_are_scoped_to_the_day(
    clean_db: str, client: TestClient, anchor_run: DailyRun
) -> None:
    """A predicted id is a rank of the day's list: another day's decision on the same id is
    another PO line, and is not shown."""
    key = _first(anchor_run, "predicted")
    later = (date.fromisoformat(ANCHOR) + timedelta(days=7)).isoformat()
    later_keys = {c["key"] for c in get(client, "/ui/events", as_of=later)["items"]}
    assert key in later_keys
    url = f"/ui/events/{key}/decisions"
    on_anchor = get(client, url)["items"]
    on_later = len(get(client, url, as_of=later)["items"])
    _decide(client, key, "accept", "", as_of=later)
    assert get(client, url)["items"] == on_anchor
    assert len(get(client, url, as_of=later)["items"]) == on_later + 1


def test_decisions_of_an_unknown_key_is_404(clean_db: str, client: TestClient) -> None:
    response = client.get(
        "/ui/events/announced-999999/decisions", headers=HEADERS, params={"as_of": ANCHOR}
    )
    assert response.status_code == 404


# ---------------------------------------------------------------- cache
def test_same_day_runs_once(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[date] = []

    def counted(*args: Any, **kwargs: Any) -> DailyRun:
        calls.append(args[1])
        return run_daily_triage(*args, **kwargs)

    monkeypatch.setattr(events_api, "run_daily_triage", counted)
    first = get(client, "/ui/events")
    second = get(client, "/ui/events", source="announced")
    get(client, f"/ui/events/{first['items'][0]['key']}")
    assert len(calls) == 1 and second["summary"] == first["summary"]
    get(client, "/ui/events", mode="with_slip")
    assert len(calls) == 2


# ---------------------------------------------------------------- warm-up at API start
def test_warm_up_runs_the_default_day_once(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from innova_agent.config import get_settings

    calls: list[date] = []

    def counted(*args: Any, **kwargs: Any) -> DailyRun:
        calls.append(args[1])
        return run_daily_triage(*args, **kwargs)

    monkeypatch.setattr(events_api, "run_daily_triage", counted)
    events_api.warm_up(get_settings())
    day = get(client, "/ui/events-meta", as_of=None)["last_day_with_items"]
    assert calls == [date.fromisoformat(day)]
    assert get(client, "/ui/events", as_of=day)["items"]
    assert len(calls) == 1  # the planner's first call reads the warm run


def test_warm_up_without_a_package_does_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from innova_agent.config import get_settings

    for _ in _client(tmp_path, monkeypatch):
        events_api.warm_up(get_settings())  # no raise: the endpoints answer 503 themselves


def test_api_start_warms_up_in_the_background(
    package_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:

    started = threading.Event()
    monkeypatch.setattr(events_api, "warm_up", lambda _settings: started.set())
    for c in _client(package_dir, monkeypatch):
        with c:  # the lifespan runs on enter
            assert started.wait(5)


# ---------------------------------------------------------------- day status (#51 runtime)
def _status(client: TestClient, as_of: str = ANCHOR, **params: Any) -> str:
    body = get(client, "/ui/day-status", as_of=as_of, **params)
    assert body["as_of"] == as_of and body["mode"] == params.get("mode", "announced")
    state: str = body["state"]
    return state


def _until_settled(client: TestClient, as_of: str = ANCHOR, **params: Any) -> str:
    for _ in range(600):
        state = _status(client, as_of, **params)
        if state != "computing":
            return state
        time.sleep(0.05)
    raise AssertionError("the day never left `computing`")


def test_day_status_computes_in_the_background_once(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = threading.Event()
    calls: list[date] = []

    def slow(*args: Any, **kwargs: Any) -> DailyRun:
        calls.append(args[1])
        assert release.wait(10)
        return run_daily_triage(*args, **kwargs)

    monkeypatch.setattr(events_api, "run_daily_triage", slow)
    get(client, "/ui/events-meta", as_of=None)  # the package is open: the status never opens it

    assert _status(client) == "computing"  # answers at once, the run waits in its thread
    assert _status(client) == "computing"
    meta = get(client, "/ui/events-meta", as_of=None)  # cached: not held up by the running day
    assert meta["export_date"]
    release.set()
    assert _until_settled(client) == "ready"
    assert calls == [date.fromisoformat(ANCHOR)]  # one run, however often it was asked
    get(client, "/ui/events")
    assert len(calls) == 1  # the page's call reads the run the status computed
    assert _status(client, mode="with_slip") == "computing"  # another mode, another run
    assert _until_settled(client, mode="with_slip") == "ready" and len(calls) == 2


def test_day_status_reports_a_failed_run_once(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_args: Any, **_kwargs: Any) -> DailyRun:
        raise RuntimeError("engine down")

    monkeypatch.setattr(events_api, "run_daily_triage", broken)
    assert _until_settled(client) == "failed"
    assert _status(client) == "computing"  # asked again: a new try
    assert _until_settled(client) == "failed"


def test_day_status_after_the_export_fails_and_the_day_call_says_why(
    client: TestClient,
) -> None:
    meta = get(client, "/ui/events-meta", as_of=None)
    after = (date.fromisoformat(meta["export_date"]) + timedelta(days=1)).isoformat()
    assert _until_settled(client, after) == "failed"
    response = client.get("/ui/events", headers=HEADERS, params={"as_of": after})
    assert response.status_code == 422


def test_day_status_refuses_a_future_day_and_needs_the_token(client: TestClient) -> None:
    future = (date.today() + timedelta(days=2)).isoformat()
    assert (
        client.get("/ui/day-status", headers=HEADERS, params={"as_of": future}).status_code == 422
    )
    assert client.get("/ui/day-status", params={"as_of": ANCHOR}).status_code == 401
