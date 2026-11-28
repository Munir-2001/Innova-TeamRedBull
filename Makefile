# Innova supplier follow-up — developer entry points. Run `make help`.
SHELL := /bin/bash
.DEFAULT_GOAL := help

# Captured before .env is read: `make env PROFILE=silver DATA_DIR=...` needs the DATA_DIR given here.
ENV_DATA_DIR := $(if $(filter command line environment,$(origin DATA_DIR)),$(abspath $(DATA_DIR)))
# PROFILE=local (the default once the git-ignored profiles/local.yaml exists) = this laptop on
# real data under ~/InnovaData (CLAUDE.md "Machines"); `make env` writes a laptop .env for it.
PROFILE ?= $(if $(wildcard profiles/local.yaml),local,laptop)
ENV_PROFILE := $(if $(filter local,$(PROFILE)),laptop,$(PROFILE))

ifneq (,$(wildcard .env))
include .env
export
endif

AGENT := system/agent
WEB := system/web
UI := system/ui
DATA_DIR ?= $(AGENT)/var/synthetic
export DATA_DIR := $(abspath $(DATA_DIR))
COMPOSE := docker compose

# The profile file (profiles/<PROFILE>.yaml, flat KEY: value) applies ONLY to these targets.
# Tests, lint, seeds and impact runs never read it: they stay MACHINE=laptop on synthetic data.
PROFILE_TARGETS := dev check whereami contract-check nightly
PROFILE_YAML := $(wildcard profiles/$(PROFILE).yaml)
ifneq (,$(PROFILE_YAML))
PROFILE_VARS := $(shell python3 $(AGENT)/scripts/profile_env.py "$(PROFILE_YAML)")
ifeq (,$(PROFILE_VARS))
$(error $(PROFILE_YAML) could not be read (see the message above and profiles/local.example.yaml))
endif
$(foreach kv,$(PROFILE_VARS),$(eval $(PROFILE_TARGETS): export $(kv)))
endif

.PHONY: help setup env need-env whereami dev down reload-data logs db-up db-shell data-shell migrate seed-synthetic contract-check create-admin \
        test test-agent test-web test-ui ui-build test-e2e lint import screenshots impact-run impact-compare eval-cases \
        eval-assistant seed-real bench bench-web nightly step-docs step-docs-check trace check hooks \
        guard link-replay simulate sim-compare readings-import

help: ## Show targets
	@grep -hE '^[a-z0-9-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-16s %s\n", $$1, $$2}'

env: ## Create .env: make env [PROFILE=laptop|silver|local] [DATA_DIR=/abs/path] (never overwrites; local writes a laptop .env)
	@case "$(ENV_PROFILE)" in laptop|silver) ;; *) echo "PROFILE must be laptop or silver" >&2; exit 1;; esac
	@if [ "$(ENV_PROFILE)" = silver ]; then \
	  test -n "$(ENV_DATA_DIR)" || { echo "PROFILE=silver needs DATA_DIR=/abs/path (the real data, outside the repo)" >&2; exit 1; }; \
	  REPO=$$(pwd -P); REAL=$$(cd "$(ENV_DATA_DIR)" 2>/dev/null && pwd -P || echo "$(ENV_DATA_DIR)"); \
	  for D in "$(ENV_DATA_DIR)" "$$REAL"; do case "$$D/" in "$(CURDIR)/"*|"$$REPO/"*) \
	    echo "refused: DATA_DIR $(ENV_DATA_DIR) is inside the repo; real data lives outside it" >&2; exit 1;; esac; done; \
	fi
	@DIR="$(if $(filter silver,$(ENV_PROFILE)),$(ENV_DATA_DIR),$(or $(ENV_DATA_DIR),$(CURDIR)/system/agent/var/synthetic))"; \
	DEMO=$(if $(filter silver,$(ENV_PROFILE)),true,false); \
	if test -f .env; then \
	  echo ".env exists, leaving it alone. For PROFILE=$(ENV_PROFILE), set these lines in .env by hand:"; \
	  echo "  MACHINE=$(ENV_PROFILE)"; echo "  DATA_DIR=$$DIR"; echo "  DEMO_REAL_DATA=$$DEMO"; \
	  echo "then check with: make whereami"; \
	else ( \
	  umask 077; PW=$$(openssl rand -hex 16); \
	  sed -e "s/change-me/$$PW/g" \
	      -e "s|^INTERNAL_API_TOKEN=|INTERNAL_API_TOKEN=$$(openssl rand -hex 32)|" \
	      -e "s|^AUTH_SECRET=|AUTH_SECRET=$$(openssl rand -base64 32)|" \
	      -e "s|^APP_DB_PASSWORD=|APP_DB_PASSWORD=$$(openssl rand -hex 16)|" \
	      -e "s|^MACHINE=.*|MACHINE=$(ENV_PROFILE)|" \
	      -e "s|^DEMO_REAL_DATA=.*|DEMO_REAL_DATA=$$DEMO|" \
	      $(if $(filter silver,$(ENV_PROFILE)),-e "s|^# fake = no LLM calls.*|# silver: keep fake; switch to LLM_PROVIDER=ollama only when the GPU is free (no Ollama jobs)|") \
	      -e "s|^DATA_DIR=.*|DATA_DIR=$$DIR|" .env.example > .env; \
	  echo "wrote .env (MACHINE=$(ENV_PROFILE), DATA_DIR=$$DIR); check with: make whereami"); \
	fi

