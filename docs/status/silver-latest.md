# Silver status: latest

The status of each of the ten boxes of the process diagram on the silver Mac (real data), as reported on 4 Nov 2026. Every number comes from the [numbers register](../evidence/numbers-register-2026-11-03.md) (coming from silver). Aggregates only: no names, item codes or rows.

**Machine-readable.** `make step-docs` parses the table and the per-step details below. It renders the status table in the root `README.md` and section 6 of every step page; `make step-docs-check` fails if they disagree. Update this file, then run `make step-docs`.

| step | status | key number | last updated |
|---|---|---|---|
| 01 Email in | partial | nightly job on real data: 12.5 s | 2026-11-04 |
| 02 Delay event | partial | wave 2: 2,397 emails, 0 errors; 1,142 delay events on 920 PO lines | 2026-11-04 |
| 03 PO line | done | 816 delay events (v1, the parity base) | 2026-11-04 |
| 04 New date | done | parity: same outputs as silver's reference on all 816 events, both modes | 2026-11-04 |
| 05 Stock and other supply | partial | with stock (warehouse 1): events hitting production 315 → 213 | 2026-11-04 |
| 06 Production orders | done | flagged production orders late 29.1% vs 17.6% (with stock) | 2026-11-04 |
| 07 Customer orders | done | flagged customer lines late 61.9% vs 36.0%, no hindsight (lift 1.7×) | 2026-11-04 |
| 08 Supplier score | done | risk model (in parallel): top-50/week precision 74–77% vs a 36% base rate | 2026-11-04 |
| 09 Proposal | partial | with stock: 603 accept / 157 ask_partial / 35 chase + reconfirm / 21 chase | 2026-11-04 |
| 10 Planner decides | done | assistant numbers 11/11 correct; API warm p95 2–5 ms | 2026-11-04 |

Status values: `done` (works on real data on silver), `partial` (works, with a known gap), `blocked` (waits on an input).

## Details per step

### 01

- Why partial: mail is read from .mbox / maildir files; no live mailbox connection yet.
- Nightly job on real data on the silver Mac: 12.5 s.

### 02

- Why partial: the extraction runs on the silver Mac; the package's delay_events still come from silver's script.
- LLM wave 2 on real emails: 2,397 emails, 0 errors.
- Delay events v2: 1,142 events on 920 PO lines. Delay events v1 (816 events) stays the parity base.
- Backtest unchanged with v2: 64.7% vs 34.0%.

### 03

- Delay events v1: 816 events, the parity base. Delay events v2: 1,142 events on 920 PO lines.

### 04

- Parity confirmed 3 Nov: the app engine gives the same outputs as silver's reference on all 816 real events, in both modes.

### 05

- Why partial: stock is not yet read by the engine (stock = 0).
- Stock arrived on silver: Innova view `giacenze_20251231` (stock per item, warehouse and phase at 31/12/2025; 40,737 rows, 21,892 items, 76 warehouses; warehouse 1 holds almost all). Rolled back to each email day with the stock movements (`movmag` × `tabcaum.tb_esist`, dated by `testmag.tm_datdoc`). Code 703 was confirmed to have no stock effect.
- With stock (warehouse 1), on silver: events hitting production 315 → 213; events reaching customers 294 → 192; proposals 603 accept / 157 ask_partial / 35 chase + reconfirm / 21 chase.

### 06

- Events hitting production: 315 with stock = 0; 213 with stock (warehouse 1, silver only).
- Late rate of flagged vs not-flagged production orders: 29.1% vs 17.6% with stock (was 18.0% vs 17.7% without).

### 07

- Events reaching customers: 294 with stock = 0; 192 with stock (warehouse 1, silver only).
- Backtest: flagged customer lines late 64.7% vs 34.0%. Customer-line flag with stock: 66.7% vs 35.2%.
- Evidence without hindsight: flagged customer lines late 61.9% vs 36.0% (lift 1.7×); with Cyberplan links only, 64.8% vs 22.4%.

### 08

- The supplier score (late share, mean days late, p80 re-slip) is computed for each email day in the app; the numbers below are the risk model that keeps the list of likely-late lines up to date in parallel.
- Test period Apr–Dec 2025: PR-AUC 0.674, ROC-AUC 0.815.
- Top-50/week precision 74–77%, against a 36% base rate.
- Days-late error (MAE): 10.4 days vs 12.8 days.
- Email + model reach 22–29% of the supplier-caused late customer lines; email alone about 12%.

### 09

- Why partial: urgency thresholds are a draft pending Innova.
- Proposals with stock (warehouse 1, silver only): 603 accept / 157 ask_partial / 35 chase + reconfirm / 21 chase.

### 10

- Real Qwen assistant: numbers 11/11 correct, but slow (p50 22 s, 5 of 11 answers fell back). The rule-based assistant stays the default.
- API on real data: warm p95 2–5 ms; the first (cold) request 6–7 s.
- The tool never sends an email: every decision and draft copy goes to the append-only audit log.
