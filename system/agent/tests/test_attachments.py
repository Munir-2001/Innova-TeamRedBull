"""Step 1: PDF attachments of incoming emails, and their use in the step 2 extraction
(synthetic PDFs only)."""

from datetime import date, timedelta
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import duckdb
import pytest

from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from innova_agent.llm.scripted import ScriptedExtractor
from steps.s01_email_in.attachments import (
    MAX_PAGES,
    clean_pages,
    order_data,
    pdf_attachments,
    read_pdf,
)
from steps.s01_email_in.mailbox import parse_message
from steps.s02_delay_event.extract import run_extract
from steps.s02_delay_event.llm_v3 import (
    ATTACHMENTS,
    CTX_PDF_CHARS,
    PDF_CHARS,
    SYSTEM,
    system_prompt,
    user_prompt,
)
from steps.shared.nightly.config import ExtractConfig
from tests.nightly_helpers import (
    OWN_DOMAIN,
    FakeMail,
    OpenLine,
    at,
    by_subject,
    line,
    mail_bytes,
    make_pdf,
    open_po_line,
    reading,
    write_mbox,
)

SENT = date(2025, 6, 10)
FILLER = "Descrizione articolo valvola ottone filettata " * 4  # enough text to be readable


@pytest.mark.parametrize(
    ("line_", "expected"),
    [
        ("N123456A  valvola", True),
        ("Consegna 25/03/2025", True),
        ("PZ  1.200,000", True),
        ("Vs. ordine n. 7.037", True),
        ("Banca XYZ  Vs. ordine 7.037 del 12/03/2025", True),  # bank note sharing a data line
        ("IBAN IT60X0542811101000000123456", False),
        ("Grazie per la collaborazione", False),
    ],
)
def test_order_data(line_: str, expected: bool) -> None:
    assert order_data(line_) is expected


@pytest.mark.parametrize(
    ("pages", "kept", "dropped"),
    [
        # legal / bank / contact lines go, the order line stays even when it shares the bank note
        (
            [
                "Conferma ordine\nIBAN IT60X0542811101000000123456\nTel. 0461 000000\n"
                "Banca XYZ   Vs. ordine 7.037 del 12/03/2025\nN123456A   PZ 10,000   25/03/2025"
            ],
            ["Vs. ordine 7.037", "N123456A"],
            ["IBAN", "Tel."],
        ),
        # a terms-and-conditions page without order data goes; the order page stays
        (
            ["N123456A   PZ 10,000   25/03/2025", "CONDIZIONI GENERALI DI VENDITA\n1. Oggetto"],
            ["N123456A"],
            ["CONDIZIONI GENERALI", "1. Oggetto"],
        ),
        # ... but a terms page that also lists an item is kept
        (
            ["Condizioni generali\nN654321B   PZ 5,000   02/04/2025"],
            ["N654321B", "Condizioni generali"],
            [],
        ),
        # a page header repeated on every page is kept once; repeated order lines all stay
        (
            [
                "ACME SRL - Conferma\nN123456A 25/03/2025",
                "ACME SRL - Conferma\nN123456A 25/03/2025",
            ],
            ["[page 1]", "[page 2]"],
            [],
        ),
    ],
)
def test_clean_pages(pages: list[str], kept: list[str], dropped: list[str]) -> None:
    text = clean_pages(pages)
    assert all(k in text for k in kept)
    assert not any(d in text for d in dropped)


def test_repeated_headers_are_kept_once_and_order_lines_twice() -> None:
    text = clean_pages(["ACME SRL\nN123456A 25/03/2025", "ACME SRL\nN123456A 25/03/2025"])
    assert text.count("ACME SRL") == 1 and text.count("N123456A") == 2


@pytest.mark.parametrize(
    ("data", "max_pages", "status"),
    [
        (make_pdf([f"N123456A  PZ 10,000  25/03/2025  {FILLER}"]), MAX_PAGES, "ok"),
        (make_pdf(["p1 " + FILLER, "p2 " + FILLER, "p3 " + FILLER]), 2, "too_many_pages"),
        (make_pdf(["ok"]), MAX_PAGES, "unreadable"),  # too little text
        (b"not a pdf at all", MAX_PAGES, "error"),
    ],
)
def test_read_pdf_status(data: bytes, max_pages: int, status: str) -> None:
    pdf = read_pdf(data, "x.pdf", max_pages)
    assert pdf.status == status
    assert (pdf.text != "") is (status == "ok")