whereami: ## Machine profile, DATA_DIR, synthetic/real marker and flags (no data shown)
	cd $(AGENT) && uv run innova-agent whereami

setup: env ## Install agent + web dependencies and the Playwright browser
	cd $(AGENT) && uv sync
	cd $(WEB) && pnpm install && pnpm exec playwright install chromium
	cd $(UI) && pnpm install

# Fail early with the fix instead of a wall of DB auth errors (no .env = no DB password).
need-env:
	@test -f .env || { echo "no .env in $(CURDIR): run 'make env' first (docs/setup.md)" >&2; exit 1; }

db-up: need-env ## Start Postgres and make sure the test database exists
	$(COMPOSE) up -d --wait postgres
	@$(COMPOSE) exec -T postgres psql -U $(POSTGRES_USER) -d postgres -tAc \
	  "SELECT 1 FROM pg_database WHERE datname='innova_test'" | grep -q 1 || \
	  $(COMPOSE) exec -T postgres psql -U $(POSTGRES_USER) -d postgres -c \
	  "CREATE DATABASE innova_test OWNER $(POSTGRES_USER)"

seed-synthetic: ## Generate the synthetic analytics store into DATA_DIR (refuses real data)
	cd $(AGENT) && uv run innova-agent seed-synthetic --out "$(DATA_DIR)"

dev: ui-build ## Build and start the full stack (postgres, migrate, agent-api, web); PROFILE=local: real data
	@test -f .env || (echo "run 'make env' first" && exit 1)
	@# local: the lock checks DATA_DIR; otherwise seed only an empty folder, never next to a package
	@if [ "$(MACHINE)" = local ]; then \
	  (cd $(AGENT) && uv run innova-agent whereami) || { echo "dev refused: the lock does not allow DATA_DIR (see above)" >&2; exit 1; }; \
	else test -f "$(DATA_DIR)/innova_analytics.duckdb" -o -f "$(DATA_DIR)/contract/MANIFEST.json" || $(MAKE) seed-synthetic; fi
	$(COMPOSE) up --build -d --wait
	@echo "web:   http://localhost:$(WEB_PORT)"
	@echo "agent: http://localhost:$(AGENT_PORT)/docs"
	@echo "first time? make create-admin EMAIL=you@innova.example NAME='Your Name'"

down: ## Stop the stack (data volume is kept)
	$(COMPOSE) down

# Docker resolves a symlinked DATA_DIR (the nightly's `current`) when the container is created, so
# a new night's package needs a new container, not a restart.
reload-data: need-env ## After make nightly: recreate the agent API on the new DATA_DIR package
	$(COMPOSE) up -d --force-recreate --no-deps --wait agent-api

logs: ## Follow logs of all services
	$(COMPOSE) logs -f

# PGOPTIONS makes every transaction read-only; to write, use `docker compose exec postgres psql` yourself.
db-shell: db-up ## psql into the compose Postgres, read-only: make db-shell [DB=innova_test] [SQL="select ..."]
	$(COMPOSE) exec $(if $(SQL),-T) -e PGOPTIONS="-c default_transaction_read_only=on" postgres \
	  psql -U $(POSTGRES_USER) -d $(or $(DB),$(POSTGRES_DB)) $(if $(SQL),-c "$(SQL)")

