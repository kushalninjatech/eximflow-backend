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
uv run python -m app.seed reference   # countries, currencies, ports, HS ... (idempotent)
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

## AI core

- `app/ai/router/`: `ModelRouter`. `tasks.yaml` holds the model prices, the tier defaults and the
  per-task routing. Output is always structured and validated. A failed validation gets one retry,
  then the router falls back to the next model; if nothing works the run ends as `needs_review` or
  `deferred`. Per-tenant budget and rate limits apply. Every call is recorded in `ai_runs` and
  `llm_calls` (ADR 0013, 0015).
- `app/ai/prompts/<task>/<version>.md`: versioned prompts with front matter. Each one's content hash
  is recorded on every run.
- `app/ai/readers/`: quarantined readers for untrusted text and images. They have no tools, wrap
  input in nonce-delimited data blocks and return typed output only (ADR 0016).
- `app/ai/confidence.py`: combines signals into a confidence score, with Platt and isotonic
  calibration and auto-accept thresholds.
- `app/clients/llm|embeddings|budget|llmtrace`: provider adapters with fakes. Without API keys every
  provider is unavailable and runs are deferred. Tests script `FakeLLMProvider` instead.
- `app/db/vectors.py`: `VectorRepository` for tenant-forced hybrid search on Qdrant (ADR 0005,
  0014).

## Integrations, inbox and imports

- `app/clients/composio/`: Gmail, Outlook and WhatsApp Business through Composio (connect links,
  triggers, tool execution) with a fake. Set `COMPOSIO_API_KEY`, `COMPOSIO_WEBHOOK_SECRET` and
  `COMPOSIO_AUTH_CONFIGS`; point the project's webhook subscription at
  `/api/v1/webhooks/composio` (ADR 0035).
- `POST /api/v1/webhooks/composio` and `/webhooks/clerk`: signed (Standard Webhooks / Svix),
  replay-protected by `webhook_events`. Composio events are stored and handed to the `ingest`
  worker queue (`app/workers/ingest.py`), which normalises, stores bodies/attachments, runs the
  deterministic security screen (ADR 0036) and records the message once per provider message id.
- `app/clients/channels/`: the `MessagingSender` the outbox dispatcher calls for `email.send`,
  `whatsapp.send` and `integration.disconnect`. Nothing is sent from request handlers.
- `/api/v1/inbox/*`, `/api/v1/integrations/*`, `/api/v1/imports/*`: Inbox, Integrations and
  Onboarding import screens. Imports map columns deterministically first and use the
  `import_column_mapping` reader for the rest (ADR 0037).
- `uv run python scripts/make_parties_fixture.py` regenerates the synthetic
  `tests/fixtures/parties_2026.xlsx` used by the M1 import acceptance test.

## API contract

`make openapi` writes the OpenAPI 3.1 document the frontend and app repos generate their types from. CI publishes it on every merge to `main`.
