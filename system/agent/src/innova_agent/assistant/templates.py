"""Answer templates in English and Italian. Every number they write is a tool output, formatted
with `text.fmt_num` (dates ISO), so the numbers check passes by construction. The engine's
`reason` and `trace` lines are quoted as the engine wrote them (English)."""

from dataclasses import dataclass
from datetime import date

from innova_agent.assistant.router import Language
from innova_agent.tools.models import ArrivalPart, ImpactSummary, Proposal, Urgency
from steps.shared.display import fmt_num

ACTION_LABEL: dict[Language, dict[Proposal, str]] = {
    "en": {
        "accept": "keep monitoring (no impact found) and ask for the date in writing",
        "ask_partial": "ask for a partial delivery",
        "chase_and_reconfirm_customers": "chase the supplier and reconfirm customers",
        "chase": "chase the supplier",
    },
    "it": {
        "accept": "monitorare (nessun impatto rilevato) e chiedere conferma scritta della data",
        "ask_partial": "chiedere una consegna parziale",
        "chase_and_reconfirm_customers": "sollecitare il fornitore e riconfermare i clienti",
        "chase": "sollecitare il fornitore",
    },
}
URGENCY_LABEL: dict[Language, dict[Urgency, str]] = {
    "en": {"High": "High", "Medium": "Medium", "Low": "Low"},
    "it": {"High": "alta (High)", "Medium": "media (Medium)", "Low": "bassa (Low)"},
}


def margin(worst: float | None, lang: Language) -> str:
    if worst is None:
        return "none" if lang == "en" else "nessuno"
    return f"{fmt_num(worst)} {'days' if lang == 'en' else 'giorni'}"


def parts_text(parts: tuple[ArrivalPart, ...], lang: Language) -> str:
    on, joiner = (" on ", " and ") if lang == "en" else (" il ", " e ")
    return joiner.join(f"{fmt_num(p.qty)}{on}{p.on.isoformat()}" for p in parts)


# ---- why ---------------------------------------------------------------------------------------
def why(
    lang: Language,
    urgency: Urgency,
    action: Proposal,
    reason: str,
    trace: tuple[str, ...],
    s: ImpactSummary,
    priority: float,
) -> str:
    rules = "\n".join(f"- {t}" for t in trace)
    if lang == "it":
        return (
            f"Urgenza {URGENCY_LABEL[lang][urgency]}, azione proposta: "
            f"{ACTION_LABEL[lang][action]}.\n"
            f"Motivo (motore): {reason}\n"
            f"Regole applicate:\n{rules}\n"
            f"Numeri chiave: righe cliente in ritardo {s.customer_lines_hit}, margine peggiore "
            f"{margin(s.worst_slack, lang)}, ritardo massimo {s.max_delay_days} giorni, "
            f"priorità {fmt_num(priority)}."
        )
    return (
        f"Urgency {URGENCY_LABEL[lang][urgency]}, proposed action: {ACTION_LABEL[lang][action]}.\n"
        f"Reason (engine): {reason}\n"
        f"Rules that fired:\n{rules}\n"
        f"Key numbers: customer lines late {s.customer_lines_hit}, worst margin "
        f"{margin(s.worst_slack, lang)}, max delay {s.max_delay_days} days, "
        f"priority {fmt_num(priority)}."
    )


# ---- what if -----------------------------------------------------------------------------------
@dataclass(frozen=True)
class Outcome:
    arrivals: tuple[ArrivalPart, ...]
    summary: ImpactSummary
    action: Proposal
    urgency: Urgency


def _outcome(o: Outcome, lang: Language) -> str:
    s = o.summary
    if lang == "it":
        return (
            f"{s.demands_hit} fabbisogni colpiti, righe cliente in ritardo {s.customer_lines_hit}, "
            f"margine peggiore {margin(s.worst_slack, lang)}, azione: "
            f"{ACTION_LABEL[lang][o.action]}, urgenza {URGENCY_LABEL[lang][o.urgency]}."
        )
    return (
        f"{s.demands_hit} demands hit, {s.customer_lines_hit} customer lines late, worst margin "
        f"{margin(s.worst_slack, lang)}, action: {ACTION_LABEL[lang][o.action]}, "
        f"urgency {URGENCY_LABEL[lang][o.urgency]}."
    )


def what_if(lang: Language, before: Outcome, after: Outcome) -> str:
    if lang == "it":
        return (
            f"Se arriva {parts_text(after.arrivals, lang)} (date di arrivo prese così come date; "
            f"nostra stima):\n"
            f"Ora ({parts_text(before.arrivals, lang)}): {_outcome(before, lang)}\n"
            f"Dopo: {_outcome(after, lang)}"
        )
    return (
        f"What if {parts_text(after.arrivals, lang)} (arrival dates taken as given; our "
        f"estimate):\n"
        f"Now ({parts_text(before.arrivals, lang)}): {_outcome(before, lang)}\n"
        f"After: {_outcome(after, lang)}"
    )


def ask_for_date(lang: Language) -> str:
    if lang == "it":
        return (
            "Per una simulazione serve una data di arrivo: per esempio una data ISO, una data "
            "giorno/mese/anno, un giorno con il mese o un giorno della settimana. Facoltativo: "
            "metà, una percentuale o un numero di pezzi."
        )
    return (
        "A what-if needs an arrival date: an ISO date, a day/month/year date, a day and month, "
        "or a weekday. Optional: half, a percentage or a number of pieces."
    )


# ---- which customers ---------------------------------------------------------------------------
@dataclass(frozen=True)
class LateLine:
    customer: str | None
    line: str
    due: date | None
    slack: float


def customers(
    lang: Language, as_of: date, total: int, shown: tuple[LateLine, ...], more: int
) -> str:
    if total == 0:
        if lang == "it":
            return f"Nessuna riga cliente in ritardo per questo ritardo (impatto al {as_of})."
        return f"No customer line is late for this delay (impact as of {as_of})."
    word = (
        ("customer", "line", "due", "slack", "days")
        if lang == "en"
        else (
            "cliente",
            "riga",
            "consegna",
            "margine",
            "giorni",
        )
    )
    rows = "\n".join(
        f"- {word[0]} {r.customer or '—'}, {word[1]} {r.line}, {word[2]} "
        f"{r.due.isoformat() if r.due else '—'}, {word[3]} {fmt_num(r.slack)} {word[4]}"
        for r in shown
    )
    if lang == "it":
        head = f"Righe cliente in ritardo: {total} (impatto al {as_of}), dalla più in ritardo:"
        tail = f"\n... e altre {more}." if more else ""
    else:
        head = f"Customer lines late: {total} (impact as of {as_of}), most late first:"
        tail = f"\n... and {more} more." if more else ""
    return f"{head}\n{rows}{tail}"


# ---- unknown / tool refusal --------------------------------------------------------------------
def help_text(lang: Language) -> str:
    if lang == "it":
        return (
            "Posso rispondere a tre domande su questo ritardo: perché ha questa urgenza, cosa "
            "succede se arriva in un'altra data (con una data e, se vuoi, metà, una percentuale o "
            "dei pezzi) e quali clienti sono in ritardo."
        )
    return (
        "I can answer three questions about this delay: why it has this urgency, what happens if "
        "it arrives on another date (give a date and, optionally, half, a percentage or a number "
        "of pieces), and which customers are late."
    )


def tool_refused(lang: Language, tool: str, error: str) -> str:
    if lang == "it":
        return f"Lo strumento {tool} non ha potuto rispondere ({error}). Nessun numero mostrato."
    return f"The {tool} tool could not answer ({error}). No numbers are shown."
