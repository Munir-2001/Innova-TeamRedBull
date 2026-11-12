"""Assistant panel (rule-based, docs/reference/agent-plan.md §4 flow 3): the keyword router, the
what-if parser, the numbers validator, the answers on the synthetic anchor day (each equal to the
tools' own outputs) and the endpoint. Assertions on kinds, counts, dates and codes only (no
names)."""

from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from innova_agent.api import events as events_api
from innova_agent.api.main import create_app
from innova_agent.assistant.answer import MAX_LISTED, answer, late_lines
from innova_agent.assistant.context import item_data
from innova_agent.assistant.models import WhatIfRequest
from innova_agent.assistant.router import Language, classify, language
from innova_agent.assistant.validate import check, numbers_in, unknown_numbers
from innova_agent.assistant.what_if import WhatIfSpec, arrival_parts, parse_what_if
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from innova_agent.pipeline.models import DailyRun, DayItem
from innova_agent.pipeline.options import PipelineOptions
from innova_agent.pipeline.run import run_daily_triage
from innova_agent.tools import registry
from innova_agent.tools.context import ToolContext
from innova_agent.tools.models import (
    ArrivalPart,
    ExpectedArrivalOutput,
    ImpactLink,
    ImpactOutput,
    PoLineRef,
)
from steps.shared.data.contract_data import ContractData
from steps.shared.display import fmt_num
from tests.conftest import TEST_TOKEN

ANCHOR = "2025-06-16"
AS_OF = date.fromisoformat(ANCHOR)  # a Monday
HEADERS = {"X-Internal-Token": TEST_TOKEN}


# ---------------------------------------------------------------- router
@pytest.mark.parametrize(
    ("question", "kind"),
    [
        ("Why this urgency?", "why"),
        ("WHY is it High", "why"),
        ("Perché è alta?", "why"),
        ("perche questa urgenza", "why"),
        ("Qual è il motivo?", "why"),
        ("What if it arrives on 2025-07-10?", "what_if"),
        ("what happens if half arrives Friday", "what_if"),
        ("E se arriva venerdì?", "what_if"),
        ("Cosa succede se arriva il 10 luglio?", "what_if"),
        ("se arrivano 20 pezzi lunedì", "what_if"),
        ("Which customers are late?", "customers"),
        ("who is hit", "customers"),
        ("Quali clienti sono in ritardo?", "customers"),
        ("chi è in ritardo?", "customers"),
        ("customers?", "customers"),
        ("Why are customers late?", "why"),
        ("why is it high if no customer is late", "why"),
        ("hello", "unknown"),
        ("", "unknown"),
    ],
)
def test_router(question: str, kind: str) -> None:
    assert classify(question) == kind


@pytest.mark.parametrize(
    ("question", "lang"),
    [
        ("Why this urgency?", "en"),
        ("Perché è alta?", "it"),
        ("Quali clienti sono in ritardo?", "it"),
        ("E se arriva venerdì?", "it"),
        ("What if half arrives Friday?", "en"),
        ("2025-07-10", "en"),
    ],
)
def test_language(question: str, lang: str) -> None:
    assert language(question) == lang


@pytest.mark.parametrize(
    ("question", "default", "lang"),
    [
        ("2025-07-10", "it", "it"),
        ("2025-07-10", "en", "en"),
        ("why", "it", "en"),
        ("perché", "en", "it"),
    ],
)
def test_language_default_breaks_ties_only(question: str, default: Language, lang: str) -> None:
    assert language(question, default) == lang


# ---------------------------------------------------------------- what-if parsing
@pytest.mark.parametrize(
    ("question", "on", "qty", "fraction"),
    [
        ("what if it arrives on 2025-07-10", "2025-07-10", None, None),
        ("e se arriva il 10/07/2025", "2025-07-10", None, None),
        ("what if 10 Jul", "2025-07-10", None, None),
        ("se arriva il 10 luglio", "2025-07-10", None, None),
        ("what if July 10th", "2025-07-10", None, None),
        ("what if 10 Jun", "2026-06-10", None, None),  # no year: the next one on/after as_of
        ("what if it arrives Friday", "2025-06-20", None, None),
        ("e se arriva venerdì", "2025-06-20", None, None),
        ("what if Monday", "2025-06-23", None, None),  # the next Monday after as_of
        ("se arriva domani", "2025-06-17", None, None),
        ("what if half arrives Friday", "2025-06-20", None, 0.5),
        ("e se metà arriva venerdì", "2025-06-20", None, 0.5),
        ("what if 30% arrives on 2025-07-01", "2025-07-01", None, 0.3),
        ("what if 20 pcs arrive 2025-07-01", "2025-07-01", 20.0, None),
        ("se arrivano 12,5 pezzi il 01/07/2025", "2025-07-01", 12.5, None),
    ],
)
def test_parse_what_if(question: str, on: str, qty: float | None, fraction: float | None) -> None:
    assert parse_what_if(question, AS_OF) == WhatIfSpec(
        on=date.fromisoformat(on), qty=qty, fraction=fraction
    )


