# Shared (steps 5-7): checks every run: no negative short qty, no over-allocation, slack
#   recomputes, nothing after as_of.
# Input -> output: engine tables -> named problems.
# Called by: shared/engine/run.py.
"""Invariants of the reference engine's outputs (CLAUDE.md, "The chain").

Each check is one SQL statement that counts the rows breaking one rule, run with DuckDB over the
four Arrow tables (`events`, `links`, `impact_links`, `impact_events`). The report names the rule
and the count only: never a row, a code or a name.

The rules recompute what `build_impact_v0.py` derives from its own columns:
- `customer_slack` = (customer_due - new_completion).days - t2_days for as-built demand,
  -delay_days - t2_days for BOM demand, and only where the customer link is real (not
  `already_shipped` / `none`); `t2_days` >= 0, 0 with `t2_source = 'none'` and on every link
  without a slack (post-parity margin, `reference.margin`; 0 everywhere with MARGIN_T2=off)
- `new_completion` = d_plan_end + delay_days; `hit` = delay_days > 0
- per event: `demands` = its impact_links rows, `demands_hit` = its hit rows, `max_delay_days` =
  the largest delay, `priority` = round((1 + customer_lines_hit) * (1 + max_delay_days) /
  max(days from as_of to the earliest hit need, 1), 3); without a hit `accept` and a priority of
  0.0 (no demand at all) or round(1 / 999, 3) (the reference's 999-day urgency)
- nothing after as_of: no demand ordered after it, no production completed or customer line
  shipped on or before it (unless the link is `already_shipped`)
"""

from dataclasses import dataclass

import duckdb
import pyarrow as pa

from steps.s05_stock_and_other_supply.impact import NO_HIT_URGENCY_DAYS
from steps.shared.engine.schema import PROPOSALS, T2_SOURCES

PRIORITY_TOLERANCE = 5e-4 + 1e-9  # round(x, 3) on either side, plus float noise
NO_HIT_PRIORITY = round(1 / NO_HIT_URGENCY_DAYS, 3)  # reference: (1 + 0) * (1 + 0) / 999 days

_PROPOSAL_LIST = ", ".join(f"'{p}'" for p in PROPOSALS)


class InvariantError(ValueError):
    """Raised by `assert_invariants` with every broken rule as "name: N rows"."""

    def __init__(self, problems: tuple[str, ...]) -> None:
        self.problems = problems
        super().__init__("; ".join(problems))


@dataclass(frozen=True)
class Check:
    name: str
    sql: str  # counts the rows that break the rule


_AS_BUILT_SLACK = """
    SELECT count(*) FROM impact_links
    WHERE demand_source = 'as_built' AND customer_due IS NOT NULL AND new_completion IS NOT NULL
      AND coalesce(customer_link_source, '') NOT IN ('already_shipped', 'none')
      AND customer_slack IS DISTINCT FROM
          (date_diff('day', new_completion, customer_due) - t2_days)::DOUBLE
"""

_BOM_SLACK = """
    SELECT count(*) FROM impact_links
    WHERE demand_source = 'bom' AND customer_due IS NOT NULL
      AND coalesce(customer_link_source, '') NOT IN ('already_shipped', 'none')
      AND customer_slack IS DISTINCT FROM (-delay_days - t2_days)::DOUBLE
"""

_T2_SOURCES = ", ".join(f"'{s}'" for s in T2_SOURCES)

_EVENT_ROLLUP = """
    SELECT e.event_id, e.as_of, e.demands, e.demands_hit, e.max_delay_days, e.customer_lines_hit,
           e.priority,
           count(l.event_id) AS n_links,
           count(*) FILTER (WHERE l.hit) AS n_hit,
           coalesce(max(l.delay_days), 0) AS max_delay,
           min(l.need_date) FILTER (WHERE l.hit) AS first_hit_need
    FROM impact_events e LEFT JOIN impact_links l USING (event_id)
    GROUP BY ALL
"""

