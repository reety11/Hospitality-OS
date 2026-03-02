.PHONY: bootstrap fmt lint typecheck test check dev-api dev-web db-migrate seed-demo-data dbt-build

PY ?= python3

bootstrap:
	@echo "bootstrap: not implemented yet"

fmt:
	@echo "fmt: not implemented yet"

lint:
	@echo "Running ruff"
	@$(PY) -m ruff check services/api/src services/api/tests services/ingest/src services/ingest/tests
	@echo "Running web eslint"
	@cd apps/web && npm run lint

typecheck:
	@echo "Running mypy"
	@cd services/api && $(PY) -m mypy --config-file pyproject.toml
	@echo "Running ingest mypy"
	@cd services/ingest && $(PY) -m mypy --config-file pyproject.toml src tests
	@echo "Running web typecheck"
	@cd apps/web && npm run typecheck

test:
	@echo "Running tests"
	@$(PY) -m pytest -q

check:
	$(MAKE) lint
	$(MAKE) typecheck
	$(MAKE) test

dev-api:
	@echo "Starting FastAPI on http://127.0.0.1:8000"
	@$(PY) -m uvicorn hospo_dash_api.app:app --reload --port 8000

dev-web:
	@echo "Starting Next.js on http://127.0.0.1:3000"
	@cd apps/web && npm run dev

db-migrate:
	@echo "Running Alembic migrations"
	@cd services/api && DATABASE_URL=$${DATABASE_URL:-postgresql+psycopg://postgres:postgres@127.0.0.1:5432/postgres} $(PY) -m alembic -c alembic.ini upgrade head

seed-demo-data:
	@echo "Seeding demo data into BigQuery raw tables"
	@cd services/ingest && $(PY) -m ingest seed --provider toast --site-id demo-site --start-date 2026-01-01 --end-date 2026-01-01

dbt-build:
	@echo "Running dbt build (staging + marts)"
	@cd analytics/dbt && $(PY) -m dbt build
