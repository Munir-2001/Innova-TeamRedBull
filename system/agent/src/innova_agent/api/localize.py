"""Display text, in Italian and English, for the English strings the agent writes (#12).

Presentation only. The engine's machine fields (`proposal.reason`, `proposal.trace`,
`predicted.top_reasons`, the demo case `label`) stay byte-identical in the API; these helpers
add a parallel `{it, en}` text next to them. Each string comes from a small set of templates
(`reference.impact` for the reason, `tools.propose_action` for the trace): a known template is
re-said from its numbers, with correct plurals; an unknown string passes through unchanged in
both languages, so nothing is ever hidden.
"""

import re
from collections.abc import Callable
from datetime import date

from pydantic import BaseModel, ConfigDict

from innova_agent.exports.labels import Lang, number, value
from innova_agent.pipeline.models import DayItem
from innova_agent.tools.models import ImpactLink
from steps.s09_proposal.proposal import ACCEPT_REASON, ACCEPT_STOCK_REASON, CHASE_REASON

LANGS: tuple[Lang, ...] = ("it", "en")


class Localized(BaseModel):
    """One display text per UI language."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    it: str
    en: str


def _both(say: Callable[[Lang], str]) -> Localized:
    return Localized(it=say("it"), en=say("en"))


def _same(text: str) -> Localized:
    return Localized(it=text, en=text)


def plural(n: int, lang: Lang, forms: dict[Lang, tuple[str, str]]) -> str:
    """`1 riga` / `2 righe`: the one form for exactly 1 (both languages), else the other."""
    one, other = forms[lang]
    return f"{n} {one if n == 1 else other}"


CUSTOMER_LINES: dict[Lang, tuple[str, str]] = {
    "it": ("riga cliente", "righe cliente"),
    "en": ("customer line", "customer lines"),
}
DEMANDS: dict[Lang, tuple[str, str]] = {
    "it": ("fabbisogno", "fabbisogni"),
    "en": ("demand", "demands"),
}
NEEDS: dict[Lang, tuple[str, str]] = {"it": ("fabbisogno", "fabbisogni"), "en": ("need", "needs")}


def _day(iso: str) -> str:
    return date.fromisoformat(iso).strftime("%d/%m/%Y")


def _arrow(lang: Lang, urgency: str) -> str:
    return f"→ {value(urgency, lang)}"


# ---------------------------------------------------------------- proposal reason
_NO_DEMAND = re.compile(r"No open demand for this item in the next (\d+) days\.")
_PARTIAL = re.compile(
    r"(\d+) needs before the new date; a partial delivery of (\S+) by (\d{4}-\d{2}-\d{2}) "
    r"would protect them\."
)
_LATE_LINES = re.compile(r"(\d+) customer lines would ship late\.")

_FIXED_REASONS: dict[str, Localized] = {
    ACCEPT_REASON: Localized(
        it="Verifica indipendente dalla giacenza: altre forniture coprono ogni fabbisogno "
        "prima della nuova data.",
        en="Stock-independent check: other supply covers every need before the new date.",
    ),
    ACCEPT_STOCK_REASON: Localized(
        it="La giacenza (nostra stima) e le altre forniture coprono ogni fabbisogno prima "
        "della nuova data.",
        en="Stock on hand (our estimate) and other supply cover every need before the new date.",
    ),
    CHASE_REASON: Localized(
        it="La produzione slitterebbe, ma le date cliente reggono.",
        en="Production would be delayed, but customer dates still hold.",
    ),
}


def reason_text(reason: str) -> Localized:
    """The proposal's reason (reference engine templates) in both languages."""
    if reason in _FIXED_REASONS:
        return _FIXED_REASONS[reason]
    if m := _NO_DEMAND.fullmatch(reason):
        days = int(m[1])
        return Localized(
            it=f"Nessun fabbisogno aperto per questo articolo nei prossimi {days} giorni.",
            en=f"No open demand for this item in the next {days} days.",
        )
    if m := _PARTIAL.fullmatch(reason):
        n, qty, by = int(m[1]), float(m[2]), _day(m[3])

        def partial(lang: Lang) -> str:
            needs = plural(n, lang, NEEDS)
            q = number(qty, lang)
            if lang == "it":
                them = "lo proteggerebbe" if n == 1 else "li proteggerebbe"
                return (
                    f"{needs} prima della nuova data: una consegna parziale di {q} "
                    f"entro il {by} {them}."
                )
            them = "it" if n == 1 else "them"
            return (
                f"{needs} before the new date; a partial delivery of {q} by {by} "
                f"would protect {them}."
            )

        return _both(partial)
    if m := _LATE_LINES.fullmatch(reason):
        n = int(m[1])
        return Localized(
            it=f"{plural(n, 'it', CUSTOMER_LINES)} "
            f"{'andrebbe' if n == 1 else 'andrebbero'} in ritardo.",
            en=f"{plural(n, 'en', CUSTOMER_LINES)} would ship late.",
        )
    return _same(reason)


