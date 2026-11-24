"""Nightly step 2: LLM extraction of new emails (synthetic mbox, scripted provider, no LLM)."""

import json
import logging
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import duckdb
import httpx
import pytest
from pydantic import ValidationError

from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from innova_agent.llm.scripted import ScriptedExtractor
from steps.s01_email_in.mailbox import MailboxError, iter_messages, parse_message
from steps.s02_delay_event.extract import (
    ExtractError,
    _is_timeout_reason,
    build_extractor,
    reading_key,
    run_extract,
)
from steps.s02_delay_event.llm_v3 import ATTACHMENTS, SCHEMA, SYSTEM
from steps.s02_delay_event.readings_store import ReadingKey, ReadingsStore
from steps.s02_delay_event.store import DDL, RUN_COLUMNS, ExtractionStore
from steps.shared.llm.provider import (
    FAKE_READING,
    FakeProvider,
    OllamaProvider,
    ProviderStatus,
)
from steps.shared.nightly.config import ExtractConfig, MailboxConfig
from tests.nightly_helpers import (
    OWN_DOMAIN,
    FakeMail,
    OpenLine,
    at,
    by_subject,
    line,
    mail_bytes,
    open_po_line,
    reading,
    write_mbox,
)

SENT = date(2025, 6, 10)
AS_OF = date(2025, 6, 12)
SECRET_BODY = "Gentili, la merce slitta: nuova data 30/06/2025."


