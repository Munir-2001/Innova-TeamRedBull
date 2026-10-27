# Innova Supplier Follow-up

Internal, on-prem web app for Innova's material-planning team: tracks open PO lines against MRP need dates, reads supplier emails, drafts follow-ups for planner approval, and shows what is pending and at risk.

- Spec: [`docs/spec.md`](docs/spec.md) · Agent rules: [`CLAUDE.md`](CLAUDE.md) · Decisions: [`docs/decisions.md`](docs/decisions.md) · Progress: [`docs/progress.md`](docs/progress.md)

## Quick start (laptop)

Needs Docker Desktop, [uv](https://docs.astral.sh/uv/), pnpm, and Ollama on the host.

```bash
make env          # .env with generated secrets (git-ignored)
make setup        # Python + Node deps, Playwright browser
make dev          # synthetic data (first run) + full stack
make create-admin EMAIL=you@innova.example NAME="Your Name"
ollama pull qwen2.5:14b
```

Web: http://localhost:3000 · API docs: http://localhost:8000/docs

Real data: set `DATA_DIR` in `.env` to the folder **outside the repo** holding `innova_analytics.duckdb` etc. It is mounted read-only.

## Layout

```
apps/web/          Next.js 16 (App Router), Auth.js, Tailwind + shadcn/ui
services/agent/    FastAPI API, worker, Alembic migrations, synthetic data generator
infra/postgres/    init SQL (creates the test database)
docs/              spec, decisions, progress
```

## Tests

`make test` = lint/type checks + pytest (needs Postgres, started automatically) + Vitest + Playwright. A phase is done only when it passes.
