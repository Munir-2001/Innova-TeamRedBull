# Running Innova Supplier Follow-up with Docker

This folder holds the Docker setup for the whole app:

| File | What it is |
|---|---|
| `compose.yaml` | The full stack: Postgres, migrations, agent API, web app |
| `../postgres/01-test-db.sql` | Creates the test database on Postgres's first start |
| `../../services/agent/Dockerfile` | Image for the API and migrations (Python) |
| `../../apps/web/Dockerfile` | Image for the web app (Next.js) |
| `../../.env.example` | Template for your local settings and secrets (`.env`, never committed) |

The root `docker-compose.yml` only includes `compose.yaml`, so you can run `docker compose …` or `make …` from the repo root.

Everything runs on your laptop. Ports are bound to `127.0.0.1` only; no cloud services and no external APIs are used, and **no email is ever sent**: approving a follow-up only saves an `.eml` file.

---

## 1. What you need

- **Docker Desktop**, running, with about 4 GB of memory available.
- **git** and **make**. On macOS, `xcode-select --install` provides both.
- **For tests and data commands (optional):** [uv](https://docs.astral.sh/uv/), **pnpm** and Node 24.
- **For AI drafting (optional):** [Ollama](https://ollama.com) with the model downloaded (`ollama pull qwen2.5:14b`). Without it the app uses a stand-in that never calls an LLM.

## 2. Get the code

```bash
git clone https://github.com/Munir-2001/Innova-TeamRedBull.git
cd Innova-TeamRedBull
```

The repository is private. Ask Munir to add your GitHub account.

## 3. Create your settings

```bash
make env
```

This writes `.env` (git-ignored, readable only by you) with freshly generated secrets:
- the Postgres password
- the app database password (`APP_DB_PASSWORD`)
- the internal API token
- the login secret

It never overwrites an existing `.env`.

**Choose the machine and the data** with `MACHINE` and `DATA_DIR` in `.env`. **Always use an absolute path.**

- **Laptop, demo data** (default): `make env` writes `MACHINE=laptop` and points `DATA_DIR` at the synthetic dataset, which `make dev` creates automatically. No real company data is needed. On `MACHINE=laptop` the app **refuses** any data not marked synthetic (the API answers 503 with the path and the fix), so real data cannot be opened by accident.
- **Silver Mac, real Innova data:** keep the data **outside the repo** and run
  `make env PROFILE=silver DATA_DIR=/Users/<you>/innova-data`.
  This writes `MACHINE=silver` and `DEMO_REAL_DATA=true`; `LLM_PROVIDER` stays `fake` until the GPU is free. Real data belongs on the silver Mac only: never copy it to a laptop, into the repo, or onto a shared drive or cloud folder. The folder is mounted **read-only**; the app cannot change it.
- **An existing `.env`** is never overwritten: `make env PROFILE=…` prints the lines to change by hand.
- **Check before starting:** `make whereami` prints the profile, `DATA_DIR`, whether the data is synthetic or real, the LLM and the feature flags, and a ✓/✗ line (no data shown). Compose passes `MACHINE` to the agent container.

## 4. Start everything

```bash
make dev
```

The first build takes a few minutes. Then open:
- **Web app:** http://localhost:3000
- **API docs:** http://localhost:8000/docs

Without `make`, run the same thing directly from the repo root with `docker compose up -d --build`.

## 5. Create your login

```bash
make create-admin EMAIL=you@innova.example NAME="Your Name"
```

You'll be asked for a password, which must be at least 12 characters. Roles:
- **admin:** everything, including Settings
- **planner:** works the follow-up queue (approve, edit, reject)
- **controller:** read-only

## 6. With the real data: load it and create follow-ups

```bash
make import                       # reference data into Postgres (row counts are printed)
make replay AS_OF=2025-06-30      # run the follow-up engine for a date; drafts appear in Follow-ups
```

Both commands can be re-run safely. The export ends on 31 Dec 2025, so pick a past date with the **As of** button in the top bar (for example 30 Jun 2025) to see a busy day.

## 7. Everyday commands (repo root)

| Command | Does |
|---|---|
| `make dev` | Build and start the stack (or restart it after pulling new code) |
| `make down` | Stop everything; your database is kept |
| `make logs` | Follow the logs of all containers |
| `make test` | Lint, type checks, backend, unit and browser tests (needs uv and pnpm) |

## 8. Turning on the real AI drafting (optional)

Only when the Mac's GPU is free:

```bash
ollama pull qwen2.5:14b
```

Then set `LLM_PROVIDER=ollama` in `.env` and run `make dev`.

Drafts are reworded by the local model, but **only kept if every order number, item code, quantity and date is unchanged**; otherwise the plain template is used. Set `LLM_PROVIDER=fake` to switch it off again.

## 9. Where things are kept

| What | Where |
|---|---|
| Users, follow-ups, approvals, audit log | Postgres, in the Docker volume `innova-followup_pgdata` |
| Approved follow-ups (`.eml` files) | `services/agent/var/outbox/` (git-ignored) |
| Analytics data (ERP export, emails, model scores) | Your `DATA_DIR`, read-only |

The audit log is append-only. The app connects to the database as `innova_app`, which can only read and add audit entries.

To start again from an **empty** database (this deletes users and follow-ups):

```bash
make down
docker volume rm innova-followup_pgdata
make dev
make create-admin EMAIL=… NAME="…"
```

## 10. If something goes wrong

- **`set POSTGRES_PASSWORD in .env` / `set APP_DB_PASSWORD in .env`:** run `make env`. If you have an older `.env`, add the missing line from `.env.example` with your own random value (`openssl rand -hex 16`).
- **The app shows no data or an error about `DATA_DIR`:**
  - check that `DATA_DIR` is an absolute path and that the folder contains `innova_analytics.duckdb`
  - with real data, `model/predictions_test.parquet` must be the version with the `a, s, n, r` columns
- **Port already in use (3000, 8000 or 5432):** set `WEB_PORT`, `AGENT_PORT` or `POSTGRES_PORT` in `.env` and run `make dev` again.
- **The login page loads but signing in fails:** create a user (step 5). Users are per laptop; they are not shared.
- **To see what's running:** `docker compose ps`. Logs: `make logs`.
