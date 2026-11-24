# Setup guide

From nothing to a running app on Innova's live data, and the databases. Every command here was run on 5 Nov 2026 from a fresh clone of `main`; the output shown is what you should see.

The tool only advises: it never writes to the ERP or Cyberplan and never sends email. `DATA_DIR` is read-only for the app. No step below runs an LLM.

## 1. What runs where

The NDA with Innova is signed (16 Nov 2026): the app and the team work on Innova's **live data**. The app reads it only from local DB files under `DATA_DIR` (the contract package in parquet, the DuckDB files), opened read-only. Real files never go into git.

| | Data machine (silver Mac, later Innova's server) | Team laptop (covered by the NDA) |
|---|---|---|
| `.env` | `MACHINE=silver`, `DATA_DIR=<local folder>` | `MACHINE=silver`, `DATA_DIR=<local copy of the live package>` |
| Data | live Innova data, outside the repo | a local copy of the live package, outside the repo |
| Work | nightly: export, extraction, linking, delay events, scoring | the app: engine, API, UI |
| LLM | `fake` unless the GPU is free | `fake` |

Share the live package only between people covered by the NDA, outside git. `MACHINE=laptop` (the default when unset) opens only the generated test fixtures that `make test` uses (§3, step 5). `make whereami` always tells you which machine and data a checkout uses.

## 2. Prerequisites

| Tool | Version | Check |
|---|---|---|
| Docker Desktop, running, ~4 GB memory | Compose ≥ 2.20 (tested: Docker 29.2, Compose 5.0) | `docker compose version` |
| uv | ≥ 0.10 | `uv --version` |
| Python | 3.12 (uv downloads it; no system install needed) | `uv python find 3.12` |
| Node | 24 | `node --version` |
| pnpm | 9.15 (`corepack enable` gives the pinned one) | `pnpm --version` |
| git, make, openssl | any (macOS: `xcode-select --install`) | `make --version` |
| libomp (macOS, only for `make nightly`) | any | `brew list libomp` |

The repository is private: ask Munir to add your GitHub account.

## 3. Quick start

Get the live package (a folder with `contract/` and the analytics store) from Munir, outside git, and keep it outside the repo.

```bash
git clone https://github.com/Munir-2001/Innova-TeamRedBull.git
cd Innova-TeamRedBull
make env PROFILE=silver DATA_DIR=/abs/path/to/live-package   # wrote .env (MACHINE=silver, ...); DEMO_REAL_DATA=true
make setup      # Python + web dependencies + the Playwright browser (~1 min)
make dev        # builds and starts the stack on the live package
```

- `make env PROFILE=silver` refuses a missing `DATA_DIR` and a `DATA_DIR` inside the repo.
- An existing `.env` is never overwritten: `make env PROFILE=silver DATA_DIR=…` then prints the three lines to change by hand.

`make dev` ends with:

```
web:   http://localhost:3000
agent: http://localhost:8000/docs
first time? make create-admin EMAIL=you@innova.example NAME='Your Name'
```

The first build takes a few minutes. If it stops at `service "migrate" didn't complete successfully`, see §7 (i).

```bash
make create-admin EMAIL=you@innova.example NAME="Your Name"   # asks for a password (12+ characters)
```

You should see `"msg": "user created", ... "role": "admin"`. Then:

1. Open http://localhost:3000/login and sign in.
2. Open http://localhost:3000/?demo=1: Today with the demo panel (replay day, demo cases, Reset). The top bar says **Dati reali** (`docs/reference/demo.md`).
3. Check the checkout:

   ```bash
   make whereami
   ```
   ```
   MACHINE          silver
   DATA_DIR         /abs/path/to/live-package (exists)
   contract package real, export_date …, 17 tables
   analytics store  real, export_date …
   LLM_PROVIDER     fake (model qwen2.5:14b)
   ...
   ✓ allowed: MACHINE=silver may open real data
   ```
   `DATA_DIR` must hold the contract package **and** the analytics store (`make whereami` lists both). A folder with `contract/` alone shows Today but not the other screens.
4. Check the package against the contract:

   ```bash
   make contract-check    # contract OK (real): ...
   ```
5. Run the tests (lint, mypy, pytest, Vitest, Playwright; about 10 minutes). They must pass before any merge. They run on generated test fixtures (`make seed-synthetic` generates the e2e ones in `system/agent/var/synthetic`).

   ```bash
   make test
   ```
   Without a `.env` it stops at once with `no .env in …: run 'make env' first`.
6. Stop everything (your database is kept):

   ```bash
   make down
   ```

`http://localhost:8000/health` answers 200 with `"status":"degraded"` while the Ollama model is not installed. That is normal with `LLM_PROVIDER=fake`.

## 4. The databases

### 4a. Postgres: the operational DB

Users, planner assignments, decisions, drafts and the append-only audit log. It runs in the compose stack; its data lives in the Docker volume `innova-followup_pgdata`.

| Setting | Where | Default |
|---|---|---|
| host / port | `POSTGRES_PORT` in `.env` | `localhost:5432` (bound to 127.0.0.1 only) |
| database | `POSTGRES_DB` | `innova` (tests: `innova_test`) |
| owner user | `POSTGRES_USER` / `POSTGRES_PASSWORD` | `innova` / generated by `make env` |
| app user | `innova_app` / `APP_DB_PASSWORD` | the API's login: may only `SELECT` and `INSERT` on `audit_log` |

**psql, read-only** (every transaction is read-only; nothing to install):

```bash
make db-shell                                   # interactive, database innova
make db-shell SQL="select email, role from users"
make db-shell DB=innova_test SQL="select count(*) from users"
```

A write is refused: `ERROR:  cannot execute DELETE in a read-only transaction`. To write on purpose (rare), use `docker compose exec postgres psql -U innova -d innova`.

**GUI client** (TablePlus, DBeaver, …): new PostgreSQL connection, host `localhost`, port `5432`, database `innova`, user `innova`, password `POSTGRES_PASSWORD` from `.env`. As a URL: `DATABASE_URL` in `.env` without `+psycopg`, i.e. `postgresql://innova:<POSTGRES_PASSWORD>@localhost:5432/innova`. Prefer the `innova_app` login to look around: it cannot change the audit log (`permission denied for table audit_log`).

**Migrations** (Alembic; `make dev` runs them in the `migrate` container too):

```bash
make migrate     # ... Will assume transactional DDL.  (nothing else = already at head)
```

The test database `innova_test` is created by `make db-up` (every test target runs it) and cleaned by the tests themselves.

### 4b. DATA_DIR: the read-only data package

The app reads everything else from `DATA_DIR`, mounted read-only into the API container:

| Path | What |
|---|---|
| `contract/*.parquet` + `contract/MANIFEST.json` | The contract package: delay events, PO lines, production orders, customer lines, BOM, Cyberplan, risk scores (`docs/reference/contract_v3_schema.md`). The engine and Today read only this |
| `innova_analytics.duckdb`, `emails/`, `model/`, `reference/` + `MANIFEST.json` | The analytics store: the top bar, Orders at risk, Customer deliveries, search. The nightly derives it from `contract/` (§5b) |
| `MANIFEST.json` → `"synthetic": false` on the live package, `export_date` | The marker the machine lock reads |

Look at the tables, read-only (in-memory DuckDB: the store attached `READ_ONLY`, one view per contract table, file access limited to `DATA_DIR`, and only one `SELECT` / `WITH` per statement):

```bash
make data-shell                                         # interactive: .tables  .schema po_lines  .quit
make data-shell SQL="select count(*) from po_lines"
make data-shell SQL="select count(*) from store.po_lines"
```

Anything else is refused: `refused: the statement must start with SELECT or WITH`. The lock runs first: the live package opens only with `MACHINE=silver`. From Python, the same read-only way:

```bash
cd system/agent && uv run python
```
```python
import duckdb
store = duckdb.connect("<DATA_DIR>/innova_analytics.duckdb", read_only=True)
print(store.sql("show tables"))     # po_lines, prod_customer_chain, production_components, production_orders
print(duckdb.sql("select count(*) from read_parquet('<DATA_DIR>/contract/po_lines.parquet')"))
```

Validate the package against the contract:

```bash
make contract-check
# contract OK (real): delay_events …, po_lines …, production_orders …, ...
```

## 5. Where the live package comes from

Real data stays outside the repo, and nothing real goes into git, logs or tests.

### 5a. A contract package silver produced

This is the package of §3: silver's data folder, or a copy of it shared under the NDA. Every nightly package (§5b) is one too.

- The top bar says **Dati reali**; `/?demo=1` replays a 2025 day on the live package (`docs/reference/demo.md`).
- `LLM_PROVIDER` stays `fake` unless the GPU is free and no Ollama job runs (`system/infra/docker/README.md` §8).

### 5b. Fully live: the nightly job

1. Copy `system/config/nightly.example.yaml` to a private path outside the repo (e.g. `/etc/innova/nightly.yaml`) and fill in:
   - `output_root`: where packages go, e.g. `/srv/innova/data`;
   - `export.source.url`: the **read-only** ERP / Cyberplan source, without the password: `postgresql+psycopg://<readonly_user>@<erp_host>:5432/<erp_db>`; `password_env: ERP_READONLY_PASSWORD`;
   - `export.tables`: one view (or one `SELECT`) per contract table; `export.synthetic: false`;
   - `extract.mailbox`: `kind: mbox` (or `maildir`) and its path; `provider: ollama` when the GPU is free; `own_domains`. On real data a night with `extract` and `provider: fake` is refused (the fake reading would mark real mail as read for good): run `--steps export,score` while the GPU is busy;
   - PDF attachments: leave `extract.read_pdfs` off (the default, body-only prompt `v3`, context window 6,144) until the evaluation run (#4) is scored. With `read_pdfs: true` the night reads the text layer of the emails' own PDFs with pdfplumber (installed with the agent; no OCR) and uses prompt `v3pdf` with a context window of 16,384. PDFs inside a forwarded email are context only, never evidence for a date. `extract.num_ctx` overrides both windows;
   - `score.model_card`: silver's model card (`docs/reference/nightly.md` §4).
2. Run it:

   ```bash
   export ERP_READONLY_PASSWORD=...          # from IT's secret store, never in a file in the repo
   make nightly CONFIG=/etc/innova/nightly.yaml
   ```
   ```
   package: delay_events …, po_lines …, …
   extract: messages …, read_ok …, …
   score: scored …, …
   analytics: prod_customer_chain …, emails …, email_order_links …, predictions …
   swap: tables 17, pruned 0
   nightly ok (<run_id>): current -> packages/<run_id>; log <output_root>/logs/nightly.jsonl
   ```
   A second run reads no email twice (`already_done`). On any failure it prints `nightly failed at <step>: …; previous package kept` and `current` stays on yesterday's package.
3. Point the app at it. Every night's package holds the contract tables **and** the app's analytics store (the `analytics` step derives it from `contract/` before `current` is switched), so `current` is a complete `DATA_DIR`:

   ```bash
   # in .env, once
   DATA_DIR=<output_root>/current
   ```
   ```bash
   make whereami          # contract package real, export_date <night>; analytics store real, export_date <night>
   make dev               # first time; afterwards, after each night:
   make reload-data       # Container …-agent-api-1 Healthy
   ```
   `make reload-data` recreates the API container: Docker resolves the `current` symlink when the container is created, so a plain restart would keep yesterday's package. The web keeps running. The derived store holds no email subject, sender or body.

**What the read-only guard refuses** (`steps/s01_email_in/sqlguard.py` and the connection):
- anything but one `SELECT` / `WITH` statement: `INSERT`, `UPDATE`, `DELETE`, `MERGE`, `CREATE`, `DROP`, `ALTER`, `COPY`, `ATTACH`, `PRAGMA`, `SET`, `CALL`, `EXEC`, `INTO`, two statements, …: `nightly failed at package: UnsafeSqlError: the statement must start with SELECT or WITH; previous package kept`;
- a view name that is not a plain `schema.name`;
- any dialect other than Postgres (`SET TRANSACTION READ ONLY`), SQLite (`query_only`) and DuckDB (`read_only`), unless `trust_readonly_login: true` states that IT's login is SELECT-only;
- a missing password variable: `ExportError: environment variable ERP_READONLY_PASSWORD is not set`.

**Schedule it** (suggested 02:00, after the ERP's own batch). A wrapper script, e.g. `~/innova/innova-nightly.sh` (`chmod 700`):

```bash
#!/bin/bash
set -euo pipefail                      # a failed night stops here: yesterday's package stays
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"   # cron/launchd start with a bare PATH
ERP_READONLY_PASSWORD="$(cat /etc/innova/erp_readonly_password)"        # chmod 600, owned by the job's user
export ERP_READONLY_PASSWORD
cd /path/to/Innova-TeamRedBull
make nightly CONFIG=/etc/innova/nightly.yaml
make reload-data                       # the API now serves the new night
```

- **Linux (cron):** `crontab -e`, then `0 2 * * * $HOME/innova/innova-nightly.sh >> $HOME/innova/logs/cron.log 2>&1`
- **macOS (launchd):** save as `~/Library/LaunchAgents/com.innova.nightly.plist`, then `launchctl load ~/Library/LaunchAgents/com.innova.nightly.plist` (replace `&lt;you&gt;` with your macOS user name; launchd does not expand `~` or `$HOME`):

  ```xml
  <?xml version="1.0" encoding="UTF-8"?>
  <!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
  <plist version="1.0">
  <dict>
    <key>Label</key><string>com.innova.nightly</string>
    <key>ProgramArguments</key>
    <array><string>/Users/&lt;you&gt;/innova/innova-nightly.sh</string></array>
    <key>StartCalendarInterval</key>
    <dict><key>Hour</key><integer>2</integer><key>Minute</key><integer>0</integer></dict>
    <key>StandardOutPath</key><string>/Users/&lt;you&gt;/innova/logs/launchd.out</string>
    <key>StandardErrorPath</key><string>/Users/&lt;you&gt;/innova/logs/launchd.err</string>
  </dict>
  </plist>
  ```

What Innova IT installs and grants (read-only views, mailbox `Mail.Read`, backups, reverse proxy): [`docs/reference/deploy/innova-onprem.md`](reference/deploy/innova-onprem.md). Every nightly step in detail: [`docs/reference/nightly.md`](reference/nightly.md).

**Our own stores (optional, off by default).** `stores.root` (mail, readings and run catalog DuckDB files), `originals_registry` (checksums verified before every night) and `extract.readings: v2` are commented out in the example config. To move a machine to them: register the originals, run `make readings-import`, set `stores.root` and `extract.readings: v2`, and only then `delay_events.source: store` with its `reading_key`. Order and details: [`docs/reference/nightly.md`](reference/nightly.md) §3b. Keep `stores.root` outside the repo: the stores hold real mail.

**Tests.** The nightly tests run on generated test fixtures: `system/agent/tests/nightly_helpers.py` builds a fake ERP source (`build_erp_source`: the fixture package behind `V_ERP_*` views in a DuckDB file), a fixture mbox (`write_mbox`) and a tiny model card (`train_card`); `system/agent/tests/test_nightly_runner.py` shows the config they need.

## 6. Running one step or the engine

| Command | Does | Writes |
|---|---|---|
| `make impact-run` | The reference engine on `DATA_DIR/contract` (announced mode) | `system/agent/var/impact/`: `impact_links.parquet`, `impact_events.parquet`, `events.parquet`, `supply_demand_links.parquet`, `report.md` (git-ignored). `OUT=<dir>` to change |
| `make trace` | One email of the test fixtures through every hop | `docs/follow-one-email.md` (tracked: commit it after an engine change) |
| `make trace EVENT=<key>` | The same page for one event of `DATA_DIR` (e.g. `announced-22`) | stdout only, never a file |
| `make eval-cases` | The 20 pipeline eval cases of the test fixtures | **rewrites the tracked** `system/evals/delay_cases.jsonl`: check `git diff` before committing |
| `make step-docs` | Step pages, file index, system map from the code | `steps/*/README.md`, `docs/file-index.md`, `docs/system-map.md` (tracked) |

Parity runs on silver: [`docs/reference/parity-kit.md`](reference/parity-kit.md). The ten steps, their inputs, code, outputs and tests: [`steps/README.md`](../steps/README.md). `make help` lists every target.

## 7. Troubleshooting

**(i) `password authentication failed for user "innova"`** (in `make dev`'s `migrate` step, or as many failing DB tests). The Postgres volume was created by another checkout or an older `.env` with a different password. Every checkout uses the same compose project `innova-followup`, hence the same volume `innova-followup_pgdata`, and Postgres keeps the password it was created with. `make down` in the other checkout frees the ports but does not change the volume. Pick one:
- **Reuse the other checkout's `.env`**: copy its `POSTGRES_PASSWORD`, `APP_DB_PASSWORD`, `DATABASE_URL` and `TEST_DATABASE_URL` lines into this `.env`. Nothing is lost.
- **Give this checkout its own database**: add `COMPOSE_PROJECT_NAME=innova-<name>` to this `.env`, run `make down` in the other checkout (ports), then `make dev` and `make create-admin`. The other volume stays as it was.
- **Start from an empty database**: `make down` in every checkout, then `docker volume rm innova-followup_pgdata`, `make dev`, `make create-admin`. This **deletes** users, planner assignments, decisions, drafts and the audit log of that volume (the data in `DATA_DIR` is untouched).

If no other checkout runs: `lsof -nP -iTCP:5432 -sTCP:LISTEN` shows whether a non-Docker Postgres (e.g. Homebrew) holds the port.

**(ii) The API answers `as_of is after the data export date`.** Pick a date on or before the package's `export_date` (`make whereami` prints it); demo anchor `2025-06-16`. A nightly package's export date is its run date.

**(iii) `invalid internal token` when calling the API by hand.** Send the token from `.env`, and a user id for the user endpoints (admin, decisions):

```bash
curl -H "X-Internal-Token: <INTERNAL_API_TOKEN from .env>" -H "X-User-Id: 1" \
  "http://localhost:8000/ui/events?as_of=2025-06-16&limit=5"
```

Without `X-User-Id` an admin endpoint answers 401.

**(iv) Port 3000, 8000 or 5432 already in use** (`Bind for 127.0.0.1:5432 failed: port is already allocated`). Find the owner with `lsof -nP -iTCP:5432 -sTCP:LISTEN` (or `docker ps`) and stop it, or move this stack in `.env`: `WEB_PORT=3001`, `AGENT_PORT=8001`, `AGENT_API_URL=http://localhost:8001`, `POSTGRES_PORT=5433`, **and** the port in `DATABASE_URL` / `TEST_DATABASE_URL` (`@localhost:5433/`). Then `make dev`. The e2e tests use their own ports (3010, 8010).

**(v) `DATA_DIR` still points at `services/agent/var/synthetic`** (an `.env` from before the 4 Nov restructure; `make whereami` says `(missing)`). Point it at the live package, with an absolute path outside the repo:

```bash
# in .env
MACHINE=silver
DATA_DIR=/abs/path/to/live-package
DEMO_REAL_DATA=true
```

Then `make whereami`. Always use an absolute path: make commands run from `system/agent`, and Docker resolves relative paths from `system/infra/docker/`.

**(vi) GitHub's "Definition" popup gives a 404** after a big move of files. GitHub's code index lags behind. Follow the import instead (`from steps.s05_stock_and_other_supply.allocate import …` is `steps/s05_stock_and_other_supply/allocate.py`), or the links on the step pages (`steps/README.md`).

**(vii) `refused: this machine is set up as MACHINE=laptop and may only open synthetic data`.** `MACHINE=laptop` opens only the generated test fixtures. To open the live package, set `MACHINE=silver` and `DEMO_REAL_DATA=true` in `.env` (§3), then `make whereami`.
