# 0008 · Code layout and conventions follow apollo-backend

- Status: accepted
- Date: 2026-12-01
- Amends: BUILD_PROMPT §3.2 (source layout), ADR 0004 (where interfaces live)

## Context

The team's existing FastAPI service (`apollo-backend`) has a layered layout and conventions people already know. Using the same shape makes code review, onboarding and moving between projects cheaper. EximFlow adds what apollo doesn't need: tenant RLS, problem+json, strict typing, country packs, an AI layer.

## Decision

```
app/
  main.py                 create_app(); `uvicorn app.main:app`
  api/
    deps.py               the ONE place that assembles service <- repositories <- session / clients
    v1/router.py          aggregates endpoint routers, mounted at /api/v1
    v1/endpoints/*.py     thin: validate input, call the service, return the schema
    webhooks/*.py         signed inbound webhooks (Composio, tracking)
  services/*_service.py   business logic; returns schemas, never ORM models
  repositories/*.py       the ONLY layer that touches the DB; BaseRepository[ModelT]
  models/*.py             SQLAlchemy models with mixins from db/base.py
  schemas/*.py            Pydantic request/response models (XCreate, XUpdate, XRead)
  clients/<service>/      base.py (interface) · <vendor>.py · fake.py · factory.py
  core/                   config, constants, exceptions, logging, middleware, tracing, redis,
                          clock, ids, money, tenancy, copy
  db/                     base.py (Base + mixins), session.py (engine, tenant_session), rls.py
  workers/                Celery app, TenantTask, tasks
  ai/                     ModelRouter, readers, LangGraph workflows, validators, Purser (M1+)
  packs/<iso2>/           country packs (ADR 0003)
alembic/                  migrations (owner role)
tests/                    mirrors app/ (api, services, repositories, clients, core, workers);
                          tests/integration/ for Docker-backed tests
scripts/                  one-off and CI scripts
Makefile                  make check = lint + typecheck + boundaries + test
```

Conventions taken from apollo:

- `AppError(message, context=..., details=...)` with an `ErrorClass`; `context` goes to logs only, `details` to the client. Rendered as RFC 9457 problem+json with `traceId` (our addition).
- Flat settings (`POSTGRES_DSN`, `REDIS_URL`, ...) in `core/config.py`; enums in `core/constants.py`.
- Pure-ASGI `RequestContextMiddleware` binding `request_id`, `http_method`, `http_path`.
- Endpoints take services via `service: XService = Depends(get_x_service)`.
- Client factories pick the implementation from settings; fakes are refused outside development/test.

Enforced by import-linter (`make boundaries`): the layer order api → services → repositories → models; endpoints never import repositories, models, sessions or SQLAlchemy; services, AI and packs never import vendor SDKs or SQLAlchemy.

Kept from our own design where apollo differs: every session is tenant-scoped (`tenant_session`, RLS), strict mypy is part of the gate, DB tests run on real Postgres (testcontainers) instead of SQLite because RLS can't be tested on SQLite.
