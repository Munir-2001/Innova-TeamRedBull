"""The proposal's one-line reason (#12, presentation only): built from the worst link, IT and EN,
dates dd/mm/yyyy, the customer margin including T2. Table-driven on hand-built links (synthetic
codes only)."""

from datetime import date
from typing import Any

import pytest

from innova_agent.api.localize import Localized, customer_code, reason_line_of, worst_link
from innova_agent.tools.models import ImpactLink

D = date
ARRIVES = D(2025, 11, 19)


def lk(**over: Any) -> ImpactLink:
    row: dict[str, Any] = {
        **dict.fromkeys(ImpactLink.model_fields),
        "level": 1,
        "demand_source": "as_built",
        "pa": "2025",
        "pn": "1234",
        "prod_code": "H2025 /1234",
        "need_date": D(2025, 11, 12),
        "delay_days": 7,
        "ca": "2025",
        "cn": "500",
        "cr": "1",
        "customer_slack": -3.0,
        "hit": True,
        "t2_days": 0,
        "t2_source": "none",
        "delay_working_days": 0,
    }
    row.update(over)
    return ImpactLink.model_validate(row)


@pytest.mark.parametrize(
    ("links", "expected"),
    [
        ((), None),
        ((lk(hit=False),), None),
        # the most negative margin wins, whatever the order
        ((lk(pn="1", customer_slack=-1.0), lk(pn="2", customer_slack=-5.0)), "2"),
        # a tie on the margin: the earliest need date
        (
            (
                lk(pn="1", customer_slack=-5.0, need_date=D(2025, 11, 20)),
                lk(pn="2", customer_slack=-5.0, need_date=D(2025, 11, 10)),
            ),
            "2",
        ),
        # no customer late: the earliest hit need date
        (
            (
                lk(pn="1", customer_slack=4.0, need_date=D(2025, 11, 20)),
                lk(pn="2", customer_slack=None, need_date=D(2025, 11, 8)),
                lk(pn="3", hit=False, need_date=D(2025, 11, 1)),
            ),
            "2",
        ),
        # a late customer beats an earlier need that holds
        (
            (
                lk(pn="1", customer_slack=2.0, need_date=D(2025, 11, 1)),
                lk(pn="2", customer_slack=-1.0, need_date=D(2025, 11, 30)),
            ),
            "2",
        ),
    ],
)
def test_worst_link(links: tuple[ImpactLink, ...], expected: str | None) -> None:
    found = worst_link(links)
    assert (found.pn if found else None) == expected


@pytest.mark.parametrize(
    ("link", "expected"),
    [
        (
            lk(),
            Localized(
                it="Serve all'ordine di produzione H2025 /1234 il 12/11/2025, arriva il "
                "19/11/2025, margine cliente −3 giorni.",
                en="Needed by production order H2025 /1234 on 12/11/2025, arrives 19/11/2025, "
                "customer margin −3 days.",
            ),
        ),
        (
            lk(customer_slack=-1.0, t2_days=2, t2_source="median"),
            Localized(
                it="Serve all'ordine di produzione H2025 /1234 il 12/11/2025, arriva il "
                "19/11/2025, margine cliente −1 giorno (spedizione 2 gg inclusa).",
                en="Needed by production order H2025 /1234 on 12/11/2025, arrives 19/11/2025, "
                "customer margin −1 day (incl. 2 d to ship).",
            ),
        ),
        (
            lk(customer_slack=2.0),
            Localized(
                it="Serve all'ordine di produzione H2025 /1234 il 12/11/2025, arriva il "
                "19/11/2025, margine cliente +2 giorni.",
                en="Needed by production order H2025 /1234 on 12/11/2025, arrives 19/11/2025, "
                "customer margin +2 days.",
            ),
        ),
        (
            lk(customer_slack=None, customer_link_source="none", ca=None, cn=None, cr=None),
            Localized(
                it="Serve all'ordine di produzione H2025 /1234 il 12/11/2025, arriva il "
                "19/11/2025.",
                en="Needed by production order H2025 /1234 on 12/11/2025, arrives 19/11/2025.",
            ),
        ),
        (
            lk(
                demand_source="bom",
                pa=None,
                pn=None,
                prod_code=None,
                customer_slack=-9.0,
                t2_days=2,
                t2_source="median",
            ),
            Localized(
                it="Serve alla riga cliente R202500000500 /1 (da distinta) il 12/11/2025, "
                "arriva il 19/11/2025, margine cliente −9 giorni (spedizione 2 gg inclusa).",
                en="Needed for customer line R202500000500 /1 (from the BOM) on 12/11/2025, "
                "arrives 19/11/2025, customer margin −9 days (incl. 2 d to ship).",
            ),
        ),
    ],
)
def test_reason_line_text(link: ImpactLink, expected: Localized) -> None:
    assert reason_line_of((link,), ARRIVES) == expected


def test_reason_line_without_arrival_or_hit() -> None:
    text = reason_line_of((lk(customer_slack=0.0),), None)
    assert text is not None
    assert text.it.endswith("il 12/11/2025, margine cliente 0 giorni.")
    assert reason_line_of((lk(hit=False),), ARRIVES) is None


@pytest.mark.parametrize(
    ("ca", "cn", "cr", "expected"),
    [
        ("2025", "500", "1", "R202500000500 /1"),
        ("2025", "X12", "2", "R2025X12 /2"),
        (None, "1", "1", None),
    ],
)
def test_customer_code(ca: str | None, cn: str, cr: str, expected: str | None) -> None:
    assert customer_code(lk(ca=ca, cn=cn, cr=cr)) == expected
