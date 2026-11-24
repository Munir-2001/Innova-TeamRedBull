"""The thread-context pass of step 2 (issue #57): the trigger, the prompt, the date safety rule
and the wiring in `run_extract` and the nightly runner. Synthetic mail, scripted providers only:
no LLM call, no cloud call."""

import logging
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from innova_agent.config import get_settings
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from innova_agent.llm.scripted import ScriptedExtractor
from innova_agent.nightly.runner import thread_context_provider
from steps.s02_delay_event import extract as extract_module
from steps.s02_delay_event.extract import context_key, reading_key, run_extract
from steps.s02_delay_event.llm_v3 import ATTACHMENTS, SYSTEM, V3Reading
from steps.s02_delay_event.readings_store import ReadingKey, ReadingsStore
from steps.s02_delay_event.thread_context import (
    FIRST_CHARS,
    PROMPT_VERSION_CTX,
    PROMPT_VERSION_PDF_CTX,
    THREAD_RULES,
    EarlierLine,
    EarlierReading,
    ctx_system_prompt,
    ctx_user_prompt,
    drop_unsupported_dates,
    second_pass_reason,
)
from steps.shared.nightly.config import ExtractConfig, NightlyConfig
from tests.nightly_helpers import (
    OWN_DOMAIN,
    FakeMail,
    OpenLine,
    at,
    by_subject,
    line,
    open_po_line,
    reading,
    write_mbox,
)

SENT = date(2025, 6, 10)
AS_OF = date(2025, 6, 12)
NEW = "2025-06-30"  # written in the email to read
OLD = "2025-06-20"  # written only in the thread (Innova's PO): context, never a new date
QUOTED_MARK = "QUOTED-COPY-MARK"
EARLIER_BODY_MARK = "EARLIER-BODY-MARK"


# ---- the trigger -------------------------------------------------------------------------------
def _ln(**fields: Any) -> dict[str, Any]:
    base = {"order_n": None, "item_raw": None, "new_date_model": None, "match_confidence": None}
    return {**base, **fields}


LINKED = {"order_n": 123, "item_raw": "N000001A", "match_confidence": "high"}


@pytest.mark.parametrize(
    ("affects", "lines", "linked", "reason"),
    [
        (False, [], True, None),  # an acknowledgement: never read again
        (True, [], True, "no_lines"),
        (True, [_ln()], True, "no_order_or_item"),
        (False, [_ln(new_date_model=date(2025, 6, 30))], True, "no_order_or_item"),
        (False, [_ln(order_n=5)], True, None),  # no delivery, no date: not worth a cloud call
        (True, [_ln(order_n=5, match_confidence="low")], True, "link_failed"),
        (True, [_ln(item_raw="N000001A", match_confidence=None)], True, "link_failed"),
        (True, [_ln(item_raw="N000001A", match_confidence=None)], False, None),  # no package
        (True, [LINKED, _ln()], True, "no_order_or_item"),
        (True, [LINKED, _ln(order_n=7, match_confidence="medium")], True, None),
        (None, [LINKED], True, None),
    ],
)
def test_second_pass_reason(
    affects: bool | None, lines: list[dict[str, Any]], linked: bool, reason: str | None
) -> None:
    assert second_pass_reason(affects, lines, linked) == reason


# ---- the safety rule: a new date must be written in this email or its own PDF --------------------
def _v3(lines: list[dict[str, Any]], proposed: str | None = None) -> V3Reading:
    return V3Reading.model_validate({**reading(lines=lines), "proposed_date": proposed})


