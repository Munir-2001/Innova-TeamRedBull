"""The 20 eval cases (`system/evals/delay_cases.jsonl`, #11): the package is regenerated (seed 7),
the pipeline runs on each case's day (on a package copy when the case says so) and every expected
field must equal the jsonl; each case's defining property is checked too. The CLI regenerates
the same file, and refuses a package that is not synthetic."""

import json
import shutil
from collections.abc import Callable, Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from innova_agent import cli
from innova_agent.config import get_settings
from innova_agent.evals.case_copies import COPY_KINDS, CopyError, make_copy
from innova_agent.evals.case_runner import DEFAULT_PACKAGE, expected, find_item
from innova_agent.evals.cases import NAMED_TARGET, NEW_CASES, build_cases
from innova_agent.pipeline.models import DayItem
from innova_agent.pipeline.run import run_daily_triage
from steps.s09_proposal.urgency import POOR_SUPPLIER_LATE_SHARE
from steps.shared.contract import schema as cs
from steps.shared.data.contract_data import ContractData
from tests.tools_helpers import load_cases, make_package

CASES_PATH = Path(__file__).resolve().parents[2] / "evals" / "delay_cases.jsonl"
CASES: list[dict[str, Any]] = [
    json.loads(line) for line in CASES_PATH.read_text("utf-8").splitlines() if line.strip()
]
BY_NAME = {c["name"]: c for c in CASES}


@pytest.fixture(scope="module", autouse=True)
def _stock_unknown() -> Iterator[None]:
    """The 20 cases are defined on the stock-unknown chain (the generator's stock covers most
    demands): STOCK_MODE=off here and in the CLI run, explicitly, since on is the app default
    (27 Nov 2026). Stock on is covered by the test_stock_* files."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("STOCK_MODE", "off")
        get_settings.cache_clear()
        yield
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _stock_unknown_per_test(_isolated_settings: None, monkeypatch: pytest.MonkeyPatch) -> None:
    """The conftest resets STOCK_MODE before each test, after the module fixture above: set it
    off again for what a test calls itself (the CLI run)."""
    monkeypatch.setenv("STOCK_MODE", "off")
    get_settings.cache_clear()


@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_package(tmp_path_factory)


@pytest.fixture(scope="module")
def truth(package_dir: Path) -> dict[str, Any]:
    return load_cases(package_dir)


@pytest.fixture(scope="module")
def packages(
    package_dir: Path, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[dict[str, ContractData]]:
    """The default package and one copy per copy case, by the case's `package` value."""
    opened = {DEFAULT_PACKAGE: ContractData(package_dir)}
    for case in CASES:
        if case["package"] == DEFAULT_PACKAGE:
            continue
        sel = case["selector"]
        out = make_copy(
            package_dir,
            tmp_path_factory.mktemp("case_copy"),
            case["package"],
            sel["email_id"],
            sel["line_no"],
            tuple(sel["po_line"]),
        )
        opened[case["package"]] = ContractData(out)
    yield opened
    for data in opened.values():
        data.close()


def _item(packages: dict[str, ContractData], case: dict[str, Any]) -> DayItem:
    run = run_daily_triage(packages[case["package"]], date.fromisoformat(case["as_of"]))
    return find_item(run, case)


# ---------------------------------------------------------------- the file itself
def test_twenty_cases_fifteen_named_five_new() -> None:
    assert len(CASES) == 20 and len(BY_NAME) == 20
    named = [c for c in CASES if c["kind"] == "named"]
    new = [c["name"] for c in CASES if c["kind"] == "new"]
    assert len(named) == NAMED_TARGET and new == list(NEW_CASES)
    assert "risk_predicted" in {c["name"] for c in named}
    assert {c["source"] for c in CASES} == {"announced", "predicted"}
    assert {c["package"] for c in CASES} <= {DEFAULT_PACKAGE, *COPY_KINDS}


def test_named_cases_come_from_the_generator(truth: dict[str, Any]) -> None:
    for case in CASES:
        if case["kind"] != "named":
            continue
        assert case["name"] in truth
        if "email_id" in truth[case["name"]]:
            assert case["selector"]["email_id"] == str(truth[case["name"]]["email_id"])


# ---------------------------------------------------------------- the pipeline reproduces them
@pytest.mark.parametrize("name", list(BY_NAME))
def test_pipeline_reproduces_the_case(packages: dict[str, ContractData], name: str) -> None:
    case = BY_NAME[name]
    item = _item(packages, case)
    assert item.source == case["source"] and item.as_of.isoformat() == case["as_of"]
    assert expected(item) == case["expected"]


def _no_demand(item: DayItem, _base: DayItem | None) -> None:
    s = item.impact.summary
    assert s.demands == 0 and item.proposal.action == "accept" and item.urgency == "Low"


