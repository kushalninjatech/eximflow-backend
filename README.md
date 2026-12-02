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
uv run python -m app.seed demo        # synthetic demo workspaces (idempotent, resumable, dev only;
                                      # macOS: prefix DYLD_FALLBACK_LIBRARY_PATH=/opt/homebrew/lib for PDFs;
                                      # `make run/worker/test` set it themselves)
make run         # http://localhost:8000/api/v1/readyz · /docs
make worker      # Celery, all queues (another terminal)
make beat        # RedBeat scheduler (another terminal)
```

### In containers

```bash
make image                                   # docker build: one image, roles api|worker|beat|migrate
docker compose --profile app up -d --build   # stack + migrate + api (:8000) + workers + beat
curl -s localhost:8000/api/v1/readyz
```
`docker/entrypoint.sh` documents the roles; `CELERY_QUEUES` picks a worker's queues. Ports can be
moved with `POSTGRES_PORT`, `REDIS_PORT`, `API_PORT`, ... when several stacks run at once.

## Check

```bash
make check       # ruff + mypy --strict + import boundaries + pytest + the Tally bridge's tests
```

Also: `make migrate-check` (upgrade/downgrade on an empty DB + `alembic check`), `make audit`
(pip-audit), `make secrets` (gitleaks), `make restore-drill` (PITR drill), `make loadtest`
(Locust, see `docs/plans/M12-hardening.md`), `make verify-report` (regenerates
`docs/reference/VERIFY.md`, the owner's list of facts still to check against a primary source,
from `docs/reference/verify_register.yaml`; a test fails when a new note or unverified pack datum
has no entry, ADR 0127).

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

- `app/services/shipments/`: the status-track machines (`tracks.py`: operations, documents,
  money, regulatory and the shipment's status, ADR 0071-0073), risk (`risk.py`), cut-off reminder
  planning (`reminders.py`) and `ShipmentCoordinator`, the only writer of shipment state. It derives
  the tracks from recorded facts after every proposal; everything else sends it typed proposals
  (`proposals.py`, ADR 0002, 0021) or `TracksRefreshRequested` when its own facts change.
- `/api/v1/shipments`: list/board with filters per track and `phase`, `group_by` (phase, any track,
  risk, customer) and per-currency totals, status moves (`POST /{id}/transitions {track, to,
  reason}`) and their history (`/{id}/track-changes`),
  Gantt (`/timeline`), calendar in the tenant's time zone (`/calendar?week=`), map lanes (`/map`),
  the shipment file and its lines, bookings, cut-offs, containers, milestones and tasks.
  `/api/v1/me/view-preferences/{page}`, `/api/v1/view-preferences/{page}/team`,
  `/api/v1/saved-views`.
- Execution (C2, ADRs 0090-0093; handlers in `app/services/shipments/execution.py`): the parties
  block (forwarder, CHA, freight terms, insurance; defaults from the Incoterm), booking
  `/rollover` (history kept, cut-offs and their reminders move) and `/cancel`, containers archived
  (`DELETE`, 409 `has_dependents`) and contents re-allocated within the cargo line, milestone
  `PATCH`/`DELETE` with revisions (ETA history), manual requirements with owner and due date,
  `GET /{id}/summary`, VGM per container (`POST /{id}/containers/{cid}/vgm`, SOLAS method 1/2,
  one VGM document per container through compose), the packing-list builder
  (`GET/PUT /{id}/packing-list`, `POST …/finalize` drafts the PL document), transport documents
  (`/{id}/transport-documents`: draft → approve-draft → issue → release) and per-buyer document
  rules (`/api/v1/parties/{id}/document-requirements`) that reach the buyer's checklists.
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
- **AI switches (ADR 0080).** `AI_ENABLED` and one `AI_<FEATURE>_ENABLED` per feature (smart inbox,
  document reading, document check, document drafting, follow-ups, freight quotes, live tracking,
  collections, Purser, memory, skills, import mapping) set what the deployment allows; a workspace
  turns features off with `PUT /api/v1/ai/features/{key}` (`GET /api/v1/ai/features` shows each
  feature's state and why). With a feature off its manual path keeps working, workers skip the AI
  step, AI-only endpoints answer 409 `ai_feature_disabled`, and the router refuses the feature's
  tasks before any model call.
- **Shadow mode and accuracy (ADR 0212).** Each feature runs `off`, `shadow` or `on`
  (`AI_DEFAULT_MODE` for the deployment, `PUT /api/v1/ai/features/{key}` with `{"mode": …}` for a
  workspace; the stricter wins). In `shadow` seven jobs (document reading, inbox linking and intent,
  follow-ups, payment matching, freight quote reading, buyer updates) run on real events but write
  only `shadow_runs`; nightly `eximflow.shadow.compare` matches each run with what a person did
  (`shadow_matches`) and `eximflow.shadow.rollup` writes `ai_job_metrics_daily`, served by
  `GET /api/v1/ai/accuracy` (rates with Wilson intervals, `app/core/stats.py`) and
  `GET /api/v1/ai/accuracy/{job}/samples`. Shadow rows are kept `SHADOW_RETENTION_DAYS` (180).
  Shadow work records no usage and a `pause` allowance never stops it (it is not billable).
- **AI usage meters and allowances (ADR 0214).** Nine meters (pages read, messages analysed,
  drafts, automatic actions, Purser questions, voice minutes, AI-followed records, external AI
  calls, tracked containers) are counted in `ai_usage_events` inside the transaction that finishes
  the work, once per idempotency key (`app/services/ai_usage_emitters.py`). Allowances per meter
  come from the plan (`uv run python scripts/ai_allowances.py <tenant> <meter> <n|none>`); the
  workspace chooses `pause` (the meter's features stop with reason `allowance_exhausted`, manual
  twins carry on) or `continue` (overage recorded) on `PUT /api/v1/ai/usage/allowances/{meter}`;
  `GET /api/v1/ai/usage` and `/export` show usage (owners and admins). Internal model cost per
  meter, job and tenant: `uv run python scripts/ai_cost_report.py [--prices prices.json]`.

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
## Document reading and Document check

- After rendering, each received document is read by the `ExtractionGraph` (worker queue
  `ai_heavy`, ADR 0046). It identifies the type (title features first, then a decide-tier
  reader), takes text from the PDF text layer or OCR (`app/clients/ocr/`, Tesseract optional,
  ADR 0048), reads every field with a verbatim quote, boxes the quote on the page (never
  invented), validates it, asks a second model family for high-stakes or failed fields, scores it
  and writes it through `write_extracted`. Without a calibrated threshold, every value needs review.
- `POST /documents/{id}/extract` re-runs a reading. `GET /documents/{id}/extraction` shows the run
  with every field's signals. Admins manage thresholds per field type under
  `/extraction/thresholds` (`PUT`/`DELETE` with `If-Match`; `POST .../calibrate` fits them at 99.5%
  precision).
- The `CheckGraph` (ADR 0047) builds the shipment's field matrix and runs the deterministic checks.
  It adds "AI analysis" to name, address and description findings, which explains them and never
  decides them. It drafts BL and booking correction requests into Approvals for the forwarder in
  master data. `POST /shipments/{id}/ai-check` runs it now (deterministic only: `POST /shipments/{id}/check-runs`).
- Evals: `evals/synth` generates the synthetic golden set
  (`uv run python -m evals.synth.generate --out .scratch/golden`), and `evals/suites` score
  extraction and checks. The deterministic variant runs in `make check`;
  `uv run pytest evals -m eval` runs real models (costs money, needs keys).
- Evals v2 (`docs/plans/AG1-evals-v2.md`): trade timelines (`evals/synth/timelines.py`) replayed
  through the desk runtime and graded on end state, pass^k, the 400-case injection corpus, messages
  in ten languages and the AI-off suite run in `make check`. `make evals-nightly` writes
  `evals/results/latest.json`: real-model suites run only with keys for two model families,
  otherwise they are recorded "not run"; `evals/gates.yaml` holds the bars a job must meet before it
  is switched on.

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
## How the modules fit together (ADR 0040–0042)

- **Links are foreign keys** (migration 0020): documents, LCs, checks, conversations and typed
  approval subjects point at real shipments/orders/documents; deletes are RESTRICT or SET NULL,
  never CASCADE. A link to a missing record is a 422.
- **Sending**: `MESSAGING_PROVIDER=composio` sends approved messages through the tenant's connected
  Gmail/Outlook/WhatsApp account (`app/clients/messaging/composio.py` → `app/clients/channels/`),
  with a durable sent-key record (`outbound_sends`) so a retried send never goes out twice.
- **Required documents**: `GET /api/v1/shipments/{id}/requirements` (rule packs → materialised per
  shipment, status from the documents, waivers); a shipment can't move from docs to customs until
  its mandatory documents are approved (`POST /documents/{id}/review`) or waived.
- **Order → shipment**: `POST /api/v1/orders/sales-orders/{id}/shipments`. **Checks**:
  `POST /api/v1/shipments/{id}/check-runs` builds the field matrix from the documents;
  `POST /api/v1/discrepancies/{id}/request-correction` drafts the correction into Approvals.
- **Operations**: `GET /api/v1/operations/summary`; activity items carry a display `line`.
- **Housekeeping beat** (`app/workers/maintenance.py`): monthly partitions, purges of expired
  idempotency keys and old webhook rows, a 15-minute tenant sweep (risk refresh, stuck renders).
  Timers back off and are parked after repeated failures.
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
- The core set also covers the bill of exchange and bank covering letter (ADR 0095), the
  beneficiary certificate (`BC`: what the LC's 46A/47A or the buyer's requirements ask to certify,
  in the credit's words) and the shipment advice (`SHIPPING_ADVICE`), with declarations from the
  exporter's country pack (India: the GST export endorsement). Built-in templates print every word
  from a label catalog (`app/services/compose/catalogs/<language>.yaml`); `language` on generate
  picks it, the buyer's language is the default when available (ADR 0124).
- `GET /api/v1/shipments/{id}/consistency` (DOC-09): invoice, packing list, BL, LC and export
  declaration side by side, field by field, with every mismatch the document check finds and the
  recorded discrepancy to decide; computed live, nothing stored (ADR 0125).
- Follow-ups (ADR 0054): cut-off reminders, required documents nobody has sent and commitments
  found by intake open a chase that climbs reminder -> firmer -> notify owner -> suggest a call,
  picks the contact, channel and language from master data and confirmed memory, respects quiet
  hours in the recipient's zone and drafts through Approvals. `GET /api/v1/follow-ups`,
  `POST /follow-ups/{id}/snooze|stop`.
## Purser, memory and skills

- `/api/v1/purser/*`: the chat assistant. `app/ai/purser/planner.py` runs Claude's tool use through
  `ModelRouter.plan_turn` with a step limit and per-answer budget; tools are typed, tenant-scoped and
  permission-checked (`app/services/purser/toolbox.py`); `query_metrics` is a closed set of
  parameterised queries. Drafts land in Approvals and never send. After untrusted text is read, the
  answer can call no more tools. Answers cite records the tools returned; live frames go out on
  `/api/v1/stream` (ADR 0058, 0059).
- `memory_items`: facts the AI learned, used only after a person confirms them
  (`/api/v1/memory/*`, `/parties/{id}/memory`); hybrid retrieval through the `memories` collection;
  nightly consolidation and learning from repeated corrections (`app/workers/memory_tasks.py`,
  ADR 0060, 0061).
- `/api/v1/skills/*`: versioned procedures for Purser, activated only after their eval suite passes,
  with rollback; `GET /automations/suggestions` lists earned-autonomy suggestions (ADR 0062).

## Integrations, inbox and imports

- `app/clients/composio/`: Gmail, Outlook and WhatsApp Business through Composio (connect links,
  triggers, tool execution, file staging and downloads) with a fake. Set `COMPOSIO_API_KEY`,
  `COMPOSIO_WEBHOOK_SECRET` and `COMPOSIO_AUTH_CONFIGS`; point the project's webhook subscription
  at `/api/v1/webhooks/composio` (ADR 0035). Every tool runs at a pinned toolkit version
  (`COMPOSIO_TOOLKIT_VERSIONS`, defaults gmail/outlook `20261120_00`, whatsapp `20261116_00`;
  "latest" is refused). Before switching a project on, or after changing a pin, run
  `uv run python scripts/composio_smoke.py --schemas-only`, then a dry run and `--send` to your own
  test address with a connected account (ADR 0108).
- `POST /api/v1/webhooks/composio` and `/webhooks/clerk`: signed (Standard Webhooks / Svix),
  replay-protected by `webhook_events`. Composio events are stored and handed to the `ingest`
  worker queue (`app/workers/ingest.py`), which normalises, stores bodies/attachments, runs the
  deterministic security screen (ADR 0036) and records the message once per provider message id.
- `app/clients/channels/`: the `MessagingSender` the outbox dispatcher calls for `email.send`,
  `whatsapp.send` and `integration.disconnect`. Nothing is sent from request handlers. Attached
  documents are read under the tenant, staged with Composio and sent with the message (Gmail up to
  20 MiB together, Outlook up to 3 MiB until larger is verified); Outlook sends every recipient;
  WhatsApp sends template variables, and one file inside the 24-hour window by media id, never by
  a public link (ADR 0108).
- `/api/v1/inbox/*`, `/api/v1/integrations/*`, `/api/v1/imports/*`: Inbox, Integrations and
  the import wizard. Imports (parties, products, contacts) map columns deterministically first and
  use the `import_column_mapping` reader for the rest while it is switched on (ADR 0037, 0080).
  Confirming the mapping checks every row; invalid rows are fixed in place
  (`PATCH /imports/{import_id}/rows/{row_number}`), then `POST /imports/{import_id}/confirm`
  creates the valid ones, idempotently. Templates come from the same field specs the checks use
  (`GET /imports/templates/{kind}`; ADR 0106, 0107).
- Open balances (ADR 0112-0114): the same wizard imports `price_lists`, `open_orders`,
  `open_shipments` (rows are lines grouped by list name, order or shipment number; a group is
  imported whole or not at all), `open_invoices`, `open_realisations` and `open_lcs`, in that
  order after parties and products (rows link to earlier imports by number, exactly). Records are
  created through their modules (an order confirmed by its transitions, a shipment's tracks set
  once by the coordinator's `OpeningBalanceRecorded`, an invoice issued with what was settled
  before, a realisation entry without a payment record, an LC with what was drawn before), keep
  their own numbers unless a workspace series could still issue them, and are listed in
  `imported_records` with an "Imported as an opening balance" entry in their history. Each kind
  needs the permission that creating it by hand needs (finance imports invoices and realisation
  entries; trade roles orders, shipments and LCs).
- `uv run python scripts/make_parties_fixture.py` regenerates the synthetic
  `tests/fixtures/parties_2026.xlsx` used by the M1 import acceptance test.

## Customs, letters of credit and bank (C4, ADRs 0098-0101)

- **Customs broker job** per shipment: `GET/PUT /api/v1/shipments/{id}/customs-job` (broker,
  documents sent, charges; `If-Match: W/"0"` the first time), checklist versions as documents
  (`POST …/customs-job/checklists`, file or an existing document) and
  `POST …/checklists/{version_no}/decision` (approve, or return with corrections).
- **Declarations**: `/api/v1/customs-declarations` (register, create, edit, cancel, events). The
  core is generic; the country pack defines each type's fields, line fields, shapes and events
  (`GET /api/v1/customs-declaration-types`; IN: shipping bill with IGST/LUT and line scheme flags,
  LEO/EGM/OOC). We record what was filed, never file. Filing and clearance move the shipment's
  regulatory track (ADR 0101).
- **Letters of credit**: by hand or from MT700, `PATCH`, `POST …/transitions` (close, cancel,
  expire), clause-by-clause scrutiny, links to sales orders and shipments, utilisation within the
  UCP 600 art. 30 tolerance.
- **Bank submissions**: `/api/v1/bank-submissions` (LC, D/P, D/A, direct), status transitions,
  discrepancies and resolution, acceptance with a maturity timer (`bank_submission.maturity`).
  Lodging the documents releases the documents track.

## Payments, collections, realisation and incentives

- Receivables are `invoices` issued from sales orders (`POST /api/v1/invoices`; number series
  `invoice`, due date from payment terms). Ageing (current, 1-30, 31-60, 61-90, 90+) is computed
  from `outstanding_amount` in the tenant's time zone: `GET /invoices?bucket=&group_by=bucket|customer`
  and `GET /payments/summary` (ADR 0043, 0044).
- Payments come in by hand or bank advice (`POST /payments`) or as statement uploads
  (`POST /payments/statements`, CSV or MT940; re-imported lines are skipped). Matching
  (`app/services/payments/matching.py`, pure, Decimal) suggests allocations with confidence and
  reasons: exact, short by bank charges within the tenant's band, partial, several invoices of one
  buyer, overpayment, other currency at a recorded FX rate (`POST /fx-rates`). A person confirms
  with `POST /payments/{id}/allocate`; auto-apply happens only under the tenant's limit
  (`PUT /payments/settings`, off by default) and only for exact single-invoice matches.
- Collections: timers at due-3/+1/+15/+45 days (`invoice.collection_check`) flag the shipment overdue
  through the coordinator and draft reminders with escalating tone into Approvals
  (`POST /invoices/{id}/reminders` drafts one now). Each buyer's payment pattern ("Usually pays 4
  days late") comes from settled invoices.
- Realisation and incentives come from the tenant's country pack (ADR 0045): IN tracks payment →
  FIRA → e-BRC filed → issued (`GET /realisations`, `POST /realisations/{id}/stages`) and drafts the
  e-BRC data, and checks RoDTEP / drawback / IGST-refund claims (`/incentives`) for blockers; a
  blocker the customs broker must fix becomes a correction request in Approvals. Nothing is ever
  filed automatically; countries without a scheme simply have none.
- Invoice lifecycle and corrections (ADR 0102): `POST /invoices {draft: true}` drafts without a
  number, `PATCH /invoices/{id}` edits the draft, `POST /invoices/{id}/finalize` numbers and locks
  it, `POST /invoices/{id}/transitions {to: cancelled, reason}` cancels; credit and debit notes
  (`/invoices/{id}/notes`, numbered `CN/…`, `DN/…`) move what is owed exactly. A wrong match is
  undone with `DELETE /payments/{id}/allocations/{allocation_id}` (kept as reversed). FX rates are
  corrected or archived (`PATCH/DELETE /fx-rates/{id}`) only while no match used them.
- `GET /payments/ageing?group_by=buyer&currency=` gives the buckets per currency and in the base
  currency at the listed rates (ADR 0103); `GET /reminders` lists due and overdue invoices with
  their reminders.
- India post-shipment (ADR 0104, 0105): IRMs (`/irms`) are mapped to invoices and shipping bills;
  `POST /ebrcs/import` reads DGFT e-BRC data (JSON, CSV, XLSX) and completes the matching
  realisation records; `GET /country-packs/{code}` shows each pack's effective-dated parameters
  (RBI realisation periods) and `PUT /workspace/country-packs` enables destination packs. A
  realising shipment closes only once every e-BRC and incentive credit is recorded.
- Advances against orders (ADR 0121): `POST /payments {…, sales_order_id[, proforma_invoice_id]}`
  (or `POST /payments/{id}/advances` for part of a receipt) holds money for an order and settles
  the proforma it answers; `POST /advances/{id}/apply` applies it to the order's commercial
  invoices (partial, many-to-many, any currency at a recorded rate), each application undoable
  (`DELETE /advances/{id}/applications/{aid}`), `POST /advances/{id}/release` gives it back with a
  reason. `GET /orders/sales-orders/{id}/money` shows the order's advances and what is owed; the
  ageing report adds advances held and the net; `GET /parties/{id}/statement` is the buyer's
  statement of account per currency.
- Realised FX (ADR 0123): an invoice in another currency keeps the rate it was booked at; each
  allocation's gain or loss (receipt in base − booked in base, none on applied advances) shows on
  the invoice and the receipt, and `GET /payments/realised-fx` sums it by month, buyer, shipment,
  invoice or receipt with every rate listed.
- Payments out (ADR 0122): `/outgoing-payments` records supplier advances and payments
  (drafted → recorded → cancelled with a reason; numbered `OP/…`; linked to a purchase order and
  capped by it). EximFlow never pays; what we pay is a cost, so other roles get 403 `costs_hidden`.
- `GET /dashboards/owner?period=month|quarter|year` (ADR 0123): order book, cash received and
  expected, overdue by bucket, proceeds deadlines from the pack, shipments at risk, approvals and
  ranked alerts with links, in the base currency at the listed rates.
- Amounts need `finance:read`; ops and viewers see statuses, ageing and steps with null amounts.
  Writes need `finance:write`.
- Bank advice emails (ADR 0063): `POST /api/v1/inbox/messages/{id}/suggest-payment` reads the email
  with a quarantined reader and returns the `POST /payments` body (`source = advice_email`) with
  candidate invoices and evidence. Nothing is recorded, and payments from an advice are never
  auto-applied. The Operations summary's receivables block comes from this module.
## Tally sync (C7, ADRs 0115-0118)

Tally Prime runs on the customer's Windows PC with its XML server on port 9000 and is never on the
internet, so EximFlow never calls it: a small Windows service, the **Tally bridge**
(`connectors/tally-bridge/`, its own package, README and tests; `app/` never imports it), polls
the API over HTTPS and talks XML to Tally locally.

- **Keys** (ADR 0115): `POST /integrations/tally/bridge-keys` shows a key `eftb_<id>.<secret>`
  once (only its SHA-256 is stored); `…/{id}/rotate` issues a new one while the old keeps working
  for `overlap_hours`; `…/{id}/revoke` stops it at once. Bridge routes (`/bridge/tally/register`,
  `GET /bridge/tally/jobs`, `POST /bridge/tally/jobs/{id}/result`) accept only bridge keys, which
  work nowhere else; the key's workspace is found through a SECURITY DEFINER lookup.
- **Queue** (ADR 0116): money and party events schedule a `tally.reconcile` timer while sync is on;
  the worker turns the record into idempotent `tally_sync_items` (customer ledger, sales voucher,
  credit/debit note voucher, receipt per allocation, cancellation of something already in Tally).
  The bridge leases them (payloads built then from the current records and mapping), posts them,
  and reports per item: succeeded, failed with a readable message ("Tally has no ledger named …"),
  retried with backoff when Tally was unreachable, or "needs attention" when the outcome is
  unknown (a person checks Tally, then retries or confirms it is there). Nothing is posted twice:
  the bridge keeps a write-ahead job log.
- **Vouchers** (ADR 0117): base currency, exact `Decimal`, a foreign invoice booked at one recorded
  rate reused by its notes and receipts, forex gain/loss and bank charges on receipts, bill-wise
  `New Ref`/`Agst Ref` to the invoice number, the tax part of notes to the ledger the pack names
  (IN: GST). A missing ledger or rate is never guessed: the entry waits with what to add.
- **Screen TLY-01**: `GET /integrations/tally` (bridge last seen, companies, counts, missing
  mappings), `GET/PUT /integrations/tally/mappings` (If-Match; with the names Tally exported),
  `GET /integrations/tally/sync-log`, `POST …/sync-log/{id}/retry`, `POST …/masters/refresh`.
  Reading needs `finance:read`; the mapping `finance:write`; keys `integrations:manage`.
- What still needs a real Tally Prime (encoding, a few tags, error wording, export shapes,
  forex vouchers) is listed in ADR 0118 and the bridge README; `make bridge-test` runs the
  bridge's own lint, types and tests (part of `make check`).

## Smart inbox and Orders AI analysis

- After the ingest task stores a message it enqueues `eximflow.intake.run` (`ai_fast` queue,
  `app/workers/intake.py`): the IntakeGraph (`app/services/intake_graph.py`, ADR 0049) detects the
  language (translating via a reader only when needed, keeping the original), adds intake risk
  flags (prompt injection, credential phishing; every one holds the thread), links the thread to
  a shipment or sales order by scored candidates (ADR 0050), classifies the intent with quoted
  evidence, files attachments as documents, records promises with a check timer, creates a
  requirement for new RFQs, and writes the Inbox card. Suggested actions are approvals, never
  sends.
- `GET /api/v1/inbox/threads/{id}/analysis`, `POST /api/v1/inbox/threads/{id}/draft-reply`,
  `POST /api/v1/orders/requirements/{id}/analyse`, `GET /api/v1/orders/requirements/{id}/analysis`
  (ADR 0051: field-by-field extraction with evidence, catalogue match, rule-pack documents,
  credit and term deviations, clarifying question and quotation drafts in Approvals).
- Products are indexed in the `products` vector collection by a `products.index` timer scheduled
  with every product write.
- Golden set: `evals/synth/messages` (synthetic threads incl. Hinglish, Arabic, voice notes,
  forwarded chains, phishing, look-alikes, injection). The scripted variant runs in the normal
  suite (`tests/integration/intake/test_eval_scripted.py`); the live one with
  `uv run pytest evals/suites/intake -m eval` (needs `LLM_PROVIDER_MODE=live` and keys).
## Live tracking, freight quotes and exception plans

- `app/clients/tracking/`: the `TrackingProvider` port, normalising everything to DCSA Track &
  Trace codes. Terminal49 (`TERMINAL49_API_KEY`, `TERMINAL49_WEBHOOK_SECRET`; webhooks to
  `/api/v1/webhooks/tracking/terminal49`), a DCSA Track & Trace skeleton for carriers that publish
  it (`DCSA_TNT_BASE_URL`), and a fake (ADR 0055).
- `POST /api/v1/shipments/{id}/tracking/subscriptions` records what to track; the worker
  (`eximflow.tracking.poll_scan` on beat, then one `poll_tenant` per tenant) registers it with
  the provider, polls when webhooks go quiet, and stops it after `DELETE`. Webhooks are signed and
  replay-protected; events are unique per provider event id.
- `GET /api/v1/shipments/{id}/tracking`: subscriptions, events, vessel positions, free time at
  destination. Events become milestones (from which the coordinator derives the operations
  track, through its guards), ETA/vessel updates, alert tasks and buyer-update drafts in Approvals; free-time alerts are
  timers at T-48 h / T-24 h / expiry (ADR 0056). The shipments map shows the latest position and
  event.
- `POST /api/v1/shipments/{id}/exceptions/plan` proposes 2-3 recovery options with cost, delay
  and buyer impact; `.../exceptions/{id}/choose` turns the chosen one into drafts, tasks and
  follow-up timers (ADR 0057). Tracking opens a plan by itself for rolled containers.
- `/api/v1/freight-quotes`: quotes with landed cost (Decimal, per line rounding), rate requests
  and booking requests as Approvals drafts, AI reading of replies (`freight_quote_extraction`,
  evidence-checked, always reviewed), and `POST /freight-quotes/compare` with the recommendation
  and its reasons. Quotes are costs: viewers can't read them (ADR 0025).
- `POST /api/v1/freight-quotes/{id}/select` proposes choosing a quote (a money decision in
  Approvals); once approved, the outbox handler marks it chosen and drafts the booking request to
  the provider (ADR 0063).

## Demo workspaces and walkthrough (ADR 0064)

`uv run python -m app.seed demo` creates **Meridian Exports** (Mumbai/Mundra, India pack, fiscal
year from April) as the UI prototype shows it — users per role, parties and carriers, DG products,
shipments EXP-0384…0425 across every phase and lane (EXP-0384 closed after payment, e-BRC and
RoDTEP credit), RFQ-0229…, QT-26-114 → PI/26-27/088,
INV/26-27/03xx with ageing and payments, the EXP-0409 BL draft with its HS-code and consignee
mismatches, inbox threads including a held lookalike-domain bank-change email, approvals in every
tab, memory and tracking — plus **Nordhafen Handel GmbH**, a small EU importer. Everything is
synthetic and goes through the real API and workflows with a scripted fake model; running it again
changes nothing. Sign in locally with `Bearer fake:org_demo_meridian:demo_owner` (or `demo_admin`,
`demo_ops`, `demo_finance`, `demo_viewer`).

`uv run python scripts/demo_walkthrough.py` walks the prototype's screens through the API and
prints a transcript (in-process; `--base-url http://localhost:8000` against a running dev server,
AI steps skipped).

## Workspace setup: tax ids, onboarding, two-factor, screening (ADRs 0119–0120)

- Party tax ids carry a status from the party's country pack (`verified`, `format_checked`,
  `unverified`, `invalid`); invalid ones are refused with field errors, old ones are flagged by
  `uv run python scripts/recheck_tax_ids.py` (run after a pack's tax-id rules change) and listed
  with `GET /api/v1/parties?tax_id_status=invalid`.
- `GET /api/v1/onboarding` computes each wizard step from the workspace's records;
  `POST /api/v1/onboarding/steps/{step}/complete|skip`.
- `PUT /api/v1/workspace/security {"require_two_factor": true}` makes every request need a second
  factor (Clerk's `fva` claim; fake tokens `fake:<org>:<subject>:mfa`). SSO is Clerk configuration
  (`docs/runbooks/sso-and-two-factor.md`).
- Sign-up screening refuses workspaces in restricted jurisdictions (dated list in
  `app/packs/_global/sanctions.py`) and flags others for review (`docs/runbooks/sanctions-review.md`).
- **End-to-end suites**: `POST /api/v1/dev/workspaces {"seed": "empty"|"demo"}` (development and
  test with `AUTH_PROVIDER=fake` only; 404 elsewhere) returns a fresh workspace and a token per role.

## Products and pricing (ADR 0082–0084)

- Product master: customs description, technical name, CAS no. (check digit), grade, images as
  files on the product, `group_by` board, `POST /products/{id}/duplicate` (variant lineage).
- `GET/PUT /products/{id}/classifications/{country}`: export/import tariff codes validated by that
  country's pack, with the pack's export policy and incentive rates as of `?date=`
  (`app/packs/tariff.py`, India data in `app/packs/in_/tariff.py`).
- `GET/PUT /products/{id}/units` (UN/ECE Rec 20, SI factors fixed) and `/products/{id}/packings`
  (weights, CBM, pallet and container fill). The packing-list builder calls
  `ProductCatalogService.plan_packing` / `app/services/packing_math.plan_packing`.
- `GET /products/{id}/price-history`; `GET /reference/tariff/{country}?q=` (a verified ITC-HS sample;
  see `docs/reference/DATA_SOURCES.md`).
- Price lists (`/price-lists`): grid save with quantity breaks, bulk change with preview, clone into
  another currency, and `GET /price-lists/lookup` (buyer list > country list > general; validity,
  MOQ, breaks, units; explains every candidate).

## Product quality (P1, ADRs 0133–0135)

- Specifications per grade (`/products/{id}/specs`): versions with effective dates, draft → in
  force → superseded (frozen once in force). Pass/fail is pure and deterministic
  (`app/services/quality/evaluation.py`: results as ranges, detection limits, inclusive/exclusive
  limits, rounding rule, exact unit conversion in `measures.py`).
- Certificates and SDS (`/products/{id}/certificates`): status per type, expiry reminders on
  timers (`product_certificate.expiry`), and valid certificates count on shipment checklists that
  ask for them (Halal, GMP, REACH, SDS...).
- Approved suppliers (`/products/{id}/suppliers`): approval, one preferred, last price hidden
  without cost visibility (a newer purchase order wins), lead time, MOQ.
- Quality checks (`/inspections`): against a spec version, linked to a PO line, a shipment line and
  a lot / goods-receipt reference; the certificate of analysis is generated with
  `POST /documents/generate {type: COA, inspection_id}`; a supplier's CoA is read by AI with
  `POST /inspections/{id}/read-coa` (Document reading switch; results wait for a person) or typed
  by hand.

## Record framework: files, tasks, comments, history, notifications, exports, search (ADR 0074–0076)

Every record page gets the same sub-resources, addressed by `subject_type` + `subject_id`
(`app/core/subjects.py`: party, product, requirement, quotation, sales/purchase order, shipment,
document, letter of credit, invoice, payment, conversation, task). Access is the role's permission
for that kind of record, then existence in the workspace (404), then "not archived" for writes (409),
then the `If-Match` version (412).

- Files `GET/POST /files` (list, upload), `POST /file-links`, `PATCH/DELETE /file-links/{id}`
  (attach an existing document, relabel, remove).
- Tasks `GET/POST /tasks`, `GET/PATCH/DELETE /tasks/{id}`, `POST /tasks/{id}/checklist-items`,
  `PATCH/DELETE /tasks/{id}/checklist-items/{item_id}`, `POST /tasks/{id}/restore`. A shipment's
  tasks are `GET /tasks?subject_type=shipment&subject_id=…` (the former `/shipments/{id}/tasks`
  routes are gone, ADR 0081); they are still written through the shipment coordinator.
- Comments with @mentions and edit history `GET/POST /comments`, `PATCH/DELETE /comments/{id}`,
  `GET /comments/{id}/revisions`; interactions `GET/POST /interactions`; history
  `GET /audit?subject_type=&subject_id=` with field-level `diffs`.
- Notifications are produced from domain events by a rules table in the same transaction, pushed
  live on `/stream` to the recipient only, emailed through the outbox (`MAILER_PROVIDER`; the
  dispatcher re-checks at send time that the recipient is still an active member with that
  address), with a daily digest: `GET /notifications`, `POST /notifications/{id}/read`, `POST /notifications/read-all`,
  `GET/PUT /me/notification-preferences`.
- Exports `POST /exports` (CSV/XLSX, background job, `EXPORT_MAX_ROWS`), `GET /exports/{id}` (signed
  link), `GET /exports`, `GET /exports/resources`.
- `GET /lookup?ref=` opens a record by its number; `GET /search?q=&types=` ranks matches (pg_trgm).
- Records are archived, not deleted: `DELETE` archives and returns 409 listing the open work that
  still uses the record; an archived record stays readable by id and refuses writes (409) until
  `POST …/restore`; lists hide it unless `?include_archived=true` (owners/admins).

## Sales: pipeline, costing, versions, amendments (C1, ADRs 0086–0089)

- `GET /orders/pipeline`: enquiries, quotations and orders by stage, per currency and in the base
  currency with the recorded FX rate used.
- Costing: `POST /costing/calculate` (stateless Incoterms 2020 ladder EXW→DDP, reverse from a
  target price, FX, export incentives from the country pack; `app/services/costing.py` is pure
  Decimal) and `GET/PUT /orders/quotations/{id}/cost-sheet` (stored per quotation, `If-Match`,
  optional "apply" onto a draft). Cost data: `trade:write` or `finance:read` only.
- Quotations: `GET …/versions`, `POST …/revise {reason, response_id}`, `POST …/margin-approval
  {decision, note}` (a margin below the floor can't be sent or accepted until an approver within
  their approval limit approves), `POST …/responses` (buyer's answer per line).
- Sales orders: `POST …/amend {reason, changes}` + `GET …/versions` (field-level diffs),
  `POST …/lines/{line_id}/cancel {qty?, reason}` (cancel or short-close), `GET …/fulfilment`,
  `GET …/requirements` (rule packs). `issue-proforma` also drafts the PI document; quotations and
  supplier POs are documents too (`POST /documents/generate {type: QUOTATION | SUPPLIER_PO}`).
- `DELETE` archives drafts of requirements, quotations, sales and purchase orders; anything further
  along is cancelled through its transitions (409 `not_a_draft`).

## Sanctions and denied-party screening (G1, ADRs 0234–0235)

- **Lists** (`app/clients/screening_lists/`): US Consolidated Screening List, UK Sanctions List,
  EU Financial Sanctions Files, Canada SEMA, Australia DFAT (on by default), UN Security Council
  and Swiss SECO (built, off until their publishers confirm commercial reuse). `SCREENING_LISTS`
  picks them; the EU list needs `SCREENING_EU_FSF_TOKEN`. Beat refreshes them every six hours
  (`eximflow.screening.refresh_lists`); unchanged content is the same version, new content
  supersedes it and every workspace re-screens through a `screening.rescreen` timer.
- **Matching** (`app/services/screening/`): deterministic — transliteration, legal forms,
  word order, Jaro-Winkler with consonant skeletons, thresholds. No model.
- **Screening** on party create/rename/restore (event hook), after a list update, by hand
  (`POST /parties/{id}/screenings`); every result names its list and version (`GET /screenings`).
- **Holds**: confirming a sales order, finalising a document or an invoice answers 409
  `screening_unresolved` while a match is undecided or confirmed. An owner or finance person
  clears a false positive with a reason; a confirmed match holds until an owner authorises the
  trade with its licence or legal basis (`POST /screening-matches/{id}/decide`, ADR 0234 §5). A
  screening a hold makes on the spot is kept although the request is refused. Nothing is rejected
  or reported automatically. The list tables are written only by the ingestion job, as the
  `eximflow_screening_lists` role (provisioned in `infra/postgres/init.sql`).
- Sign-up screening reuses `NameScreener.on(session).screen_names([...])` (no tenant, nothing
  stored).

## Sell extras: buyer POs, samples, LC terms sheets, pack refund rates (P1, ADRs 0136–0138)

- **Buyer PO vs quotation**: `/api/v1/orders/sales-orders/{id}/buyer-pos` — the buyer's PO typed
  by hand, or read by AI from the PO document on the order (`…/extract`, Document reading; every
  value with quote, page and box). Compared deterministically with the accepted quotation;
  blocking/warning differences need a decision (`…/{id}/decisions`), and confirming the order
  waits for them.
- **Samples**: `/api/v1/samples` — request, prepare, dispatch (courier, tracking number;
  `sample.feedback_due` reminder adds a task), buyer feedback, convert to a draft quotation; cost
  visible to cost roles only.
- **LC terms sheet**: `/api/v1/orders/sales-orders/{id}/lc-terms-sheets` — the LC terms we can
  comply with (order, rule packs, UCP 600 defaults; source per clause), generated as an `LC_TERMS`
  document; the LC that arrives is compared with it and deviations are flagged in its scrutiny
  (`GET /letters-of-credit/{id}/terms-sheet-comparison`).
- **Pack refund rates in costing**: cost-sheet incentives with `source: pack` take each line's
  rate from the country pack (code, date, destination); unverified rates are shown but applied
  only with `confirm_unverified` (`GET /orders/quotations/{id}/incentive-rates` previews them).

## Buying and stock (P1, ADRs 0139–0141)

- Import purchase orders share the PO model (`trade_direction: import`): origin (the supplier's
  country by default) and destination (the workspace's), ports, mode, a manual expected-duty
  estimate (a cost, hidden like PO prices); an Incoterm with its place before issuing.
  `GET /orders/purchase-orders/{id}/requirements` lists what the destination's rule packs
  require (licences, permits, documents) and its import declarations.
- Goods receipts (`/goods-receipts`, `POST …/{id}/reverse {reason}`): received = accepted +
  rejected per PO line, in any unit that converts exactly (`quantity_not_exact` otherwise), into a
  warehouse location or straight into a shipment container; PO lines keep received/accepted/
  rejected and the PO its `receipt_status`.
- Lots (`/lots`, opening stock by hand) in the product's unit, with a movement ledger
  (`POST /lots/{id}/movements`: issue, adjust, write off), allocations to sales-order or shipment
  lines (`POST/DELETE /lots/{id}/allocations`), `GET /stock?group_by=product|location|lot`,
  `GET /stock/fefo-suggestion`, and `lot.expiry` timers that raise a task on the lot.
- Supplier bills (`/vendor-bills`, `/match`, `/transitions`): 2-way or 3-way matching within the
  tolerances of `GET/PUT /settings/purchasing`; a mismatch is approved only with a reason. Bills are
  costs: 403 `costs_hidden` for roles that may not see them; writes need `finance:write`.

## Reports (C7, ADRs 0109–0111)

- `GET /reports`: the catalogue for the caller — each report's columns (type, currency or unit
  column, sortable, summable, `restricted` when it needs cost or amount rights), filters, group-by
  options and default sort. Labels follow the workspace's country pack (India: shipping bill,
  port code, FOB value, e-BRC, RoDTEP); a report the pack has no use for isn't listed.
- `GET /reports/{key}?filters={JSON}&group_by=&sort=[-]col&cursor=&limit=` for `order-book`,
  `shipment-register`, `pending-documents`, `receivables-ageing`, `realisation-pending`,
  `incentives-pending`, `export-register`: rows (cells typed; times in the workspace's zone;
  `links` to the records), subtotals of the groups on the page, totals per currency/unit, base
  currency at the listed report rates (`missing_rates` named, never a partial total; every
  total rounded once from exact values, equal to `/payments/ageing` to the minor unit), keyset
  cursor bound to the query. One SQL engine (`app/repositories/reports/`), one source per report.
- Who sees what: cost columns need `can_see_costs`, receivable amounts `finance:read`; hidden
  columns are absent from JSON, sorting, filters, grouping and files.
- Export: `POST /exports {report, filters, group_by, sort, columns?, format: xlsx|csv|pdf}` → the
  export job (typed XLSX with subtotals and an About sheet, CSV rows, PDF through the document
  renderer; PDF ≤ 2,000 rows), `GET /exports/{id}` for the signed link.
- Saved views: `/saved-views` and `/me/view-preferences/report:<key>`; filters and grouping are
  checked against the catalogue (team views as every member sees the report).

## API contract

`make openapi` writes the OpenAPI 3.1 document the frontend and app repos generate their types from. CI publishes it on every merge to `main`.

Conventions (ADR 0065, `app/api/openapi.py`): `operationId` is the endpoint function's name
(`list_shipments`, unique across the API), every operation has a summary and one tag, every error
is `application/problem+json` with the `Problem` schema (statuses derived from each endpoint's
dependencies, plus `default`), non-JSON bodies (HTML previews, Word/Excel exports, the SSE stream)
have string schemas, and the export is byte-stable (sorted keys; `tests/api/test_openapi.py`).

Paths follow one scheme (ADR 0081): sales routes under `/orders/…`, plural kebab-case collections,
`{<resource>_id}` parameters, actions as `POST …/{id}/<verb>`. Every route the product's API plan
maps carries `x-screens` (its screen ids). `make api-coverage` rewrites the statuses and totals of
`docs/product/API_PLAN.md` from the live routes; CI (`make api-coverage-check`) fails when the plan
claims a route that doesn't exist.

## Custom roles, API keys and webhooks (P1, ADRs 0145-0147)

- **One field policy.** `app/core/access_policy.py`: a caller's `AccessPolicy` (permissions plus
  hidden fields) and `field_visible(policy, class, resource)` decide every cost, margin, supplier
  and bank-detail field, everywhere (reads, boards, history, exports, search, documents, message
  attachments, Purser, webhook payloads). Custom roles (`/roles`, assigned with
  `PATCH /workspace/members/{id} {custom_role_id}`) can only hide more than their permissions do.
- **Public API.** Workspace API keys (`/api-keys`, `Authorization: Bearer efk_…`) act for one
  member, limited to their scopes, on the operations flagged `x-public` (`app/core/public_api.py`);
  `make openapi-public` writes `openapi.public.json` with just those.
- **Webhooks.** `/webhook-subscriptions`: domain events become signed deliveries (Standard
  Webhooks headers) through the outbox, with a delivery log, redelivery, test events and automatic
  disabling after repeated failures. Receivers verify like `verify_delivery` in
  `app/core/webhook_delivery.py`.

## Production hardening (M12)

- Security baseline (headers, body limits, JSON-only bodies, CORS per environment, rate limits,
  log redaction): ADR 0066; OWASP ASVS L2 checklist: `docs/security/ASVS-L2.md`.
- Bank details are encrypted at rest (envelope encryption, `FIELD_ENCRYPTION_*`): ADR 0067.
- Workspace export and deletion (owner only, statutory retention per country pack):
  `POST /api/v1/workspace/exports`, `POST|GET|DELETE /api/v1/workspace/deletion-request`,
  ADR 0068 (paths: ADR 0077 amendment).
- Metrics (OTel) and runbooks: `app/core/metrics.py`, `docs/runbooks/`.
- Deployment (proposed): ADR 0069, `deploy/`; Langfuse self-hosting (proposed): ADR 0070.