# ---------------------------------------------------------------- urgency / action trace
_T_LINES = re.compile(r"customer lines late: (\d+) -> High")
_T_PROD = re.compile(r"production hit, customers hold: (\d+) demands -> Medium")
_T_SUPPLIER = re.compile(r"supplier late share ([\d.]+) >= ([\d.]+) with (\d+) demands -> Medium")
_T_ACTION = re.compile(r"action from reference proposal: (\w+)")
_T_STOCK = re.compile(
    r"stock on hand: (\S+) \(our estimate, balance of (\d{4}-\d{2}-\d{2})\)"
    r"(?:; after overdue needs: (\S+))?"
)
_T_STOCK_NEGATIVE = re.compile(
    r"stock on hand: negative, counted as 0 \(our estimate, balance of (\d{4}-\d{2}-\d{2})\)"
)
_T_STOCK_UNKNOWN = re.compile(r"stock unknown: worst case \((unknown_\w+)\)")
_T_STOCK_BASIS = re.compile(r"stock basis: ([a-z_]+(?:,[a-z_]+)*)")

STOCK_BASIS: dict[str, Localized] = {
    "backfilled": Localized(
        it="nostra stima (retrodatata): saldo riportato indietro con i movimenti",
        en="our estimate (backfilled): the balance rolled back through the movements",
    ),
    "po_line_item": Localized(
        it="giacenza dell'articolo della riga d'ordine", en="stock of the PO line's item"
    ),
    "delayed_line_netted": Localized(
        it="tolta la quantità della riga ritardata, ricevuta in parte",
        en="the partly received delayed line's quantity taken out",
    ),
    "other_lines_dropped": Localized(
        it="escluse le altre righe ricevute in parte",
        en="other partly received lines left out of the supply",
    ),
}

STOCK_UNKNOWN_REASON: dict[str, Localized] = {
    "unknown_no_table": Localized(it="nessuna tabella giacenze", en="no stock table"),
    "unknown_before_anchor": Localized(
        it="prima del primo saldo disponibile", en="before the first stock balance"
    ),
    "unknown_stale": Localized(it="saldo troppo vecchio", en="the stock balance is too old"),
    "unknown_item_mismatch": Localized(
        it="l'articolo dell'email non è quello della riga d'ordine",
        en="the email's item is not the PO line's item",
    ),
    "unknown_other_warehouse": Localized(
        it="magazzino di consegna non considerato", en="delivery warehouse not counted"
    ),
    "unknown_overlap": Localized(
        it="una riga d'ordine dell'articolo è ricevuta in parte",
        en="a PO line of the item is partly received",
    ),
    "unknown_no_row": Localized(it="nessun saldo per l'articolo", en="no balance for the item"),
}

_FIXED_TRACE: dict[str, Localized] = {
    "no demand hit -> Low": Localized(
        it="nessun fabbisogno colpito → Bassa", en="no demand hit → Low"
    ),
    "no demand -> Low": Localized(it="nessun fabbisogno → Bassa", en="no demand → Low"),
    "stock unknown: worst case": Localized(
        it="giacenza sconosciuta: caso peggiore", en="stock unknown: worst case"
    ),
}


