"""The stable event key (16 Nov 2026): one shared pure function (`steps.shared.engine.keys`),
carried by the engine's `events` table, and the audit log keyed by it, with the old rows keyed by
the bare event id still read (append-only: nothing rewritten).

Night 1 / night 2: the same synthetic package, then a copy with one more event for an older
email, which shifts every later `event_id` by one."""

import json
import shutil
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from innova_agent import audit, db
from innova_agent.api import events as events_api
from innova_agent.api.exports import _parse_decision, latest_decisions
from innova_agent.api.main import create_app
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from innova_agent.models import AuditLog
from innova_agent.pipeline.models import DailyRun
from innova_agent.pipeline.run import run_daily_triage
from innova_agent.tools import registry
from innova_agent.tools.context import (
    DECISION_ACTION,
    DECISION_ENTITY,
    MemoryDecisionLog,
    ToolContext,
    po_line_changed,
)
from innova_agent.tools.models import LogDecisionOutput
from steps.s03_po_line.events import build_events
from steps.shared.contract import schema as cs
from steps.shared.data.contract_data import ContractData
from steps.shared.engine.keys import event_key, event_key_of
from tests.conftest import TEST_TOKEN

ANCHOR = "2025-06-16"
HEADERS = {"X-Internal-Token": TEST_TOKEN}


# ---------------------------------------------------------------- the pure function
@pytest.mark.parametrize(
    ("row", "expected"),
    [
        ({"email_id": "90001", "line_no": 1, "event_scope": "line"}, "90001|1"),
        # a line event ignores its PO line: a re-link to another line keeps the key
        (
            {"email_id": "90001", "line_no": 2, "event_scope": "line", "a": "2025", "n": "9"},
            "90001|2",
        ),
        (
            {
                "email_id": "90001",
                "line_no": 1,
                "event_scope": "order",
                "a": "2025",
                "s": "",
                "n": "1370",
                "r": "1",
            },
            "90001|1|2025||1370|1",
        ),
        # codes compared with upper(trim()); a missing `s` is ''
        (
            {
                "email_id": " 90001 ",
                "line_no": 3,
                "event_scope": "order",
                "a": " 2025",
                "s": None,
                "n": "ab12 ",
                "r": "2",
            },
            "90001|3|2025||AB12|2",
        ),
    ],
)
def test_line_vs_order_key(row: dict[str, Any], expected: str) -> None:
    assert event_key_of(row) == expected
    assert not expected.isdigit()  # never equal to an old bare-id audit row


@pytest.mark.parametrize(
    "row",
    [
        {"email_id": None, "line_no": 1, "event_scope": "line"},
        {"email_id": "1", "line_no": None, "event_scope": "line"},
        {"email_id": "1", "line_no": 1, "event_scope": "order", "a": "2025", "n": None},
    ],
)
def test_key_refuses_an_incomplete_row(row: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="event key"):
        event_key_of(row)


def test_two_order_events_from_one_email_line_get_two_keys() -> None:
    """One email line fans out to every open line of the order: one key per PO line, and none
    equal to the same line's line-level key."""
    lines = (("2025", "", "500", "1"), ("2025", "", "500", "2"))
    keys = {event_key("77", 4, "order", *po) for po in lines}
    assert keys == {"77|4|2025||500|1", "77|4|2025||500|2"}
    assert event_key("77", 4, "line") not in keys


# ---------------------------------------------------------------- the engine's events table
_DELAY_COLUMNS = """
    email_id VARCHAR, line_no INTEGER, sent_date DATE, event_type VARCHAR, event_scope VARCHAR,
    match_confidence VARCHAR, a VARCHAR, s VARCHAR, n VARCHAR, r VARCHAR, item VARCHAR,
    po_supplier VARCHAR, qty_used DOUBLE, po_qty DOUBLE, d_original DATE, new_date DATE,
    date_kind VARCHAR, slip_days_vs_original BIGINT, d_received DATE, qty_now DOUBLE,
    date_now DATE, qty_later DOUBLE, date_later DATE, split_status VARCHAR"""


