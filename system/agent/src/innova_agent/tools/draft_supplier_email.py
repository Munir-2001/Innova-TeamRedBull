"""`draft_supplier_email`: one draft to the supplier per action (`chase`, `ask_partial`,
`chase_and_reconfirm_customers`), in Italian or English. `accept` has no draft.

Template first, then the provider's wording, then two checks:
- `drafting.check_rephrase`: a reworded text that loses or adds a number falls back to the template;
- `assistant.validate`: every number-bearing token of the final subject and body must come from the
  tool outputs the draft was built from (the proposal, the event, the impact) — the same numbers
  check as the assistant. A draft that fails it is refused, never shown.

Refused on a medium link (link by hand: a planner checks first) or an `accept`. Draft only: nothing
is sent, and no name appears: the supplier is addressed generically, and customers only as a count
of their order lines.

Facts, all from tool outputs: PO number and line, item, quantity, original date, announced date
(predicted items: none, the date is only our estimate), partial quantity and date, the number of
customer order lines hit, and our requested date = the earliest need date of a hit level-1 demand,
when it lies after the email date and before the new arrival (else the supplier is asked for the
earliest possible date). Dates are dd/mm/yyyy in both languages.
"""

from datetime import date
from typing import Any

from innova_agent.assistant.text import fmt_num
from innova_agent.assistant.validate import unknown_numbers
from innova_agent.drafting import check_rephrase
from innova_agent.tools._common import order_code
from innova_agent.tools.context import ToolContext
from innova_agent.tools.models import (
    DraftSupplierEmailInput,
    DraftSupplierEmailOutput,
    EventRecord,
    ImpactOutput,
    Language,
    ProposeActionOutput,
)
from steps.s08_supplier_score.predicted import PREDICTED_EVENT_TYPE

SOURCES: tuple[str, ...] = ()
REFUSE_CONFIDENCE = "link confidence medium: link by hand"
REFUSE_ACCEPT = "accept: nothing to send"
REFUSE_NUMBERS = "numbers check failed"
NOT_GIVEN = "n/d"

_SUBJECT: dict[tuple[Language, str], str] = {
    ("it", "chase"): "Ordine {code}: sollecito, conferma della data di consegna",
    ("en", "chase"): "Order {code}: reminder, please confirm the delivery date",
    ("it", "chase_and_reconfirm_customers"): (
        "Ordine {code}: ritardo con impatto sui nostri clienti"
    ),
    ("en", "chase_and_reconfirm_customers"): "Order {code}: the delay affects our customers",
    ("it", "ask_partial"): "Ordine {code}: richiesta di consegna parziale",
    ("en", "ask_partial"): "Order {code}: request for a partial delivery",
}
_GREETING = {"it": "Gentile fornitore,\n", "en": "Dear supplier,\n"}
_LINE = {
    "it": "in merito al nostro ordine {number}, riga {line}, articolo {item}, quantità {qty}: ",
    "en": "regarding our order {number}, line {line}, item {item}, quantity {qty}: ",
}
_DATES_ANNOUNCED = {
    "it": "la data di consegna originale era il {original}, la nuova data che ci avete comunicato "
    "è il {new}.\n",
    "en": "the original delivery date was {original}, the new date you announced is {new}.\n",
}
_DATES_PREDICTED = {
    "it": "la data di consegna confermata è il {original}. Secondo una nostra stima la consegna "
    "rischia di arrivare in ritardo.\n",
    "en": "the confirmed delivery date is {original}. By our estimate the delivery may arrive "
    "late.\n",
}
_CUSTOMERS = {
    ("it", True): "Il ritardo incide su 1 riga d'ordine di un nostro cliente.\n",
    ("it", False): "Il ritardo incide su {n} righe d'ordine dei nostri clienti.\n",
    ("en", True): "The delay affects 1 of our customers' order lines.\n",
    ("en", False): "The delay affects {n} of our customers' order lines.\n",
}
_ASK: dict[tuple[Language, str, bool], str] = {
    ("it", "chase", True): "Vi chiediamo di confermarci la data e, se possibile, di consegnare "
    "entro il {requested}.\n",
    ("it", "chase", False): "Vi chiediamo di confermarci la data e di anticipare la consegna il "
    "più possibile.\n",
    ("en", "chase", True): "Please confirm the date and, if possible, deliver by {requested}.\n",
    ("en", "chase", False): "Please confirm the date and bring the delivery forward as much as "
    "possible.\n",
    ("it", "chase_and_reconfirm_customers", True): "Vi chiediamo di consegnare entro il "
    "{requested} o di indicarci la prima data possibile.\n",
    ("it", "chase_and_reconfirm_customers", False): "Vi chiediamo di indicarci la prima data di "
    "consegna possibile.\n",
    ("en", "chase_and_reconfirm_customers", True): "Please deliver by {requested} or give us the "
    "earliest possible date.\n",
    ("en", "chase_and_reconfirm_customers", False): "Please give us the earliest possible "
    "delivery date.\n",
    ("it", "ask_partial", True): "Vi chiediamo una consegna parziale di {partial_qty} entro il "
    "{partial_by}, e il resto appena possibile.\n",
    ("it", "ask_partial", False): "Vi chiediamo di consegnare subito una quantità parziale di "
    "{partial_qty}, e il resto appena possibile.\n",
    ("en", "ask_partial", True): "Please send a partial quantity of {partial_qty} by {partial_by}, "
    "and the rest as soon as possible.\n",
    ("en", "ask_partial", False): "Please send a partial quantity of {partial_qty} right away, "
    "and the rest as soon as possible.\n",
}
_CLOSING = {
    "it": "Restiamo in attesa di un vostro riscontro.\nCordiali saluti\nUfficio Acquisti Innova",
    "en": "We look forward to your reply.\nKind regards\nInnova Purchasing",
}


