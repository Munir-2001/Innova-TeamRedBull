"""Phase 1 gate on the REAL export (skipped when the data folder is absent).

Counts and keys only: nothing here prints or asserts on email text or names. The at-risk check
re-implements the documented rules (data dictionary §2/§4, spec §2) in plain SQL on DuckDB, with
its own Italian working-day calendar, and compares the resulting key set with the app's list.
"""

import os
import time
from datetime import date, timedelta
from pathlib import Path

import duckdb
import holidays
import pytest

from innova_agent.config import Settings
from innova_agent.readmodel.config import RulesConfig
from innova_agent.readmodel.service import ReadService
from innova_agent.readmodel.store import DataStore

REAL = Path(os.environ.get("INNOVA_REAL_DATA_DIR", "~/Downloads/Innova_Work")).expanduser()
# Real data opens only on MACHINE=silver (innova_agent.machine): skipped on a laptop, even when a
# real folder happens to be present there.
pytestmark = pytest.mark.skipif(
    Settings().machine != "silver" or not (REAL / "innova_analytics.duckdb").is_file(),
    reason="real DATA_DIR not present, or not MACHINE=silver",
)

GATE = {date(2025, 3, 31): 3332, date(2025, 6, 30): 3146, date(2025, 9, 30): 3026}
PROMISE_EVENTS = (
    "order_confirmation",
    "new_delivery_date",
    "delay_notice",
    "shipping_notice",
    "arrival_notice",
    "partial_delivery",
    "anticipation",
)


@pytest.fixture(scope="module")
def service() -> ReadService:
    return ReadService(DataStore(REAL), RulesConfig())


@pytest.fixture(scope="module")
def duck() -> duckdb.DuckDBPyConnection:
    """Independent connection: analytics DB read-only, email files read in place."""
    con = duckdb.connect()
    con.execute(f"ATTACH '{REAL / 'innova_analytics.duckdb'}' AS a (READ_ONLY)")
    start, end = date(2023, 1, 1), date(2027, 12, 31)
    it_holidays = holidays.country_holidays("IT", years=range(start.year, end.year + 1))
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    rows = [(d, d.weekday() < 5 and d not in it_holidays) for d in days]
    con.execute("CREATE TABLE cal (d DATE, working BOOLEAN)")
    con.executemany("INSERT INTO cal VALUES (?, ?)", rows)
    # idx(d) = working days up to and including d, so wd in (a, b] = idx(b) - idx(a).
    con.execute("CREATE TABLE wd AS SELECT d, sum(working::INT) OVER (ORDER BY d) AS idx FROM cal")
    return con


def _wd(a: str, b: str) -> str:
    return f"((SELECT idx FROM wd WHERE d = {b}) - (SELECT idx FROM wd WHERE d = {a}))"


def independent_at_risk(con: duckdb.DuckDBPyConnection, as_of: date) -> set[str]:
    cfg = RulesConfig()
    em = f"read_parquet('{REAL / 'emails/emails.parquet'}')"
    an = f"read_parquet('{REAL / 'emails/email_annotations.parquet'}')"
    lk = f"read_parquet('{REAL / 'emails/email_order_links.parquet'}')"
    nt = f"read_parquet('{REAL / 'emails/email_llm_notes.parquet'}')"
    pr = f"read_parquet('{REAL / 'model/predictions_test.parquet'}')"
    events = ", ".join(f"'{e}'" for e in PROMISE_EVENTS)
    sql = f"""
    WITH lines AS (
        SELECT a || '-' || s || '-' || n || '-' || r AS key, a, s, n, r, item, d_order,
               d_original AS need, d_received, d_first_receipt, closed_flag
        FROM a.po_lines),
    open_lines AS (
        SELECT * FROM lines
        WHERE d_order <= $as_of
          AND (d_received > $as_of OR (d_received IS NULL AND closed_flag = 'C'))),
    notes AS (
        SELECT * FROM {nt}
        QUALIFY row_number() OVER (PARTITION BY email_id ORDER BY processed_at DESC) = 1),
    mail AS (
        SELECT e.i::BIGINT AS email_id, try_cast(e."date" AS TIMESTAMPTZ) AS sent_at,
               coalesce(x.direction, 'other') AS direction,
               CASE WHEN x.direction = 'supplier_to_innova'
                    THEN coalesce(t.event_type, x.event_type) ELSE x.event_type END AS event,
               t.new_delivery_date, t.affects_delivery
        FROM {em} e LEFT JOIN {an} x ON x.email_id = e.i LEFT JOIN notes t ON t.email_id = e.i),
    line_mail AS (
        SELECT DISTINCT o.key, m.*, CAST(m.sent_at AS DATE) AS sent_on
        FROM {lk} k
        JOIN open_lines o ON o.a = k.a AND o.s = k.s AND o.n = k.n
             AND (k.items IS NULL OR list_contains(string_split(k.items, '|'), o.item))
        JOIN mail m ON m.email_id = k.email_id
        WHERE CAST(m.sent_at AS DATE) <= $as_of),
    promise_pts AS (
        SELECT lm.key, lm.sent_at, lm.email_id, lm.new_delivery_date AS p
        FROM line_mail lm JOIN open_lines o USING (key)
        WHERE lm.direction = 'supplier_to_innova' AND lm.event IN ({events})
          AND coalesce(lm.affects_delivery, '') <> 'no' AND lm.new_delivery_date IS NOT NULL
          AND lm.new_delivery_date BETWEEN o.d_order - INTERVAL 60 DAY
                                       AND o.d_order + INTERVAL 730 DAY),
    dedup AS (
        SELECT *, lag(p) OVER (PARTITION BY key ORDER BY sent_at, email_id) AS prev_p
        FROM promise_pts),
    kept AS (SELECT * FROM dedup WHERE prev_p IS NULL OR prev_p <> p),
    ranked AS (
        SELECT key, p, row_number() OVER (PARTITION BY key ORDER BY sent_at DESC, email_id DESC)
               AS rn FROM kept),
    promise AS (
        SELECT key, max(p) FILTER (WHERE rn = 1) AS p, max(p) FILTER (WHERE rn = 2) AS prev
        FROM ranked GROUP BY key),
    shipped AS (
        SELECT key FROM line_mail WHERE event IN ('shipping_notice', 'arrival_notice')
        UNION SELECT key FROM open_lines WHERE d_first_receipt <= $as_of),
    scored AS (
        SELECT o.*, pm.p, pm.prev, round(pr.p_late_order_time * 100) AS score,
               o.key IN (SELECT key FROM shipped) AS is_shipped
        FROM open_lines o
        LEFT JOIN promise pm USING (key)
        LEFT JOIN {pr} pr ON pr.a = o.a AND pr.s = o.s AND pr.n = o.n AND pr.r = o.r),
    st AS (
        SELECT key, score, {_wd("$as_of", "need")} AS need_wd,
          CASE WHEN is_shipped THEN 'shipped'
               WHEN $as_of > coalesce(p, need) THEN 'overdue'
               WHEN p IS NULL THEN CASE WHEN {_wd("d_order", "$as_of")} < {cfg.no_confirmation_wd}
                                        THEN 'ordered' ELSE 'awaiting_confirmation' END
               WHEN {_wd("need", "p")} > 0 THEN 'confirmed_late'
               WHEN (prev IS NOT NULL AND p > prev) OR score >= {cfg.high_risk_score}
                    THEN 'at_risk'
               ELSE 'confirmed_on_time' END AS state
        FROM scored)
    SELECT key FROM st
    WHERE state IN ('confirmed_late', 'at_risk', 'overdue')
       OR (state IN ('ordered', 'awaiting_confirmation') AND need_wd <= {cfg.horizon_wd})
       OR (state <> 'shipped' AND score >= {cfg.at_risk_score})
    """
    return {row[0] for row in con.execute(sql, {"as_of": as_of}).fetchall()}


