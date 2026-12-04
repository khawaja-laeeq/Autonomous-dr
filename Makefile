# One entry point for every routine command. If you find yourself typing a long
# command twice, it belongs in here.
.DEFAULT_GOAL := help
SHELL := /bin/bash

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "};{printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

setup: ## First-time setup: venv, deps, .env, git hooks
	python3 -m venv .venv
	./.venv/bin/pip install --upgrade pip
	./.venv/bin/pip install -e ".[dev,ml]"
	test -f .env || cp .env.example .env
	./.venv/bin/pre-commit install
	cd web && npm install
	@echo ""
	@echo "Done. Now:  make up && make migrate && make verify"

up: ## Start databases (Postgres + Redis + InfluxDB)
	docker compose up -d
	@echo "Waiting for health..."
	@sleep 5 && docker compose ps

up-all: ## Start databases + Celery worker + beat in containers
	docker compose --profile app up -d --build

down: ## Stop containers (data survives)
	docker compose down

nuke: ## Stop containers AND delete all volumes. Destroys your dataset.
	docker compose down -v

api: ## Run the FastAPI app natively with hot reload
	./.venv/bin/uvicorn api.main:app --reload --port 8000

worker: ## Run a Celery worker natively
	./.venv/bin/celery -A core.tasks.app worker --loglevel=INFO

beat: ## Run Celery beat natively (the 10s collector poll)
	./.venv/bin/celery -A core.tasks.app beat --loglevel=INFO

web: ## Run the Vite dev server
	cd web && npm run dev

verify: ## Prove this clone is set up correctly. Run this before asking for help.
	./.venv/bin/python scripts/verify.py

hooks: ## Run the pre-commit hooks over the whole repo
	./.venv/bin/pre-commit run --all-files

openapi: ## Export the frozen API contract for the frontend (API must be running)
	curl -s localhost:8000/openapi.json | python3 -m json.tool > docs/api/openapi.json
	@echo "Wrote docs/api/openapi.json -- commit it with the router change."

migrate: ## Apply all database migrations
	./.venv/bin/alembic -c infra/alembic.ini upgrade head

migration: ## Create a new empty migration:  make migration m="add foo"
	./.venv/bin/alembic -c infra/alembic.ini revision -m "$(m)"

test: ## Run the Python test suite with coverage
	./.venv/bin/pytest --cov --cov-report=term-missing

lint: ## Lint + type-check (same commands CI runs)
	./.venv/bin/ruff check .
	./.venv/bin/ruff format --check .
	./.venv/bin/mypy

fmt: ## Auto-format everything
	./.venv/bin/ruff format .
	./.venv/bin/ruff check --fix .

web-build: ## Type-check and build the frontend (same as CI)
	cd web && npm run build

data-nab: ## Download NAB realAWSCloudwatch + labels into ml/datasets/external/nab (gitignored)
	rm -rf ml/datasets/external/nab
	git clone --depth 1 --filter=blob:none --sparse https://github.com/numenta/NAB.git ml/datasets/external/nab
	git -C ml/datasets/external/nab sparse-checkout set data/realAWSCloudwatch labels

results-nab: ## W10: threshold vs Isolation Forest on NAB -> docs/results/w10-nab-aws-baseline.*
	./.venv/bin/python -m ml.experiments.w10_nab

results: results-nab ## Regenerate every table and figure in the thesis (grows week by week)

.PHONY: data-nab results-nab help setup verify hooks openapi up up-all down nuke api worker beat web migrate \
	migration test lint fmt web-build results
