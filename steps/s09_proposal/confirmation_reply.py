# Step 9 · Proposal: the suggested reply to an order confirmation, in Italian or English, from the
#   reply plan's asks.
# Input -> output: ReplyPlan + language -> (subject, body) of the template.
# Called by: innova_agent/tools/draft_confirmation_reply.py (which adds the rewording and checks).
"""Reply templates for an order confirmation, in the style of the delay drafts (`draft.py`):
the supplier is addressed generically, no name, no customer, no margin, no engine words. Every
number comes from the plan's asks (order, lines, items, quantities, prices, dates). Short: a
greeting, a thank-you, at most `MAX_ASKS` asks (one sentence each), a closing. Dates are
dd/mm/yyyy in both languages."""

from datetime import date
from typing import Literal

from steps.s09_proposal.confirmation_plan import AskItem, ReplyPlan
from steps.shared.display import fmt_num

Language = Literal["it", "en"]
MAX_ASKS = 4
"""More asks than this end in one sentence asking to check the rest (keeps the reply short)."""

_SUBJECT = {
    ("it", True): "Ordine {po}: vostra conferma d'ordine",
    ("en", True): "Order {po}: your order confirmation",
    ("it", False): "Vostra conferma d'ordine",
    ("en", False): "Your order confirmation",
}
_GREETING = {"it": "Gentile fornitore,\n", "en": "Dear supplier,\n"}
_THANKS = {
    ("it", True): "grazie per la conferma del nostro ordine {po}.\n",
    ("en", True): "thank you for confirming our order {po}.\n",
    ("it", False): "grazie per la vostra conferma d'ordine.\n",
    ("en", False): "thank you for your order confirmation.\n",
}
_ASK: dict[tuple[Language, str], str] = {
    ("it", "which_order"): "Non riusciamo a collegarla con certezza a un nostro ordine: vi "
    "chiediamo di indicarci il numero del nostro ordine a cui si riferisce.",
    ("en", "which_order"): "We cannot match it to one of our orders for sure: please tell us "
    "which of our order numbers it refers to.",
    ("it", "wrong_item"): "{lines}: avete confermato l'articolo {conf} invece di {po}; vi "
    "chiediamo di verificare.",
    ("en", "wrong_item"): "{lines}: you confirmed item {conf} instead of {po}; please check.",
    ("it", "missing_line"): "{lines}: l'articolo {po} non è nella vostra conferma; vi chiediamo "
    "di confermarlo.",
    ("en", "missing_line"): "{lines}: item {po} is not on your confirmation; please confirm it.",
    ("it", "extra_line"): "La conferma riporta {conf}, che non è nel nostro ordine; vi chiediamo "
    "di verificare.",
    ("en", "extra_line"): "Your confirmation lists {conf}, which is not on our order; please "
    "check.",
    ("it", "correct_quantity"): "{lines}: abbiamo ordinato {po} pezzi e ne avete confermati "
    "{conf}; vi chiediamo di confermare la quantità ordinata di {po} pezzi.",
    ("en", "correct_quantity"): "{lines}: we ordered {po} pcs and you confirmed {conf} pcs; "
    "please confirm the ordered quantity of {po} pcs.",
    ("it", "correct_price"): "{lines}: il prezzo confermato di {conf} al pezzo è superiore al "
    "prezzo del nostro ordine di {po}; vi chiediamo di correggerlo.",
    ("en", "correct_price"): "{lines}: the confirmed price of {conf} per piece is higher than "
    "our order price of {po}; please correct it.",
    ("it", "keep_original_date"): "{lines}: la data confermata del {conf} è successiva alla "
    "data richiesta del {po}; vi chiediamo di mantenere il {po}{latest}.",
    ("en", "keep_original_date"): "{lines}: the confirmed date {conf} is later than the "
    "requested date {po}; please keep {po}{latest}.",
    ("it", "partial_by_date"): "{lines}: la data confermata del {conf} è successiva alla data "
    "richiesta del {po}; vi chiediamo una consegna parziale di {qty} pezzi {by}, e il resto "
    "appena possibile.",
    ("en", "partial_by_date"): "{lines}: the confirmed date {conf} is later than the requested "
    "date {po}; please send a partial quantity of {qty} pcs {by}, and the rest as soon as "
    "possible.",
    ("it", "accept"): "{lines}: abbiamo ricevuto la data di consegna del {conf}; vi chiediamo di "
    "confermarla per iscritto e di mantenere, o anticipare, la data del {po} se possibile.",
    ("en", "accept"): "{lines}: we have received the delivery date of {conf}; please confirm it in "
    "writing and keep, or bring forward, the date of {po} if at all possible.",
}
_LATEST = {"it": " o, al più tardi, il {d}", "en": " or, at the latest, {d}"}
_BY = {"it": ("entro il {d}", "subito"), "en": ("by {d}", "right away")}
_MORE = {
    "it": "Vi chiediamo di verificare anche le altre differenze rispetto al nostro ordine.",
    "en": "Please also check the other differences from our order.",
}
_CLOSING = {
    ("it", True): "Restiamo in attesa di una conferma aggiornata.\nCordiali saluti\n"
    "Ufficio Acquisti Innova",
    ("en", True): "We look forward to an updated confirmation.\nKind regards\nInnova Purchasing",
    ("it", False): "Cordiali saluti\nUfficio Acquisti Innova",
    ("en", False): "Kind regards\nInnova Purchasing",
}


def _dmy(value: date | None) -> str:
    return value.strftime("%d/%m/%Y") if value is not None else ""


def _lines(nos: tuple[int, ...], language: Language) -> str:
    joined = ", ".join(str(n) for n in nos)
    if language == "it":
        return f"Riga {joined}" if len(nos) == 1 else f"Righe {joined}"
    return f"Line {joined}" if len(nos) == 1 else f"Lines {joined}"


def sentence(a: AskItem, language: Language) -> str:
    """One ask as one sentence (`check_lines`: one per kind of difference)."""
    key = a.kind if a.ask == "check_lines" else a.ask
    latest = _LATEST[language].format(d=_dmy(a.latest_by)) if a.latest_by is not None else ""
    with_date, without = _BY[language]
    by = with_date.format(d=_dmy(a.partial_by)) if a.partial_by is not None else without
    return _ASK[(language, key)].format(
        lines=_lines(a.po_line_no, language),
        po=a.po_value,
        conf=a.confirmed_value,
        latest=latest,
        qty=fmt_num(a.partial_qty) if a.partial_qty is not None else "",
        by=by,
    )


def render(plan: ReplyPlan, language: Language) -> tuple[str, str]:
    """(subject, body) of the reply in `language`. Raises on a plan with nothing to ask."""
    if not plan.replyable or not plan.asks:
        raise ValueError("nothing to reply")
    has_po = bool(plan.po_number) and all(a.ask != "which_order" for a in plan.asks)
    shown = plan.asks[:MAX_ASKS]
    asks = [sentence(a, language) for a in shown]
    if len(plan.asks) > MAX_ASKS:
        asks.append(_MORE[language])
    waiting = any(a.ask != "accept" for a in plan.asks)
    body = (
        _GREETING[language]
        + _THANKS[(language, has_po)].format(po=plan.po_number)
        + "\n".join(asks)
        + "\n"
        + _CLOSING[(language, waiting)]
    )
    return _SUBJECT[(language, has_po)].format(po=plan.po_number), body
