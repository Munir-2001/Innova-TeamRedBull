# Innova supplier follow-up — developer entry points. Run `make help`.
SHELL := /bin/bash
.DEFAULT_GOAL := help

ifneq (,$(wildcard .env))
include .env
export
endif

AGENT := services/agent
WEB := apps/web
DATA_DIR ?= $(AGENT)/var/synthetic
export DATA_DIR := $(abspath $(DATA_DIR))
COMPOSE := docker compose

.PHONY: help setup env dev down logs db-up migrate seed-synthetic contract-check create-admin \
        test test-agent test-web test-e2e lint import replay screenshots impact-run impact-compare eval-cases \
        eval-assistant seed-real bench bench-web nightly

help: ## Show targets
	@grep -hE '^[a-z0-9-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-16s %s\n", $$1, $$2}'

env: ## Create .env with generated secrets (never overwrites)
	@test -f .env && echo ".env exists, leaving it alone" || ( \
	  umask 077; PW=$$(openssl rand -hex 16); \
	  sed -e "s/change-me/$$PW/g" \
	      -e "s|^INTERNAL_API_TOKEN=|INTERNAL_API_TOKEN=$$(openssl rand -hex 32)|" \
	      -e "s|^AUTH_SECRET=|AUTH_SECRET=$$(openssl rand -base64 32)|" \
	      -e "s|^APP_DB_PASSWORD=|APP_DB_PASSWORD=$$(openssl rand -hex 16)|" \
	      -e "s|^DATA_DIR=.*|DATA_DIR=$(CURDIR)/services/agent/var/synthetic|" .env.example > .env; \
	  echo "wrote .env")

setup: env ## Install agent + web dependencies and the Playwright browser
	cd $(AGENT) && uv sync
	cd $(WEB) && pnpm install && pnpm exec playwright install chromium

db-up: ## Start Postgres and make sure the test database exists
	$(COMPOSE) up -d --wait postgres
	@$(COMPOSE) exec -T postgres psql -U $(POSTGRES_USER) -d postgres -tAc \
	  "SELECT 1 FROM pg_database WHERE datname='innova_test'" | grep -q 1 || \
	  $(COMPOSE) exec -T postgres psql -U $(POSTGRES_USER) -d postgres -c \
	  "CREATE DATABASE innova_test OWNER $(POSTGRES_USER)"

seed-synthetic: ## Generate the synthetic analytics store into DATA_DIR (refuses real data)
	cd $(AGENT) && uv run innova-agent seed-synthetic --out "$(DATA_DIR)"

dev: ## Build and start the full stack (postgres, migrate, agent-api, agent-worker, web)
	@test -f .env || (echo "run 'make env' first" && exit 1)
	@test -f "$(DATA_DIR)/innova_analytics.duckdb" || $(MAKE) seed-synthetic
	$(COMPOSE) up --build -d --wait
	@echo "web:   http://localhost:$(WEB_PORT)"
	@echo "agent: http://localhost:$(AGENT_PORT)/docs"
	@echo "first time? make create-admin EMAIL=you@innova.example NAME='Your Name'"

down: ## Stop the stack (data volume is kept)
	$(COMPOSE) down

logs: ## Follow logs of all services
	$(COMPOSE) logs -f

migrate: db-up ## Apply database migrations (host)
	cd $(AGENT) && uv run alembic upgrade head

create-admin: ## Create an admin user: make create-admin EMAIL=... NAME=... (prompts for password)
	@test -n "$(EMAIL)" -a -n "$(NAME)" || (echo "usage: make create-admin EMAIL=... NAME=..." && exit 1)
	$(COMPOSE) run --rm -it agent-api innova-agent create-user --email "$(EMAIL)" --name "$(NAME)" --role admin

lint: ## Lint and type-check both apps
	cd $(AGENT) && uv run ruff check src tests ../../pipeline && uv run ruff format --check src tests alembic ../../pipeline && uv run mypy src && uv run mypy --strict ../../pipeline/export_results.py
	cd $(WEB) && pnpm lint && pnpm typecheck

test-agent: db-up ## pytest (unit + Postgres integration), coverage >= 80%
	cd $(AGENT) && uv run pytest

test-web: ## Vitest unit tests, coverage >= 80%
	cd $(WEB) && pnpm test

# The e2e/screenshot data dir must hold the analytics store AND the current contract package
# (with risk_scores for the predicted items and time_terms for the margin); an older seed is regenerated (synthetic only).
E2E_SEEDED = test -f "$(AGENT)/var/synthetic/innova_analytics.duckdb" -a -f "$(AGENT)/var/synthetic/contract/risk_scores.parquet" -a -f "$(AGENT)/var/synthetic/contract/time_terms.parquet"

test-e2e: db-up ## Playwright: auth, roles and every screen against a real agent API (synthetic data)
	@$(E2E_SEEDED) || $(MAKE) seed-synthetic DATA_DIR=$(CURDIR)/$(AGENT)/var/synthetic
	cd $(WEB) && pnpm test:e2e

test: lint test-agent test-web test-e2e ## Everything a phase must pass

