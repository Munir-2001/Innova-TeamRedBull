"""Simulation mode API (#51, #54): `/ui/sim` reads a simulation folder (counts only, read-only),
the clock is an append-only `sim_clock_set` audit row (latest wins), only admin and
mrp_controller move it, a day outside the range or after the export is refused, and decisions
carry `details.sim_id` only while a simulation is configured."""

import hashlib
import json
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from innova_agent import db, sim_mode, users
from innova_agent.api import demo as demo_api
from innova_agent.api import events as events_api
from innova_agent.api.main import create_app
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from innova_agent.models import AuditLog, Role
from innova_agent.nightly.simulate import SimConfig, run_simulation
from innova_agent.pipeline.options import PipelineOptions
from innova_agent.tools.context import DECISION_ACTION, DECISION_ENTITY
from tests.conftest import TEST_TOKEN

TOKEN = {"X-Internal-Token": TEST_TOKEN}
ANCHOR = "2025-06-16"  # a busy day of the synthetic package
EXPORT = date(2025, 12, 31)  # ChainConfig's export date
PASSWORD = "sim-test-password-1"


def _tree_sha(folder: Path) -> dict[str, str]:
    return {
        str(p.relative_to(folder)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(folder.rglob("*"))
        if p.is_file()
    }


@pytest.fixture(scope="module")
def package(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("sim-contract")
    write_contract(ChainConfig(), out)
    return out


def _write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), "utf-8")


def _day(sim_id: str, day: str, events: int, high: int = 0) -> dict[str, Any]:
    return {
        "sim_id": sim_id,
        "day": day,
        "emails": events + 1,
        "events": events,
        "announced": events,
        "predicted": 0,
        "link_by_hand": 1,
        "by_urgency": {"High": high, "Medium": events - high},
        "by_proposal": {},
        "by_group": {},
        "event_keys_sha256": "0" * 64,
    }


@pytest.fixture
def sim_root(tmp_path: Path) -> tuple[Path, str]:
    """A hand-made simulation: 2025-12-29 .. 2026-01-02 (past the export date), two day files,
    one of another simulation and one outside the range (both ignored)."""
    sim_id = "0123456789abcdef"
    folder = tmp_path / "sims" / sim_id
    _write(
        folder / "sim.json",
        {"sim_id": sim_id, "from": "2025-12-29", "to": "2026-01-02", "source": "export",
         "status": "running"},
    )  # fmt: skip
    _write(folder / "days" / "2025-12-29.json", _day(sim_id, "2025-12-29", 3, high=1))
    _write(folder / "days" / "2025-12-30.json", _day(sim_id, "2025-12-30", 0))
    _write(folder / "days" / "2025-12-31.json", _day("ffffffffffffffff", "2025-12-31", 9))
    _write(folder / "days" / "2026-02-01.json", _day(sim_id, "2026-02-01", 9))
    return tmp_path / "sims", sim_id


def _client(
    monkeypatch: pytest.MonkeyPatch, package: Path, sim: tuple[Path, str] | None
) -> TestClient:
    monkeypatch.setenv("DATA_DIR", str(package))
    monkeypatch.setenv("ROLE_MODEL", "v2")
    monkeypatch.setenv("SIM_ROOT", str(sim[0]) if sim else "")
    monkeypatch.setenv("SIM_ID", sim[1] if sim else "")
    from tests.conftest import _clear_caches

    _clear_caches()
    events_api.clear_caches()
    demo_api.clear_cache()
    return TestClient(create_app())


@pytest.fixture
def off(monkeypatch: pytest.MonkeyPatch, package: Path) -> Iterator[TestClient]:
    yield _client(monkeypatch, package, None)
    events_api.clear_caches()


@pytest.fixture
def on(
    monkeypatch: pytest.MonkeyPatch, package: Path, sim_root: tuple[Path, str]
) -> Iterator[TestClient]:
    yield _client(monkeypatch, package, sim_root)
    events_api.clear_caches()


def _user(role: Role, name: str) -> int:
    with db.session_scope() as s:
        return users.create_user(
            s, email=f"{name}@t.example", display_name=name, role=role, password=PASSWORD, actor="t"
        ).id


def _set(client: TestClient, day: str, uid: int | None = None) -> Any:
    headers = TOKEN if uid is None else {**TOKEN, "X-User-Id": str(uid)}
    return client.post("/ui/sim/clock", headers=headers, json={"day": day, "actor": "sim-test"})


def _clock_rows(sim_id: str) -> list[AuditLog]:
    with db.session_scope() as s:
        rows = s.scalars(
            select(AuditLog)
            .where(AuditLog.entity_type == "sim", AuditLog.entity_id == sim_id)
            .order_by(AuditLog.id)
        ).all()
        s.expunge_all()
        return list(rows)