@pytest.mark.parametrize(
    ("field", "value", "text", "pdf", "kept"),
    [
        ("new_date", NEW, "Spediamo il 30/06/2025.", "", True),
        ("new_date", NEW, "Spediamo come da conferma.", "Consegna 30/06/2025", True),
        ("new_date", OLD, "Spediamo il 30/06/2025.", "", False),  # only in the thread
        ("new_date", OLD, "Spediamo presto.", "", False),
        ("new_date", "2025-06-11", "Pronto domani.", "", True),  # relative date of the email
        ("new_date", "not a date", "Spediamo il 30/06/2025.", "", False),
        ("date_now", NEW, "50 pz il 30/06/2025, il resto dopo.", "", True),
        ("date_now", OLD, "50 pz subito, il resto dopo.", "", False),
        ("date_later", NEW, "Saldo il 30/06/2025.", "", True),
        ("date_later", OLD, "Saldo a fine mese.", "", False),
    ],
)
def test_a_new_date_needs_the_email_or_its_pdf(
    field: str, value: str, text: str, pdf: str, kept: bool
) -> None:
    out, dropped = drop_unsupported_dates(_v3([line(**{field: value})]), SENT, text, pdf)
    assert (getattr(out.lines[0], field) == value) is kept
    assert dropped == (0 if kept else 1)


def test_old_date_may_come_from_the_context() -> None:
    """Context finds the order and what was agreed before: `old_date` is not a new date."""
    out, dropped = drop_unsupported_dates(
        _v3([line(old_date=OLD, new_date=NEW)]), SENT, "Nuova data 30/06/2025.", ""
    )
    assert (out.lines[0].old_date, out.lines[0].new_date, dropped) == (OLD, NEW, 0)


@pytest.mark.parametrize(("proposed", "kept"), [(NEW, True), (OLD, False)])
def test_a_proposed_date_follows_the_same_rule(proposed: str, kept: bool) -> None:
    out, dropped = drop_unsupported_dates(
        _v3([], proposed), SENT, "Possiamo spedire il 30/06/2025?", ""
    )
    assert (out.proposed_date == proposed) is kept and dropped == int(not kept)


def test_nothing_else_of_the_reading_changes() -> None:
    first = _v3([line(order_number="25/7", item_code="N000001A", quantity=5, new_date=OLD)])
    out, _ = drop_unsupported_dates(first, SENT, "Nessuna data.", "")
    assert out.lines[0].model_dump() == {**first.lines[0].model_dump(), "new_date": None}
    assert out.model_dump(exclude={"lines"}) == first.model_dump(exclude={"lines"})


# ---- the prompt --------------------------------------------------------------------------------
def test_the_existing_prompts_are_untouched_and_the_version_is_new() -> None:
    assert ctx_system_prompt(SYSTEM) == SYSTEM + THREAD_RULES
    assert ctx_system_prompt(SYSTEM + ATTACHMENTS).startswith(SYSTEM + ATTACHMENTS)
    assert {PROMPT_VERSION_CTX, PROMPT_VERSION_PDF_CTX}.isdisjoint({"v3", "v3pdf"})


def test_the_context_prompt_layout() -> None:
    first_body = f"Ordine 25/7, consegna 20/06/2025.\n-----Original Message-----\n{QUOTED_MARK}"
    earlier = [
        EarlierReading(
            date(2025, 6, 8),
            ("25/7",),
            (EarlierLine("25/7", "N000001A", date(2025, 6, 20), None),),
        )
    ]
    prompt, body_cut, pdf_cut = ctx_user_prompt(
        SENT,
        "Re: Ordine",
        f"Spediamo il 30/06/2025.\n> {QUOTED_MARK}",
        (date(2025, 6, 5), True, first_body),
        earlier,
        [("conferma.pdf", 1, "Consegna 30/06/2025")],
    )
    first_at = prompt.index("--- First message of the thread, context only ---")
    facts_at = prompt.index("--- Facts read earlier from this thread")
    email_at = prompt.index("--- Email to read ---")
    pdf_at = prompt.index("--- Attachment 1: conferma.pdf, 1 pages ---")
    assert first_at < facts_at < email_at < pdf_at
    assert "[2025-06-05, from Innova] Ordine 25/7, consegna 20/06/2025." in prompt
    assert "order 25/7, item N000001A, old_date 2025-06-20, new_date -" in prompt
    assert QUOTED_MARK not in prompt  # quoted copies stripped, in the first message and the email
    assert (body_cut, pdf_cut) == (False, False)


