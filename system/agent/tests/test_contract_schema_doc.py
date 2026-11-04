"""The exported schema document equals the code: silver writes the real package from it."""

from pathlib import Path

from innova_agent.cli import main
from innova_agent.contract import schema as cs
from innova_agent.contract.export_schema import render

REPO = Path(__file__).resolve().parents[3]
DOC = REPO / "docs" / "reference" / f"contract_v{cs.CONTRACT_VERSION}_schema.md"


def test_schema_doc_is_current() -> None:
    assert DOC.is_file(), f"run: innova-agent contract-schema --out {DOC}"
    assert DOC.read_text("utf-8") == render(), "contract_v3_schema.md is stale; regenerate"


def test_render_lists_every_table_column_and_manifest_field() -> None:
    text = render()
    for spec in cs.TABLES:
        assert f"## {spec.name}" in text
        for column, _kind in spec.columns:
            assert f"| {column} |" in text
    for field in ("contract_version", "synthetic", "export_date", "row_counts"):
        assert field in text
    assert f'must equal `"{cs.CONTRACT_VERSION}"`' in text
    assert "stock_projection.parquet` (optional" in text


def test_cli_contract_schema_writes_the_file(tmp_path: Path) -> None:
    out = tmp_path / "schema.md"
    assert main(["contract-schema", "--out", str(out)]) == 0
    assert out.read_text("utf-8") == render()