# ---------------------------------------------------------------- read-only status
def test_disabled_answers_enabled_false(off: TestClient) -> None:
    assert off.get("/ui/sim", headers=TOKEN).json() == {"enabled": False}
    assert off.get("/ui/sim/clock", headers=TOKEN).json() == {"enabled": False}
    assert _set(off, "2025-06-16").status_code == 404


def test_enabled_reads_range_status_and_counts(on: TestClient, sim_root: tuple[Path, str]) -> None:
    before = _tree_sha(sim_root[0])
    body = on.get("/ui/sim", headers=TOKEN).json()
    assert body["enabled"] is True
    assert (body["sim_id"], body["start"], body["end"]) == (sim_root[1], "2025-12-29", "2026-01-02")
    assert (body["status"], body["source"], body["days_total"], body["days_done"]) == (
        "running",
        "export",
        5,
        2,
    )
    assert body["days"] == [
        {"day": "2025-12-29", "emails": 4, "events": 3, "announced": 3, "predicted": 0,
         "high": 1, "medium": 2, "low": 0, "link_by_hand": 1},
        {"day": "2025-12-30", "emails": 1, "events": 0, "announced": 0, "predicted": 0,
         "high": 0, "medium": 0, "low": 0, "link_by_hand": 1},
    ]  # fmt: skip
    assert _tree_sha(sim_root[0]) == before  # nothing written


@pytest.mark.parametrize(
    ("sim_id", "sim_json", "problem"),
    [
        ("../escape", None, "SIM_ID is not a simulation id"),
        ("aaaaaaaaaaaaaaaa", None, "no sim.json"),
        ("bbbbbbbbbbbbbbbb",
         {"sim_id": "cccccccccccccccc", "from": "2025-01-01", "to": "2025-01-02"},
         "another simulation"),
        ("dddddddddddddddd", {"sim_id": "dddddddddddddddd"}, "no valid from/to"),
    ],
)  # fmt: skip
def test_unreadable_simulation_is_503(
    monkeypatch: pytest.MonkeyPatch,
    package: Path,
    tmp_path: Path,
    sim_id: str,
    sim_json: dict[str, Any] | None,
    problem: str,
) -> None:
    if sim_json is not None:
        _write(tmp_path / sim_id / "sim.json", sim_json)
    client = _client(monkeypatch, package, (tmp_path, sim_id))
    response = client.get("/ui/sim", headers=TOKEN)
    assert response.status_code == 503
    assert problem in response.json()["detail"]


def test_reads_the_files_simulate_writes(
    monkeypatch: pytest.MonkeyPatch, package: Path, tmp_path: Path
) -> None:
    root = tmp_path / "sims"
    out = run_simulation(
        SimConfig(
            package,
            root,
            date(2025, 6, 16),
            date(2025, 6, 17),
            options=PipelineOptions(include_predicted=False),
        )
    )
    sim = sim_mode.read_sim(_settings(monkeypatch, root, out.sim_id))
    assert sim.status == "done" and sim.days_total == 2
    assert [d.day for d in sim.days] == [date(2025, 6, 16), date(2025, 6, 17)]
    assert sum(d.events for d in sim.days) > 0
    assert all(d.high + d.medium + d.low == d.events for d in sim.days)


def _settings(monkeypatch: pytest.MonkeyPatch, root: Path, sim_id: str) -> Any:
    from innova_agent.config import get_settings

    monkeypatch.setenv("SIM_ROOT", str(root))
    monkeypatch.setenv("SIM_ID", sim_id)
    get_settings.cache_clear()
    return get_settings()


# ---------------------------------------------------------------- clock (Postgres)
def test_clock_defaults_to_the_first_day_then_latest_row_wins(
    on: TestClient, sim_root: tuple[Path, str], clean_db: str
) -> None:
    sim_id = sim_root[1]
    already = len(_clock_rows(sim_id))  # audit_log is append-only: earlier runs stay
    if already == 0:
        first = on.get("/ui/sim/clock", headers=TOKEN).json()
        assert (first["day"], first.get("entry_id")) == ("2025-12-29", None)

    a, b = _set(on, "2025-12-30"), _set(on, "2025-12-29")
    assert a.status_code == b.status_code == 200, a.text

    clock = on.get("/ui/sim/clock", headers=TOKEN).json()
    assert (clock["enabled"], clock["sim_id"], clock["day"]) == (True, sim_id, "2025-12-29")
    assert clock["entry_id"] == b.json()["entry_id"] > a.json()["entry_id"]
    rows = _clock_rows(sim_id)
    assert len(rows) == already + 2  # appended, never updated
    assert [r.details for r in rows[-2:]] == [{"day": "2025-12-30"}, {"day": "2025-12-29"}]
    assert {r.action for r in rows} == {"sim_clock_set"}


