# Planner test script (#15)

A 45-minute session with one or two Innova planners (buyer or MRP controller) on the new UI (`/ui`). It answers two questions for the final event: **can a planner use it without help, and how often does the planner agree with the proposal?** Results are recorded as aggregates only (template below).

## Setup (before the session)

| What | How |
|---|---|
| Data | **Replay**, not today's mailbox: a simulation of a past window on the live package (`innova-agent simulate --package <live package> --root <outside repo and DATA_DIR> --from 2025-10-06 --to 2025-10-17 --source export`, then the API with `SIM_ROOT` / `SIM_ID`, see `system/ui/README.md`). A day with 3–8 items is picked beforehand (the band shows the day's counts). |
| Fallback | The synthetic package (`make seed-synthetic`, `make dev`): same screens, invented codes. Use it if the live package is not on the machine, or if a guest not covered by the NDA joins. |
| Switches | `SHOW_EMAIL_TEXT=true` only with Innova planners in the room (their own mailbox); `DEMO_REAL_DATA=true`; stock on (`STOCK_MODE=on`), T2 as the app default (`MARGIN_T2=median`). Everything else as in the repo. |
| Accounts | One `mrp_controller` user per planner (Settings, admin), plus one `sales` user for task 6. |
| Nothing is sent | "Mark as sent" only records the decision. Say this at the start. |
| Roles in the room | One moderator (reads the tasks, does not help), one note-taker (timer + results sheet). |

Before the session the note-taker opens the results sheet (template below) and writes down the simulated day, the commit, the package (`MANIFEST.json` export date) and the switches.

## Tasks

Read each task aloud. Start the timer when the planner starts, stop it when they say "done" or after the time limit. No help during a task; after it, answer questions.

| # | Task (said to the planner) | Screen | Time limit | What we record |
|---|---|---|---|---|
| 1 | "Here is today's list. Which supplier delay would you handle first, and why?" | Supplier follow-up (to do tab) | 3 min | time to first choice; chosen item = top of the list? (yes / no); reason category (customer late / production hit / supplier / other) |
| 2 | "Open that delay. Which customer orders are hurt, and by how many days?" | the case, impact tree | 4 min | time; finds the customer lines (yes / partly / no); reads the slack as "our estimate" (yes / no) |
| 3 | "What does the tool propose? Do you agree? Act on it: accept, edit or reject." | the case, proposal + decision | 4 min | time; decision (accept / edit / reject); if edit or reject: reason category (wrong link, stock known, customer already informed, supplier always late, other) |
| 4 | "The link to the order is marked 'check by hand'. What do you do?" | a medium/low-confidence case | 3 min | time; checks the link before acting (yes / no) |
| 5 | Repeat tasks 2–3 on the next three items of the list, at the planner's own pace. | Supplier follow-up | 10 min | per item: time to decision, decision vs proposal |
| 6 | (sales user) "A customer calls: which of their deliveries are at risk this week?" | Customer deliveries | 3 min | time; finds the line (yes / no) |
| 7 | "Which supplier gives you the most trouble this month?" | Supplier analysis | 2 min | time; uses the score / profile (yes / no) |

Closing questions (5 min, notes as categories, no quotes with names):
- How do you find these delays today, and how long does that take per day? (minutes, the planner's estimate)
- Would you trust the proposal without checking? For which kinds of delay not?
- What is missing on the case to decide without opening the ERP?
- One thing to remove.

## What to time and how

- **Time per task** in seconds, from the end of the instruction to "done" (or the limit: then "not done").
- **Time to decision per item** (tasks 3 and 5): from opening the case to the decision click.
- **Today's time per delay** (closing question): the planner's own estimate, minutes per delay email today. This is the baseline for the value calculator (`minutes_per_alert_review`, `minutes_saved_per_chase_automated`, #22).
- Errors: wrong item opened, help asked, a screen not found within the limit.

## Decisions vs proposal

Every decision in the session is in the append-only audit log (one row per accept / edit / reject, with the proposal and the event key). After the session count from the log, not from notes:
- decisions per proposal type (`accept`, `ask_partial`, `chase`, `chase_and_reconfirm_customers`) and per action (accept / edit / reject);
- **agreement rate** = accept / all decisions, overall and per proposal type, with n;
- reasons for edit / reject, as the categories of task 3.

Export only these counts. Never copy event keys, order numbers, supplier or customer names from the log into the results.

## Results template (aggregates only)

Copy into `docs/evidence/planner-test-results-<date>.md` after the session. Counts, times and categories only: no names, no codes, no quotes, no screenshots of live data.

```markdown
# Planner test results, <date>
Session: <n> planners (roles: <n> buyer, <n> mrp_controller), moderator + note-taker; commit <sha>; package export date <date>; simulated day <date>; data replay | synthetic.

| task | planners | done within limit | median time (s) | min–max (s) | notes (categories) |
|---|---|---|---|---|---|
| 1 pick first | | | | | top of list chosen: n of N |
| 2 customers hit | | | | | found: yes n / partly n / no n |
| 3 decide | | | | | |
| 4 check by hand | | | | | checked first: n of N |
| 5 three more items | | | | | |
| 6 customer view (sales) | | | | | |
| 7 supplier analysis | | | | | |

| proposal | decisions | accept | edit | reject | agreement |
|---|---|---|---|---|---|
| accept | | | | | |
| ask_partial | | | | | |
| chase | | | | | |
| chase_and_reconfirm_customers | | | | | |
| all | | | | | |

Edit / reject reasons: wrong link n, stock known n, customer already informed n, supplier always late n, other n.
Time per delay today (planner estimate, minutes): median <m>, range <a–b> (n).
Time to decision in the tool (s): median <m>, range <a–b> (n items).
Closing questions: top 3 categories each, with counts.
Caveats: replay day, n planners, the planners knew the past outcome? (yes / no).
```

## After the session

- Add the agreement rate and the two time medians to the numbers register (new dated version), with this doc as the method and the caveats above.
- Put the planner's time estimate next to the placeholder minutes in the costs file only when Innova confirms them (#15); until then the value report stays marked as placeholder costs.