@pytest.mark.parametrize(("as_of", "expected"), sorted(GATE.items()))
def test_open_and_later_received_counts(service: ReadService, as_of: date, expected: int) -> None:
    views = service.open_views(as_of)
    later = [v for v in views if v.facts.d_received is not None and v.facts.d_received > as_of]
    assert len(later) == expected


@pytest.mark.parametrize("as_of", sorted(GATE))
def test_at_risk_list_equals_independent_sql(
    service: ReadService, duck: duckdb.DuckDBPyConnection, as_of: date
) -> None:
    app = {row.key for row in service.lines(as_of, scope="at_risk", limit=100_000).items}
    sql = independent_at_risk(duck, as_of)
    assert app, "at-risk list must not be empty on the real data"
    assert app == sql, f"only in app: {len(app - sql)}, only in SQL: {len(sql - app)}"


def test_no_scores_before_the_model_period(service: ReadService) -> None:
    views = service.open_views(date(2025, 3, 31))
    assert views and all(v.risk_score is None for v in views)


@pytest.mark.parametrize("as_of", sorted(GATE))
def test_lists_answer_in_under_a_second(service: ReadService, as_of: date) -> None:
    service.lines(as_of, scope="at_risk")  # warm the per-as_of cache like a first page view
    start = time.perf_counter()
    service.lines(date(2025, 1, 15) if as_of.month == 3 else as_of, scope="at_risk")
    assert time.perf_counter() - start < 1.0


@pytest.mark.parametrize("as_of", sorted(GATE))
def test_no_real_response_contains_facts_after_as_of(service: ReadService, as_of: date) -> None:
    iso = as_of.isoformat()
    rows = service.lines(as_of, scope="at_risk", limit=200).items
    assert rows
    for row in rows:
        detail = service.line_detail(row.key, as_of)
        assert detail is not None
        d = detail.model_dump(mode="json")
        assert d["received_on"] is None or d["received_on"] <= iso
        assert all(p["known_on"] <= iso for p in d["promises"])
        assert all(t["at"][:10] <= iso for t in d["timeline"])
        assert d["last_email"] is None or d["last_email"]["sent_at"][:10] <= iso
    for item in service.inbox(as_of).model_dump(mode="json")["items"]:
        assert all(e["sent_at"][:10] <= iso for e in item["emails"])
    for item in service.followups(as_of, "to_approve").model_dump(mode="json")["items"]:
        assert item["created_on"] <= iso
        assert all(t["sent_at"][:10] <= iso for t in item["thread"])


def test_impact_coverage_is_reported(service: ReadService) -> None:
    """Plan expects ≈63% (production) / ≈57% (customer) at 2025-06-30; reported, not tuned."""
    as_of = date(2025, 6, 30)
    later = [
        v for v in service.open_views(as_of) if v.facts.d_received and v.facts.d_received > as_of
    ]
    prod = sum(v.facts.prod_orders > 0 for v in later) / len(later)
    cust = sum(v.facts.customer_lines > 0 for v in later) / len(later)
    print(f"\nimpact coverage at {as_of}: production {prod:.1%}, customer {cust:.1%}")
    assert 0.40 <= prod <= 0.75 and 0.35 <= cust <= prod
