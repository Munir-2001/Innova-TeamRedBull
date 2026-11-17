# Team note: the app's own email pipeline, and the move to live data (16 Nov 2026)

Branch `feat/app-email-pipeline`, now on `dev`. **Update 17 Nov:** #46 (PDF attachments) is merged and the overnight build (branch `unsupervised-build`) added the pieces of §7; the status columns in §6 and §7 are of 17 Nov. The rest of the note is as of 16 Nov. Numbers come from the strict link-replay on the real mailbox (16 Nov, data Mac, counts only) and a breakdown of its app-only events the same day. Read it with your own Claude: it points to the files to open.

## 1. Where we stand

The impact engine (steps 4 to 9) works and keeps parity. It reads a table called `delay_events` (one row per "supplier says this PO line moves to this date"). Until now that table was made by hand-run research scripts on the data Mac. This branch rebuilds that part (email, LLM reading, PO-line link, delay event) as tested app code, and a replay on real data shows it reproduces 716 of silver's 816 events on the same PO line and adds 364 of its own. **The new code is not connected yet**: the nightly job still takes `delay_events` from silver's table, and the config switch `delay_events.source` is defined but nothing reads it. Four pieces are missing before the app can run the whole chain by itself every night: a stable event key, the store wiring (S8), the nightly `events` step (S9), and a live mailbox and ERP connection.

## 2. What changed on this branch

| Step | What | Main file |
|---|---|---|
| S1 | Typed config for linking, sender key, and `delay_events.source` (`export` or `store`) | `steps/shared/nightly/config.py` |
| S2 | Sender key on each parsed mail (domain or anonymised code; the address is never stored) | `steps/s01_email_in/sender.py` |
| S3 | Rule links: PO numbers found in the email text, three rules | `steps/s03_po_line/rules.py` |
| S4 | Sender → supplier map learned from earlier emails; forwarders detected by spread | `steps/s03_po_line/sender_map.py` |
| S5 | Linker with silver's six match levels; sender supplier ranks candidates | `steps/s03_po_line/link.py` |
| S6 | Chronological delay-event builder, with order-level events | `steps/s03_po_line/delay_events.py` |
| S7 | `link-replay` command: saved readings through the app's linking, no LLM, counts-only report | `system/agent/src/innova_agent/nightly/link_replay.py` |
| S10 | Planner groups Late / Confirmed / Open question in the Today API | `steps/s03_po_line/groups.py` |

Not done: stable event key, S8, S9, S11 (docs). 43 files changed, about 4,300 lines added, 8 new test files.

## 3. Effect on the impact engine and on planners

**Now (switch off, `source: export`).** No change to engine results. The engine still reads silver's 816 events. The only visible change is S10: each Today row carries a group, and `GET /ui/events?group=…` filters by it.

**After the switch (`source: store`).** The engine code stays the same; its input changes.

| | Silver's table | App's linking (strict) |
|---|---|---|
| Events | 816 | 1,118 |
| Line events, high confidence | 522 | 498 |
| Line events, medium | 71 | 285 |
| Order-level events, medium | 223 | 335 |
| Late / Confirmed (raw date vs original promise) | not measured | 658 / 460 |

- Of silver's 816: 716 same PO line, 38 another PO line, 62 not reproduced.
- On the 754 matched rows: new date equal 754/754, quantity 731/754, slip days 718/754.
- 28 solicitations (someone asking for a date) are left out on purpose.
- 364 events are app-only. 317 of them come from about 2,400 "wave 2" emails (mostly shipping notices) that were read after silver built its table, so silver never had them. Only 47 are real disagreements on emails both sides had.

**What this means for planners:**
- **Today list gets longer.** About 37% more events. The 460 "Confirmed" ones go to an info list, not to action cards, so the action list grows less than the total.
- **Fewer drafts per event.** The app drafts an email only when the link is `high` (`needs_draft` in `pipeline/chain.py`). Today 522 of 816 events (64%) are high. After the switch 498 of 1,118 (45%) are. The other 620 show the impact, marked "check the link by hand", with no draft.
- **Order-level events fan out.** One email about a whole order becomes one event per open line (up to 3). 335 such events, all medium. Each runs through the engine and can raise a proposal.
- **Proposals and priority** use the same rules as before. A wrong link gives a wrong proposal, so the medium events are where planner checks matter most.
- **38 events land on another PO line** than silver's. Nobody knows yet which side is right.

## 4. The teammate's questions

| Question | Answer on this branch |
|---|---|
| Q1. Do we link only delays? | No. Every reading line with a date is linked. Lateness is decided after linking, by comparing with the original promise. Reason: many confirmations and shipping notices carry a later date without calling it a delay. Solicitations are excluded. Planners see three groups made by code: Late, Confirmed, Open question. |
| Q2. Do we use the sender's supplier info? | Yes. Senders are anonymised as `FORNITORE_` + the last 4 digits of the supplier account. 98% of incoming emails carry it; 70% map to one account. The app now learns sender → supplier from earlier emails and uses it to **rank** PO candidates, never to filter. Forwarders are detected from data, not from a typed list. |
| Q3. The React prototype? | Later, after the chain runs end to end. |

