"""`innova-agent import`: load the reference data the operational side refers to.

Reads DATA_DIR strictly read-only (DuckDB `read_only=True`, Parquet read in place) and upserts
into Postgres: supplier accounts, PO-line identities (key = a-s-n-r) and model scores keyed on
(a, s, n, r). The analytics facts themselves (dates, emails, links) stay in DATA_DIR and are read
by the read model as of a date, so no email text or names are copied into Postgres. Every run is
logged in `import_run` and the audit log; reruns are idempotent.
"""

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session

from innova_agent import audit, db
from innova_agent.machine import ensure_store_allowed

log = logging.getLogger(__name__)

ANALYTICS_DB = "innova_analytics.duckdb"
PREDICTIONS = "model/predictions_test.parquet"
BATCH = 5000
Rows = list[tuple[Any, ...]]


class ImportCheckError(RuntimeError):
    """DATA_DIR failed a pre-import check; nothing was written."""


@dataclass(frozen=True)
class ImportResult:
    run_id: int
    counts: dict[str, int]


def _read(data_dir: Path) -> tuple[Rows, Rows, Rows]:
    db_path = data_dir / ANALYTICS_DB
    if not db_path.is_file():
        raise ImportCheckError(f"{ANALYTICS_DB} not found in DATA_DIR")
    ensure_store_allowed(data_dir)  # MACHINE=laptop: synthetic only (innova_agent.machine)
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        suppliers = con.execute(
            "SELECT supplier, any_value(coalesce(supplier_group, left(supplier, 4))) "
            "FROM po_lines GROUP BY supplier"
        ).fetchall()
        lines = con.execute(
            "SELECT a || '-' || s || '-' || n || '-' || r, a, s, n, r, order_code, supplier, "
            "item, d_order, d_original FROM po_lines"
        ).fetchall()
        scores: Rows = []
        predictions = data_dir / PREDICTIONS
        if predictions.is_file():
            con.register("predictions", con.read_parquet(str(predictions)))
            columns = {r[0] for r in con.execute("DESCRIBE SELECT * FROM predictions").fetchall()}
            if not {"a", "s", "n", "r"} <= columns:
                raise ImportCheckError(
                    f"{PREDICTIONS} has no (a, s, n, r) key; re-export it with the full line key"
                )
            scores = con.execute(
                "SELECT a || '-' || s || '-' || n || '-' || r, p_late_order_time "
                "FROM predictions WHERE p_late_order_time IS NOT NULL"
            ).fetchall()
    finally:
        con.close()
    keys = {row[0] for row in lines}
    if len(keys) != len(lines):
        raise ImportCheckError("po_lines has duplicate (a, s, n, r) keys")
    missing = sum(1 for key, _ in scores if key not in keys)
    if missing:
        raise ImportCheckError(f"{missing} model scores have no matching PO line")
    if len({key for key, _ in scores}) != len(scores):
        raise ImportCheckError("model scores are not unique per (a, s, n, r)")
    return suppliers, lines, scores


def _upsert(conn: Connection, sql: str, rows: Rows, names: tuple[str, ...]) -> None:
    for start in range(0, len(rows), BATCH):
        chunk = [dict(zip(names, row, strict=True)) for row in rows[start : start + BATCH]]
        conn.execute(text(sql), chunk)


def run_import(data_dir: Path, actor: str) -> ImportResult:
    """Validate DATA_DIR, then upsert the reference tables in one transaction."""
    engine = db.get_engine()
    with engine.begin() as conn:
        run_id = int(
            conn.execute(
                text("INSERT INTO import_run (status) VALUES ('running') RETURNING id")
            ).scalar_one()
        )
    try:
        suppliers, lines, scores = _read(data_dir)
        with engine.begin() as conn:
            _upsert(
                conn,
                "INSERT INTO supplier_ref (account, supplier_group) VALUES (:account, :grp) "
                "ON CONFLICT (account) DO UPDATE SET supplier_group = EXCLUDED.supplier_group",
                suppliers,
                ("account", "grp"),
            )
            _upsert(
                conn,
                "INSERT INTO po_line_ref (key, a, s, n, r, order_code, supplier, item, d_order, "
                "need_date) VALUES (:key, :a, :s, :n, :r, :code, :supplier, :item, :d_order, "
                ":need) ON CONFLICT (key) DO UPDATE SET order_code = EXCLUDED.order_code, "
                "supplier = EXCLUDED.supplier, item = EXCLUDED.item, "
                "d_order = EXCLUDED.d_order, need_date = EXCLUDED.need_date",
                lines,
                ("key", "a", "s", "n", "r", "code", "supplier", "item", "d_order", "need"),
            )
            _upsert(
                conn,
                "INSERT INTO model_score (key, p_late_order_time) VALUES (:key, :p) "
                "ON CONFLICT (key) DO UPDATE SET p_late_order_time = EXCLUDED.p_late_order_time",
                scores,
                ("key", "p"),
            )
            counts = {
                table: int(conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one())  # noqa: S608
                for table in ("po_line_ref", "supplier_ref", "model_score")
            }
            expected = {
                "po_line_ref": len(lines),
                "supplier_ref": len(suppliers),
                "model_score": len(scores),
            }
            if counts != expected:
                raise ImportCheckError(f"row counts after import {counts} != source {expected}")
            conn.execute(
                text(
                    "UPDATE import_run SET status = 'succeeded', finished_at = now(), "
                    "counts = CAST(:counts AS JSONB) WHERE id = :id"
                ),
                {"counts": json.dumps(counts), "id": run_id},
            )
            with Session(bind=conn) as session:
                audit.record(
                    session, actor=actor, action="data.import", entity_type="import_run",
                    entity_id=str(run_id), details={"counts": counts},
                )  # fmt: skip
    except Exception as exc:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE import_run SET status = 'failed', finished_at = now(), error = :e "
                    "WHERE id = :id"
                ),
                {"e": type(exc).__name__, "id": run_id},
            )
        raise
    log.info("import finished", extra={"run_id": run_id, "counts": counts})
    return ImportResult(run_id=run_id, counts=counts)
