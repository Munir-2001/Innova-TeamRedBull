# Shared · checks of the links step: coverage, source mix, MRP vs as-built agreement, leak
#   checks (counts and quantiles only, never names), as the reference's `checks` list prints them.
# Input -> output: events + supply_demand_links -> named counts for report.md.
# Called by: shared/engine/run.py.
"""The reference's `checks` of `build_supply_demand_links.py` (docs/silver/2026-10-30/pipeline),
and the per-event summary they read."""

import duckdb
import pyarrow as pa

_EVENT_SUMMARY_SQL = """
    SELECT e.event_id, e.as_of, e.item, e.new_date, e.slip_days_vs_original,
           count(DISTINCT (l.pa, l.pn)) FILTER (WHERE l.demand_source = 'as_built') AS prod_orders,
           count(DISTINCT (l.ca, l.cn, l.cr)) FILTER (WHERE l.ca IS NOT NULL
                 AND l.customer_link_source <> 'already_shipped') AS customer_lines,
           count(DISTINCT (l.pa, l.pn)) FILTER (WHERE l.demand_source = 'as_built'
                 AND l.need_before_new_date) AS prod_orders_before_new_date,
           count(DISTINCT (l.ca, l.cn, l.cr)) FILTER (WHERE l.ca IS NOT NULL
                 AND l.need_before_new_date AND l.customer_link_source <> 'already_shipped')
             AS customer_lines_before_new_date,
           count(DISTINCT l.customer) AS customers,
           count(*) FILTER (WHERE l.demand_source = 'bom') AS bom_demands,
           min(l.need_date) AS earliest_need, min(l.customer_due) AS earliest_customer_due,
           count(*) FILTER (WHERE l.need_date < e.new_date) AS needs_before_new_date,
           max(l.level) AS max_level
    FROM events e LEFT JOIN links l USING (event_id) GROUP BY ALL ORDER BY e.event_id"""


def event_summary(con: duckdb.DuckDBPyConnection, events: pa.Table, links: pa.Table) -> pa.Table:
    """Per event: production orders / customer lines affected, earliest need and due date."""
    con.register("events", events)
    con.register("links", links)
    return con.sql(_EVENT_SUMMARY_SQL).to_arrow_table()


def link_checks(
    con: duckdb.DuckDBPyConnection, events: pa.Table, links: pa.Table
) -> list[tuple[str, object]]:
    """The reference's `checks`: coverage, source mix, MRP vs as-built agreement, leak checks.
    Names and values as the script prints them (counts and quantiles only, never names)."""
    con.register("events", events)
    con.register("links", links)
    con.execute(f"CREATE OR REPLACE TEMP TABLE event_summary AS {_EVENT_SUMMARY_SQL}")  # noqa: S608

    def q(sql: str) -> list[tuple[object, ...]]:
        return con.execute(sql).fetchall()

    return [
        ("events", q("SELECT count(*) FROM events")[0][0]),
        (
            "links rows / events with any link",
            q("SELECT count(*), count(DISTINCT event_id) FROM links")[0],
        ),
        (
            "events with >=1 production order / >=1 customer line",
            q(
                "SELECT count(*) FILTER (WHERE prod_orders > 0), "
                "count(*) FILTER (WHERE customer_lines > 0) FROM event_summary"
            )[0],
        ),
        (
            "events with a need before the new date (potential shortage, stock unknown)",
            q("SELECT count(*) FILTER (WHERE needs_before_new_date > 0) FROM event_summary")[0][0],
        ),
        (
            "prod orders per event p50/p90/max",
            q(
                "SELECT quantile_cont(prod_orders, 0.5), quantile_cont(prod_orders, 0.9), "
                "max(prod_orders) FROM event_summary"
            )[0],
        ),
        (
            "customer lines per event p50/p90/max",
            q(
                "SELECT quantile_cont(customer_lines, 0.5), quantile_cont(customer_lines, 0.9), "
                "max(customer_lines) FROM event_summary"
            )[0],
        ),
        (
            "links by demand_source / customer_link_source",
            q(
                "SELECT demand_source, customer_link_source, count(*) FROM links "
                "GROUP BY 1, 2 ORDER BY 3 DESC"
            ),
        ),
        ("links by level", q("SELECT level, count(*) FROM links GROUP BY 1 ORDER BY 1")),
        (
            "MRP vs as-built agreement where both exist",
            q(
                "SELECT count(*) FILTER (WHERE both_links), "
                "count(*) FILTER (WHERE mrp_agrees_as_built) FROM links"
            )[0],
        ),
        (
            "leak check: production orders created after as_of (must be 0)",
            q("SELECT count(*) FROM links WHERE p_order > as_of")[0][0],
        ),
        (
            "leak check: completed/shipped before as_of (must be 0)",
            q(
                "SELECT count(*) FROM links WHERE t_prod_completed <= as_of "
                "OR (t_customer_shipped <= as_of AND customer_link_source <> 'already_shipped')"
            )[0][0],
        ),
        (
            "prod orders / customer lines needing the item BEFORE the new date, "
            "per event p50/p90/max",
            q(
                "SELECT quantile_cont(prod_orders_before_new_date, 0.5), "
                "quantile_cont(prod_orders_before_new_date, 0.9), "
                "max(prod_orders_before_new_date), "
                "quantile_cont(customer_lines_before_new_date, 0.5), "
                "quantile_cont(customer_lines_before_new_date, 0.9), "
                "max(customer_lines_before_new_date) FROM event_summary"
            )[0],
        ),
        ("confidence", q("SELECT confidence, count(*) FROM links GROUP BY 1 ORDER BY 2 DESC, 1")),
        # Not in the reference: where two allocated demands share a need date, the allocation
        # order (and so the cover dates) depends on the tie-break; the report shows how many
        # events could differ from the reference for that reason.
        (
            "events with tied need dates among level-1/bom demands",
            q(
                "SELECT count(DISTINCT event_id) FROM ("
                "SELECT event_id, need_date FROM links "
                "WHERE (level = 1 OR demand_source = 'bom') AND need_date IS NOT NULL "
                "GROUP BY 1, 2 HAVING count(*) >= 2)"
            )[0][0],
        ),
        # Not in the reference: the app keys planner decisions by event_key; a key shared by two
        # events (two line events on one email line) would show a decision on both. Counted,
        # not raised, so a night with such data still publishes; expected 0.
        (
            "events sharing an event_key",
            q(
                "SELECT coalesce(sum(n), 0) FROM (SELECT count(*) AS n FROM events "
                "GROUP BY event_key HAVING count(*) > 1)"
            )[0][0],
        ),
    ]
