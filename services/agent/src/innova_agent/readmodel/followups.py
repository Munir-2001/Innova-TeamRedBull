"""Follow-up PREVIEW rules and templates (Phase 0.5).

Each trigger is a pure function of a `LineView` (spec §2). The tested trigger engine with
guards persisted in Postgres arrives in Phase 2; approvals in Phase 3. Templates are filled
only with facts from the data — nothing is invented, and the LLM never touches them here.
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date
from typing import Literal

from innova_agent.readmodel.config import RulesConfig
from innova_agent.readmodel.domain import NOT_WAITING_OUTBOUND, LineView
from innova_agent.workdays import add_working_days, working_days_between

Trigger = Literal[
    "no_confirmation",
    "promise_after_need",
    "no_reply",
    "need_date_near",
    "high_risk_confirmed",
    "overdue_no_news",
]
Language = Literal["it", "en"]
PRIORITY: tuple[Trigger, ...] = (
    "overdue_no_news",
    "promise_after_need",
    "no_reply",
    "no_confirmation",
    "need_date_near",
    "high_risk_confirmed",
)
NOT_CHASED_STATES = frozenset({"shipped", "received", "cancelled"})


Stage = Literal["first", "reminder_1", "reminder_2", "escalate_to_planner"]
LADDER: dict[int, Stage] = {1: "reminder_1", 2: "reminder_2"}
STAGE_LABEL: dict[Stage, str] = {
    "first": "",
    "reminder_1": "reminder 1",
    "reminder_2": "reminder 2",
    "escalate_to_planner": "escalate to planner",
}


@dataclass(frozen=True)
class Candidate:
    view: LineView
    trigger: Trigger
    label: str
    fired_on: date
    stage: Stage = "first"
    thread_id: str | None = None


def language_for(supplier_group: str) -> Language:
    """1901 = domestic -> Italian; foreign groups -> English (data dictionary §2)."""
    return "it" if supplier_group == "1901" else "en"


def _fired(view: LineView, day: date) -> date:
    return min(max(day, view.facts.d_order), view.as_of)


def _no_confirmation(view: LineView, cfg: RulesConfig) -> Candidate | None:
    waited = working_days_between(view.facts.d_order, view.as_of)
    if view.promise.date is not None or waited < cfg.no_confirmation_wd:
        return None
    fired = add_working_days(view.facts.d_order, cfg.no_confirmation_wd)
    label = f"No confirmation after {waited} wd"
    return Candidate(view, "no_confirmation", label, _fired(view, fired))


def _promise_after_need(view: LineView, cfg: RulesConfig) -> Candidate | None:
    if view.gap_wd is None or view.gap_wd <= 0 or view.promise.known_on is None:
        return None
    label = f"Promise {view.gap_wd} wd after need date"
    return Candidate(view, "promise_after_need", label, _fired(view, view.promise.known_on))


def _chasers_since_supplier(view: LineView) -> int:
    """Innova emails sent since the supplier last wrote (spec: reminder 1, 2, then escalate)."""
    count = 0
    for email in view.facts.emails:
        if email.sent_on > view.as_of:
            continue
        if email.direction == "supplier_to_innova":
            count = 0
        elif email.direction == "innova_to_supplier" and email.event not in NOT_WAITING_OUTBOUND:
            count += 1
    return count


def _no_reply(view: LineView, cfg: RulesConfig) -> Candidate | None:
    if view.thread_state != "waiting_on_supplier" or view.thread_since is None:
        return None
    waited = working_days_between(view.thread_since, view.as_of)
    if waited < cfg.no_reply_wd:
        return None
    stage = LADDER.get(_chasers_since_supplier(view), "escalate_to_planner")
    fired = add_working_days(view.thread_since, cfg.no_reply_wd)
    label = f"No reply for {waited} wd · {STAGE_LABEL[stage]}"
    return Candidate(view, "no_reply", label, _fired(view, fired), stage=stage)


def _need_date_near(view: LineView, cfg: RulesConfig) -> Candidate | None:
    if not 0 <= view.need_wd <= cfg.need_date_near_wd:
        return None
    fired = add_working_days(view.facts.need_date, -cfg.need_date_near_wd)
    label = f"Need date in {view.need_wd} wd, no shipping notice"
    return Candidate(view, "need_date_near", label, _fired(view, fired))


def _high_risk_confirmed(view: LineView, cfg: RulesConfig) -> Candidate | None:
    """Confirmed on or before the need date, yet the model score is high (spec trigger 5).
    The state is then `at_risk` (score) — the trigger keys on the promise, not the state."""
    score = view.risk_score
    confirmed_in_time = view.gap_wd is not None and view.gap_wd <= 0
    if not confirmed_in_time or score is None or score < cfg.high_risk_score:
        return None
    fired = view.promise.known_on or view.as_of
    label = f"High risk ({score}%) although confirmed"
    return Candidate(view, "high_risk_confirmed", label, _fired(view, fired))


def _overdue_no_news(view: LineView, cfg: RulesConfig) -> Candidate | None:
    if view.state != "overdue":
        return None
    last = max((e.sent_on for e in view.facts.emails if e.sent_on <= view.as_of), default=None)
    quiet_days = (view.as_of - last).days if last else (view.as_of - view.facts.d_order).days
    if quiet_days < cfg.overdue_no_news_days:
        return None
    target = view.promise.date or view.facts.need_date
    late_wd = working_days_between(target, view.as_of)
    label = f"Overdue {late_wd} wd, no news for {quiet_days} days"
    return Candidate(view, "overdue_no_news", label, _fired(view, add_working_days(target, 1)))


RULES: dict[Trigger, Callable[[LineView, RulesConfig], Candidate | None]] = {
    "overdue_no_news": _overdue_no_news,
    "promise_after_need": _promise_after_need,
    "no_reply": _no_reply,
    "no_confirmation": _no_confirmation,
    "need_date_near": _need_date_near,
    "high_risk_confirmed": _high_risk_confirmed,
}


def thread_of(view: LineView) -> str | None:
    """The thread the next follow-up belongs to: the line's latest email thread by as_of."""
    known = [e for e in view.facts.emails if e.sent_on <= view.as_of and e.thread_id]
    return known[-1].thread_id if known else None


