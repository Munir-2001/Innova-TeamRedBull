# Nightly jobs (#23)

Silver's three nightly steps, ported into the repo as one configurable CLI job. It runs on Innova's live data on the data machine (§6); its tests use generated test fixtures.

```
innova-agent nightly --config nightly.yaml [--steps export,extract,score] [--as-of YYYY-MM-DD]
make nightly CONFIG=path/to/nightly.yaml [STEPS=export,score] [AS_OF=2026-11-02]
```

Without `--as-of` the day is today in Rome. One run at a time: a run holds `<output_root>/.lock`; a second one is refused (exit 2) and writes nothing.

Code: `system/agent/src/innova_agent/nightly/` (runner, CLI), `steps/shared/nightly/` (config, analytics), `steps/s01_email_in` (export, package, sqlguard, mailbox), `steps/s02_delay_event`, `steps/s03_po_line/link.py`, `steps/s08_supplier_score`. Example config: `system/config/nightly.example.yaml` (placeholders only).

**Install the scoring dependencies**: `uv sync --extra risk` (xgboost, scikit-learn, joblib). `make nightly` already passes `--extra risk`. On macOS, xgboost also needs the OpenMP runtime: `brew install libomp`.

**What the jobs never do:**
- write to the ERP, Cyberplan or the mailbox
- send email
- call the network, except Ollama on localhost when `extract.provider: ollama`, and the Anthropic API when `extract.provider: haiku` (through the cloud guard only; §2, "The cloud provider")
- put an email body, subject, sender or data value in a log

## 1. Layout and runner

Everything the jobs write lives under `output_root`:

| Path | What |
|---|---|
| `packages/<run_id>/contract/` | One contract package per successful night: the parquet files and `MANIFEST.json` (`docs/reference/contract_v3_schema.md`) |
| `packages/<run_id>/innova_analytics.duckdb`, `emails/`, `model/`, `MANIFEST.json` | The app's analytics store, derived from the package by the `analytics` step (§1a) |
| `current -> packages/<run_id>` | A relative symlink. **Point the app's `DATA_DIR` here**, and run `make reload-data` after each night |
| `extraction/extract.duckdb` | The insert-only extraction store (§3), with `extract.readings: legacy` (the default) |
| `<stores.root>/mail.duckdb`, `readings.duckdb`, `catalog.duckdb` | Our own stores (§3b), only when `stores.root` is set; may live outside `output_root` |
| `<stores.root>/confirmations.duckdb` | Order-confirmation readings and their checks against the PO (§3c), only with a `confirmations:` section |
| `logs/nightly.jsonl` | One JSON line per step: `run_id`, `as_of`, `step`, `status`, `seconds`, `counts` or `error` |

**Order of work**
0. The run takes `<output_root>/.lock`. With `originals_registry` set, every registered original is re-hashed first (§3b); a missing or changed file fails the night before anything is read.
1. The night's package is built in a new folder: by `export`, or, when only `score` runs, as a copy of `current`.
2. `extract` reads the mail and writes to the store. It links against the new package, or against `current` when there is no new package.
3. `events`, only with `delay_events.source: store` and a new package: rebuilds the package's `delay_events` from the stored readings (§3a). With `source: export` (the default) there is no `events` step and the package is the export's, byte for byte.
4. `score` appends to the new package. Then `confirmations`, only with a `confirmations:` section: the stored confirmation readings checked against the new package (or `current` when the night builds none), into `confirmations.duckdb` (§3c); the package is not changed.
5. `analytics` writes the app's analytics store next to the package (§1a).
6. The package is checked with the contract reader (`check_package`), and the store must open (`DataStore`).
7. `current` is replaced by `os.replace` of a fresh symlink. This is atomic on POSIX.
8. Packages beyond `keep_packages` are pruned, never the current one.
9. With `stores.root` set, each step's status, counts and seconds went into `catalog.duckdb` as it ended, and the run's row is written last, `ok` or `failed` (§3b).

**After the switch**, `make reload-data` recreates the agent API container: Docker resolves the `current` symlink when a container is created, so a restart alone keeps yesterday's package.

### 1a. `analytics`: the app's store from the package

The top bar, Orders at risk, Customer deliveries and search read the analytics store (`readmodel/store.py`), not the contract package. The step (`steps/shared/nightly/analytics.py`) derives it from the night's `contract/`, so `current` is a complete `DATA_DIR`. It writes only into the new package folder, never into `current` or the app's data, and it is deterministic (same package, same files).

| Store file | From |
|---|---|
| `po_lines`, `production_orders`, `production_components` | The contract tables, unchanged |
| `prod_customer_chain` | production_orders + `prod_to_customer` + `customer_lines` (as-built link); `prod_due` = the planned completion `d_original`; the end-state lateness columns stay null |
| `emails/emails`, `email_annotations`, `email_llm_notes` | One row per `delay_events` email (its first line), sent at noon of `sent_date`; direction from `sender_role`; event, reason and new date. No subject, sender or body |
| `emails/email_order_links` | One row per linked delay-event line (`items` = its item, `confidence` = `match_confidence`) |
| `model/predictions_test` | The `tuned_train_only` risk scores with `scored_on` = their Monday; the store takes the latest score known at as_of |
| `MANIFEST.json` | `synthetic` and `export_date` of the package, so the machine lock and `whereami` see the store as the package |