CHECKS: tuple[Check, ...] = (
    Check("short_qty_negative", "SELECT count(*) FROM impact_events WHERE short_qty < 0"),
    Check("delay_days_negative", "SELECT count(*) FROM impact_links WHERE delay_days < 0"),
    Check("max_delay_days_negative", "SELECT count(*) FROM impact_events WHERE max_delay_days < 0"),
    Check(
        "cover_without_extra_delay",
        """SELECT count(*) FROM impact_links
           WHERE delay_days > 0 AND cover_new IS NOT NULL AND cover_base IS NOT NULL
             AND cover_new <= cover_base""",
    ),
    Check("customer_slack_as_built", _AS_BUILT_SLACK),
    Check("customer_slack_bom", _BOM_SLACK),
    Check(
        "t2_days",
        f"""SELECT count(*) FROM impact_links
            WHERE t2_days IS NULL OR t2_days < 0 OR t2_source IS NULL
               OR t2_source NOT IN ({_T2_SOURCES})
               OR (t2_source = 'none' AND t2_days <> 0)
               OR (customer_slack IS NULL AND t2_source <> 'none')""",  # noqa: S608
    ),
    Check(
        "new_completion",
        """SELECT count(*) FROM impact_links
           WHERE new_completion IS DISTINCT FROM d_plan_end + to_days(delay_days::INTEGER)""",
    ),
    Check(
        "hit_flag",
        "SELECT count(*) FROM impact_links WHERE hit IS DISTINCT FROM (delay_days > 0)",
    ),
    Check("links_p_order_after_as_of", "SELECT count(*) FROM links WHERE p_order > as_of"),
    Check(
        "links_prod_completed_by_as_of",
        "SELECT count(*) FROM links WHERE t_prod_completed <= as_of",
    ),
    Check(
        "links_customer_shipped_by_as_of",
        """SELECT count(*) FROM links WHERE t_customer_shipped <= as_of
           AND coalesce(customer_link_source, '') <> 'already_shipped'""",
    ),
    Check(
        "impact_prod_completed_by_as_of",
        "SELECT count(*) FROM impact_links WHERE t_prod_completed <= as_of",
    ),
    Check(
        "impact_customer_shipped_by_as_of",
        """SELECT count(*) FROM impact_links WHERE t_customer_shipped <= as_of
           AND coalesce(customer_link_source, '') <> 'already_shipped'""",
    ),
    Check(
        "proposal_unknown",
        f"SELECT count(*) FROM impact_events WHERE proposal IS NULL OR proposal NOT IN ({_PROPOSAL_LIST})",  # noqa: E501, S608
    ),
    Check(
        "no_hit_proposal",
        "SELECT count(*) FROM impact_events WHERE demands_hit = 0 AND proposal IS DISTINCT FROM 'accept'",  # noqa: E501
    ),
    Check(
        # reference: an event with demands but no hit divides by 999 days -> round(1/999, 3)
        "no_hit_priority",
        f"""SELECT count(*) FROM impact_events
            WHERE demands_hit = 0 AND priority IS DISTINCT FROM
                  (CASE WHEN demands = 0 THEN 0.0 ELSE {NO_HIT_PRIORITY} END)""",  # noqa: S608
    ),
    Check(
        "hit_priority_positive",
        """SELECT count(*) FROM impact_events
           WHERE demands_hit > 0 AND NOT coalesce(priority > 0 AND isfinite(priority), false)""",
    ),
    Check(
        "event_demands",
        f"SELECT count(*) FROM ({_EVENT_ROLLUP}) WHERE demands IS DISTINCT FROM n_links",  # noqa: S608
    ),
    Check(
        "event_demands_hit",
        f"SELECT count(*) FROM ({_EVENT_ROLLUP}) WHERE demands_hit IS DISTINCT FROM n_hit",  # noqa: S608
    ),
    Check(
        "event_max_delay_days",
        f"SELECT count(*) FROM ({_EVENT_ROLLUP}) WHERE max_delay_days IS DISTINCT FROM max_delay",  # noqa: S608
    ),
    Check(
        "priority_recompute",
        f"""SELECT count(*) FROM ({_EVENT_ROLLUP})
            WHERE n_hit > 0 AND first_hit_need IS NOT NULL
              AND abs(priority - (1 + customer_lines_hit) * (1 + max_delay)
                      / greatest(date_diff('day', as_of, first_hit_need), 1))
                  > {PRIORITY_TOLERANCE}""",  # noqa: S608
    ),
    Check(
        "impact_event_without_event",
        "SELECT count(*) FROM impact_events WHERE event_id NOT IN (SELECT event_id FROM events)",
    ),
    Check(
        "event_without_impact_event",
        "SELECT count(*) FROM events WHERE event_id NOT IN (SELECT event_id FROM impact_events)",
    ),
    Check(
        "impact_event_duplicate",
        "SELECT count(*) FROM (SELECT event_id FROM impact_events GROUP BY 1 HAVING count(*) > 1)",
    ),
    Check(
        "impact_link_without_event",
        "SELECT count(*) FROM impact_links WHERE event_id NOT IN (SELECT event_id FROM events)",
    ),
)


def _count(con: duckdb.DuckDBPyConnection, sql: str) -> int:
    row = con.execute(sql).fetchone()
    return int(row[0]) if row else 0


def check_invariants(
    events: pa.Table, links: pa.Table, impact_links: pa.Table, impact_events: pa.Table
) -> list[str]:
    """Every broken invariant as "name: N rows"; an empty list means all hold."""
    con = duckdb.connect()
    try:
        con.register("events", events)
        con.register("links", links)
        con.register("impact_links", impact_links)
        con.register("impact_events", impact_events)
        counts = [(check.name, _count(con, check.sql)) for check in CHECKS]
    finally:
        con.close()
    return [f"{name}: {n} rows" for name, n in counts if n > 0]


def assert_invariants(
    events: pa.Table, links: pa.Table, impact_links: pa.Table, impact_events: pa.Table
) -> None:
    problems = check_invariants(events, links, impact_links, impact_events)
    if problems:
        raise InvariantError(tuple(problems))
