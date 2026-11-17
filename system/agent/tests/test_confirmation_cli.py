"""`innova-agent confirmation-check`: JSON in, the verdict out. Invented codes only."""

import json
from pathlib import Path

import pytest

from innova_agent.confirmation_cli import run

PO = [
    {
        "line_no": 1,
        "item": "KA-100",
        "qty_ordered": 10,
        "unit_price": 5.0,
        "discount_pct": 0,
        "d_original": "2025-03-10",
    }
]


@pytest.mark.parametrize(
    ("case", "line", "po_lines", "verdict"),
    [
        (
            "match",
            {
                "customer_item_code": "KA-100",
                "quantity": 10,
                "unit_price": 5.0,
                "delivery_date": "2025-03-10",
            },
            PO,
            "matched",
        ),
        (
            "late",
            {
                "customer_item_code": "KA-100",
                "quantity": 10,
                "unit_price": 5.0,
                "delivery_date": "2025-04-30",
            },
            PO,
            "mismatch",
        ),
        (
            "po_not_found",
            {"customer_item_code": "KA-100", "quantity": 10},
            None,
            "mismatch",
        ),
    ],
)
def test_run_gives_the_verdict(
    case: str, line: dict[str, object], po_lines: object, verdict: str
) -> None:
    out = run({"po_number": "T-1", "lines": [line], "po_lines": po_lines})
    assert out["verdict"] == verdict, case
    json.dumps(out, default=str)  # serialisable


def test_cli_prints_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from innova_agent.cli import main

    src = tmp_path / "c.json"
    src.write_text(
        json.dumps(
            {
                "lines": [
                    {
                        "customer_item_code": "KA-100",
                        "quantity": 10,
                        "unit_price": 5.0,
                        "delivery_date": "2025-03-10",
                    }
                ],
                "po_lines": PO,
            }
        )
    )
    assert main(["confirmation-check", str(src)]) == 0
    assert json.loads(capsys.readouterr().out)["verdict"] == "matched"
