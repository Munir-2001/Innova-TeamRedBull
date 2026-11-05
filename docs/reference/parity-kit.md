# Parity kit: running the ported engine on silver (31 Oct 2026)

The acceptance gate for Phase 0 (#10): the app's engine (`steps/s05_stock_and_other_supply`, `steps/s06_production_orders`, `steps/s07_customer_orders`, `steps/shared/engine`) must give the same `impact_links` / `impact_events` as silver's `build_supply_demand_links.py` + `build_impact_v0.py` on the frozen 816 events. Silver runs everything below; only aggregates come back.

## Setup on silver (once)

```bash
git pull                                   # branch impact-chain, commit noted in #9
cd system/agent && uv sync               # Python 3.12, DuckDB 2.x, pyarrow; no LLM needed
```

Inputs: the real contract package `<pkg>/contract/` (`docs/reference/contract_v3_schema.md`, `contract_version` "3", `synthetic` false, `export_date` 2025-12-31, no `stock_projection` = stock-unknown mode, which is what the reference assumes).

## Run

```bash
cd system/agent
uv run innova-agent contract-check --data-dir <pkg>                       # must print "contract OK (real)"; warnings are fine
uv run innova-agent impact-run --data-dir <pkg> --out <out>/announced --arrival announced --margin-t2 off --aggregates-only
uv run innova-agent impact-run --data-dir <pkg> --out <out>/risk      --arrival risk      --margin-t2 off --aggregates-only
uv run innova-agent impact-compare --ours <out>/announced --reference <ref>/impact_v0.duckdb          > <out>/compare-announced.md
uv run innova-agent impact-compare --ours <out>/risk      --reference <ref>/impact_v0_risk.duckdb     > <out>/compare-risk.md
```

`--margin-t2 off` keeps the reference slack (no T2 time term, `docs/reference/post-parity/time-terms.md`): the parity mode. Since 3 Nov the default is the setting `MARGIN_T2` (median), which subtracts T2 from the customer margin.

`<out>` must be outside the package folder (the CLI refuses an output dir inside `--data-dir`). `--aggregates-only` writes only `impact_links.parquet`, `impact_events.parquet` and `report.md` (no events or links files with codes). Without it the out dir also holds row-level files: never share those.

`--reference` accepts either a DuckDB file holding tables `impact_links` and `impact_events` (silver's `model/impact_v0.duckdb`, and the `--arrival risk` run saved under another name) or a folder with `impact_links.parquet` + `impact_events.parquet`.

## What compare needs from the reference

Join keys and compared columns (every shared column is compared; columns missing on one side are skipped):

| table | join key | compared |
|---|---|---|
| `impact_events` | `event_id` | `as_of`, `item` (alignment check), `demands`, `demands_hit`, `prod_orders_hit`, `customer_lines_hit`, `customers_hit`, `short_qty`, `worst_slack`, `earliest_due_hit`, `max_delay_days`, `proposal`, `reason`, `partial_qty`, `partial_by`, `priority` |
| `impact_links` | `event_id, level, demand_source, need_item, pa, ps, pn, ca, cn, cr` | `pr`, `prod_code`, `prod_item`, `qty_needed`, `need_date`, `cover_base`, `cover_new`, `delay_days`, `d_plan_start`, `d_plan_end`, `new_completion`, `customer`, `customer_due`, `customer_link_source`, `customer_slack`, `hit`, `confidence`, `t_prod_completed`, `t_customer_shipped` |

TIMESTAMP columns are cast to DATE and integers to BIGINT before comparing; floats compare with abs 1e-6 / rel 1e-9. `event_id` must be built the same way on both sides: `row_number() over (order by sent_date, email_id, line_no, a, n, r)` on the frozen 816 events (the alignment section counts events whose `as_of` or `item` differ on the same id; a non-zero count means the ids are shifted, not that the engine differs).

## What comes back (aggregates only)

- `<out>/announced/report.md` and `<out>/risk/report.md`: row counts, the 14 link checks, the 8 backtest aggregates (events hit / customer lines late / proposals / TP FP FN TN), the invariants section.
- `compare-announced.md` and `compare-risk.md`: verdict `PARITY` or `DIFFERENCES`, per-column difference counts, the proposal confusion table, the `delay_days` histogram, the first 20 differing `event_id`s.

Targets from the reference (silver, 816 events): announced 314 events hit production, 293 reach customers, proposals accept 502 / ask_partial 228 / chase_and_reconfirm_customers 65 / chase 21; risk 423 / 389, proposals 393 / 288 / 101 / 34.

## Expected residual differences (documented in `docs/reference/decisions.md`)

- Tie-breaks: since 2 Nov both sides order demands with the same need date by `(need_date, level, pa, ps, pn, pr, ca, cn, cr)` (nulls last) and supplies by `(date, qty)`; silver's re-run with this rule is `impact_v0b*`. Compare against that run: the older `impact_v0` can still differ where the report's "events with tied need dates" is non-zero.
- Code normalisation: every join uses `upper(trim())` here; the reference only on BOM joins. Different event or link counts point there.
- Anything else is a port defect: send the two compare files and the event ids, and the app side fixes it.

## If an invariant fails on real data

The outputs and `report.md` are still written (the "Invariants" section lists the failing check and its row count) and the CLI exits 1. Run compare anyway and send both files.
