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
        (
            "nothing_to_compare",
            {"customer_item_code": "KA-100"},
            PO,
            "not_checked",
        ),
    ],
)
def test_run_gives_the_verdict(
    case: str, line: dict[str, object], po_lines: object, verdict: str
) -> None:
    out = run({"po_number": "T-1", "lines": [line], "po_lines": po_lines})
    assert out["verdict"] == verdict, case
    statuses = [c["status"] for c in out["checks"]]
    assert (out["n_ok"], out["n_unknown"]) == (statuses.count("ok"), statuses.count("unknown"))
    assert out["text_verified"] is True
    json.dumps(out, default=str)  # serialisable


LINE = {"customer_item_code": "KA-100", "quantity": 10, "unit_price": 5.0}


@pytest.mark.parametrize(
    ("case", "pdf_text", "text_verified", "n_ok"),
    [
        ("no_pdf_text", None, True, 2),
        ("scanned_pdf", "", False, 2),
        ("text_layer", "KA-100 valve 10 pcs at 5,00 EUR each " * 3, True, 2),
        # the values are not in the text: both are cleared, so nothing is compared
        ("text_layer_without_the_values", "order confirmation " * 6, True, 0),
    ],
)
def test_run_passes_the_text_layer_as_text_verified(
    case: str, pdf_text: str | None, text_verified: bool, n_ok: int
) -> None:
    payload: dict[str, object] = {"lines": [LINE], "po_lines": PO}
    if pdf_text is not None:
        payload["pdf_text"] = pdf_text
    out = run(payload)
    assert (out["text_verified"], out["n_ok"]) == (text_verified, n_ok), case
    # the line has no date: quantity and price match, the date is not compared
    assert out["verdict"] == ("to_check" if n_ok else "not_checked"), case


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


def test_run_ignores_fields_the_check_sets_itself() -> None:
    line = {**LINE, "unread_updates": ["quantity"], "pdf_values": [["quantity", "1"]]}
    out = run({"lines": [line], "po_lines": PO})
    (conf,) = out["confirmation_lines"]
    assert (conf["unread_updates"], conf["pdf_values"]) == ((), ())
    assert (out["verdict"], out["n_ok"]) == ("to_check", 2)


def test_run_reports_an_unreadable_email_update() -> None:
    update = {"field": "quantity", "new_value": "some", "item_code": "KA-100", "quote": "q-1"}
    out = run({"lines": [LINE], "po_lines": PO, "email_updates": [update]})
    (conf,) = out["confirmation_lines"]
    assert (conf["quantity"], conf["unread_updates"]) == (10, ("quantity",))
    statuses = {c["field"]: c["status"] for c in out["checks"]}
    assert statuses == {"Quantity": "unknown", "Unit price": "ok", "Delivery date": "unknown"}


@pytest.mark.parametrize(
    ("case", "line_amount", "line_value", "status"),
    [
        ("neither", None, None, "unknown"),
        ("both", 90.0, 90.0, "ok"),
        ("only_the_confirmation", 90.0, None, "unknown"),
        ("only_the_po", None, 90.0, "unknown"),
    ],
)
def test_run_passes_the_amounts_only_when_given(
    case: str, line_amount: float | None, line_value: float | None, status: str
) -> None:
    # 10.00 less 10% on the PO; the supplier prints the net 9.00 next to the same discount
    line: dict[str, object] = {**LINE, "unit_price": 9.0, "discount_pct": 10}
    po_line: dict[str, object] = {**PO[0], "unit_price": 10.0, "discount_pct": 10}
    if line_amount is not None:
        line["line_amount"] = line_amount
    if line_value is not None:
        po_line["line_value"] = line_value
    out = run({"lines": [line], "po_lines": [po_line]})
    assert out["confirmation_lines"][0]["line_amount"] == line_amount, case
    (price,) = [c for c in out["checks"] if c["field"] == "Unit price"]
    assert price["status"] == status, case
    assert len([n for n in out["notes"] if "basis `unknown`" in n]) == (
        (line_amount is None) + (line_value is None)
    ), case