data-shell: ## Read-only SQL on DATA_DIR (contract views + store.<table>): make data-shell [SQL="select ..."]
	cd $(AGENT) && uv run innova-agent data-shell --data-dir "$(DATA_DIR)" $(if $(SQL),--sql "$(SQL)")

migrate: db-up ## Apply database migrations (host)
	cd $(AGENT) && uv run alembic upgrade head

create-admin: ## Create an admin user: make create-admin EMAIL=... NAME=... (prompts for password)
	@test -n "$(EMAIL)" -a -n "$(NAME)" || (echo "usage: make create-admin EMAIL=... NAME=..." && exit 1)
	$(COMPOSE) run --rm -it agent-api innova-agent create-user --email "$(EMAIL)" --name "$(NAME)" --role admin

lint: ## Lint and type-check the agent, the web and the UI
	cd $(AGENT) && uv run ruff check src tests scripts ../silver ../../steps && uv run ruff format --check src tests scripts alembic ../silver ../../steps && uv run mypy src scripts ../../steps && uv run mypy --strict ../silver/export_results.py
	cd $(WEB) && pnpm lint && pnpm typecheck
	cd $(UI) && pnpm lint && pnpm typecheck

test-agent: db-up ## pytest (unit + Postgres integration), coverage >= 80%
	cd $(AGENT) && uv run pytest

test-web: ## Vitest unit tests, coverage >= 80%
	cd $(WEB) && pnpm test

test-ui: ## Vitest unit tests of system/ui (generated fixtures only)
	cd $(UI) && pnpm test

# The web serves the bundle from its public folder (git-ignored): one build for dev, Docker and e2e.
ui-build: ## Build system/ui into system/web/public/ui (served at /ui/ behind the login)
	cd $(UI) && pnpm install --frozen-lockfile && pnpm build

# The e2e/screenshot data dir must hold the analytics store with its synthetic marker (MANIFEST.json,
# which MACHINE=laptop requires) AND the current contract package
# (with risk_scores for the predicted items and time_terms for the margin); an older seed is regenerated (synthetic only).
E2E_SEEDED = grep -qs '"synthetic": true' "$(AGENT)/var/synthetic/MANIFEST.json" && test -f "$(AGENT)/var/synthetic/innova_analytics.duckdb" -a -f "$(AGENT)/var/synthetic/contract/risk_scores.parquet" -a -f "$(AGENT)/var/synthetic/contract/time_terms.parquet"

test-e2e: db-up ui-build ## Playwright: auth, roles and every screen against a real agent API (synthetic data)
	@$(E2E_SEEDED) || $(MAKE) seed-synthetic DATA_DIR=$(CURDIR)/$(AGENT)/var/synthetic
	cd $(WEB) && pnpm test:e2e

test: need-env lint step-docs-check test-agent test-web test-ui test-e2e ## Everything a phase must pass

screenshots: db-up ui-build ## Light/dark screenshots (synthetic data) into docs/screenshots; LANG=en for English (default it)
	@$(E2E_SEEDED) || $(MAKE) seed-synthetic DATA_DIR=$(CURDIR)/$(AGENT)/var/synthetic
	cd $(WEB) && SCREENSHOTS=1 LANG_UI=$(or $(LANG_UI),$(filter it en,$(LANG)),it) pnpm exec playwright test e2e/screenshots.spec.ts

REAL_DIR ?= $(CURDIR)/system/agent/var/synthetic-real
seed-real: ## Generate the real-scale synthetic contract package into REAL_DIR (~4.3M components)
	cd $(AGENT) && uv run innova-agent seed-synthetic --scale real --out "$(REAL_DIR)"

BENCH_OUT ?= $(CURDIR)/system/agent/var/bench
bench: ## Time impact-run, the daily run and the API on REAL_DIR (generated if missing) -> BENCH_OUT
	@test -f "$(REAL_DIR)/contract/MANIFEST.json" || $(MAKE) seed-real
	cd $(AGENT) && uv run innova-agent bench --data-dir "$(REAL_DIR)" --out "$(BENCH_OUT)"

