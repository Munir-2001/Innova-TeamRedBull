# Post-parity fix: production lead time without hindsight (`prodlt`)

Branch `fix/prodlt-hindsight`, from `impact-chain`. **Not merged: it waits for the parity report** (#10). The numbers here come from the generated test fixtures; the real effect is measured on the live data with the commands below.

## The change

BOM demand (a customer line whose production order is not released at as_of) gets the need date `customer due − production lead time`. The lead time is the median of `d_original − d_plan_start` per top item, over the orders that finished on time (`d_completed <= d_original + 7`).

| | orders read for the median |
|---|---|
| reference (`build_supply_demand_links.py`, the parity port) | every on-time order of the item in the export, **whenever it finished** |
| this branch (`reference.links._prod_lead_time`) | the on-time orders of the item **completed on or before the event's as_of** |

No such order: the default lead time (14 days, `EngineConfig.bom_lead_time_default`), as in the reference. `prodlt` is now keyed on `(event_id, item)` and `_bom_links` joins on both. Nothing else in the engine changes.

## Why this rule

- `d_completed` is a final value. Reading it for orders that finish after the email uses the future: an order completed late is dropped from the median only because we know, today, that it was late. The replay test (`test_evidence_replay`) had to leave `d_completed` out of its shuffle for this reason.
- `d_plan_start` is the launch date, also a final value (`docs/reference/decisions.md`, 31 Oct review). For an order completed by as_of, the launch, the planned completion (`d_original`) and the completion are all past facts on the email date. So "completed by as_of" removes both leaks with one condition.
- It is the closest to the reference intent: the same statistic (median planned lead time) on the same population (orders that ran on time), only limited to what a planner could have counted on that day.
- Rejected: "released by as_of, planned dates only". The export has no stable planned start (`d_plan_start` moves with the launch), and an order still open at as_of has no completion, so the on-time filter cannot be applied to it. That would change the statistic, not only remove the leak.

## Tests

- New `tests/test_reference_prodlt.py` (table-driven, each case shows the reference value next to the port's): a completion after as_of is read by the reference and not by the port (15 → 10 days); all completions before as_of give the same value (15 = 15); completed on as_of counts, the day after does not; no order completed by as_of → no row, default lead time; a late order is excluded on both sides; two events on the same item get different lead times; codes match with `upper(trim())`.
- `test_reference_links.py::test_bom_only_customer_line`: the expected lead time query adds `d_completed <= as_of` (default 14 when empty).
- `test_reference_run.py`: the copy test that removes production orders released after the last as_of now asserts **all** outputs are unchanged (renamed `..._do_not_move_the_outputs`). Before, BOM need dates were allowed to move there.
- `test_evidence_replay.py`: `d_completed` is now shifted with the other truth dates; the run must not move.

## Effect on the test fixtures (seed 7, 65 events, 378 impact links)

`impact-run` on `impact-chain` (4aab76a) vs this branch, both modes, compared with `impact-compare` and a null-safe join on the compare key. Aggregates only.

| | announced | risk |
|---|---|---|
| links with a changed `need_date` (all BOM: 31 level 1, 18 level 2) | 49 links / 20 events | 49 / 20 |
| `need_date` shift (days, links) | −1: 14, +1: 23, +7: 12 | same |
| links with a changed `delay_days` | 12 links / 10 events | 17 / 13 |
| links with a changed `customer_slack` | 12 / 10 | 17 / 13 |
| links with any of the three changed | 51 / 20 events | 52 / 20 |
| events with any event column changed | 8 | 11 |
| proposal changes | ask_partial → chase 1, chase_and_reconfirm_customers → chase 1 | ask_partial → chase 1, ask_partial → chase_and_reconfirm_customers 1, chase_and_reconfirm_customers → chase 1 |
| events hitting production / customers | 46 / 43 → 46 / 41 | 49 / 47 → 49 / 45 |

The ±1 shifts are the median moving when an order completed after as_of drops out; the +7 shifts are items with no on-time order completed by as_of, which fall back to the 14-day default (their median was 21). `delay_days` also moves on as-built rows (2 announced, 3 risk; their need dates do not move): BOM demands share the allocation, so a BOM need date that moves can change who gets the supply first.

### Eval cases (`system/evals/delay_cases.jsonl`, regenerated on the branch)

| case | change |
|---|---|
| `stock_unknown` (email 90004) | `worst_slack` −9 → −10 |
| `bom_version` (email 90021) | `worst_slack` −14 → −8 |
| `ask_partial` | email 90040 is no longer `ask_partial` (now `chase`), so the case picks the next one: email 90033, as_of 2025-04-30 (demands 8, demands_hit 5, customer_lines_hit 5, short_qty 46, worst_slack −10) |
| `low_confidence_link` | the copy now takes email 90040 (as_of 2025-01-28) instead of 90030: action `chase`, urgency Medium, customer_lines_hit 0, demands_hit 2, short_qty 14, worst_slack null; the draft is still withheld |

The other 16 cases are unchanged. Every case keeps its defining property (`test_pipeline_cases.py`).

## Expected effect on real data

- **Only BOM demand moves directly**; as-built demand moves only through the shared allocation. Real parity numbers: about 100,000 impact links; the BOM share is in `report.md` ("links per demand source").
- **Direction: mixed, not one-sided.** Dropping orders completed after as_of removes the later history of each item. Where lead times got longer over 2024–2025, need dates move later (less hit), and vice versa.
- **Size: small for most links (about ±1 day)**, because the median of an item with many on-time orders hardly moves. The bigger shifts are early events (2024, little completed history) and rarely made items: with no on-time order completed by the email date they fall back to the 14-day default. Expect most changes in the first months of the window.
- Proposal changes should be rare (a few events per hundred on the test fixtures), mostly between `ask_partial`, `chase` and `chase_and_reconfirm_customers` where a customer line is late by a day or two.

## Silver re-run

Run it after the parity report, against the parity runs of `impact-chain` (same package, same commands as `docs/reference/parity-kit.md`):

```bash
cd system/agent
git checkout impact-chain && uv sync
uv run innova-agent impact-run --data-dir <pkg> --out <out>/parity/announced --arrival announced --aggregates-only
uv run innova-agent impact-run --data-dir <pkg> --out <out>/parity/risk      --arrival risk      --aggregates-only
git checkout fix/prodlt-hindsight && uv sync
uv run innova-agent impact-run --data-dir <pkg> --out <out>/prodlt/announced --arrival announced --aggregates-only
uv run innova-agent impact-run --data-dir <pkg> --out <out>/prodlt/risk      --arrival risk      --aggregates-only
uv run innova-agent impact-compare --ours <out>/prodlt/announced --reference <out>/parity/announced > <out>/prodlt-vs-parity-announced.md
uv run innova-agent impact-compare --ours <out>/prodlt/risk      --reference <out>/parity/risk      > <out>/prodlt-vs-parity-risk.md
```

Send back the two compare files and both `report.md`. Expected: `need_date` differences only on `bom` rows; `delay_days` / `customer_slack` / `hit` differences on fewer rows; no row only on one side; every invariant passes.

To keep both sides aligned, silver changes its own reference (on a copy, per silver's rule 3) in `build_supply_demand_links.py`:

```sql
-- prodlt per event, orders completed by as_of
CREATE TEMP TABLE prodlt AS
SELECT t.event_id, t.top_item AS item, median(o.d_original - o.d_plan_start) AS lt
FROM (SELECT DISTINCT wu.event_id, wu.top_item, e.as_of FROM wu JOIN events e USING (event_id)) t
JOIN an.production_orders o ON o.item = t.top_item
WHERE o.d_original >= o.d_plan_start AND o.d_completed <= o.d_original + 7
  AND o.d_completed <= t.as_of
GROUP BY 1, 2;
-- and in bom_links: LEFT JOIN prodlt p ON p.event_id = wu.event_id AND p.item = cl.citem
```

The compare key and columns do not change (`docs/reference/parity-kit.md` is unchanged).
