"""The stock invariants (#1): one clean set with a known and an unknown reading, then one broken
row per check. The tables are those of `test_reference_invariants`."""

from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import pytest

from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from steps.shared.engine.invariants import (
    CHECKS,
    STOCK_CHECKS,
    STOCK_OFF,
    InvariantError,
    assert_invariants,
    check_invariants,
    checks_for,
)
from steps.shared.engine.run import REPORT_FILE, run_reference
from steps.shared.engine.schema import STOCK_EVENT_COLUMNS, EngineConfig
from tests.test_reference_invariants import AS_OF, Tables, _clean, _set

DAY = timedelta(days=1)
KNOWN = {
    "stock_qty": 25.0,
    "stock_on_hand": 40.0,
    "stock_overdue_qty": 15.0,
    "stock_day": AS_OF - DAY,
    "stock_note": "ok",
    "stock_overlap_qty": 0.0,
}
UNKNOWN = dict.fromkeys(STOCK_EVENT_COLUMNS) | {"stock_note": "unknown_overlap"}


def _with(tables: Tables, index: int, values: dict[str, object]) -> Tables:
    for column, value in values.items():
        tables = _set(tables, "impact_events", index, column, value)
    return tables


def _on() -> Tables:
    """Event 1 with a known reading, event 2 unknown: what a STOCK_MODE=on run writes."""
    return _with(_with(_clean(), 0, KNOWN), 1, UNKNOWN)


def _run(tables: Tables, stock_mode: str | None = "on") -> list[str]:
    return check_invariants(
        tables["events"],
        tables["links"],
        tables["impact_links"],
        tables["impact_events"],
        stock_mode,
    )


Breaker = Callable[[Tables], Tables]
BREAKERS: dict[str, Breaker] = {
    "stock_qty_negative": lambda t: _with(t, 0, {"stock_qty": -1.0}),
    "stock_overdue_qty_negative": lambda t: _with(
        t, 0, {"stock_overdue_qty": -5.0, "stock_qty": 45.0}
    ),
    "stock_overlap_qty_negative": lambda t: _with(
        t, 0, {"stock_overlap_qty": -5.0, "stock_qty": 30.0}
    ),
    "stock_day_after_as_of": lambda t: _with(t, 0, {"stock_day": AS_OF + DAY}),
    "stock_qty_recompute": lambda t: _with(t, 0, {"stock_qty": 40.0}),  # overdue not subtracted
    "stock_note_unknown": lambda t: _with(t, 1, {"stock_note": "unknown_because"}),
    "stock_known_note": lambda t: _with(t, 1, {"stock_note": "ok"}),  # ok, but no quantity
    "stock_note_negative": lambda t: _with(t, 0, {"stock_note": "negative"}),
}


def test_clean_sets_pass() -> None:
    assert _run(_on()) == []
    assert _run(_clean(), "off") == []
    assert _run(_clean(), None) == []


def test_every_stock_check_has_a_breaker() -> None:
    assert {c.name for c in STOCK_CHECKS} == set(BREAKERS)
    assert not {c.name for c in CHECKS} & set(BREAKERS)


@pytest.mark.parametrize("name", BREAKERS)
def test_one_broken_row_per_check(name: str) -> None:
    # a negative quantity can never recompute from its parts: that check fires with it
    also = ["stock_qty_recompute: 1 rows"] if name == "stock_qty_negative" else []
    assert _run(BREAKERS[name](_on())) == [f"{name}: 1 rows", *also]


@pytest.mark.parametrize(
    ("values", "broken"),
    [
        ({"stock_on_hand": -5.0, "stock_overdue_qty": 0.0, "stock_qty": 0.0,
          "stock_note": "negative"}, []),
        ({"stock_on_hand": -5.0, "stock_overdue_qty": 0.0, "stock_qty": 0.0},
         ["stock_note_negative"]),  # negative balance noted ok
        ({"stock_on_hand": 10.0, "stock_overdue_qty": 30.0, "stock_qty": 0.0}, []),
        ({"stock_on_hand": 10.0, "stock_overdue_qty": 30.0, "stock_qty": -20.0},
         ["stock_qty_negative", "stock_qty_recompute"]),  # not floored at 0
        ({"stock_overlap_qty": 10.0, "stock_qty": 15.0}, []),  # 40 - 15 overdue - 10 overlap
        ({"stock_overlap_qty": 10.0}, ["stock_qty_recompute"]),  # overlap not taken out
        ({"stock_on_hand": None}, ["stock_known_note"]),  # a quantity without a balance
        ({"stock_note": None}, ["stock_known_note"]),  # a quantity without a note
    ],
)  # fmt: skip
def test_the_rules_recompute_from_their_parts(values: dict[str, object], broken: list[str]) -> None:
    assert _run(_with(_on(), 0, values)) == [f"{name}: 1 rows" for name in broken]


def test_an_unknown_row_carries_no_balance_day_or_overdue() -> None:
    for column, value in (("stock_day", AS_OF), ("stock_overdue_qty", 3.0),
                          ("stock_overlap_qty", 3.0), ("stock_basis", "backfilled")):  # fmt: skip
        assert _run(_with(_on(), 1, {column: value})) == ["stock_known_note: 1 rows"]


def test_mode_off_means_all_stock_columns_null() -> None:
    """Checked only when the run says its mode: the tables alone do not know it."""
    assert _run(_on(), "off") == [f"{STOCK_OFF.name}: 2 rows"]
    assert _run(_with(_clean(), 1, {"stock_note": "ok", "stock_qty": 0.0}), "off") == [
        "stock_known_note: 1 rows",
        f"{STOCK_OFF.name}: 1 rows",
    ]
    assert STOCK_OFF in checks_for("off") and STOCK_OFF not in checks_for("on")
    assert STOCK_OFF not in checks_for(None)


def test_assert_invariants_passes_the_mode_on() -> None:
    tables = _on()
    args = (tables["events"], tables["links"], tables["impact_links"], tables["impact_events"])
    assert_invariants(*args, "on")
    with pytest.raises(InvariantError, match=STOCK_OFF.name):
        assert_invariants(*args, "off")


@pytest.mark.parametrize("mode", ["off", "on"])
def test_the_whole_package_run_holds_them(tmp_path: Path, mode: str) -> None:
    write_contract(ChainConfig(), tmp_path / "data")
    result = run_reference(tmp_path / "data", EngineConfig(stock_mode=mode), tmp_path / "out")

    assert result.invariant_problems == ()
    extra = len(STOCK_CHECKS) + (mode == "off")
    report = (tmp_path / "out" / REPORT_FILE).read_text("utf-8")
    assert f"all {len(CHECKS)} passed, and the {extra} stock checks" in report