@pytest.mark.parametrize("question", ["what if it comes later?", "e se arriva dopo?", "31/02/2025"])
def test_parse_what_if_without_a_date(question: str) -> None:
    assert parse_what_if(question, AS_OF) is None


def _current(*parts: tuple[str, float]) -> ExpectedArrivalOutput:
    arrivals = tuple(ArrivalPart(on=date.fromisoformat(d), qty=q) for d, q in parts)
    return ExpectedArrivalOutput(
        as_of=AS_OF,
        sources=(),
        event_id=1,
        mode="announced",
        po_line=PoLineRef(a="2025", n="1", r="1"),
        d_original=AS_OF,
        arrivals=arrivals,
        delay_days=0,
        shift_days=0,
        estimated=False,
    )


@pytest.mark.parametrize(
    ("spec", "current", "expected"),
    [
        # one part: the whole quantity on the date
        (WhatIfSpec(date(2025, 6, 20)), [("2025-07-09", 10)], [("2025-06-20", 10)]),
        # a fraction: the share on the date, the rest at the current arrival
        (
            WhatIfSpec(date(2025, 6, 20), fraction=0.5),
            [("2025-07-09", 9)],
            [("2025-06-20", 4.5), ("2025-07-09", 4.5)],
        ),
        # a qty, the what-if date after the current one: still date order
        (
            WhatIfSpec(date(2025, 7, 20), qty=3),
            [("2025-07-09", 10)],
            [("2025-07-09", 7), ("2025-07-20", 3)],
        ),
        # a split current arrival: total = both parts, the rest at the last part
        (
            WhatIfSpec(date(2025, 6, 20), qty=4),
            [("2025-06-30", 5), ("2025-07-09", 5)],
            [("2025-06-20", 4), ("2025-07-09", 6)],
        ),
        # a share >= the whole, or the same date: one part
        (WhatIfSpec(date(2025, 6, 20), qty=50), [("2025-07-09", 10)], [("2025-06-20", 10)]),
        (WhatIfSpec(date(2025, 6, 20), fraction=1.0), [("2025-07-09", 10)], [("2025-06-20", 10)]),
        (WhatIfSpec(date(2025, 7, 9), fraction=0.5), [("2025-07-09", 10)], [("2025-07-09", 10)]),
    ],
)
def test_arrival_parts(
    spec: WhatIfSpec, current: list[tuple[str, float]], expected: list[tuple[str, float]]
) -> None:
    parts = arrival_parts(spec, _current(*current))
    assert [(p.on.isoformat(), p.qty) for p in parts] == expected


def test_explicit_what_if_refuses_qty_and_fraction_together() -> None:
    with pytest.raises(ValueError, match="qty or fraction"):
        WhatIfRequest(date=AS_OF, qty=1, fraction=0.5)


# ---------------------------------------------------------------- validator
def test_numbers_in_normalises_dates_and_keeps_signs() -> None:
    text = "Due 10/07/2025, or 10 luglio 2025, or 10 Jul 2025; slack -1 days, line 2025/5361/1."
    assert numbers_in(text) == [
        "2025-07-10",
        "2025-07-10",
        "2025-07-10",
        "-1",
        "2025/5361/1",
    ]


@pytest.mark.parametrize(
    ("value", "text"),
    [(15.0, "15"), (7.5, "7.5"), (1.9286, "1.929"), (-1.0, "-1"), (-0.0001, "0")],
)
def test_fmt_num(value: float, text: str) -> None:
    assert fmt_num(value) == text


