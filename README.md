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

**Setting it up on another laptop:** see [`infra/docker/README.md`](infra/docker/README.md) (Docker setup, settings, real data, first login).

Real data: set `DATA_DIR` in `.env` to the folder **outside the repo** holding `innova_analytics.duckdb` etc. It is mounted read-only.

## Layout

```
apps/web/          Next.js 16 (App Router), Auth.js, Tailwind + shadcn/ui
services/agent/    FastAPI API, worker, Alembic migrations, synthetic data generator
infra/docker/      Docker Compose stack + setup guide for colleagues
infra/postgres/    init SQL (creates the test database)
pipeline/          export_results.py: rebuilds results/ from DATA_DIR (read-only)
results/           aggregated results pack (no raw data)
docs/              spec, decisions, progress
```

## Results

Aggregated findings from Innova's ERP export (Jan 2024 – Dec 2025) and the planning mailbox are in `results/`. They cover supplier scorecards, lead times, lateness by month, the impact chain, email linking and the late-delivery model. The pack holds only aggregates and internal IDs (supplier account numbers, item codes). There is no email text, no names and no prices or spend. See [`results/README.md`](results/README.md) for what each file contains and how terms are defined. **Confidential: private repo only.**

To rebuild or verify the pack from the real data (opened read-only):

```bash
uv run --project services/agent python pipeline/export_results.py --data-dir "$DATA_DIR" --out results
uv run --project services/agent python pipeline/export_results.py --data-dir "$DATA_DIR" --check results
```

`--check` reproduces 14 of the 15 files exactly (the two scorecards match as row sets). `llm_reason_mix_change_emails.csv` is a snapshot from a local-LLM run that was still in progress, so it is reported as drift.

## Tests

`make test` = lint/type checks + pytest (needs Postgres, started automatically) + Vitest + Playwright. A phase is done only when it passes.