def _high_no_cover(item: DayItem, _base: DayItem | None) -> None:
    assert item.urgency == "High" and item.impact.summary.customer_lines_hit > 0
    assert any(link.cover_new is None for link in item.impact.links)


def _poor_supplier(item: DayItem, base: DayItem | None) -> None:
    s = item.impact.summary
    assert item.urgency == "Medium" and s.demands_hit == 0 and s.demands > 0
    assert (item.supplier.late_share or 0.0) >= POOR_SUPPLIER_LATE_SHARE
    assert base is not None and base.impact == item.impact  # the copy moved nothing else
    assert (base.supplier.late_share or 0.0) < POOR_SUPPLIER_LATE_SHARE


def _ask_partial(item: DayItem, _base: DayItem | None) -> None:
    assert item.proposal.action == "ask_partial" and item.proposal.partial_qty is not None
    assert item.event.qty_used is not None and item.proposal.partial_qty < item.event.qty_used


def _low_confidence(item: DayItem, base: DayItem | None) -> None:
    assert item.link_confidence != "high" and item.link_by_hand and item.draft is None
    assert item.proposal.action != "accept"  # a draft would be due on a high link
    assert base is not None and base.impact == item.impact and base.draft is not None


def _risk_predicted(item: DayItem, _base: DayItem | None) -> None:
    assert item.source == "predicted" and item.predicted is not None
    assert item.predicted.rank == 1 and item.predicted.p_late == 0.85


def _partial_split(item: DayItem, _base: DayItem | None) -> None:
    assert item.event.split_status == "split" and len(item.arrival.arrivals) == 2


def _ship_date(item: DayItem, _base: DayItem | None) -> None:
    assert item.event.date_kind == "ship" and item.arrival.shift_days == 3


def _medium_confidence(item: DayItem, _base: DayItem | None) -> None:
    assert item.event.match_confidence == "medium" and item.link_by_hand and item.draft is None


PROPERTIES: dict[str, Callable[[DayItem, DayItem | None], None]] = {
    "no_demand": _no_demand,
    "high_no_cover": _high_no_cover,
    "medium_poor_supplier": _poor_supplier,
    "ask_partial": _ask_partial,
    "low_confidence_link": _low_confidence,
    "risk_predicted": _risk_predicted,
    "partial_split": _partial_split,
    "ship_date": _ship_date,
    "medium_confidence": _medium_confidence,
}


@pytest.mark.parametrize("name", sorted(PROPERTIES))
def test_case_has_its_defining_property(packages: dict[str, ContractData], name: str) -> None:
    case = BY_NAME[name]
    item = _item(packages, case)
    base = None
    if case["package"] != DEFAULT_PACKAGE:
        base = _item(packages, {**case, "package": DEFAULT_PACKAGE})
    PROPERTIES[name](item, base)


# ---------------------------------------------------------------- regeneration
def test_cli_regenerates_the_file(package_dir: Path, tmp_path: Path) -> None:
    out = tmp_path / "cases.jsonl"
    assert cli.main(["eval-cases", "--data-dir", str(package_dir), "--out", str(out)]) == 0
    written = [json.loads(line) for line in out.read_text("utf-8").splitlines()]
    assert written == CASES


def test_fill_ins_complete_the_named_cases(package_dir: Path, tmp_path: Path) -> None:
    truth = load_cases(package_dir)
    for name in ("fan_out", "stock_short", "order_level"):
        del truth[name]
    with ContractData(package_dir) as data:
        cases = build_cases(data, truth, tmp_path)
    names = [c["name"] for c in cases]
    assert len(cases) == 20 and len(set(names)) == 20
    assert names[-len(NEW_CASES) :] == list(NEW_CASES)
    named = [c for c in cases if c["kind"] == "named"]
    fills = cases[len(named) : NAMED_TARGET]
    assert fills and all(c["kind"] == "new" and c["name"] not in truth for c in fills)
    assert all(c["name"] in truth for c in named)


@pytest.mark.usefixtures("silver")  # past the machine lock: the command's own refusal
def test_cli_and_copies_refuse_a_real_package(package_dir: Path, tmp_path: Path) -> None:
    real = tmp_path / "real"
    shutil.copytree(package_dir / cs.CONTRACT_DIR, real / cs.CONTRACT_DIR)
    manifest = real / cs.CONTRACT_DIR / cs.MANIFEST
    manifest.write_text(
        json.dumps({**json.loads(manifest.read_text("utf-8")), "synthetic": False}), "utf-8"
    )
    out = tmp_path / "cases.jsonl"
    assert cli.main(["eval-cases", "--data-dir", str(real), "--out", str(out)]) == 1
    assert not out.exists()
    with pytest.raises(CopyError):
        make_copy(real, tmp_path / "copy", COPY_KINDS[0], "1", 1, ("2025", "", "1", "1"))
