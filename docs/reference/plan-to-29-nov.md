# Plan: the app working on live data by Sun 29 Nov 2026

Agreed basis (16 Nov 2026): the NDA is signed and covers live data and cloud LLMs (see `decisions.md`, 16 Nov). Everything below runs on **Innova's live data**, read from the local DB files under `DATA_DIR`. Real files never go into git.

After 29 Nov: polish, rehearsals and the report only. Code freeze **4 Dec**, final event **15 Dec**.

Sources: the team meeting of 13 Nov (work split), the issues as of 17 Nov, the PRs (#46 and #43 merged into `dev` on 17 Nov; #48 and #47 next), `docs/email-pipeline-note.md`. All work merges into **`dev`**; `dev` goes to `main` after the run-through.

## 1. What "working on 29 Nov" means
1. **Live chain, no hand-run scripts:** mailbox file → LLM readings → the app's linking → `delay_events` (`source: store`) → impact engine → Today, every night on the data machine.
2. **Simulation of the email flow:** the nightly replayed day by day over the real 2025 mail. This is the demo, because the ERP export ends on 31 Dec 2025 and the app refuses dates after it (`api/events.py`, `as_of_in_data`). Real 2026 mail follows once Innova refreshes the ERP data.
3. **Order confirmations checked:** quantity, net price, date (against `d_original`) and item code, by deterministic code ported from the prototype (`compare.py`, `verify.py`).
4. **Agents on live data** (Claude Haiku, behind the consent guard):
   - **Intake:** parses emails and PDFs, including the order-confirmation mode.
   - **Analysis:** the chatbot on an event; it explains the impact chain with tool calls.
   - **Email:** drafts the reply; a planner approves.
5. **Redesigned screens** in `system/web` (shadcn):
   - Today, with Late / Confirmed / Open;
   - a Confirmations list (Mismatched / Matched);
   - the event page, with evidence and "how it was checked".
6. **Checks:** all tests green, the engine matches the live replay, docs updated.

## 2. Who does what (from the 13 Nov meeting)

| Person | Track | Issues / PRs |
|---|---|---|
| **Munir** | Email pipeline to the switch: #47, S8, the readings import, `source: store` | #49, PR #47 |
| **Munir** | Data storage: originals untouched, our own stores | #50 |
| **Munir** | Simulation of the 2025 email flow with the agents (the demo) | #51 |
| **Munir** | Agents: consent guard + `HaikuProvider` + `BaseAgent`; Analysis agent = the email chatbot; Email agent | #52 (with Stefan) |
| **Munir** | ERP export config + data into 2026; live mailbox | #55, #23 |
| **Munir** | Thread context; knowledge base for the chatbot | #57, #58 (after 29 Nov) |
| **Stefan** | #46 follow-ups before PDFs are on; the evaluation run with Qwen and Haiku; the Haiku adapter for `HaikuProvider` | #59, #4, #52 |
| **Jacopo + Iadi** | Order-confirmation check: port `compare.py` + `verify.py` into `steps/`; the confirmation-order agent is a mode of the Intake agent; double-check delay / confirmation / other on the evaluation run | #53 |
| **Iadi** | UI redesign with the planners: the prototype's screens into `system/web` with shadcn | #54, #15 |
| **Ines + Laura** | Report, slides and the **pie chart**, from register numbers only | #16, #14 |
| **Fatima** | XGBoost vs LightGBM; eval analysis; supply chain and impact | #56 |
| **Team** | Evaluation set: the 300 label emails with full email content and the parsed PDF text in its own column; LLM runs (v3 vs v3pdf); a manual check of the outputs | #4 |
| **Munir ↔ Innova** | Warehouses for stock; time terms; customer "late" field; planner costs | #1, #7, #2, #15 |

## 3. Every open issue and where it sits (17 Nov)

Closed on 17 Nov because their scope was done: #3, #6, #8, #12, #21, #22; #18 folded into #14.

| Issue | What | By 29 Nov? |
|---|---|---|
| #1 | Stock into the engine: only if `stock_projection` is in the live package by Fri 20; otherwise "stock unknown" | if data arrives |
| #2 | Customer "late" date field: waiting for Innova; keep `d_original` | Innova |
| #4 | Evaluation set: LLM runs on the 300 label emails + manual check | yes |
| #7 | Time terms: app side merged; export + one comparison run | after, unless #55 includes it |
| #14 | Numbers register (+ the evidence copy into `docs/evidence/`): new numbers by Sat 28 | yes |
| #15 | Planner test + costs: session Fri 20 | partly |
| #16 | Report, slides, pie chart, demo day | report by Sat 28; slides after |
| #17 | Single source of truth: the rule is in CLAUDE.md with #48 | yes |
| #19 | Project status (living): refreshed Tue and Fri | yes |
| #23 | Deployment + live mailbox: needs IT | partly |
| #49–#58 | The tracks of section 2 | see the timeline |
| #59 | #46 follow-ups (Stefan), before the evaluation run | yes |

## 4. Timeline

### Week 1: Tue 17 – Sat 21 Nov
| Day | What | Who |
|---|---|---|
| Tue 17 | **Done:** #46 and #43 merged into `dev`; #46 review and follow-up issue (#59); issues #49–#58 opened; #19 refreshed. **Left:** request to Innova IT (ERP refresh into 2026, read-only views, mailbox access); chase #2 | Munir |
| Tue 17 | Prototype hygiene: remove the real supplier PDF from the prototype repo and its history; demo threads stay in the shared NDA folder | Iadi |
| Wed 18 | #48 merged into `dev` (morning); #47 merged into `dev` (evening) after `make test`, engine parity and the replay | Munir |
| Wed 18 – Fri 20 | #59 follow-ups (date pattern, `num_ctx`, `read_pdfs` default) before the evaluation run | Stefan |
| Thu 19 – Fri 20 | S8: the store keeps sender key, domain, In-Reply-To and send time; a store-backed reader passes the stored line numbers | Munir |
| Fri 20 | ERP export config on the data machine (one SELECT per table) | Munir |
| Fri 20 | Planner session with the prototype screens: agree the layout items | Iadi, Munir, planners |
| all week | Evaluation set prepared (#4); model comparison (#56); report outline (#16) | team; Fatima; Ines + Laura |

**Merge checklist**
- [x] #46 merged into `dev` on 17 Nov. Docs updated to the live pipeline with PDF attachments on 17 Nov (step 01/02 pages, nightly.md, setup.md, email-pipeline-note.md; follow-one-email.md is generated and has no PDF step)

### Week 2: Mon 23 – Sun 29 Nov
| Day | What | Who |
|---|---|---|
| Mon 23 | One-off import of the 4,728 saved readings into the store | Munir |
| Mon 23 night | Evaluation run (#4): the label emails, v3 and v3pdf with Qwen; the confirmation check reads the same run. Haiku arm after the consent guard (#52) | Munir starts; Stefan |
| Tue 24 | The 2025 replay of the email flow; Today shows the last complete day; event URL by `event_key` | Munir |
| Tue 24 – Thu 26 | Confirmation check step in `steps/`, with table tests | Jacopo + Iadi |
| Wed 25 – Fri 27 | Consent guard, `HaikuProvider`, `BaseAgent`, Analysis and Email agents on live events | Munir, Stefan |
| Wed 25 – Sat 28 | Redesigned screens in `system/web` | Iadi, Munir |
| Fri 27 | Evaluation scores (#4) + receipt check → thresholds per link method → **flip `source: store`** | Munir |
| Sat 28 | New numbers into the register; pie chart drawn from it | Munir → Ines + Laura |
| Sun 29 | Docs, full checks, demo run-through on live data | all |

## 5. Decisions

| # | Decision | Status |
|---|---|---|
| 1 | Live data and cloud LLMs under the NDA; real files never in git; the software reads only the local DB files | **Decided** (16 Nov) |
| 2 | Merge #46 with PDFs off; the review items go to #59 | **Done** (17 Nov) |
| 3 | Backlog: import the 4,728 saved readings once, then read only new mail | Proposed |
| 4 | Today shows the last complete day; nightly at 02:00 for yesterday; mail sent on the run date is included | Proposed |
| 5 | Demo = replay of the 2025 mail; live 2026 mail after the ERP refresh | Proposed |
| 6 | The confirmation check is code; the LLM only reads the PDF | Proposed |
| 7 | Keep the code groups (Late / Confirmed / Open); change the prompt only if the Qwen check shows the label is often wrong | Proposed |
| 8 | Switch threshold per link method from the label scores; if the labels are late, from the receipt check, with order-level events kept medium | Proposed |
| 9 | Confirm a medium link, then draft (with an audit row) | After 29 Nov |
| 10 | No customer emails for 15 Dec; sales see the affected lines | Proposed |
| 11 | An audit row for every agent call (no text, counts and hashes) | Proposed |

## 6. After 29 Nov (or cut if late, in this order)
1. Knowledge base (F).
2. Full thread context (E).
3. Live IMAP/Graph mailbox, if IT has not answered.
4. Confirm-medium-then-draft.
5. Tie-break tuning for several open lines.
6. The "family" label.
7. PDFs in the nightly (`read_pdfs` stays off).

**Never cut:** the assistant panel, the number checks, no draft on medium/low links, the audit log, human approval.

## 7. Risks
- **#47 merge on Wed.** S8 and the switch wait on it; it carries the largest conflicts (with #46).
- **Labels late.** The switch then rests on the receipt check alone.
- **Too much for one person.** Munir has seven tracks. The confirmation check goes to Jacopo + Iadi, the screens to Iadi, the Haiku adapter to Stefan, and the knowledge base and thread context come after 29 Nov.
- **2026 mail needs an ERP refresh.** Without it, live 2026 emails find no PO lines.
- **Cloud LLM cost and limits:** count the tokens per run, and set the per-agent limits before the pilot.
- **Real files in git:** the prototype's supplier PDF must go.