def evaluate(view: LineView, cfg: RulesConfig) -> Candidate | None:
    """Highest-priority trigger for one line, after the per-line guards."""
    if view.state in NOT_CHASED_STATES or view.facts.supplier in cfg.do_not_chase:
        return None
    for trigger in PRIORITY:
        candidate = RULES[trigger](view, cfg)
        if candidate is not None:
            return replace(candidate, thread_id=thread_of(view))
    return None


def select(views: list[LineView], cfg: RulesConfig) -> list[Candidate]:
    """One candidate per line, at most `max_per_supplier_week` per supplier, most urgent first."""
    candidates = [c for v in views if (c := evaluate(v, cfg)) is not None]
    candidates.sort(
        key=lambda c: (PRIORITY.index(c.trigger), c.view.facts.need_date, c.view.facts.key)
    )
    per_supplier: dict[str, int] = {}
    selected = []
    for candidate in candidates:
        supplier = candidate.view.facts.supplier
        if per_supplier.get(supplier, 0) >= cfg.max_per_supplier_week:
            continue
        per_supplier[supplier] = per_supplier.get(supplier, 0) + 1
        selected.append(candidate)
    return selected


# -- templates ---------------------------------------------------------------------------
SUBJECT_TOPIC: dict[Trigger, tuple[str, str]] = {
    "no_confirmation": ("conferma d'ordine", "order confirmation"),
    "promise_after_need": ("richiesta anticipo", "request to expedite"),
    "no_reply": ("sollecito", "reminder"),
    "need_date_near": ("conferma spedizione", "shipping confirmation"),
    "high_risk_confirmed": ("verifica consegna", "delivery check"),
    "overdue_no_news": ("consegna in ritardo", "overdue delivery"),
}
ASK_IT: dict[Trigger, str] = {
    "no_confirmation": "non abbiamo ancora ricevuto la conferma d'ordine. Potete confermarci "
    "la data di consegna?",
    "promise_after_need": "la data che ci avete indicato ({promise}) è successiva al nostro "
    "fabbisogno. È possibile anticipare, anche con una consegna parziale?",
    "no_reply": "non abbiamo ricevuto risposta al nostro ultimo messaggio. Potete aggiornarci "
    "sulla consegna?",
    "need_date_near": "la data di fabbisogno si avvicina. Ci confermate la spedizione e ci "
    "inviate l'avviso con il DDT?",
    "high_risk_confirmed": "vi chiediamo una verifica: la consegna del {promise} è confermata?",
    "overdue_no_news": "la consegna risulta in ritardo e non abbiamo notizie. Potete "
    "indicarci la nuova data?",
}
ASK_EN: dict[Trigger, str] = {
    "no_confirmation": "we have not yet received your order confirmation. Could you confirm "
    "the delivery date?",
    "promise_after_need": "the date you indicated ({promise}) is later than our need date. "
    "Could you bring it forward, possibly with a partial shipment?",
    "no_reply": "we have not received a reply to our last message. Could you update us on the "
    "delivery?",
    "need_date_near": "our need date is approaching. Could you confirm shipment and send the "
    "shipping notice with the delivery note?",
    "high_risk_confirmed": "could you double-check that delivery on {promise} is confirmed?",
    "overdue_no_news": "the delivery is overdue and we have had no news. Could you give us "
    "the new date?",
}


