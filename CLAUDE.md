# CLAUDE.md — Innova Supplier Follow-up (project memory for the coding agent)

You are building an internal web app for the material-planning team of Innova (Italian HVAC / heat-pump manufacturer). It tracks every open purchase-order line against the MRP need date, reads supplier emails, chases suppliers who are late or silent, and shows planners what is pending and what is at risk.

Full spec: `docs/spec.md`. Data dictionary: `docs/data-dictionary.md`. Decisions log: `docs/decisions.md`. Progress/demo notes: `docs/progress.md`.

Work one phase at a time (see `docs/spec.md` §6). A phase is done only when `make test` is green and a demo note is added to `docs/progress.md`.

## Hard rules
- Runs fully on-prem / on a laptop. No cloud services, no external APIs, no telemetry. LLM = local Ollama (default `qwen2.5:14b`) behind a provider interface so another model can be plugged in later.
- Never modify MRP delivery/need dates. Supplier promises are stored in our own tables.
- No email is sent without a human approval in v1. All sends, approvals and state changes go to an append-only audit log.
- Real data lives outside the repo (env `DATA_DIR`). The repo contains only synthetic fixtures. Never commit `.duckdb`, `.parquet`, `.mbox`, `.csv` from Innova.
- Supplier names and people's names are personal/commercial data: show them in the app, never in logs, test snapshots or commit messages.
- The LLM only extracts structured fields and drafts text. All decisions (state, triggers, who to chase, when) are deterministic code with unit tests.
- Every view accepts an `as_of` date (replay mode). With `as_of` set, the app must behave exactly as if today were that date, using only data known by then.

## Stack
- `apps/web`: Next.js (App Router, TypeScript strict), Tailwind + shadcn/ui, TanStack Table, Recharts, Auth.js (credentials, roles: planner, controller, admin). Route handlers / server actions only for UI concerns (auth, approvals, reads via the API).
- `services/agent`: Python 3.12, FastAPI, SQLAlchemy, Alembic, Pydantic, httpx; DuckDB for reading the analytics store; Ollama client; scheduler + Postgres-backed job queue (one worker process).
- Postgres 16 = operational DB (states, follow-ups, approvals, drafts, audit, users). DuckDB/Parquet in `DATA_DIR` = read-only analytics/history (ERP export, emails, LLM notes, model scores).
- `docker-compose.yml` with postgres, agent-api, agent-worker, web; Ollama runs on the host (Mac GPU). `Makefile` targets: `dev`, `test`, `seed-synthetic`, `import`, `replay`.
- Tests: pytest (agent), Vitest + Playwright (web). CI-equivalent: `make test` must pass before a phase is done.

## Conventions
- Domain language (use these names in code and UI): PO line (`a/s/n/line`), supplier account, item, MRP need date (`need_date`), supplier promise (`promised_date`, with history), state, follow-up, trigger, draft, approval.
- Dates are dates (no times) in business logic; working days use the Italian calendar plus per-supplier closures.
- Small PRs per phase; update `docs/decisions.md` with every non-obvious choice.
