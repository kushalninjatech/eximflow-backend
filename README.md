# EximFlow backend

API, background workers and AI system for EximFlow: the AI back office for importers, exporters and trading companies worldwide.

Start with [`CLAUDE.md`](CLAUDE.md) (rules), [`docs/adr/`](docs/adr/) (decisions, these override the brief) and [`docs/BUILD_PROMPT.md`](docs/BUILD_PROMPT.md) (the full brief). Milestone plans and evidence live in [`docs/plans/`](docs/plans/).

## Run locally

Needs Docker, [uv](https://docs.astral.sh/uv/) and Python 3.12.

```bash
uv sync
cp .env.example .env
make up          # postgres, redis, qdrant, rustfs (S3)
make migrate
make run         # http://localhost:8000/api/v1/readyz · /docs
make worker      # Celery, all queues (another terminal)
make beat        # RedBeat scheduler (another terminal)
```

## Check

```bash
make check       # ruff + mypy --strict + import boundaries + pytest
```

Tests in `tests/integration/` start real containers (testcontainers) and are skipped when Docker isn't reachable; CI sets `EXIMFLOW_REQUIRE_DOCKER=1` so they can't be skipped there.

## Layout

Same shape as apollo-backend (ADR 0008):

```
app/
  main.py         create_app()
  api/            deps.py (assembles services), v1/router.py, v1/endpoints/, webhooks/
  services/       business logic; returns schemas, never ORM models
  repositories/   the only layer that touches the DB (BaseRepository[ModelT])
  models/         SQLAlchemy models (mixins in db/base.py)
  schemas/        Pydantic request/response models
  clients/        external services: <service>/{base,<vendor>,fake,factory}.py
  core/           config, constants, exceptions, logging, middleware, tracing, redis,
                  clock, ids, money, tenancy, copy
  db/             Base + mixins, engine, tenant_session (RLS), rls SQL helpers
  workers/        Celery app, TenantTask, tasks
  ai/             model router, readers, workflows (from M1)
  validators/     deterministic validators: ISO 6346, UN/LOCODE, ISO 3166/4217, HS, IBAN/BIC,
                  DG, Incoterms, dates, arithmetic, units, phone/email (ADR 0010)
  packs/          country packs: _global, IN, AE, EU, US, CA, MX, CN, VN, ID, TH, BD, KR, JP,
                  ZA, KE, NG, EG, MA (ADR 0003, 0012; docs/reference/country-packs.md)
alembic/          migrations (owner role)
tests/            mirrors app/; tests/integration/ needs Docker
scripts/          export_openapi.py, gen_reference_tables.py, …
```

## API contract

`make openapi` writes the OpenAPI 3.1 document the frontend and app repos generate their types from. CI publishes it on every merge to `main`.