@pytest.fixture(scope="module")
def package(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("synthetic")
    write_contract(ChainConfig(), out)
    return out


@pytest.fixture(scope="module")
def po(package: Path) -> OpenLine:
    return open_po_line(package, SENT)


def _mails(po: OpenLine) -> list[FakeMail]:
    order = f"{po.a[2:]}/{po.n}"
    return [
        FakeMail(
            "<m1@supplier-a.example.test>",
            "Ufficio <sales@supplier-a.example.test>",
            "Ritardo ordine",
            f"{SECRET_BODY} Ordine {order}, {po.item}, {po.qty:.0f} pz.",
            at(SENT),
        ),
        FakeMail(
            "<m2@supplier-b.example.test>",
            "sales@supplier-b.example.test",
            "Solo articolo",
            f"Articolo {po.item} pronto domani.",
            at(SENT, 10),
        ),
        FakeMail(
            "<m3@supplier-c.example.test>",
            "sales@supplier-c.example.test",
            "Grazie",
            "Ricevuto, grazie.",
            at(SENT, 11),
        ),
        FakeMail(
            "<m4@innova.example>",
            f"buyer@{OWN_DOMAIN}",
            "Sollecito",
            "Quando arriva?",
            at(SENT - timedelta(days=1)),
        ),
        FakeMail(
            "<m5@supplier-a.example.test>",
            "sales@supplier-a.example.test",
            "Re: Sollecito",
            "Arriva venerdì.",
            at(SENT, 12),
            in_reply_to="<m4@innova.example>",
        ),
        FakeMail(
            "<m6@supplier-a.example.test>",
            "sales@supplier-a.example.test",
            "Futuro",
            "Dopo la data di oggi.",
            at(AS_OF + timedelta(days=3)),
        ),
    ]


def _readings(po: OpenLine) -> dict[str, dict[str, Any]]:
    order = f"{po.a[2:]}/{po.n}"
    return {
        "Ritardo ordine": reading(
            lines=[
                line(order_number=order, item_code=po.item, quantity=po.qty, new_date="2025-06-30")
            ]
        ),
        "Solo articolo": reading(
            "shipping_notice", [line(item_code=po.item.lower(), new_date="2025-06-11")]
        ),
        "Grazie": reading("acknowledgement"),
        "Re: Sollecito": reading(
            "new_delivery_date", [line(item_code="ZZ999", new_date="2025-06-13")]
        ),
    }


def _cfg(mbox: Path, **extra: Any) -> ExtractConfig:
    return ExtractConfig.model_validate(
        {"mailbox": {"kind": "mbox", "path": str(mbox)}, "own_domains": [OWN_DOMAIN], **extra}
    )


def _run(cfg: ExtractConfig, store: Path, package: Path | None, provider: Any) -> dict[str, int]:
    return run_extract(
        cfg, store_path=store, package_dir=package, as_of=AS_OF, provider=provider
    ).counts


def _rows(store: Path, sql: str) -> list[tuple[Any, ...]]:
    with duckdb.connect(str(store), read_only=True) as con:
        return con.execute(sql).fetchall()


def test_reads_new_emails_and_links_them(
    package: Path, po: OpenLine, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    mbox = write_mbox(tmp_path / "in.mbox", _mails(po))
    provider = ScriptedExtractor([by_subject(_readings(po))] * 10)
    store = tmp_path / "store.duckdb"
    caplog.set_level(logging.INFO)

    counts = _run(_cfg(mbox), store, package, provider)

    assert counts["messages"] == 6 and counts["read_ok"] == 4
    assert counts["own_domain"] == 1 and counts["after_as_of"] == 1
    assert counts["lines"] == 3 and counts["usable_events"] == 1 and counts["package_linked"] == 1
    event = _rows(
        store,
        "SELECT message_id, a, s, n, r, match_level, match_confidence, new_date, "
        "date_status, qty_scope, usable FROM delay_events_v",
    )
    assert event == [
        (
            "<m1@supplier-a.example.test>",
            po.a,
            po.s,
            po.n,
            po.r,
            "llm_order",
            "high",
            date(2025, 6, 30),
            "explicit",
            "line",
            True,
        ),
    ]
    item_only = _rows(
        store,
        "SELECT item, match_level, date_status, usable FROM extract_lines "
        "WHERE message_id = '<m2@supplier-b.example.test>'",
    )
    assert item_only[0][0] == po.item and item_only[0][1].startswith("item_")
    assert item_only[0][2] == "relative_ok"
    unknown = _rows(store, "SELECT match_level FROM extract_lines WHERE message_id LIKE '<m5%'")
    assert unknown == [("none:item_not_in_catalogue",)]
    picked = _rows(store, "SELECT count(*) FILTER (WHERE picked), count(*) FROM link_candidates")
    assert picked[0][0] == 2 and picked[0][1] >= 2
    # the reply carries its thread (the Innova mail) as context, labelled, most recent first
    reply = next(p for p in provider.seen if "Subject: Re: Sollecito" in p)
    assert "--- Earlier messages in the thread" in reply and "from Innova] Quando arriva?" in reply
    assert all("Subject: Sollecito" not in p for p in provider.seen)  # own mail never read
    # logs carry counts only: no body, subject or sender
    assert SECRET_BODY not in caplog.text and "Ritardo" not in caplog.text
    assert "supplier-a" not in caplog.text


def test_resume_after_an_injected_failure(package: Path, po: OpenLine, tmp_path: Path) -> None:
    mbox = write_mbox(tmp_path / "in.mbox", _mails(po))
    store = tmp_path / "store.duckdb"
    answer = by_subject(_readings(po))
    failing = ScriptedExtractor([answer, RuntimeError("model down"), answer, answer])

    first = _run(_cfg(mbox), store, package, failing)

    assert first["read_ok"] == 3 and first["failed"] == 1 and first["failed_provider_error"] == 1
    failed = _rows(
        store, "SELECT message_id, attempt, error FROM extract_runs WHERE status = 'failed'"
    )
    assert failed == [("<m2@supplier-b.example.test>", 1, "provider_error:RuntimeError")]

    retry = ScriptedExtractor([answer] * 5)
    second = _run(_cfg(mbox), store, package, retry)

    assert second["read_ok"] == 1 and second["already_done"] == 3
    assert len(retry.seen) == 1 and "Subject: Solo articolo" in retry.seen[0]
    attempts = _rows(
        store,
        "SELECT attempt, status FROM extract_runs "
        "WHERE message_id = '<m2@supplier-b.example.test>' ORDER BY attempt",
    )
    assert attempts == [(1, "failed"), (2, "ok")]


def test_resume_after_a_crash_mid_run(package: Path, po: OpenLine, tmp_path: Path) -> None:
    mbox = write_mbox(tmp_path / "in.mbox", _mails(po))
    store = tmp_path / "store.duckdb"
    answer = by_subject(_readings(po))
    crashing = ScriptedExtractor([answer, answer, KeyboardInterrupt()])

    with pytest.raises(KeyboardInterrupt):
        _run(_cfg(mbox), store, package, crashing)

    assert _rows(store, "SELECT count(*) FROM extract_runs") == [(2,)]
    resumed = ScriptedExtractor([answer] * 5)
    counts = _run(_cfg(mbox), store, package, resumed)
    assert counts["already_done"] == 2 and counts["read_ok"] == 2 and len(resumed.seen) == 2
    assert _rows(store, "SELECT count(DISTINCT message_id), count(*) FROM extract_runs") == [(4, 4)]


def _snapshot(store: Path) -> dict[str, list[tuple[Any, ...]]]:
    return {
        t: _rows(store, f"SELECT * EXCLUDE (seconds) FROM {t} ORDER BY ALL")
        if t == "extract_runs"
        else _rows(store, f"SELECT * FROM {t} ORDER BY ALL")
        for t in ("extract_runs", "extract_lines", "link_candidates")
    }


def test_the_store_is_insert_only(package: Path, po: OpenLine, tmp_path: Path) -> None:
    mails = _mails(po)
    store = tmp_path / "store.duckdb"
    answer = by_subject(_readings(po))
    _run(
        _cfg(write_mbox(tmp_path / "in.mbox", mails[:3])),
        store,
        package,
        ScriptedExtractor([answer] * 5),
    )
    before = _snapshot(store)

    _run(
        _cfg(write_mbox(tmp_path / "in.mbox", mails)),
        store,
        package,
        ScriptedExtractor([answer] * 5),
    )

    after = _snapshot(store)
    for table, rows in before.items():
        assert set(rows) <= set(after[table]), table  # every earlier row is still there, unchanged
        assert len(after[table]) >= len(rows)
    with ExtractionStore(store) as s:
        run = {
            "run_id": "x",
            "message_id": "<m1@supplier-a.example.test>",
            "attempt": 1,
            "status": "ok",
        }
        with pytest.raises(duckdb.ConstraintException):
            s.insert_reading(run, [], [])
        assert not hasattr(s, "update") and not hasattr(s, "delete")


def test_a_failed_insert_rolls_back_the_whole_email(tmp_path: Path) -> None:
    with ExtractionStore(tmp_path / "s.duckdb") as s:
        run = {"run_id": "x", "message_id": "<a>", "attempt": 1, "status": "ok"}
        bad_line = {"run_id": "x", "message_id": "<a>", "line_no": None, "usable": False}
        with pytest.raises(duckdb.ConstraintException):
            s.insert_reading(run, [bad_line], [])
        assert s.counts()["extract_runs"] == 0


def _stored(store: Path) -> list[tuple[Any, ...]]:
    return _rows(store, "SELECT message_id, status FROM extract_runs ORDER BY message_id")


DOWN = ConnectionError("connection refused")


@pytest.mark.parametrize(
    ("script", "stored", "read_ok"),
    [
        # three provider errors in a row: the provider is down; nothing stored for them
        ([DOWN, DOWN, DOWN], [], 0),
        # one read, then three in a row: the reading stays, the three are not stored
        (["ok", DOWN, DOWN, DOWN], [("<m1@supplier-a.example.test>", "ok")], 1),
    ],
)
def test_a_provider_down_fails_the_step_and_stores_nothing_for_it(
    package: Path,
    po: OpenLine,
    tmp_path: Path,
    script: list[Any],
    stored: list[tuple[str, str]],
    read_ok: int,
) -> None:
    mbox = write_mbox(tmp_path / "in.mbox", _mails(po))
    store = tmp_path / "store.duckdb"
    answer = by_subject(_readings(po))
    steps = [answer if s == "ok" else s for s in script]

    with pytest.raises(ExtractError, match="in a row") as caught:
        _run(_cfg(mbox), store, package, ScriptedExtractor(steps))

    assert f"({read_ok} read before)" in str(caught.value)
    assert _stored(store) == stored
    # the next night reads the same emails again, on their first attempt
    retry = ScriptedExtractor([answer] * 5)
    second = _run(_cfg(mbox), store, package, retry)
    assert second["read_ok"] == 4 - read_ok and second.get("failed", 0) == 0
    assert _rows(store, "SELECT max(attempt) FROM extract_runs") == [(1,)]


def test_every_email_of_the_run_failing_at_the_provider_fails_the_step(
    po: OpenLine, tmp_path: Path
) -> None:
    mbox = write_mbox(tmp_path / "in.mbox", _mails(po)[:2])
    store = tmp_path / "store.duckdb"
    with pytest.raises(ExtractError, match="every email"):
        _run(_cfg(mbox), store, None, ScriptedExtractor([DOWN, DOWN]))
    assert _stored(store) == []


@pytest.mark.parametrize(
    ("script", "failed"),
    [
        # one error, then a success: today's behaviour (stored as failed, retried next run)
        (["err", "ok", "ok", "ok"], 1),
        # two in a row at the end, with the threshold at 3: stored as failed
        (["ok", "ok", "err", "err"], 2),
    ],
)
def test_isolated_provider_errors_are_stored_as_before(
    package: Path, po: OpenLine, tmp_path: Path, script: list[str], failed: int
) -> None:
    mbox = write_mbox(tmp_path / "in.mbox", _mails(po))
    store = tmp_path / "store.duckdb"
    answer = by_subject(_readings(po))
    steps = [answer if s == "ok" else RuntimeError("blip") for s in script]

    counts = _run(_cfg(mbox), store, package, ScriptedExtractor(steps))

    assert counts["failed_provider_error"] == failed and counts["read_ok"] == 4 - failed
    errors = _rows(store, "SELECT error FROM extract_runs WHERE status = 'failed'")
    assert errors == [("provider_error:RuntimeError",)] * failed


def test_the_threshold_is_configurable(package: Path, po: OpenLine, tmp_path: Path) -> None:
    mbox = write_mbox(tmp_path / "in.mbox", _mails(po))
    store = tmp_path / "store.duckdb"
    answer = by_subject(_readings(po))
    with pytest.raises(ExtractError):
        _run(_cfg(mbox, provider_down_after=1), store, package, ScriptedExtractor([answer, DOWN]))
    assert _stored(store) == [("<m1@supplier-a.example.test>", "ok")]


class _Down(ScriptedExtractor):
    def __init__(self, state: ProviderStatus) -> None:
        super().__init__([])
        self.state = state

    def status(self) -> ProviderStatus:
        return self.state


@pytest.mark.parametrize(
    "state",
    [
        ProviderStatus(False, "m:1", False, "ConnectError"),
        ProviderStatus(True, "m:1", False, "run `ollama pull m:1`"),
    ],
)
def test_the_provider_status_is_asked_first(
    po: OpenLine, tmp_path: Path, state: ProviderStatus
) -> None:
    mbox = write_mbox(tmp_path / "in.mbox", _mails(po))
    store = tmp_path / "store.duckdb"
    provider = _Down(state)
    with pytest.raises(ExtractError, match="not available"):
        _run(_cfg(mbox), store, None, provider)
    assert provider.seen == [] and _stored(store) == []


class _Status(ScriptedExtractor):
    """A scripted extractor with a `status()`: the first state answers the pre-flight, the last
    one every later question."""

    def __init__(self, steps: list[Any], *states: ProviderStatus) -> None:
        super().__init__(steps)
        self._states = list(states)

    def status(self) -> ProviderStatus:
        return self._states.pop(0) if len(self._states) > 1 else self._states[0]


class ReadTimeout(Exception):
    """Named as httpx's: the server took the connection and did not answer in time."""


class ConnectTimeout(Exception):
    """Named as httpx's: the server could not be reached."""


T = ReadTimeout("slow")
CT = ConnectTimeout("no route")
UP = ProviderStatus(True, "m:1", True)
UNPROBED = ProviderStatus(True, "m:1", True, probed=False)
GONE = ProviderStatus(False, "m:1", False, "ConnectError")


def _supplier_mails(n: int) -> list[FakeMail]:
    return [
        FakeMail(
            f"<t{i}@supplier-a.example.test>",
            "sales@supplier-a.example.test",
            "Grazie",
            "Ricevuto, grazie.",
            at(SENT - timedelta(days=1), i),
        )
        for i in range(n)
    ]


@pytest.mark.parametrize(
    ("script", "states", "raises", "failed", "read_ok"),
    [
        # the "every email of the run" site: stored when the provider is proven alive
        ([T], (UP,), None, 1, 0),
        ([TimeoutError()], (UP,), None, 1, 0),
        ([T, T], (UP,), None, 2, 0),
        ([T, T, T, "ok"], (UP,), None, 3, 1),
        # no status, but a reading in this run proves the provider is alive
        (["ok", T, T, T], (), None, 3, 1),
        # no proof of life: as before, nothing stored
        ([T], (), "every email", 0, 0),
        ([T, T, T], (), "in a row", 0, 0),
        ([T, T, T], (UNPROBED,), "in a row", 0, 0),
        # up at the pre-flight, down when asked after the failures
        ([T, T, T], (UP, GONE), "in a row", 0, 0),
        # the allowance is one group: the second group in a row fails the step, not stored
        ([T] * 6, (UP,), "in a row", 3, 0),
        # ... and it comes back after an answer
        ([T, T, T, "ok", T, T, T, "ok"], (UP,), None, 6, 2),
        # not all timeouts, or the server cannot be reached: the provider is down
        ([T, DOWN, T], (UP,), "in a row", 0, 0),
        ([CT, CT, CT], (UP,), "in a row", 0, 0),
    ],
)
def test_timeouts_with_a_live_provider_are_the_emails(
    tmp_path: Path,
    script: list[Any],
    states: tuple[ProviderStatus, ...],
    raises: str | None,
    failed: int,
    read_ok: int,
) -> None:
    mbox = write_mbox(tmp_path / "in.mbox", _supplier_mails(len(script)))
    store = tmp_path / "store.duckdb"
    steps = [reading("acknowledgement") if s == "ok" else s for s in script]
    provider = _Status(steps, *states) if states else ScriptedExtractor(steps)

    if raises is None:
        counts = _run(_cfg(mbox), store, None, provider)
        assert counts.get("failed", 0) == failed and counts.get("read_ok", 0) == read_ok
    else:
        with pytest.raises(ExtractError, match=raises):
            _run(_cfg(mbox), store, None, provider)

    rows = _rows(
        store, "SELECT status, error, attempt FROM extract_runs ORDER BY status, error, attempt"
    )
    errors = [s for s in script if s != "ok"][:failed]
    names = sorted(type(s).__name__ for s in errors)
    assert rows == [("failed", f"provider_error:{name}", 1) for name in names] + [
        ("ok", None, 1)
    ] * (read_ok if raises is None else 0)


def test_a_poison_email_stops_after_max_attempts(tmp_path: Path) -> None:
    mbox = write_mbox(tmp_path / "in.mbox", _supplier_mails(1))
    store = tmp_path / "store.duckdb"
    for night in (1, 2, 3):
        assert _run(_cfg(mbox), store, None, _Status([T], UP))["failed_provider_error"] == 1
        assert _rows(store, "SELECT max(attempt), count(*) FROM extract_runs") == [(night, night)]

    provider = _Status([T], UP)
    fourth = _run(_cfg(mbox), store, None, provider)

    assert fourth["max_attempts"] == 1 and fourth.get("failed", 0) == 0
    assert provider.seen == []


@pytest.mark.parametrize(
    ("reason", "expected"),
    [
        ("provider_error:ReadTimeout", True),
        ("provider_error:TimeoutError", True),
        ("provider_error:HaikuTimeout", True),
        ("provider_error:APITimeoutError", True),
        ("provider_error:ConnectTimeout", False),
        ("provider_error:PoolTimeout", False),
        ("provider_error:ConnectionError", False),
        ("provider_error", False),
        ("invalid_json", False),
        ("error:TimeoutError", False),
    ],
)
def test_is_timeout_reason_is_an_exact_set(reason: str, expected: bool) -> None:
    assert _is_timeout_reason(reason) is expected


def test_provider_status_is_probed_by_default() -> None:
    assert ProviderStatus(True, "m:1", True).probed is True
    assert FakeProvider().status().probed is True


def test_no_status_check_without_new_email(po: OpenLine, tmp_path: Path) -> None:
    mbox = write_mbox(tmp_path / "in.mbox", _mails(po)[3:4])  # Innova's own mail only
    provider = _Down(ProviderStatus(False, "m:1", False, "ConnectError"))
    counts = _run(_cfg(mbox), tmp_path / "store.duckdb", None, provider)
    assert counts["own_domain"] == 1 and counts.get("read_ok", 0) == 0


def test_failures_stop_after_max_attempts(po: OpenLine, tmp_path: Path) -> None:
    mbox = write_mbox(tmp_path / "in.mbox", _mails(po)[:1])
    store = tmp_path / "store.duckdb"
    cfg = _cfg(mbox, max_attempts=2)
    for _ in range(2):
        assert _run(cfg, store, None, ScriptedExtractor(["not json"]))["failed_invalid_json"] == 1

    third = _run(cfg, store, None, ScriptedExtractor([]))

    assert third["max_attempts"] == 1 and third.get("read_ok", 0) == 0


def test_invalid_output_is_recorded_without_values(po: OpenLine, tmp_path: Path) -> None:
    mbox = write_mbox(tmp_path / "in.mbox", _mails(po)[:1])
    store = tmp_path / "store.duckdb"
    bad = {**reading(), "event_type": "secret-value", "confidence": "sure"}

    _run(_cfg(mbox), store, None, ScriptedExtractor([bad]))

    (error,) = _rows(store, "SELECT error FROM extract_runs")[0]
    assert error.startswith("invalid_output:") and "event_type/literal_error" in error
    assert "secret-value" not in error


def test_without_a_package_lines_are_kept_unlinked(po: OpenLine, tmp_path: Path) -> None:
    mbox = write_mbox(tmp_path / "in.mbox", _mails(po)[:1])
    store = tmp_path / "store.duckdb"

    counts = _run(
        _cfg(mbox), store, tmp_path / "missing", ScriptedExtractor([by_subject(_readings(po))])
    )

    assert counts["package_linked"] == 0 and counts["usable_events"] == 0
    assert _rows(store, "SELECT match_level, usable FROM extract_lines") == [
        ("none:item_never_on_a_po", False)
    ]


def test_since_limit_and_system_prompt_file(po: OpenLine, tmp_path: Path) -> None:
    mbox = write_mbox(tmp_path / "in.mbox", _mails(po))
    prompt_file = tmp_path / "system.txt"
    prompt_file.write_text("SYSTEM PROMPT FROM SILVER", encoding="utf-8")
    seen: list[str] = []

    class Spy(ScriptedExtractor):
        def extract_json(
            self, system: str, user: str, schema: dict[str, Any], timeout_s: float
        ) -> str:
            seen.append(system)
            return super().extract_json(system, user, schema, timeout_s)

    cfg = _cfg(mbox, since="2025-06-10", limit=2, system_prompt_file=str(prompt_file))
    counts = _run(cfg, tmp_path / "s.duckdb", None, Spy([]))

    # silver's exact text; the attachment rules are added only when PDFs are read
    assert counts["read_ok"] == 2 and seen == ["SYSTEM PROMPT FROM SILVER"] * 2
    seen.clear()
    with_pdfs = _cfg(mbox, since="2025-06-10", limit=1, system_prompt_file=str(prompt_file))
    _run(with_pdfs.model_copy(update={"read_pdfs": True}), tmp_path / "s3.duckdb", None, Spy([]))
    assert seen == ["SYSTEM PROMPT FROM SILVER" + ATTACHMENTS]
    early = _cfg(mbox, since="2025-06-11")
    assert _run(early, tmp_path / "s2.duckdb", None, Spy([]))["before_since"] == 4


def test_messages_without_id_or_date(tmp_path: Path) -> None:
    no_id = FakeMail(
        "", "a@supplier.example.test", "S", "<b>Data</b> 30/06/2025", at(SENT), html=True
    )
    raw = mail_bytes(no_id)
    parsed = parse_message(raw)
    assert (
        parsed.message_id.startswith("sha256:")
        and parsed.message_id == parse_message(raw).message_id
    )
    assert "Data" in parsed.body and "<b>" not in parsed.body and "x()" not in parsed.body
    assert parsed.sender_domain == "supplier.example.test" and parsed.thread_id == parsed.message_id
    undated = parse_message(b"Message-ID: <u@x>\nFrom: nobody\nSubject: s\n\nbody\n")
    assert undated.sent_at is None and undated.sender_domain == ""
    naive = parse_message(b"Message-ID: <n@x>\nDate: Tue, 10 Jun 2025 09:00:00 -0000\n\nbody\n")
    assert naive.sent_at is not None and naive.sent_at.tzinfo is not None
    bad_date = parse_message(b"Message-ID: <d@x>\nDate: not a date\n\nbody\n")
    assert bad_date.sent_at is None

    mbox = tmp_path / "in.mbox"
    mbox.write_bytes(b"From x\n" + b"Message-ID: <u@x>\nSubject: s\n\nbody\n")
    counts = _run(_cfg(mbox), tmp_path / "s.duckdb", None, ScriptedExtractor([]))
    assert counts["failed_missing_date"] == 1


def test_maildir_source(po: OpenLine, tmp_path: Path) -> None:
    root = tmp_path / "Maildir"
    for sub in ("cur", "new", "tmp"):
        (root / sub).mkdir(parents=True)
    for i, mail in enumerate(_mails(po)[:2]):
        (root / "new" / f"{i}.eml").write_bytes(mail_bytes(mail))

    messages = list(iter_messages(MailboxConfig(kind="maildir", path=root)))

    assert [m.subject for m in messages] == ["Ritardo ordine", "Solo articolo"]


@pytest.mark.parametrize(
    ("kind", "path", "message"),
    [
        ("mbox", "missing.mbox", "mbox file not found"),
        ("maildir", "missing", "maildir folder not found"),
        ("imap", None, "not implemented"),
        ("graph", None, "not implemented"),
    ],
)
def test_unavailable_mailboxes(kind: str, path: str | None, message: str, tmp_path: Path) -> None:
    cfg = MailboxConfig(kind=kind, path=tmp_path / path if path else None)  # type: ignore[arg-type]
    with pytest.raises(MailboxError, match=message):
        list(iter_messages(cfg))


def test_file_mailboxes_need_a_path() -> None:
    with pytest.raises(ValueError, match="needs a path"):
        MailboxConfig(kind="mbox")


def test_provider_choice() -> None:
    fake = build_extractor(_cfg(Path("x")))
    assert isinstance(fake, FakeProvider)
    assert json.loads(fake.extract_json(SYSTEM, "u", SCHEMA, 1)) == FAKE_READING
    ollama = build_extractor(_cfg(Path("x"), provider="ollama", model="m:1"))
    assert isinstance(ollama, OllamaProvider) and ollama.model == "m:1"


@pytest.mark.parametrize(
    ("extra", "window"),
    [
        ({}, 6144),  # body only (v3): silver's value, the prompt fits with ~2k left to answer
        ({"read_pdfs": True}, 16384),  # v3pdf: up to 24,000 chars of attachments on top
        ({"num_ctx": 8192}, 8192),  # an explicit value wins for both prompts
        ({"num_ctx": 8192, "read_pdfs": True}, 8192),
    ],
)
def test_the_context_window_follows_the_prompt(extra: dict[str, Any], window: int) -> None:
    cfg = _cfg(Path("x"), provider="ollama", **extra)
    assert cfg.context_window == window
    ollama = build_extractor(cfg)
    assert isinstance(ollama, OllamaProvider) and ollama.num_ctx == window


def test_the_context_window_has_a_floor() -> None:
    with pytest.raises(ValidationError):
        _cfg(Path("x"), num_ctx=1024)


def test_ollama_extract_json_posts_the_schema(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: dict[str, Any] = {}

    class Resp:
        def raise_for_status(self) -> None: ...

        def json(self) -> dict[str, Any]:
            return {"message": {"content": '{"ok": 1}'}, "prompt_eval_count": 900, "eval_count": 50}

    def post(url: str, json: dict[str, Any], timeout: float) -> Resp:
        sent.update(url=url, body=json, timeout=timeout)
        return Resp()

    monkeypatch.setattr(httpx, "post", post)
    ollama = OllamaProvider("http://x/", "m:1", 5, num_ctx=8192)
    out = ollama.extract_json("sys", "user", SCHEMA, 7)

    assert out == '{"ok": 1}' and sent["url"] == "http://x/api/chat" and sent["timeout"] == 7
    body = sent["body"]
    assert body["format"] == SCHEMA and body["options"] == {"temperature": 0, "num_ctx": 8192}
    assert ollama.last_tokens == (900, 50)  # Ollama's counts: the run row's prompt size
    assert [m["role"] for m in body["messages"]] == ["system", "user"] and body["stream"] is False


def test_the_prompt_size_is_recorded(po: OpenLine, tmp_path: Path) -> None:
    """Prompt chars always; Ollama's token counts when the provider reports them, and
    `ctx_full` when prompt + answer reached `num_ctx` (Ollama may have cut the prompt)."""
    mbox = write_mbox(tmp_path / "in.mbox", _mails(po)[:2])

    class Counting(ScriptedExtractor):
        def extract_json(
            self, system: str, user: str, schema: dict[str, Any], timeout_s: float
        ) -> str:
            self.last_tokens = (1000, 100) if not self.seen else (6000, 200)
            return super().extract_json(system, user, schema, timeout_s)

    store = tmp_path / "store.duckdb"
    _run(_cfg(mbox), store, None, Counting([]))  # body only: a 6,144-token window
    rows = _rows(
        store, "SELECT prompt_chars > 0, prompt_tokens, ctx_full FROM extract_runs ORDER BY 2"
    )
    assert rows == [(True, 1000, False), (True, 6000, True)]


def test_an_older_store_gets_the_new_columns(tmp_path: Path) -> None:
    store = tmp_path / "old.duckdb"
    with duckdb.connect(str(store)) as con:
        con.execute(
            "CREATE TABLE extract_runs (run_id TEXT, message_id TEXT, attempt INTEGER, "
            "status TEXT, truncated BOOLEAN, PRIMARY KEY (message_id, attempt))"
        )
    ExtractionStore(store).close()
    cols = {r[0] for r in _rows(store, "DESCRIBE extract_runs")}
    assert {"pdf_truncated", "prompt_chars", "prompt_tokens", "ctx_full"} <= cols


NEW_RUN_COLUMNS = ("pdf_truncated", "prompt_chars", "prompt_tokens", "ctx_full")


def test_a_store_written_before_the_pdf_columns_opens_and_keeps_its_rows(tmp_path: Path) -> None:
    """A store of the pre-PDF layout (every old `extract_runs` column, with a reading) opens,
    gains the four new columns as nulls, keeps its rows and done ids, and opens again unchanged."""
    store = tmp_path / "old.duckdb"
    old_ddl = DDL.split("ALTER TABLE")[0]  # the CREATE of the old layout, before the four ALTERs
    old_columns = [c for c in RUN_COLUMNS if c not in NEW_RUN_COLUMNS]
    with duckdb.connect(str(store)) as con:
        con.execute(old_ddl)
        values = {"run_id": "r1", "message_id": "m-1", "attempt": 1, "status": "ok"}
        values |= {"model": "fake", "prompt_version": "v3", "truncated": False}
        cols = ", ".join(values)
        con.execute(
            f"INSERT INTO extract_runs ({cols}) VALUES ({', '.join('?' * len(values))})",
            list(values.values()),
        )
        assert {r[0] for r in con.execute("DESCRIBE extract_runs").fetchall()} == {
            *old_columns,
            "processed_at",
        }
    for _ in range(2):  # the second open finds nothing to add
        with ExtractionStore(store) as opened:
            assert opened.done_ids() == {"m-1"}
        described = [r[0] for r in _rows(store, "DESCRIBE extract_runs")]
        assert set(described) == {*RUN_COLUMNS, "processed_at"}
        assert len(described) == len(set(described))
    rows = _rows(store, f"SELECT model, {', '.join(NEW_RUN_COLUMNS)} FROM extract_runs")
    assert rows == [("fake", None, None, None, None)]


def test_a_store_error_is_recorded_and_retried(
    po: OpenLine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mbox = write_mbox(tmp_path / "in.mbox", _mails(po)[:1])
    store = tmp_path / "store.duckdb"

    def broken(self: ExtractionStore, *_: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(ExtractionStore, "insert_reading", broken)
    counts = _run(_cfg(mbox), store, None, ScriptedExtractor([]))

    assert counts["failed_error"] == 1
    assert _rows(store, "SELECT status, error FROM extract_runs") == [("failed", "error:OSError")]


def test_bodies_without_text_parts_are_empty() -> None:
    attachment_only = (
        b"Message-ID: <att@x>\nMIME-Version: 1.0\nContent-Type: application/octet-stream\n\nAAAA\n"
    )
    assert parse_message(attachment_only).body == ""
    unknown_charset = (
        b"Message-ID: <cs@x>\nMIME-Version: 1.0\n"
        b"Content-Type: text/plain; charset=no-such-charset\n\nbody\n"
    )
    assert parse_message(unknown_charset).body.strip() in ("", "body")


# ---- extract.provider haiku: the step's side (the runner builds the provider) -----------------
CLOUD_MODEL = "claude-test-1"
HAIKU: dict[str, Any] = {"provider": "haiku", "model": CLOUD_MODEL, "readings": "v2", "limit": 50}
LOCAL: dict[str, Any] = {"provider": "ollama", "model": "m:1", "readings": "v2"}


def _run_v2(cfg: ExtractConfig, root: Path, provider: Any) -> dict[str, int]:
    return run_extract(
        cfg,
        store_path=root / "unused.duckdb",
        package_dir=None,
        as_of=AS_OF,
        provider=provider,
        stores_root=root,
        run_id="night",
    ).counts


def test_build_extractor_is_exhaustive() -> None:
    """`haiku` is built by the runner through the cloud guard: here it raises, never a fake."""
    with pytest.raises(ExtractError) as caught:
        build_extractor(_cfg(Path("x"), **HAIKU))
    assert str(caught.value) == (
        "extract.provider haiku is built by the nightly runner through the cloud guard"
    )


@pytest.mark.parametrize("settings", [LOCAL, HAIKU], ids=["ollama", "haiku"])
@pytest.mark.parametrize(("read_pdfs", "version"), [(False, "v3"), (True, "v3pdf")])
def test_reading_key_per_provider(settings: dict[str, Any], read_pdfs: bool, version: str) -> None:
    cfg = _cfg(Path("x"), **settings, read_pdfs=read_pdfs)
    assert reading_key(cfg) == ReadingKey(settings["provider"], settings["model"], version)


def test_two_keys_coexist(po: OpenLine, tmp_path: Path) -> None:
    """The same mailbox read under an Ollama key, then under a Haiku key: both readings are
    stored, "already read" is per key, and a second night re-reads nothing under its key."""
    mbox = write_mbox(tmp_path / "in.mbox", _mails(po))
    root = tmp_path / "stores"
    local, cloud = _cfg(mbox, **LOCAL), _cfg(mbox, **HAIKU)
    answer = by_subject(_readings(po))

    first = _run_v2(local, root, ScriptedExtractor([answer] * 4))
    second = _run_v2(cloud, root, ScriptedExtractor([answer] * 4))

    assert (first["read_ok"], second["read_ok"]) == (4, 4) and "already_done" not in second
    with ReadingsStore.read_only(root / "readings.duckdb") as readings:
        done = [readings.done_ids(reading_key(cfg)) for cfg in (local, cloud)]
        assert len(done[0]) == 4 and done[0] == done[1]
        assert readings.counts()["reading_runs"] == 8
    again = ScriptedExtractor([])
    third = _run_v2(cloud, root, again)
    assert third["already_done"] == 4 and again.seen == []


class _Stopped(RuntimeError):
    """A provider error with a `reason`, as the cloud provider's `HaikuError`."""

    def __init__(self, reason: str) -> None:
        super().__init__("no usable answer")
        self.reason = reason


@pytest.mark.parametrize(
    ("reason", "email_failure"),
    [
        ("refusal", True),
        ("max_tokens", True),
        ("stop:pause_turn", True),
        # a request the API rejects is rejected for every email: the provider's failure
        ("api:BadRequestError:400", False),
        ("api:APIStatusError:413", False),
        ("timeout", False),
        ("stop:Not A Code", False),
    ],
)
def test_model_stop_is_an_email_failure(tmp_path: Path, reason: str, email_failure: bool) -> None:
    """Three model stops in a row are three emails' failures: stored at once, the night goes
    on. Three API errors in a row fail the step and nothing is stored."""
    mbox = write_mbox(tmp_path / "in.mbox", _supplier_mails(4))
    store = tmp_path / "store.duckdb"
    provider = ScriptedExtractor([_Stopped(reason)] * 3 + [reading("acknowledgement")])

    if not email_failure:
        with pytest.raises(ExtractError, match="in a row"):
            _run(_cfg(mbox), store, None, provider)
        assert _stored(store) == []
        return
    counts = _run(_cfg(mbox), store, None, provider)

    assert (counts["failed_model_stop"], counts["read_ok"]) == (3, 1)
    assert "failed_provider_error" not in counts
    rows = _rows(store, "SELECT status, error, attempt FROM extract_runs ORDER BY status")
    assert rows == [("failed", f"model_stop:{reason}", 1)] * 3 + [("ok", None, 1)]


class _Counting(ScriptedExtractor):
    """Reports token counts, as the Ollama and cloud providers do."""

    def extract_json(self, system: str, user: str, schema: dict[str, Any], timeout_s: float) -> str:
        self.last_tokens = (6000, 200)
        return super().extract_json(system, user, schema, timeout_s)


@pytest.mark.parametrize(
    ("settings", "ctx_full"), [(LOCAL, True), (HAIKU, None)], ids=["ollama", "haiku"]
)
def test_ctx_full_is_null_off_ollama(
    tmp_path: Path, settings: dict[str, Any], ctx_full: bool | None
) -> None:
    """`ctx_full` compares with Ollama's window (6,144 here): it is not said of a cloud reading."""
    mbox = write_mbox(tmp_path / "in.mbox", _supplier_mails(1))
    root = tmp_path / "stores"
    _run_v2(_cfg(mbox, **settings), root, _Counting([reading("acknowledgement")]))
    rows = _rows(root / "readings.duckdb", "SELECT provider, ctx_full FROM reading_runs")
    assert rows == [(settings["provider"], ctx_full)]


@pytest.mark.parametrize(
    ("provider", "tokens"),
    [(_Counting, (6000, 200)), (ScriptedExtractor, (None, None))],
    ids=["reported", "not reported"],
)
def test_tokens_are_stored(
    tmp_path: Path, provider: type[ScriptedExtractor], tokens: tuple[int | None, int | None]
) -> None:
    mbox = write_mbox(tmp_path / "in.mbox", _supplier_mails(1))
    root = tmp_path / "stores"
    _run_v2(_cfg(mbox, **HAIKU), root, provider([reading("acknowledgement")]))
    rows = _rows(root / "readings.duckdb", "SELECT tokens_in, tokens_out FROM reading_runs")
    assert rows == [tokens]
