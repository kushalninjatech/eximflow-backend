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
  rules/          pure rule engines: required documents from rule packs, cross-document checks,
                  SWIFT MT700/MT707 parsing; starter packs and check rules as YAML (ADR 0032-0034)
alembic/          migrations (owner role)
tests/            mirrors app/; tests/integration/ needs Docker
scripts/          export_openapi.py, gen_reference_tables.py, …
```

## Shipments

- `app/services/shipments/`: the stage machine (`state.py`, ADR 0020), risk (`risk.py`), cut-off
  reminder planning (`reminders.py`) and `ShipmentCoordinator`, the only writer of shipment state.
  Everything else sends it typed proposals (`proposals.py`, ADR 0002, 0021).
- `/api/v1/shipments`: list/board with `group_by` (stage, risk, customer) and per-currency totals,
  Gantt (`/timeline`), calendar in the tenant's time zone (`/calendar?week=`), map lanes (`/map`),
  the shipment file and its lines, bookings, cut-offs, containers, milestones and tasks.
  `/api/v1/me/view-preferences/{page}`, `/api/v1/view-preferences/{page}/team`,
  `/api/v1/saved-views`.
- Timers: beat runs `eximflow.timers.scan` every 30 s; per-tenant `eximflow.timers.fire_due`
  claims due timers and runs the handler for their kind (`app/services/timer_handlers.py`,
  ADR 0022). Cut-off reminders fire at T-48/24/6 h.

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

## Documents

- `POST /api/v1/documents` (multipart) stores a file once per tenant by SHA-256, versions it per
  shipment/order and type, and queues page rendering on the `ingest` queue (ADR 0030). Run a worker
  (`make worker`) for pages to appear.
- `app/clients/rendering/`: PDF pages to PNG plus text-layer word boxes with pypdfium2 (PyMuPDF is
  AGPL, ADR 0029); `app/clients/scanning/`: the virus-scan hook (`VIRUS_SCANNER=none` by default).
- `document_types` and `canonical_fields` are global registries seeded by migration 0013;
  `app/core/field_normalizers.py` normalises values, `app/core/evidence.py` boxes quotes on the page
  and never guesses (ADR 0031).
- Document review: `GET /documents/{id}/fields` (grouped, with evidence and confidence),
  `PATCH /documents/{id}/fields/{key}` and `POST .../confirm` with `If-Match`; every review writes a
  `field_corrections` row and an audit entry.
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
## Document drafting and follow-ups

- `POST /api/v1/documents/generate {type, shipment_id|sales_order_id, template_id?}` drafts a PI,
  CI, PL, SI, VGM declaration, CoO application data, DG declaration data, insurance declaration or
  LC presentation cover letter from master data only: sandboxed Jinja2 (autoescape on) -> HTML ->
  PDF with WeasyPrint (ADR 0052). Every shared field is read back from the HTML and must equal
  master data byte for byte, the document check runs on the shipment's field matrix, and the
  document is proposed as "finalize document"; a blocking discrepancy blocks that approval
  (ADR 0053). `POST .../generate/preview` returns the HTML without side effects;
  `/api/v1/generated-documents/{id}/html|export?format=docx|xlsx`.
- WeasyPrint needs Pango >= 1.44 on the host (Debian: `libpango-1.0-0 libpangoft2-1.0-0
  libharfbuzz-subset0`; macOS/Homebrew: `brew install pango` and start the process with
  `DYLD_FALLBACK_LIBRARY_PATH=/opt/homebrew/lib`). `PDF_RENDERER=html` (development/test) stores
  HTML drafts instead.
- `/api/v1/document-templates` (admins): workspace templates with letterhead and logo; built-in
  defaults at `/document-templates/builtin`. Templates are test-rendered before they are saved.
- Follow-ups (ADR 0054): cut-off reminders, required documents nobody has sent and commitments
  found by intake open a chase that climbs reminder -> firmer -> notify owner -> suggest a call,
  picks the contact, channel and language from master data and confirmed memory, respects quiet
  hours in the recipient's zone and drafts through Approvals. `GET /api/v1/follow-ups`,
  `POST /follow-ups/{id}/snooze|stop`.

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