def facts_of(view: LineView) -> dict[str, str | float | None]:
    f = view.facts
    promise = view.promise.date
    return {
        "po": f.display.split("·")[0],
        "line": f.r,
        "item": f.item,
        "qty": f.qty,
        "need_date": f.need_date.isoformat(),
        "last_promise": promise.isoformat() if promise else None,
    }


def _fmt(day: date | None, language: Language) -> str:
    if day is None:
        return "—"
    return day.strftime("%d/%m/%Y") if language == "it" else day.strftime("%d %b %Y")


def render(view: LineView, trigger: Trigger, language: Language) -> tuple[str, str]:
    """(subject, body) from the template; only data facts are interpolated."""
    f = view.facts
    po = f.display.split("·")[0]
    need = _fmt(f.need_date, language)
    promise = _fmt(view.promise.date, language)
    qty = f"{f.qty:g}"
    if language == "it":
        subject = f"Ordine {po} riga {f.r} – {SUBJECT_TOPIC[trigger][0]}"
        ask = ASK_IT[trigger].format(promise=promise)
        body = (
            f"Buongiorno,\nper l'ordine {po}, riga {f.r} (articolo {f.item}, quantità {qty}) "
            f"ci serve la merce entro il {need}: {ask}\n\nGrazie,\nUfficio Acquisti Innova"
        )
    else:
        subject = f"Order {po} line {f.r} – {SUBJECT_TOPIC[trigger][1]}"
        ask = ASK_EN[trigger].format(promise=promise)
        body = (
            f"Hello,\nfor order {po}, line {f.r} (item {f.item}, quantity {qty}) we need the "
            f"goods by {need}: {ask}\n\nThank you,\nInnova Purchasing"
        )
    return subject, body


def suggested_reply(view: LineView, language: Language) -> str:
    f = view.facts
    po = f.display.split("·")[0]
    need = _fmt(f.need_date, language)
    if language == "it":
        return (
            f"Buongiorno,\ngrazie per il messaggio sull'articolo {f.item} (ordine {po}, riga "
            f"{f.r}). La nostra data di fabbisogno è il {need}: ci confermate che la quantità "
            f"completa ({f.qty:g}) arriverà entro quella data?\n\nGrazie,\nUfficio Acquisti Innova"
        )
    return (
        f"Hello,\nthank you for your message about item {f.item} (order {po}, line {f.r}). "
        f"Our need date is {need}: can you confirm the full quantity ({f.qty:g}) will arrive "
        f"by then?\n\nThank you,\nInnova Purchasing"
    )