def test_check_accepts_tool_numbers_and_rejects_others() -> None:
    outputs: list[dict[str, Any]] = [
        {"due": date(2025, 7, 9), "slack": -4.0, "qty": 37.5, "code": "F900100A", "ca": "2025"},
        {"trace": ("supplier late share 0.67 >= 0.50 with 3 demands -> Medium",)},
    ]
    assert check("Due 09/07/2025, slack -4, qty 37.5, item F900100A, share 0.67 >= 0.50.", outputs)
    assert check("2 of 3 lines; 10 shown", outputs)  # small counts are allowed
    assert unknown_numbers("slack -5 days, qty 37.6, due 2025-07-10", outputs) == [
        "-5",
        "37.6",
        "2025-07-10",
    ]
    assert not check("and 12 more", outputs)
    assert check("and 12 more", outputs, extra=(12,))
    assert check("line 2025/2025", outputs)
    assert not check("line 2025/77", outputs)


# ---------------------------------------------------------------- answers on the anchor day
@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("assistant-contract")
    write_contract(ChainConfig(), out)
    return out


@pytest.fixture(scope="module")
def data(package_dir: Path) -> Iterator[ContractData]:
    with ContractData(package_dir) as d:
        yield d


@pytest.fixture(scope="module")
def anchor_run(data: ContractData) -> DailyRun:
    return run_daily_triage(data, AS_OF)


@pytest.fixture(scope="module")
def high(anchor_run: DailyRun) -> DayItem:
    """The top announced High item (late customer lines, a delay past its original date)."""
    return next(i for i in anchor_run.items if i.source == "announced" and i.urgency == "High")


def _ctx(data: ContractData, item: DayItem | None = None) -> ToolContext:
    if item is None:
        return ToolContext(data=data)
    return ToolContext(data=item_data(data, AS_OF, item, PipelineOptions()))


def test_why_states_urgency_action_and_numbers_from_the_tools(
    data: ContractData, high: DayItem
) -> None:
    ctx = _ctx(data)
    out = answer(ctx, high, "Why this urgency?")
    assert out.kind == "why" and out.language == "en" and out.numbers_ok
    assert [c.name for c in out.tools_called] == ["propose_action"]
    assert [t.tool for t in ctx.traces] == ["propose_action"]
    assert "Urgency High" in out.text
    assert "chase the supplier and reconfirm customers" in out.text
    assert f"customer lines late {high.impact.summary.customer_lines_hit}" in out.text
    for line in high.proposal.trace:
        assert line in out.text
    assert out.facts["urgency"] == high.proposal.urgency
    assert out.facts["action"] == high.proposal.action
    assert out.facts["customer_lines_late"] == high.impact.summary.customer_lines_hit
    assert out.facts["worst_margin_days"] == high.impact.summary.worst_slack
    assert out.facts["priority"] == high.proposal.priority


def test_what_if_on_the_original_date_matches_the_impact_tool(
    data: ContractData, high: DayItem
) -> None:
    original = high.arrival.d_original
    assert original is not None
    out = answer(_ctx(data), high, "what if?", WhatIfRequest(date=original))
    assert out.kind == "what_if" and out.numbers_ok and out.estimated
    assert [c.name for c in out.tools_called] == ["expected_arrival", "impact", "propose_action"]
    # the tool's own answer for the same arrival
    qty = sum(p.qty for p in high.arrival.arrivals)
    own = registry.call(
        _ctx(data),
        "impact",
        {"event_id": high.event_id, "arrivals": [{"on": original.isoformat(), "qty": qty}]},
    )
    assert isinstance(own, ImpactOutput)
    assert own.summary.customer_lines_hit == 0 and own.summary.proposal == "accept"
    assert out.facts["customer_lines_late_what_if"] == 0
    assert out.facts["action_what_if"] == "accept"
    assert out.facts["urgency_what_if"] == "Low"
    assert out.facts["customer_lines_late_now"] == high.impact.summary.customer_lines_hit
    assert "After: 0 demands hit, 0 customer lines late" in out.text
    assert out.tools_called[1].input["arrivals"] == [{"on": original.isoformat(), "qty": qty}]


def test_what_if_from_the_question_splits_half_to_friday(data: ContractData, high: DayItem) -> None:
    out = answer(_ctx(data), high, "What if half arrives Friday?")
    assert out.kind == "what_if" and out.numbers_ok
    arrivals = out.tools_called[1].input["arrivals"]
    total = sum(p.qty for p in high.arrival.arrivals)
    assert arrivals[0] == {"on": "2025-06-20", "qty": total / 2}
    assert arrivals[1]["on"] == high.arrival.arrivals[-1].on.isoformat()


