# Step 7 · Customer orders: customer margin minus T2 (production end -> shipment) per product
#   family.
# Input -> output: reference slack + time_terms + item families -> margin, t2_days, t2_source;
#   the link's delay and margin in Italian working days.
# Called by: steps/pipeline/impact_event.py (_link_row).
"""Customer margin with the time terms (post-parity step, #7;
docs/reference/post-parity/time-terms.md).

The proposal promises: margin = customer delivery date - (new arrival + T1 + T2), per product
family. Silver's #7 finding:

- **T1** (arrival -> production end) is already in the engine: need date = planned completion
  - 1 day, so the new completion carries it.
- **T2** (production completed -> customer shipped) is measured per family of the produced item
  (`item_master.ar_famprod`) and shipped as the optional `time_terms` table.

So, on top of the reference slack:

- as-built demand: margin = customer due - (new completion + T2)
- BOM demand: margin = -delay_days - T2 (the reference's BOM slack, minus T2)

The produced item is the one whose completion the margin reads: the link's own production order
(`prod_item`) for as-built demand, the customer line's item (`customer_item`) for BOM demand.
T2 is the family's median or p80 (setting MARGIN_T2), rounded up to whole days. With `off`, no
table, no family or no term, T2 = 0 and `t2_source = 'none'`: the reference slack exactly. Links
without a customer slack (no customer, already shipped) carry T2 = 0 / 'none' too.

Working days (post-parity, always filled, the calendar columns are unchanged): the same spans
counted on the Italian calendar (`steps.shared.workdays.working_days_between`), with the sign of
the calendar value (a span that is not 0 in calendar days counts at least 1 working day, so a line
late in calendar days stays late):

- `delay_working_days`: planned completion -> new completion (BOM demand, no production order:
  need date -> need date + delay_days)
- `slack_working_days`: (customer due - margin) -> customer due; null when the margin is null
"""

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

import duckdb

from steps.shared.engine.schema import MarginT2, T2Source
from steps.shared.workdays import working_days_between

Row = dict[str, Any]
NO_T2: tuple[int, T2Source] = (0, "none")
SKIP_SLACK_SOURCES = ("already_shipped", "none")


@dataclass(frozen=True)
class TimeTerm:
    """T2 of one family, in calendar days."""

    median_days: float
    p80_days: float


@dataclass(frozen=True)
class MarginTerms:
    """The family of each produced item and the T2 of each family (keys upper(trim()))."""

    family_of: Mapping[str, str] = field(default_factory=dict)
    terms: Mapping[str, TimeTerm] = field(default_factory=dict)


NO_TERMS = MarginTerms()


def _norm(code: object) -> str | None:
    text = str(code).strip().upper() if code is not None else ""
    return text or None


def produced_item(row: Row) -> str | None:
    """The item whose completion the link's margin reads (see the module doc)."""
    if row.get("demand_source") == "bom":
        return _norm(row.get("customer_item"))
    return _norm(row.get("prod_item"))


def t2_for(item: str | None, mode: MarginT2, margin: MarginTerms) -> tuple[int, T2Source]:
    """(T2 days, source) of `item` in `mode`; (0, 'none') when off or unknown."""
    if mode == "off" or item is None:
        return NO_T2
    family = margin.family_of.get(item)
    term = margin.terms.get(family) if family is not None else None
    if term is None:
        return NO_T2
    days = term.median_days if mode == "median" else term.p80_days
    return max(math.ceil(days), 0), mode


# Step 7 · Customer orders:
def _customer_slack(row: Row) -> int | None:
    due, nc, src = row["customer_due"], row["new_completion"], row["demand_source"]
    skip = row["customer_link_source"] in SKIP_SLACK_SOURCES
    if due is None or (nc is None and src != "bom") or skip:
        return None
    if src == "bom":
        return -int(row["delay_days"])
    return int((due - nc).days)


def apply_t2(
    slack: int | None, row: Row, mode: MarginT2, margin: MarginTerms
) -> tuple[int | None, int, T2Source]:
    """(customer margin, t2_days, t2_source) of one link from its reference slack."""
    if slack is None:
        return None, *NO_T2
    days, source = t2_for(produced_item(row), mode, margin)
    return slack - days, days, source


# Step 7 · Customer orders:
def delay_working_days(row: Row) -> int:
    """`delay_days` of one link in Italian working days, from its planned completion (else its
    need date); 0 when there is no delay or no date to count from."""
    days = int(row["delay_days"])
    start: date | None = row.get("d_plan_end") or row.get("need_date")
    if days == 0 or start is None:
        return 0
    return _same_sign(days, working_days_between(start, start + timedelta(days=days)))


# Step 7 · Customer orders:
def slack_working_days(margin: int | None, customer_due: date | None) -> int | None:
    """The customer margin in Italian working days: the working days from (due - margin) to the
    due date. Negative = late, as the calendar margin; null when the margin is null."""
    if margin is None or customer_due is None:
        return None
    days = int(margin)
    return _same_sign(days, working_days_between(customer_due - timedelta(days=days), customer_due))


def _same_sign(calendar: int, working: int) -> int:
    """`working`, but at least 1 in absolute value with the calendar's sign when calendar != 0."""
    if calendar > 0:
        return max(working, 1)
    if calendar < 0:
        return min(working, -1)
    return 0


def load_margin_terms(con: duckdb.DuckDBPyConnection, tables: tuple[str, ...]) -> MarginTerms:
    """Families and T2 terms from the contract connection (`contract.reader.open_contract`, which
    adds a missing `ar_famprod` as null). No `time_terms` table = no terms."""
    if "time_terms" not in tables:
        return NO_TERMS
    families = con.execute("""
        SELECT upper(trim(ar_codart)), upper(trim(ar_famprod)) FROM item_master
        WHERE ar_famprod IS NOT NULL AND trim(ar_famprod) <> ''""").fetchall()
    terms = con.execute("""
        SELECT upper(trim(family)), t2_median_days, t2_p80_days FROM time_terms""").fetchall()
    return MarginTerms(
        family_of={str(item): str(family) for item, family in families},
        terms={str(f): TimeTerm(float(med), float(p80)) for f, med, p80 in terms},
    )
