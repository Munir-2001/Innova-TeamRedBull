# Post-parity fix: other open PO lines supply their open qty

Branch `fix/open-qty-other-supply`, from `impact-chain`. **Not merged: it waits for the parity report** (#10). The numbers here come from the generated test fixtures; the real effect is measured on the live data with the commands below.

## The change

The other supply of an event = the other PO lines of the item, ordered by as_of and still open, arriving at their `d_original`.

| | which lines | qty |
|---|---|---|
| reference (`build_impact_v0.py`, the parity port) | `d_received` null or after as_of | `qty - qty_received * 0` = the full line qty |
| this branch (`reference.links.other_supply`) | the same, **plus** lines received by as_of that are short and not closed (`closed_flag <> 'S'`, `qty_received < qty`) | `qty` − the receipts known at as_of |

**Receipts known at as_of** follow the ContractData rule (`data/contract_data.py`, `RECEIPT_COLUMNS`): `qty_received` and `closed_flag` are known only once the last receipt `d_received` is on or before as_of. Before that the receipt is not subtracted (`CASE WHEN d_received <= as_of THEN qty_received ELSE 0 END`).

## Why the open set changes too

Under the ContractData rule, every line in the reference's open set (`d_received` null or after as_of) has no receipt known at as_of. Replacing `* 0` by the known receipt alone would therefore change nothing, on any package. A line whose receipts are known and which is still short is exactly the line the reference drops: its last receipt is on or before as_of, so it fails `d_received > as_of`. It supplied **nothing** in the reference, not its full qty. The fix keeps it while it is not closed, for `qty - qty_received`. A line fully received, over-received or closed by as_of drops out, as before.

## Tests

- New `tests/test_reference_open_qty.py` (table-driven, each case shows the reference rows next to the port's):
  - no receipt: full qty on both sides
  - partly received by as_of and not closed: the port supplies the open qty (60 of 100), while the reference drops the line
  - fully received by as_of: drops out
  - short but closed: drops out
  - over-received: drops out
  - receipt after as_of, full or partial: not subtracted (100)
  - a receipt on as_of is known
  - ordered after as_of: not supply
  - the delayed line is never other supply
  - one row per line at `d_original`
- `test_reference_links.py::test_other_supply_two_pos_for_one_item`: the expected row count uses the new open condition.

## Effect on the test fixtures (seed 7, 65 events)

**None.** `impact-compare` of this branch against `impact-chain` (4aab76a) says `PARITY` in both modes. 0 links and 0 events change in `need_date`, `delay_days`, `customer_slack` or `proposal`. Other supply has 104 rows before and after.

Why: the generator has no line short at an event's as_of. All 462 PO lines are either fully received (`S`, `qty_received = qty`) or not received at all (`C`). Only one line has two receipts, and no other-supply row has a first receipt before as_of. **Eval cases and goldens: unchanged** (`system/evals/delay_cases.jsonl` regenerated, identical).

Generator gap (post-parity, with the other gaps in `docs/reference/decisions.md`): a PO line partly received before an event's as_of and still open, and a short-closed line, so that a package-level test reaches this rule.

## Expected effect on real data

- **New supply rows: very few.** The real `po_lines` have 1,242 `C` lines, and 1,216 of them were never received (`docs/reference/data-dictionary.md`). At most about 26 lines are short and open with a known receipt, and only for events on their item after their last receipt. Direction: more supply, so cover dates move earlier and `delay_days` / hits can only go down for those events.
- **The real over-count is not reachable with the contract.** A line partly received before as_of whose last receipt is after it (`d_first_receipt <= as_of < d_received`) still counts its full qty: the contract carries only the cumulative `qty_received` and its last date, not each receipt. Fixing that needs a receipt-level table from silver (one row per receipt: key, date, qty). The query below sizes it.
- **A bigger, separate candidate:** the reference's open filter keeps lines closed without any receipt (`closed_flag = 'S'`, `d_received` null: 5,424 real lines, probably cancelled) as supply forever. This branch does not change that, because the close date is not in the export. The data dictionary recommends excluding them. Size it with the query below before deciding.
- The `stock_and_supply` tool (`ContractData.open_po_lines`) still lists only the reference's open set. It will miss the few short open lines until it gets the same condition. That is display only; the engine reads `other_supply`.

## Silver re-run

After the parity report, against the parity runs of `impact-chain` (same package, same commands as `docs/reference/parity-kit.md`):

```bash
cd system/agent
git checkout impact-chain && uv sync
uv run innova-agent impact-run --data-dir <pkg> --out <out>/parity/announced --arrival announced --aggregates-only
uv run innova-agent impact-run --data-dir <pkg> --out <out>/parity/risk      --arrival risk      --aggregates-only
git checkout fix/open-qty-other-supply && uv sync
uv run innova-agent impact-run --data-dir <pkg> --out <out>/openqty/announced --arrival announced --aggregates-only
uv run innova-agent impact-run --data-dir <pkg> --out <out>/openqty/risk      --arrival risk      --aggregates-only
uv run innova-agent impact-compare --ours <out>/openqty/announced --reference <out>/parity/announced > <out>/openqty-vs-parity-announced.md
uv run innova-agent impact-compare --ours <out>/openqty/risk      --reference <out>/parity/risk      > <out>/openqty-vs-parity-risk.md
```

Sizing query (aggregates only), on the real contract package:

```bash
uv run python - <pkg>/contract <<'PY'
import sys, duckdb
c = sys.argv[1]
print(duckdb.sql(f"""
WITH e AS (SELECT d.sent_date AS as_of, d.a, d.s, d.n, d.r, coalesce(d.item, p.item) AS item
           FROM '{c}/delay_events.parquet' d
           LEFT JOIN '{c}/po_lines.parquet' p USING (a, s, n, r))
SELECT count(*) FILTER (WHERE p.d_received IS NULL OR p.d_received > e.as_of)          AS other_rows_reference,
       count(*) FILTER (WHERE p.d_received <= e.as_of AND coalesce(p.closed_flag, '') <> 'S'
                        AND coalesce(p.qty_received, 0) < p.qty)                        AS new_short_open_rows,
       count(*) FILTER (WHERE p.d_first_receipt <= e.as_of AND p.d_received > e.as_of)  AS partial_unknown_qty_rows,
       count(*) FILTER (WHERE p.d_received IS NULL AND p.closed_flag = 'S')             AS closed_never_received_rows
FROM e JOIN '{c}/po_lines.parquet' p ON upper(trim(p.item)) = upper(trim(e.item))
WHERE p.d_order <= e.as_of AND NOT (p.a = e.a AND p.s = e.s AND p.n = e.n AND p.r = e.r)
"""))
PY
```

Send back the two compare files, both `report.md` and the one-row sizing table. Expected: `cover_new` / `cover_base` / `delay_days` differences on a handful of events, all towards less shortage; no row only on one side; every invariant passes.

To keep both sides aligned, silver changes `build_impact_v0.py` (on a copy, per silver's rule 3):

```sql
SELECT e.event_id, p.d_original AS arr,
       p.qty - CASE WHEN p.d_received <= e.as_of THEN coalesce(p.qty_received, 0) ELSE 0 END AS qty
FROM sd.events e JOIN an.po_lines p ON p.item = e.item
WHERE p.d_order <= e.as_of
  AND (p.d_received IS NULL OR p.d_received > e.as_of
       OR (coalesce(p.closed_flag, '') <> 'S' AND coalesce(p.qty_received, 0) < p.qty))
  AND NOT (p.a = e.a AND p.s = e.s AND p.n = e.n AND p.r = e.r)
```

The compare key and columns do not change (`docs/reference/parity-kit.md` is unchanged).
