"""The Confirmations list (`GET /ui/confirmations`) on the synthetic package and the synthetic
confirmations store (`fixtures/confirmations.py`): sections from the stored verdicts, only what
was known at as_of, the machine lock on the store, no store = empty. Counts and kinds only."""

import datetime as dt
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from innova_agent import db
from innova_agent.api import events as events_api
from innova_agent.api.confirmations import reply_language, section_of
from innova_agent.api.main import create_app
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from innova_agent.fixtures.confirmations import CASES, seed_confirmations
from innova_agent.models import AuditLog
from innova_agent.scoping import Scope
from steps.confirmations.read import ConfirmationReading
from steps.s03_po_line.confirmations_store import ConfirmationsStore
from steps.shared.contract import schema as cs
from tests.conftest import TEST_TOKEN, _clear_caches

# the list records matched confirmations and reads the recorded promises (Postgres)
pytestmark = pytest.mark.db
HEADERS = {"X-Internal-Token": TEST_TOKEN}


@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("confirmations")
    write_contract(ChainConfig(), out)
    return out


@pytest.fixture(scope="module")
def store(package_dir: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("store") / "confirmations.duckdb"
    seed_confirmations(package_dir, path)
    return path


@pytest.fixture(scope="module")
def export_date(package_dir: Path) -> dt.date:
    manifest = json.loads((package_dir / cs.CONTRACT_DIR / cs.MANIFEST).read_text("utf-8"))
    return dt.date.fromisoformat(manifest["export_date"])


def _client(package_dir: Path, store: Path | None, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("DATA_DIR", str(package_dir))
    monkeypatch.setenv("CONFIRMATIONS_STORE", str(store) if store else "")
    _clear_caches()
    events_api.clear_caches()
    return TestClient(create_app())


@pytest.fixture
def client(
    clean_db: str, package_dir: Path, store: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TestClient]:
    yield _client(package_dir, store, monkeypatch)
    events_api.clear_caches()


def _get(client: TestClient, as_of: dt.date, status: int = 200) -> Any:
    response = client.get("/ui/confirmations", headers=HEADERS, params={"as_of": as_of.isoformat()})
    assert response.status_code == status, response.text
    return response.json()


def test_sections_follow_the_stored_verdicts(client: TestClient, export_date: dt.date) -> None:
    body = _get(client, export_date)
    assert body["available"] is True and body["check_version"]
    assert body["counts"] == {"mismatched": 4, "matched": 1, "to_check": 1}
    assert body["not_confirmation"] == 1
    assert len(body["items"]) == len(CASES) - 1
    sections = [i["section"] for i in body["items"]]
    assert sections == sorted(sections, key=["mismatched", "to_check", "matched"].index)
    fields = sorted(f for i in body["items"] for f in i["fields"])
    assert fields == ["date", "item", "price", "quantity"]
    for item in body["items"]:
        if item["section"] == "mismatched":
            assert item["supplier"] and item["po_number"]
            assert {d["field"] for d in item["differences"]} >= set(item["fields"])
            for diff in item["differences"]:
                assert diff["po_value"] != diff["confirmed_value"]
        if item["section"] == "matched":
            assert item["differences"] == [] and item["n_ok"] > 0
        if item["section"] == "to_check":
            assert item["reason"] == "po_ref_unclear" and item["verdict"] is None


def test_only_emails_known_at_as_of(client: TestClient, store: Path) -> None:
    with ConfirmationsStore.read_only(store) as s:
        sent = sorted({d for _, d, _ in s.readings_until(dt.date(2100, 1, 1))})
    first = _get(client, sent[0])
    known = sum(first["counts"].values()) + first["not_confirmation"]
    assert 1 <= known < len(CASES)
    before = _get(client, sent[0] - dt.timedelta(days=1))
    assert before["items"] == [] and before["not_confirmation"] == 0


def test_no_store_is_an_empty_list(
    package_dir: Path, export_date: dt.date, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = _get(_client(package_dir, None, monkeypatch), export_date)
    assert body["available"] is False and body["items"] == []
    assert body["counts"] == {"mismatched": 0, "matched": 0, "to_check": 0}


def test_a_store_with_real_rows_is_locked_on_a_laptop(
    package_dir: Path,
    export_date: dt.date,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = tmp_path / "confirmations.duckdb"
    with ConfirmationsStore(real) as s:
        reading = ConfirmationReading(status="invalid_json", model="m", n_pdfs=1)
        s.insert_reading("e-1", export_date, reading, source="import", synthetic=False)
    response = _client(package_dir, real, monkeypatch).get(
        "/ui/confirmations", headers=HEADERS, params={"as_of": export_date.isoformat()}
    )
    assert response.status_code == 503 and "MACHINE=laptop" in response.json()["detail"]


def test_a_missing_store_is_unavailable(
    package_dir: Path, export_date: dt.date, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(package_dir, tmp_path / "absent.duckdb", monkeypatch)
    assert _get(client, export_date, 503)["detail"] == "confirmations store unavailable"


def test_as_of_after_the_data_and_the_token(client: TestClient, export_date: dt.date) -> None:
    _get(client, export_date + dt.timedelta(days=1), 422)
    assert (
        client.get("/ui/confirmations", params={"as_of": export_date.isoformat()}).status_code
        == 401
    )


@pytest.mark.parametrize(
    ("status", "verdict", "want"),
    [
        ("checked", "mismatch", "mismatched"),
        ("checked", "matched", "matched"),
        ("checked", "not_checked", "to_check"),
        ("to_check", None, "to_check"),
        ("not_confirmation", None, None),
    ],
)
def test_section_of(status: str, verdict: str | None, want: str | None) -> None:
    assert section_of({"status": status, "verdict": verdict}) == want


def test_a_scoped_buyer_sees_only_assigned_suppliers(
    clean_db: str,
    package_dir: Path,
    store: Path,
    export_date: dt.date,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _client(package_dir, store, monkeypatch)
    every = _get(client, export_date)["items"]
    assigned = next(i["supplier"] for i in every if i["section"] == "mismatched")
    scope = Scope(suppliers=frozenset({assigned}), buyer_codes=frozenset(), items=frozenset())
    app = client.app
    app.dependency_overrides[events_api.scope_of] = lambda: scope  # type: ignore[attr-defined]
    try:
        body = _get(client, export_date)
    finally:
        app.dependency_overrides.clear()  # type: ignore[attr-defined]
    assert body["items"] and {i["supplier"] for i in body["items"]} == {assigned}
    assert sum(body["counts"].values()) == len(body["items"]) < len(every)


# ---- the suggested reply (`GET .../reply`, `POST .../reply-use`) ------------------------------
def _reply(
    client: TestClient, doc_id: str, as_of: dt.date, status: int = 200, **params: str
) -> Any:
    response = client.get(
        f"/ui/confirmations/{doc_id}/reply",
        headers=HEADERS,
        params={"as_of": as_of.isoformat(), **params},
    )
    assert response.status_code == status, response.text
    return response.json()


def _items(client: TestClient, as_of: dt.date) -> list[dict[str, Any]]:
    return list(_get(client, as_of)["items"])


def test_every_mismatch_gets_a_reply_plan_and_a_draft(
    client: TestClient, export_date: dt.date
) -> None:
    asks: dict[str, set[str]] = {}
    for item in _items(client, export_date):
        if item["section"] != "mismatched":
            continue
        body = _reply(client, item["id"], export_date)
        plan, draft = body["plan"], body["draft"]
        assert body["id"] == plan["id"] == item["id"] and plan["replyable"] is True
        assert plan["why"] and len(plan["why"]) >= len(plan["asks"]) >= 1
        assert draft["drafted"] is True and draft["draft_only"] is True
        # the fake provider: the plain template, in the supplier's language
        assert (draft["source"], draft["fallback_reason"]) == ("template", "fake_provider")
        assert body["language"] == reply_language(None, body["supplier_language"])
        greeting = "Gentile fornitore," if body["language"] == "it" else "Dear supplier,"
        assert draft["body"].startswith(greeting)
        assert item["po_number"] in draft["subject"]
        for field in item["fields"]:
            asks.setdefault(field, set()).update(a["ask"] for a in plan["asks"])
    assert asks["quantity"] == {"correct_quantity"}
    assert asks["price"] == {"correct_price"}
    assert asks["item"] == {"check_lines"}
    assert asks["date"] <= {"accept", "keep_original_date", "partial_by_date"}


def test_a_later_date_runs_the_engine_as_of_the_email_day(
    client: TestClient, export_date: dt.date
) -> None:
    item = next(i for i in _items(client, export_date) if i["fields"] == ["date"])
    plan = _reply(client, item["id"], export_date)["plan"]
    [impact] = plan["impacts"]
    [diff] = item["differences"]
    assert impact["line_no"] == diff["po_line_no"][0]
    assert impact["action"] in ("accept", "chase", "ask_partial", "chase_and_reconfirm_customers")
    [ask] = plan["asks"]
    assert (ask["po_value"], ask["confirmed_value"]) == (diff["po_value"], diff["confirmed_value"])
    assert plan["why"][0]["rule"] in ("date_accept", "date_keep", "date_partial")
    # the engine reads the email day, not as_of: viewed on the email day, the same answer
    on_the_day = _reply(client, item["id"], dt.date.fromisoformat(item["sent_date"]))["plan"]
    assert on_the_day["impacts"] == plan["impacts"]


@pytest.mark.parametrize(
    ("asked", "supplier", "want"),
    [
        (None, None, "it"),
        (None, "it", "it"),
        (None, " IT ", "it"),
        (None, "en", "en"),
        (None, "de", "en"),
        ("it", "de", "it"),
        ("en", "it", "en"),
    ],
)
def test_reply_language_rule(asked: Any, supplier: str | None, want: str) -> None:
    assert reply_language(asked, supplier) == want


def test_the_reply_language(client: TestClient, export_date: dt.date) -> None:
    item = next(i for i in _items(client, export_date) if i["section"] == "mismatched")
    en = _reply(client, item["id"], export_date, lang="en")
    assert en["language"] == "en" and en["draft"]["body"].startswith("Dear supplier,")
    _reply(client, item["id"], export_date, 422, lang="de")


def test_order_not_told_asks_which_order(client: TestClient, export_date: dt.date) -> None:
    item = next(i for i in _items(client, export_date) if i["section"] == "to_check")
    body = _reply(client, item["id"], export_date)
    assert [a["ask"] for a in body["plan"]["asks"]] == ["which_order"]
    assert body["draft"]["drafted"] is True


def test_matched_has_nothing_to_reply(client: TestClient, export_date: dt.date) -> None:
    item = next(i for i in _items(client, export_date) if i["section"] == "matched")
    body = _reply(client, item["id"], export_date)
    assert body["draft"] is None
    assert (body["plan"]["replyable"], body["plan"]["not_replyable"]) == (False, "matched")


def test_reply_of_an_unknown_or_hidden_document_is_404(
    package_dir: Path, client: TestClient, export_date: dt.date, monkeypatch: pytest.MonkeyPatch
) -> None:
    _reply(client, "nope:0", export_date, 404)
    items = _items(client, export_date)
    item = next(i for i in items if i["section"] == "mismatched")
    first_day = min(i["sent_date"] for i in items)
    if item["sent_date"] > first_day:  # not known yet on an earlier day
        _reply(client, item["id"], dt.date.fromisoformat(first_day), 404)
    other = Scope(suppliers=frozenset({"00000000"}), buyer_codes=frozenset(), items=frozenset())
    app = client.app
    app.dependency_overrides[events_api.scope_of] = lambda: other  # type: ignore[attr-defined]
    try:
        _reply(client, item["id"], export_date, 404)
    finally:
        app.dependency_overrides.clear()  # type: ignore[attr-defined]
    _reply(_client(package_dir, None, monkeypatch), item["id"], export_date, 404)


def test_reply_use_refuses_a_bad_body_or_an_unknown_document(
    client: TestClient, export_date: dt.date
) -> None:
    item = next(i for i in _items(client, export_date) if i["section"] == "mismatched")

    def use(doc_id: str, **body: Any) -> int:
        return client.post(
            f"/ui/confirmations/{doc_id}/reply-use",
            headers=HEADERS,
            params={"as_of": export_date.isoformat()},
            json=body,
        ).status_code

    ok = {"language": "it", "actor": "planner-test"}
    assert use(item["id"], kind="reply_mailed", **ok) == 422
    assert use(item["id"], kind="reply_sent", language="it", actor="") == 422
    assert use("nope:0", kind="reply_sent", **ok) == 404


@pytest.mark.db
def test_reply_use_writes_one_audit_row_per_use(
    clean_db: str, client: TestClient, export_date: dt.date
) -> None:
    item = next(i for i in _items(client, export_date) if i["section"] == "mismatched")
    for kind in ("reply_copied", "reply_opened", "reply_sent"):
        response = client.post(
            f"/ui/confirmations/{item['id']}/reply-use",
            headers=HEADERS,
            params={"as_of": export_date.isoformat()},
            json={"kind": kind, "language": "en", "actor": "planner-test"},
        )
        assert response.status_code == 200, response.text
        entry = response.json()["entry_id"]
        with db.session_scope() as session:
            row = session.scalars(select(AuditLog).where(AuditLog.id == entry)).one()
            assert (row.action, row.entity_type, row.entity_id) == (
                kind,
                "confirmation",
                item["id"],
            )
            assert row.details["language"] == "en" and row.details["fields"] == item["fields"]
            assert "body" not in row.details and row.actor == "planner-test"
    _reply(client, item["id"], export_date)
    with db.session_scope() as session:
        runs = session.scalars(
            select(AuditLog).where(AuditLog.entity_id == item["id"], AuditLog.action == "agent_run")
        ).all()
        assert runs and runs[-1].details["asks"] and runs[-1].details["agent"] == "email"
        assert runs[-1].entity_type == "confirmation"