# The web app also reads the small analytics store (nav, inbox): a synthetic folder with that store
# and the real-scale contract package (both synthetic; copied, never linked to real data).
WEB_PERF_DIR ?= $(CURDIR)/system/agent/var/synthetic-real-web
bench-web: db-up ## Today page load in a browser on the real-scale package (Playwright on next dev)
	@test -f "$(REAL_DIR)/contract/MANIFEST.json" || $(MAKE) seed-real
	@$(E2E_SEEDED) || $(MAKE) seed-synthetic DATA_DIR=$(CURDIR)/$(AGENT)/var/synthetic
	rm -rf "$(WEB_PERF_DIR)" && mkdir -p "$(WEB_PERF_DIR)"
	cp -R $(AGENT)/var/synthetic/. "$(WEB_PERF_DIR)/" && rm -rf "$(WEB_PERF_DIR)/contract"
	cp -R "$(REAL_DIR)/contract" "$(WEB_PERF_DIR)/contract"
	cd $(WEB) && PERF=1 E2E_DATA_DIR="$(WEB_PERF_DIR)" pnpm exec playwright test e2e/perf.spec.ts

contract-check: ## Validate the data-contract package in DATA_DIR/contract (docs/reference/data-contract.md)
	cd $(AGENT) && uv run innova-agent contract-check --data-dir "$(DATA_DIR)"

OUT ?= $(CURDIR)/system/agent/var/impact
impact-run: ## Run the reference impact engine on DATA_DIR/contract into OUT (parquet + report.md, aggregates only) [STOCK=off|on]
	cd $(AGENT) && uv run innova-agent impact-run --data-dir "$(DATA_DIR)" --out "$(OUT)" $(if $(STOCK),--stock $(STOCK),)

impact-compare: ## Compare two impact runs: make impact-compare OURS=<dir> REF=<dir or .duckdb>
	@test -n "$(OURS)" -a -n "$(REF)" || (echo "usage: make impact-compare OURS=... REF=..." && exit 1)
	cd $(AGENT) && uv run innova-agent impact-compare --ours "$(OURS)" --reference "$(REF)"

link-replay: ## Saved v3 readings through the app's linking vs DATA_DIR's delay_events: make link-replay READINGS=… RUN_ID=… EMAILS=… CONFIG=… OUT=… [MODE=strict|silver]
	@test -n "$(READINGS)" -a -n "$(RUN_ID)" -a -n "$(EMAILS)" -a -n "$(CONFIG)" -a -n "$(OUT)" || (echo "usage: make link-replay READINGS=... RUN_ID=... EMAILS=... CONFIG=... OUT=... [MODE=strict|silver] [DATA_DIR=...]" && exit 1)
	cd $(AGENT) && uv run innova-agent link-replay --readings "$(abspath $(READINGS))" --run-id "$(RUN_ID)" --emails "$(abspath $(EMAILS))" --package "$(abspath $(DATA_DIR))" --config "$(abspath $(CONFIG))" --mode $(or $(MODE),strict) --out "$(abspath $(OUT))"

simulate: ## Simulate the daily run per day: make simulate PACKAGE=<dir> ROOT=<sim_root> FROM=YYYY-MM-DD TO=YYYY-MM-DD [SOURCE=export|store] [RESUME=1] [WORKERS=n]
	@test -n "$(PACKAGE)" -a -n "$(ROOT)" -a -n "$(FROM)" -a -n "$(TO)" || (echo "usage: make simulate PACKAGE=... ROOT=... FROM=... TO=... [SOURCE=export|store] [RESUME=1] [WORKERS=n]" && exit 1)
	cd $(AGENT) && uv run innova-agent simulate --package "$(abspath $(PACKAGE))" --root "$(abspath $(ROOT))" --from $(FROM) --to $(TO) --source $(or $(SOURCE),export) $(if $(RESUME),--resume,) $(if $(WORKERS),--workers $(WORKERS),)

sim-compare: ## Compare two simulations (counts only): make sim-compare A=<root>/<sim_id> B=<root>/<sim_id>
	@test -n "$(A)" -a -n "$(B)" || (echo "usage: make sim-compare A=... B=..." && exit 1)
	cd $(AGENT) && uv run innova-agent sim-compare "$(abspath $(A))" "$(abspath $(B))"

