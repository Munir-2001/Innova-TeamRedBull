# Plan: the app's email pipeline (steps 1–3) feeds `delay_events` (16 Nov 2026)

Goal: email → LLM reading → PO-line link → delay event runs as code in the nightly, on live data, with no hand-run research scripts and no hard-coded lists. The impact engine (steps 4–9) is unchanged and keeps parity.

Decisions already taken with the owner are in `decisions.md` (16 Nov). This page is the order of work. Each step is one commit with its own tests, and `make test` passes after each.

## Findings that shape the plan
- **Silver's scripts use hindsight in four places:**
  - the tag → account map comes from all `po_lines`;
  - the supplier-code map comes from all v3 lines;
  - thread links go to any email in the thread;
  - the PO window ends on `coalesce(d_received, d_due, d_original)`.

  The app is strict (only what is known at the email date). The replay has a `silver` mode to measure the difference.
- **One link rule has no source.** v1 `supplier_item_open` is kept by `relink_emails.py`, but no script on disk produces it. Some `rule_link` rows may not be reproducible.
- **Contract fit.** `sender_role` allows 3 values, while readings also hold `marketing`. `selection_reason` is never null in the real package. `extract_lines` misses `d_received`, `actual_minus_new_date`, `qty_above_po` and `supplier_tag`.
- **The replay join works.** `llm_v3_lines.email_id` = `emails.parquet.i` for every line of the v3c run.
- **PR #46** (PDF attachments) edits `mailbox.py`, `extract.py`, `clean.py`, `store.py`, `llm_v3.py` and `config.py`. New logic therefore goes into new modules, with one-line hooks in those files.

## Architecture
One pure, chronological function shared by the nightly and the replay, in `steps/s03_po_line/delay_events.py`:

`build_delay_events(readings, emails, index, cfg, *, mode) -> DelayEventsResult`

It walks the emails by send time. Rule links, thread links, the sender map and the supplier-code map are built only from earlier emails. Linking is recomputed from the stored readings every night; the store stays insert-only.

## Steps
| # | Step | Main files | Depends on |
|---|---|---|---|
| S1 | Typed linking config: windows, tolerances, sender key, forwarder thresholds and overrides, excluded event types, `delay_events.source` | `steps/shared/nightly/config.py`, `system/config/nightly.example.yaml` | — |
| S2 | Sender key: email domain, or the configured anonymised pattern; the address is never stored | `steps/s01_email_in/sender.py` (new), hook in `mailbox.py` | S1 |
| S3 | Rule links: PO numbers in the text, three rules, year range from the data; strict / silver window | `steps/s03_po_line/rules.py` (new), `link.py` (`by_order`) | S1 |
| S4 | Sender map learned from history, forwarders detected by spread, config overrides | `steps/s03_po_line/sender_map.py` (new) | S1 |
| S5 | Linker completion: silver's 6 levels, sender supplier ranks (never filters), supplier-code item map, `open_total`, `none:already_received` | `steps/s03_po_line/link.py` | S3, S4 |
| S6 | Order-level events and the builder; solicitation never an event | `steps/s03_po_line/delay_events.py` (new) | S5 |
| S7 | `innova-agent link-replay`: silver's saved readings through the app's linking, no LLM, aggregates-only report per link method | `innova_agent/nightly/link_replay.py` (new), `cli.py`, `Makefile` | S6 |
| S8 | Store and extract wiring: email metadata, rule links, order events (additive DDL) | `steps/s02_delay_event/store.py`, `extract.py` | S2, S6; after PR #46 |
| S9 | Nightly `events` step writes `delay_events` into the package (`delay_events.source: store`, default `export`) | `innova_agent/nightly/runner.py`, `steps/s03_po_line/package_events.py` (new) | S8 |
| S10 | Planner groups Late / Confirmed / Open question in triage and the Today API | `steps/s03_po_line/groups.py` (new), `pipeline/models.py`, `api/events*.py`, `pipeline/triage.py` | — |
| S11 | Docs: nightly.md §7, progress, step pages | `docs/` | all |

## Order of work
1. S1.
2. Then S2, S3, S4 and S10 in parallel.
3. Then S5 → S6.
4. Then S7 and S8, then S9, then S11.

**Acceptance:**
- every step: its tests, then `make test`;
- S5–S9: also `make impact-run` + `make impact-compare` on the synthetic package, which must report PARITY;
- before switching `delay_events.source` to `store`: `link-replay` on live data, strict mode, with the agreement per link method above the threshold the owner sets.

## Risks
- **Parity ceiling:** the missing rule and silver's hindsight mean silver mode may not reach 816/816. Targets are set per method after the first replay.
- **Event ids:** `event_id` is a row number, so a nightly re-link can shift the `announced-<id>` keys in the audit log. A stable key is needed before the switch.
- **Cold start:** the learned sender map is empty at first; the optional anonymised-suffix prior or config overrides cover it.
- **PR #46:** S2 and S8 touch the same files. Keep the hooks minimal, and land S8 after #46.