def test_what_if_without_a_date_asks_for_one_and_calls_nothing(
    data: ContractData, high: DayItem
) -> None:
    ctx = _ctx(data)
    out = answer(ctx, high, "What if it comes later?")
    assert out.kind == "what_if" and out.tools_called == () and ctx.traces == []
    assert "needs an arrival date" in out.text and out.numbers_ok


def test_customers_lists_exactly_the_late_lines_of_the_impact_tool(
    data: ContractData, anchor_run: DailyRun
) -> None:
    for item in anchor_run.items[:12]:
        out = answer(_ctx(data, item), item, "Which customers are late?")
        assert out.kind == "customers" and out.numbers_ok
        assert [c.name for c in out.tools_called] == ["impact"]
        own = registry.call(_ctx(data, item), "impact", {"event_id": item.event_id})
        assert isinstance(own, ImpactOutput)
        late = late_lines(own.links)
        assert len(late) == own.summary.customer_lines_hit == item.impact.summary.customer_lines_hit
        assert out.facts["customer_lines_late"] == len(late)
        listed = [ln for ln in out.text.splitlines() if ln.startswith("- customer ")]
        assert len(listed) == min(len(late), MAX_LISTED)
        for row, line in zip(late, listed, strict=False):
            assert f"line {row.line}," in line and f"slack {fmt_num(row.slack)} days" in line


def test_customers_none_late(data: ContractData, anchor_run: DailyRun) -> None:
    low = next(i for i in anchor_run.items if i.source == "announced" and i.urgency == "Low")
    out = answer(_ctx(data), low, "which customers?")
    assert out.text.startswith("No customer line is late") and out.numbers_ok
    assert out.facts["customer_lines_late"] == 0


def _link(cn: str, slack: float | None, hit: bool = True) -> ImpactLink:
    return ImpactLink.model_validate(
        {
            **dict.fromkeys(ImpactLink.model_fields),
            "level": 1,
            "demand_source": "as_built",
            "delay_days": 1,
            "ca": "2025",
            "cn": cn,
            "cr": "1",
            "customer": "2100101",
            "customer_due": date(2025, 7, 1),
            "customer_slack": slack,
            "hit": hit,
            "t2_days": 0,
            "t2_source": "none",
            "delay_working_days": 0,
        }
    )


def test_late_lines_dedupe_keep_worst_and_sort() -> None:
    links = (
        _link("1", -1),
        _link("1", -3),
        _link("2", -2),
        _link("3", 0),
        _link("4", -9, hit=False),
        _link("5", None),
    )
    assert [(r.line, r.slack) for r in late_lines(links)] == [("2025/1/1", -3), ("2025/2/1", -2)]


def test_customers_more_than_ten_say_how_many_more(data: ContractData, high: DayItem) -> None:
    from innova_agent.assistant import templates as tpl

    rows = tuple(tpl.LateLine("2100101", f"2025/{n}/1", date(2025, 7, 1), -1) for n in range(10))
    text = tpl.customers("en", AS_OF, 14, rows, 4)
    assert text.endswith("... and 4 more.")
    assert "altre 4" in tpl.customers("it", AS_OF, 14, rows, 4)


def test_italian_question_gets_the_italian_template(data: ContractData, high: DayItem) -> None:
    why = answer(_ctx(data), high, "Perché è alta?")
    assert why.language == "it" and why.text.startswith("Urgenza alta (High)") and why.numbers_ok
    who = answer(_ctx(data), high, "Quali clienti sono in ritardo?")
    assert who.language == "it" and who.text.startswith("Righe cliente in ritardo")
    what = answer(_ctx(data), high, "E se arriva venerdì?")
    assert what.language == "it" and what.text.startswith("Se arriva") and what.numbers_ok
    help_it = answer(_ctx(data), high, "ciao, che cosa sai fare?")
    assert help_it.kind == "unknown" and help_it.language == "it" and help_it.tools_called == ()


def test_unknown_question_lists_the_three_kinds(data: ContractData, high: DayItem) -> None:
    out = answer(_ctx(data), high, "hello")
    assert out.kind == "unknown" and out.tools_called == () and out.numbers_ok
    assert "why" in out.text and "which customers" in out.text


def test_validator_rejects_an_injected_number(data: ContractData, high: DayItem) -> None:
    out = answer(_ctx(data), high, "Why this urgency?")
    outputs = [high.impact, high.proposal]
    assert check(out.text, outputs)
    worst = high.impact.summary.worst_slack
    assert worst is not None
    tampered = out.text.replace(f"worst margin {fmt_num(worst)}", "worst margin -17")
    assert tampered != out.text
    assert unknown_numbers(tampered, outputs) == ["-17"]


