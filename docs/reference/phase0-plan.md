# Phase 0 — port the reference engine (technical plan, 31 Oct 2026)

**Goal.** `system/agent/src/innova_agent/reference/` reproduces silver's two scripts exactly:
`docs/silver/2026-10-30/pipeline/build_supply_demand_links.py` (events → demands, as of the email date) and
`build_impact_v0.py` (allocation, baseline, slack, proposal, priority). Acceptance = the same `impact_links` /
`impact_events` on silver's 816 real events (silver runs the parity kit; this laptop only ever sees synthetic data).

**Rule for this phase: port, do not improve.** Where the reference does something questionable, port it as is and
log it in `docs/reference/decisions.md` under "post-parity improvements". Known ones:
- `prodlt` (median production lead time for BOM demand) filters on `d_completed <= d_original + 7`: a final value.
- the where-used climb ignores `db_fantasma` (every BOM is exploded through).
- other supply uses the full line `qty` (the `* 0` in the reference disables the received deduction).
- `po_head` joins components on the production-order header `(a, s, n)`; `pr` = the lowest line `r`.

## Inputs

The contract package (`$DATA_DIR/contract/`, `docs/reference/contract_v3_schema.md`) opened with
`contract.reader.open_contract(data_dir)` → one DuckDB view per table. Table mapping from the reference:

| reference | contract view | notes |
|---|---|---|
| `de.delay_events` | `delay_events` | same columns, incl. `qty_now/date_now/qty_later/date_later/split_status/d_received/po_supplier` |
| `an.po_lines` | `po_lines` | `a s n r item qty qty_received d_order d_original d_received` |
| `an.production_orders` | `production_orders` | `a s n r item order_code qty subcontracted d_order d_plan_start d_original d_completed` |
| `an.production_components` | `production_components` | join on `(a, s, n)`; `component qty_required d_needed d_first_issue d_issued` |
| `an.prod_to_customer` | `prod_to_customer` | `a s n ic_a ic_n ic_r` |
| `an.customer_lines` | `customer_lines` | `a s n r order_code customer item qty d_order d_requested d_confirmed d_original d_shipped d_first_shipment` |
| `CYB_EXP_ORDER_NEW_HIS_clean.parquet` | `mrp_pegging` | text columns `ERPDOC CORDER EXPDATE`; `TRY_CAST(left(EXPDATE, 10) AS DATE)` |
| `artico_clean.parquet` | `item_master` | `ar_codart ar_coddb` |
| `movdis_clean.parquet` | `bom_line` | `md_coddb md_codfigli md_quant md_dtinval md_dtfival` (text → cast) |

Codes: `upper(trim())` on every join column, as the reference does for BOM and as the contract rule says for all.

## Modules (`system/agent/src/innova_agent/reference/`)

