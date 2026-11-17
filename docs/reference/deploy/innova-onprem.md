# Running the app at Innova (on-prem)

What Innova IT needs to run the supplier-delay tool on its own premises. The tool **only advises**:

- No data leaves Innova.
- No email is sent without a planner's click.
- Nothing is written to the ERP or to Cyberplan.

Status, 2 Nov 2026: the app stack runs today with `make dev`. The nightly job (§5) is one CLI job in this repo (`make nightly`, #23), tested on generated test fixtures. Silver runs it on the live data next; the remaining deployment work is marked *to do* below.

---

## 1. Hardware

**One machine with a GPU.** The model `qwen2.5:14b` needs about 10 GB of memory for the model itself. Either of these works:

| Option | Minimum | Comfortable |
|---|---|---|
| Apple silicon Mac (mini / Studio) | M2 Pro, 32 GB unified memory | M2 Max or later, 64 GB |
| Linux server with NVIDIA GPU | 16 GB VRAM (e.g. RTX 4080 / A4000), 32 GB RAM | 24 GB VRAM, 64 GB RAM |

- **Disk:** 200 GB SSD. The data export, the Postgres database, about 10 GB of models and 30 days of backups fit comfortably.
- **Network:** on the internal network only. The machine needs read access to the ERP database and the mailbox (§3), and to nothing outside Innova. Models and container images are installed once at setup; after that the machine needs no internet access.
- **Users:** about 10 planners at once. The engine processes one day's delays in seconds; the LLM steps run at night.

## 2. Software layout

```
 Innova network
 ┌─────────────────────────────── app machine ───────────────────────────────┐
 │  Docker compose (system/infra/docker/compose.yaml)          host                 │
 │   web (Next.js) ─── agent-api (FastAPI) ─── Postgres  Ollama (GPU)        │
 │                         │                              qwen2.5:14b        │
 │                         └── DATA_DIR (read-only): nightly package + store │
 └───────────────────────────────────────────────────────────────────────────┘
        ▲ browser (planners, port 3000 via reverse proxy)    ▲ read-only views / mailbox
```

- **Containers**, from `docker compose up` (`make dev`):

  | Container | Role |
  |---|---|
  | Postgres 16 | Our own tables: follow-ups, decisions, drafts, audit log, users |
  | migrations | Brings the database schema up to date |
  | agent API | The impact engine and the tools |
  | web | The planners' app |

  The app containers run with a read-only root filesystem, no Linux capabilities and no privilege escalation. All ports bind to `127.0.0.1`.
- **Ollama** runs on the host, not in Docker, so it can use the GPU or Apple silicon. The containers reach it at `host.docker.internal:11434`. Set `LLM_PROVIDER=ollama` only on this machine; with the default `fake`, the app makes no LLM calls.
- **Planners' access:** a reverse proxy (IT's choice, e.g. nginx or Caddy) puts HTTPS with Innova's internal certificate in front of port 3000. Nothing else is exposed.

## 3. Access needed from Innova IT

Everything we need is **read** access. We never need write access to an Innova system.

