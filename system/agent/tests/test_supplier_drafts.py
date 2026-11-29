"""Supplier drafts per action x language (#12 step 4): the template's facts, the requested date,
the customer-lines count (never a name), predicted wording, the numbers check (the assistant's
validator) on every draft, and the draft API (per language, refusals, the draft-use audit row)."""

from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from innova_agent import db
from innova_agent.api import events as events_api
from innova_agent.api.main import create_app
from innova_agent.assistant.validate import check
from innova_agent.models import AuditLog
from innova_agent.pipeline.models import DailyRun
from innova_agent.pipeline.run import run_daily_triage
from innova_agent.tools import draft_supplier_email as draft
from innova_agent.tools import impact, propose_action, read_email
from innova_agent.tools.context import ToolContext
from innova_agent.tools.models import (
    DraftSupplierEmailInput,
    EventRecord,
    ImpactInput,
    ImpactOutput,
    Language,
    Proposal,
    ProposeActionInput,
    ProposeActionOutput,
    ReadEmailInput,
)
from steps.s08_supplier_score.predicted import PREDICTED_EVENT_TYPE
from steps.s09_proposal import draft as step_draft
from steps.shared.data.contract_data import ContractData
from steps.shared.display import order_code
from tests.conftest import TEST_TOKEN
from tests.tools_helpers import assert_no_truth, event_of_case, load_cases, make_ctx, make_package

ANCHOR = "2025-06-16"
LINK_BY_HAND_DAY = "2025-06-19"
HEADERS = {"X-Internal-Token": TEST_TOKEN}


@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_package(tmp_path_factory)


@pytest.fixture(scope="module")
def ctx(package_dir: Path) -> Iterator[ToolContext]:
    context = make_ctx(package_dir)
    yield context
    context.data.close()


@pytest.fixture(scope="module")
def case(
    package_dir: Path, ctx: ToolContext
) -> tuple[EventRecord, ImpactOutput, ProposeActionOutput]:
    event = event_of_case(ctx, load_cases(package_dir), "two_pos_one_item")
    record = next(
        e
        for e in read_email.run(ctx, ReadEmailInput(email_id=event["email_id"])).events
        if e.event_id == event["event_id"]
    )
    imp = impact.run(ctx, ImpactInput(event_id=event["event_id"]))
    return record, imp, propose_action.run(ctx, ProposeActionInput(impact=imp))


def _with(
    imp: ImpactOutput, customer_lines: int, need: date | None, hit: bool = True
) -> ImpactOutput:
    """The impact with `customer_lines` hit and only its first link hit, level 1, needed on
    `need` (every other link not hit)."""
    links = [link.model_copy(update={"hit": False}) for link in imp.links]
    if links:
        links[0] = links[0].model_copy(update={"level": 1, "hit": hit, "need_date": need})
    summary = imp.summary.model_copy(update={"customer_lines_hit": customer_lines})
    return imp.model_copy(update={"summary": summary, "links": tuple(links)})


def _proposal(base: ProposeActionOutput, action: Proposal) -> ProposeActionOutput:
    partial: dict[str, Any] = (
        {"partial_qty": 7.0, "partial_by": date(2025, 7, 4)} if action == "ask_partial" else {}
    )
    return base.model_copy(update={"action": action, **partial})


