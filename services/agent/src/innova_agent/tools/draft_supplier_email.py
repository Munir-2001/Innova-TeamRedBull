"""`draft_supplier_email`: a draft to the supplier for a chase / partial request. Template first,
then the provider's wording, then the facts check (`drafting.check_rephrase`): a reworded text
that loses or adds a number falls back to the template. Refused on a medium link or an `accept`.
Draft only: nothing is sent, and no name appears (the supplier is addressed generically)."""

from innova_agent.drafting import check_rephrase
from innova_agent.tools._common import order_code
from innova_agent.tools.context import ToolContext
from innova_agent.tools.models import (
    DraftSupplierEmailInput,
    DraftSupplierEmailOutput,
    EventRecord,
    Language,
    ProposeActionOutput,
)

SOURCES: tuple[str, ...] = ()
REFUSE_CONFIDENCE = "link confidence medium: link by hand"
REFUSE_ACCEPT = "accept: nothing to send"

_SUBJECT = {
    "it": "Ordine {code}: conferma della nuova data di consegna",
    "en": "Order {code}: confirmation of the new delivery date",
}
_FACTS = {
    "it": (
        "Gentile fornitore,\n"
        "in merito all'ordine {code}, articolo {item}, quantità {qty}: la data originale era "
        "{original}, la nuova data comunicata è {new}.\n"
    ),
    "en": (
        "Dear supplier,\n"
        "regarding order {code}, item {item}, quantity {qty}: the original date was {original}, "
        "the announced date is {new}.\n"
    ),
}
_ACTION = {
    ("it", "chase"): (
        "Vi chiediamo di confermare la nuova data e di anticipare la consegna se possibile.\n"
    ),
    ("en", "chase"): "Please confirm the new date and bring the delivery forward if possible.\n",
    ("it", "chase_and_reconfirm_customers"): (
        "Vi chiediamo di confermare la nuova data e di anticipare la consegna se possibile: "
        "il ritardo incide su consegne ai nostri clienti. Vi chiediamo la prima data possibile.\n"
    ),
    ("en", "chase_and_reconfirm_customers"): (
        "Please confirm the new date and bring the delivery forward if possible: the delay "
        "affects deliveries to our customers. Please give us the earliest possible date.\n"
    ),
    ("it", "ask_partial"): (
        "Vi chiediamo una consegna parziale di {partial_qty} entro {partial_by}; il resto alla "
        "data comunicata.\n"
    ),
    ("en", "ask_partial"): (
        "Please deliver a partial quantity of {partial_qty} by {partial_by}; the rest at the "
        "announced date.\n"
    ),
}
_CLOSING = {"it": "Cordiali saluti", "en": "Kind regards"}


def _iso(value: object) -> str:
    return value.isoformat() if hasattr(value, "isoformat") else "n/d"


def render(
    proposal: ProposeActionOutput, event: EventRecord, language: Language
) -> tuple[str, str]:
    """(subject, body) from the template, facts in ISO dates and plain numbers."""
    code = order_code(event.po_line)
    qty = event.qty_used if event.qty_used is not None else event.po_qty
    facts = {
        "code": code,
        "item": event.item or "n/d",
        "qty": f"{qty:g}" if qty is not None else "n/d",
        "original": _iso(event.d_original),
        "new": _iso(event.new_date),
        "partial_qty": f"{proposal.partial_qty:g}" if proposal.partial_qty is not None else "n/d",
        "partial_by": _iso(proposal.partial_by),
    }
    body = (
        _FACTS[language].format(**facts)
        + _ACTION[(language, proposal.action)].format(**facts)
        + _CLOSING[language]
    )
    return _SUBJECT[language].format(code=code), body


def _refused(inp: DraftSupplierEmailInput, reason: str) -> DraftSupplierEmailOutput:
    return DraftSupplierEmailOutput(
        as_of=inp.proposal.as_of,
        sources=SOURCES,
        event_id=inp.event.event_id,
        drafted=False,
        refused_reason=reason,
        subject="",
        body="",
        source="none",
        fallback_reason=None,
    )


def run(ctx: ToolContext, inp: DraftSupplierEmailInput) -> DraftSupplierEmailOutput:
    if inp.event.match_confidence != "high":
        return _refused(inp, REFUSE_CONFIDENCE)
    if inp.proposal.action == "accept":
        return _refused(inp, REFUSE_ACCEPT)
    subject, body = render(inp.proposal, inp.event, inp.language)
    text, source, fallback = body, "template", None
    try:
        reworded = ctx.provider.rephrase(body, inp.language)
    except Exception as exc:  # any provider failure -> the template, never a broken draft
        fallback = f"provider error: {type(exc).__name__}"
    else:
        fallback = check_rephrase(body, reworded)
        if fallback is None:
            text, source = reworded, "llm"
    return DraftSupplierEmailOutput(
        as_of=inp.proposal.as_of,
        sources=SOURCES,
        event_id=inp.event.event_id,
        drafted=True,
        refused_reason=None,
        subject=subject,
        body=text,
        source=source,
        fallback_reason=fallback,
    )
