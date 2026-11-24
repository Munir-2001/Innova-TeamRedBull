"""Readings store (steps/s02_delay_event/readings_store.py), on temp dirs and synthetic rows."""

from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import pytest

from innova_agent.cli import main
from steps.s02_delay_event.readings_store import ReadingKey, ReadingsStore

QWEN = ReadingKey("ollama", "qwen-test", "v3b")
HAIKU = ReadingKey("anthropic", "haiku-test", "v3b")
FAKE = ReadingKey("fake", "fake", "v3b")


def _run(key: ReadingKey, message_id: str, attempt: int = 1, **extra: Any) -> dict[str, Any]:
    return {
        "run_id": f"run-{attempt}",
        "message_id": message_id,
        "provider": key.provider,
        "model": key.model,
        "prompt_version": key.prompt_version,
        "attempt": attempt,
        "status": "ok",
        "sent_date": date(2025, 4, 1),
        "n_lines": 1,
        **extra,
    }


def _line(run: dict[str, Any], line_no: int, new_date: date) -> dict[str, Any]:
    keys = ("run_id", "message_id", "provider", "model", "prompt_version", "attempt")
    return {
        **{k: run[k] for k in keys},
        "line_no": line_no,
        "order_number": "PO-1",
        "quantity": 10.0,
        "new_date": new_date,
        "qty_status": "ok",
        "date_status": "confirmed",
        "new_date_weekend": False,
        "date_kind": "delivery",
        "split_status": "none",
    }


@pytest.fixture
def store(tmp_path: Path) -> ReadingsStore:
    return ReadingsStore(tmp_path / "stores" / "readings.duckdb")


def test_two_models_read_the_same_email_side_by_side(store: ReadingsStore) -> None:
    q = _run(QWEN, "m1")
    h = _run(HAIKU, "m1", tokens_in=900, tokens_out=120, cost=0.001)
    store.insert_reading(q, [_line(q, 1, date(2025, 5, 2))])
    store.insert_reading(h, [_line(h, 1, date(2025, 5, 9))])
    assert store.lines(QWEN, "m1")[0]["new_date"] == date(2025, 5, 2)
    assert store.lines(HAIKU, "m1")[0]["new_date"] == date(2025, 5, 9)
    assert store.counts()["reading_lines"] == 2
    store.close()


def test_fake_reading_does_not_mark_done_for_another_model(store: ReadingsStore) -> None:
    f = _run(FAKE, "m1")
    store.insert_reading(f, [_line(f, 1, date(2025, 5, 2))])
    assert store.done_ids(FAKE) == {"m1"}
    assert store.done_ids(QWEN) == set()
    assert store.done_ids(ReadingKey("fake", "fake", "v4")) == set()
    store.close()


def test_done_ids_and_attempts_per_key(store: ReadingsStore) -> None:
    store.insert_failure({**_run(QWEN, "m1"), "status": "failed", "error": "invalid_json"})
    store.insert_failure({**_run(QWEN, "m2"), "status": "failed", "error": "timeout"})
    ok = _run(QWEN, "m2", attempt=2)
    store.insert_reading(ok, [])
    h = _run(HAIKU, "m1")
    store.insert_reading(h, [])
    assert store.done_ids(QWEN) == {"m2"}
    assert store.done_ids(HAIKU) == {"m1"}
    assert store.attempts(QWEN) == {"m1": 1, "m2": 2}
    assert store.attempts(HAIKU) == {"m1": 1}
    store.close()


def test_readings_latest_picks_the_right_one(store: ReadingsStore) -> None:
    store.insert_failure({**_run(QWEN, "m1", attempt=1), "status": "failed", "error": "timeout"})
    ok = _run(QWEN, "m1", attempt=2, event_type="delay")
    store.insert_reading(ok, [_line(ok, 1, date(2025, 5, 2))])
    store.insert_failure({**_run(QWEN, "m1", attempt=3), "status": "failed", "error": "timeout"})
    other = _run(HAIKU, "m1", event_type="confirmation")
    store.insert_reading(other, [])
    only_failed = {**_run(QWEN, "m2"), "status": "failed", "error": "timeout"}
    store.insert_failure(only_failed)

    latest = store.latest(QWEN)
    assert [(r["message_id"], r["attempt"], r["event_type"]) for r in latest] == [
        ("m1", 2, "delay")
    ]
    assert [r["event_type"] for r in store.latest(HAIKU)] == ["confirmation"]
    assert store.counts()["readings_latest"] == 2
    store.close()


def test_key_counts_are_the_successful_readings_per_key(tmp_path: Path) -> None:
    path = tmp_path / "readings.duckdb"
    with ReadingsStore(path) as store:
        assert store.key_counts() == {}
        store.insert_failure({**_run(QWEN, "m1"), "status": "failed", "error": "timeout"})
        store.insert_reading(_run(QWEN, "m1", attempt=2), [])
        store.insert_reading(_run(QWEN, "m2"), [])
        store.insert_reading(_run(HAIKU, "m1"), [])
        store.insert_failure({**_run(FAKE, "m1"), "status": "failed", "error": "timeout"})
        assert store.key_counts() == {QWEN: 2, HAIKU: 1}  # a key with failures only is no key
    with ReadingsStore.read_only(path) as reader:
        assert reader.key_counts() == {QWEN: 2, HAIKU: 1}


def test_insert_only_guards(store: ReadingsStore) -> None:
    ok = _run(QWEN, "m1")
    store.insert_reading(ok, [_line(ok, 1, date(2025, 5, 2))])
    again = _run(QWEN, "m1", attempt=2)
    with pytest.raises(duckdb.ConstraintException):  # a key has one successful reading
        store.insert_reading(again, [_line(again, 1, date(2025, 5, 3))])
    assert store.attempts(QWEN) == {"m1": 1}  # the transaction rolled back
    with pytest.raises(ValueError, match="key differs"):
        store.insert_reading(_run(HAIKU, "m2"), [_line(_run(QWEN, "m2"), 1, date(2025, 5, 2))])
    with pytest.raises(ValueError, match="failed attempt"):
        store.insert_failure(_run(QWEN, "m3"))
    assert not store.has_import_batch("b1")
    store.insert_import_batch(
        {"batch_id": "b1", "source_file": "v3.duckdb", "sha256": "ab", "n_rows": 0}
    )
    # the batch is looked up by its id alone: the same file under another id is another batch
    assert store.has_import_batch("b1") and not store.has_import_batch("b2")
    with pytest.raises(duckdb.ConstraintException):
        store.insert_import_batch(
            {"batch_id": "b1", "source_file": "v3.duckdb", "sha256": "ab", "n_rows": 0}
        )
    store.close()


def test_stores_info_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "readings.duckdb"
    with ReadingsStore(path) as s:
        ok = _run(QWEN, "m1")
        s.insert_reading(ok, [_line(ok, 1, date(2025, 5, 2))])
    assert main(["stores", "info", "--store", "readings", str(path)]) == 0
    out = capsys.readouterr().out
    assert "readings: schema version 1" in out
    assert "reading_lines: 1" in out
    assert main(["stores", "info", "--store", "catalog", str(tmp_path / "none.duckdb")]) == 1
