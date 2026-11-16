# Real-size performance (2 Nov 2026)

Question: does the app hold at Innova's real size? Target: the nightly run (impact-run plus
`run_daily_triage` for the day) under 2 min; API p95 under 1 s. The engine logic is frozen until
the parity report, so every fix below changes *how* data is read or reused, never *what* is
computed. Each fix has an output-equality test.

## Method

**Package.** `make seed-real` writes a real-scale contract package of **generated test fixtures** to
`system/agent/var/synthetic-real/` (git-ignored) in about 3 s:
`innova-agent seed-synthetic --scale real [--scale-factor F]` (`fixtures/chain_scale.py`,
`chain_scale_sql.py`). It is built in DuckDB SQL with seeded hashes (no Python loop over rows).
It covers two years (2024–2025): customer line → production order → components exploded through
phantom kits → PO lines bucketed per component, plus sub-assembly orders (climb), BOM demand,
end-state receipts, delay events (15 on the busy day 2025-06-16), weekly risk lists in both score
sets, and a stock projection. Common parts follow a power law: the most used component has about
69k component lines. The package passes `contract-check`. The small test package and its
default are unchanged.

| table | rows | target |
|---|---|---|
| production_components | 4,381,794 | 4.3M |
| po_lines | 98,697 | 93k |
| production_orders | 95,407 | 93k |
| customer_lines | 131,000 | 131k |
| delay_events | 1,150 | 1,150 |
| risk_scores | 236,502 (≈1,660 lines per Monday per set, ≤ 1,800) | 1,800 / week |
| stock_projection | 840,000 | (not exported by silver yet) |

**Bench.** `make bench` (`innova-agent bench --data-dir … --out …`, `innova_agent/bench.py`)
runs each measurement in a fresh Python process, so peak RSS is per step and "cold" means empty
caches. It writes `bench.json` and `bench.md` (aggregates only):
- impact-run: `run_reference` over all 1,150 events, announced and risk mode: wall time and peak
  RSS
- daily: open the package, `run_daily_triage` on the busiest day (cold, then again), then each
  working day of that week
- API (FastAPI TestClient, no network): `/ui/events`, `/ui/events/{key}`, `/ui/events/{key}/links`
  and `POST …/assistant` (rules mode). The first request is cold, then 20 warm requests over the
  day's items give p50 and p95
- Today, agent side: the two requests the page makes (`/ui/events-meta`, `/ui/events?limit=1000`)
- Today in a browser: `make bench-web` (Playwright, `system/web/e2e/perf.spec.ts`, skipped unless
  `PERF=1`). It runs on `next dev`, so the first load also compiles the page

Profiling used cProfile (py-spy is not installed). Laptop: Apple silicon, 12 cores, 24 GB.

## Before / after (real-scale package, busy day 2025-06-16: 15 announced + 49 predicted items)

| measure | before | after |
|---|---|---|
| impact-run announced: wall / peak RSS | 12.5 s / 4.1 GB | **1.9 s / 1.1 GB** |
| impact-run risk: wall / peak RSS | 12.3 s / 4.3 GB | **2.0 s / 1.1 GB** |
| daily: open package | 0.44 s | 0.83 s (loads the tables) |
| daily: busy day cold (builds the engine tables) | 13.6 s | **1.5 s** |
| daily: busy day again (same process) | 2.4 s | **0.35 s** |
| daily: week of 5 days, total / worst day | 10.1 s / 2.3 s | **3.0 s / 0.72 s** |
| daily: peak RSS | 4.3 GB | **1.3 GB** |
| **nightly** (impact-run + open + busy day) | 26.6 s | **4.2 s** |
| API cold (first request, any endpoint) | 13.7–13.8 s | **2.3 s** |
| API warm p95: events / detail / links | 3 / 2 / 3 ms | 3 / 2 / 2 ms |
| API warm p95: assistant | 641 ms | **120 ms** |
| Today, agent side: cold / warm p95 | 13.8 s / 4 ms | **2.3 s** / 5 ms |
| Today in a browser: first load / new day / warm p95 | **fails** (see below) | 1.9 s / 0.85 s / 0.47 s |

