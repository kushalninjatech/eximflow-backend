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
  packs/          country packs (ADR 0003)
alembic/          migrations (owner role)
tests/            mirrors app/; tests/integration/ needs Docker
scripts/          export_openapi.py, …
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

## Approvals, outbox and live stream

- `ApprovalService.propose(...)` (`app/services/approval_service.py`) is how every automation asks to
  act. Recipients are party/contact ids from master data; the outbound content scanner
  (`app/core/outbound_scanner.py`) and the pure router (`app/core/autonomy.py`) decide between a
  pending approval and an automatic action with a 30 s undo window. Money movement, bank-detail
  changes, government filings, LC amendments, buyer commitments, deletions and first contacts are
  never automatic (ADR 0026).
- `OutboxDispatcher` (`app/services/outbox_dispatcher.py`, Celery beat every 5 s) claims items with
  `SKIP LOCKED` and a lease, re-checks recipients and content, applies quiet hours and per-recipient
  rate limits, and sends through `app/clients/messaging` keyed by the outbox idempotency key, so a
  killed worker never sends twice (ADR 0027).
- `GET /api/v1/stream` is the SSE feed of domain events (published after commit through
  `app/clients/stream`), with heartbeats and `Last-Event-ID` resume (ADR 0028).

## API contract

`make openapi` writes the OpenAPI 3.1 document the frontend and app repos generate their types from. CI publishes it on every merge to `main`.