def _percent(share: float, lang: Lang) -> str:
    return f"{number(share * 100, lang, digits=0)}%"


def trace_text(line: str) -> Localized:
    """One `propose_action` trace line in both languages."""
    if line in _FIXED_TRACE:
        return _FIXED_TRACE[line]
    if m := _T_LINES.fullmatch(line):
        n = int(m[1])
        return _both(
            lambda lang: (
                f"{plural(n, lang, CUSTOMER_LINES)} "
                f"{'in ritardo' if lang == 'it' else 'late'} {_arrow(lang, 'High')}"
            )
        )
    if m := _T_PROD.fullmatch(line):
        n = int(m[1])
        return Localized(
            it=f"produzione colpita, clienti nei tempi: {plural(n, 'it', DEMANDS)} "
            f"{_arrow('it', 'Medium')}",
            en=f"production hit, customers hold: {plural(n, 'en', DEMANDS)} "
            f"{_arrow('en', 'Medium')}",
        )
    if m := _T_SUPPLIER.fullmatch(line):
        share, limit, n = float(m[1]), float(m[2]), int(m[3])
        return Localized(
            it=f"quota di ritardi del fornitore {_percent(share, 'it')} ≥ {_percent(limit, 'it')} "
            f"con {plural(n, 'it', DEMANDS)} {_arrow('it', 'Medium')}",
            en=f"supplier late share {_percent(share, 'en')} ≥ {_percent(limit, 'en')} "
            f"with {plural(n, 'en', DEMANDS)} {_arrow('en', 'Medium')}",
        )
    if m := _T_STOCK.fullmatch(line):
        qty, day, left = float(m[1]), _day(m[2]), m[3]

        def stock(lang: Lang) -> str:
            head = "giacenza" if lang == "it" else "stock on hand"
            label = "nostra stima, saldo del" if lang == "it" else "our estimate, balance of"
            text = f"{head}: {number(qty, lang)} ({label} {day})"
            if left is not None:
                after = "dopo i fabbisogni scaduti" if lang == "it" else "after overdue needs"
                text += f"; {after}: {number(float(left), lang)}"
            return text

        return _both(stock)
    if m := _T_STOCK_NEGATIVE.fullmatch(line):
        day = _day(m[1])
        return Localized(
            it=f"giacenza negativa: contata come 0 (nostra stima, saldo del {day})",
            en=f"stock on hand negative: counted as 0 (our estimate, balance of {day})",
        )
    if m := _T_STOCK_BASIS.fullmatch(line):
        parts = [STOCK_BASIS.get(flag, _same(flag)) for flag in m[1].split(",")]
        return Localized(
            it="base della giacenza: " + "; ".join(p.it for p in parts),
            en="stock basis: " + "; ".join(p.en for p in parts),
        )
    if m := _T_STOCK_UNKNOWN.fullmatch(line):
        why = STOCK_UNKNOWN_REASON.get(m[1], _same(m[1]))
        return Localized(
            it=f"giacenza sconosciuta: caso peggiore ({why.it})",
            en=f"stock unknown: worst case ({why.en})",
        )
    if m := _T_ACTION.fullmatch(line):
        action = m[1]
        return Localized(
            it=f"azione dalla proposta di riferimento: {value(action, 'it')}",
            en=f"action from the reference proposal: {value(action, 'en')}",
        )
    return _same(line)


