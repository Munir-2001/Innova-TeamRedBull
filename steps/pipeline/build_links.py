# Pipeline (steps 6-7): for each delay event, who needs the delayed item as of the email date:
#   production orders (level 1, the levels above), BOM demand, the customer lines.
# Input -> output: contract tables + events in DuckDB -> supply_demand_links.
# Called by: shared/engine/run.py, shared/data/contract_data.py.
"""For each delay event, who needs the delayed item, as of the email date.

Port of silver's `build_supply_demand_links.py` (docs/silver/2026-10-30/pipeline), step by step.
Phase 0 = parity: where the reference does something questionable it is kept and marked
`# reference:` (post-parity list in archive/docs/phase0-plan.md). The SQL runs on the contract
connection (`contract.reader.open_contract`): inputs are registered as views and every step is a
temp table, so the connection must belong to the engine. Only data known on `as_of` is read: orders
created on or before it, not completed / shipped / issued at it, Cyberplan exports on or before it.
Truth columns (`t_*`) are outputs for the backtest, never inputs. Codes are compared with
upper(trim()) (contract rule). The order of the calls matters: each one reads the temp tables of
the calls before it.
"""

import duckdb
import pyarrow as pa

from steps.s06_production_orders.bom import _bom_links, _bom_tables, _where_used
from steps.s06_production_orders.demand import (
    _level_one,
    _po_head,
    _po_moved,
    _prod_lead_time,
    check_need_basis,
)
from steps.s07_customer_orders.customer_links import (
    _climb,
    _customer_lines,
    _links,
    _pegging,
    _prod_links,
)
from steps.shared.engine.schema import LINK_COLUMNS, EngineConfig
from steps.shared.engine.sql import _shape


def build_links(
    con: duckdb.DuckDBPyConnection, events: pa.Table, cfg: EngineConfig | None = None
) -> pa.Table:
    """One row per event x affected demand (production order at some level, or BOM demand)."""
    cfg = cfg or EngineConfig()
    check_need_basis(con, cfg)
    con.register("events", events)
    _po_head(con)
    _po_moved(con)
    _level_one(con, cfg)
    _pegging(con)
    _customer_lines(con)
    _climb(con, cfg)
    _prod_links(con, cfg)
    _bom_tables(con)
    _where_used(con, cfg)
    _prod_lead_time(con)
    _bom_links(con, cfg)
    _links(con)
    return _shape(con.sql("SELECT * FROM links_t ORDER BY ALL").to_arrow_table(), LINK_COLUMNS)