# ---------------------------------------------------------------- action x language
# (action, language, subject start, phrases the body must hold)
TABLE: list[tuple[Proposal, Language, str, tuple[str, ...]]] = [
    (
        "chase",
        "it",
        "Ordine {code}: sollecito",
        (
            "Gentile fornitore,",
            "riga {line}",
            "la nuova data che ci avete comunicato è il {new}",
            "consegnare entro il {requested}",
            "Cordiali saluti",
        ),
    ),
    (
        "chase",
        "en",
        "Order {code}: reminder",
        (
            "Dear supplier,",
            "line {line}",
            "the new date you announced is {new}",
            "deliver by {requested}",
            "Kind regards",
        ),
    ),
    (
        "chase_and_reconfirm_customers",
        "it",
        "Ordine {code}: ritardo con impatto sui nostri clienti",
        (
            "Il ritardo incide su 3 righe d'ordine dei nostri clienti.",
            "Vi chiediamo di consegnare entro il {requested} "
            "o di indicarci la prima data possibile.",
        ),
    ),
    (
        "chase_and_reconfirm_customers",
        "en",
        "Order {code}: the delay affects our customers",
        (
            "The delay affects 3 of our customers' order lines.",
            "Please deliver by {requested} or give us the earliest possible date.",
        ),
    ),
    (
        "ask_partial",
        "it",
        "Ordine {code}: richiesta di consegna parziale",
        (
            "Il ritardo incide su 3 righe d'ordine dei nostri clienti.",
            "Vi chiediamo una consegna parziale di 7 entro il 04/07/2025",
        ),
    ),
    (
        "ask_partial",
        "en",
        "Order {code}: request for a partial delivery",
        (
            "The delay affects 3 of our customers' order lines.",
            "Please send a partial quantity of 7 by 04/07/2025",
        ),
    ),
]


@pytest.mark.parametrize(("action", "language", "subject", "phrases"), TABLE)
def test_draft_per_action_and_language(
    ctx: ToolContext,
    case: tuple[EventRecord, ImpactOutput, ProposeActionOutput],
    action: Proposal,
    language: Language,
    subject: str,
    phrases: tuple[str, ...],
) -> None:
    record, imp, base = case
    requested = record.as_of + timedelta(days=1)
    assert requested < record.new_date
    lines = 3 if action != "chase" else 0
    full = _with(imp, lines, requested)
    proposal = _proposal(base, action)
    out = draft.run(
        ctx,
        DraftSupplierEmailInput(proposal=proposal, event=record, language=language, impact=full),
    )
    code = order_code(record.po_line)
    facts = {
        "code": code,
        "line": record.po_line.r,
        "new": record.new_date.strftime("%d/%m/%Y"),
        "requested": requested.strftime("%d/%m/%Y"),
    }
    assert out.drafted and out.draft_only and out.refused_reason is None
    assert out.subject.startswith(subject.format(**facts))
    for phrase in phrases:
        assert phrase.format(**facts) in out.body, phrase
    assert step_draft.po_number(record) in out.body and f"{record.qty_used:g}" in out.body
    assert record.d_original is not None and record.d_original.strftime("%d/%m/%Y") in out.body
    # every number of the draft comes from the tool outputs it was built from
    assert check(
        f"{out.subject}\n{out.body}", [proposal, record, full, {"n": step_draft.po_number(record)}]
    )
    assert not draft.draft_numbers_unknown(f"{out.subject}\n{out.body}", proposal, record, full)
    # no customer is named: customer accounts and order numbers stay out of the supplier's draft
    for link in full.links:
        for value in (link.customer, link.cn):
            if value:
                assert value not in out.body
    assert_no_truth(out)


@pytest.mark.parametrize("language", ["it", "en"])
def test_no_impact_draft_never_accepts_the_date(
    ctx: ToolContext,
    case: tuple[EventRecord, ImpactOutput, ProposeActionOutput],
    language: Language,
) -> None:
    record, imp, base = case
    out = draft.run(
        ctx,
        DraftSupplierEmailInput(
            proposal=_proposal(base, "accept"), event=record, language=language, impact=imp
        ),
    )
    # Innova never accepts a delay (28-29 Nov 2026): confirm in writing, keep the original date
    assert out.drafted and out.refused_reason is None
    text = f"{out.subject}\n{out.body}".lower()
    assert "accett" not in text and "accept" not in text
    want = {"it": ("per iscritto", "data originale"), "en": ("in writing", "original date")}
    assert all(words in text for words in want[language])


@pytest.mark.parametrize(
    ("language", "one"),
    [
        ("it", "Il ritardo incide su 1 riga d'ordine di un nostro cliente."),
        ("en", "The delay affects 1 of our customers' order lines."),
    ],
)
def test_customer_lines_singular_and_none(
    case: tuple[EventRecord, ImpactOutput, ProposeActionOutput], language: Language, one: str
) -> None:
    record, imp, base = case
    proposal = _proposal(base, "chase_and_reconfirm_customers")
    assert one in step_draft.render(proposal, record, language, _with(imp, 1, None))[1]
    none = step_draft.render(proposal, record, language, _with(imp, 0, None))[1]
    assert "incide" not in none and "affects" not in none