readings-import: ## Import silver's v3 readings + the mailbox parse into our stores (counts only): make readings-import READINGS= RUN_ID= EMAILS= CONFIG= MAIL_STORE= READINGS_STORE= PROVIDER= MODEL= PROMPT_VERSION= [DRY_RUN=1]
	@test -n "$(READINGS)" -a -n "$(RUN_ID)" -a -n "$(EMAILS)" -a -n "$(CONFIG)" -a -n "$(MAIL_STORE)" -a -n "$(READINGS_STORE)" -a -n "$(PROVIDER)" -a -n "$(MODEL)" -a -n "$(PROMPT_VERSION)" || (echo "usage: make readings-import READINGS=... RUN_ID=... EMAILS=... CONFIG=... MAIL_STORE=... READINGS_STORE=... PROVIDER=... MODEL=... PROMPT_VERSION=... [DRY_RUN=1]" && exit 1)
	cd $(AGENT) && uv run innova-agent readings-import --readings "$(abspath $(READINGS))" --run-id "$(RUN_ID)" --emails "$(abspath $(EMAILS))" --config "$(abspath $(CONFIG))" --mail-store "$(abspath $(MAIL_STORE))" --readings-store "$(abspath $(READINGS_STORE))" --provider "$(PROVIDER)" --model "$(MODEL)" --prompt-version "$(PROMPT_VERSION)" $(if $(DRY_RUN),--dry-run,)

step-docs: ## Regenerate the step walkthroughs, docs/file-index.md and docs/system-map.md
	cd $(AGENT) && uv run python scripts/step_docs.py

step-docs-check: ## Fail when a step page, the file index or the system map drifts from the code
	cd $(AGENT) && uv run python scripts/step_docs.py --check && uv run python scripts/trace.py --check

trace: ## docs/follow-one-email.md from the synthetic case; EVENT=<key> prints a package event to stdout only
	cd $(AGENT) && uv run python scripts/trace.py $(if $(EVENT),--event "$(EVENT)" --data-dir "$(DATA_DIR)")

eval-cases: ## Write the 20 pipeline eval cases of the synthetic package in DATA_DIR: system/evals/delay_cases.jsonl (stock on) and delay_cases_stock_off.jsonl
	cd $(AGENT) && STOCK_MODE=on uv run innova-agent eval-cases --data-dir "$(DATA_DIR)" --out ../evals/delay_cases.jsonl
	cd $(AGENT) && STOCK_MODE=off uv run innova-agent eval-cases --data-dir "$(DATA_DIR)" --out ../evals/delay_cases_stock_off.jsonl

eval-assistant: ## Assistant tool-use evals on DATA_DIR, scripted model (PROVIDER=ollama only on silver, GPU free)
	cd $(AGENT) && uv run innova-agent eval-assistant --data-dir "$(DATA_DIR)" --cases ../evals/assistant_tools.jsonl --provider $(or $(PROVIDER),scripted)

import: db-up ## Load reference data from DATA_DIR (read-only) into Postgres, with row counts
	cd $(AGENT) && uv run alembic upgrade head && uv run innova-agent import --data-dir "$(DATA_DIR)"

nightly: ## Nightly jobs (export, extract, score): make nightly [CONFIG=<yaml>, default the profile's NIGHTLY_CONFIG] [STEPS=export,score] [AS_OF=YYYY-MM-DD]
	@test -n "$(or $(CONFIG),$(NIGHTLY_CONFIG))" || (echo "usage: make nightly CONFIG=path/to/nightly.yaml (see system/config/nightly.example.yaml), or NIGHTLY_CONFIG in profiles/local.yaml" && exit 1)
	cd $(AGENT) && uv run --extra risk innova-agent nightly --config "$(abspath $(or $(CONFIG),$(NIGHTLY_CONFIG)))" $(if $(STEPS),--steps "$(STEPS)") $(if $(AS_OF),--as-of "$(AS_OF)")

check: whereami contract-check ## Which machine and data (whereami), then validate the package (contract-check); counts and formats only

hooks: ## Install the git hooks (.githooks: the real-data guard runs before every commit)
	git config core.hooksPath .githooks
	@echo "hooks installed: .githooks/pre-commit runs the real-data guard on staged files"

guard: ## Real-data guard over every tracked file (what CI runs); values are never printed
	python3 $(AGENT)/scripts/check_no_real_data.py --all
