# Plan: the app working on live data by Sun 29 Nov 2026

Agreed basis (16 Nov 2026): the NDA is signed and covers live data and cloud LLMs (see `decisions.md`, 16 Nov). Everything below runs on **Innova's live data**, read from the local DB files under `DATA_DIR`. Real files never go into git.

After 29 Nov: polish, rehearsals and the report only. Code freeze **4 Dec**, final event **15 Dec**.

Sources: the team meeting of 13 Nov (work split), the open issues on 16 Nov, the open PRs (#43, #46, #47), `docs/email-pipeline-note.md`.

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
| **Munir** | Email pipeline to the switch: #47, S8, the readings import, `source: store` | new issue A, #47 |
| **Munir** | Simulation of the email flow with the agents (2025 replay) | #22 |
| **Munir** | Agents: guard + `HaikuProvider` + `BaseAgent`; Analysis agent = the email chatbot; Email agent | new issue B |
| **Munir** | Confirmation label: double-check delay / confirmation / other with a Qwen run | new issue C (with Jacopo) |
| **Munir** | Thread context: all earlier messages of a thread | new issue E |
| **Munir** | Connect the email account (live mail) | #23 |
| **Munir** | Knowledge base for the chatbot | new issue F (after 29 Nov) |
| **Stefan** | #46 fixes and merge; PDF runs with Qwen **and Haiku** (one pilot run each); the Haiku adapter for `HaikuProvider` | #46, B |
| **Jacopo + Iadi** | Order confirmations: port `compare.py` + `verify.py` into `steps/` as the confirmation check; the confirmation-order agent is a mode of the Intake agent (prompt) | new issue C |
| **Iadi** | UI redesign with the planners: bring the prototype's screens into `system/web` with shadcn | new issue G, #12, #15 |
| **Ines + Laura** | Report and slides; the **pie chart** (very important), from register numbers only | #16, #14 |
| **Fatima** | XGBoost vs LightGBM; technical research; eval analysis; supply chains and impact | #3, #22 |
| **Labelling team** | 300 hand-labelled emails (target Fri 27 Nov) and the scorer | #4, #21 |
| **Munir ↔ Innova** | ERP refresh into 2026; stock; time terms; customer "late" field; planner costs | new issue D, #8, #1, #7, #2, #15 |

## 3. Every open issue and where it sits

| Issue | Title (short) | In this plan | By 29 Nov? |
|---|---|---|---|
| #1 | Stock into the engine | Use it only if `stock_projection` is in the live package by Fri 27 Nov; otherwise "stock unknown" | if data arrives |
| #2 | Customer "late" date field | Chase Innova on Tue 17; keep `d_original` until answered | Innova |
| #3 | Risk model as second input | Fatima's model comparison (evidence only; no change to the app's model before the freeze) | yes (report) |
| #4 | 300 labelled emails | Labelling team, target Fri 27 | yes |
| #6 | Warning-days caveat | Ines + Laura put the caveat in the report | yes (report) |
| #7 | Time-term table | After 29 Nov unless the data machine exports it; the engine runs without T terms (Phase 0) | no |
| #8 | Contract v3 export + validation | The private ERP export config on the data machine (Fri 20) replaces the hand-made package | yes |
| #12 | Dashboard | Today day rule, event URL by key, redesigned screens | yes |
| #14 | Numbers register | New replay numbers in by Sat 28 (pie chart source) | yes |
| #15 | Planner test + costs | Planner session Fri 20; costs if Innova answers | partly |
| #16 | Slides + demo day | Ines + Laura; rehearsals 7–9 Dec | after |
| #17 | GitHub single source of truth | Every track has an issue (A–G opened Tue 17); this plan lives in the repo | yes |
| #18 | Sanitised evidence copies | Aggregates from the live replay (counts only) into `docs/evidence/` | yes |
| #19 | Project status (living) | Updated Tue 17 and Sun 29 | yes |
| #21 | Label-score CLI | Run on Fri 27 when labels are done; split per prompt version (#46) | yes |
| #22 | Evidence simulations | The 2025 replay of the email flow (Munir); Fatima's eval analysis | yes |
| #23 | Deployment kit | Connect the live mailbox (needs IT); the data machine runs the nightly | partly (IT) |

New issues to open on Tue 17:
- **A:** email pipeline to the switch;
- **B:** Haiku agents;
- **C:** order-confirmation check;
- **D:** ERP refresh into 2026;
- **E:** thread context;
- **F:** knowledge base;
- **G:** UI redesign port.

## 4. Timeline

### Week 1: Tue 17 – Sat 21 Nov
| Day | What | Who |
|---|---|---|
| Tue 17 | Post the #46 review; merge #43 and the rules PR; open issues A–G; refresh #19; send the request to Innova IT (ERP refresh into 2026, read-only views, mailbox access); chase #2 | Munir |
| Tue 17 | Prototype hygiene: remove the real supplier PDF from the prototype repo and its history; demo threads stay in the shared NDA folder | Iadi |
| Wed 18 | #46 fixes, then merge. **If not done by Wednesday evening, Munir takes them over.** | Stefan |
| Thu 19 | Rebase #47 on main and merge | Munir |
| Thu 19 – Fri 20 | S8: the store keeps sender key, domain, In-Reply-To and send time; a store-backed reader passes the stored line numbers | Munir |
| Fri 20 | ERP export config on the data machine (one SELECT per table) | Munir |
| Fri 20 | Planner session with the prototype screens: agree the layout items | Iadi, Munir, planners |
| all week | Labelling; model comparison; report outline | labelling team; Fatima; Ines + Laura |

**Merge checklist**
- [ ] After #46 merges: update the docs to the live pipeline with PDF attachments (step 01/02 pages, nightly.md, setup.md, follow-one-email.md)

### Week 2: Mon 23 – Sun 29 Nov
| Day | What | Who |
|---|---|---|
| Mon 23 | One-off import of the 4,728 saved readings into the store | Munir |
| Mon 23 night | Pilot run, 200 emails: Qwen with PDFs and the confirmation check; the same 200 with Haiku | Munir starts; Stefan |
| Tue 24 | The 2025 replay of the email flow; Today shows the last complete day; event URL by `event_key` | Munir |
| Tue 24 – Thu 26 | Confirmation check step in `steps/`, with table tests | Jacopo + Iadi |
| Wed 25 – Fri 27 | Consent guard, `HaikuProvider`, `BaseAgent`, Analysis and Email agents on live events | Munir, Stefan |
| Wed 25 – Sat 28 | Redesigned screens in `system/web` | Iadi, Munir |
| Fri 27 | Label-score + receipt check → thresholds per link method → **flip `source: store`** | Munir |
| Sat 28 | New numbers into the register; pie chart drawn from it | Munir → Ines + Laura |
| Sun 29 | Docs, full checks, demo run-through on live data | all |

## 5. Decisions

| # | Decision | Status |
|---|---|---|
| 1 | Live data and cloud LLMs under the NDA; real files never in git; the software reads only the local DB files | **Decided** (16 Nov) |
| 2 | Merge #46 after the four must-fix items (old date reader and 6k context when PDFs are off; `explicit_pdf` vs the contract; `read_pdfs` default False); the other findings follow | Proposed |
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
- **#46 slips.** S8, the pilot and the confirmation check wait on it.
- **Labels late.** The switch then rests on the receipt check alone.
- **Too much for one person.** Munir has seven tracks. The confirmation check goes to Jacopo + Iadi, the screens to Iadi, the Haiku adapter to Stefan, and the knowledge base and thread context come after 29 Nov.
- **2026 mail needs an ERP refresh.** Without it, live 2026 emails find no PO lines.
- **Cloud LLM cost and limits:** count the tokens per run, and set the per-agent limits before the pilot.
- **Real files in git:** the prototype's supplier PDF must go.
