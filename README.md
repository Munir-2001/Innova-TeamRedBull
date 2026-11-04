# Innova Supplier Follow-up

An internal, on-prem web app for Innova's material planners. It answers one question:

> *A supplier announced a delay. Does it hurt anyone, whom, by how much, and what should I do?*

Every morning it reads the suppliers' delay emails and the risk model's list of PO lines likely to be late. It pushes each delay through the chain PO line → production orders → customer lines, and proposes an action:
- accept
- chase
- ask for a partial quantity
- chase and reconfirm the customers

The planner decides. The tool only advises: it never changes ERP or Cyberplan dates and never sends email without a click.

**New to the project?** Read [`docs/team-guide.md`](docs/team-guide.md): every step with its inputs, code and outputs, plus the team checklist.

**How it fits together:** [`docs/architecture.md`](docs/architecture.md) has the system diagram, plus the file, test and command for every pipeline step.

## Run it (synthetic data)

Needs Docker Desktop, [uv](https://docs.astral.sh/uv/) and pnpm.

```bash
make env          # .env with generated secrets (git-ignored); MACHINE=laptop, synthetic data
make setup        # Python + Node deps, Playwright browser
make dev          # synthetic data (first run) + full stack
make create-admin EMAIL=you@example.com NAME="Your Name"
make whereami     # which machine profile and which data this checkout uses
```

- **Web:** http://localhost:3000. Open `/?demo=1` for the demo.
- **API docs:** http://localhost:8000/docs.
- **Other laptops:** [`infra/docker/README.md`](infra/docker/README.md).
- **Innova's own server:** [`docs/deploy/innova-onprem.md`](docs/deploy/innova-onprem.md).

`make test` runs everything (lint, types, pytest, Vitest, Playwright) and must pass before any merge. `make help` lists all commands.

## Two machines

The same repo runs on synthetic data on a laptop and on real data on the silver Mac. Only the git-ignored `.env` chooses, through `MACHINE`:

| | Laptop (`MACHINE=laptop`, the default) | Silver Mac (`MACHINE=silver`) |
|---|---|---|
| Data | synthetic only (`make seed-synthetic`) | real Innova data, outside the repo |
| Set up | `make env` | `make env PROFILE=silver DATA_DIR=/abs/path/to/real-data` |
| Lock | any package or store not marked `"synthetic": true` is refused | real and synthetic both open |

- On a laptop, every opening point (contract package, analytics store, importer, nightly export and score, evidence, bench, label-score, the API) refuses real data with a message naming the path and the fix. The API answers 503.
- `PROFILE=silver` refuses a `DATA_DIR` inside the repo, sets `DEMO_REAL_DATA=true` and leaves `LLM_PROVIDER=fake`. Switch to `ollama` only when the GPU is free.
- `make env` never overwrites an existing `.env`; it prints the lines to change instead.
- `make whereami` prints the profile, `DATA_DIR`, whether the data is synthetic or real, the LLM and the feature flags, and a ✓/✗ line. It shows no data.

## Repo map

Every file explained: [`docs/repo-map.md`](docs/repo-map.md).

```
apps/web/                 Next.js app: Today, event detail, assistant, exports (Italian / English),
                          Orders at risk, Customer deliveries, Settings
services/agent/           Python: the engine and the API
  src/innova_agent/
    nightly/              nightly jobs: export → extract (LLM) → score (risk model)
    contract/  data/      the contract package and as_of-safe reads
    reference/            the impact engine (ported from silver, parity-checked)
    pipeline/  tools/     the daily run and the 9 tools
    assistant/  api/      assistant panel and HTTP API
    fixtures/             synthetic data generator
    evidence/  labels/    evidence and labelling tools
    readmodel/  engine/   v1 origin, still behind Orders at risk, Customer deliveries, Settings
    importer/             (see "v1-origin code still in use" in docs/architecture.md)
  tests/                  pytest
infra/                    Docker Compose stack, Postgres init
config/                   example config for the nightly jobs (costs example: services/agent/config/)
evals/                    eval cases (pipeline, assistant)
docs/                     docs (start at docs/README.md)
pipeline/                 export_results.py: rebuilds results/ from real data (silver only)
results/                  aggregates pack from real data (team only, private repo)
archive/                  retired code and docs, never built or tested (archive/README.md)
```

## Working on it

- Branch from `main`, open a PR, and pass `make test`: see [`CONTRIBUTING.md`](CONTRIBUTING.md).
- **This repo holds code and synthetic data only.** Real data stays on the silver Mac and comes in only as aggregates, reported in the GitHub issues.
- Status lives in the GitHub issues. The project overview is issue #19.
