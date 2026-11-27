# Step 1 · Email in: the listener's cheap first look at a new email: is it about a DELAY or an
#   ORDER CONFIRMATION, something else, or can the rules not tell (then the LLM reading decides).
# Input -> output: subject, the new part of the body, sender facts, PDF names/heads, thread
#   facts -> TriageResult (kind, the rule that fired, the paths to run).
# Called by: innova_agent/listener/service.py.
"""Triage rules of the mail listener (docs/reference/mail-listener.md §2.2). Deterministic, no
LLM, table-tested (`tests/test_listener_triage.py`).

Only the NEW part of the body is read (`llm_v3.cut`: '>' lines and quoted history dropped), so a
"thank you" that quotes a delay email is not a delay. Rules, first match wins:

| # | Rule | Kind |
|---|---|---|
| 1 | sender in Innova's own domains | other (`own_domain`) |
| 2 | automatic reply / bounce in the subject | other (`auto_reply`) |
| 3 | delay words AND confirmation evidence | delay (`delay_and_confirmation`), both paths |
| 4 | delay words in subject or new body | delay (`delay_words`) |
| 5 | confirmation evidence: words in the subject, an own PDF named / headed as one, or | |
|   | words in the body with an own PDF | confirmation (`confirmation_*`) |
| 6 | a reply in a thread already highlighted | unsure (`thread_follow_up`) |
| 7 | a known supplier sender writing a date or an order ref | unsure (`supplier_date_or_order`) |
| 8 | anything else | other (`no_signal`) |

`unsure` goes to the LLM reading (when the listener has one): its v3 `event_type` decides. With
`--triage-only` (or no consented provider) unsure mail is stored and counted, not highlighted.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from steps.s01_email_in.attachments import PO_REF, PdfText
from steps.s02_delay_event.llm_v3 import cut
from steps.shared.dates import mentions_calendar_date

Kind = Literal["delay", "confirmation", "other", "unsure"]
Path_ = Literal["delay", "confirmation"]

DELAY_WORDS = re.compile(
    r"(?i)\britard|\bslitt|\bposticip|\brinvi[oa]t|\bdifferit|\bspostat[aoie]\b.{0,40}consegn|"
    r"nuov[ae] dat[ae]|data di consegna (?:aggiornat|modificat|prevista)|"
    r"\bdelay|\bpostpon|\breschedul|\bpushed (?:out|back)|new (?:delivery |shipping )?dates?\b|"
    r"revised (?:delivery )?date|\blate delivery|"
    r"versp[äa]t|verz[öo]ger|lieferverzug|neuer liefertermin|"
    r"\bretard|\bretraso|\bnouvelle date"
)
CONFIRMATION_WORDS = re.compile(
    r"(?i)conferm[ae] (?:d['’ ]\s*)?(?:dell['’ ]\s*)?ordine|ordine confermato|conferma ord\b|"
    r"\bconf\.\s*ord|order confirmation|order acknowledg|confirmation of (?:your )?order|"
    r"auftragsbest[äa]tigung|bestellbest[äa]tigung|accus[ée] de r[ée]ception|"
    r"confirmaci[óo]n de pedido"
)
CONFIRMATION_PDF = re.compile(
    r"(?i)conferm|confirm|best[äa]tigung|accus[ée] de r[ée]ception|acknowledg|\bAB[\s_-]?\d"
)
AUTO_REPLY = re.compile(
    r"(?i)^\s*(?:automatic reply|auto(?:matic)?[- ]?reply|risposta automatica|out of office|"
    r"fuori sede|abwesenheitsnotiz|undeliverable|mail delivery failed|"
    r"delivery status notification|non recapitabile|r[ée]ponse automatique)"
)
ORDER_REF = re.compile(
    r"(?i)\b(?:ordine|order|ord\.|bestellung|commande|pedido)\s*(?:n[°o.]?\s*)?\d"
)


@dataclass(frozen=True)
class TriageInput:
    subject: str
    body: str  # the whole body: the rules read its new part only
    sender_domain: str
    own_domains: frozenset[str]
    pdfs: Sequence[PdfText] = ()
    thread_highlighted: bool = False  # an earlier message of the thread was delay/confirmation
    known_supplier: bool = False  # the sender already wrote highlighted mail, or is configured


@dataclass(frozen=True)
class TriageResult:
    kind: Kind
    rule: str
    paths: frozenset[Path_] = frozenset()

    @property
    def highlighted(self) -> bool:
        return self.kind in ("delay", "confirmation")


def _confirmation_rule(subject: str, new_body: str, pdfs: Sequence[PdfText]) -> str | None:
    own = [p for p in pdfs if p.origin == "own"]
    if CONFIRMATION_WORDS.search(subject):
        return "confirmation_subject"
    if any(CONFIRMATION_PDF.search(p.filename + "\n" + (p.text or "")[:300]) for p in own):
        return "confirmation_pdf"
    if own and CONFIRMATION_WORDS.search(new_body):
        return "confirmation_body_with_pdf"
    return None


def triage(inp: TriageInput) -> TriageResult:
    subject = inp.subject or ""
    new_body = cut(inp.body)
    if (inp.sender_domain or "").lower() in inp.own_domains:
        return TriageResult("other", "own_domain")
    if AUTO_REPLY.search(subject):
        return TriageResult("other", "auto_reply")
    text = subject + "\n" + new_body
    delay = DELAY_WORDS.search(text) is not None
    confirmation = _confirmation_rule(subject, new_body, inp.pdfs)
    if delay and confirmation:
        return TriageResult("delay", "delay_and_confirmation", frozenset({"delay", "confirmation"}))
    if delay:
        return TriageResult("delay", "delay_words", frozenset({"delay"}))
    if confirmation:
        return TriageResult("confirmation", confirmation, frozenset({"confirmation"}))
    if inp.thread_highlighted:
        return TriageResult("unsure", "thread_follow_up")
    if inp.known_supplier and (
        mentions_calendar_date(text) or ORDER_REF.search(text) or PO_REF.search(text)
    ):
        return TriageResult("unsure", "supplier_date_or_order")
    return TriageResult("other", "no_signal")


# v3 reading event types -> the highlight they give an `unsure` email
DELAY_EVENT_TYPES = frozenset(
    {"delay_notice", "new_delivery_date", "partial_delivery", "anticipation"}
)
CONFIRMATION_EVENT_TYPE = "order_confirmation"


def kind_of_reading(event_type: str | None) -> Kind:
    """The highlight of an `unsure` email after its LLM reading."""
    if event_type in DELAY_EVENT_TYPES:
        return "delay"
    if event_type == CONFIRMATION_EVENT_TYPE:
        return "confirmation"
    return "other"