def test_the_first_message_is_cut_and_both_parts_are_optional() -> None:
    prompt, _, _ = ctx_user_prompt(SENT, "s", "b", (SENT, False, "x" * (FIRST_CHARS + 50)), [])
    assert "x" * FIRST_CHARS in prompt and "x" * (FIRST_CHARS + 1) not in prompt
    assert "from other party" in prompt and "Facts read earlier" not in prompt
    bare, _, _ = ctx_user_prompt(SENT, "s", "b", None, [])
    assert "First message" not in bare and "--- Email to read ---\nb" in bare


# ---- run_extract -------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def package(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("synthetic")
    write_contract(ChainConfig(), out)
    return out


@pytest.fixture(scope="module")
def po(package: Path) -> OpenLine:
    return open_po_line(package, SENT)


def _order(po: OpenLine) -> str:
    return f"{po.a[2:]}/{po.n}"


def _thread(po: OpenLine) -> list[FakeMail]:
    """Innova's PO, a supplier confirmation naming the order, then a reply giving only a date
    (the order is in its quoted copy only)."""
    po_mail = "<t1@innova.example>"
    return [
        FakeMail(
            po_mail,
            f"buyer@{OWN_DOMAIN}",
            "Ordine",
            f"Ordine {_order(po)}, articolo {po.item}, consegna 20/06/2025.",
            at(SENT - timedelta(days=5)),
        ),
        FakeMail(
            "<t2@supplier-a.example.test>",
            "sales@supplier-a.example.test",
            "Re: Ordine conferma",
            f"Confermiamo ordine {_order(po)}, articolo {po.item}. {EARLIER_BODY_MARK}",
            at(SENT - timedelta(days=2)),
            in_reply_to=po_mail,
        ),
        FakeMail(
            "<t3@supplier-a.example.test>",
            "sales@supplier-a.example.test",
            "Re: Ordine data",
            "Gentili, la merce partirà il 30/06/2025.\n"
            f"-----Original Message-----\nOrdine {_order(po)} {QUOTED_MARK}",
            at(SENT),
            in_reply_to=po_mail,
        ),
    ]


def _first_pass(po: OpenLine) -> ScriptedExtractor:
    readings = {
        "Re: Ordine conferma": reading(
            "order_confirmation",
            [line(order_number=_order(po), item_code=po.item, old_date=OLD)],
        ),
        "Re: Ordine data": reading("delay_notice", [line(new_date=NEW)]),
    }
    return ScriptedExtractor([by_subject(readings)] * 10, model="first")


def _second(po: OpenLine, new_date: str) -> dict[str, Any]:
    return reading(
        "delay_notice",
        [line(order_number=_order(po), item_code=po.item, quantity=po.qty, new_date=new_date)],
    )


ON: dict[str, Any] = {"readings": "v2", "limit": 50, "thread_context": {"enabled": True}}


def _cfg(mbox: Path, **extra: Any) -> ExtractConfig:
    return ExtractConfig.model_validate(
        {"mailbox": {"kind": "mbox", "path": str(mbox)}, "own_domains": [OWN_DOMAIN], **extra}
    )


def _run(
    cfg: ExtractConfig, root: Path, package: Path | None, first: Any, **ctx: Any
) -> dict[str, int]:
    return run_extract(
        cfg,
        store_path=root / "unused.duckdb",
        package_dir=package,
        as_of=AS_OF,
        provider=first,
        stores_root=root,
        run_id="night",
        **ctx,
    ).counts


def _ctx_lines(root: Path, cfg: ExtractConfig, model: str) -> list[dict[str, Any]]:
    key = ReadingKey("fake", model, PROMPT_VERSION_CTX)
    with ReadingsStore.read_only(root / "readings.duckdb") as store:
        return [ln for run in store.latest(key) for ln in store.lines(key, run["message_id"])]