Both targets were already met before the fixes: nightly 26.6 s, and warm p95 under 1 s because a
day's run is cached. But a first request took about 14 s, and the web client aborts agent calls
after 10 s (`system/web/src/lib/api/client.ts`). So with the old code, **the first Today load after
a restart, or a new day, showed an error**. After the fixes every target holds with a wide
margin, including cold.

The largest event (1,884 links, on 2024-04-30) serves its detail and links (~890 KB each) in
5 ms warm.

## Fixes (profile first, then the top items)

| # | hot spot (profile) | fix | before → after | equality test |
|---|---|---|---|---|
| 1 | `reference.links._climb`: 10.5 s of the 12.5 s impact-run, 4.3 GB peak. Each join re-read and decompressed the parquet files (views) | `contract.reader.open_contract` loads every table into DuckDB memory once, in file order (`materialize=True`, default) | climb 10.5 → 0.13 s; impact-run 12.5 → 1.9 s; peak 4.3 → 1.1 GB; next-day daily run 2.3 → 1.7 s | `test_reference_run_is_equal_on_loaded_tables`: whole run, both modes, on the normal and a scaled package, against `materialize=False` (also checked once on the full real-scale package) |
| 2 | per-item reads in the daily run: `stock` 16 ms × 50, `received_lines` 4 ms × 50, `po_line` 4 ms × 50, `open_po_lines` 2 ms × 50, each with `upper(trim())` on every row scanned | `data/lookup.py`: normalised, sorted copies of `po_lines` / `stock_projection` built once per package (zone maps skip most of the table; the SQL text is otherwise the same). Memos per package: a supplier's received lines (one read, then bisect by `as_of`), stock per (item, day), the week's risk list, the engine tables of a set of pseudo-events (LRU 64) | per call: stock 7.9 → 1.3 ms (memo: µs), received 4.0 → 0.7 ms (memo: µs), po_line 2.1 → 1.1 ms; next-day daily run 1.7 → 0.66 s (bench "worst day" 0.72 s) | `ContractData()` vs `ContractData(fast=False)`: every read (with padded / lower-case codes), `run_daily_triage` on 5 days × 2 modes × 2 packages, memo copies and bound |
| 3 | assistant on a predicted item: `item_data` re-ran the links step for the item's single pseudo-event on each item's first question (0.3 s + selection) | `assistant/context.item_data` asks for the day's whole selection (a memo hit: the daily run asked for the same list) and cuts the item's event out. The links step treats each event on its own | assistant warm p95 641 → 120 ms | `test_item_data_equals_the_item_run_alone`: events, links, other supply and the 3 answers, against the item's pseudo-event run alone |
| 4 | `/links` payload (up to ~890 KB for 1,884 links) | optional `offset` / `limit` + `total` on `/ui/events/{key}/links`; default unchanged (all links), web unchanged | latency was already 5 ms: no change; the web may page later | `test_links_paging`: pages concatenate to the full list |

`/ui/events` is not paged: at most 64 items per day at this size (`limit` already exists).

Before / after digests of every output (engine both modes, 28 daily runs, ~300 API responses on
the normal and a scaled package) were also compared by hand at each step: all identical.

## Still slow, and why

- **Cold start ≈ 2.3 s** for the first API request after a restart or a new package: check the
  package (0.4 s), load it (0.4 s), build the engine tables for all 1,150 events (≈ 1 s), run the
  day (≈ 0.5 s). Within target. A warm-up at startup would hide it; not done (no need yet).
- **A new day ≈ 0.4–0.7 s**: mostly the frozen engine SQL on the day's 50 pseudo-events
  (`build_links` ≈ 0.3 s, where `_climb` is 0.11 s) and ~100 small DuckDB queries (≈ 1.6 ms
  each). Cached per day (LRU 32 days) after that.
- **Memory ≈ 1.1–1.4 GB** with the package in DuckDB memory. Fine on the on-prem minimum of 32 GB (docs/reference/deploy/innova-onprem.md), next to the ~10 GB model.
  A package several times larger would need DuckDB's `memory_limit` or an on-disk database
  file.
- **Impact-run Python part ≈ 1 s** (the per-event allocation loop and the table building in
  `reference/run.py`). This is engine code: left alone until parity.
- The detail page fetches the item and its links: the links come twice (~1.8 MB for the largest
  event). The web could use the item's links only, or page them. Left as is (UI change, not
  needed for the targets).
