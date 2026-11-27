"""The engine behind the confirmation reply (`pipeline/confirmation.py`) on the synthetic package
and its synthetic confirmations store: which PO lines of a date difference the engine runs on
(table-driven skip rules), and its answer as of the email day. Counts and kinds only."""

import datetime as dt
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from innova_agent.fixtures.confirmations import seed_confirmations
from innova_agent.pipeline.confirmation import date_impacts, late_lines
from steps.s03_po_line.confirmations_nightly import CHECK_VERSION
from steps.s03_po_line.confirmations_store import ConfirmationsStore, result_from_json
from steps.shared.data.contract_data import ContractData

FAR = dt.date(2100, 1, 1)


@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("confirmation-engine")
    write_contract(ChainConfig(), out)
    return out


@pytest.fixture(scope="module")
def data(package_dir: Path) -> Iterator[ContractData]:
    opened = ContractData(package_dir)
    yield opened
    opened.close()


@pytest.fixture(scope="module")
def date_check(package_dir: Path, tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """The stored check of the synthetic `date` case (a confirmed date 20 days late)."""
    path = tmp_path_factory.mktemp("store") / "confirmations.duckdb"
    seed_confirmations(package_dir, path)
    with ConfirmationsStore.read_only(path) as store:
        rows = store.latest_checks(FAR, CHECK_VERSION)
    return next(r for r in rows if r["fields"] == "date")


def _mismatch(check: dict[str, Any]) -> dict[str, Any]:
    [m] = result_from_json(check["result_json"])["mismatches"]
    return dict(m)


@pytest.mark.parametrize(
    ("change", "check_change", "want"),
    [
        ({}, {}, 1),
        ({"po_line_no": [1, 1]}, {}, 1),  # one line counted once
        ({"confirmed_value": "same"}, {}, 0),  # not later than the line's own date
        ({"confirmed_value": "earlier"}, {}, 0),
        ({"confirmed_value": "—"}, {}, 0),  # unreadable
        ({"po_line_no": [999]}, {}, 0),  # no such line
        ({"kind": "price"}, {}, 0),  # not a date difference
        ({}, {"po_a": None}, 0),  # no order key
        ({}, {"po_n": "99999999"}, 0),  # another order
    ],
    ids=[
        "as stored",
        "line twice",
        "same date",
        "earlier",
        "unreadable",
        "unknown line",
        "not a date",
        "no order",
        "other order",
    ],
)
def test_lines_the_engine_runs_on(
    data: ContractData,
    date_check: dict[str, Any],
    change: dict[str, Any],
    check_change: dict[str, Any],
    want: int,
) -> None:
    m = _mismatch(date_check)
    po = m["po_value"]
    original = dt.date(int(po[6:]), int(po[3:5]), int(po[:2]))
    if change.get("po_line_no") == [1, 1]:
        change = {"po_line_no": [m["po_line_no"][0]] * 2}
    words = {
        "same": po,
        "earlier": (original - dt.timedelta(days=3)).strftime("%d/%m/%Y"),
    }
    if change.get("confirmed_value") in words:
        change = {"confirmed_value": words[change["confirmed_value"]]}
    lines = late_lines(data, {**date_check, **check_change}, [{**m, **change}])
    assert len(lines) == want
    for _no, line, confirmed in lines:
        assert line["d_original"] == original and confirmed > original
        assert line["d_order"] <= date_check["sent_date"]


def test_the_engine_answers_as_of_the_email_day(
    data: ContractData, date_check: dict[str, Any]
) -> None:
    m = _mismatch(date_check)
    impacts = date_impacts(data, date_check, [m])
    assert list(impacts) == m["po_line_no"]
    [impact] = impacts.values()
    assert impact.action in ("accept", "chase", "ask_partial", "chase_and_reconfirm_customers")
    assert impact.prod_orders_hit >= 0 and impact.customer_lines_hit >= 0
    if impact.action == "accept":
        assert impact.customer_lines_hit == 0
    # the same input, the same answer (cached pseudo-events or not)
    assert date_impacts(data, date_check, [m]) == impacts
    assert date_impacts(data, date_check, [{**m, "kind": "quantity"}]) == {}
