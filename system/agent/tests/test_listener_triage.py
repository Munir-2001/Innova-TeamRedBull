"""The mail listener's triage rules (steps/s01_email_in/triage.py), table-driven. Invented text
only: `example.test` senders, `innova.example` for Innova."""

import pytest

from steps.s01_email_in.attachments import PdfText
from steps.s01_email_in.triage import TriageInput, kind_of_reading, triage

OWN = frozenset({"innova.example"})
SUPPLIER = "supplier.example.test"
CONF_PDF = PdfText("conferma_ordine_7342.pdf", 1, "ok", "Conferma d'ordine n. 7342")
DRAWING = PdfText("disegno_ZT-44.pdf", 1, "ok", "Disegno tecnico")
FORWARDED_CONF = PdfText("order_confirmation.pdf", 1, "ok", "Order confirmation", "forwarded")

CASES = [
    # (id, subject, body, domain, pdfs, thread, known, kind, rule, paths)
    ("own", "Ritardo ordine 1370", "slitta", "innova.example", (), False, False,
     "other", "own_domain", set()),
    ("auto reply", "Risposta automatica: ordine 1370", "", SUPPLIER, (), False, False,
     "other", "auto_reply", set()),
    ("delay it", "Ordine 1370", "la consegna slitta al 10/07/2025", SUPPLIER, (), False, False,
     "delay", "delay_words", {"delay"}),
    ("delay en subject", "Delayed delivery PO 1370", "see below", SUPPLIER, (), False, False,
     "delay", "delay_words", {"delay"}),
    ("delay de", "Bestellung 1370", "Lieferverzug wegen Material", SUPPLIER, (), False, False,
     "delay", "delay_words", {"delay"}),
    ("new date", "Ordine 1370", "Vi comunichiamo la nuova data di consegna", SUPPLIER, (),
     False, False, "delay", "delay_words", {"delay"}),
    ("confirmation subject", "Conferma d'ordine 1370", "in allegato", SUPPLIER, (), False,
     False, "confirmation", "confirmation_subject", {"confirmation"}),
    ("confirmation en", "Order confirmation 1370", "attached", SUPPLIER, (), False, False,
     "confirmation", "confirmation_subject", {"confirmation"}),
    ("confirmation pdf", "Vs. ordine 1370", "in allegato", SUPPLIER, (CONF_PDF,), False, False,
     "confirmation", "confirmation_pdf", {"confirmation"}),
    ("confirmation body + pdf", "Ordine 1370", "Vi inviamo conferma ordine", SUPPLIER,
     (DRAWING,), False, False, "confirmation", "confirmation_body_with_pdf", {"confirmation"}),
    ("confirmation body, no pdf", "Ordine 1370", "Vi inviamo conferma ordine", SUPPLIER, (),
     False, False, "other", "no_signal", set()),
    ("forwarded confirmation pdf", "Fwd: documenti", "vedi sotto", SUPPLIER,
     (FORWARDED_CONF,), False, False, "other", "no_signal", set()),
    ("both", "Conferma d'ordine 1370", "la riga 2 slitta di una settimana", SUPPLIER, (),
     False, False, "delay", "delay_and_confirmation", {"delay", "confirmation"}),
    ("quoted delay only", "Re: Ordine 1370", "Grazie.\n> la consegna slitta al 10/07",
     SUPPLIER, (), False, False, "other", "no_signal", set()),
    ("quoted history header", "Re: Ordine 1370",
     "Ok grazie\nIl giorno 12/06/2025 ha scritto:\nla consegna è in ritardo", SUPPLIER, (),
     False, False, "other", "no_signal", set()),
    ("thread follow-up", "Re: Ordine 1370", "Confermiamo quanto sopra", SUPPLIER, (), True,
     False, "unsure", "thread_follow_up", set()),
    ("known supplier with a date", "Ordine 1370", "spediamo il 10/07/2025", SUPPLIER, (),
     False, True, "unsure", "supplier_date_or_order", set()),
    ("known supplier, no date", "Saluti", "buone feste", SUPPLIER, (), False, True,
     "other", "no_signal", set()),
    ("unknown sender with a date", "Ordine 1370", "spediamo il 10/07/2025", SUPPLIER, (),
     False, False, "other", "no_signal", set()),
    ("newsletter", "Novità di prodotto", "scopri il catalogo", "news.example.test", (),
     False, False, "other", "no_signal", set()),
]  # fmt: skip


@pytest.mark.parametrize(
    ("subject", "body", "domain", "pdfs", "thread", "known", "kind", "rule", "paths"),
    [c[1:] for c in CASES],
    ids=[c[0] for c in CASES],
)
def test_triage_rules(
    subject: str,
    body: str,
    domain: str,
    pdfs: tuple[PdfText, ...],
    thread: bool,
    known: bool,
    kind: str,
    rule: str,
    paths: set[str],
) -> None:
    found = triage(TriageInput(subject, body, domain, OWN, pdfs, thread, known))
    assert (found.kind, found.rule, set(found.paths)) == (kind, rule, paths)
    assert found.highlighted == (kind in ("delay", "confirmation"))


@pytest.mark.parametrize(
    ("event_type", "kind"),
    [
        ("delay_notice", "delay"),
        ("new_delivery_date", "delay"),
        ("partial_delivery", "delay"),
        ("anticipation", "delay"),
        ("order_confirmation", "confirmation"),
        ("shipping_notice", "other"),
        ("solicitation", "other"),
        ("other", "other"),
        (None, "other"),
    ],
)
def test_kind_of_an_unsure_email_after_its_reading(event_type: str | None, kind: str) -> None:
    assert kind_of_reading(event_type) == kind