# ---------------------------------------------------------------- risk model reasons
RISK_REASON: dict[str, Localized] = {
    # synthetic package
    "supplier_late_rate_180": Localized(
        it="ritardi del fornitore (180 g)", en="supplier late rate (180 d)"
    ),
    "lead_time_gap": Localized(it="scarto sul lead time", en="lead-time gap"),
    "item_late_history": Localized(it="ritardi passati dell'articolo", en="item late history"),
    "open_qty_share": Localized(it="quota di quantità aperta", en="open quantity share"),
    "order_age": Localized(it="età dell'ordine", en="order age"),
    "supplier_reslip_p80": Localized(
        it="ri-slittamento del fornitore (p80)", en="supplier re-slip (p80)"
    ),
    # nightly model features
    "supplier_group": Localized(it="gruppo fornitore", en="supplier group"),
    "qty": Localized(it="quantità", en="quantity"),
    "line_value": Localized(it="valore della riga", en="line value"),
    "lt_planned_days": Localized(it="lead time pianificato", en="planned lead time"),
    "order_month": Localized(it="mese dell'ordine", en="order month"),
    "days_since_order": Localized(it="giorni dall'ordine", en="days since order"),
    "days_to_promise": Localized(it="giorni alla data promessa", en="days to the promised date"),
    "lead_time_used": Localized(it="lead time usato", en="lead time used"),
    "frac_received_by_t": Localized(it="quota già ricevuta", en="share already received"),
    "n_receipts_by_t": Localized(it="ricevimenti finora", en="receipts so far"),
    "sup_n_all": Localized(it="righe del fornitore (storico)", en="supplier lines (all history)"),
    "sup_late_rate_all": Localized(
        it="ritardi del fornitore (storico)", en="supplier late rate (all history)"
    ),
    "sup_n_180": Localized(it="righe del fornitore (180 g)", en="supplier lines (180 d)"),
    "sup_late_rate_180": Localized(
        it="ritardi del fornitore (180 g)", en="supplier late rate (180 d)"
    ),
    "sup_mean_days_late_180": Localized(
        it="giorni medi di ritardo del fornitore (180 g)", en="supplier mean days late (180 d)"
    ),
    "sup_lt_gap_180": Localized(
        it="scarto lead time del fornitore (180 g)", en="supplier lead-time gap (180 d)"
    ),
    "supitem_n": Localized(it="righe fornitore-articolo", en="supplier-item lines"),
    "supitem_late_rate": Localized(it="ritardi fornitore-articolo", en="supplier-item late rate"),
    "supitem_usual_lt": Localized(
        it="lead time abituale fornitore-articolo", en="usual supplier-item lead time"
    ),
    "lt_asked_minus_usual": Localized(
        it="lead time chiesto meno l'abituale", en="lead time asked minus usual"
    ),
    "sup_open_lines": Localized(it="righe aperte del fornitore", en="supplier open lines"),
    "sup_open_overdue": Localized(it="righe scadute del fornitore", en="supplier overdue lines"),
}


def risk_reason_text(name: str) -> Localized:
    """A risk model feature name as words; an unknown name passes through."""
    return RISK_REASON.get(name, _same(name))


# ---------------------------------------------------------------- demo cases
_DEMO_FIXED: dict[str, Localized] = {
    "announced": Localized(
        it="Annunciato dal fornitore: la nuova data, il suo impatto e una bozza da controllare",
        en="Announced by the supplier: the new date, its impact and a draft to check",
    ),
    "predicted": Localized(
        it="Previsto in ritardo prima di ogni email (nostra stima)",
        en="Predicted late before any email (our estimate)",
    ),
    "accept": Localized(
        it="Nessun impatto rilevato: il ritardo non colpisce alcun fabbisogno (da monitorare)",
        en="No impact found: the delay hits no demand (keep monitoring)",
    ),
}


def demo_label_text(role: str, customer_lines_hit: int) -> Localized:
    """What a demo case shows (`demo.label`), in both languages."""
    if role in _DEMO_FIXED:
        return _DEMO_FIXED[role]
    n = customer_lines_hit
    return Localized(
        it=f"Alta: {plural(n, 'it', CUSTOMER_LINES)} in ritardo",
        en=f"High: {plural(n, 'en', CUSTOMER_LINES)} late",
    )


# ---------------------------------------------------------------- one-line reason (#12)
DAYS: dict[Lang, tuple[str, str]] = {"it": ("giorno", "giorni"), "en": ("day", "days")}
MINUS = "\u2212"