def _delay(email: str, line: int, sent: str, scope: str, n: str, r: str = "1") -> tuple[Any, ...]:
    return (email, line, sent, "delay_notice", scope, "high", "2025", "", n, r, "IT1", "10000001",
            1.0, 1.0, "2025-07-01", "2025-07-10", "arrival", 9, None, None, None, None, None,
            "none")  # fmt: skip


NIGHT_1 = [
    _delay("100", 1, "2025-06-02", "line", "11"),
    _delay("200", 1, "2025-06-05", "order", "22", "1"),
    _delay("200", 1, "2025-06-05", "order", "22", "2"),
    _delay("300", 2, "2025-06-09", "line", "33"),
]
OLDER_EMAIL = _delay("050", 1, "2025-06-01", "line", "44")  # sorts first: every id shifts


def _events(rows: list[tuple[Any, ...]]) -> dict[str, int]:
    """event_key -> event_id of the engine's `events` table over `rows`."""
    con = duckdb.connect()
    try:
        con.execute(f"CREATE TABLE delay_events ({_DELAY_COLUMNS})")
        con.executemany(f"INSERT INTO delay_events VALUES ({', '.join('?' * 24)})", rows)
        con.execute(
            "CREATE TABLE po_lines (a VARCHAR, s VARCHAR, n VARCHAR, r VARCHAR, item VARCHAR, "
            "line_value DOUBLE, qty DOUBLE)"
        )
        table = build_events(con)
    finally:
        con.close()
    out = {str(r["event_key"]): int(r["event_id"]) for r in table.to_pylist()}
    assert len(out) == table.num_rows  # unique keys
    return out


def test_an_event_for_an_older_email_leaves_every_other_key_unchanged() -> None:
    night_1 = _events(NIGHT_1)
    night_2 = _events([*NIGHT_1, OLDER_EMAIL])
    assert night_1 == {"100|1": 1, "200|1|2025||22|1": 2, "200|1|2025||22|2": 3, "300|2": 4}
    assert set(night_2) == {*night_1, "050|1"}
    # every id moved, every key stayed on its event
    assert {k: night_2[k] for k in night_1} == {k: i + 1 for k, i in night_1.items()}


# ---------------------------------------------------------------- the log_decision tool
def test_log_decision_reads_the_key_from_the_event_row(package_dir: Path) -> None:
    with ContractData(package_dir) as data:
        event = data.events()[0]
        log = MemoryDecisionLog()
        payload = {
            "event_id": int(event["event_id"]),
            "proposal": "chase",
            "planner_action": "accept",
            "actor": "planner-test",
            "as_of": ANCHOR,
        }
        out = registry.call(ToolContext(data=data, decisions=log), "log_decision", payload)
    assert isinstance(out, LogDecisionOutput)
    assert out.event_key == event["event_key"] == event_key_of(event)
    entry = log.entries[0][2]
    assert entry.entity_id == event["event_key"]
    assert entry.details()["event_id"] == event["event_id"]


# ---------------------------------------------------------------- night 1 -> night 2 (API)
@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("key-night-1")
    write_contract(ChainConfig(), out)
    return out