screenshots: db-up ## Light/dark screenshots (synthetic data) into docs/screenshots; LANG=en for English (default it)
	@$(E2E_SEEDED) || $(MAKE) seed-synthetic DATA_DIR=$(CURDIR)/$(AGENT)/var/synthetic
	cd $(WEB) && SCREENSHOTS=1 LANG_UI=$(or $(LANG_UI),$(filter it en,$(LANG)),it) pnpm exec playwright test e2e/screenshots.spec.ts

REAL_DIR ?= $(CURDIR)/services/agent/var/synthetic-real
seed-real: ## Generate the real-scale synthetic contract package into REAL_DIR (~4.3M components)
	cd $(AGENT) && uv run innova-agent seed-synthetic --scale real --out "$(REAL_DIR)"

BENCH_OUT ?= $(CURDIR)/services/agent/var/bench
bench: ## Time impact-run, the daily run and the API on REAL_DIR (generated if missing) -> BENCH_OUT
	@test -f "$(REAL_DIR)/contract/MANIFEST.json" || $(MAKE) seed-real
	cd $(AGENT) && uv run innova-agent bench --data-dir "$(REAL_DIR)" --out "$(BENCH_OUT)"

# The web app also reads the small analytics store (nav, inbox): a synthetic folder with that store
# and the real-scale contract package (both synthetic; copied, never linked to real data).
WEB_PERF_DIR ?= $(CURDIR)/services/agent/var/synthetic-real-web
bench-web: db-up ## Today page load in a browser on the real-scale package (Playwright on next dev)
	@test -f "$(REAL_DIR)/contract/MANIFEST.json" || $(MAKE) seed-real
	@$(E2E_SEEDED) || $(MAKE) seed-synthetic DATA_DIR=$(CURDIR)/$(AGENT)/var/synthetic
	rm -rf "$(WEB_PERF_DIR)" && mkdir -p "$(WEB_PERF_DIR)"
	cp -R $(AGENT)/var/synthetic/. "$(WEB_PERF_DIR)/" && rm -rf "$(WEB_PERF_DIR)/contract"
	cp -R "$(REAL_DIR)/contract" "$(WEB_PERF_DIR)/contract"
	cd $(WEB) && PERF=1 E2E_DATA_DIR="$(WEB_PERF_DIR)" pnpm exec playwright test e2e/perf.spec.ts

contract-check: ## Validate the data-contract package in DATA_DIR/contract (docs/data-contract.md)
	cd $(AGENT) && uv run innova-agent contract-check --data-dir "$(DATA_DIR)"

OUT ?= $(CURDIR)/services/agent/var/impact
impact-run: ## Run the reference impact engine on DATA_DIR/contract into OUT (parquet + report.md, aggregates only)
	cd $(AGENT) && uv run innova-agent impact-run --data-dir "$(DATA_DIR)" --out "$(OUT)"

impact-compare: ## Compare two impact runs: make impact-compare OURS=<dir> REF=<dir or .duckdb>
	@test -n "$(OURS)" -a -n "$(REF)" || (echo "usage: make impact-compare OURS=... REF=..." && exit 1)
	cd $(AGENT) && uv run innova-agent impact-compare --ours "$(OURS)" --reference "$(REF)"

eval-cases: ## Write the 20 pipeline eval cases of the synthetic package in DATA_DIR to evals/delay_cases.jsonl
	cd $(AGENT) && uv run innova-agent eval-cases --data-dir "$(DATA_DIR)" --out ../../evals/delay_cases.jsonl

eval-assistant: ## Assistant tool-use evals on DATA_DIR, scripted model (PROVIDER=ollama only on silver, GPU free)
	cd $(AGENT) && uv run innova-agent eval-assistant --data-dir "$(DATA_DIR)" --cases ../../evals/assistant_tools.jsonl --provider $(or $(PROVIDER),scripted)

import: db-up ## Load reference data from DATA_DIR (read-only) into Postgres, with row counts
	cd $(AGENT) && uv run alembic upgrade head && uv run innova-agent import --data-dir "$(DATA_DIR)"

backtest: ## Replay the trigger engine Apr–Dec 2025 on DATA_DIR → docs/backtest-2025.md (aggregates only)
	cd $(AGENT) && uv run innova-agent backtest --data-dir "$(DATA_DIR)" --out "$(CURDIR)/docs/backtest-2025.md"

replay: db-up ## Run the engine for AS_OF=YYYY-MM-DD and persist follow-up candidates (no sending)
	@test -n "$(AS_OF)" || (echo "usage: make replay AS_OF=2025-06-30" && exit 1)
	cd $(AGENT) && uv run alembic upgrade head && uv run innova-agent replay --as-of "$(AS_OF)" --data-dir "$(DATA_DIR)"

nightly: ## Nightly jobs (export, extract, score): make nightly CONFIG=<yaml> [STEPS=export,score] [AS_OF=YYYY-MM-DD]
	@test -n "$(CONFIG)" || (echo "usage: make nightly CONFIG=path/to/nightly.yaml (see config/nightly.example.yaml)" && exit 1)
	cd $(AGENT) && uv run --extra risk innova-agent nightly --config "$(abspath $(CONFIG))" $(if $(STEPS),--steps "$(STEPS)") $(if $(AS_OF),--as-of "$(AS_OF)")