| file | from | what |
|---|---|---|
| `schema.py` (done) | both | `EngineConfig` (every literal of the scripts), column lists `EVENT_COLUMNS`, `LINK_COLUMNS`, `IMPACT_LINK_COLUMNS`, `IMPACT_EVENT_COLUMNS` |
| `links.py` | `build_supply_demand_links.py` | `build_events(con) -> pa.Table`, `build_links(con, events, cfg) -> pa.Table`, `link_checks(con, events, links) -> list[tuple[str, object]]`. SQL on the DuckDB connection, ported step by step: `po_head`, `dem1`, `peg`, `cl`, climb levels 2..`levels`, `prod_links`, `art`/`bl`/`wu` (recursive), `prodlt`, `bom_links`, `links`, the `already_shipped` update, `event_summary` as a relation. Temp tables are fine (the connection is the engine's own). |
| `allocate.py` | `allocate()` | pure function, same semantics incl. the `1e-9` and the `cum_d <= 0 → need` rule |
| `impact.py` | the per-event loop | pure Python over `list[dict]` rows: `supplies(event, other, cfg) -> (delayed, base)`, `impact_event(event, links, other, cfg) -> (impact_link_rows, impact_event_row)`. Includes `reslip_p80` (supplier p80 of `d_received - new_date` over events with `d_received < as_of`; fallback all suppliers; needs ≥ `reslip_min_events`) |
| `run.py` | `main()` of both | `run_reference(data_dir, cfg, out_dir) -> RunResult`: open package → events → links → other supply → per-event impact → `impact_links.parquet`, `impact_events.parquet`, `supply_demand_links.parquet`, `events.parquet`, `report.md` (the reference's `checks` + `backtest` lists as a table, aggregates only). Runs the invariants and raises if one fails. |
| `invariants.py` | CLAUDE.md | `check_invariants(events, links, impact_links, impact_events)`: short_qty ≥ 0; allocated ≤ supply (cover dates are supply dates ≥ need or None); `delay_days ≥ 0`; `customer_slack == (customer_due - new_completion).days` (BOM: `-delay_days`) where present; `p_order ≤ as_of`, `t_prod_completed > as_of or null`, no `customer_link_source <> already_shipped` with `t_customer_shipped ≤ as_of`; `priority` recomputes from its parts |
| `compare.py` | — | `compare_runs(ours_dir, reference_dir) -> str` (Markdown): events count; per-event proposal agreement; `delay_days`, `customer_slack`, `priority` equal-or-diff counts; links row count per `demand_source`/`level`; lists the first 20 differing `event_id`s (ids only, no codes or names) |
| `cli.py` | — | `innova-agent impact-run --data-dir D --out O [--arrival announced|risk]`; `innova-agent impact-compare --ours O --reference R` |

No pandas (not a dependency): DuckDB relations → `pa.Table` / `to_pylist()`.

## Tests (table-driven, `system/agent/tests/test_reference_*.py`)

Fixtures: the synthetic package (`write_contract(ChainConfig(), tmp)` once per module, as `test_contract_reader.py`
does) and its `truth/chain_cases.json`. Hand-built mini tables for the pure functions (`allocate`, `impact_event`).

| test file | cases |
|---|---|
| `test_reference_allocate.py` | cover = first supply date where cumulative supply ≥ cumulative demand; earlier need served first; zero demand → its own need date; not enough supply → `None`; supplies given unsorted |
| `test_reference_impact.py` (hand tables) | fan-out shape (1 delayed line → 3 level-1 demands → customers late); **common part**: a demand short in both runs is not blamed (`delay_days` = extra only); partial split = two arrivals; `ship` adds `ship_days`; `announced` vs `risk` (p80 re-slip from events before as_of, fallback to all, min events); two POs for one item (other supply covers); stock unknown = 0; higher level propagation (parent late by the overshoot minus baseline); slack formulas (as_built vs bom); each proposal branch (`accept`, `ask_partial` with qty & date, `chase_and_reconfirm_customers`, `chase`) with the reference's reason text; priority formula; no-links event → accept with the fixed reason |
| `test_reference_links.py` (package) | fan-out case: 3 components → 4 production orders at level 1 → 4 customer lines; customer link via pegging dated ≤ as_of = `mrp`, pegging dated after as_of falls back to `as_built` (`pegging_disagrees` case: both links, `mrp_agrees_as_built` false); `bom_only` case → `demand_source = bom`, `confidence = low`, need = due − lead time; shared / phantom / non-phantom BOM; `order_level` event → one event per line; already-shipped customer line → `already_shipped`; `confidence` values; leak checks: no `p_order > as_of`, no completed/shipped ≤ as_of |
| `test_reference_run.py` (package) | run end to end; output schemas equal the column lists; invariants pass; deterministic (two runs equal); **final-value dates are never read**: a copy of the package with `d_due`, `date_changed`, `days_late_*`, `late_*`, `d_needed` (keep `need_date_final` out of the comparison), `d_confirmed` of **unshipped** lines shuffled gives identical `impact_links` / `impact_events`; `as_of` guard: a copy with every row dated after the export date removed gives the same result for events before it; CLI `impact-run` writes the four files + report; `impact-compare` on two equal runs reports zero differences and on a changed proposal reports one |

Every named case in `chain_cases.json` must appear in at least one assertion:
`fan_out bom_only stock_short stock_covered stock_unknown two_pos_one_item partial_split forwarder_eta ship_date
medium_confidence on_time_confirmation anticipation order_level pegging_disagrees shared_bom phantom_bom
non_phantom_bom bom_version unit_mismatch`.

Rules for tests: synthetic only; assert on counts, keys and dates, never print names; fixed seed 7; `--no-cov` while
iterating, the suite's 80 % gate at the end.

## Parity kit (what silver runs)

```
innova-agent impact-run --data-dir /path/to/real/package --out /path/out --arrival announced
innova-agent impact-run ... --arrival risk --out /path/out_risk
innova-agent impact-compare --ours /path/out --reference /path/to/impact_v0.duckdb  # or a folder of parquet
```
The compare reads `impact_links` / `impact_events` from a DuckDB file or Parquet files, joins on `event_id` and
reports aggregates only. Silver sends back `report.md` and the compare output; no rows.

## Order of work

1. `allocate.py` + `impact.py` + their tests (pure Python; agent B) — in parallel with
2. `links.py` + its tests (SQL; agent A)
3. `invariants.py`, `run.py`, `compare.py`, CLI, `test_reference_run.py` (agent C, after 1 and 2)
4. python-reviewer pass; fix CRITICAL/HIGH; `make test` green; commit per step; `docs/reference/progress.md` + `docs/reference/decisions.md`

## After parity (not Phase 0)

T terms table (silver ships it) → margin; stock projection; `risk_scores` table + predicted-late events through the
same chain (16–21 Nov); phantom rule in the where-used; the `prodlt` hindsight filter; received-qty deduction.