@pytest.mark.parametrize(
    ("day", "status"),
    [
        ("2025-12-28", 422),  # before the range
        ("2026-01-03", 422),  # after the range
        ("2026-01-01", 422),  # in the range, after the export date
        ("2025-12-31", 200),  # the export date itself
        ("not-a-day", 422),
    ],
)
def test_clock_day_must_be_in_range_and_not_after_the_export(
    on: TestClient, sim_root: tuple[Path, str], clean_db: str, day: str, status: int
) -> None:
    before = len(_clock_rows(sim_root[1]))
    response = _set(on, day)
    assert response.status_code == status, response.text
    assert len(_clock_rows(sim_root[1])) == before + (status == 200)


@pytest.mark.parametrize(
    ("role", "status"),
    [
        (Role.ADMIN, 200),
        (Role.MRP_CONTROLLER, 200),
        (Role.BUYER, 403),
        (Role.SALES, 403),
    ],
)
def test_only_admin_and_mrp_controller_move_the_clock(
    on: TestClient, sim_root: tuple[Path, str], clean_db: str, role: Role, status: int
) -> None:
    uid = _user(role, f"sim-{role.value}")
    before = len(_clock_rows(sim_root[1]))
    assert _set(on, "2025-12-30", uid).status_code == status
    assert len(_clock_rows(sim_root[1])) == before + (status == 200)
    # everyone reads the clock (the band is for every role)
    reader = on.get("/ui/sim/clock", headers={**TOKEN, "X-User-Id": str(uid)})
    assert reader.status_code == 200


# ---------------------------------------------------------------- decisions carry sim_id
def _first_key(client: TestClient) -> tuple[str, str]:
    items = client.get("/ui/events", headers=TOKEN, params={"as_of": ANCHOR}).json()["items"]
    return items[0]["key"], items[0]["event_key"]


def _decide_and_draft(client: TestClient) -> tuple[dict[str, Any], dict[str, Any]]:
    key, event_key = _first_key(client)
    decided = client.post(
        f"/ui/events/{key}/decision",
        headers=TOKEN,
        params={"as_of": ANCHOR},
        json={"planner_action": "accept", "event_key": event_key, "reason": "", "actor": "sim-t"},
    )
    assert decided.status_code == 200, decided.text
    used = client.post(
        f"/ui/events/{key}/draft-use",
        headers=TOKEN,
        params={"as_of": ANCHOR},
        json={"kind": "draft_copied", "language": "it", "event_key": event_key, "actor": "sim-t"},
    )
    assert used.status_code == 200, used.text
    with db.session_scope() as s:
        decision = s.get(AuditLog, decided.json()["entry_id"])
        draft = s.get(AuditLog, used.json()["entry_id"])
        assert decision is not None and draft is not None
        assert (decision.entity_type, decision.action) == (DECISION_ENTITY, DECISION_ACTION)
        return dict(decision.details), dict(draft.details)


@pytest.mark.parametrize("sim_on", [False, True])
def test_decisions_carry_sim_id_only_in_sim_mode(
    monkeypatch: pytest.MonkeyPatch,
    package: Path,
    sim_root: tuple[Path, str],
    clean_db: str,
    sim_on: bool,
) -> None:
    client = _client(monkeypatch, package, sim_root if sim_on else None)
    decision, draft = _decide_and_draft(client)
    events_api.clear_caches()
    expected = sim_root[1] if sim_on else None
    assert decision.get("sim_id") == expected
    assert draft.get("sim_id") == expected
    assert decision["planner_action"] == "accept"  # the rest of the row is unchanged


@pytest.mark.parametrize("sim_on", [False, True])
def test_decision_log_and_meta_name_the_simulation(
    monkeypatch: pytest.MonkeyPatch,
    package: Path,
    sim_root: tuple[Path, str],
    clean_db: str,
    sim_on: bool,
) -> None:
    """#51: a decision recorded in a simulation comes back with its sim_id (the event page says
    "Recorded in simulation ..."); events-meta names the simulation only while it is on."""
    client = _client(monkeypatch, package, sim_root if sim_on else None)
    expected = sim_root[1] if sim_on else None
    meta = client.get("/ui/events-meta", headers=TOKEN).json()
    assert meta["sim_id"] == expected
    _decide_and_draft(client)
    key, _ = _first_key(client)
    log = client.get(f"/ui/events/{key}/decisions", headers=TOKEN, params={"as_of": ANCHOR})
    assert log.status_code == 200, log.text
    assert log.json()["items"][-1]["sim_id"] == expected
    events_api.clear_caches()
