# Evidence simulations (#22)

`innova-agent evidence <replay|workload|whatif|value|dates> --data-dir D --out O [options]`

Four commands that turn a contract package into evidence for the final event: how many alerts
the planners would see, how often they are right, how early they warn, and what that could be
worth. Code: `system/agent/src/innova_agent/evidence/`.

## Outputs are aggregates only

Each command writes `O/<name>.md` and `O/<name>.csv`. The csv is long:
`section, group, metric, value, n, ci_low, ci_high`. Groups are labels chosen by the code
(sources, rules, save rates), values are counts, shares, quantiles, hours and euros. **Never a
code, an account, a name or a row.** The commands refuse an `--out` inside `--data-dir`. On the live
package (manifest `synthetic: false`) they print a note: only these aggregates may be shared.

## Definitions

**Hindsight caveat.** The truth uses end-state fields (customer `d_shipped`, PO `d_received`). They
score the replay only and never feed a run: the daily pipeline reads only what was known at each
`as_of`. A test checks this: it moves every truth-feeding date after the window on a package
copy, so the truth changes, and the alerts stay identical. One known exception lives in the
reference engine, not here: the BOM lead time filters production orders on `d_completed`
(`reference.links._prod_lead_time`, kept for parity with silver). It can move a BOM need date by
a day.

- **Truly-late customer line**: shipped more than 7 days after its due, with
  due = `coalesce(d_original, d_requested)` (the engine's `customer_due`). Unshipped = not late.
  Same rule as the reference backtest (`t_customer_shipped > customer_due + 7`).
- **Truly-late PO line**: received more than 7 days after `d_original`. Unreceived = not late.
- **Alert**: one item of one day's `run_daily_triage` (announced = a delay email's event;
  predicted = a line of the week's risk list). A predicted line counts on every day it is shown.
- **Real alert**: announced, when any of its linked customer lines (engine links, excluding
  `already_shipped` / `none`) is truly late; predicted, when its PO line is truly late.
- **Caught**: a truly-late customer line with due inside the window is caught by a source when an
  alert of that source lists it with `customer_slack < 0` on a day before its due.
- **Warning days**: due − the first day the line was caught.
- **Review unit** (value): an announced event, or a predicted PO line within its scoring week
  (the weekly list is reviewed once, not every day).

## Commands

### replay

```
innova-agent evidence replay --data-dir D --out O \
  --from 2025-01-01 --to 2025-12-31 --mode announced \
  --scored-by tuned_train_only --selection top_k --top-k 50 --p-min 0.6 [--step-days 1]
```

Runs `run_daily_triage` for every working day (Mon–Fri) in the window and on or before the export
date, on one `ContractData`. `--step-days N` replays every Nth working day (faster, approximate).
Reports, by source (announced, predicted, all):
- alerts per day: mean, p50, p90, max
- precision of all alerts and of High alerts, with the 95 % Wilson interval
- warning days: p25, p50, p75
- truly-late customer lines with due in the window: caught by announced only, predicted only,
  both, neither (counts and shares)

### workload

```
innova-agent evidence workload --data-dir D --out O --from 2025-01-01 --to 2025-12-31 \
  [--scored-by tuned_train_only]
```

From `risk_scores` only (no chain). For each scoring Monday of the set, the lines the pipeline
would keep (`select_predicted`: open at the Monday, open qty > 0, no announced event on or before
it) under each rule: top 20 / 50 / 100 and `p_late` ≥ 0.5 / 0.6 / 0.7 / 0.8. Per rule: alerts per
week p50 / p90, alerts per working day (weekly mean / 5), precision against the PO-line truth with
the Wilson interval.

### whatif

```
innova-agent evidence whatif --data-dir D --out O <replay options> \
  --runs 1000 --seed 7 --save-rates 0.2,0.3,0.5
```

Runs the replay, then a seeded Monte Carlo (`random.Random(seed)`): each caught line is avoided
with probability = save rate. Per rate (labels low / mid / high): mean, p5, p50, p95 of lines
avoided and of their share of all truly-late customer lines in the window. Same seed, same
numbers.

### value

```
innova-agent evidence value --data-dir D --out O <replay and what-if options> --costs costs.yaml
```

Costs YAML keys (all required, numbers ≥ 0): `minutes_per_alert_review`,
`minutes_saved_per_chase_automated`, `planner_hourly_eur`, `late_customer_line_cost_eur`,
`working_days_per_year`. `system/agent/config/costs.example.yaml` holds placeholders; Innova
supplies the real costs (#15). Optional `source` (text): missing or `placeholder` puts
"PLACEHOLDER costs, not Innova figures" on the report's `costs` line; a real file names its source
(e.g. `source: Innova, <date>`). Per save rate:
- hours reviewing = review units per working day × working days per year × minutes per review / 60
- hours saved = chases per working day (review units whose proposal is not `accept`) × working
  days per year × minutes saved per chase / 60
- lines avoided per year = what-if mean × working days per year / working days in the window
- EUR avoided = lines avoided per year × cost of one late customer line
- net EUR = (hours saved − hours reviewing) × hourly cost + EUR avoided

### dates

```
innova-agent evidence dates --data-dir D --out O --from 2025-07-01 --to 2025-12-31 [--mode announced]
```

Strict date errors (owner's rule, 29 Nov 2026: an expected 19th is right only on the 19th). For
every announced event in the window, the daily run of its email day (weekends included) gives our
dates; the package's end-state dates score them afterwards (never an input; hindsight test in
`test_evidence_dates.py`). Error = actual − predicted, calendar days; only 0 is a match.
- PO arrival: the engine's arrival (announced date + ship days for a ship date, the later part of a
  split, never before the email day) vs `d_received` (last receipt); baseline the supplier's date
- production order: `new_completion` vs `d_completed`; baseline the planned completion
- customer line: `customer_due − customer_slack` (new completion + T2; BOM demand: due + delay days
  + T2) vs `d_shipped`; also the UI's "expected" (latest `new_completion`); baseline the due
- censored: no actual date at export, or the prediction within 30 days of the export or after it
- event level: the reference backtest's confusion table (customer_lines_hit > 0 vs any linked
  shipped line > 7 days late), all events, specific parts (≤ 20 demands), High precision, and the
  truth without lines that are only already-short demands
Per comparison: n, censored counts, exact-match rate with the Wilson interval, signed and absolute
error quantiles, shares within 1 / 3 / 7 days.

## On the silver Mac

```
cd system/agent
OUT=~/evidence-2025   # outside DATA_DIR
uv run innova-agent evidence replay   --data-dir "$DATA_DIR" --out "$OUT" --from 2025-01-01 --to 2025-12-31
uv run innova-agent evidence workload --data-dir "$DATA_DIR" --out "$OUT" --from 2025-01-01 --to 2025-12-31
uv run innova-agent evidence whatif   --data-dir "$DATA_DIR" --out "$OUT" --from 2025-01-01 --to 2025-12-31
uv run innova-agent evidence value    --data-dir "$DATA_DIR" --out "$OUT" --from 2025-01-01 --to 2025-12-31 \
  --costs config/costs.yaml   # Innova's real costs, not the example
```

Only the `.md` / `.csv` files in `$OUT` come back to this laptop.

Runtime: on the generated test fixtures a full-year replay (261 days) takes about a minute; on the real
package expect it to scale with the number of events and risk lines. Use `--step-days 5` for a
first look.