## 5. Good things done

- No hard-coded lists. Windows, tolerances, thresholds, sender pattern and overrides are config.
- No hindsight. Silver's scripts read four things not known at the email date. The app does not. Measured cost of being strict: none (1,118 vs 1,113 events, same per-method table).
- One pure function serves both the nightly and the replay, and its result does not depend on input order (tested).
- Validation with no LLM run: the replay takes about 84 seconds.
- Privacy holds: the replay report has counts only, the address is never stored, a domain is never written to the package.
- 1,755 tests pass; lint, types and step docs clean; engine parity on synthetic unchanged.
- Old callers get the old answers: all new linker inputs are optional.

## 6. Drawbacks and risks

- **No ground-truth score yet.** Agreement with silver is not correctness. The truth is the hand-labelled set (#4/#21, in progress) and, as a proxy, ERP receipts. Until then we cannot say if the 364 extra events or the 38 PO-line differences are right.
- **The replay compares against an incomplete set.** Silver's 816 do not include wave 2. "364 app-only" overstates the disagreement. The fair comparison (only emails silver used) leaves **12** app-only events; 35 more are on emails silver read but used for no event; 317 are wave 2.
- **Receipt check (proxy, hindsight only in the report).** Share of linked lines received within 3 working days of the announced date is about the same for the app and silver per link method (e.g. rule link 63% vs 66%, one-of-several 60% vs 56%, order-level 55–57% vs 53–58%). On the 38 events on another PO line, silver's line was closer 13 times, ours 3 (10 ties, 12 without a receipt): silver is more often right there, mostly rule links. Next fix to look at.
- **62 events lost.** 30 `order_level_rule`, 22 `rule_link` (partly a silver rule that no script on disk produces; the owner accepted that), 10 others.
- **Order-level fan-out.** 335 medium events. If the supplier meant one line, the other lines are noise in Today.
- **Cold start.** The learned sender map is empty on day one. The 4-digit suffix prior and config overrides cover it, but early nights link worse than the replay shows.
- **Event ids (fixed 16 Nov).** Decisions are now stored under a stable `event_key` (email + line, + PO line for order events). Old rows keyed by the number are still read. Still open: the page URL uses the number, and there is no rule for an event that moves after a planner decided on it.
- **Events can change after a decision.** Even with a stable key, a re-link can move an event to another PO line or drop it. Since 16 Nov a decision stores its PO line, and one logged on another PO line than the event's current one is shown as stale ("decided on another PO line"), not as the event's decision. Still no rule for an event that disappears.
- **Old bare-id decisions (accepted).** Decisions logged before 16 Nov under a bare numeric id can still attach to whichever event holds that id. Accepted because such rows exist only in demo/dev databases. To revisit before go-live: count real rows; a rekey migration if any.
- **Line numbers in the key (fixed 16 Nov).** The builder now keeps the stored `line_no` (`EmailInput.line_nos`), so `event_key` is the same under `source: export` and `source: store`. The S8 reader must pass them.
- **PDF readings pending.** #46 is merged (17 Nov). The nightly reads PDFs only with `extract.read_pdfs: true`, which stays off until the evaluation run (#4) is scored. Then the text layer is read with pdfplumber; a PDF attached to the email is its own evidence, a PDF inside a forwarded email is context only. A date found only in the own PDFs is `explicit_pdf` in the store and `explicit` in `delay_events` (B13). Context window 6,144 for body-only v3, 16,384 for v3pdf. All numbers here still come from readings without attachments.
- **Merge conflicts with #46 (resolved).** Both are on `dev` since 17 Nov.
- **The switch is not used yet.** Since 17 Nov the S8 store reader exists, so `source: store` can run. It stays off until silver's readings are imported on the data machine and a few nights run on the stores (`nightly.md` §3b).

## 7. Moving to live data

The owner's requirement: the app runs the whole chain nightly on Innova's data, with no hand-run scripts.

**Done (code-complete, tested on synthetic):**
- Nightly runner: export → extract → score → analytics → atomic switch of `current`; a failed night keeps yesterday's package (`nightly/runner.py`).
- ERP export from read-only views or one SELECT per table, with a SQL guard (`steps/s01_email_in/export.py`, `sqlguard.py`).
- LLM extract into an insert-only, resumable store (`steps/s02_delay_event/`).
- Weekly risk scoring (`steps/s08_supplier_score/`).
- Linking and event building (this branch).
- Schedule and wrapper script are documented (`docs/setup.md` §5b, `docs/reference/deploy/innova-onprem.md`), not shipped as files.

**Missing, in order:**

| # | Piece | Files | Status |
|---|---|---|---|
| 1 | Stable event key: email + line (+ PO line for order events); audit log keyed by it | `steps/shared/engine/schema.py`, `engine/run.py`, `pipeline/models.py`, `api/events.py`, `exports/tables.py`, `evidence/replay.py`, `demo.py` | **Done** (16 Nov; `steps/shared/engine/keys.py`, decisions.md) |
| 2 | S9 core: turn builder output into the contract table and write it into the night's package; runner `events` step; export must not demand a `delay_events` view when `source: store` | new `steps/s03_po_line/package_events.py`, `nightly/runner.py`, `steps/s01_email_in/export.py` | **Done** (16 Nov): `source: store` fails the night safely until the S8 reader exists |
| 3 | Ground-truth proxy in the replay: score events against ERP receipts; compare only on emails silver had | `nightly/link_replay.py` | **Done** (16 Nov, results in §6) |
| 4 | S8: the store keeps email metadata (sender key, thread, reply-to, send time); extract calls the new linker inputs | `steps/s01_email_in/mail_store.py`, `steps/s03_po_line/store_inputs.py` | **Done** (17 Nov, T12): mail store without addresses, store-backed reader; off by default |
| 5 | Live mailbox. Only `mbox` and `maildir` work; IMAP and Microsoft Graph raise "not implemented" | `steps/s01_email_in/mailbox.py` (hook), new reader module | #46 merged; needs IT's choice and read-only access (#55) |
| 6 | ERP → package refresh without hands. The export code exists, but the mapping from Innova's tables to the contract columns lives only in silver's script and the hand-made package. It must become a private `nightly.yaml` (one view or SELECT per table) on the data machine | private config outside the repo | Can start now on the data machine; truly live needs IT's read-only views |
| 7 | Evaluation run with PDFs (#4: the label emails, v3 and v3pdf), then the switch threshold per link method | owner starts the run | #46 merged; planned Mon 23 Nov |
| 8 | Flip `delay_events.source: store`; retire silver's link scripts | config | After 7, the real originals registry, the readings import (`make readings-import`, `DRY_RUN=1` first) and a few nights with `extract.readings: v2` on the data machine |
| 9 | S11 docs; update the two-machine wording | `docs/reference/nightly.md` §7, `docs/setup.md`, `CLAUDE.md` | Docs updated 17 Nov (PDFs, stores); `CLAUDE.md` wording left for the owner |

**Done in the overnight build (17 Nov, branch `unsupervised-build`, see `docs/overnight-report.md`):**
- T01: order-level events carry their PO line's item.
- T02a: shared sender domains are never learned (`sender.shared_domains`, default empty). The empty-sender-key half (T02) is held for the owner: it moves the replay's builder counts.
- T03: rule links without regex stalls; replay 120 s → 18 s, same links.
- T04: decisions posted with `event_key`; a stale page gets 409.
- T05: own-PDF text into the builder; `explicit_pdf` written as `explicit`.
- T06: #59 follow-ups (date pattern, terms pages, `num_ctx`, old store).
- T07: the fake provider is refused on real data; a provider that is down fails the night.
- T08: one nightly at a time; the default day is today in Rome.
- T09: `export_date` follows the data; Today links to the last complete day.
- Built and off by default: the stores (run catalog, originals registry, mail and readings stores), S8, the readings import, their wiring into the nightly, simulation mode, and the agents layer (cloud consent guard, `HaikuProvider` with a stub client).

**Still to do:** the real originals registry and the real readings import, readings v2 and the source store on the data machine, the evaluation run (#4).

**Decisions the owner must take (they change the work):**
- **The machine lock.** `machine.py` knows `laptop` and `silver`. "End the laptop stuff" should not mean real data on teammates' laptops: that breaks the privacy rule. Suggested reading: keep the lock, treat the data machine or Innova server as the one live profile, and stop producing data by hand there. Renaming `silver` to a neutral name is optional and small.
- **The live config stays outside git.** It names Innova's mail domains. This is correct, not a leftover.
- **Backlog.** The nightly reads every email not from Innova's own domains. The mailbox file holds about 11,900 such emails; at about 41 seconds each that is roughly 135 hours of LLM time. Either set `since` and `limit`, or load silver's 4,728 saved readings into the app's store once. The second is new scope.
- **When planners see an email.** The night's run reads mail sent up to its date, and Today lists events sent on the chosen day. With one run at 02:00, today's emails appear tomorrow. Needs a check and a choice: a second run during the day, or Today opens on the last complete day.
- **Model card.** `score` needs silver's model exported as a card; `nightly.md` says it was not shared yet.

**Rules that still apply on live data:** no email is sent without a planner's click (the app has no send code); medium and low links never get a draft; MRP dates are never changed; logs and reports hold counts only; the ERP login is read-only; the LLM run is started by the owner.

## 8. What we need from the team

- **Stefan:** #46 is merged (17 Nov); the #59 follow-ups and the evaluation run (#4) are next.
- **Labellers:** finish the hand-labelled set (#4/#21). It is the only real score for the 364 extra events and the 38 differences.
- **Reviewers:** review this branch, mainly `delay_events.py`, `link.py`, `sender_map.py`; and the order-level rule (is one event per open line, up to 3, what planners want?).
- **The owner:** the five decisions in section 7; the switch threshold per link method; start the evaluation run with PDFs (#4).
- **Whoever talks to Innova IT:** read-only views for the ERP and Cyberplan, and read-only mailbox access (IMAP or Graph).
- **Everyone:** do not set `delay_events.source: store` or `extract.read_pdfs: true` yet.