def _message(*parts: tuple[str, str, bytes, str]) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = "sales@supplier.example.test"
    msg.set_content("in allegato la conferma")
    for name, subtype, data, disposition in parts:
        msg.add_attachment(
            data, maintype="application", subtype=subtype, filename=name, disposition=disposition
        )
    return msg


def test_pdf_attachments_reads_pdfs_only() -> None:
    pdf = make_pdf([f"N123456A  PZ 10,000  25/03/2025  {FILLER}"])
    msg = _message(
        ("conf.pdf", "pdf", pdf, "attachment"),
        ("list.xlsx", "vnd.ms-excel", b"xx", "attachment"),
        ("inline.pdf", "pdf", pdf, "inline"),
    )
    bare = EmailMessage()  # a PDF part without a Content-Disposition header
    bare.set_content(pdf, maintype="application", subtype="pdf", params={"name": "bare.pdf"})
    del bare["Content-Disposition"]
    msg.attach(bare)
    found = pdf_attachments(msg)
    assert [p.filename for p in found] == ["conf.pdf", "inline.pdf", "bare.pdf"]
    assert all(p.status == "ok" and "N123456A" in p.text for p in found)


def test_parse_message_reads_pdfs_only_when_asked() -> None:
    pdf = make_pdf([f"N123456A  PZ 10,000  25/03/2025  {FILLER}"])
    raw = mail_bytes(
        FakeMail(
            "<s@x>",
            "sales@supplier.example.test",
            "Conferma",
            "allegato",
            at(SENT),
            pdfs=(("conf.pdf", pdf),),
        )
    )
    assert len(parse_message(raw).attachments) == 1
    assert parse_message(raw, read_pdfs=False).attachments == ()
    assert len(parse_message(raw, read_pdfs={"<s@x>"}.__contains__).attachments) == 1
    assert parse_message(raw, read_pdfs={"<other@x>"}.__contains__).attachments == ()


def test_user_prompt_adds_the_attachments_after_the_body() -> None:
    prompt, truncated = user_prompt(
        SENT, "Conferma", "in allegato", [], [("conf.pdf", 1, "N123456A 25/03/2025")]
    )
    body_at = prompt.index("--- Email to read ---")
    att_at = prompt.index("--- Attachment 1: conf.pdf, 1 pages ---")
    assert body_at < att_at and prompt.endswith("N123456A 25/03/2025") and not truncated

    long_prompt, cut_it = user_prompt(SENT, "s", "b", [], [("big.pdf", 9, "x" * (PDF_CHARS + 5))])
    assert cut_it and "x" * PDF_CHARS in long_prompt and "x" * (PDF_CHARS + 1) not in long_prompt


def test_context_messages_show_their_attachments_capped() -> None:
    context = [
        (
            date(2025, 6, 2),
            True,
            "In allegato nostro ordine",
            [("po.pdf", 1, "N123456A " + "y" * 5000)],
        ),
        (date(2025, 6, 1), False, "Grazie"),  # a plain context message, no attachments
    ]
    prompt, _ = user_prompt(SENT, "Re: ordine", "conferma", context, [])
    ctx = prompt[: prompt.index("--- Email to read ---")]
    assert "[attachment: po.pdf, 1 pages] N123456A" in ctx and "from Innova" in ctx
    assert "y" * CTX_PDF_CHARS not in ctx  # capped
    assert "[2025-06-01, from other party] Grazie" in ctx


def test_system_prompt_appends_the_attachment_rules() -> None:
    assert system_prompt() == SYSTEM.rstrip() + ATTACHMENTS
    assert system_prompt("silver text").startswith(
        "silver text"
    ) and "ATTACHMENTS:" in system_prompt("silver text")