Email ids are the contract's numeric ids; a non-numeric id gets 10^12 + its rank.

**On failure:**
- The first failing step stops the run, and the new folder is deleted.
- `current` stays on yesterday's package.
- The log records the step as `failed`. The error message is kept only for the job's own errors, which hold names and counts only. Any other error is logged by its class name, because database and parser messages can quote data values.
- The CLI exits with 1 (2 for a refused config).

**Risk scores across exports.** When the export has no `risk_scores` view, the previous package's `risk_scores` are carried into the new package (`risk_carried`), and `score` appends to them.

## 2. `export`: the contract package from read-only views

**Reads:**
- the source database named by `export.source.url` (a SQLAlchemy URL; the password comes from the environment variable named in `password_env`)
- one query per contract table: `view: schema.name` (`SELECT * FROM` it) or `sql:` (one SELECT/WITH statement)

**Writes:** `packages/<run_id>/contract/*.parquet` and `MANIFEST.json`, with `run_date = as_of`, `data_through` (the latest order / receipt / completion / shipment date not after as_of) and `export_date` = `data_through` when that is more than `export.fresh_within_days` (default 7) behind as_of, else as_of (data-contract B14); `synthetic` from the config, and `source: nightly-export`. Then it runs the contract check.

**Stale feeds** (27 Nov 2026, `contract.schema.FRESHNESS`): the check also measures how far `mrp_pegging` (3 days), `mrp_moves` (7), `stock_projection` (3) and `risk_scores` (7) end before `export_date`. A feed past its limit, or empty, is a warning, not a failure: the night publishes, the log counts it as `stale_feeds` and `make contract-check` prints it (day counts only). Past 3 days the engine marks every event's stock `unknown_stale`.

With `delay_events.source: store`, `delay_events` needs no view and is not read even when one is configured. The contract check then runs in the `events` step, once the table is written (§3a).

**Read-only, enforced twice:**

| Source | How the connection is made read-only |
|---|---|
| DuckDB (`duckdb:////abs/file.duckdb`) | `duckdb.connect(path, read_only=True)` |
| Postgres | `SET TRANSACTION READ ONLY` as the first statement; the transaction is always rolled back |
| SQLite | `PRAGMA query_only = ON` |
| Any other dialect (e.g. `mssql+pyodbc`) | Refused unless `trust_readonly_login: true`, which states that Innova IT's login is SELECT-only |

- **SQL guard** (`sqlguard.py`). Every query must be one statement starting with SELECT or WITH. After comments, literals and quoted names are stripped, no write or session keyword may remain (INSERT, UPDATE, DELETE, MERGE, CREATE, DROP, ALTER, COPY, ATTACH, PRAGMA, SET, CALL, EXEC, INTO, …). `replace(...)` stays allowed as a string function. View names must be plain identifiers.
- **Columns.** Columns are picked by contract name. Extra columns are ignored, and a missing column is an error. Values are coerced to the contract type (text, double, integer, date, boolean). A value that does not convert is reported by table and column only.
- **Cyberplan tables are text in the contract.** Cast them to text in the view: a numeric `QTY` would come out as `12.0`.

## 3. `extract`: the LLM reading of new emails

