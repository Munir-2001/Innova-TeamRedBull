# Post-parity step: customer margin with the time terms (T2)

Branch `feat/margin-time-terms`, from `main` after parity (#10 closed). Issue #7. The numbers here come from the generated test fixtures; the real effect is measured on the live data with the commands below.

## The change

The proposal promises: margin = customer delivery date − (new arrival + T1 arrival→production end + T2 production end→shipment), per product family. Silver's #7 finding:

- **T1** stays the engine rule: need date = planned completion − 1 day, so the arrival→production-end time is already in the new completion.
- **T2** (production completed → customer shipped) is ready per product family. The family is that of the produced item, `artico.ar_famprod`. Overall median 2 d, p80 8 d; slower families have medians of 3–13 d and p80s of 14–38 d.

| | as-built demand | BOM demand |
|---|---|---|
| reference (parity port) | `customer_slack = customer_due − new_completion` | `customer_slack = −delay_days` |
| this step (`reference/margin.py`) | `customer_slack = customer_due − (new_completion + T2)` | `customer_slack = −delay_days − T2` |

- **T2** = the T2 of the family of the produced item: the link's production-order item (`prod_item`) for as-built demand, the customer line's item for BOM demand. That is the order whose completion the margin reads, i.e. the top of the chain for that customer line.
- **Setting `MARGIN_T2`** = `median` (default) | `p80` | `off`. Fractional days round up (the cautious side).
- **Fallback to 0** (`t2_source = 'none'`): `MARGIN_T2=off`, no `time_terms` table, an item without `ar_famprod`, a family without a row, or a link without a customer slack (no customer, already shipped). With T2 = 0 everywhere the outputs are the reference's, byte for byte: `off` is the parity mode.
- **Outputs.** `impact_links` gains `t2_days` (int) and `t2_source` (`median` / `p80` / `none`) as its last two columns; `customer_slack` is the margin including T2. Everything that reads the slack follows: `customer_lines_hit`, `customers_hit`, `worst_slack`, `earliest_due_hit`, the proposal (`chase` → `ask_partial` / `chase_and_reconfirm_customers` when a customer turns late), its reason, the priority, and the urgency (High = a customer line late).
- **Unchanged:** allocation, cover dates, `delay_days`, new completion, `short_qty`, `partial_qty` / `partial_by`, `demands_hit`, `max_delay_days`.
- **Where.** `reference/margin.py` (family lookup, T2 choice, `apply_t2`), called once from `reference/impact.py::_link_row`. `run_reference` loads the terms (`load_margin_terms`) only when `margin_t2 != off`; the `impact` tool reads them through `ChainData.margin_terms()`. `EngineConfig.margin_t2` defaults to `off` (the reference constants); the app (`ContractData`) and `impact-run` take it from the setting.
- **Contract.** Optional table `time_terms(family, t2_median_days, t2_p80_days, n_links)` and the optional column `item_master.ar_famprod` (`docs/reference/data-contract.md` B8). Missing either = T2 of 0.
- **Invariants.** `customer_slack_as_built` / `customer_slack_bom` now recompute the slack with `− t2_days`; a new `t2_days` check: `t2_days >= 0`, `t2_source` known, `none` ⇒ 0 days, no slack ⇒ `none`.

## Tests

- New `tests/test_reference_margin.py` (table-driven):
  - `t2_for`: median vs p80, off, a fractional term rounds up, a family without terms, an item without a family, no table
  - `produced_item`: as-built reads `prod_item`, BOM reads `customer_item`, codes normalised
  - `apply_t2`: with and without T2, no slack ⇒ no T2
  - one event: margin off / median / p80 (3 / 1 / −5 days); p80 turns a held customer late and the proposal follows (`chase` → `ask_partial`); a missing family and a missing table fall back to the reference slack; BOM margin = −delay − T2; no customer link ⇒ no T2; the T2 columns come last
  - invariants hold in every mode and catch a T2 not subtracted, a negative T2, an unknown source, `none` with days
  - **the whole engine on the test fixtures both ways**, both arrival modes: `off` equals a run on the package without `time_terms` (byte for byte, T2 = 0 / `none` on every link); `median` changes only `customer_slack` (= off − `t2_days` on every link) and what reads it, never the allocation
  - an item master without `ar_famprod` passes the check and gives T2 = 0
- New `tests/test_contract_optional.py`: the optional column (both read paths), non-negative terms, optional tables, the test fixture families and terms, the nightly export of a view without the column.
- `test_reference_invariants.py`: the clean set carries a T2 of 2 days; a breaker for the new check.
- `test_pipeline.py`, `test_tools_impact.py`: the reference run they compare with uses the app's `MARGIN_T2`.

## Parity: `off` = no differences

`impact-compare` of this branch with `--margin-t2 off` against `main` (4628121), same test fixtures (seed 7): **PARITY** in both modes, 65 / 65 events agree, 0 links differ (`delay_days`, `customer_slack`, every shared column). `t2_days` / `t2_source` exist only on our side, so compare skips them.

## Effect on the test fixtures (seed 7, 65 events, 378 impact links)

Terms: HP 2 / 8, FC 2 / 8, AH 5 / 14, CH 11 / 32 (median / p80 days). 375 links get a T2 (3 links have no customer link).

| announced | off | median | p80 |
|---|---|---|---|
| links with T2 > 0 | 0 | 375 (273 × 2 d, 66 × 5 d, 36 × 11 d) | 375 (273 × 8 d, 66 × 14 d, 36 × 32 d) |
| hit links with a late customer | 104 | 128 (+24) | 142 (+38) |
| events with customer lines late (urgency High) | 41 | 45 (+4) | 47 (+6) |
| events whose `customer_lines_hit` changes | — | 19 | 26 |
| events whose `worst_slack` changes | — | 45 | 47 |
| events whose proposal changes | — | 4 (`chase` → `ask_partial`) | 6 (`chase` → `ask_partial`) |
| events whose priority changes | — | 19 | 26 |
| proposals accept / ask_partial / chase / chase+reconfirm | 18 / 21 / 6 / 20 | 18 / 25 / 2 / 20 | 18 / 27 / 0 / 20 |

| risk | off | median | p80 |
|---|---|---|---|
| hit links with a late customer | 131 | 151 (+20) | 160 (+29) |
| events with customer lines late (urgency High) | 45 | 49 (+4) | 52 (+7) |
| events whose `customer_lines_hit` changes | — | 14 | 18 |
| events whose proposal changes | — | 4 (`chase` → `ask_partial`) | 7 (`chase` → `ask_partial`) |
| proposals accept / ask_partial / chase / chase+reconfirm | 13 / 19 / 7 / 26 | 13 / 23 / 3 / 26 | 13 / 26 / 0 / 26 |

T2 only takes margin away, so it can only add late customer lines; it never changes what is hit. On the test fixtures production is due 3 working days before the customer, so a T2 of 2 days already turns the tight ones late.

**Eval cases** (`system/evals/delay_cases.jsonl`, regenerated with the default `median`): 14 of 20 cases change.
- 11 named cases keep their event; only `worst_slack` moves by the T2 (−2 to −11 days), and for `fan_out`, `risk_predicted`, `unit_mismatch` `customer_lines_hit` goes from 1 to 2.
- `forwarder_eta`: a customer turns late, urgency Medium → High, action `chase` → `ask_partial`.
- `ask_partial` and `low_confidence_link` are picked by rule, and the rule now picks other events (the first `ask_partial` event and the first medium-confidence event change with the proposals).
- The other 6 cases are unchanged.

## Silver re-run

After silver exports `time_terms` and `item_master.ar_famprod` (B8), on the real contract package:

```bash
cd system/agent
git checkout feat/margin-time-terms && uv sync
uv run innova-agent contract-check --data-dir <pkg>
for mode in announced risk; do
  uv run innova-agent impact-run --data-dir <pkg> --out <out>/t2off/$mode    --arrival $mode --margin-t2 off    --aggregates-only
  uv run innova-agent impact-run --data-dir <pkg> --out <out>/t2median/$mode --arrival $mode --margin-t2 median --aggregates-only
  uv run innova-agent impact-run --data-dir <pkg> --out <out>/t2p80/$mode    --arrival $mode --margin-t2 p80    --aggregates-only
  uv run innova-agent impact-compare --ours <out>/t2off/$mode    --reference <ref>/impact_v0b_$mode.duckdb > <out>/t2off-vs-reference-$mode.md
  uv run innova-agent impact-compare --ours <out>/t2median/$mode --reference <out>/t2off/$mode            > <out>/t2median-vs-off-$mode.md
  uv run innova-agent impact-compare --ours <out>/t2p80/$mode    --reference <out>/t2off/$mode            > <out>/t2p80-vs-off-$mode.md
done
```

Send back the compare files and the `report.md` files (aggregates only). Expected: `t2off` = PARITY with the reference (as #10); `median` / `p80` differ only in `customer_slack` and the event columns that read it (`customer_lines_hit`, `customers_hit`, `worst_slack`, `earliest_due_hit`, `proposal`, `reason`, `priority`), never in `delay_days` or cover dates; every invariant passes. The backtest section shows whether T2 improves the customer-late precision / recall (TP, FP, FN, TN).

Coverage query (aggregates only), to check the family join before the runs:

```bash
uv run python - <pkg>/contract <<'PY'
import sys, duckdb
c = sys.argv[1]
print(duckdb.sql(f"""
SELECT count(*) AS produced_items, count(ar_famprod) AS with_family,
       count(*) FILTER (WHERE upper(trim(ar_famprod)) IN
             (SELECT upper(trim(family)) FROM '{c}/time_terms.parquet')) AS with_terms
FROM '{c}/item_master.parquet' WHERE ar_makebuy = 'M'"""))
PY
```

## Live data run (24 Nov 2026, data machine, dev `ad8acf4`)

`time_terms` (13 families, from silver's T7; families under 30 links carry the overall 2 / 8 d) and `item_master.ar_famprod` (from the ERP item master) built into a view of the live package; `contract-check` OK. 97.8% of produced items have a family with terms; T2 reaches 99.8% of the links with a customer slack. Stock off, calendar days, 816 events:

| announced | off | median | p80 |
|---|---|---|---|
| distinct customer lines late | 5,654 | 6,072 | 6,676 |
| events with customer lines late | 289 | 292 | 298 |
| slack on hit links, p50 (days) | -5 | -12 | -19 |
| events whose proposal changes vs off | - | 3 | 9 |
| line backtest: flagged lines > 7 d late / recall | 64.4% / 55.6% | 54.6% / 88.7% | 47.8% / 98.1% |

Risk mode: lines late 8,704 / 9,206 / 9,758; proposals change in 5 / 17 events. `off` equals a run without the table (PARITY); allocation, cover dates and `hit` are identical in every mode. p80 flags 98.6% of hit links late, so it is not a usable default. Numbers register rows T1–T7 (`docs/evidence/numbers-register-2026-11-25.md`).