@pytest.fixture(scope="module")
def package(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("synthetic")
    write_contract(ChainConfig(), out)
    return out


def _rows(store: Path, sql: str) -> list[tuple[Any, ...]]:
    with duckdb.connect(str(store), read_only=True) as con:
        return con.execute(sql).fetchall()


def test_a_date_only_in_the_pdf_becomes_a_usable_event(package: Path, tmp_path: Path) -> None:
    po: OpenLine = open_po_line(package, SENT)
    order = f"{po.a[2:]}/{po.n}"
    pdf = make_pdf(
        [
            f"CONFERMA D'ORDINE\nVs. ordine {order}\n"
            f"{po.item}   PZ {po.qty:.0f}   30/06/2025\n{FILLER}"
        ]
    )
    mails = [
        FakeMail(
            "<c1@supplier.example.test>",
            "sales@supplier.example.test",
            "Conferma ordine",
            "Buongiorno, in allegato la nostra conferma.",
            at(SENT),
            pdfs=(("conferma.pdf", pdf),),
        ),
    ]
    mbox = write_mbox(tmp_path / "in.mbox", mails)
    answer = reading(
        "new_delivery_date",
        [line(order_number=order, item_code=po.item, quantity=po.qty, new_date="2025-06-30")],
    )
    provider = ScriptedExtractor([by_subject({"Conferma ordine": answer})])
    store = tmp_path / "store.duckdb"
    cfg = ExtractConfig.model_validate(
        {"mailbox": {"kind": "mbox", "path": str(mbox)}, "own_domains": [OWN_DOMAIN]}
    )

    counts = run_extract(
        cfg, store_path=store, package_dir=package, as_of=SENT, provider=provider
    ).counts

    assert counts["read_ok"] == 1 and counts["usable_events"] == 1
    prompt = provider.seen[0]
    assert "--- Attachment 1: conferma.pdf, 1 pages ---" in prompt and "30/06/2025" in prompt
    # the date is not in the body, only in the PDF: still confirmed as written in the text
    assert _rows(store, "SELECT new_date, date_status, usable FROM extract_lines") == [
        (date(2025, 6, 30), "explicit", True)
    ]
    assert _rows(store, "SELECT prompt_version FROM extract_runs") == [("v3pdf",)]


def test_thread_pdfs_are_context_never_evidence(package: Path, tmp_path: Path) -> None:
    """Innova's PO earlier in the thread is shown as context (with its PDF); a date found only in
    that PDF does not confirm the supplier's line."""
    po: OpenLine = open_po_line(package, SENT)
    order = f"{po.a[2:]}/{po.n}"
    our_po = make_pdf(
        [f"Ordine fornitore n. {po.n} del 01/06/2025\n{po.item}  PZ 10,000  20/06/2025\n{FILLER}"]
    )
    mails = [
        FakeMail(
            "<po1@innova.example>",
            f"buyer@{OWN_DOMAIN}",
            "Ordine",
            "In allegato nostro ordine.",
            at(SENT - timedelta(days=5)),
            pdfs=(("ordine.pdf", our_po),),
        ),
        FakeMail(
            "<r1@supplier.example.test>",
            "sales@supplier.example.test",
            "Re: Ordine",
            "Confermiamo.",
            at(SENT),
            in_reply_to="<po1@innova.example>",
        ),
    ]
    mbox = write_mbox(tmp_path / "in.mbox", mails)
    answer = reading(
        "order_confirmation",
        [line(order_number=order, item_code=po.item, quantity=10, new_date="2025-06-20")],
    )
    provider = ScriptedExtractor([by_subject({"Re: Ordine": answer})])
    store = tmp_path / "store.duckdb"
    cfg = ExtractConfig.model_validate(
        {"mailbox": {"kind": "mbox", "path": str(mbox)}, "own_domains": [OWN_DOMAIN]}
    )

    counts = run_extract(
        cfg, store_path=store, package_dir=package, as_of=SENT, provider=provider
    ).counts

    assert counts["read_ok"] == 1 and counts["own_domain"] == 1
    prompt = provider.seen[0]
    ctx = prompt[: prompt.index("--- Email to read ---")]
    assert "from Innova] In allegato nostro ordine." in ctx
    assert "[attachment: ordine.pdf, 1 pages]" in ctx and "20/06/2025" in ctx
    # 20/06/2025 is only in the context PDF: not confirmed by the supplier's own email
    assert _rows(store, "SELECT date_status, usable FROM extract_lines") == [("not_in_text", False)]
