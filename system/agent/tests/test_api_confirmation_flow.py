"""The confirmation flow through the API on the synthetic package and confirmations store
(`fixtures/confirmations.py`): the automatic record of a matched confirmation, the planner's
record / undo / ignore (idempotent, audited, role-checked), and a recorded later date as a delay
case of the day's run, as of the email day and not before. Counts, states and kinds only."""

import datetime as dt
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from innova_agent import db, users
from innova_agent.api import events as events_api
from innova_agent.api.main import create_app
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from innova_agent.fixtures.confirmations import LATE_DAYS, seed_confirmations
from innova_agent.models import AuditLog, ConfirmedPromise, Role
from steps.shared.contract import schema as cs
from tests.conftest import TEST_TOKEN, _clear_caches

pytestmark = pytest.mark.db
HEADERS = {"X-Internal-Token": TEST_TOKEN}
PASSWORD = "a-long-test-password"


@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("flow")
    write_contract(ChainConfig(), out)
    return out


@pytest.fixture(scope="module")
def store(package_dir: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("flow-store") / "confirmations.duckdb"
    seed_confirmations(package_dir, path)
    return path


@pytest.fixture(scope="module")
def export_date(package_dir: Path) -> dt.date:
    manifest = json.loads((package_dir / cs.CONTRACT_DIR / cs.MANIFEST).read_text("utf-8"))
    return dt.date.fromisoformat(manifest["export_date"])


def _client(
    package_dir: Path, store: Path, monkeypatch: pytest.MonkeyPatch, auto: bool = True
) -> TestClient:
    monkeypatch.setenv("DATA_DIR", str(package_dir))
    monkeypatch.setenv("CONFIRMATIONS_STORE", str(store))
    monkeypatch.setenv("CONFIRMATIONS_AUTO_RECORD", "true" if auto else "false")
    _clear_caches()
    events_api.clear_caches()
    return TestClient(create_app())


@pytest.fixture
def client(
    clean_db: str, package_dir: Path, store: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TestClient]:
    yield _client(package_dir, store, monkeypatch)
    events_api.clear_caches()


def _list(client: TestClient, as_of: dt.date) -> Any:
    response = client.get("/ui/confirmations", headers=HEADERS, params={"as_of": as_of.isoformat()})
    assert response.status_code == 200, response.text
    return response.json()


def _item(body: Any, email: str) -> Any:
    return next(i for i in body["items"] if i["id"].startswith(f"syn-conf-{email}:"))


def _act(
    client: TestClient,
    doc_id: str,
    action: str,
    as_of: dt.date,
    status: int = 200,
    headers: dict[str, str] | None = None,
    **body: Any,
) -> Any:
    response = client.post(
        f"/ui/confirmations/{doc_id}/{action}",
        headers=headers or HEADERS,
        params={"as_of": as_of.isoformat()},
        json={"actor": "planner-test", **body},
    )
    assert response.status_code == status, response.text
    return response.json()


def _audit_mark() -> int:
    """The newest audit row id: the audit log is append-only and outlives each test."""
    with db.session_scope() as session:
        return int(session.scalar(select(func.coalesce(func.max(AuditLog.id), 0))) or 0)


def _audit(doc_id: str, since: int) -> list[tuple[str, str]]:
    with db.session_scope() as session:
        rows = session.scalars(
            select(AuditLog)
            .where(
                AuditLog.entity_type == "confirmation",
                AuditLog.entity_id == doc_id,
                AuditLog.id > since,
            )
            .order_by(AuditLog.id)
        ).all()
        return [(r.action, r.actor) for r in rows if r.action != "agent_run"]


def _promise_rows(doc_id: str) -> int:
    with db.session_scope() as session:
        return int(
            session.scalar(select(func.count()).where(ConfirmedPromise.doc_id == doc_id)) or 0
        )


def test_a_matched_confirmation_is_recorded_once(client: TestClient, export_date: dt.date) -> None:
    since = _audit_mark()
    body = _list(client, export_date)
    assert body["auto_record"] is True
    matched = _item(body, "matched")
    assert matched["section"] == "matched" and matched["status"] == "confirmed_auto"
    rec = matched["recorded"]
    assert rec["state"] == "confirmed" and rec["source"] == "auto"
    assert rec["lines"] and all(v["confirmed_date"] for v in rec["lines"])
    assert [v["line_no"] for v in rec["lines"]] == [v["line_no"] for v in matched["values"]]
    assert body["status_counts"]["confirmed_auto"] == 1
    # every other document keeps its section as status (nothing recorded on them)
    for item in body["items"]:
        if item["id"] != matched["id"]:
            assert item["status"] == item["section"] and item["recorded"] is None
    rows = _promise_rows(matched["id"])
    _list(client, export_date)  # idempotent
    assert _promise_rows(matched["id"]) == rows
    assert _audit(matched["id"], since) == [("confirmation_auto_recorded", "auto-record")]


def test_the_setting_off_leaves_matched_to_the_planner(
    clean_db: str, package_dir: Path, store: Path, export_date: dt.date, monkeypatch: Any
) -> None:
    client = _client(package_dir, store, monkeypatch, auto=False)
    body = _list(client, export_date)
    matched = _item(body, "matched")
    assert body["auto_record"] is False
    assert (matched["status"], matched["recorded"]) == ("matched", None)
    assert matched["can_record"] is True


def test_undo_of_the_automatic_record_is_never_redone(
    client: TestClient, export_date: dt.date
) -> None:
    since = _audit_mark()
    doc = _item(_list(client, export_date), "matched")["id"]
    undone = _act(client, doc, "undo", export_date)
    assert (undone["changed"], undone["status"], undone["recorded"]) == (True, "matched", None)
    assert _item(_list(client, export_date), "matched")["status"] == "matched"
    again = _act(client, doc, "undo", export_date)
    assert (again["changed"], again["entry_id"]) == (False, None)
    assert _audit(doc, since) == [
        ("confirmation_auto_recorded", "auto-record"),
        ("confirmation_undone", "planner-test"),
    ]


def test_record_the_supplier_values_of_a_mismatch(client: TestClient, export_date: dt.date) -> None:
    since = _audit_mark()
    item = _item(_list(client, export_date), "quantity")
    assert item["status"] == "mismatched" and item["can_record"]
    done = _act(client, item["id"], "record", export_date)
    assert (done["changed"], done["status"]) == (True, "confirmed_planner")
    assert done["recorded"]["source"] == "planner" and done["recorded"]["reason"] is None
    assert done["recorded"]["lines"] == item["values"]
    twice = _act(client, item["id"], "record", export_date)
    assert (twice["changed"], twice["status"]) == (False, "confirmed_planner")
    listed = _item(_list(client, export_date), "quantity")
    assert listed["status"] == "confirmed_planner"
    assert _audit(item["id"], since) == [("confirmation_recorded", "planner-test")]
    with db.session_scope() as session:
        entry = session.scalars(
            select(AuditLog).where(AuditLog.entity_id == item["id"], AuditLog.id > since)
        ).one()
        # names and counts only: no value, no reason text
        assert set(entry.details) == {
            "as_of",
            "section",
            "state",
            "source",
            "n_lines",
            "n_dated",
            "has_reason",
            "check_version",
        }


def test_to_check_needs_a_reason_and_ignore(client: TestClient, export_date: dt.date) -> None:
    item = _item(_list(client, export_date), "po_ref_unclear")
    assert item["status"] == "to_check" and item["can_record"] is False
    assert _act(client, item["id"], "record", export_date, 422)["detail"] == "reason_required"
    assert (
        _act(client, item["id"], "record", export_date, 409, reason="read the PDF")["detail"]
        == "nothing_to_record"
    )
    ignored = _act(client, item["id"], "ignore", export_date)
    assert (ignored["status"], ignored["recorded"]["state"]) == ("ignored", "ignored")
    assert _act(client, item["id"], "ignore", export_date)["changed"] is False
    assert _list(client, export_date)["status_counts"]["ignored"] == 1
    back = _act(client, item["id"], "undo", export_date)
    assert back["status"] == "to_check"
    other = _item(_list(client, export_date), "price")
    assert _act(client, other["id"], "ignore", export_date, 409)["detail"] == "not_to_check"


def test_actions_are_validated_and_role_checked(client: TestClient, export_date: dt.date) -> None:
    item = _item(_list(client, export_date), "price")
    _act(client, "nope:0", "record", export_date, 404)
    _act(client, item["id"], "record", export_date, 422, actor="")
    _act(client, item["id"], "approve", export_date, 404)
    with db.session_scope() as session:
        sales = users.create_user(
            session,
            email="sales@t.example",
            display_name="sales",
            role=Role.SALES,
            password=PASSWORD,
            actor="t",
        ).id
    as_sales = {**HEADERS, "X-User-Id": str(sales)}
    _act(client, item["id"], "record", export_date, 403, headers=as_sales)
    _act(client, item["id"], "undo", export_date, 403, headers=as_sales)
    _act(client, item["id"], "ignore", export_date, 403, headers=as_sales)
    assert _promise_rows(item["id"]) == 0


def _events(client: TestClient, as_of: dt.date) -> list[Any]:
    response = client.get("/ui/events", headers=HEADERS, params={"as_of": as_of.isoformat()})
    assert response.status_code == 200, response.text
    return list(response.json()["items"])


def test_a_later_confirmed_date_is_a_delay_case_from_the_email_day(
    client: TestClient, export_date: dt.date
) -> None:
    item = _item(_list(client, export_date), "date")
    sent = dt.date.fromisoformat(item["sent_date"])
    [diff] = item["differences"]
    assert diff["days_late"] == LATE_DAYS
    before = [e for e in _events(client, sent) if e["from_confirmation"]]
    assert before == []
    _act(client, item["id"], "record", export_date)
    cases = [e for e in _events(client, sent) if e["from_confirmation"]]
    assert len(cases) == 1
    [case] = cases
    assert case["source"] == "announced" and case["delay_days"] is not None
    assert case["po_line"]["r"].strip().lstrip("0") == str(diff["po_line_no"][0])
    assert case["promise"]["case"] is True and case["promise"]["late"] is True
    assert case["promise"]["source"] == "planner"
    assert case["new_arrival"] is not None and case["new_arrival"] > case["d_original"]
    # not before the email day
    day_before = sent - dt.timedelta(days=1)
    assert not any(e["from_confirmation"] for e in _events(client, day_before))
    # the detail carries the promise too
    detail = client.get(
        f"/ui/events/{case['key']}", headers=HEADERS, params={"as_of": sent.isoformat()}
    ).json()
    assert detail["promise"]["case"] is True
    # undone: the case goes away
    _act(client, item["id"], "undo", export_date)
    assert not any(e["from_confirmation"] for e in _events(client, sent))


def test_an_on_time_confirmation_makes_no_case(client: TestClient, export_date: dt.date) -> None:
    matched = _item(_list(client, export_date), "matched")
    assert matched["status"] == "confirmed_auto"
    sent = dt.date.fromisoformat(matched["sent_date"])
    for day in (sent, export_date):
        assert not any(e["from_confirmation"] for e in _events(client, day))
