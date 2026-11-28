.PHONY: setup dev up down logs migrate revision lint typecheck test test-unit eval eval-real db-local migrate-local dev-api dev-web audit-sample

PYTHON := $(shell if [ -x api/.venv/bin/python ]; then echo "$(CURDIR)/api/.venv/bin/python"; else echo python3; fi)
RUFF := $(shell if [ -x api/.venv/bin/ruff ]; then echo "$(CURDIR)/api/.venv/bin/ruff"; else echo ruff; fi)

setup:
	@test -f .env || cp .env.example .env
	@test -d api/.venv || python3.12 -m venv api/.venv
	api/.venv/bin/pip install -e 'api/.[dev]'
	cd web && npm install
	$(MAKE) db-local
	$(MAKE) migrate-local

dev:
	$(MAKE) -j2 dev-api dev-web

up:
	docker compose up --build

down:
	docker compose down

logs:
	docker compose logs -f

migrate:
	docker compose exec api alembic upgrade head

revision:
	docker compose exec api alembic revision --autogenerate -m "$(m)"

lint:
	cd api && "$(RUFF)" check .

typecheck:
	cd web && npm run typecheck

test-unit:
	cd api && "$(PYTHON)" -m pytest tests/test_checks tests/test_value_normalization.py tests/test_semantic_candidates.py tests/test_llm.py tests/test_retry_and_skip.py -v

test:
	set -a; . ./.env; set +a; cd api && "$(PYTHON)" -m pytest

db-local:
	brew services start postgresql@17
	PATH="$$(brew --prefix postgresql@17)/bin:$$PATH" createdb -p 5433 auditor 2>/dev/null || true
	PATH="$$(brew --prefix postgresql@17)/bin:$$PATH" psql -p 5433 auditor -c "CREATE EXTENSION IF NOT EXISTS vector;"

migrate-local:
	set -a; . ./.env; set +a; cd api && .venv/bin/alembic upgrade head

dev-api:
	set -a; . ./.env; set +a; cd api && .venv/bin/uvicorn app.main:app --reload

dev-web:
	cd web && npm run dev

eval:
	LLM_PROVIDER=fake $(PYTHON) eval/run_eval.py --fake-llm

eval-real:
	set -a; . ./.env; set +a; $(PYTHON) eval/run_eval.py

audit-sample:
	set -a; . ./.env; set +a; cd api && .venv/bin/python -m app.scripts.audit_sample $(ARGS)
