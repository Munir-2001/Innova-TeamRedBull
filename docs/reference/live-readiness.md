# Live readiness: engine and data path (27 Nov 2026)

Audit of the impact engine and its data path before going live. Live means a nightly read-only export from Innova's ERP and Cyberplan views (#69) into a contract package, then the engine and the app run with `as_of` = today. Until now we tested only history replay.

All runs below used the app's settings, which are the new defaults:

- `PAST_DUE_DEMAND=separate`, `OVERDUE_SUPPLY=at_as_of`, `STOCK_MODE=on`
- `MARGIN_T2=median`, `WORKDAYS=off`, `NEED_DATE_BASIS=completion_minus_1`

The data was the live package of 20 Nov (`export_date` 2025-12-31), on the silver machine, opened read-only. This page holds aggregates only.

**Verdict: ready with fixes.** The engine is correct and deterministic on the real package. Fixes in the contract check (below) turn the silent failures we found into clear errors or warnings. Before the first live night, four data questions need Innova IT (§6) and two app fixes need us (§7).

## 1. Invariants and determinism (real package)

| Run | Scope | Result | Time | Peak memory |
|---|---|---|---|---|
| `run_reference`, run twice | 816 events, each as of its email day; 100,076 links | All 26 engine and 7 stock invariants pass. The two runs are equal value for value in every column | 16.0 s / 16.4 s | 1.9 GB |
| `run_daily_triage` | Every Monday of 2025 plus the export date (53 days); announced plus predicted | 0 invariant failures, 0 days that differ between two runs | first day 10.3 s (cold build), later days ≤ 3.2 s, 80 s in total | 1.7 GB |
| "Today" stress test | 6,220 open PO lines on the export date, each given a 14-day delay, as of the export date; 173,529 links | All invariants pass | 24 s | 4.4 GB |

- **Allocated ≤ supply** holds by construction: `allocate()` sets a cover date only once cumulative supply reaches cumulative demand. The output tables carry no allocated quantity, so this rule is checked by the allocation unit tests only.
- **No final-value date:** the engine SQL never reads `d_due`, `date_changed`, `date_pushed_out` or `days_moved`. `d_plan_start` is read only for the production lead time of orders completed by `as_of`. `ContractData` never serves those fields (`FINAL_DATE_COLUMNS`).
- A first hash comparison looked non-deterministic. That came from Arrow chunk layout; the values are identical.

## 2. "Today" mode (`as_of` = export date)

