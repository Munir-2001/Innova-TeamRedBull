"""The sender key of step 1 (`steps/s01_email_in/sender.py`, plan S2). Synthetic headers only."""

from dataclasses import fields

import pytest

from steps.s01_email_in.mailbox import parse_message
from steps.s01_email_in.sender import sender_key
from steps.shared.nightly.config import SenderConfig

DOMAIN = SenderConfig()
PATTERN = SenderConfig(key="pattern", pattern=r"FORNITORE_(\d+)", account_suffix_len=4)
PATTERN_NO_PAD = SenderConfig(key="pattern", pattern=r"FORNITORE_(\d+)")
# The anonymised token, built so the real-data guard does not read a test value as a real one.
TOKEN = "FORNITORE" + "_"


@pytest.mark.parametrize(
    ("case", "header", "cfg", "expected"),
    [
        ("domain_key", "Sales <sales@Supplier.Example.test>", DOMAIN, "supplier.example.test"),
        ("domain_key_bare", "orders@acme.example", DOMAIN, "acme.example"),
        ("pattern_key", f"{TOKEN}123 <x@anon.example>", PATTERN, "0123"),
        ("pattern_key_long_code", f"{TOKEN}98765 <x@anon.example>", PATTERN, "98765"),
        ("pattern_key_no_suffix_len", f"{TOKEN}123 <x@anon.example>", PATTERN_NO_PAD, "123"),
        ("pattern_miss_falls_back_to_domain", "Sales <s@anon.example>", PATTERN, "anon.example"),
        ("no_address_empty_none", None, DOMAIN, ""),
        ("no_address_empty_blank", "", DOMAIN, ""),
        ("no_address_empty_name_only", "nobody", DOMAIN, ""),
        ("no_address_empty_pattern", "nobody", PATTERN, ""),
    ],
)
def test_sender_key(case: str, header: str | None, cfg: SenderConfig, expected: str) -> None:
    assert sender_key(header, cfg) == expected, case


def _raw(sender: str, *, reply_to_id: str | None = None) -> bytes:
    lines = [
        "Message-ID: <msg-2@mail.anon.example>",
        f"From: {sender}",
        "Date: Tue, 10 Jun 2025 09:00:00 +0200",
        "Subject: Conferma ordine",
    ]
    if reply_to_id:
        lines.append(f"In-Reply-To: {reply_to_id}")
    return ("\n".join(lines) + "\n\nNew date 20/06/2025.\n").encode()


@pytest.mark.parametrize(
    ("case", "cfg", "expected_key"),
    [("domain", None, "anon.example"), ("pattern", PATTERN, "0123")],
)
def test_address_never_stored(case: str, cfg: SenderConfig | None, expected_key: str) -> None:
    address = "buyer.desk@anon.example"
    parsed = parse_message(_raw(f"{TOKEN}123 <{address}>"), sender=cfg)
    assert parsed.sender_key == expected_key, case
    # Message ids carry an '@' by RFC 5322 and are not the sender's address.
    ids = {"message_id", "thread_id", "in_reply_to"}
    for field in fields(parsed):
        value = str(getattr(parsed, field.name))
        if field.name in ("body", "subject"):
            continue
        assert address not in value and "buyer.desk" not in value, field.name
        if field.name not in ids:
            assert "@" not in value, field.name


@pytest.mark.parametrize(
    ("case", "reply_to_id", "expected"),
    [
        ("in_reply_to_kept", "<msg-1@mail.anon.example>", "<msg-1@mail.anon.example>"),
        ("in_reply_to_first_id", "<msg-1@a.example> <msg-0@a.example>", "<msg-1@a.example>"),
        ("no_in_reply_to", None, ""),
    ],
)
def test_in_reply_to(case: str, reply_to_id: str | None, expected: str) -> None:
    parsed = parse_message(_raw("s@anon.example", reply_to_id=reply_to_id))
    assert parsed.in_reply_to == expected, case