# ---------------------------------------------------------------- requested date
def test_requested_date_rules(case: tuple[EventRecord, ImpactOutput, ProposeActionOutput]) -> None:
    record, imp, _ = case
    inside = record.as_of + timedelta(days=1)
    assert step_draft.requested_date(record, None) is None
    assert step_draft.requested_date(record, _with(imp, 0, inside)) == inside
    assert (
        step_draft.requested_date(record, _with(imp, 0, record.as_of)) is None
    )  # not after the email
    assert (
        step_draft.requested_date(record, _with(imp, 0, record.new_date)) is None
    )  # not before arrival
    no_links = imp.model_copy(update={"links": ()})
    assert step_draft.requested_date(record, no_links) is None


@pytest.mark.parametrize(
    ("language", "asked"),
    [
        ("it", "Vi chiediamo di confermarci la data e di anticipare la consegna il più possibile."),
        ("en", "Please confirm the date and bring the delivery forward as much as possible."),
    ],
)
def test_without_a_requested_date_the_supplier_is_asked_for_the_earliest(
    case: tuple[EventRecord, ImpactOutput, ProposeActionOutput], language: Language, asked: str
) -> None:
    record, imp, base = case
    body = step_draft.render(_proposal(base, "chase"), record, language, _with(imp, 0, None))[1]
    assert asked in body and "n/d" not in body


@pytest.mark.parametrize(
    ("language", "partial"),
    [
        ("it", "Vi chiediamo di consegnare subito una quantità parziale di 7"),
        ("en", "Please send a partial quantity of 7 right away"),
    ],
)
def test_partial_without_a_date(
    case: tuple[EventRecord, ImpactOutput, ProposeActionOutput], language: Language, partial: str
) -> None:
    record, imp, base = case
    proposal = _proposal(base, "ask_partial").model_copy(update={"partial_by": None})
    assert partial in step_draft.render(proposal, record, language, imp)[1]


# ---------------------------------------------------------------- predicted wording
@pytest.mark.parametrize(
    ("language", "estimate", "announced"),
    [("it", "Secondo una nostra stima", "comunicato"), ("en", "By our estimate", "announced")],
)
def test_predicted_draft_says_estimate_and_gives_no_date_of_ours(
    ctx: ToolContext,
    case: tuple[EventRecord, ImpactOutput, ProposeActionOutput],
    language: Language,
    estimate: str,
    announced: str,
) -> None:
    record, imp, base = case
    predicted = record.model_copy(update={"event_type": PREDICTED_EVENT_TYPE})
    out = draft.run(
        ctx,
        DraftSupplierEmailInput(
            proposal=_proposal(base, "chase"), event=predicted, language=language, impact=imp
        ),
    )
    assert out.drafted and estimate in out.body and announced not in out.body
    assert predicted.new_date.strftime("%d/%m/%Y") not in out.body


