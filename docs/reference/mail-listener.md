# The mail listener: each email processed as it arrives (27 Nov 2026)

There is no nightly run for mail any more. A **listener** picks up every new email of the purchasing mailbox, stores it, decides cheaply whether it is about a **delay** or an **order confirmation**, and only those two kinds go further: a delay becomes a new item on Today (engine run for that event only), a confirmation a new row on the Confirmations list. Everything else is stored and counted, never highlighted.

Code: `steps/s01_email_in/sources.py` (where mail comes from), `triage.py` (the rules), `listener_store.py` (its store and read model); `system/agent/src/innova_agent/listener/` (`service.py` the flow, `cli.py` `innova-agent listen`, `overlay.py` the API side, `config.py`); `api/arrivals.py`; UI `system/ui/src/api/useNewEmails.ts`, `ui/NewMark.tsx`. Tests: `tests/test_listener.py`, `tests/test_listener_triage.py`, `system/ui/src/api/useNewEmails.test.tsx`, `system/web/tests/unit/ui-arrivals.test.ts`.

## 1. What it never does

- write to the ERP, Cyberplan, the mailbox (no `\Seen`, no label, no move) or `DATA_DIR`
- send an email
- put a subject, body, sender address, name or code in a log, a store row of its own, or its output (counts, hashes, class names only; text stays in the mail store, as with the nightly)
- call an LLM for mail the rules call `other`; call a cloud LLM without the consent guard (#52): the provider is `agents.factory.provider_for("intake")`
- decide anything with the LLM: the LLM reads (v3 fields, PDF values); rules, linking, the engine and the check decide

## 2. The flow per email

```mermaid
flowchart LR
  SRC["MailSource<br/>folder · mbox replay · (Gmail / IMAP)"] --> P["parse<br/>(PDFs read)"]
  P --> K{"arrival key<br/>already done?"}
  K -- yes --> SKIP["no-op"]
  K -- no --> MS["mail store<br/>(first copy wins)"]
  MS --> T{"triage rules"}
  T -- other --> O["stored, counted<br/>not highlighted"]
  T -- unsure --> R
  T -- delay --> R["v3 reading<br/>(provider + guard)"]
  T -- confirmation --> R
  R --> DE["delay events of THIS email<br/>(build_delay_events, as of its day)"]
  T -- confirmation --> C["Intake agent: PDF reading<br/>→ confirmations store → check"]
  DE --> PUB["listener store →<br/>published/ read model"]
  C --> PUB
  PUB --> API["API: engine for the new events only<br/>day cache dropped (VERSION)"]
  API --> UI["Today / Confirmations<br/>with a New mark"]
```

### 2.1 Store, idempotency

- The raw message is parsed by the nightly's `mailbox.parse_message` (same body cut, same PDF text cleaning).
- **Arrival key** = sha256 of normalised Message-ID + send time (UTC) + sender key + body hash: the parts of the mail store's variant id (`feat/linking-fixes`, shared Message-IDs). The same message offered twice (a re-poll, a replay, push and poll both) is one key and a no-op; a supplier system that reuses one Message-ID for another message is another key.
- The message goes into `mail.duckdb` (first copy wins). The listener's own rows go into `listener.duckdb`: `arrivals` (one per finished message), `attempts` (every try), `dead_letters`, `events` (the delay-event rows it built, numbered in insert order), `agent_runs` (audit of the agents it ran). Insert-only, numbered migrations.
- Every step after the store is idempotent too: a reading already stored under the key is not asked again, an event key already stored is not inserted again, a confirmation reading is first-copy-wins and the check is keyed by `CHECK_VERSION`. So a retry never duplicates anything.

### 2.2 Triage: delay, confirmation, other, or unsure

Rules first (`triage.py`, table-tested), on the subject and the **new part** of the body only (`llm_v3.cut`: `>` lines and the quoted history after "Il giorno … ha scritto" / "On … wrote" / "-----Original Message-----" are dropped):

| # | Rule | Kind |
|---|---|---|
| 1 | sender in Innova's own domains | other |
| 2 | automatic reply, out of office, bounce | other |
| 3 | delay words and confirmation evidence | delay (both paths run) |
| 4 | delay words: ritardo, slitta, posticipo, nuova data, delay, postpone, reschedule, Lieferverzug, retard, … | delay |
| 5 | confirmation: "conferma d'ordine", "order confirmation", "Auftragsbestätigung", … in the subject; an own PDF named or headed as a confirmation; or the words in the body with an own PDF | confirmation |
| 6 | a reply in a thread already highlighted (an earlier delay / confirmation) | unsure |
| 7 | a known supplier sender (wrote highlighted mail before, or in `supplier_domains`) writing a date or an order reference | unsure |
| 8 | anything else (newsletters, invoices, price lists, own mail, …) | other |

A forwarded PDF never counts as the email's own evidence (it is context, as in step 02). **Unsure** mail goes to the LLM: there is no extra classification call, the v3 reading the delay path needs anyway is the classification (`event_type`: `delay_notice`, `new_delivery_date`, `partial_delivery`, `anticipation` → delay; `order_confirmation` → confirmation, and the PDF reader runs too; anything else → other). With `--triage-only`, or no provider, unsure mail is stored and counted, not highlighted.

A **rule-triaged delay** still runs the delay path whatever its reading says (so no event is ever lost), and becomes `other` (not highlighted, no New mark) only when both agree: its reading is confident (high / medium) that it is neither a delay nor a confirmation (e.g. `solicitation`), **and** it gave no delay event and no confirmation document. Counted as `delay_not_by_reading` (28 Nov live test; `decisions.md`).

### 2.3 Delay path

1. The v3 reading (`extract._read_and_store`: silver's prompt, schema, validation, line cleaning) with up to two earlier thread messages from the mail store as context, into `readings.duckdb` under (provider, model, `v3`).
2. `build_delay_events` over the mail and readings stores **as of the email's Rome day**, against the current package's PO lines (`PackageIndex`, reloaded when the package changes). The builder is chronological, so only earlier mail informs this email's links (rules, thread, sender map), as in the nightly's `events` step. Only this email's rows are kept: the Part A `delay_events` rows, usable lines (high/medium link, confirmed date) plus medium order-level rows.
3. The rows go to `listener.events` and the read model is published.
4. **The engine runs in the API, for the new events only** (§2.6), at the email's day: live, that is today.

### 2.4 Confirmation path

If the email has own PDFs worth sending (`read.select_pdfs`: no drawings, catalogues, forwarded or too-long PDFs): the Intake agent (`read_confirmation`) reads them, the reading goes into `confirmations.duckdb` (source `listener`), and `run_confirmations` checks it against the package's PO lines as of the email day. The Confirmations list (`CONFIRMATIONS_STORE` = the listener's `confirmations.duckdb`) shows the row on the next load. The PDF reader needs a provider with `extract_json_pdfs` (Haiku); without one the email is still highlighted and counted (`confirmation_reader_unavailable`), and its v3 reading still feeds delay events when the confirmed date is later.

### 2.5 Everything else

Stored in the mail store (the thread memory and the sender map need it), one `arrivals` row with its rule, no LLM call, not in the published arrivals, not on any screen.

### 2.6 The API: new events without a restart

- The listener never touches `DATA_DIR`. After each message it writes `published/delay_events.parquet`, `published/arrivals.parquet` and last `published/VERSION`, each by atomic `os.replace`. The API never opens the listener's DuckDB file (a writer holds its lock).
- With `LISTENER_ROOT` set, `api/events.day_run` wraps the package in `overlay.WithListenerEvents`: each published row becomes an engine event as `build_events` makes one, with the stable id `500000 + event_no` (between the package's row numbers and the predicted pseudo-events' 1,000,000), and the engine builds links only for those events (`ChainData.engine_tables_for`, the predicted lines' path, memoised). An email the package already holds is left to the package: by email id, or (mail the package was built from, replayed) by `message_key`. Each published event row carries `message_key` = `mail_store.email_id_for(Message-ID)` (a hash; null without a Message-ID); the package's optional `email_ids` table (contract B17) maps its own email ids to the same key, and a match needs a package delay event sent the same day (a reused Message-ID on another day is another email). Without that table only package ids that already are message keys match.
- `overlay.sync_runs` runs under the run lock at each `day_run` / `item_day`: when `VERSION` changed, the cached runs of the days whose set of listener events changed are dropped (a new day, or one more event on a day that already had some; all on the first change), so the next call computes them. Two hooks in `events.py`, nothing else changed there.
- `GET /ui/arrivals?as_of` gives the highlighted arrivals (our email id, kind, the listener's arrival time, counts) of emails sent on or before `as_of`.

### 2.7 The "New" mark

Today and Confirmations mark a row whose email arrived since the planner last opened that screen in this tab (else in the 24 h before the newest arrival). Times are the listener's clock, never the browser's. The "last looked" time is kept in memory only: the UI's rule is that no API data goes into browser storage, so after a reload the 24 h window applies. "Only delays & confirmations" needs no filter: nothing else reaches either screen.

### 2.8 Retries, backoff, dead letters

A try that raises is one `attempts` row (status, error class or reason code, seconds) and is retried after `backoff_s × 2^n` (5 s, 10 s, … by default), up to `max_attempts` (3). Provider errors are not stored as readings (as in the nightly), so a retry asks again. Then the message is a **dead letter**: one row and its raw bytes in `<root>/dead/<key>.eml` (real mail: the root lies outside the repo). A dead letter is skipped on later offers; `innova-agent listen --dead-letters` lists them (keys only), `--retry-dead` tries them again (e.g. after the provider is back).

### 2.9 Ordering within a thread

- A poll's batch is processed in send order (`sources.send_order`), so a parent and its reply in one batch go parent first, and the reply sees the thread (rule 6, the thread context, the builder's thread links).
- A parent that arrives **after** its reply (late delivery, a batch boundary): the reply was already processed with what was known then and is not reprocessed (insert-only, as the replay rule wants: links use only earlier mail). The parent itself is linked with the reply visible as later mail, which the builder ignores. A reply that matters is usually a delay or confirmation by its own words; the rest is the known limit. Mitigation if it shows up: a short hold (`settle_s`) or a re-link of the thread's later emails when an earlier one arrives (not built).

### 2.10 Replies that quote earlier mail

Triage reads only the new part of the body, so "Grazie" over a quoted delay is `other` (tested). The v3 prompt also gets only the cut body (the thread context is labelled context), and dates are confirmed only against the email itself or its own PDFs (`clean.py`), so a quoted old date never becomes a new promise.

### 2.11 Audit and privacy

- `arrivals`, `attempts`, `dead_letters` and `agent_runs` hold keys (hashes), our email id, kinds, rules, counts, class names. The Intake agent's audit row is its `audit_details()` (names, tokens, a hash of the PDFs). Log lines: arrival key and error code only. The CLI prints counts.
- The machine lock applies to the package, the inbox folder or mbox, and the listener root; real mail with a root inside the repo is refused. The fake provider on real mail is refused (its empty readings would mark the mail as read).
- The published read model holds Part A delay-event rows (codes, dates) and hash ids: it lives under the listener root, outside the repo, next to the stores.

## 3. Mail sources

`MailSource.poll()` returns the raw RFC 822 messages that arrived since the last poll. All implementations read only.

| Source | Use | Status |
|---|---|---|
| `FolderSource` | `.eml` files dropped into a folder (demo, tests, an export saved by hand). Waits for a file still being written (`settle_s`) | built |
| `MboxReplaySource` | an existing `.mbox`, messages sent in `[since, until)`, in send order, `batch` per poll: arrival simulated on history | built, opened `rb` |
| `GmailSource` | Gmail API, the account an admin connected in Settings (OAuth, `gmail.readonly`; `docs/reference/connections.md`) | built (28 Nov): history poll, `messages.get(format=raw)`; tested against a mocked Google only |
| `ImapSource` | one IMAP folder with a password (Gmail / Workspace: an app password; `IMAP_*` in `.env`). Read-only: `EXAMINE`, `BODY.PEEK[]`, only `UID SEARCH` / `UID FETCH` ever sent. First poll by day (`SINCE`), then by UID above the last one, kept with UIDVALIDITY in `<root>/imap_state.json`; a new UIDVALIDITY searches by day again; `max_per_poll` per poll; the connection stays open and is opened again once when dropped | built (2 Dec 2026); tested against a fake server only |

## 4. Running it

```
innova-agent listen --source folder --path INBOX --root LISTENER_ROOT [--config listener.yaml] [--once]
innova-agent listen --source mbox --path FILE.mbox --since 2025-03-03 [--until D] [--batch N] --root R [--triage-only]
innova-agent listen --source gmail --root R [--since YYYY-MM-DD] [--triage-only]
innova-agent listen --source imap --root R [--since YYYY-MM-DD] [--triage-only]
innova-agent listen --dead-letters --root R
```

`--source gmail` reads the account connected in Settings > Connections (needs `CONNECTIONS_KEY` and `DATABASE_URL`); refused with `not_connected` until an admin connects it.

`--source imap` reads `IMAP_HOST`, `IMAP_PORT`, `IMAP_USER`, `IMAP_PASSWORD` (secret, `.env` only) and `IMAP_FOLDER`; refused with `imap_not_configured` without user and password. `--since` forces a re-read from that day (the store skips what it has); without it the poll goes on from the stored UID (from today the first time). Errors are reason codes only (`imap_auth_failed`, `imap_connect_failed`, `imap_folder_not_found`, `imap_connection_lost`, `imap_protocol_error`), never the server's text, the address or the password.

Without `--source` the source is `LISTENER_SOURCE` (default `folder`): the Windows service passes none, so switching between `imap` and `gmail` is one line in `.env`.

`listener.yaml` (all optional but `root`): `own_domains`, `supplier_domains`, `sender` and `linking` (as the nightly's `extract`), `system_prompt_file`, `max_attempts`, `backoff_s`, `poll_s`, `settle_s`, `timeout_s`. DATA_DIR, providers and the cloud guard come from `.env`.

**Try it on the live package** (data machine or a laptop with `MACHINE=local`; `LISTENER_ROOT` and the inbox under `REAL_DATA_ROOT`, outside the repo):
1. `.env` (API): `LISTENER_ROOT=<root>` and `CONFIRMATIONS_STORE=<root>/confirmations.duckdb`; restart the API once (`make reload-data`).
2. Run the listener: `cd system/agent && uv run innova-agent listen --source folder --path <inbox> --root <root> --config <root>/listener.yaml` (with `AGENT_INTAKE_PROVIDER=haiku` and the consent settings for real mail, or `--triage-only` to see only the triage).
3. Save a supplier email from the mailbox as `.eml` into `<inbox>`. Within `poll_s` it is processed; Today for the email's day shows the new item with "New" (as_of must not be after the package's export date: §6).

Docker: `system/infra/docker/compose.listener.yaml`, profile `listener`, off by default (`docker compose -f compose.yaml -f compose.listener.yaml --profile listener up -d listener`).

## 5. The live mailbox (Innova's mail is very likely Google Workspace)

| Option | How new mail is seen | Credentials and scope | For | Against |
|---|---|---|---|---|
| **Gmail API, poll of `users.history.list`** | every 1-2 min from the last stored `historyId`, then `messages.get(format=raw)` | a service account with domain-wide delegation to the purchasing mailbox only, scope `gmail.readonly` | read-only scope; no public endpoint; history ids make it exact and resumable | a 1-2 min delay |
| Gmail API + push (`users.watch` → Pub/Sub) | Pub/Sub message per change, then `history.list` | the above + a GCP project, a Pub/Sub topic (publisher Google's Gmail push service account (`gmail-api-push` at `system.gserviceaccount.com`)), a **pull** subscription (no public webhook) | seconds | more to set up; `watch` must be renewed daily; still needs the poll as a fallback |
| IMAP IDLE / UID poll | IDLE push on INBOX, UID above the last stored | Workspace IMAP needs OAuth (XOAUTH2) with the full `https://mail.google.com/` scope (there is no read-only IMAP scope), and IMAP enabled by the admin | standard, also works for Microsoft 365 | full mailbox scope; reconnects; IDLE drops after ~29 min |
| Microsoft Graph (if M365) | delta query / change notifications | `Mail.Read` application permission, limited by an application access policy to the one mailbox | read-only | only if the mailbox is not Gmail |

**Recommendation: Gmail API with `gmail.readonly`, history poll every 2 minutes first; add the Pub/Sub pull push when seconds matter.** All options stay behind `MailSource`, so the switch is a source class.

**Built on 28 Nov 2026 (owner's decision): OAuth user consent instead of the service account below.** An admin connects the mailbox from Settings > Connections with a Google OAuth client (web application) and the `gmail.readonly` scope; the refresh token is stored encrypted. Setup: `docs/reference/connections.md` §1.4. The service-account steps below stay as the alternative if Innova's Workspace admin prefers domain-wide delegation.

**What the Google Workspace admin must do**
1. Create a GCP project (or use Innova's) and enable the Gmail API.
2. Create a service account; in Admin console → Security → API controls → Domain-wide delegation, add its client id with **only** `https://www.googleapis.com/auth/gmail.readonly`.
3. Name the one mailbox it may read (the purchasing mailbox); the app impersonates only that address. Give us the key file (kept on the data machine, path in `.env`, never in git) or set up Workload Identity.
4. For push: a Pub/Sub topic with publish rights for Google's Gmail push service account (`gmail-api-push` at `system.gserviceaccount.com`) and a pull subscription for the service account.
5. Outbound HTTPS from the data machine to `gmail.googleapis.com` (and `pubsub.googleapis.com`).

## 6. ERP freshness without a nightly

The engine needs today's PO lines, production orders, customer lines, pegging and stock: an email of today linked against yesterday's package misses today's new POs, and the API refuses an `as_of` after the package's `export_date`.

| Option | How | For | Against |
|---|---|---|---|
| A. Read the live read-only views on demand, short cache (minutes) | the engine's reads go to the ERP views per event | always current | the engine builds links over whole tables (BOM explosion, allocation of every demand of the item): many queries per event on the ERP; the as_of rules and the contract check would move into live queries; the ERP must answer during work hours |
| **B. Light periodic refresh (default)** | `innova-agent nightly --steps export` every hour in work hours (07-19), only the tables that change: `po_lines`, `production_orders`, `production_components`, `customer_lines`, `prod_to_customer`, `mrp_pegging`, `stock_projection`; BOM, items, lead times, risk scores carried from the last full export (once a day, early morning) | the export, contract check, atomic `current` swap and the machine lock exist and are tested; the API and the listener already reload on a new package | up to an hour stale; a package swap makes the API rebuild the package's engine tables (warm-up, perf.md) |
| C. Hybrid | B, plus an on-demand refresh of `po_lines` only when an email names a PO the package does not know | fresh links for brand-new POs | more code; later |

**Default: B, hourly.** Needed before go-live: the export's carry of unchanged tables (`--steps export` today writes every table), `export_date = today` on an hourly package, and mounting the packages folder (not the `current` symlink) into the API container so a swap needs no container re-create.

**What Innova IT must allow:** a SELECT-only login (or read-only views) on the ERP and Cyberplan tables above, reachable from the data machine, polled hourly 07-19 plus once early morning; for option A, also the per-event query load during work hours.

## 7. Not done yet / limits

- `GmailSource` (OAuth) and `ImapSource` (app password) are built but not yet tried on a real account. A Gmail or IMAP error ends the run (exit 2): run the listener under a supervisor that restarts it (the Windows service does, backing off).
- IMAP: the last UID is stored when a poll returns, before the listener has processed the batch (as Gmail's history id): a process killed in between skips that batch until a `--since` re-read. No IDLE: a poll every `poll_s`.
- A parent arriving after its reply does not re-link the reply (§2.9).
- `/ui/day-status` (#51, `feat/engine-live-readiness`) answers "ready" for a cached run until the next `day_run` call drops it; after the merge, call `overlay.sync_runs` there too.
- Planner scoping: `/ui/arrivals` lists our email ids (hashes) of all suppliers; the rows themselves are scoped by Today and Confirmations, so a scoped buyer can only see marks on rows they may see.
- `/ui/arrivals` and the overlay read the published files on each call that needs them: small (one row per highlighted email), but not cached.

## 8. Real-history check (rules only, no LLM)

`innova-agent listen --source mbox --since 2025-03-03 --until 2025-03-31 --triage-only` on the mailbox export (read-only), scratch stores outside the repo, counts only:

| Kind | Rule | Emails |
|---|---|---|
| other | own domain | 976 |
| other | no signal | 252 |
| confirmation | subject / own PDF / body + PDF | 67 / 58 / 11 = 136 |
| delay | delay words / delay + confirmation | 2 / 1 = 3 |
| unsure (→ LLM) | known supplier with a date or order / thread follow-up | 78 / 12 = 90 |

1,457 messages (45 more were copies already seen). Highlighted by the rules alone: 139 (10 %); to the LLM: 90 (6 %); never read by an LLM: 1,228 (84 %). The delay words catch few emails: delays seem to come mostly inside confirmations and replies, so the unsure path matters. Next: compare these kinds with the v3 event types of the same emails.
