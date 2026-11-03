"""Follow-up queue: approve / edit / reject / undo / bulk / send (.eml export), all audited."""

from datetime import date
from email import message_from_bytes
from pathlib import Path

import pytest
from sqlalchemy import text

from innova_agent import db, queue
from innova_agent.db import session_scope
from innova_agent.engine.run import run_engine
from innova_agent.fixtures.scenario import GeneratorConfig
from innova_agent.fixtures.writer import write_dataset
from innova_agent.importer.run import run_import
from innova_agent.readmodel.config import RulesConfig
from innova_agent.readmodel.service import ReadService
from innova_agent.readmodel.store import DataStore

pytestmark = pytest.mark.db
AS_OF = date(2025, 6, 30)


@pytest.fixture(scope="module")
def data_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("queue")
    write_dataset(GeneratorConfig(), out)
    return out


@pytest.fixture
def ids(data_dir: Path, clean_db: str) -> list[int]:
    run_import(data_dir, actor="test")
    run_engine(ReadService(DataStore(data_dir), RulesConfig()), AS_OF, actor="test")
    with session_scope() as s:
        return [r.id for r in queue.list_open(s, AS_OF)]


def _status(fid: int) -> str:
    with db.get_engine().connect() as c:
        return str(
            c.execute(text("SELECT status FROM follow_up WHERE id = :i"), {"i": fid}).scalar_one()
        )


def _audit(fid: int) -> list[str]:
    with db.get_engine().connect() as c:
        rows = c.execute(
            text("SELECT action FROM audit_log WHERE entity_type = 'follow_up' AND entity_id = :i "
                 "ORDER BY id"), {"i": str(fid)},
        ).all()  # fmt: skip
    return [r.action for r in rows]


def test_edit_then_approve_sends_and_exports_an_eml(ids: list[int], tmp_path: Path) -> None:
    fid = ids[0]
    with session_scope() as s:
        queue.edit(s, fid, actor="planner@x", subject="Updated subject", body="New body text")
        sent = queue.approve(s, fid, actor="planner@x", outbox=tmp_path)
    assert _status(fid) == "sent"
    eml = message_from_bytes(Path(sent.eml_path).read_bytes())  # type: ignore[arg-type]
    assert eml["Subject"] == "Updated subject" and "New body text" in eml.get_payload()
    assert eml["X-Innova-Follow-Up"] == str(fid)
    assert _audit(fid) == ["followup.edit", "followup.approve", "followup.sent"]


def test_undo_returns_a_sent_follow_up_to_the_queue(ids: list[int], tmp_path: Path) -> None:
    fid = ids[0]
    with session_scope() as s:
        sent = queue.approve(s, fid, actor="p", outbox=tmp_path)
        queue.undo(s, fid, actor="p")
    assert _status(fid) == "to_approve" and not Path(sent.eml_path).exists()  # type: ignore[arg-type]
    assert _audit(fid)[-1] == "followup.undo"


def test_reject_needs_a_reason_and_is_audited(ids: list[int]) -> None:
    fid = ids[0]
    with session_scope() as s, pytest.raises(queue.QueueError, match="reason"):
        queue.reject(s, fid, actor="p", reason="  ")
    with session_scope() as s:
        queue.reject(s, fid, actor="p", reason="Already chased by phone")
    assert _status(fid) == "rejected" and _audit(fid) == ["followup.reject"]


def test_bulk_approve_and_illegal_transitions(ids: list[int], tmp_path: Path) -> None:
    with session_scope() as s:
        done = queue.bulk_approve(s, ids[:3], actor="p", outbox=tmp_path)
    assert len(done) == 3 and all(_status(i) == "sent" for i in ids[:3])
    with session_scope() as s, pytest.raises(queue.QueueError, match="not waiting"):
        queue.edit(s, ids[0], actor="p", subject="x", body="y")
    with session_scope() as s, pytest.raises(queue.QueueError, match="no follow-up"):
        queue.approve(s, 999_999, actor="p", outbox=tmp_path)


# -- HTTP ---------------------------------------------------------------------------------------
def test_queue_endpoints(
    data_dir: Path, ids: list[int], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi.testclient import TestClient

    from innova_agent.api import ui
    from innova_agent.api.main import create_app
    from tests.conftest import TEST_TOKEN, _clear_caches

    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("OUTBOX_DIR", str(tmp_path / "outbox"))
    _clear_caches()
    ui._services.clear()
    client = TestClient(create_app())
    h = {"X-Internal-Token": TEST_TOKEN}

    listed = client.get("/queue", headers=h, params={"as_of": "2025-06-30"}).json()["items"]
    assert {int(i["id"]) for i in listed} == set(ids)
    fid = ids[0]
    ok = client.post(f"/queue/{fid}/approve", headers=h, json={"actor": "planner@x"})
    assert ok.status_code == 200 and ok.json()["status"] == "sent"
    assert (tmp_path / "outbox" / f"follow-up-{fid}.eml").exists()
    again = client.post(f"/queue/{fid}/approve", headers=h, json={"actor": "planner@x"})
    assert again.status_code == 409
    assert (
        client.post(f"/queue/{fid}/undo", headers=h, json={"actor": "p"}).json()["status"]
        == "to_approve"
    )
    assert client.post("/queue/999999/approve", headers=h, json={"actor": "p"}).status_code == 404
    no_reason = client.post(f"/queue/{fid}/reject", headers=h, json={"actor": "p", "reason": ""})
    assert no_reason.status_code == 422
    assert (
        client.post("/queue/approve", headers=h, json={"actor": "p", "ids": ids[:2]}).status_code
        == 200
    )
    ui._services.clear()
