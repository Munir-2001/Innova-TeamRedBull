# Step 9 · Proposal: the reply plan of one order confirmation: what to ask the supplier, the
#   facts with their numbers, the urgency, and one "why" line per rule that fired.
# Input -> output: a stored confirmation check (differences, lower prices) + the engine's answer
#   per late PO line -> ReplyPlan.
# Called by: innova_agent/api/confirmations.py (the suggested reply), the draft templates.
"""The suggested reply to a supplier's order confirmation, decided in plain code.

The check (`s03_po_line/confirmation_check.py`) says WHAT differs from the PO; this plan says
what to ASK, using what the engine says the difference means. Rules, one `Why` line each:
- not compared because the order could not be told (`po_ref_unclear`, `po_ambiguous`,
  `po_other_supplier`) or the PO was not found -> `which_order`;
- a confirmed date later than the line's original date: the engine ran on the PO line arriving
  on the confirmed date (as of the email day; `DateImpact`). Its proposal decides the ask:
  `accept` (no demand needs it earlier) -> `accept` the date; `ask_partial` on a one-line
  difference -> `partial_by_date` (quantity and date of the engine); `chase`,
  `chase_and_reconfirm_customers` (or `ask_partial` over several lines) ->
  `keep_original_date`, with our latest date when the engine has one. No engine answer for a
  line (not open, not found) -> `keep_original_date`, impact unknown;
- quantity different -> `correct_quantity` (ask for the ordered quantity). The shortfall is
  stated, not run through the engine (see decisions.md, 27 Nov 2026);
- price higher -> `correct_price` (to the PO price); price LOWER -> a note only, no ask (the
  PO price is probably wrong in the ERP);
- wrong item, a line not on the PO, a PO line not confirmed -> `check_lines`.

Nothing to reply on a matched confirmation, or one not compared for another reason (the
reading is unusable: the planner checks the PDF). Urgency: the engine's for the dates (High =
a customer line is late), Medium for any other ask or an unknown impact, Low for accept only.

The asks carry only what the supplier may read (order, lines, items, quantities, prices, dates
of the PO and the confirmation, the engine's partial quantity and date, our latest date); the
engine's counts and slack stay in `impacts` and the `why` lines, for the planner.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from steps.shared.display import fmt_num

Ask = Literal[
    "which_order",
    "check_lines",
    "correct_quantity",
    "correct_price",
    "partial_by_date",
    "keep_original_date",
    "accept",
]
ASK_ORDER: tuple[Ask, ...] = (
    "which_order",
    "check_lines",
    "correct_quantity",
    "correct_price",
    "partial_by_date",
    "keep_original_date",
    "accept",
)
"""Display and reply order: what blocks the order first, the dates last."""

Urgency = Literal["High", "Medium", "Low"]
_URGENCY_RANK: dict[str, int] = {"Low": 0, "Medium": 1, "High": 2}

WHICH_ORDER_REASONS = frozenset({"po_ref_unclear", "po_ambiguous", "po_other_supplier"})
"""`to_check` reasons the supplier can settle by naming the order."""

NOT_REPLYABLE_MATCHED = "matched"
NOT_REPLYABLE_UNREAD = "not_compared"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DateImpact(_Strict):
    """The engine on one PO line arriving on the confirmed date, as of the email day (our
    estimate, announced mode, the app's engine settings)."""

    line_no: int
    action: str = Field(description="the engine's proposal: accept | chase | ask_partial | ...")
    urgency: Urgency
    prod_orders_hit: int
    customer_lines_hit: int
    worst_slack: float | None
    partial_qty: float | None
    partial_by: date | None
    latest_by: date | None = Field(
        description="the earliest need date of a hit level-1 demand, after the email day and "
        "before the confirmed date (step 9's requested date); null = none"
    )


class AskItem(_Strict):
    ask: Ask
    kind: str = Field(description="the check's mismatch kind; empty = the order was not told")
    po_line_no: tuple[int, ...]
    po_value: str = Field(description="the PO's value as the check printed it")
    confirmed_value: str = Field(description="the confirmation's value as the check printed it")
    partial_qty: float | None = None
    partial_by: date | None = None
    latest_by: date | None = None


class Why(_Strict):
    rule: str
    it: str
    en: str


class ReplyPlan(_Strict):
    id: str
    po_number: str | None
    replyable: bool
    not_replyable: str | None = Field(description="matched | not_compared; null = replyable")
    asks: tuple[AskItem, ...]
    urgency: Urgency
    why: tuple[Why, ...]
    impacts: tuple[DateImpact, ...] = Field(description="the engine per late PO line (planner)")


@dataclass(frozen=True)
class LowerPrice:
    """A confirmed price lower than the PO's (a note of the check, no mismatch)."""

    po_line_no: tuple[int, ...]
    po_value: str
    confirmed_value: str


@dataclass(frozen=True)
class ConfirmationFacts:
    """What the plan reads of one stored check (`api/confirmations.py` builds it)."""

    id: str
    section: str  # mismatched | to_check | matched
    reason: str | None
    po_number: str | None
    mismatches: Sequence[Mapping[str, Any]]  # the stored result's mismatches
    lower_prices: Sequence[LowerPrice] = ()


def _lines(nos: Sequence[int]) -> str:
    return ", ".join(str(n) for n in nos)


def _tag(nos: Sequence[int]) -> tuple[str, str]:
    """("Riga 1" / "Righe 1, 2", "Line 1" / "Lines 1, 2"); the whole order without lines."""
    if not nos:
        return "Ordine", "Order"
    if len(nos) == 1:
        return f"Riga {nos[0]}", f"Line {nos[0]}"
    return f"Righe {_lines(nos)}", f"Lines {_lines(nos)}"


def _qty(text: str) -> float | None:
    """A quantity as the check prints it (`fmt_qty`: `1,000` or `1,000.500`)."""
    try:
        return float(text.replace(",", ""))
    except ValueError:
        return None


def _date(text: str) -> date | None:
    """A date as the check prints it (dd/mm/yyyy)."""
    try:
        day, month, year = (int(p) for p in text.split("/"))
        return date(year, month, day)
    except ValueError:
        return None


def _engine_why(nos: Sequence[int], found: Sequence[DateImpact], ask: Ask) -> Why:
    it_l, en_l = _tag(nos)
    if not found:
        return Why(
            rule="date_impact_unknown",
            it=f"{it_l}: impatto non calcolabile (riga non aperta o non trovata); "
            "si chiede di mantenere la data dell'ordine.",
            en=f"{en_l}: impact unknown (line not open or not found); ask to keep the order date.",
        )
    prod = sum(i.prod_orders_hit for i in found)
    cust = sum(i.customer_lines_hit for i in found)
    slacks = [i.worst_slack for i in found if i.worst_slack is not None]
    slack_it = f", margine peggiore {fmt_num(min(slacks))} giorni" if slacks else ""
    slack_en = f", worst slack {fmt_num(min(slacks))} days" if slacks else ""
    if ask == "accept":
        return Why(
            rule="date_accept",
            it=f"{it_l}: nessuna domanda colpita prima della data confermata (nostra "
            "stima); nessun impatto rilevato, si chiede conferma scritta.",
            en=f"{en_l}: no demand is hit before the confirmed date (our estimate); "
            "no impact found, ask for it in writing.",
        )
    rule = "date_partial" if ask == "partial_by_date" else "date_keep"
    ask_it = "consegna parziale" if ask == "partial_by_date" else "mantenere la data"
    ask_en = "partial delivery" if ask == "partial_by_date" else "keep the order date"
    return Why(
        rule=rule,
        it=f"{it_l}: {prod} ordini di produzione colpiti, {cust} righe cliente in "
        f"ritardo{slack_it} (nostra stima); si chiede {ask_it}.",
        en=f"{en_l}: {prod} production orders hit, {cust} customer lines late{slack_en} "
        f"(our estimate); ask for {ask_en}.",
    )


def _date_ask(m: Mapping[str, Any], impacts: Mapping[int, DateImpact]) -> tuple[AskItem, Why]:
    nos = tuple(int(n) for n in m.get("po_line_no") or ())
    found = [impacts[n] for n in nos if n in impacts]
    po_value = str(m.get("po_value") or "")
    base: dict[str, Any] = {
        "kind": "date",
        "po_line_no": nos,
        "po_value": po_value,
        "confirmed_value": str(m.get("confirmed_value") or ""),
    }
    if found and len(found) == len(nos) and all(i.action == "accept" for i in found):
        return AskItem(ask="accept", **base), _engine_why(nos, found, "accept")
    if len(nos) == 1 and len(found) == 1 and found[0].action == "ask_partial":
        hit = found[0]
        item = AskItem(
            ask="partial_by_date", partial_qty=hit.partial_qty, partial_by=hit.partial_by, **base
        )
        return item, _engine_why(nos, found, "partial_by_date")
    latest = [i.latest_by for i in found if i.latest_by is not None]
    original = _date(po_value)
    first = min(latest, default=None)
    item = AskItem(
        ask="keep_original_date",
        latest_by=first if first is not None and first != original else None,
        **base,
    )
    return item, _engine_why(nos, found, "keep_original_date")


def _other_ask(m: Mapping[str, Any]) -> tuple[AskItem, Why] | None:
    kind = str(m.get("kind") or "")
    nos = tuple(int(n) for n in m.get("po_line_no") or ())
    po, conf = str(m.get("po_value") or ""), str(m.get("confirmed_value") or "")
    it_l, en_l = _tag(nos)
    item = {"kind": kind, "po_line_no": nos, "po_value": po, "confirmed_value": conf}
    if kind == "po_not_found":
        return AskItem(ask="which_order", **item), Why(
            rule="po_not_found",
            it="Ordine non trovato: si chiede a quale nostro ordine si riferisce.",
            en="Order not found: ask which of our orders it refers to.",
        )
    if kind == "quantity":
        p, c = _qty(po), _qty(conf)
        short = p is not None and c is not None and c < p
        return AskItem(ask="correct_quantity", **item), Why(
            rule="qty_short" if short else "qty_different",
            it=f"{it_l}: quantità ordinata {po}, confermata {conf}; si chiede la "
            "quantità ordinata.",
            en=f"{en_l}: ordered {po}, confirmed {conf}; ask for the ordered quantity.",
        )
    if kind == "price":
        return AskItem(ask="correct_price", **item), Why(
            rule="price_higher",
            it=f"{it_l}: prezzo confermato {conf} sopra il prezzo dell'ordine {po}; si "
            "chiede di correggerlo.",
            en=f"{en_l}: confirmed price {conf} above the order price {po}; ask to correct it.",
        )
    if kind in ("wrong_item", "extra_line", "missing_line"):
        return AskItem(ask="check_lines", **item), Why(
            rule=kind,
            it=f"{it_l}: articolo o riga diversa dall'ordine; si chiede di verificare.",
            en=f"{en_l}: item or line differs from the order; ask to check.",
        )
    return None


def _lower_price_why(lower: LowerPrice) -> Why:
    it_l, en_l = _tag(lower.po_line_no)
    return Why(
        rule="price_lower",
        it=f"{it_l}: prezzo confermato {lower.confirmed_value} sotto il prezzo "
        f"dell'ordine {lower.po_value}: solo una nota (correggere l'ordine nell'ERP), nessuna "
        "richiesta.",
        en=f"{en_l}: confirmed price {lower.confirmed_value} below the order price "
        f"{lower.po_value}: a note only (correct the PO in the ERP), nothing to ask.",
    )


def _urgency(asks: Sequence[AskItem], impacts: Sequence[DateImpact]) -> Urgency:
    levels: list[Urgency] = ["Low"]
    for a in asks:
        if a.ask == "accept":
            continue
        levels.append("Medium")
        if a.ask in ("keep_original_date", "partial_by_date"):
            levels.extend(i.urgency for i in impacts if i.line_no in a.po_line_no)
    return max(levels, key=_URGENCY_RANK.__getitem__)


def build_plan(facts: ConfirmationFacts, impacts: Mapping[int, DateImpact]) -> ReplyPlan:
    """The reply plan of one confirmation (see the module doc). `impacts`: the engine's answer
    per PO line number of a late date (missing = the engine did not run for it)."""
    used = tuple(sorted(impacts.values(), key=lambda i: i.line_no))
    if facts.section == "matched" or (
        facts.section == "to_check" and facts.reason not in WHICH_ORDER_REASONS
    ):
        reason = NOT_REPLYABLE_MATCHED if facts.section == "matched" else NOT_REPLYABLE_UNREAD
        return ReplyPlan(
            id=facts.id,
            po_number=facts.po_number,
            replyable=False,
            not_replyable=reason,
            asks=(),
            urgency="Low",
            why=(),
            impacts=used,
        )
    pairs: list[tuple[AskItem, Why]] = []
    if facts.section == "to_check":
        pairs.append(
            (
                AskItem(ask="which_order", kind="", po_line_no=(), po_value="", confirmed_value=""),
                Why(
                    rule=str(facts.reason),
                    it="Ordine non identificabile con certezza: si chiede a quale nostro "
                    "ordine si riferisce.",
                    en="The order cannot be told for sure: ask which of our orders it refers to.",
                ),
            )
        )
    for m in facts.mismatches:
        found = _date_ask(m, impacts) if m.get("kind") == "date" else _other_ask(m)
        if found is not None:
            pairs.append(found)
    pairs.sort(key=lambda p: ASK_ORDER.index(p[0].ask))
    asks = tuple(a for a, _ in pairs)
    why = tuple(w for _, w in pairs) + tuple(_lower_price_why(lp) for lp in facts.lower_prices)
    return ReplyPlan(
        id=facts.id,
        po_number=facts.po_number,
        replyable=bool(asks),
        not_replyable=None if asks else NOT_REPLYABLE_UNREAD,
        asks=asks,
        urgency=_urgency(asks, used),
        why=why,
        impacts=used,
    )


def draft_facts(plan: ReplyPlan) -> dict[str, Any]:
    """What a reply may say: the order number and the asks (never the engine's counts or
    slack). The numbers check of the draft allows only the numbers in here."""
    return {
        "po_number": plan.po_number,
        "asks": [a.model_dump() for a in plan.asks],
    }


def lower_prices_of(checks: Sequence[Mapping[str, Any]]) -> tuple[LowerPrice, ...]:
    """The lower-price notes of a stored check result: unit-price checks with status `info`
    (`confirmation_check._check_price`). Their PO lines are read from the check's label."""
    out = []
    for c in checks:
        if c.get("field") != "Unit price" or c.get("status") != "info":
            continue
        label = str(c.get("po_line") or "")
        nos = tuple(int(n) for n in label.replace("+", " ").split() if n.isdigit())
        out.append(LowerPrice(nos, str(c.get("po_value") or ""), str(c.get("confirmed_value"))))
    return tuple(out)
