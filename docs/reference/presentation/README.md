# Presentation kit

Assets for the team's slides and the demo. **The screenshots here come from the generated test fixtures, not the live data.** Real numbers come only from the numbers register (#14), as silver exports them.

## The one question

> *A supplier announced a delay. Does it hurt anyone, whom, by how much, and what should I do?*

## Architecture: `architecture.svg`

![How a supplier delay becomes a planner decision](architecture.svg)

How to tell it, in one minute:

1. **Email to event.** A local LLM reads the supplier's email and pulls out the type, the new date, the quantity and the PO. This runs on the silver Mac, where the real data stays.
2. **Event through the chain.** The delay event goes to its PO line, then the production orders short of that item, then the customer lines those orders serve. The result is a proposal: accept, chase, ask for a partial quantity, or chase and reconfirm the customers.
   - Deterministic code decides, and is covered by table-driven tests.
   - Only the *extra* shortage the delay causes counts.
   - Nothing known after the email date is used.
3. **Risk model as a second input.** Every Monday the model lists the open PO lines likely to be late. These lines go through the same chain, marked *predicted* and *our estimate*, so a delay can show up before the supplier writes.
4. **The planner decides.** Today ranks the items. The planner opens one, checks the impact tree and the draft, then accepts, edits or rejects. Every decision goes to an append-only log.
5. **Live data, kept out of git.** The app runs on Innova's live data, read from local files under `DATA_DIR` (parity with silver's engine on 816 real events). Real files never go into git: tests use generated test fixtures.

## Screenshots

All three come from the e2e stack on the generated test fixtures, anchor day 16 Jun 2025. Each comes in light and dark, in Italian (the app's default) in [`../screenshots/presentation-it/`](../../screenshots/presentation-it/) and in English in [`../screenshots/presentation/`](../../screenshots/presentation/), same file names.

| Screen | File | What it shows |
|---|---|---|
| Today (demo mode) | [`today-demo-light.png`](../../screenshots/presentation-it/today-demo-light.png) | The demo cases, then the day's list: the 5 supplier emails first, then the 40 predicted-late lines (our estimate, first 10 shown), each grouped by urgency. The counters filter the list |
| Event detail | [`delay-event-light.png`](../../screenshots/presentation-it/delay-event-light.png) | The decision at the top right (proposal "chase and reconfirm", Accept / Edit / Reject, a jump to the draft); the impact tree on the left: one PO line, two production orders, two customer lines (one late by 1 day) |
| Assistant panel | [`assistant-light.png`](../../screenshots/presentation-it/assistant-light.png) | "Why this urgency?", answered from the tools, numbers checked, tools used listed |

To regenerate: `SCREENSHOT_SET=presentation make screenshots` (Italian, into `presentation-it`) and `SCREENSHOT_SET=presentation LANG=en make screenshots` (English, into `presentation`). `today-390.png` and `today-1024.png` show Today at phone and small-laptop width.

## Demo path (about 3 minutes)

Open `/?demo=1` as a planner. The demo panel lists four cases, each picked from the data (hover a card to see its event key):

1. **Announced** (`announced-22`): the supplier's new date, the impact tree, a draft to check.
2. **Predicted** (`predicted-1000002`): late before any email. Point at the "our estimate" label.
3. **High, customers late** (`predicted-1000006`): 7 customer lines late, so the proposal is to ask for a partial quantity. In the assistant panel, ask "Which customers are late?", then "What if it arrives on <original date>?".
4. **Accept** (`announced-25`): the delay hits no demand, so the tool says accept and stays quiet.

Accept one case, then press **Reset demo**. This hides the demo cases' decisions; the audit log keeps every row. Use **Change day** to replay any 2025 day.

**On real data (silver).** The same path runs on Innova's real package on the silver Mac with `DEMO_REAL_DATA=true` (agent env; optional `DEMO_ANCHOR_DAY`), exact commands in `docs/reference/demo.md`. The cases are picked by the same rules from the real events, so their keys and numbers differ from the list above; the top bar and the panel say **Dati reali**, and a role with no match on the scanned days is named in the panel. Never show names on screen recordings.

## What to say, and what not to say

- **Say:**
  - The tool only advises: no email goes out without a click, and no ERP or Cyberplan date is ever changed.
  - It runs on-prem; see `docs/reference/deploy/innova-onprem.md`.
  - The LLM only reads emails and drafts text. Every number it states is checked against the engine's tools; if one fails, the rule-based answer is shown instead.
- **Do not:**
  - quote counts or rates from these screenshots as results, because they come from test fixtures
  - show real supplier, customer or people's names, even on the silver Mac's screen