# ---------------------------------------------------------------- numbers check
def test_a_draft_with_an_unknown_number_is_refused(
    ctx: ToolContext,
    case: tuple[EventRecord, ImpactOutput, ProposeActionOutput],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record, imp, base = case
    monkeypatch.setitem(step_draft._CLOSING, "it", "Tel. 0444 555199")
    out = draft.run(
        ctx, DraftSupplierEmailInput(proposal=_proposal(base, "chase"), event=record, impact=imp)
    )
    assert not out.drafted and out.refused_reason == draft.REFUSE_NUMBERS and out.body == ""
    assert draft.draft_numbers_unknown("ordine 999999", base, record, imp) == ["999999"]


# ---------------------------------------------------------------- API
@pytest.fixture(scope="module")
def anchor_run(package_dir: Path) -> DailyRun:
    with ContractData(package_dir) as data:
        return run_daily_triage(data, date.fromisoformat(ANCHOR))


@pytest.fixture
def client(package_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("DATA_DIR", str(package_dir))
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    from tests.conftest import _clear_caches

    _clear_caches()
    events_api.clear_caches()
    yield TestClient(create_app())
    events_api.clear_caches()


def _draft(client: TestClient, key: str, lang: str, as_of: str = ANCHOR) -> Any:
    return client.get(
        f"/ui/events/{key}/draft", headers=HEADERS, params={"as_of": as_of, "lang": lang}
    )


def test_api_draft_in_both_languages(client: TestClient, anchor_run: DailyRun) -> None:
    item = next(
        i
        for i in anchor_run.items
        if i.source == "announced" and i.proposal.action != "accept" and not i.link_by_hand
    )
    it, en = _draft(client, item.key, "it").json(), _draft(client, item.key, "en").json()
    for body, lang, greeting in ((it, "it", "Gentile fornitore"), (en, "en", "Dear supplier")):
        assert body["drafted"] and body["language"] == lang and body["draft_only"] is True
        assert body["action"] == item.proposal.action and body["key"] == item.key
        assert body["body"].startswith(greeting) and body["subject"]
        assert check(
            f"{body['subject']}\n{body['body']}",
            [item.proposal, item.event, item.impact, {"n": step_draft.po_number(item.event)}],
        )
    assert _draft(client, item.key, "fr").status_code == 422
    assert client.get(f"/ui/events/{item.key}/draft", params={"as_of": ANCHOR}).status_code == 401
    assert _draft(client, "announced-999999", "it").status_code == 404


def test_api_draft_refusals(client: TestClient, package_dir: Path, anchor_run: DailyRun) -> None:
    accept = next((i for i in anchor_run.items if i.proposal.action == "accept"), None)
    if accept is not None and accept.link_confidence == "high":
        out = _draft(client, accept.key, "it").json()
        assert out["drafted"] and "per iscritto" in out["body"]
    with ContractData(package_dir) as data:
        day = run_daily_triage(data, date.fromisoformat(LINK_BY_HAND_DAY))
    by_hand = next(i for i in day.items if i.link_by_hand)
    out = _draft(client, by_hand.key, "en", LINK_BY_HAND_DAY).json()
    assert not out["drafted"] and out["refused_reason"] == draft.REFUSE_CONFIDENCE
    assert out["body"] == "" and out["subject"] == ""


def _use(client: TestClient, key: str, **body: Any) -> Any:
    return client.post(
        f"/ui/events/{key}/draft-use", headers=HEADERS, params={"as_of": ANCHOR}, json=body
    )


@pytest.mark.db
def test_api_draft_use_writes_one_audit_row(
    clean_db: str, client: TestClient, anchor_run: DailyRun
) -> None:
    item = next(i for i in anchor_run.items if i.source == "announced")
    for kind in ("draft_copied", "draft_opened"):
        response = _use(
            client,
            item.key,
            kind=kind,
            language="it",
            actor="planner-test",
            event_key=item.event_key,
        )
        assert response.status_code == 200, response.text
        entry = response.json()["entry_id"]
        with db.session_scope() as session:
            row = session.scalars(select(AuditLog).where(AuditLog.id == entry)).one()
            assert row.action == kind and row.entity_id == str(item.event_id)
            assert row.entity_type == "delay_event" and row.actor == "planner-test"
            assert row.details == {
                "key": item.key,
                "event_key": item.event_key,
                "as_of": ANCHOR,
                "proposal": item.proposal.action,
                "language": "it",
            }
    ok = {"language": "it", "event_key": item.event_key}
    assert _use(client, item.key, kind="draft_sent", actor="x", **ok).status_code == 422
    assert _use(client, item.key, kind="draft_copied", actor="", **ok).status_code == 422
    assert _use(client, item.key, kind="draft_copied", language="it", actor="x").status_code == 422
    assert _use(client, "announced-999999", kind="draft_copied", actor="x", **ok).status_code == 404
    with db.session_scope() as session:
        before = session.scalar(select(func.count()).select_from(AuditLog))
    stale = ok | {"event_key": item.event_key + "-other"}
    assert _use(client, item.key, kind="draft_copied", actor="x", **stale).status_code == 409
    with db.session_scope() as session:
        assert session.scalar(select(func.count()).select_from(AuditLog)) == before