def worst_link(links: tuple[ImpactLink, ...]) -> ImpactLink | None:
    """The link the one-line reason speaks of: the most negative customer margin among the hit
    links; else (no customer late) the earliest hit need date; None when nothing is hit."""
    hit = [link for link in links if link.hit]
    late = [ln for ln in hit if ln.customer_slack is not None and ln.customer_slack < 0]
    if late:
        return min(late, key=lambda ln: (ln.customer_slack or 0, ln.need_date or date.max))
    dated = [ln for ln in hit if ln.need_date is not None]
    return min(dated, key=lambda ln: ln.need_date or date.max) if dated else None


def customer_code(link: ImpactLink) -> str | None:
    """Display code of the customer line: `R` + year + 8-digit number + ` /` + line."""
    if not (link.ca and link.cn and link.cr):
        return None
    n = f"{int(link.cn):08d}" if link.cn.isdigit() else link.cn
    return f"R{link.ca}{n} /{link.cr}"


def _signed(days: int) -> str:
    return f"{MINUS}{abs(days)}" if days < 0 else f"+{days}" if days > 0 else "0"


def _margin(link: ImpactLink, lang: Lang) -> str | None:
    if link.customer_slack is None:
        return None
    days = int(link.customer_slack)
    unit = DAYS[lang][0 if abs(days) == 1 else 1]
    text = (
        f"margine cliente {_signed(days)} {unit}"
        if lang == "it"
        else f"customer margin {_signed(days)} {unit}"
    )
    if link.t2_days > 0:
        text += (
            f" (spedizione {link.t2_days} gg inclusa)"
            if lang == "it"
            else f" (incl. {link.t2_days} d to ship)"
        )
    return text


def _needed_by(link: ImpactLink, lang: Lang) -> str:
    need = _day(link.need_date.isoformat()) if link.need_date else "?"
    if link.demand_source == "as_built" and link.prod_code:
        if lang == "it":
            return f"Serve all'ordine di produzione {link.prod_code} il {need}"
        return f"Needed by production order {link.prod_code} on {need}"
    line = customer_code(link)
    if line:
        if lang == "it":
            return f"Serve alla riga cliente {line} (da distinta) il {need}"
        return f"Needed for customer line {line} (from the BOM) on {need}"
    return f"Serve il {need}" if lang == "it" else f"Needed on {need}"


def reason_line(item: DayItem) -> Localized | None:
    """The proposal's one-line reason (presentation only, never the engine's `reason`): who needs
    the item and when, when it arrives (the last announced part), and the customer margin
    including T2. None when no demand is hit."""
    arrives = max((p.on for p in item.arrival.arrivals), default=None)
    return reason_line_of(item.impact.links, arrives)


def reason_line_of(links: tuple[ImpactLink, ...], arrives: date | None) -> Localized | None:
    """`reason_line` from the links and the arrival date (see there)."""
    link = worst_link(links)
    if link is None:
        return None

    def say(lang: Lang) -> str:
        parts = [_needed_by(link, lang)]
        if arrives is not None:
            day_ = _day(arrives.isoformat())
            parts.append(f"arriva il {day_}" if lang == "it" else f"arrives {day_}")
        margin = _margin(link, lang)
        if margin is not None:
            parts.append(margin)
        return ", ".join(parts) + "."

    return _both(say)


# ---------------------------------------------------------------- one event
class EventText(BaseModel):
    """Display text of an event detail, next to (never instead of) the machine fields."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    reason: Localized
    reason_line: Localized | None = None
    trace: tuple[Localized, ...]
    top_reasons: tuple[Localized, ...] | None


def event_text(item: DayItem) -> EventText:
    return EventText(
        reason=reason_text(item.proposal.reason),
        reason_line=reason_line(item),
        trace=tuple(trace_text(line) for line in item.proposal.trace),
        top_reasons=(
            tuple(risk_reason_text(r) for r in item.predicted.top_reasons)
            if item.predicted
            else None
        ),
    )