| What | Access | Used for |
|---|---|---|
| ERP database (purchase orders, receipts, production orders, customer order lines, item master, BOM tables `artico` / `distbas` / `movdis`) | A **read-only DB user** on a set of **views**, with `SELECT` only | The nightly contract package |
| Cyberplan history (`ORDER_NEW_HIS`, `ORDER_MOD_HIS`) | Read-only views | Pegging (which customer line an order serves) and the MRP comparison |
| Stock on hand per item (when available, issue #1) | Read-only view, daily snapshot | Cover from stock (until then: stock unknown) |
| Purchasing mailbox | **Read-only** (IMAP or Microsoft Graph `Mail.Read`) on the shared purchasing inbox | Reading supplier delay emails |
| Planner accounts | A list of who plans which suppliers (likely `artico.ar_codappr`) | Roles and scoping (§6) |

**Never requested:** write access to the ERP or Cyberplan, a send permission on the mailbox (`Mail.Send` or SMTP), or any internet connection.

## 4. Data flow

1. The nightly job reads the views and the new emails, and writes a **contract package** (`docs/reference/data-contract.md`) to `DATA_DIR` on the app machine.
2. The app mounts `DATA_DIR` **read-only**. The engine reads only the package, each read limited to what was known at its `as_of` date.
3. Planners' decisions, drafts and the audit log go to the app's own Postgres. MRP dates stay where they are. Our estimates are stored and labelled as **our estimate**.

## 5. Nightly job

The job runs once a night (suggested 02:00, after the ERP's own batch), as one scheduled task (cron or a systemd timer) on the app machine:

```
make nightly CONFIG=/etc/innova/nightly.yaml      # = innova-agent nightly --config …
make reload-data                                  # the API mounts the new package
```

Steps 1–3 are one CLI job in this repo (`steps/shared/nightly/` with steps 1, 2 and 8, #23). `docs/reference/nightly.md` covers what each step reads and writes, the config (`system/config/nightly.example.yaml`) and the differences from silver's scripts. Their tests use generated test fixtures; silver runs them on the live data before go-live. Each night's package also holds the app's analytics store, derived from the package, so the app needs nothing else: point its `DATA_DIR` at `<output_root>/current` and run `make reload-data` after each night (`docs/setup.md` §5b).

| Step | What it does | Where the code is |
|---|---|---|
| 1. Read new data (`export`) | Exports the read-only views (one view or SELECT per contract table) into a new contract package and runs the contract check. The connection is read-only (Postgres `SET TRANSACTION READ ONLY`, DuckDB `read_only`), and only single SELECT/WITH statements pass | `nightly/export.py`. *To do:* IT's view names in the config |
| 2. LLM on new emails (`extract`) | Reads only the emails not yet read (by message-id) with `qwen2.5:14b`, silver's v3 prompt and schema. Writes delay-event lines and PO-line candidates insert-only to the extraction store; resumable | `nightly/extract.py`. Mbox and maildir today. *To do:* the IMAP / Graph `Mail.Read` reader (stub) |
| 3. Risk scores (`score`) | Scores the open PO lines as of Monday with silver's saved model (xgboost + isotonic calibrator) into `risk_scores` (`tuned_train_only`), once per week, idempotent | `nightly/score.py`. *To do:* silver's model card |
| App store (`analytics`) | Derives the app's analytics store (screens other than Today) from the night's package, before `current` is switched | `nightly/analytics.py` |
| 4. Impact chain | `run_daily_triage(as_of=today)`: announced and predicted items go through the engine; results ready for Today | In this repo (#11) |

- **Package swap.** Each night writes a new package folder. `current` is switched to it (atomic symlink) only when every step passed. If a step fails, the job stops and keeps yesterday's package, so the app shows yesterday's view.
- **Log.** The job writes one JSON line per step to `<output_root>/logs/nightly.jsonl`: status, seconds and counts (rows read, emails read, events found, lines scored). Never contents.
- The LLM runs only in step 2 and in the planner's assistant panel. Both are optional: without the LLM, emails need manual entry and the panel uses its rule-based answers.

## 6. Users and roles

| Role | Can |
|---|---|
| `buyer` | See and act on their suppliers' delays: accept, edit or reject the proposal, approve a draft |
| `mrp_controller` | The same across all suppliers; the daily "are all POs ok?" check |
| `sales` | Read-only: customer deliveries at risk |
| `admin` | Manage users and settings |

- Accounts are local to the app, with passwords hashed. Single sign-on via Innova's directory is possible later.
- The admin creates users with `make create-admin`, then in the app.
- Per-planner scoping and the role rename (today: planner / controller / admin) come after the chain is final, in the 15 Dec scope.

## 7. Backups

- **Postgres** holds decisions, drafts and the audit log: our only data that cannot be re-created. Take a nightly `pg_dump` to Innova's backup share and keep 30 days. Test a restore once a quarter.
- **The contract package** can always be rebuilt from the views. Keep the last 7 nights for replay.
- **Configuration:** `.env` holds the secrets. Store it in IT's secret store, never in git.

## 8. Logs

- **Container logs:** `docker compose logs`. IT sets Docker's log rotation on the host (e.g. `max-size` 50 MB, 5 files). The logs hold counts, timings and hashes, never email text, names or item codes. The same rule applies on the laptop and in the tests.
- **The audit log** lives in Postgres and is append-only: the app's database user may only `SELECT` and `INSERT` on it. It records every approval, edit, rejection and state change, with user and time.
- **Tool traces:** for each assistant answer, the tools that ran, how long each took and a hash of its input, never the input itself.

## 9. Privacy and safety

- **Data never leaves Innova.** No cloud, no external API, no telemetry. The LLM runs on the machine itself.
- **No sending without a click.** The app writes drafts. Approving one saves an `.eml` file for the planner to send from their own mail client. The app has no SMTP or send code.
- **No ERP or Cyberplan writes.** The database user is read-only on views; the app's own tables live in its own Postgres.
- **Deterministic decisions.** Impact, urgency, proposals and priority come from tested code. The LLM only reads emails and drafts text, and every number it states is checked against the tools' results; when one does not match, the app shows the rule-based answer instead.
- **Personal and commercial data** (supplier, customer and people's names) are shown in the app to signed-in users only, and never written to logs.
