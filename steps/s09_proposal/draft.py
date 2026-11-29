# Step 9 · Proposal: the draft to the supplier for the proposed action (chase, ask_partial,
#   chase_and_reconfirm_customers, and "no impact found" = the engine's `accept`), in Italian or
#   English, from the facts the tools computed.
# Input -> output: proposal + event + impact -> (subject, body) of the template.
# Called by: the draft_supplier_email tool (which adds the rewording, the checks and the refusals).
"""Supplier draft templates. Draft only: nothing is sent, and no name appears: the supplier is
addressed generically, and customers only as a count of their order lines.

Facts, all from tool outputs: PO number and line, item, quantity, original date, announced date
(predicted items: none, the date is only our estimate), partial quantity and date, the number of
customer order lines hit, and our requested date = the earliest need date of a hit level-1 demand,
when it lies after the email date and before the new arrival (else the supplier is asked for the
earliest possible date). Dates are dd/mm/yyyy in both languages.

Innova never accepts a delay (owner, relaying Innova, 28-29 Nov 2026): when the engine finds no
impact (`accept`), the draft acknowledges the email, asks the supplier to confirm the new date in
writing and to keep, or bring forward, the original date if at all possible. No template says the
new date is accepted.
"""

from collections.abc import Sequence
from datetime import date
from typing import Literal, Protocol

from steps.s08_supplier_score.predicted import PREDICTED_EVENT_TYPE
from steps.shared.display import PoLineKey, fmt_num, order_code

Language = Literal["it", "en"]
REFUSE_ACCEPT = "accept: nothing to send"
"""Kept for older readers of the refusal reason; since 29 Nov 2026 an `accept` is drafted."""
NOT_GIVEN = "n/d"


class _Event(Protocol):
    @property
    def as_of(self) -> date: ...
    @property
    def event_type(self) -> str: ...
    @property
    def po_line(self) -> PoLineKey: ...
    @property
    def item(self) -> str | None: ...
    @property
    def qty_used(self) -> float | None: ...
    @property
    def po_qty(self) -> float | None: ...
    @property
    def d_original(self) -> date | None: ...
    @property
    def new_date(self) -> date: ...


class _Link(Protocol):
    @property
    def hit(self) -> bool: ...
    @property
    def level(self) -> int: ...
    @property
    def need_date(self) -> date | None: ...


class _Summary(Protocol):
    @property
    def customer_lines_hit(self) -> int: ...


class _Impact(Protocol):
    @property
    def links(self) -> Sequence[_Link]: ...
    @property
    def summary(self) -> _Summary: ...


class _Proposal(Protocol):
    @property
    def action(self) -> str: ...
    @property
    def partial_qty(self) -> float | None: ...
    @property
    def partial_by(self) -> date | None: ...


_SUBJECT: dict[tuple[Language, str], str] = {
    ("it", "chase"): "Ordine {code}: sollecito, conferma della data di consegna",
    ("en", "chase"): "Order {code}: reminder, please confirm the delivery date",
    ("it", "chase_and_reconfirm_customers"): (
        "Ordine {code}: ritardo con impatto sui nostri clienti"
    ),
    ("en", "chase_and_reconfirm_customers"): "Order {code}: the delay affects our customers",
    ("it", "ask_partial"): "Ordine {code}: richiesta di consegna parziale",
    ("en", "ask_partial"): "Order {code}: request for a partial delivery",
    ("it", "accept"): "Ordine {code}: richiesta di conferma scritta della data di consegna",
    ("en", "accept"): "Order {code}: please confirm the delivery date in writing",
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
    ("it", "accept", True): "Abbiamo ricevuto la vostra comunicazione. Vi chiediamo di confermarci "
    "per iscritto la data di consegna e di mantenere, o anticipare, la data originale del "
    "{original} se possibile.\n",
    ("en", "accept", True): "We have received your message. Please confirm the delivery date in "
    "writing and keep, or bring forward, the original date of {original} if at all possible.\n",
}
_CLOSING = {
    "it": "Restiamo in attesa di un vostro riscontro.\nCordiali saluti\nUfficio Acquisti Innova",
    "en": "We look forward to your reply.\nKind regards\nInnova Purchasing",
}


def _dmy(value: date | None) -> str:
    return value.strftime("%d/%m/%Y") if value is not None else NOT_GIVEN


def _num(value: float | None) -> str:
    return fmt_num(value) if value is not None else NOT_GIVEN


# Step 9 · Proposal:
def po_number(event: _Event) -> str:
    """The order number without the line: the display code's part before ` /`."""
    return order_code(event.po_line).split(" /")[0]


# Step 9 · Proposal:
def requested_date(event: _Event, impact: _Impact | None) -> date | None:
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


# Step 9 · Proposal:
def customer_lines(impact: _Impact | None) -> int:
    return impact.summary.customer_lines_hit if impact is not None else 0


# Step 9 · Proposal:
def _facts(proposal: _Proposal, event: _Event, impact: _Impact | None) -> dict[str, str]:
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


# Step 9 · Proposal:
def render(
    proposal: _Proposal,
    event: _Event,
    language: Language,
    impact: _Impact | None = None,
) -> tuple[str, str]:
    """(subject, body) of the action's template in `language`; an `accept` (no impact found)
    asks for the date in writing and the original date kept, never accepts the delay."""
    action = proposal.action
    facts = _facts(proposal, event, impact)
    predicted = event.event_type == PREDICTED_EVENT_TYPE
    dates = (_DATES_PREDICTED if predicted else _DATES_ANNOUNCED)[language]
    lines = customer_lines(impact)
    customers = _CUSTOMERS[(language, lines == 1)] if lines > 0 else ""
    given = {
        "chase": facts["requested"] != NOT_GIVEN,
        "chase_and_reconfirm_customers": facts["requested"] != NOT_GIVEN,
        "ask_partial": facts["partial_by"] != NOT_GIVEN,
        "accept": True,
    }[action]
    body = (
        _GREETING[language]
        + (_LINE[language] + dates + customers + _ASK[(language, action, given)]).format(**facts)
        + _CLOSING[language]
    )
    return _SUBJECT[(language, action)].format(**facts), body