def _dmy(value: date | None) -> str:
    return value.strftime("%d/%m/%Y") if value is not None else NOT_GIVEN


def _num(value: float | None) -> str:
    return fmt_num(value) if value is not None else NOT_GIVEN


def po_number(event: EventRecord) -> str:
    """The order number without the line: the display code's part before ` /`."""
    return order_code(event.po_line).split(" /")[0]


def requested_date(event: EventRecord, impact: ImpactOutput | None) -> date | None:
    """Our requested date: the earliest need date of a hit level-1 demand, if it lies after the
    email date and before the new arrival; else None (ask for the earliest possible date)."""
    if impact is None:
        return None
    needs = [
        link.need_date
        for link in impact.links
        if link.hit and link.level == 1 and link.need_date is not None
    ]
    first = min(needs, default=None)
    if first is None or not event.as_of < first < event.new_date:
        return None
    return first


def customer_lines(impact: ImpactOutput | None) -> int:
    return impact.summary.customer_lines_hit if impact is not None else 0


def _facts(
    proposal: ProposeActionOutput, event: EventRecord, impact: ImpactOutput | None
) -> dict[str, str]:
    qty = event.qty_used if event.qty_used is not None else event.po_qty
    return {
        "code": order_code(event.po_line),
        "number": po_number(event),
        "line": event.po_line.r,
        "item": event.item or NOT_GIVEN,
        "qty": _num(qty),
        "original": _dmy(event.d_original),
        "new": _dmy(event.new_date),
        "partial_qty": _num(proposal.partial_qty),
        "partial_by": _dmy(proposal.partial_by),
        "requested": _dmy(requested_date(event, impact)),
        "n": str(customer_lines(impact)),
    }


def render(
    proposal: ProposeActionOutput,
    event: EventRecord,
    language: Language,
    impact: ImpactOutput | None = None,
) -> tuple[str, str]:
    """(subject, body) of the action's template in `language` (an `accept` has none)."""
    action = proposal.action
    if action == "accept":
        raise ValueError(REFUSE_ACCEPT)
    facts = _facts(proposal, event, impact)
    predicted = event.event_type == PREDICTED_EVENT_TYPE
    dates = (_DATES_PREDICTED if predicted else _DATES_ANNOUNCED)[language]
    lines = customer_lines(impact)
    customers = _CUSTOMERS[(language, lines == 1)] if lines > 0 else ""
    given = {
        "chase": facts["requested"] != NOT_GIVEN,
        "chase_and_reconfirm_customers": facts["requested"] != NOT_GIVEN,
        "ask_partial": facts["partial_by"] != NOT_GIVEN,
    }[action]
    body = (
        _GREETING[language]
        + (_LINE[language] + dates + customers + _ASK[(language, action, given)]).format(**facts)
        + _CLOSING[language]
    )
    return _SUBJECT[(language, action)].format(**facts), body


def draft_numbers_unknown(
    text: str,
    proposal: ProposeActionOutput,
    event: EventRecord,
    impact: ImpactOutput | None,
) -> list[str]:
    """The assistant's numbers check on a draft: tokens no tool output holds (empty = passes).
    The order number is the event's PO line key in its display form, so it is allowed too."""
    outputs: list[Any] = [proposal, event, {"po_number": po_number(event)}]
    if impact is not None:
        outputs.append(impact)
    return unknown_numbers(text, outputs)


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
    subject, body = render(inp.proposal, inp.event, inp.language, inp.impact)
    text, source, fallback = body, "template", None
    try:
        reworded = ctx.provider.rephrase(body, inp.language)
    except Exception as exc:  # any provider failure -> the template, never a broken draft
        fallback = f"provider error: {type(exc).__name__}"
    else:
        fallback = check_rephrase(body, reworded)
        if fallback is None:
            text, source = reworded, "llm"
    if draft_numbers_unknown(f"{subject}\n{text}", inp.proposal, inp.event, inp.impact):
        return _refused(inp, REFUSE_NUMBERS)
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
