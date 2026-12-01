up:  ## local stack: postgres, redis, qdrant, rustfs (S3)
	docker compose up -d

migrate:
	uv run alembic upgrade head

run:
	uv run uvicorn app.main:app --reload

worker:
	uv run celery -A app.workers.celery_app worker -Q default,ingest,ai_fast,ai_heavy,integrations -l info

beat:
	uv run celery -A app.workers.celery_app beat -S redbeat.RedBeatScheduler

lint:
	uv run ruff check app tests scripts alembic evals
	uv run ruff format --check app tests scripts alembic evals

fmt:
	uv run ruff format app tests scripts alembic evals
	uv run ruff check --fix app tests scripts alembic evals

typecheck:  ## strict, part of the gate
	uv run mypy

boundaries:  ## api -> services -> repositories -> models; no vendor SDKs outside app/clients
	uv run lint-imports

test:  ## integration tests (tests/integration) skip without Docker; CI requires it
	uv run pytest -q

openapi:  ## the contract the frontend and app repos generate types from (ADR 0001)
	uv run python scripts/export_openapi.py openapi.json

image:  ## build the production image (docker/entrypoint.sh api|worker|beat|migrate)
	docker build -t eximflow-backend:local .

up-app:  ## local stack + migrate + api/worker/beat from the image (compose profile `app`)
	docker compose --profile app up -d --build

check: lint typecheck boundaries test  ## the gate: run before every commit

.PHONY: up migrate run worker beat lint fmt typecheck boundaries test openapi check image up-app