@pytest.fixture(scope="module")
def night_2_dir(package_dir: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Night 1's package plus one event for an older email: copied from the first event, on its
    day, under an email id that sorts before it, so every event id moves up by one."""
    out = tmp_path_factory.mktemp("key-night-2")
    shutil.copytree(package_dir, out, dirs_exist_ok=True)
    path = out / cs.CONTRACT_DIR / cs.DELAY_EVENTS.file
    table = pq.read_table(path)
    rows = table.to_pylist()
    first = min(rows, key=lambda r: (r["sent_date"], r["email_id"], r["line_no"]))
    pq.write_table(
        pa.Table.from_pylist([*rows, {**first, "email_id": "0"}], schema=table.schema), path
    )
    manifest = out / cs.CONTRACT_DIR / cs.MANIFEST
    loaded = json.loads(manifest.read_text("utf-8"))
    loaded["row_counts"]["delay_events"] = len(rows) + 1
    manifest.write_text(json.dumps(loaded), encoding="utf-8")
    return out


def _run(data_dir: Path) -> DailyRun:
    with ContractData(data_dir) as data:
        return run_daily_triage(data, date.fromisoformat(ANCHOR))


@pytest.fixture(autouse=True)
def _fresh_caches() -> Iterator[None]:
    yield
    events_api.clear_caches()


def _client(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """A client on `data_dir` (one night's package): settings and caches dropped first."""
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    from tests.conftest import _clear_caches

    _clear_caches()
    events_api.clear_caches()
    return TestClient(create_app())


def _decisions(client: TestClient, key: str) -> list[int]:
    response = client.get(f"/ui/events/{key}/decisions", headers=HEADERS, params={"as_of": ANCHOR})
    assert response.status_code == 200, response.text
    return [int(d["id"]) for d in response.json()["items"]]


def test_a_decision_of_night_1_is_found_on_night_2(
    clean_db: str, package_dir: Path, night_2_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_1, run_2 = _run(package_dir), _run(night_2_dir)
    by_id_2 = {i.event_id: i for i in run_2.items if i.source == "announced"}
    # an item of the day whose night-1 id names another event of the same day on night 2
    item_1 = next(i for i in run_1.items if i.source == "announced" and i.event_id in by_id_2)
    taken = by_id_2[item_1.event_id]
    assert taken.event_key != item_1.event_key
    item_2 = next(i for i in run_2.items if i.event_key == item_1.event_key)
    assert item_2.event_id == item_1.event_id + 1  # renumbered

    client = _client(package_dir, monkeypatch)
    response = client.post(
        f"/ui/events/{item_1.key}/decision",
        headers=HEADERS,
        params={"as_of": ANCHOR},
        json={
            "planner_action": "accept",
            "event_key": item_1.event_key,
            "reason": "night 1",
            "actor": "planner-test",
        },
    )
    assert response.status_code == 200, response.text
    entry = int(response.json()["entry_id"])
    assert response.json()["event_key"] == item_1.event_key
    with db.session_scope() as session:
        row = session.get(AuditLog, entry)
        assert row is not None and row.entity_id == item_1.event_key
        assert row.details["event_id"] == item_1.event_id
        assert row.details["event_key"] == item_1.event_key

    client = _client(night_2_dir, monkeypatch)
    assert entry in _decisions(client, item_2.key)  # same event, new id
    assert entry not in _decisions(client, taken.key)  # another event, the old id

    # a page still open from night 1 posts on the old route key: refused, nothing logged
    stale = client.post(
        f"/ui/events/{item_1.key}/decision",
        headers=HEADERS,
        params={"as_of": ANCHOR},
        json={
            "planner_action": "reject",
            "event_key": item_1.event_key,
            "reason": "stale page",
            "actor": "planner-test",
        },
    )
    assert stale.status_code == 409, stale.text
    with db.session_scope() as session:
        assert session.scalar(select(func.max(AuditLog.id))) == entry


def test_an_old_row_keyed_by_the_bare_event_id_is_still_read(
    clean_db: str, package_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    item = next(i for i in _run(package_dir).items if i.source == "announced")
    with db.session_scope() as session:
        legacy = audit.record(
            session,
            actor="planner-test",
            action=DECISION_ACTION,
            entity_type=DECISION_ENTITY,
            entity_id=str(item.event_id),
            details={
                "proposal": "chase",
                "planner_action": "reject",
                "reason": "",
                "as_of": ANCHOR,
            },
        )
        legacy_id = legacy.id
    client = _client(package_dir, monkeypatch)
    assert legacy_id in _decisions(client, item.key)


@pytest.mark.parametrize(
    ("entity_id", "details", "expected"),
    [
        ("17", {"as_of": ANCHOR}, (17, None)),
        ("90001|1", {"as_of": ANCHOR, "event_id": 17, "event_key": "90001|1"}, (17, "90001|1")),
        ("90001|1", {"as_of": ANCHOR}, None),  # a keyed row the app did not write
        ("demo", {"as_of": ANCHOR}, None),
    ],
)
def test_the_decision_export_reads_old_and_keyed_rows(
    entity_id: str, details: dict[str, Any], expected: tuple[int, str | None] | None
) -> None:
    row = AuditLog(
        id=1, at=datetime(2025, 6, 16, tzinfo=UTC), actor="planner-test", action=DECISION_ACTION,
        entity_type=DECISION_ENTITY, entity_id=entity_id, details=details,
    )  # fmt: skip
    parsed = _parse_decision(row)
    assert (None if parsed is None else (parsed.event_id, parsed.event_key)) == expected


# ---------------------------------------------------------------- a re-link to another PO line
@pytest.mark.parametrize(
    ("details", "current", "changed"),
    [
        ({}, ("2025", "", "11", "1"), False),  # logged before 16 Nov: no PO line stored
        ({"po_line": {"a": "2025", "s": "", "n": "11", "r": "1"}}, ("2025", "", "11", "1"), False),
        # codes compared with upper(trim()); a missing `s` is ''
        ({"po_line": {"a": " 2025", "s": None, "n": "ab1 ", "r": "1"}}, ("2025", "", "AB1", "1"),
         False),
        ({"po_line": {"a": "2025", "s": "", "n": "11", "r": "1"}}, ("2025", "", "11", "2"), True),
        ({"po_line": {"a": "2025", "s": "", "n": "11", "r": "1"}}, ("2025", "", "12", "1"), True),
        ({"po_line": "2025/11/1"}, ("2025", "", "12", "1"), False),  # not written by the app
    ],
)  # fmt: skip
def test_po_line_changed(
    details: dict[str, Any], current: tuple[str, str, str, str], changed: bool
) -> None:
    assert po_line_changed(details, current) is changed


def test_log_decision_stores_the_po_line_of_the_event_row(package_dir: Path) -> None:
    with ContractData(package_dir) as data:
        event = data.events()[0]
        log = MemoryDecisionLog()
        payload = {
            "event_id": int(event["event_id"]),
            "proposal": "chase",
            "planner_action": "accept",
            "actor": "planner-test",
            "as_of": ANCHOR,
        }
        registry.call(ToolContext(data=data, decisions=log), "log_decision", payload)
        # a key that names another event than the id: the PO line is not taken from that row
        other = {**payload, "event_key": "not-this-event|1"}
        registry.call(ToolContext(data=data, decisions=log), "log_decision", other)
    first, second = (e[2].details() for e in log.entries)
    assert first["po_line"] == {f: event[f] for f in ("a", "s", "n", "r")}
    assert "po_line" not in second


def _moved_line_event(package_dir: Path) -> tuple[DailyRun, dict[str, Any], dict[str, Any]]:
    """A line-level item of the day, its delay_events row, and another PO line of its item."""
    run = _run(package_dir)
    contract = package_dir / cs.CONTRACT_DIR
    rows = pq.read_table(contract / cs.DELAY_EVENTS.file).to_pylist()
    po_lines = pq.read_table(contract / cs.PO_LINES.file).to_pylist()
    for item in run.items:
        if item.source != "announced" or item.event.event_scope != "line":
            continue
        row = next(
            r
            for r in rows
            if r["email_id"] == item.event.email_id and r["line_no"] == item.event.line_no
        )
        here = (row["a"], row["s"], row["n"], row["r"])
        other = next(
            (
                p
                for p in po_lines
                if p["item"] == row["item"] and (p["a"], p["s"], p["n"], p["r"]) != here
            ),
            None,
        )
        if other is not None:
            return run, row, other
    raise AssertionError("the synthetic package has no line event with a second PO line")


@pytest.fixture(scope="module")
def relinked_dir(package_dir: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Night 1's package with one line-level event re-linked to another PO line of its item:
    same email and line, so the same `event_key`."""
    out = tmp_path_factory.mktemp("key-relinked")
    shutil.copytree(package_dir, out, dirs_exist_ok=True)
    _, moved, other = _moved_line_event(package_dir)
    path = out / cs.CONTRACT_DIR / cs.DELAY_EVENTS.file
    table = pq.read_table(path)
    rows = [
        {
            **r,
            **{f: other[f] for f in ("a", "s", "n", "r")},
            "po_supplier": other["supplier"],
            "po_qty": other["qty"],
            "d_original": other["d_original"],
        }
        if r == moved
        else r
        for r in table.to_pylist()
    ]
    pq.write_table(pa.Table.from_pylist(rows, schema=table.schema), path)
    return out


def _decisions_body(client: TestClient, key: str) -> dict[str, Any]:
    response = client.get(f"/ui/events/{key}/decisions", headers=HEADERS, params={"as_of": ANCHOR})
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _legacy_keyed_row(item: Any) -> int:
    """A row under the item's key written without a PO line (as before 16 Nov 2026)."""
    with db.session_scope() as session:
        row = audit.record(
            session,
            actor="planner-test",
            action=DECISION_ACTION,
            entity_type=DECISION_ENTITY,
            entity_id=item.event_key,
            details={
                "proposal": "chase",
                "planner_action": "reject",
                "reason": "",
                "as_of": ANCHOR,
                "event_id": item.event_id,
                "event_key": item.event_key,
            },
        )
        return int(row.id)


def test_a_decision_does_not_follow_its_line_onto_another_po_line(
    clean_db: str, package_dir: Path, relinked_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_1, moved, _ = _moved_line_event(package_dir)
    item_1 = next(
        i
        for i in run_1.items
        if (i.event.email_id, i.event.line_no) == (moved["email_id"], moved["line_no"])
    )
    client_1 = _client(package_dir, monkeypatch)
    response = client_1.post(
        f"/ui/events/{item_1.key}/decision",
        headers=HEADERS,
        params={"as_of": ANCHOR},
        json={
            "planner_action": "accept",
            "event_key": item_1.event_key,
            "reason": "on PO X",
            "actor": "planner-test",
        },
    )
    assert response.status_code == 200, response.text
    entry = int(response.json()["entry_id"])
    with db.session_scope() as session:
        row = session.get(AuditLog, entry)
        assert row is not None
        assert row.details["po_line"] == item_1.event.po_line.model_dump()

    # same PO line: the decision is the item's
    same = _decisions_body(client_1, item_1.key)
    assert [d["id"] for d in same["items"]] == [entry]
    assert same["stale_items"] == []
    with db.session_scope() as session:
        assert latest_decisions(session, run_1, list(run_1.items), False)[item_1.event_key] == (
            "accept"
        )

    # re-linked to PO Y under the same key: stale, not the item's decision, not decided in Today
    run_2 = _run(relinked_dir)
    item_2 = next(i for i in run_2.items if i.event_key == item_1.event_key)
    assert item_2.event.po_line != item_1.event.po_line
    client_2 = _client(relinked_dir, monkeypatch)
    moved_body = _decisions_body(client_2, item_2.key)
    assert moved_body["items"] == []
    assert [d["id"] for d in moved_body["stale_items"]] == [entry]
    with db.session_scope() as session:
        assert item_2.event_key not in latest_decisions(session, run_2, list(run_2.items), False)

    # an older row without a PO line keeps today's behaviour: it is the item's decision
    legacy_id = _legacy_keyed_row(item_2)
    moved_body = _decisions_body(client_2, item_2.key)
    assert [d["id"] for d in moved_body["items"]] == [legacy_id]
    assert [d["id"] for d in moved_body["stale_items"]] == [entry]
    with db.session_scope() as session:
        assert latest_decisions(session, run_2, list(run_2.items), False)[item_2.event_key] == (
            "reject"
        )