def test_a_tool_refusal_is_said_without_numbers(data: ContractData, high: DayItem) -> None:
    gone = high.model_copy(update={"event_id": 987654})
    out = answer(_ctx(data), gone, "Which customers are late?")
    assert out.text == "The impact tool could not answer (LookupError). No numbers are shown."
    assert out.facts == {} and out.numbers_ok


# ---------------------------------------------------------------- endpoint
@pytest.fixture
def client(package_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("DATA_DIR", str(package_dir))
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    events_api.clear_caches()
    yield TestClient(create_app())
    events_api.clear_caches()


def _ask(client: TestClient, key: str, body: dict[str, Any], **params: str) -> Any:
    return client.post(
        f"/ui/events/{key}/assistant",
        headers=HEADERS,
        params={"as_of": ANCHOR, **params},
        json=body,
    )


def _keys(value: Any) -> list[str]:
    if isinstance(value, dict):
        return [k for k, v in value.items() for k in (k, *_keys(v))]
    if isinstance(value, list):
        return [k for v in value for k in _keys(v)]
    return []


def test_endpoint_answers_why_and_what_if(client: TestClient, high: DayItem) -> None:
    why = _ask(client, high.key, {"question": "Why this urgency?"})
    assert why.status_code == 200, why.text
    body = why.json()
    assert body["kind"] == "why" and body["numbers_ok"] and body["key"] == high.key
    assert body["tools_called"][0]["name"] == "propose_action"
    assert body["as_of"] == ANCHOR and body["source"] == "rules"
    assert not [k for k in _keys(body) if k.startswith("t_")]

    original = high.arrival.d_original
    assert original is not None
    what = _ask(
        client, high.key, {"question": "what if", "what_if": {"date": original.isoformat()}}
    ).json()
    assert what["facts"]["customer_lines_late_what_if"] == 0
    assert not [k for k in _keys(what) if k.startswith("t_")]


def test_endpoint_takes_the_ui_language_when_the_question_is_ambiguous(
    client: TestClient, high: DayItem
) -> None:
    on = high.arrival.d_original
    assert on is not None
    ambiguous = {"question": on.isoformat(), "what_if": {"date": on.isoformat()}}
    assert _ask(client, high.key, {**ambiguous, "lang": "it"}).json()["language"] == "it"
    assert _ask(client, high.key, ambiguous).json()["language"] == "en"
    english = _ask(client, high.key, {"question": "Why this urgency?", "lang": "it"}).json()
    assert english["language"] == "en"
    assert _ask(client, high.key, {"question": "why", "lang": "fr"}).status_code == 422


def test_endpoint_on_a_predicted_item_and_with_slip(
    client: TestClient, anchor_run: DailyRun
) -> None:
    predicted = next(i for i in anchor_run.items if i.source == "predicted")
    for q in ("Which customers are late?", "What if it arrives Friday?", "why"):
        response = _ask(client, predicted.key, {"question": q})
        assert response.status_code == 200, response.text
        assert response.json()["estimated"] is True and response.json()["numbers_ok"]
        assert "could not answer" not in response.json()["text"]
    slip = _ask(client, "announced-22", {"question": "why"}, mode="with_slip")
    assert slip.status_code == 200 and slip.json()["numbers_ok"]


def test_endpoint_errors(client: TestClient, high: DayItem) -> None:
    unauthorised = client.post(f"/ui/events/{high.key}/assistant", json={"question": "x"})
    assert unauthorised.status_code == 401
    assert _ask(client, "announced-999999", {"question": "why"}).status_code == 404
    for bad in (
        {},
        {"question": ""},
        {"question": "   "},
        {"question": "x" * 501},
        {"question": "why", "extra": 1},
        {"question": "why", "what_if": {"date": "not a date"}},
        {"question": "why", "what_if": {"date": ANCHOR, "qty": 1, "fraction": 0.5}},
        {"question": "why", "what_if": {"date": ANCHOR, "fraction": 1.5}},
        {"question": "why", "what_if": {"date": ANCHOR, "qty": -2}},
    ):
        assert _ask(client, high.key, bad).status_code == 422, bad
    after_export = _ask(client, high.key, {"question": "why"}, as_of="2099-01-01")
    assert after_export.status_code == 422
