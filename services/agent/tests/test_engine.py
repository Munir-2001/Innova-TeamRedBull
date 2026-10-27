"""Phase 2 engine: no_reply ladder, guards, priority, rules file. Pure functions, table-driven."""

import json
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from innova_agent.engine import guards, priority
from innova_agent.engine.rules import RulesFileError, load_rules
from innova_agent.readmodel import followups as fu
from innova_agent.readmodel.config import RulesConfig
from innova_agent.readmodel.domain import LineView, build_view
from tests.readmodel_helpers import DATA_END, email, facts

CFG = RulesConfig(do_not_chase=frozenset({"19013047"}))
CONFIRMED = email(1, date(2025, 6, 4), new_date=date(2025, 6, 25))


def view(line: object, as_of: date, cfg: RulesConfig = CFG) -> LineView:
    return build_view(line, as_of, DATA_END, cfg)  # type: ignore[arg-type]


def chase(i: int, day: date) -> object:
    return email(i, day, "innova_to_supplier", "solicitation")


# -- no_reply escalation ladder --------------------------------------------------------------
@pytest.mark.parametrize(
    ("chasers", "as_of", "stage", "label"),
    [
        ([date(2025, 6, 9)], date(2025, 6, 12), "reminder_1", "No reply for 3 wd · reminder 1"),
        ([date(2025, 6, 9), date(2025, 6, 12)], date(2025, 6, 16), "reminder_2",
         "No reply for 2 wd · reminder 2"),
        ([date(2025, 6, 9), date(2025, 6, 12), date(2025, 6, 16)], date(2025, 6, 18),
         "escalate_to_planner", "No reply for 2 wd · escalate to planner"),
    ],
)  # fmt: skip
def test_no_reply_ladder(chasers: list[date], as_of: date, stage: str, label: str) -> None:
    line = facts(CONFIRMED, *(chase(10 + i, d) for i, d in enumerate(chasers)))
    candidate = fu.RULES["no_reply"](view(line, as_of), CFG)
    assert candidate is not None
    assert (candidate.stage, candidate.label) == (stage, label)


def test_a_supplier_reply_resets_the_ladder() -> None:
    line = facts(
        CONFIRMED,
        chase(10, date(2025, 6, 5)),
        chase(11, date(2025, 6, 6)),
        email(12, date(2025, 6, 9), event="question_or_info"),  # supplier answered
        chase(13, date(2025, 6, 10)),
    )
    candidate = fu.RULES["no_reply"](view(line, date(2025, 6, 13)), CFG)
    assert candidate is not None and candidate.stage == "reminder_1"


def test_need_date_near_fires_without_a_promise() -> None:
    """Spec trigger 4: need date within N wd and no shipping notice (a promise is not needed)."""
    candidate = fu.RULES["need_date_near"](view(facts(), date(2025, 6, 24)), CFG)
    assert candidate is not None and candidate.trigger == "need_date_near"


# -- guards ------------------------------------------------------------------------------------
AS_OF = date(2025, 6, 9)
FIRES = facts()  # no confirmation after 5 wd at AS_OF


def candidate_for(line: object, as_of: date = AS_OF, cfg: RulesConfig = CFG) -> fu.Candidate:
    c = fu.evaluate(view(line, as_of, cfg), replace(cfg, do_not_chase=frozenset()))
    assert c is not None
    return c


@pytest.mark.parametrize(
    ("history", "cfg", "reason"),
    [
        (guards.History(), replace(CFG, do_not_chase=frozenset({"19011374"})), "do_not_chase"),
        (guards.History(open_keys=frozenset({"2025-1-6485-1"})), CFG, "open_follow_up"),
        (guards.History(open_threads=frozenset({"T-9"})), CFG, "open_thread"),
        (guards.History(sent=(("19011374", date(2025, 6, 3)),) * 3), CFG, "weekly_cap"),
        (guards.History(), replace(CFG, supplier_closures={"19011374": frozenset({AS_OF})}),
         "supplier_closed"),
    ],
)  # fmt: skip
def test_each_guard_blocks_with_its_reason(
    history: guards.History, cfg: RulesConfig, reason: str
) -> None:
    line = (
        replace(FIRES, emails=(chase(5, date(2025, 6, 2)),))
        if reason != "open_thread"
        else (replace(FIRES, emails=(replace(chase(5, date(2025, 6, 2)), thread_id="T-9"),)))
    )
    decision = guards.apply([candidate_for(line, cfg=cfg)], history, cfg, AS_OF)
    assert decision.kept == []
    assert [r for _, r in decision.skipped] == [reason]


def test_weekly_cap_counts_only_the_last_five_working_days() -> None:
    old = (("19011374", date(2025, 5, 26)),) * 5  # two weeks back
    decision = guards.apply([candidate_for(FIRES)], guards.History(sent=old), CFG, AS_OF)
    assert len(decision.kept) == 1


def test_weekly_cap_applies_within_one_run() -> None:
    lines = [replace(FIRES, r=str(i)) for i in range(1, 6)]
    decision = guards.apply([candidate_for(x) for x in lines], guards.History(), CFG, AS_OF)
    assert len(decision.kept) == CFG.max_per_supplier_week
    assert [r for _, r in decision.skipped] == ["weekly_cap"] * 2


def test_shipped_lines_are_never_chased() -> None:
    shipped = facts(CONFIRMED, email(3, date(2025, 6, 20), event="shipping_notice"))
    assert fu.evaluate(view(shipped, date(2025, 7, 7)), CFG) is None


# -- priority = risk × impact ------------------------------------------------------------------
def pr(line: object, as_of: date = AS_OF) -> float:
    return priority.score(view(line, as_of))


def test_priority_grows_with_risk_and_impact() -> None:
    base = pr(FIRES)
    assert pr(replace(FIRES, score=0.9)) > base
    assert pr(replace(FIRES, customer_lines=2, prod_orders=1)) > base
    soon = replace(FIRES, customer_lines=1, prod_orders=1, earliest_customer_due=date(2025, 6, 11))
    later = replace(FIRES, customer_lines=1, prod_orders=1, earliest_customer_due=date(2025, 8, 1))
    assert pr(soon) > pr(later)


def test_priority_is_deterministic_and_bounded() -> None:
    line = replace(FIRES, score=0.99, customer_lines=40, prod_orders=40,
                   earliest_customer_due=date(2025, 6, 2))  # fmt: skip
    assert pr(line) == pr(line) and 0 < pr(line) <= priority.MAX_SCORE


# -- rules file -------------------------------------------------------------------------------
def test_rules_file_overrides_thresholds_and_closures(tmp_path: Path) -> None:
    path = tmp_path / "rules.json"
    path.write_text(
        json.dumps({"no_reply_wd": 3, "supplier_closures": {"19010001": ["2025-08-11"]}})
    )
    cfg = load_rules(path, do_not_chase=frozenset({"19013047"}))
    assert cfg.no_reply_wd == 3 and cfg.do_not_chase == frozenset({"19013047"})
    assert cfg.supplier_closures == {"19010001": frozenset({date(2025, 8, 11)})}
    assert load_rules(None, do_not_chase=frozenset()) == RulesConfig(do_not_chase=frozenset())


@pytest.mark.parametrize("payload", [{"bogus": 1}, {"no_reply_wd": -1}, {"no_reply_wd": "2"}])
def test_rules_file_rejects_bad_values(tmp_path: Path, payload: dict[str, object]) -> None:
    path = tmp_path / "rules.json"
    path.write_text(json.dumps(payload))
    with pytest.raises(RulesFileError):
        load_rules(path, do_not_chase=frozenset())