| Check | Finding | Owner |
|---|---|---|
| Delay events | The package's `delay_events` set is frozen (816 events, last email 14 days before the export date). Live events come from the nightly `extract` + `events` steps, which have not yet been run on a real night | us |
| Predicted lines | The `risk_scores` in the package exist only for lines received by the export date: none of the scored lines is still open. So on the export date the predicted list is empty, and in history the list leans on lines whose outcome is known. Live scores come from the nightly `score` step over open lines (silver's model card is still to do) | us + silver |
| `closed_flag` | `S` is on 85,934 received lines and also on 5,424 unreceived ones, 2,205 of them due in 2026. So `S` cannot mean "closed" on open lines, although the data dictionary says it does. `other_supply` drops a short, received line flagged `S`, so a partly delivered open line with `S` loses its remainder | Innova IT: what `mo_flevas` means, plus an open quantity or cancelled flag |
| Old open PO lines | 3,990 of the 6,220 open lines (qty > 0) are past `d_original`; 990 of the not-`S` ones are more than 90 days past it. With `OVERDUE_SUPPLY=at_as_of`, every one of them counts as arriving on `as_of`, which is phantom supply if the line is dead | Innova IT (open qty); us: an optional age limit, as a setting |
| Partly received lines | The export sets `d_received` at the latest receipt so far. No line has a first receipt without `d_received`, so the stock "overlap" rule never fires on the export date; history replay reads the same lines differently | stock branch (`feat/stock-always`) |
| Stock max age | The limit is 3 calendar days. A Monday run on a Friday snapshot is exactly 3 days, so stock is known. Any 4-day gap (Tuesday after a Monday holiday, Christmas closure) makes every event `unknown_stale`. The contract check now warns about this (§3); counting the age in working days would fix it | stock branch / settings |
| Overdue component demand | 108,210 component lines are open on open orders; 10,617 of them were needed more than 90 days ago. Stock netting (`overdue_demand`) has no age limit, so live, stale component lines can absorb all the stock | stock branch |
| Unknown stock | In the stress test, stock was known for 3,009 of the 6,220 events. Of the rest, 2,307 had no stock row and 904 a warehouse outside the table | stock branch |
| "Today" shows yesterday | `last_complete_day` = `run_date − 1`: the Today page opens on yesterday's emails, and the day's own emails appear the next morning | by design (nightly cadence); tell planners |
| Planned start | `d_plan_start_original` is not exported, so `NEED_DATE_BASIS=production_start` stays unavailable | Innova IT |

## 3. Contract robustness (generated test fixtures, `tests/test_contract_live.py`)

Each defect was fed to `check_package` and `run_reference`:

| Defect a live view can deliver | Before | Now |
|---|---|---|
| Null key, null required column, duplicate key, wrong type, missing required table | loud | loud (unchanged) |
| Placeholder date (9999-12-31, 1899-12-30) | **crash**: `OverflowError` deep in `margin.py`, `accept_until.py` or SQL | loud: `table.column: N dates outside 1900-01-01 .. 2100-12-31` |
| Negative `qty`, `qty_required` or `qty_used` | **silent** wrong supply or demand, or an invariant crash after the run | loud: `N negative values` |
| Cyberplan / BOM text dates as dd/mm/yyyy, decimal comma in `md_quant` / `QTY` | **silent**: pegging or BOM demand vanished | loud: `N values do not parse as a date / a number` |
| Customer line with neither `d_original` nor `d_requested` | **silent**: no slack, no BOM demand | loud |
| Empty `po_lines`, `production_orders`, `production_components`, `customer_lines`, `item_master` or BOM tables | **silent**: e.g. two thirds of the links lost | loud: `no rows (a broken view or filter?)` |
| Empty or stale `mrp_pegging`, `mrp_moves`, `stock_projection`, `risk_scores` | **silent** | warning (the night still publishes): `stale_feeds` in the nightly log, printed by `make contract-check` |
| Codes in lower case or with spaces | handled: every join uses `upper(trim())` | unchanged |
| PO line with qty 0, new item without a BOM | handled: zero supply, no where-used | unchanged |
| Missing optional table | handled: `unknown_no_table`, no predicted lines | unchanged |

Still not covered:

- **Units.** The engine converts no units. 364 of the 458 events that carry a unit state one that differs from the item's unit; the engine uses `qty_used` as if it were in the PO unit. 8 BOM lines differ from the child's unit, and the real BOM also has negative `md_quant` values. Needed: conversion factors from IT (`artico`), then a conversion step with its own tests.
- **Keys unique only after `upper(trim())`.** The key check compares raw values. A view that sends the same key in two spellings would pass.

The real package passes every new check: no negative quantity, dates within 2023-2090, all text values parse, no stale feed. The only warning is the known orphan count.

## 4. Integration seams

- **Night → package → app.** A night that passes switches `current` atomically. A failed night keeps yesterday's package (`docs/reference/nightly.md` §1). After a switch, `make reload-data` is required: Docker resolves the symlink when it creates the container. Without it, the API keeps serving the old package and nothing says so.
- **What a planner sees after a failed night.** Yesterday's data, under a banner that reads "Replay on the data export of {date}". Live, that wording is wrong, and nothing marks the data as stale. Fix (us, small): a live wording ("Data as of {date}"), plus a warning when `export_date` is more than one working day before today.
- **Cyberplan missing for today.** A missing file fails the night, so yesterday's package stays. An empty or stale feed now raises a `stale_feeds` warning. A night with stale pegging still publishes: the engine then falls back to the as-built links and to the BOM.
- **Read-only connector (#69).** DuckDB, Postgres and SQLite are made read-only in code. Any other dialect (the ERP is likely SQL Server, `mssql+pyodbc`) is refused unless the config sets `trust_readonly_login: true`, so IT must confirm in writing that the login is SELECT-only. Dates may arrive as date, datetime or ISO text. Cyberplan columns must be cast to text in the view.
- **Cold start.** After `reload-data`, opening the package and building the engine tables takes 15-18 s (API `/ui/events` cold 15.0 s, Today page cold 18.1 s). The warm-up thread absorbs it; warm requests take 7 ms (p95 8 ms). Run `reload-data` right after the night, not at 8 am.

## 5. Performance at live scale

- **Engine:** 92.6k PO lines and 4.3M components fit easily. The whole package (816 events) runs in 16 s, a cold day in 10 s and a warm day in ≤ 3.2 s.
- **Growth:** the cold build reads every event in `delay_events`, and live that table grows every night. The stress test puts 6,220 events at 24 s and 4.4 GB. So after a year (~5-10k events), expect roughly 20-40 s and 4-6 GB per reload: fine for a nightly window. Give the agent-api container ≥ 8 GB (compose sets no limit today). Revisit if events go past ~20k, e.g. by limiting the build to events whose PO line is still open.
- **Page loads:** warm, every endpoint takes milliseconds. The only slow call is the first one after a reload.

## 6. What Innova IT must provide

One read-only view per contract table: column names and types exactly as in `docs/reference/contract_v3_schema.md` (generated from `contract/schema.py`). The engine reads these columns:

| Table (source) | Columns the engine reads |
|---|---|
| `po_lines` (ERP purchase order lines + receipts) | a, s, n, r, item, supplier, supplier_group, warehouse, qty, line_value, closed_flag, d_order, d_original, d_first_receipt, d_received, qty_received |
| `production_orders` | a, s, n, r, order_code, item, qty, subcontracted, d_order, d_original, d_plan_start, d_completed |
| `production_components` | a, s, n, r, production_order, component, qty_required, d_needed, d_first_issue, d_issued |
| `customer_lines` | a, s, n, r, order_code, customer, item, qty, line_value, d_order, d_requested, d_original, d_confirmed, d_first_shipment, d_shipped |
| `prod_to_customer` (as-built) | a, s, n, r, ic_type, ic_a, ic_n, ic_r |
| `mrp_pegging` (Cyberplan `ORDER_NEW_HIS`) | ID, ERPDOC, CORDER, ITEM_CODE, M_B, QTY, DUEDATE, EXPDATE (text, ISO dates) |
| `mrp_moves` (Cyberplan `ORDER_MOD_HIS`) | ID, CODE, ITEM_CODE, QTY, STDATE, DUEDATE, EXPDATE (text) |
| `item_master` (`artico`) | ar_codart, ar_coddb, ar_unmis, ar_codappr, ar_famprod |
| `bom_header` / `bom_line` (`distbas` / `movdis`) | db_coddb, db_fantasma; md_coddb, md_riga, md_codfigli, md_quant, md_unmis, md_dtinval, md_dtfival |
| `stock_projection` (optional) | snapshot_on, item, warehouse, day, on_hand: a daily snapshot of on-hand stock per item and warehouse. Today it is reconstructed from movements |
| `supplier_item_leadtimes` | derived by us from `po_lines`; no view needed |

All other columns must be present (the contract lists them), but the engine does not read them.

Open questions for IT (the gaps between the contract and what a live view will likely give):

1. **`closed_flag` (`mo_flevas`):** what do `S` and `C` mean? We also need an open (residual) quantity or a cancelled flag per PO line, production order and customer line.
2. **Stock:** is there a daily on-hand view per item and warehouse, including warehouses outside the 21 we reconstruct? Which warehouses count as available?
3. **Planned start at creation** (`d_plan_start_original`) for production orders: needed for `NEED_DATE_BASIS=production_start`.
4. **Cyberplan:** are `ORDER_NEW_HIS` / `ORDER_MOD_HIS` kept daily with an export date (as in the history), or is only a current snapshot available? The engine reads pegging "first exported on or before as_of".
5. **Unit conversion factors** between the purchase unit and the item and BOM units.
6. **Time window:** the view must cover open orders of any age plus at least 2 years of receipt history (supplier history, re-slip). It must not be cut at a calendar year.
7. **Login:** a SELECT-only database login (needed for `trust_readonly_login`) and the dialect / driver to use.

## 7. Checklist before the first live night

- [x] Contract check fails loudly on placeholder dates, negative quantities, unparseable text dates and numbers, customer lines without a due date and empty core tables (this branch)
- [x] Stale or empty Cyberplan, stock and risk feeds are warned about and counted (`stale_feeds`, this branch)
- [ ] IT answers §6 (1-7); the views are configured in the nightly config
- [ ] One real night on silver: `make nightly` then `make contract-check DATA_DIR=<output_root>/current`, with 0 problems and 0 `stale_feeds`
- [ ] `extract` + `events` and `score` steps run on a real night (no LLM run without Munir's go)
- [ ] UI banner: live wording and a stale-data warning (us)
- [ ] Decide on an age limit for long-overdue open PO lines under `OVERDUE_SUPPLY=at_as_of` (setting, default off) once IT answers question 1
- [ ] Stock: max age in working days; age limit on overdue component demand; partly received lines (`feat/stock-always`)
- [ ] agent-api memory ≥ 8 GB; `make reload-data` scheduled right after the night
