"""Demo mode (#12): the demo cases are derived from the package and keep their roles; the demo
reset appends one marker and hides the demo cases' decisions without touching any audit row;
both refuse a real (non-synthetic) package. Assertions on keys, counts and dates only."""

import json
import shutil
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from innova_agent import audit, db, demo
from innova_agent.api import demo as demo_api
from innova_agent.api import events as events_api
from innova_agent.api.main import create_app
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from innova_agent.models import AuditLog
from innova_agent.pipeline.models import DailyRun
from innova_agent.pipeline.run import run_daily_triage
from steps.shared.contract import schema as cs
from steps.shared.data.contract_data import ContractData
from tests.conftest import TEST_TOKEN

ANCHOR = date(2025, 6, 16)
HEADERS = {"X-Internal-Token": TEST_TOKEN}
ROLES = ["announced", "predicted", "high_customer_impact", "accept"]


@pytest.fixture(scope="session")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("demo-contract")
    write_contract(ChainConfig(), out)
    return out


@pytest.fixture(scope="session")
def real_dir(package_dir: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The same package marked as real data (synthetic = false)."""
    real = tmp_path_factory.mktemp("demo-real")
    shutil.copytree(package_dir / cs.CONTRACT_DIR, real / cs.CONTRACT_DIR)
    manifest = real / cs.CONTRACT_DIR / cs.MANIFEST
    manifest.write_text(
        json.dumps({**json.loads(manifest.read_text("utf-8")), "synthetic": False}), "utf-8"
    )
    return real


@pytest.fixture(scope="session")
def anchor_run(package_dir: Path) -> DailyRun:
    with ContractData(package_dir) as data:
        return run_daily_triage(data, ANCHOR)


def _client(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    from tests.conftest import _clear_caches

    _clear_caches()
    events_api.clear_caches()
    demo_api.clear_cache()
    yield TestClient(create_app())
    events_api.clear_caches()
    demo_api.clear_cache()


@pytest.fixture
def client(package_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    yield from _client(package_dir, monkeypatch)


@pytest.fixture
def real_client(real_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("MACHINE", "silver")  # a package marked real opens only on the silver Mac
    yield from _client(real_dir, monkeypatch)


def _get(client: TestClient, path: str, **params: Any) -> Any:
    response = client.get(path, headers=HEADERS, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _event_key(client: TestClient, key: str, as_of: str) -> str:
    return str(_get(client, f"/ui/events/{key}", as_of=as_of)["event_key"])


def _decide(client: TestClient, key: str, as_of: str, action: str = "accept") -> int:
    response = client.post(
        f"/ui/events/{key}/decision",
        headers=HEADERS,
        params={"as_of": as_of},
        json={
            "planner_action": action,
            "event_key": _event_key(client, key, as_of),
            "reason": "demo",
            "actor": "planner-test",
        },
    )
    assert response.status_code == 200, response.text
    return int(response.json()["entry_id"])


def _shown(client: TestClient, key: str, as_of: str) -> list[int]:
    items = _get(client, f"/ui/events/{key}/decisions", as_of=as_of)["items"]
    return [int(d["id"]) for d in items]


def _reset(client: TestClient) -> Any:
    response = client.post("/ui/demo/reset", headers=HEADERS, json={"actor": "planner-test"})
    assert response.status_code == 200, response.text
    return response.json()


def _audit_rows() -> int:
    with db.session_scope() as session:
        return int(session.scalar(select(func.count(AuditLog.id))) or 0)


# ---------------------------------------------------------------- pure picking
def test_replay_window_is_2025_cut_at_the_export_and_today() -> None:
    assert demo.replay_window(date(2026, 3, 1), date(2026, 11, 2)) == (
        date(2025, 1, 1),
        date(2025, 12, 31),
    )
    assert demo.replay_window(date(2025, 9, 30), date(2026, 1, 5))[1] == date(2025, 9, 30)
    assert demo.replay_window(date(2026, 3, 1), date(2025, 7, 1))[1] == date(2025, 7, 1)
    with pytest.raises(demo.DemoError):
        demo.replay_window(date(2024, 12, 31), date(2026, 1, 1))


@pytest.mark.parametrize(
    ("events", "expected"),
    [
        ([], []),
        (
            [(1, "2025-03-02"), (2, "2025-03-01"), (3, "2025-03-02"), (4, "2025-03-01")],
            ["2025-03-01", "2025-03-02"],  # tie: the earliest first
        ),
        (
            [(1, "2025-03-05"), (2, "2025-04-01"), (3, "2025-04-01")],
            ["2025-04-01", "2025-03-05"],  # busiest first
        ),
        (
            [(1, "2024-12-30"), (2, "2024-12-30"), (5, "2025-02-01"), (1_000_001, "2025-02-02")],
            ["2025-02-01"],  # outside the window and predicted ids are not days
        ),
    ],
)
def test_candidate_days(events: list[tuple[int, str]], expected: list[str]) -> None:
    rows = [{"event_id": i, "as_of": date.fromisoformat(d)} for i, d in events]
    days = demo.candidate_days(rows, date(2025, 1, 1), date(2025, 12, 31))
    assert [d.isoformat() for d in days] == expected


def test_each_role_picks_a_distinct_item_with_its_property(anchor_run: DailyRun) -> None:
    cases = demo.pick_cases([ANCHOR], lambda _: anchor_run)
    assert [c.role for c in cases] == ROLES
    assert len({c.item.key for c in cases}) == len(cases)
    by_role = {c.role: c.item for c in cases}
    assert by_role["announced"].source == "announced"
    assert by_role["announced"].draft is not None and by_role["announced"].draft.drafted
    assert by_role["predicted"].source == "predicted"
    high = by_role["high_customer_impact"]
    assert high.urgency == "High" and high.impact.summary.customer_lines_hit > 0
    most = max(
        i.impact.summary.customer_lines_hit
        for i in anchor_run.items
        if i.urgency == "High" and i.key not in (by_role["announced"].key, by_role["predicted"].key)
    )
    assert high.impact.summary.customer_lines_hit == most
    accept = by_role["accept"]
    assert accept.proposal.action == "accept" and accept.impact.summary.demands_hit == 0
    assert {c.label for c in cases} == {demo.label(c.role, c.item) for c in cases}
    assert f"{high.impact.summary.customer_lines_hit} customer lines late" in demo.label(
        "high_customer_impact", high
    )


def test_scan_stops_once_every_role_is_found_and_skips_empty_days(
    anchor_run: DailyRun,
) -> None:
    empty = replace(anchor_run, items=())
    seen: list[date] = []

    def run_of(day: date) -> DailyRun:
        seen.append(day)
        return empty if day == date(2025, 1, 2) else anchor_run

    days = [date(2025, 1, 2), ANCHOR, date(2025, 7, 1)]
    assert [c.role for c in demo.pick_cases(days, run_of)] == ROLES
    assert seen == days[:2]
    assert demo.pick_cases(days, lambda _: empty) == ()

    # a role found on an earlier day keeps that day's item
    predicted_only = replace(
        anchor_run, items=tuple(i for i in anchor_run.items if i.source == "predicted")
    )
    mixed = demo.pick_cases(
        [date(2025, 1, 2), ANCHOR], lambda d: predicted_only if d != ANCHOR else anchor_run
    )
    by_role = {c.role: c.item.key for c in mixed}
    assert by_role["predicted"] == predicted_only.items[0].key
    assert len(set(by_role.values())) == len(ROLES)
    plan = demo.plan([], date(2025, 12, 31), date(2026, 1, 1), lambda _: empty)
    assert plan.anchor == date(2025, 12, 31) and plan.cases == ()


# ---------------------------------------------------------------- GET /ui/demo-cases
def test_demo_endpoints_require_the_internal_token(client: TestClient) -> None:
    assert client.get("/ui/demo-cases").status_code == 401
    assert client.post("/ui/demo/reset", json={"actor": "x"}).status_code == 401


def test_demo_cases_on_the_synthetic_package(client: TestClient, anchor_run: DailyRun) -> None:
    body = _get(client, "/ui/demo-cases")
    assert body["anchor"] == ANCHOR.isoformat()
    assert body["window_start"] == "2025-01-01"
    assert body["window_end"] == min(date(2025, 12, 31), ChainConfig().export_date).isoformat()
    assert [c["role"] for c in body["cases"]] == ROLES
    assert [c["key"] for c in body["cases"]] == [
        c.item.key for c in demo.pick_cases([ANCHOR], lambda _: anchor_run)
    ]
    assert all(c["label"] for c in body["cases"])
    # the machine label is unchanged; label_text adds it/en (the English one fixes the plural)
    picked = demo.pick_cases([ANCHOR], lambda _: anchor_run)
    assert [c["label"] for c in body["cases"]] == [c.label for c in picked]
    assert all(c["label_text"]["it"] and c["label_text"]["it"] != c["label"] for c in body["cases"])


def test_each_demo_case_still_has_its_role_in_the_day_list(client: TestClient) -> None:
    """The guard against a generator change: every case is on its day's Today list, with the
    property its role promises."""
    for case in _get(client, "/ui/demo-cases")["cases"]:
        cards = _get(client, "/ui/events", as_of=case["as_of"])["items"]
        card = next(c for c in cards if c["key"] == case["key"])
        role = case["role"]
        if role == "announced":
            assert card["source"] == "announced" and card["drafted"] and not card["link_by_hand"]
        elif role == "predicted":
            assert card["source"] == "predicted" and card["estimated"]
        elif role == "high_customer_impact":
            assert card["urgency"] == "High" and card["customer_lines_hit"] > 0
        else:
            assert card["action"] == "accept"
        assert (card["urgency"], card["action"]) == (case["urgency"], case["action"])


def test_demo_cases_are_computed_once_per_package(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[date] = []

    def counted(*args: Any, **kwargs: Any) -> DailyRun:
        calls.append(args[1])
        return run_daily_triage(*args, **kwargs)

    monkeypatch.setattr(events_api, "run_daily_triage", counted)
    first = _get(client, "/ui/demo-cases")
    assert _get(client, "/ui/demo-cases") == first
    assert calls == [ANCHOR]


def test_no_replay_day_is_409(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def no_window(*_: Any) -> demo.DemoPlan:
        raise demo.DemoError("no replay day: the package ends before 2025")

    monkeypatch.setattr(demo, "plan", no_window)
    response = client.get("/ui/demo-cases", headers=HEADERS)
    assert response.status_code == 409
    assert "before 2025" in response.json()["detail"]


# ---------------------------------------------------------------- POST /ui/demo/reset
def test_reset_hides_the_demo_decisions_and_keeps_every_audit_row(
    clean_db: str, client: TestClient, anchor_run: DailyRun
) -> None:
    cases = _get(client, "/ui/demo-cases")["cases"]
    as_of = ANCHOR.isoformat()
    first, second = cases[0]["key"], cases[1]["key"]
    other = next(i.key for i in anchor_run.items if i.key not in {c["key"] for c in cases})
    _decide(client, first, as_of)
    _decide(client, second, as_of, "reject")
    kept = _decide(client, other, as_of)
    shown = sum(len(_shown(client, c["key"], as_of)) for c in cases)
    other_before = _shown(client, other, as_of)
    rows = _audit_rows()

    out = _reset(client)

    assert _audit_rows() == rows + 1  # one marker appended, nothing removed
    assert out["anchor"] == as_of and out["keys"] == [c["key"] for c in cases]
    assert out["hidden"] == shown >= 2
    assert all(_shown(client, c["key"], as_of) == [] for c in cases)
    assert _shown(client, other, as_of) == other_before and kept in other_before
    with db.session_scope() as session:
        marker = session.get(AuditLog, out["entry_id"])
        assert marker is not None
        assert (marker.entity_type, marker.action) == (demo.DEMO_ENTITY, demo.DEMO_RESET_ACTION)
        assert marker.details["keyed_by"] == "event_key"
        assert marker.details["cases"][0] == {
            "key": first,
            "event_id": cases[0]["event_id"],
            "event_key": cases[0]["event_key"],
            "as_of": as_of,
        }

    # a decision after the reset shows again; a second reset hides it and counts only it
    again = _decide(client, first, as_of)
    assert _shown(client, first, as_of) == [again]
    assert _reset(client)["hidden"] == 1
    assert _shown(client, first, as_of) == []


def test_a_marker_from_before_the_event_key_still_hides_by_event_id(
    clean_db: str, client: TestClient
) -> None:
    """Markers written before 16 Nov 2026 have no `keyed_by` and name cases by event id."""
    case = _get(client, "/ui/demo-cases")["cases"][0]
    as_of = ANCHOR.isoformat()
    entry = _decide(client, case["key"], as_of)
    assert entry in _shown(client, case["key"], as_of)
    named = {"key": case["key"], "event_id": case["event_id"], "as_of": as_of}
    with db.session_scope() as session:
        audit.record(
            session,
            actor="planner-test",
            action=demo.DEMO_RESET_ACTION,
            entity_type=demo.DEMO_ENTITY,
            entity_id=demo.DEMO_RESET_ENTITY_ID,
            details={"anchor": as_of, "cases": [named]},
        )
    assert entry not in _shown(client, case["key"], as_of)


def test_reset_hides_only_the_named_day(clean_db: str, client: TestClient) -> None:
    """A predicted id is a rank of its day's list: the same id on another day is another line."""
    case = next(c for c in _get(client, "/ui/demo-cases")["cases"] if c["role"] == "predicted")
    later = (ANCHOR + timedelta(days=7)).isoformat()
    later_keys = {c["key"] for c in _get(client, "/ui/events", as_of=later)["items"]}
    assert case["key"] in later_keys
    entry = _decide(client, case["key"], later)
    _reset(client)
    assert entry in _shown(client, case["key"], later)


def test_reset_database_error_is_503(
    clean_db: str, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def down(*_: Any, **__: Any) -> AuditLog:
        raise SQLAlchemyError("down")

    monkeypatch.setattr(demo, "record_reset", down)
    response = client.post("/ui/demo/reset", headers=HEADERS, json={"actor": "planner-test"})
    assert response.status_code == 503


def test_reset_validates_the_actor(client: TestClient) -> None:
    for body in ({}, {"actor": ""}, {"actor": "x" * 101}):
        assert client.post("/ui/demo/reset", headers=HEADERS, json=body).status_code == 422


# ---------------------------------------------------------------- real package
def test_real_package_refuses_demo_cases_and_reset(clean_db: str, real_client: TestClient) -> None:
    rows = _audit_rows()
    response = real_client.get("/ui/demo-cases", headers=HEADERS)
    assert response.status_code == 409
    assert response.json()["detail"] == demo_api.NOT_SYNTHETIC
    reset = real_client.post("/ui/demo/reset", headers=HEADERS, json={"actor": "planner-test"})
    assert reset.status_code == 409 and reset.json()["detail"] == demo_api.NOT_SYNTHETIC
    assert _audit_rows() == rows


def test_a_marker_never_hides_decisions_on_a_real_package(
    clean_db: str,
    package_dir: Path,
    real_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    as_of = ANCHOR.isoformat()
    monkeypatch.setenv("MACHINE", "silver")  # a package marked real opens only on the silver Mac
    for synthetic in _client(package_dir, monkeypatch):
        key = _get(synthetic, "/ui/demo-cases")["cases"][0]["key"]
    for real in _client(real_dir, monkeypatch):
        entry = _decide(real, key, as_of)
    for synthetic in _client(package_dir, monkeypatch):
        _reset(synthetic)
        assert entry not in _shown(synthetic, key, as_of)
    for real in _client(real_dir, monkeypatch):
        assert entry in _shown(real, key, as_of)
