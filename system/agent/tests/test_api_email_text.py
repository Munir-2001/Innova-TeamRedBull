"""Email text in the event detail (#12): optional `email_bodies`, off by default
(SHOW_EMAIL_TEXT=false). Hidden by default, shown when on, never in logs, the detail, the cards
or the exports. And the Today card's new presentation fields (reason line, supplier reliability).
Synthetic package only; assertions on keys, flags and a fixed phrase of the fake texts."""

import logging
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from innova_agent.api import events as events_api
from innova_agent.api.events_schemas import EventCard
from innova_agent.api.main import create_app
from innova_agent.data.contract_data import ContractData
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from innova_agent.pipeline.models import DailyRun
from innova_agent.pipeline.run import run_daily_triage
from innova_agent.tools.propose_action import POOR_SUPPLIER_LATE_SHARE
from tests.conftest import TEST_TOKEN, _clear_caches

ANCHOR = "2025-06-16"
HEADERS = {"X-Internal-Token": TEST_TOKEN}
PHRASE = "Ci scusiamo per il disagio"  # in every synthetic email text


@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("email-text-contract")
    write_contract(ChainConfig(), out)
    return out


@pytest.fixture(scope="module")
def anchor_run(package_dir: Path) -> DailyRun:
    with ContractData(package_dir) as data:
        return run_daily_triage(data, date.fromisoformat(ANCHOR))


def _client(data_dir: Path, monkeypatch: pytest.MonkeyPatch, show: str | None) -> TestClient:
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    if show is None:
        monkeypatch.delenv("SHOW_EMAIL_TEXT", raising=False)
    else:
        monkeypatch.setenv("SHOW_EMAIL_TEXT", show)
    _clear_caches()
    events_api.clear_caches()
    return TestClient(create_app())


@pytest.fixture
def off(package_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    yield _client(package_dir, monkeypatch, None)
    events_api.clear_caches()


@pytest.fixture
def on(package_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    yield _client(package_dir, monkeypatch, "true")
    events_api.clear_caches()


def _get(client: TestClient, path: str, **params: Any) -> Any:
    return client.get(path, headers=HEADERS, params={"as_of": ANCHOR, **params})


def _announced(run: DailyRun) -> str:
    return next(i.key for i in run.items if i.source == "announced")


# ---------------------------------------------------------------- email text
def test_hidden_by_default(off: TestClient, anchor_run: DailyRun) -> None:
    meta = _get(off, "/ui/events-meta").json()
    assert meta["show_email_text"] is False
    response = _get(off, f"/ui/events/{_announced(anchor_run)}/email-text")
    assert response.status_code == 404
    assert PHRASE not in response.text


def test_requires_the_internal_token(off: TestClient) -> None:
    assert off.get("/ui/events/x/email-text").status_code == 401


def test_shown_when_on(on: TestClient, anchor_run: DailyRun) -> None:
    assert _get(on, "/ui/events-meta").json()["show_email_text"] is True
    key = _announced(anchor_run)
    item = next(i for i in anchor_run.items if i.key == key)
    response = _get(on, f"/ui/events/{key}/email-text")
    assert response.status_code == 200
    body = response.json()
    assert body["key"] == key and body["email_id"] == item.event.email_id
    assert PHRASE in body["body"]


def test_predicted_items_have_no_email(on: TestClient, anchor_run: DailyRun) -> None:
    key = next(i.key for i in anchor_run.items if i.source == "predicted")
    assert _get(on, f"/ui/events/{key}/email-text").status_code == 404


def test_on_without_the_table_is_hidden(
    package_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, anchor_run: DailyRun
) -> None:
    import json
    import shutil

    from innova_agent.contract import schema as cs

    copy = tmp_path / "nobodies"
    shutil.copytree(package_dir, copy)
    root = copy / cs.CONTRACT_DIR
    (root / cs.EMAIL_BODIES.file).unlink()
    manifest = json.loads((root / cs.MANIFEST).read_text("utf-8"))
    manifest["row_counts"].pop(cs.EMAIL_BODIES.name)
    (root / cs.MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")
    client = _client(copy, monkeypatch, "true")
    try:
        assert _get(client, "/ui/events-meta").json()["show_email_text"] is False
        response = _get(client, f"/ui/events/{_announced(anchor_run)}/email-text")
        assert response.status_code == 404
    finally:
        events_api.clear_caches()


def test_never_in_logs_detail_cards_or_exports(
    on: TestClient, anchor_run: DailyRun, caplog: pytest.LogCaptureFixture
) -> None:
    key = _announced(anchor_run)
    with caplog.at_level(logging.DEBUG):
        assert _get(on, f"/ui/events/{key}/email-text").status_code == 200
        texts = [
            _get(on, "/ui/events").text,
            _get(on, f"/ui/events/{key}").text,
            _get(on, f"/ui/events/{key}/links").text,
            _get(on, "/ui/exports/today.csv", lang="it").content.decode("utf-8-sig"),
            _get(on, "/ui/exports/today.csv", lang="en").content.decode("utf-8-sig"),
        ]
        pdf = _get(on, "/ui/exports/today.pdf").content
    assert all(PHRASE not in text for text in texts)
    assert PHRASE.encode() not in pdf
    assert PHRASE not in caplog.text
    assert all(PHRASE not in str(r.__dict__) for r in caplog.records)


# ---------------------------------------------------------------- Today card fields
def test_cards_carry_reason_line_and_supplier_reliability(
    off: TestClient, anchor_run: DailyRun
) -> None:
    cards = {c["key"]: c for c in _get(off, "/ui/events").json()["items"]}
    assert cards
    for item in anchor_run.items:
        card = cards[item.key]
        expected = EventCard.of(item)
        assert card["supplier_late_share"] == item.supplier.late_share
        assert card["supplier_p80_slip_days"] == item.supplier.p80_reslip_days
        assert card["supplier_lines"] == item.supplier.n_lines
        share = item.supplier.late_share
        assert card["supplier_poor"] is (share is not None and share >= POOR_SUPPLIER_LATE_SHARE)
        hit = any(link.hit for link in item.impact.links)
        assert (card["reason_line"] is not None) is hit
        assert card["reason_line"] == (
            expected.reason_line.model_dump() if expected.reason_line else None
        )


def test_detail_text_has_the_reason_line(off: TestClient, anchor_run: DailyRun) -> None:
    item = next(i for i in anchor_run.items if i.urgency == "High")
    detail = _get(off, f"/ui/events/{item.key}").json()
    line = detail["text"]["reason_line"]
    assert line is not None
    assert "margine cliente −" in line["it"] and "customer margin −" in line["en"]
    assert detail["proposal"]["reason"] == item.proposal.reason  # the machine reason unchanged
