"""Phase 4 gate on the REAL export: supplier KPIs at 2025-06-30 equal independent SQL for the
three suppliers with the most open lines (counts and rates only; skipped without the data)."""

from collections import Counter
from datetime import date

import duckdb

from innova_agent.readmodel.service import ReadService
from tests.test_gate1_real_data import REAL, duck, independent_at_risk, pytestmark, service  # noqa: F401

AS_OF = date(2025, 6, 30)


def _sql_kpis(con: duckdb.DuckDBPyConnection, account: str) -> dict[str, object]:
    open_lines, received, late = con.execute(
        """SELECT
             count(*) FILTER (WHERE d_order <= $d AND (d_received > $d
                              OR (d_received IS NULL AND closed_flag = 'C'))),
             count(*) FILTER (WHERE d_order <= $d AND d_received <= $d),
             count(*) FILTER (WHERE d_order <= $d AND d_received <= $d
                              AND d_received - d_original > 7)
           FROM a.po_lines WHERE supplier = $s""",
        {"d": AS_OF, "s": account},
    ).fetchall()[0]
    return {
        "open_lines": open_lines,
        "received_lines": received,
        "late_rate": round(late / received, 3) if received else None,  # app precision
    }


def test_supplier_kpis_match_independent_sql(
    service: ReadService,  # noqa: F811
    duck: duckdb.DuckDBPyConnection,  # noqa: F811
) -> None:
    rows = {r.account: r for r in service.suppliers(AS_OF).items}
    top = [acc for acc, _ in Counter({a: r.open_lines for a, r in rows.items()}).most_common(3)]
    at_risk_keys = independent_at_risk(duck, AS_OF)
    for account in top:
        row = rows[account]
        sql = _sql_kpis(duck, account)
        assert row.open_lines == sql["open_lines"]
        assert row.received_lines == sql["received_lines"]
        assert row.late_rate == sql["late_rate"]
        sql_at_risk = duck.execute(
            "SELECT count(*) FROM a.po_lines WHERE supplier = $s "
            "AND a || '-' || s || '-' || n || '-' || r IN (SELECT unnest($k::VARCHAR[]))",
            {"s": account, "k": sorted(at_risk_keys)},
        ).fetchall()[0][0]
        assert row.at_risk == sql_at_risk
        print(f"\n{account}: open {row.open_lines}, at risk {row.at_risk}, "
              f"received {row.received_lines}, late {row.late_rate:.1%}")  # fmt: skip
