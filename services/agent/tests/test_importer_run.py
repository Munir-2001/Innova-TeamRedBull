"""`innova-agent import`: DATA_DIR (read-only) → Postgres reference tables, idempotent, counted."""

from pathlib import Path

import duckdb
import pytest
from sqlalchemy import text

from innova_agent import db
from innova_agent.fixtures.scenario import GeneratorConfig
from innova_agent.fixtures.writer import write_dataset
from innova_agent.importer.run import ImportCheckError, run_import

pytestmark = pytest.mark.db


@pytest.fixture(scope="module")
def data_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("import")
    write_dataset(GeneratorConfig(), out)
    return out


@pytest.fixture
def empty_refs(clean_db: str) -> None:
    with db.get_engine().begin() as conn:
        for table in ("model_score", "po_line_ref", "supplier_ref", "planner_assignment"):
            conn.execute(text(f"DELETE FROM {table}"))  # noqa: S608 - fixed table names


def _count(table: str) -> int:
    with db.get_engine().connect() as conn:
        return int(conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one())  # noqa: S608


def _source_counts(data_dir: Path) -> tuple[int, int, int]:
    con = duckdb.connect(str(data_dir / "innova_analytics.duckdb"), read_only=True)
    lines, suppliers = con.execute(
        "SELECT count(*), count(DISTINCT supplier) FROM po_lines"
    ).fetchone()  # type: ignore[misc]
    scores = con.execute(
        f"SELECT count(*) FROM read_parquet('{data_dir / 'model/predictions_test.parquet'}')"  # noqa: S608
    ).fetchall()[0][0]
    return int(lines), int(suppliers), int(scores)


def test_import_loads_counts_and_is_idempotent(data_dir: Path, empty_refs: None) -> None:
    lines, suppliers, scores = _source_counts(data_dir)

    first = run_import(data_dir, actor="test")
    second = run_import(data_dir, actor="test")

    assert (
        first.counts
        == second.counts
        == {
            "po_line_ref": lines,
            "supplier_ref": suppliers,
            "model_score": scores,
        }
    )
    assert (_count("po_line_ref"), _count("supplier_ref"), _count("model_score")) == (
        lines,
        suppliers,
        scores,
    )
    with db.get_engine().connect() as conn:
        runs = conn.execute(
            text("SELECT status, counts FROM import_run WHERE id IN (:a, :b) ORDER BY id"),
            {"a": first.run_id, "b": second.run_id},
        ).all()
        audited = conn.execute(
            text(
                "SELECT count(*) FROM audit_log WHERE action = 'data.import' "
                "AND entity_id IN (:a, :b)"
            ),
            {"a": str(first.run_id), "b": str(second.run_id)},
        ).scalar_one()
    assert [r.status for r in runs] == ["succeeded", "succeeded"]
    assert runs[0].counts["po_line_ref"] == lines
    assert audited == 2


def test_import_keys_scores_on_the_full_line_key(data_dir: Path, empty_refs: None) -> None:
    run_import(data_dir, actor="test")
    with db.get_engine().connect() as conn:
        orphans = conn.execute(
            text(
                "SELECT count(*) FROM model_score m LEFT JOIN po_line_ref l USING (key) "
                "WHERE l.key IS NULL"
            )
        ).scalar_one()
        keys_match = conn.execute(
            text(
                "SELECT bool_and(l.key = l.a || '-' || l.s || '-' || l.n || '-' || l.r) "
                "FROM po_line_ref l"
            )
        ).scalar_one()
    assert orphans == 0 and keys_match


def test_import_refuses_a_data_dir_without_keyed_scores(
    data_dir: Path, tmp_path: Path, empty_refs: None
) -> None:
    broken = tmp_path / "broken"
    write_dataset(GeneratorConfig(), broken)
    path = broken / "model/predictions_test.parquet"
    duckdb.sql(
        f"COPY (SELECT * EXCLUDE (a, s, n, r) FROM read_parquet('{path}')) "  # noqa: S608
        f"TO '{path}.tmp' (FORMAT parquet)"
    )
    Path(f"{path}.tmp").replace(path)

    with pytest.raises(ImportCheckError, match=r"\(a, s, n, r\)"):
        run_import(broken, actor="test")
    assert _count("po_line_ref") == 0  # nothing half-imported


def test_planner_assignments_start_empty(empty_refs: None) -> None:
    assert _count("planner_assignment") == 0