def test_the_second_pass_links_an_email_with_the_thread(
    package: Path,
    po: OpenLine,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mbox = write_mbox(tmp_path / "in.mbox", _thread(po))
    cfg, root = _cfg(mbox, **ON), tmp_path / "stores"
    second = ScriptedExtractor([_second(po, NEW)], model="ctx")
    # an earlier test's logging config may disable or detach the step's logger: watch it directly
    step_log = logging.getLogger("steps.s02_delay_event.extract")
    monkeypatch.setattr(step_log, "disabled", False)
    step_log.addHandler(caplog.handler)
    caplog.set_level(logging.INFO, logger=step_log.name)

    counts = _run(cfg, root, package, _first_pass(po), context_provider=second)

    assert counts["read_ok"] == 2 and counts["ctx_needed"] == 1
    assert counts["ctx_needed_no_order_or_item"] == 1 and counts["ctx_read_ok"] == 1
    assert counts["ctx_newly_linked"] == 1 and counts["ctx_dates_dropped"] == 0
    (prompt,) = second.seen
    assert "[2025-06-05, from Innova] Ordine" in prompt  # the thread's first message
    assert f"order {_order(po)}, item {po.item}, old_date {OLD}" in prompt  # stored facts
    assert EARLIER_BODY_MARK not in prompt and QUOTED_MARK not in prompt
    assert second.seen_system == [ctx_system_prompt(SYSTEM)]
    (ctx_line,) = _ctx_lines(root, cfg, "ctx")
    assert ctx_line["order_n"] is not None and ctx_line["item"] == po.item
    assert ctx_line["new_date"] == date(2025, 6, 30) and ctx_line["date_status"] == "explicit"
    # the first reading stays as it was, under its own key
    with ReadingsStore.read_only(root / "readings.duckdb") as store:
        first_rows = store.latest(reading_key(cfg))
        assert len(first_rows) == 2
        assert store.key_counts()[context_key(cfg, second)] == 1
    # the minimum-data rule: sizes and a hash in the log, never text or codes
    assert "partirà" not in caplog.text and po.item not in caplog.text
    assert any(getattr(r, "prompt_sha256", None) for r in caplog.records)
    step_log.removeHandler(caplog.handler)


def test_a_date_only_in_the_context_is_dropped(package: Path, po: OpenLine, tmp_path: Path) -> None:
    mbox = write_mbox(tmp_path / "in.mbox", _thread(po))
    cfg, root = _cfg(mbox, **ON), tmp_path / "stores"
    second = ScriptedExtractor([_second(po, OLD)], model="ctx")

    counts = _run(cfg, root, package, _first_pass(po), context_provider=second)

    assert counts["ctx_dates_dropped"] == 1 and "ctx_newly_linked" not in counts
    (ctx_line,) = _ctx_lines(root, cfg, "ctx")
    assert ctx_line["new_date"] is None and ctx_line["new_date_model"] is None
    assert ctx_line["date_status"] == "none" and ctx_line["order_n"] is not None


def test_off_by_default(package: Path, po: OpenLine, tmp_path: Path) -> None:
    assert ExtractConfig.model_validate({"mailbox": {"kind": "mbox", "path": "x"}}).thread_context
    mbox = write_mbox(tmp_path / "in.mbox", _thread(po))
    second = ScriptedExtractor([], model="ctx")
    cfg = _cfg(mbox, readings="v2")
    assert not cfg.thread_context.enabled

    counts = _run(cfg, tmp_path / "stores", package, _first_pass(po), context_provider=second)

    assert second.seen == [] and not any(k.startswith("ctx_") for k in counts)


def test_a_refused_guard_skips_the_pass_and_says_why(
    package: Path, po: OpenLine, tmp_path: Path
) -> None:
    mbox = write_mbox(tmp_path / "in.mbox", _thread(po))
    counts = _run(
        _cfg(mbox, **ON), tmp_path / "stores", package, _first_pass(po), context_refused="guard"
    )
    assert counts["read_ok"] == 2 and counts["ctx_refused_guard"] == 1
    assert counts["ctx_needed"] == 1 and counts["ctx_skipped_refused"] == 1


def test_second_pass_failures_never_touch_the_first_reading(
    package: Path, po: OpenLine, tmp_path: Path
) -> None:
    mails = _thread(po)
    extra = [
        FakeMail(
            f"<t{k}@supplier-a.example.test>",
            "sales@supplier-a.example.test",
            "Re: Ordine data",
            "Spediamo il 30/06/2025.",
            at(SENT, 10 + k),
            in_reply_to=mails[0].message_id,
        )
        for k in range(4, 8)
    ]
    mbox = write_mbox(tmp_path / "in.mbox", [*mails, *extra])
    cfg, root = _cfg(mbox, **ON, provider_down_after=2), tmp_path / "stores"
    second = ScriptedExtractor([RuntimeError("down")] * 10, model="ctx")

    counts = _run(cfg, root, package, _first_pass(po), context_provider=second)

    assert counts["read_ok"] == 6 and counts["ctx_needed"] == 5
    assert counts["ctx_failed_provider_error"] == 2 and counts["ctx_stopped_provider_down"] == 1
    assert counts["ctx_skipped_provider_down"] == 3 and len(second.seen) == 2
    with ReadingsStore.read_only(root / "readings.duckdb") as store:
        assert len(store.latest(reading_key(cfg))) == 6
        assert store.attempts(context_key(cfg, second)) and not store.done_ids(
            context_key(cfg, second)
        )


def test_invalid_second_answers_are_stored_as_failures(
    package: Path, po: OpenLine, tmp_path: Path
) -> None:
    mbox = write_mbox(tmp_path / "in.mbox", _thread(po))
    second = ScriptedExtractor(["not json"], model="ctx")
    counts = _run(
        _cfg(mbox, **ON), tmp_path / "stores", package, _first_pass(po), context_provider=second
    )
    assert counts["ctx_failed_invalid_json"] == 1 and counts["read_ok"] == 2


def test_an_error_around_the_second_pass_keeps_the_first_reading(
    package: Path, po: OpenLine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: Any) -> None:
        raise OSError("store")

    monkeypatch.setattr(extract_module._ReadingsSink, "earlier", broken)
    mbox = write_mbox(tmp_path / "in.mbox", _thread(po))
    cfg, root = _cfg(mbox, **ON), tmp_path / "stores"
    second = ScriptedExtractor([], model="ctx")

    counts = _run(cfg, root, package, _first_pass(po), context_provider=second)

    assert counts["read_ok"] == 2 and counts["ctx_failed_error"] == 1 and "failed" not in counts
    with ReadingsStore.read_only(root / "readings.duckdb") as store:
        assert len(store.done_ids(reading_key(cfg))) == 2


# ---- config and runner -------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("extra", "message"),
    [
        ({"thread_context": {"enabled": True}, "limit": 5}, "needs extract.readings v2"),
        ({"thread_context": {"enabled": True}, "readings": "v2"}, "must be bounded"),
        ({"thread_context": {"enabled": True, "provider": "ollama"}}, "Extra inputs"),
    ],
)
def test_thread_context_config_is_checked(extra: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        ExtractConfig.model_validate({"mailbox": {"kind": "mbox", "path": "x"}, **extra})


def _nightly(tmp_path: Path, **extract: Any) -> NightlyConfig:
    return NightlyConfig.model_validate(
        {
            "output_root": str(tmp_path / "out"),
            "stores": {"root": str(tmp_path / "stores")},
            "extract": {"mailbox": {"kind": "mbox", "path": "x"}, **extract},
        }
    )


@pytest.fixture
def no_consent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLOUD_LLM_CONSENT", "")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.mark.usefixtures("no_consent")
def test_the_runner_goes_through_the_cloud_guard(tmp_path: Path) -> None:
    on = _nightly(tmp_path, **ON)
    assert thread_context_provider(on, ("extract",), None) == (None, "guard")
    injected = ScriptedExtractor([])
    assert thread_context_provider(on, ("extract",), injected) == (injected, None)
    assert thread_context_provider(on, ("export",), None) == (None, None)
    off = _nightly(tmp_path, readings="v2")
    assert thread_context_provider(off, ("extract",), None) == (None, None)


def test_the_context_key_never_equals_the_first_key(tmp_path: Path) -> None:
    for read_pdfs in (False, True):
        cfg = _cfg(tmp_path / "x", **ON, read_pdfs=read_pdfs)
        key = context_key(cfg, ScriptedExtractor([], model=cfg.model))
        assert key != reading_key(cfg) and key.prompt_version.endswith("ctx")
