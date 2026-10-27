"""`innova-agent replay --as-of`: engine run persists follow-up candidates, idempotently."""

from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import text

from innova_agent import db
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
    out = tmp_path_factory.mktemp("engine")
    write_dataset(GeneratorConfig(), out)
    return out


@pytest.fixture
def service(data_dir: Path, clean_db: str) -> ReadService:
    with db.get_engine().begin() as conn:
        conn.execute(text("DELETE FROM follow_up"))
    run_import(data_dir, actor="test")
    return ReadService(DataStore(data_dir), RulesConfig())


def _rows() -> list[tuple[str, str, str, float]]:
    with db.get_engine().connect() as conn:
        return [
            tuple(r)
            for r in conn.execute(
                text("SELECT key, trigger, status, priority FROM follow_up ORDER BY key, trigger")
            ).all()
        ]


def test_replay_persists_candidates_and_is_idempotent(service: ReadService) -> None:
    first = run_engine(service, AS_OF, actor="test")
    rows = _rows()
    assert first.created == len(rows) > 0
    assert all(status == "to_approve" for _, _, status, _ in rows)
    assert {key for key, *_ in rows} == {c.view.facts.key for c in service.candidates(AS_OF)}

    again = run_engine(service, AS_OF, actor="test")
    assert again.created == 0 and _rows() == rows


def test_an_open_follow_up_blocks_a_new_one_on_the_same_line(service: ReadService) -> None:
    run_engine(service, AS_OF, actor="test")
    before = len(_rows())
    later = run_engine(service, date(2025, 7, 2), actor="test")
    keys = [key for key, *_ in _rows()]
    assert len(keys) == len(set(keys)), "one open follow-up per PO line"
    assert len(_rows()) == before + later.created


def test_stored_drafts_are_the_checked_rephrase(service: ReadService) -> None:
    run_engine(service, AS_OF, actor="test")
    with db.get_engine().connect() as conn:
        bodies = [r.body for r in conn.execute(text("SELECT body FROM follow_up")).all()]
        details = conn.execute(
            text(
                "SELECT details FROM audit_log WHERE action = 'engine.run' ORDER BY id DESC LIMIT 1"
            )
        ).scalar_one()
    assert bodies and all(b.startswith(("Buongiorno a tutti,", "Good morning,")) for b in bodies)
    assert details["provider"] == "fake" and details["drafts"]["llm"] == len(bodies)