**Reads:**
- the mailbox: `kind: mbox` (read `rb`, split like silver's `parse_mbox.py`) or `kind: maildir`. IMAP (read-only `EXAMINE`) and Microsoft Graph (`Mail.Read`) are stubs that raise "not implemented" (TODO, once IT grants the access, deploy §3).
- `po_lines` and `item_master` of the package, for the link candidates

**Writes:** `extraction/extract.duckdb`, insert-only, keyed by message-id:

| Table | One row per | Notes |
|---|---|---|
| `extract_runs` | attempt (`message_id`, `attempt`) | `status` ok/failed, `error` = a reason code (`provider_error:<Class>`, `model_stop:<reason>`, `invalid_json`, `invalid_output:<field>/<type>`, `missing_date`, `error:<Class>`), the reading's fields, `raw_json`, `seconds` |
| `extract_lines` | extracted line (`message_id`, `line_no`) | The cleaned line (dates, `date_status`, `qty_status`, `split_status`, order number), the picked PO line, `match_level`, `match_confidence`, `qty_scope`, `qty_used`, `usable` |
| `link_candidates` | candidate PO line per extracted line | `rank` (1 = the pick), level, confidence, hit flags |
| view `delay_events_v` | usable line | A confirmed new date and a high or medium link, as silver's line-level `delay_events` |

**Per email** (silver's `llm_v3.py`, then `build_delay_events.py`):
1. **User prompt.** Email date and weekday, subject, up to 2 earlier thread messages (most recent first, 800 characters, "from Innova" when the sender's domain is in `own_domains`), and the cut body (quoted history dropped, 6,000 characters, `truncated` flag).
   - **PDF attachments** (prompt `v3pdf`, only with `extract.read_pdfs: true`; off by default until the evaluation run, #4). The text layer of each PDF is read with pdfplumber, page by page, only for the emails read that night and the earlier messages of their threads. A PDF with more than `extract.pdf_max_pages` (60) pages is not read; one without usable text is marked unreadable, never guessed. Cleaning drops terms pages, repeated headers and legal, bank and contact lines, never a line with order data (`steps/s01_email_in/attachments.py`).
   - **Own vs forwarded.** A PDF attached to the email itself is `own`. A PDF inside a forwarded email is `forwarded`: context only. The prompt adds the email's own PDFs first, most relevant first (confirmations, delivery notes), sharing the budget fairly; the thread messages' PDFs are context.
   - With PDFs off, the prompt is `v3` (body only), as silver's run.
2. **One `extract_json` call** with the v3 JSON schema, through a third protocol in `llm/provider.py`, `JsonExtractor`:
   - `OllamaProvider` posts `/api/chat` with `format` = the schema, temperature 0, `num_ctx` from `extract.num_ctx` (default 6,144 body only, as silver's `ask()`; 16,384 with `read_pdfs`, where 6,144 is too small) and `keep_alive` 1h, as silver's `ask()` does. Ollama's token counts are stored per email (`prompt_tokens`, `ctx_full`). Whether those counts hold with a long prompt (prompt cache, cut prompt) is checked once with `cd system/agent && uv run python scripts/check_ollama_tokens.py` (invented text only, GPU free; not yet run, see progress.md).
   - `HaikuProvider` (`extract.provider: haiku`) sends the same system prompt, user prompt and schema as structured output. It is built by the runner, never by the step ("The cloud provider" below).
   - `FakeProvider` returns a valid reading with no facts.
   - `ScriptedExtractor` (`llm/scripted.py`) replays a script in tests.
3. **Validation.** The output is validated by the pydantic `V3Reading`. A failure is recorded with the field names, never the values.
4. **Cleaning** (`clean.py`):
   - dates outside the window are nulled
   - the new date is confirmed against the text (explicit / relative / recomputed). A date found only in the email's own PDFs is `explicit_pdf`; one found only in the thread or in a forwarded PDF is never confirmed. In the package's `delay_events`, `explicit_pdf` is written as `explicit` (Part A has no `explicit_pdf`; `data-contract.md` B13). The `events` step gets the own PDFs' text too (`EmailInput.pdf_text`, from the mail store)
   - the quantity is checked in the text
   - partial-split check
   - order-number parse
5. **Linking** (`link.py`):
   - the item is fixed (catalogue prefix, unique extension)
   - candidates = the item's PO lines ordered on or before the email + 30 days and not received before the email
   - levels: `llm_order`, `item_main_supplier_*`, `item_any_supplier_*`; a PO entered after the email ranks last unless the order number matches
   - quantity scope as silver's

**Resumable:**
- A message-id with an `ok` row is never read again.
- A failed email is retried on the next run, up to `max_attempts` (default 3).
- **Provider down** (17 Nov 2026): before reading, the step asks the provider's `status()`; a server that is down or lacks the model fails the step. During the run, `extract.provider_down_after` (default 3) emails in a row failing at the provider, or every email of the run, fail the step too. Those emails are **not stored** (no failed attempt counted), so the next night reads them again; the night fails and `current` stays (timeouts with a live provider are the exception: next bullet). An isolated provider error followed by a success is stored as a failure, as before.
- **Timeouts with a live provider are the emails' failures** (19 Nov 2026): when the held failures are all timeouts (error class exactly `ReadTimeout`, `TimeoutError`, `HaikuTimeout` or `APITimeoutError`; not `ConnectTimeout` / `PoolTimeout`) and the provider is proven alive (a reading earlier in this run, or a `status()` that asked the server and reports it up), the step does not fail: the group is **stored once** as failed (`provider_error:<class>`, an attempt counted), so an email that always times out stops after `max_attempts` nights. The allowance is one group; it comes back after an answer. Bound: at most 2 × `provider_down_after` timeouts with no answer between them, then the step fails with the second group not stored. The cloud provider's `status()` makes no call (`probed` false) and is not proof: with no reading in the run, its timeouts fail the step as before.
- **Fake provider refused on real data** (17 Nov 2026): a night with `extract` and `provider: fake` is refused before any step (exit 2) unless the data is marked synthetic (`export.synthetic`, else the current package's manifest), or an extractor is injected (tests). The machine is no exemption (19 Nov 2026): an unset `MACHINE` is `laptop`, and before that an extract-only night with no `current` package passed there. The fake reading is a valid empty reading stored as `ok`: on real mail it would mark every email as read for good.
- **The mailbox is under the machine lock** (19 Nov 2026): a night with `extract` asks the lock about the mailbox path (`output_root` when the mailbox has no path) before any step, whether or not a `current` package exists. Data not marked synthetic (`export.synthetic`, else the current package's manifest) is refused on `MACHINE=laptop`, and on `MACHINE=local` when the mailbox lies outside `REAL_DATA_ROOT` (exit 2, nothing written).
- One email is one transaction: a crash loses only the email being read.
- Primary keys reject a second write of a row, and the store class has no update or delete.

**The cloud provider** (`extract.provider: haiku`, 19 Nov 2026). Prompt, schema, cleaning and linking are the ones above: the two providers differ by the model only.
- **Settings needed** (`.env`, never the YAML): `CLOUD_LLM_CONSENT` = the reference of the written permission (not a switch), `intake` in `CLOUD_LLM_AGENTS`, `ANTHROPIC_API_KEY`; and the SDK: `uv sync --extra cloud`.
- **Config rules** (refused when the file is loaded):
  - `extract.model` must be set: the default is Ollama's model, and the readings are filed under the model's name
  - `extract.readings: v2`: the legacy store keys by message-id only, so a cloud reading would mark the mail as read for every model
  - a bound, `extract.limit` or `extract.since`: "already read" is per key, so the first night under a new key would otherwise send the whole mailbox
- **Guard before any step.** The runner builds the provider in the pre-flight (`require_cloud`, agent `intake`), next to the machine lock and the fake-provider check. Building it makes no call. A refusal of the guard, or a missing SDK, ends the night there (exit 2, "nightly refused"): no package, no mail or readings store, the catalog row `failed`.
- **Failures.** A model stop on one email (`model_stop:refusal`, `model_stop:max_tokens`, `model_stop:stop:<code>`) is that email's failure: stored at once, an attempt counted, never counted as "provider down". Every API error (`api:*`: a rejected request, a wrong model id, a server error) is a provider error, as for Ollama: `provider_down_after` in a row fail the step and nothing is stored. A request the API rejects is rejected for every email, so storing it per email would use up `max_attempts` on the whole mailbox.
- **No probe.** The provider's `status()` makes no call (a probe would be a billed call), so it is never proof of life: with no reading in the run, timeouts fail the step.
- **Time.** The SDK client retries once (`max_retries=1`): a timeout can cost 2 × `timeout_s` per email.
- **What is counted.** The extract step's counts carry `cloud_calls` (every attempted call, failed ones too), `cloud_input_tokens` and `cloud_output_tokens`; its journal line carries `cloud` = agent, model, consent reference and the same three numbers (also on a failed step). With `readings: v2` each reading row holds provider, model, `tokens_in`, `tokens_out`; `ctx_full` is null (it compares with Ollama's window). The nightly writes no Postgres `agent_run` rows: the readings row, the journal and the catalog are its record.
- **What is sent.** The v3 prompt: email date, subject, body, thread context. PDF text and attachment file names go out only with `read_pdfs: true`, which stays off.
- **Not verified:** the first real call (structured output on the v3 schema). It is the owner's to run: 10 emails (`limit: 10`).

**Thread context, the second reading** (`extract.thread_context`, issue #57, 24 Nov 2026; **off by default**, not yet run on real mail).
- **When.** Only after the first reading is stored, and only when it lacks what linking needs or linking fails (`thread_context.second_pass_reason`): the email changes a delivery (or gives a new date) and has no line (`no_lines`), a line has neither an order number nor an item (`no_order_or_item`), or, with a package, a line has no high / medium link (`link_failed`). An email that does not touch a delivery is never read again.
- **What is sent** (prompt `v3ctx`, `v3pdfctx` with `read_pdfs`; the v3 / v3pdf prompts are unchanged, the system prompt is theirs plus `THREAD_RULES`): the email date, subject, the cut body and the email's own PDFs as in the first reading; the thread's first message (usually Innova's PO or chase), quoted copies stripped, 1,500 characters; the STORED facts of the earlier messages' first readings (order numbers, and per line order, item, old and new date; at most 10 messages of 10 lines), never their text. Earlier PDFs and forwarded PDFs are not sent.
- **Safety rule in code.** Before the cleaning, every new date of the second reading (`new_date`, `date_now`, `date_later`, `proposed_date`) that this email or its own PDF does not support (a `clean.CONFIRMED` status) is set to null (`thread_context.drop_unsupported_dates`), counted in `dates_nulled` and `ctx_dates_dropped`. The context helps find the order and the item; `old_date` may come from it.
- **Provider.** Haiku only: the runner builds it with `factory.cloud_provider("intake", settings, model=thread_context.model)` (default `HAIKU_MODEL`) behind the cloud guard. A refusal (no consent, `intake` not in `CLOUD_LLM_AGENTS`, no key) or a missing SDK does not fail the night: the first readings are made as before, the step counts `ctx_refused_guard` / `ctx_refused_sdk_missing` and `ctx_skipped_refused` per email that needed it, and the log says why.
- **Where it goes.** The readings store, under its own key (`haiku`, model, `v3ctx`): the first reading is never changed, and "already read" stays per key. Failures are stored under that key with a reason code (`provider_error:*`, `invalid_json`, ...) and are not retried (the email is not read again). `provider_down_after` provider errors in a row stop the pass for the night (`ctx_stopped_provider_down`, then `ctx_skipped_provider_down`). The events step still reads `delay_events.reading_key` only: using the second readings for linking (first reading, else the context one) is the next step, after the measurement below.
- **Config rules:** `readings: v2` (the legacy store has no key) and a bound (`limit` or `since`), since it calls the cloud.
- **Counted:** `ctx_needed` (+ `ctx_needed_<reason>`), `ctx_read_ok`, `ctx_failed` (+ `ctx_failed_<code>`), `ctx_dates_dropped`, `ctx_usable_lines`, `ctx_newly_linked` (no usable line in the first reading, at least one in the second), and `ctx_cloud_calls` / `ctx_cloud_input_tokens` / `ctx_cloud_output_tokens`. The log line per second reading carries the reason, the prompt's size and the first 16 hex of its sha256, never text.

**How to measure it on the 300 set** (owner, silver Mac or an NDA laptop; not run yet):
1. A fresh stores root outside the repo (under `REAL_DATA_ROOT`), the 300 emails' mailbox, and the package of their period. The second reading only follows a first reading made in the same run, so the first pass must read the 300 again (imported readings count as already read): Ollama when the GPU is free (~41 s/email, ~3.5 h), or Haiku (`provider: haiku`, `limit: 300`).
2. Config: `readings: v2`, `limit: 300`, `thread_context: {enabled: true}`; `.env`: `CLOUD_LLM_CONSENT`, `intake` in `CLOUD_LLM_AGENTS`, `ANTHROPIC_API_KEY`. Run `make nightly STEPS=extract`.
3. **Extra emails linked:** `ctx_newly_linked` in the journal's extract line, against `ctx_needed` (the 300 run had ~6% of lines without an order number). For each newly linked email, a planner checks in the app that the PO line is the right one (all of them if 30 or fewer, else a sample of 30): wrong links count against the pass.
4. **No date changed wrongly:** (a) `ctx_dates_dropped` = context dates the code removed (each one a date the model took from the thread); (b) on `readings.duckdb`, the emails whose second reading has a new date that no line of the first reading has, counts only:
   `SELECT count(DISTINCT c.message_id) FROM reading_lines c WHERE c.prompt_version = 'v3ctx' AND c.new_date IS NOT NULL AND NOT EXISTS (SELECT 1 FROM reading_lines f WHERE f.message_id = c.message_id AND f.prompt_version IN ('v3', 'v3pdf') AND f.new_date = c.new_date)` — each of those is read by hand; the target is 0 dates not written in the email.
5. Report counts only (needed, read, newly linked, wrong links found, dates dropped, dates to check, cloud calls and tokens) in `progress.md` and on #57.

**Filters** (counted, not stored):
- already done
- `max_attempts` reached
- sender in `own_domains`
- sent after `as_of`
- sent before `since`
- `limit` per run

## 3a. `events`: `delay_events` from the app's own linking (`delay_events.source: store`)

Code: `steps/s03_po_line/package_events.py` (plan S9). The step runs only with `source: store`, after `extract` and before `score`, whenever the night builds a package.

**Reads:**
- the emails sent on or before `as_of` (the same cut as extract's "sent after `as_of`"), read or not: unread mail still feeds the thread memory. They come through a small reader, `EventInputs`; a reader that returns later mail is cut at `as_of` (`emails_after_as_of`).
- `po_lines` and `item_master` of the new package
- `extract.linking`, `extract.sender` and `extract.own_domains` of the config

**Writes:** `contract/delay_events.parquet` of the new package, rebuilt whole by `build_delay_events` (strict mode), with exactly the Part A columns, and its manifest row count (`replace_table`). Then the whole package is checked against the contract.

**Fails the night (and `current` stays) when:**
- there is no reader, or a store file is missing under `stores.root`. `innova-agent nightly` builds the reader (`store_inputs.LazyStoreEventInputs`) over `mail.duckdb` and `readings.duckdb` with `delay_events.reading_key`, and opens them read-only only when `events` starts (after `extract` has closed them). It never writes an empty table.
- the store holds mail but no successful reading under `delay_events.reading_key` (counted over the whole store, not only up to `as_of`): a mistyped key would otherwise publish an empty table as a quiet night. The error holds the setting's name and the number of other keys in the store, never a key's values. Raised before the table is replaced. `simulate --source store` is refused the same way (a message and exit code 1); a simulated day whose mail is not read yet passes as long as the key has a reading anywhere in the store.
- the `extract` section is missing (no linking or sender config);
- the package is real on `MACHINE=laptop` (checked before anything is read);
- a row does not fit the contract.

**Log:** counts only: `emails`, `emails_after_as_of`, `emails_read`, `lines`, `usable_lines`, `order_level_events`, `excluded`, `delay_events`, `contract_warnings`; with the store-backed reader also `readings_for_key` (successful readings under the key, store-wide); in the nightly also `extract_key_differs` (1 when the night's own readings, `extract.provider` / `extract.model` / prompt, go under another key than `delay_events.reading_key`: shown, not refused, since an imported key or a shadow run of another model is legitimate).

## 3b. Stores, originals and the run catalog (all off by default)

Code: `steps/shared/stores/` (core, catalog, originals), `steps/s01_email_in/mail_store.py`, `steps/s02_delay_event/readings_store.py`, `steps/s03_po_line/store_inputs.py`. Design: audit 5 (data storage). Without these settings a night is exactly as before (tested byte for byte).

| Setting | Effect |
|---|---|
| `stores.root` | Folder of `mail.duckdb`, `readings.duckdb`, `catalog.duckdb`. Alone it only turns the run catalog on |
| `originals_registry` | `REGISTRY.json` of `innova-agent originals register`. Verified first every night |
| `extract.readings: legacy \| v2` | `legacy` (default): `extraction/extract.duckdb` as in §3. `v2`: the mail and readings stores; needs `stores.root` |
| `delay_events.reading_key: {provider, model, prompt_version}` | Which readings the `events` step links; needed for `source: store` |

The config refuses `readings: v2` without `stores.root`, and `source: store` without `readings: v2` or without `reading_key`.

**Originals.** Every registered file is re-hashed (8 MiB chunks). A missing file, a size or checksum mismatch, an unreadable registry, or a configured registry that does not exist fails the night at step `originals`: no step runs, `current` stays, and the log holds counts and kinds only (`OriginalsError: 1 of 4 originals changed: mismatch_sha256 1`), never a path or a checksum. The verified entries are the run's `run_inputs` in the catalog.

**Catalog.** `run_steps` gets one row per step (status, counts JSON, seconds) as it ends; `runs` gets one row at the end (`ok` / `failed`, `as_of`, `data_through`, `git_commit`, `config_hash` = sha256 of the validated config). A refused night (machine lock, fake provider, cloud guard) is recorded as `failed` and then refused as before. A catalog write that fails is logged as step `catalog` (class name only) and never changes the night's outcome or hides its error; the catalog then stops writing for that run, so `runs_ok` ignores it.

**`extract` with `readings: v2`.**
- Every parsed message sent on or before `as_of` (or undated) goes into the mail store, first copy wins; with `read_pdfs` after the PDF pass, so a read email keeps its own PDF text. Later mail waits for its night (`mail_deferred_after_as_of`).
- Each reading goes into the readings store under (provider = `extract.provider`, model = `extract.model`, prompt `v3` | `v3pdf`) with `message_id` = the mail store's `email_id` (imported mail keeps the export's id). Run id = the night's run id. No link columns or candidates: the `events` step links.
- "Already read" and the attempt count are per key: a reading by another model does not mark an email done.
- `extraction/extract.duckdb` is not written.
- Counts add `mail_added`, `mail_known`, `mail_deferred_after_as_of`, `mail_store_*` and `store_*` (the readings store's tables).

**Switching a machine to the stores** (owner's runs, in this order; never on a laptop with real data):
1. `innova-agent originals register` the export and the v2/v3 files; set `originals_registry`.
2. `make readings-import` (start with `DRY_RUN=1`) into `<stores.root>`: silver's v3 readings and the mailbox parse, under their own key. **Before the first `readings: v2` night.**
3. Set `stores.root` and `extract.readings: v2`; run a few nights with `source: export` and check the catalog and the extract counts.
4. Set `delay_events.source: store` and `reading_key` (the imported key, or the nightly's own); compare with `link-replay` / `simulate --source store` first.

The order matters: a `source: store` night whose stores hold mail but no reading under `reading_key` yet fails at `events` by design (§3a), and `current` stays. Import or extract under that key first (steps 2-3).

**The import comes before the first `readings: v2` night.** Before it opens a store for writing, the import reads the mail store once (read-only; a missing file holds nothing) and refuses, with nothing written, when:
- an export id already belongs to another message, in the store or twice in the file (`N export ids already belong to other messages`). Messages are compared by normalised Message-ID; two without one by send time (both undated count as the same);
- a nightly run already stored one of the export's messages under its own id (`the mail store already holds N of these messages from a nightly run; the import must come first`). Rows whose export id is already imported are not counted, so a retry after nightly runs passes.

If a v2 night already ran before the import, the import needs a fresh `stores.root` (an empty folder): the store is never edited and no row is deleted. Ask the owner before doing that on real files. `DRY_RUN=1` runs the same check, prints `emails_conflicting_id` and `emails_already_stored_by_nightly`, and exits 1 like the real run when either is not 0.

An import batch is (source file, run, reading key). The same file and run under the same key is refused once its batch row is written; under a corrected provider / model / prompt it is imported again as another key (the mail is skipped, the rows under the wrong key stay: insert-only). An interrupted import has no batch row and is simply run again.

## 3c. `confirmations`: order confirmations checked against the PO (#53, 24 Nov 2026)

Code: `steps/s03_po_line/confirmations_nightly.py` (the step), `confirmations_store.py` (the store), `confirmation_bridge.py` and `confirmation_check.py` (the rules, unchanged). No LLM call: the step only compares readings that are already stored.

**Reads:** `confirmation_readings` of `<stores.root>/confirmations.duckdb` (the PDF reader's `ConfirmationReading` per email, keyed by mail store `email_id`, model and prompt version; stored by `innova-agent confirmations import-reading` from a reader file, later by the reader itself), the night's `po_lines` (read-only), and, with `confirmations.reading_key`, the readings store (counts only).

**Writes:** `confirmation_checks`, insert-only: one row per document of a reading under `CHECK_VERSION` (status checked / to_check / not_confirmation, reason, the order found and its supplier, verdict, the fields that differ, the check's result as JSON without email quotes, run id, package export date, synthetic mark).

**Rules:**
- Only emails sent on or before `as_of` (Rome date, as the events step); a confirmation is never matched to PO lines ordered after its email (`KnownBy`).
- A failed reading or one without documents is one `to_check` row (`reading_<status>`, `no_documents`).
- Idempotent: a reading already checked under `CHECK_VERSION` is skipped; bump the version when the rules change and the next night checks everything again beside the old rows.
- The email's sender accounts are not passed to the bridge: every supplier's order of the number counts, the bridge's choice by items applies.
- `confirmation_emails` / `confirmation_emails_not_read`: with `reading_key`, the emails the LLM reading classed `order_confirmation` and those still without a PDF reading.

**Counts** (journal and catalog): `readings`, `already_checked`, `checked_now`, `documents`, `status_*`, `verdict_*`, `mismatch_<field>` (quantity, price, date, item, line, po).

**The app** reads the store at `CONFIRMATIONS_STORE` (read-only, machine lock by the rows' synthetic mark): `GET /ui/confirmations?as_of`, the Confirmations list (Mismatched / To check / Matched). Unset = an empty list.

**Alone:** `innova-agent confirmations check --store S --package DIR [--as-of D] [--readings R --reading-key provider/model/prompt]`; `innova-agent confirmations seed-synthetic --data-dir DIR --out S` builds the synthetic store of the e2e run.

## 4. `score`: weekly risk scores

**Reads:** the model card and the package's `po_lines`. **Writes:** rows in the package's `risk_scores`.

**Model card** (JSON; paths are relative to the card):

```json
{"model_version": "risk_v2_2026-11-01",
 "booster": "risk_booster.json",
 "calibrator": "risk_isotonic.joblib",
 "regressor": "risk_slip_booster.json",
 "features": ["supplier_group", "qty", "line_value", "..."],
 "categories": {"supplier_group": ["1901", "1902", "..."]}}
```

| Field | What it holds |
|---|---|
| `booster` | `XGBClassifier.get_booster().save_model(...)`, objective `binary:logistic` |
| `calibrator` | The `IsotonicRegression(out_of_bounds="clip")` fitted on validation (`train_asof.py`), saved with `joblib.dump` |
| `regressor` | Optional: a days-late booster |
| `features` | The model's input order |
| `categories` | The training category order per categorical feature. pandas `astype("category")` sorts the values; the job encodes a value as its index in this list (unknown = missing) and passes `feature_types = "c"` |

- The calibrator is a pickle. The job refuses model files that are writable by group or others; load only cards from silver's own training.
- The card may list only the 22 model-A features of `train_asof.py` (`features.py` `FEATURES`). Any other name is refused with its list.

**Features as of the Monday `t` of `as_of`'s week** (`features.py`, mirror of `build_asof_dataset.sql`):
- **Open lines:** `d_order ≤ t`, not fully received by `t`, never-received lines closed `S` excluded. Lines already past `d_original` are skipped unless `include_overdue: true` (train_asof's main task).
- **Line facts:** qty, value, planned lead time, order month, days since order, days to promise, lead time used.
- **Receipts by `t`:** see §7.
- **Supplier history** from lines received before `t`: all-time and 180 days (count, late rate, mean days late, median lead-time gap).
- **Supplier × item history:** count, late rate, usual lead time, asked minus usual.
- **The supplier's open load at `t`:** open lines, overdue lines.

**Outputs:**

| Column | Value |
|---|---|
| `p_late` | `calibrator(booster(features))`, clipped to [0, 1] |
| `expected_slip_days` | The regressor's prediction, at least 0, rounded to 0.1. Without a regressor: null (allowed by the contract) |
| `top_reasons` | Up to three features with the largest positive `pred_contribs`, most important first, joined with `;` |
| `scored_by` | From the config (default `tuned_train_only`; must be a contract set) |
| `model_version` | The config's, else the card's |

- **Idempotent.** The rows for (Monday, `scored_by`) replace any earlier ones; the rest of `risk_scores` is untouched.
- **On other weekdays** the week is scored only if the package has no rows for it yet (catch-up).
- **Receipts.** When the Monday is on or after the package's export date, `frac_received_by_t` and `n_receipts_by_t` come from the line's current receipts; otherwise see §7.

## 5. Config

See `system/config/nightly.example.yaml`.
- Unknown keys are refused.
- Relative paths are resolved against the config file.
- Each requested step needs its section.
- `--steps` takes any subset; the steps always run in the order export, extract, score.
- `delay_events.source` (`export` default, `store`) adds the `events` step (§3a); it is not a `--steps` name.
- `stores`, `originals_registry`, `extract.readings`, `delay_events.reading_key`: §3b; all off by default.

## 6. How silver tests it on real data

On the silver Mac:
- the GPU must be free for `provider: ollama`
- run nothing else that uses the LLM
- keep everything outside the repo

1. **Export.**
   - Make a read-only DuckDB file whose views return the contract columns from the analytics DB. Or point the URL at the analytics DuckDB itself, with `sql:` per table that selects the contract columns, as `make_data_contract.py`'s queries do.
   - Run `--steps export`.
   - Check: the package passes `make contract-check DATA_DIR=<output_root>/current`, and its row counts equal silver's own `contract_real_v3` package.
2. **Extract.**
   - Point `mailbox` at a copy of the purchasing mbox and set `limit: 20`, `provider: ollama`, `model: qwen2.5:14b`, `own_domains: [<innova domain>]`.
   - Set `system_prompt_file` to silver's exact `llm_v3.py` `SYSTEM` text (the repo copy has invented example PO numbers).
   - Run `--steps extract` twice. The second run must read nothing new.
   - Compare against `email_llm_v3.duckdb` for the same emails: event type, line count, new date. Then compare the usable lines with `delay_events` (match level, PO line).
3. **Score.**
   - Export risk_v2 as a card: `model.get_booster().save_model("risk_booster.json")`, `joblib.dump(iso, "risk_isotonic.joblib")`, the regressor booster if there is one, the feature list, and the sorted `supplier_group` categories. `chmod 644` the files.
   - Run `--steps score --as-of <a 2025 Monday>`.
   - Check: the `tuned_train_only` rows of that Monday match silver's exported scores (same lines; `p_late` within rounding). Running twice gives the same rows.
4. **Report** only counts and match shares back to this laptop, never rows.

## 7. Where the port differs from silver

**Export**
- Silver's `make_data_contract.py` only describes the tables (formats and counts). The nightly export writes the package itself, and the view-to-contract mapping is config that silver or IT writes.
- With `delay_events.source: export` (the default), `delay_events` comes from a view of silver's `build_delay_events` output.
- With `source: store`, the `events` step writes it from the app's own linking (§3a). The store-backed reader (S8) exists since 17 Nov, but the switch stays on `export` until the readings import and a few nights on the stores (§3b).

**Extract**
- **PDFs:** silver's v3 run read the body only. With `read_pdfs` the nightly uses prompt `v3pdf`, which adds the email's own PDFs (§3); the default stays body-only `v3` until the evaluation run (#4) scores it.
- **Prompt:** the three example PO numbers in the system prompt are invented ("25/00123", "456 del 23/01/2025", "PO 1234"). Use `system_prompt_file` for silver's exact text.
- **Selection:** silver picks emails from the v2 notes (`change_of_plan`, `v2_error`, `error_pattern`, `v1_quoted_history`, wave 2 shipping notices). The nightly reads every new email not sent from `own_domains`.
- **Thread and direction:**
  - The thread is `X-GM-THRID`, else the first `References` / `In-Reply-To` id. Silver uses `emails.thread_id`.
  - "from Innova" in the context uses `own_domains`. Silver uses `email_annotations.direction`.
- **Failures:**
  - Silver retries a failure forever and stores `str(exc)[:200]`.
  - The nightly retries up to `max_attempts` and stores a reason code without exception text.
- **Linking** has no sender supplier tag (silver's `email_annotations.supplier_tag`). So none of these exist:
  - `same_supplier` levels (`supplier_item_qty`, `supplier_item_unique` / `_multi`)
  - `rule_link` / `thread_link` (relink v2 rules)
  - the supplier-code item map
  - order-level events (step 3)
  - `qty_scope = open_total`
- **Kept for parity, reported to silver:** `parse_order` reads "456 del 23/01/2025" as year 2023, number 1, because the `YY/N` rule matches the order date's "23/01" first.

**Score**
- **Card format:** the model card is this repo's format. Silver has not shared a card file yet.
- **Features:** only the model-A features. The email features of model B (`em_*`) are not built.
- **Receipts:** `frac_received_by_t` / `n_receipts_by_t` are approximated when `t` is before the export date. Silver reads every receipt (movmag); the package holds only the first and last receipt dates and the final quantities. The approximation is n = 1 if the first receipt is on or before `t`, and the fraction is null (unknown) after a first receipt.
- **Open lines:** silver's training rows are received lines only; the nightly scores every open line except never-received lines closed `S`. `sup_open_lines` / `sup_open_overdue` count those lines.
- **expected_slip_days** is null without a regressor in the card.
- **risk_v2:** if silver's model (1 Nov) uses features beyond train_asof's model A, the card is refused and lists them. Those features must then be ported.
