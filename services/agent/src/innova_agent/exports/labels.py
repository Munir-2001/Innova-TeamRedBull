"""Labels and formats of the exports, per language: Italian (`1.234,5`, `;` in CSV) or English
(`1,234.5`, `,` in CSV); dates dd/mm/yyyy in both, as in the web app. Machine values (urgency,
proposal, source, planner action) get the same labels as the UI; an unknown value passes through.
"""

from datetime import date, datetime
from typing import Literal
from zoneinfo import ZoneInfo

Lang = Literal["it", "en"]
ROME = ZoneInfo("Europe/Rome")

TEXT: dict[str, dict[Lang, str]] = {
    "rank": {"it": "Pos.", "en": "Rank"},
    "source": {"it": "Origine", "en": "Source"},
    "urgency": {"it": "Urgenza", "en": "Urgency"},
    "po_line": {"it": "Riga OdA", "en": "PO line"},
    "item": {"it": "Articolo", "en": "Item"},
    "supplier": {"it": "Conto fornitore", "en": "Supplier account"},
    "delay": {"it": "Ritardo o arrivo stimato", "en": "Delay or estimated arrival"},
    "customer_lines": {"it": "Righe cliente in ritardo", "en": "Customer lines late"},
    "worst_margin": {"it": "Margine peggiore", "en": "Worst margin"},
    "proposal": {"it": "Proposta", "en": "Proposal"},
    "priority": {"it": "Priorità", "en": "Priority"},
    "decision": {"it": "Decisione", "en": "Planner decision"},
    "event_key": {"it": "Evento", "en": "Event key"},
    "as_of": {"it": "Data (as_of)", "en": "As of"},
    "planner_action": {"it": "Azione", "en": "Planner action"},
    "reason": {"it": "Motivo", "en": "Reason"},
    "actor": {"it": "Utente", "en": "Actor"},
    "time": {"it": "Ora", "en": "Time"},
    "estimate": {"it": "nostra stima", "en": "our estimate"},
    "no_customer_late": {"it": "nessun cliente in ritardo", "en": "no customer late"},
    "today_title": {"it": "Oggi — {day}", "en": "Today — {day}"},
    "today_filters": {
        "it": "Modalità di arrivo: {mode} · Origine: {source} · {n} elementi",
        "en": "Arrival mode: {mode} · Source: {source} · {n} items",
    },
    "today_note": {
        "it": "Le righe previste, le date di arrivo stimate e i ritardi aggiunti sono nostre "
        "stime, non date del fornitore né dell'MRP.",
        "en": "Predicted lines, estimated arrivals and added slips are our estimates, not "
        "supplier or MRP dates.",
    },
    "decisions_title": {"it": "Registro decisioni", "en": "Decision log"},
    "decisions_range": {
        "it": "Dal {start} al {end} · {n} decisioni",
        "en": "From {start} to {end} · {n} decisions",
    },
    "decisions_note": {
        "it": "Dal log di audit (sola lettura). Gli eventi previsti sono nostre stime.",
        "en": "From the audit log (read-only). Predicted events are our estimates.",
    },
    "footer": {
        "it": "Innova · creato il {at} · pagina {page}",
        "en": "Innova · made {at} · page {page}",
    },
    "empty": {"it": "Nessuna riga.", "en": "No rows."},
    "suppliers_title": {"it": "KPI fornitori — {day}", "en": "Supplier KPIs — {day}"},
    "supplier_group": {"it": "Gruppo fornitore", "en": "Supplier group"},
    "open_lines": {"it": "Righe aperte", "en": "Open lines"},
    "at_risk": {"it": "Righe a rischio", "en": "Lines at risk"},
    "received_lines": {"it": "Righe ricevute", "en": "Received lines"},
    "late_rate": {"it": "Tasso di ritardo", "en": "Late rate"},
    "median_reply_wd": {
        "it": "Risposta mediana (gg lavorativi)",
        "en": "Median reply (working days)",
    },
    "confirmation_lag_wd": {
        "it": "Ritardo di conferma (gg lavorativi)",
        "en": "Confirmation lag (working days)",
    },
    "warning_lead_wd": {"it": "Preavviso (gg lavorativi)", "en": "Warning lead (working days)"},
    "revised_promise_reliability": {
        "it": "Affidabilità delle nuove promesse",
        "en": "Revised-promise reliability",
    },
    "customer_deliveries_affected": {
        "it": "Consegne clienti coinvolte",
        "en": "Customer deliveries affected",
    },
}

VALUE: dict[str, dict[Lang, str]] = {
    "High": {"it": "Alta", "en": "High"},
    "Medium": {"it": "Media", "en": "Medium"},
    "Low": {"it": "Bassa", "en": "Low"},
    "accept": {"it": "accetta", "en": "accept"},
    "ask_partial": {"it": "chiedi parziale", "en": "ask partial"},
    "chase_and_reconfirm_customers": {"it": "sollecita + riconferma", "en": "chase + reconfirm"},
    "chase": {"it": "sollecita", "en": "chase"},
    "announced": {"it": "Annunciato", "en": "Announced"},
    "predicted": {"it": "Previsto", "en": "Predicted"},
    "with_slip": {"it": "Con slittamento", "en": "With slip"},
    "all": {"it": "Tutti", "en": "All"},
    "planner_accept": {"it": "Accetta", "en": "Accept"},
    "planner_edit": {"it": "Modifica", "en": "Edit"},
    "planner_reject": {"it": "Rifiuta", "en": "Reject"},
}
MODE_LABEL: dict[str, dict[Lang, str]] = {
    "announced": {"it": "Annunciata", "en": "Announced"},
    "with_slip": {"it": "Con slittamento", "en": "With slip"},
}
UNIT_DAYS: dict[Lang, str] = {"it": "g", "en": "d"}


def text(key: str, lang: Lang, **values: object) -> str:
    return TEXT[key][lang].format(**values)


def value(raw: str, lang: Lang) -> str:
    """The UI label of a machine value; unknown values pass through unchanged."""
    return VALUE[raw][lang] if raw in VALUE else raw


def planner_action(raw: str, lang: Lang) -> str:
    return value(f"planner_{raw}", lang) if f"planner_{raw}" in VALUE else raw


def number(x: float, lang: Lang, digits: int = 2, fixed: bool = False) -> str:
    """`1234.5` -> `1.234,5` (it) / `1,234.5` (en); `fixed` keeps `digits` decimals."""
    out = f"{x:,.{digits}f}"
    if not fixed and "." in out:
        out = out.rstrip("0").rstrip(".")
    if out in ("-0", ""):
        out = "0"
    if lang == "it":
        out = out.replace(",", "\x00").replace(".", ",").replace("\x00", ".")
    return out


def signed_days(days: float, lang: Lang) -> str:
    """`+15 g` / `−3 d`; zero has no sign."""
    if days == 0:
        return f"0 {UNIT_DAYS[lang]}"
    sign = "+" if days > 0 else "−"
    return f"{sign}{number(abs(days), lang, digits=1)} {UNIT_DAYS[lang]}"


def day(d: date | None) -> str:
    return d.strftime("%d/%m/%Y") if d is not None else ""


def moment(at: datetime) -> str:
    """A timestamp in Italian time: `30/06/2025 14:05`."""
    local = at.astimezone(ROME) if at.tzinfo else at.replace(tzinfo=ROME)
    return local.strftime("%d/%m/%Y %H:%M")
