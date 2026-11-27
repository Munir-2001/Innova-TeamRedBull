# Silver status: latest

The status of each of the ten boxes of the process diagram on the silver Mac (real data), as reported on 4 Nov 2026 (stock lines of steps 05, 06, 07 and 09: 20 Nov 2026, measured with the app engine). Every number comes from the [numbers register](../evidence/numbers-register-2026-11-03.md) (coming from silver). Aggregates only: no names, item codes or rows.

**Machine-readable.** `make step-docs` parses the table and the per-step details below. It renders the status table in the root `README.md` and section 6 of every step page; `make step-docs-check` fails if they disagree. Update this file, then run `make step-docs`.

| step | status | key number | last updated |
|---|---|---|---|
| 01 Email in | partial | nightly job on real data: 12.5 s | 2026-11-04 |
| 02 Delay event | partial | wave 2: 2,397 emails, 0 errors; 1,142 delay events on 920 PO lines | 2026-11-04 |
| 03 PO line | done | 816 delay events (v1, the parity base) | 2026-11-04 |
| 04 New date | done | parity: same outputs as silver's reference on all 816 events, both modes | 2026-11-04 |
| 05 Stock and other supply | partial | stock in the engine, `STOCK_MODE=on` by default; stock known on 809 of 816 live events (2025 reconstructed, 2024 backfilled; our estimate) | 2026-11-27 |
| 06 Production orders | done | flagged production orders late 18.0% vs 17.7% (816 events, stock = 0); 2025 events with reconstructed stock: 13.7% vs 11.2% | 2026-11-20 |
| 07 Customer orders | done | flagged customer lines late 61.9% vs 36.0%, no hindsight (lift 1.7×) | 2026-11-04 |
| 08 Supplier score | done | risk model (in parallel): top-50/week precision 74–77% vs a 36% base rate | 2026-11-04 |
| 09 Proposal | partial | 2025 events with reconstructed stock: 206 accept / 81 ask_partial / 28 chase + reconfirm / 3 chase (188 / 96 / 28 / 6 without) | 2026-11-20 |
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

- Why partial: stock is on by default since 27 Nov 2026 and known on 809 of 816 live events (2024 backfilled by the app, `innova-agent stock-backfill`, our estimate (backfilled)); live use still needs a current-stock view (#55), and partly received lines are netted pessimistically (no receipt quantity at as_of in the package).
- Stock on silver (20 Nov 2026): the Innova view `giacenze_20251231` turned out to be the balance at the end of 31/12/2024 (it reconciles with the movements up to that day, not to 31/12/2025). The 2025 stock is that anchor plus the stock movements, each dated on the later of its document date and its creation day: 387,694 rows, 24,999 item × warehouse pairs, the main warehouse and 20 subcontractor warehouses. It is "ERP stock as last edited", our estimate. The earlier rollback from 31/12/2025 and its numbers (315 → 213, 29.1%) are withdrawn.
- With stock (reconstructed stock, our estimate; 2025 events only; app engine, 318 events): stock known on 254 events (positive 213, zero 40, negative counted as 0 on 1), unknown on 64 (a PO line partly received 55, the email's item is not the PO line's 9). Events hitting production 130 → 112; events reaching customers 124 → 109; 18 events cleared, 0 newly hit.

### 06

- Events hitting production: 315 of 816 with stock = 0. With stock (reconstructed stock, our estimate; 2025 events only): 130 → 112 of 318.
- Late rate of flagged vs not-flagged production orders: 18.0% vs 17.7% (816 events, stock = 0). 2025 events: 11.7% vs 11.3% without stock (n 2,168 / 18,620), 13.7% vs 11.2% with reconstructed stock (n 1,055 / 19,733).

### 07

- Events reaching customers: 294 of 816 with stock = 0. With stock (reconstructed stock, our estimate; 2025 events only): 124 → 109 of 318.
- Backtest: flagged customer lines late 64.7% vs 34.0%. 2025 events: 66.3% vs 33.1% without stock (n 10,769 / 20,857), 69.8% vs 33.0% with reconstructed stock (n 9,808 / 21,819).
- Evidence without hindsight: flagged customer lines late 61.9% vs 36.0% (lift 1.7×); with Cyberplan links only, 64.8% vs 22.4%.

### 08

- The supplier score (late share, mean days late, p80 re-slip) is computed for each email day in the app; the numbers below are the risk model that keeps the list of likely-late lines up to date in parallel.
- Test period Apr–Dec 2025: PR-AUC 0.674, ROC-AUC 0.815.
- Top-50/week precision 74–77%, against a 36% base rate.
- Days-late error (MAE): 10.4 days vs 12.8 days.
- Email + model reach 22–29% of the supplier-caused late customer lines; email alone about 12%.

### 09

- Why partial: urgency thresholds are a draft pending Innova.
- Proposals with stock (reconstructed stock, our estimate; 2025 events only): 206 accept / 81 ask_partial / 28 chase + reconfirm / 3 chase; without: 188 / 96 / 28 / 6. 32 proposals change.

### 10

- Real Qwen assistant: numbers 11/11 correct, but slow (p50 22 s, 5 of 11 answers fell back). The rule-based assistant stays the default.
- API on real data: warm p95 2–5 ms; the first (cold) request 6–7 s.
- The tool never sends an email: every decision and draft copy goes to the append-only audit log.
