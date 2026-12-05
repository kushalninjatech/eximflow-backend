# EximFlow — build brief for the backend and AI system

> Paste this into Claude Code from the repo root, or tell it: "Read CLAUDE.md and docs/BUILD_PROMPT.md, then start milestone M0."
> Work through the milestones in §16 in order. Each one has acceptance criteria; don't start the next until they pass.

> **Amendments (2026-12-03) — historical brief; these supersede the text below**
>
> - **Exports first, imports later** is superseded: both directions from day one on one model (`trade_direction`); see [ADR 0003](adr/0003-global-scope-country-packs-and-cells.md) and [GLOBAL_PLAN](product/GLOBAL_PLAN.md).
> - **India region by default (ap-south-1)** is superseded: regional cells are parked and a per-tenant region comes later; see ADR 0003 and [ADR 0250](adr/0250-owner-decisions-2026-12.md).
> - **Milestone order (M0, M1, ...)** is superseded by epics and tickets (`#2` to `#15`); see [BUILD_PLAN](product/BUILD_PLAN.md), [TICKET_STANDARD](agents/TICKET_STANDARD.md) and [HANDOFF](HANDOFF.md).

---

## Amendments (2026-12-01) — these override the text below

1. **Scope is global** (ADR 0003): importers and exporters in any country. India-specific items in this brief (shipping bill/LEO, e-BRC, FIRA, RoDTEP, drawback, IGST refund, GSTIN/IEC/PAN, ITC-HS, April–March FY, ap-south-1) move into the `IN` country pack. The core uses generic concepts. Read "India" below as "the India pack" and "exports" as "exports first, imports on the same model".
2. **No long-lived `ShipmentGraph`** (ADR 0002): §6.2 and §8.4 are implemented by `ShipmentCoordinator` (code + row lock). Approvals end workflow runs instead of pausing them (§8 intro, §10).
3. **Every external service behind a port with a fake** (ADR 0004). Auth is Clerk behind `AuthProvider`.
4. **Database conventions** (ADR 0006): no Postgres enums, forced RLS, monthly partitions for large append-only tables.
4b. **Code layout** (ADR 0008) follows apollo-backend and replaces §3.2's `src/eximflow/` tree: `app/{api,services,repositories,models,schemas,clients,core,db,workers,ai,packs}`, `alembic/`, API under `/api/v1`. §3.2's `ai/*` sub-tree lives under `app/ai/`; `integrations/` is `app/clients/`; `outbox/`, `timers/`, `docs_gen/` become services + repositories + workers.
5. **Milestone order** (replaces §16 order; acceptance criteria per milestone unchanged unless noted):

| New | Content | Was |
|---|---|---|
| M0 | Foundations + ports skeleton + cell-aware config | M0 |
| M1 | Tenancy, Clerk auth, RBAC, master data, reference data, country-pack framework (`_global`, `IN`), **all deterministic validators** (§9.2), numbering, audit, import with AI column mapping. Built as: foundation + Parties reference module by hand, then other CRUD modules by parallel agents in worktrees | M1 + §9.2 |
| M2 | Shipments, coordinator, state machine, risk, bookings, cut-offs, rule-pack engine, required documents, tasks, timers, list/board/timeline/calendar/map APIs, view preferences | M4 |
| M3 | Approvals, outbox, autonomy policies, `ComposeGraph` templates (PI, CI, PL, SI, VGM), `FollowUpGraph` | M5 |
| M4 | Document reading via upload: storage, OCR port, page rendering, canonical fields, `ExtractionGraph`, evidence, second opinion, calibration, Document review API | M3 |
| M5 | Document check: check rules, LC rules, fuzzy matching, discrepancies, correction drafts. **First end-to-end demo: upload BL draft → mismatches → correction request → approve → sent** | M6 |
| M6 | Inbox intake: Composio email/WhatsApp, webhooks, `IntakeGraph` | M2 |
| M7–M12 | Purser, Orders, Tracking & freight, Payments & realisation, Memory & learning, Hardening | unchanged |
| P1… | Country packs after `IN`: `AE`, `EU`, `US`, `CA`, `MX`, `CN`/`VN`/`ID`/`TH`/`BD`/`KR`/`JP`, `ZA`/`KE`/`NG`/`EG`/`MA`; can run in parallel with M6+ | new |

6. **Every AI action has a manual twin** (CORE_PRODUCT_CHECKLIST §8 D7, ADR 0080; CLAUDE.md hard rule 12). The AI layer stays built but every AI feature can be switched off, by the deployment (`AI_ENABLED`, `AI_<FEATURE>_ENABLED`) or by the workspace (`GET/PUT /ai/features`). With a feature off its manual path keeps working, no model is called and no automation proposes. This replaces D6 ("pause the AI milestones"): phases C0–C7 are accepted with AI switched off.
7. **One API path scheme** (ADR 0081): sales routes under `/orders/…`, plural kebab-case collections, `{<resource>_id}` parameters, actions as `POST …/{id}/<verb>`; `docs/product/API_PLAN.md` statuses are kept current by `make api-coverage`.

---

## 0. Your role and how to work

You are the founding backend and AI engineer for EximFlow. You will build the production backend (API, data, background jobs, integrations) and the AI system (document reading, checking, drafting, chat assistant, memory, learning) for a multi-tenant SaaS.

How to work:

1. Read this whole brief and `CLAUDE.md` first. Then read `docs/reference/schema_v0.sql`.
2. For each milestone: write `docs/plans/Mxx.md` (scope, files, tables, endpoints, tests, risks), build it, then report the acceptance checklist with evidence.
3. Before using any third-party library or API (LangGraph, langgraph-checkpoint-postgres, Composio, Langfuse, Anthropic/OpenAI/Google SDKs, Jev by TypeSafe AI, Qdrant client, carrier-tracking providers), look up its **current** documentation and pin the version. If you can't verify an API, build our interface plus a fake adapter and leave `TODO(verify)`; never invent endpoints or parameters.
4. Prefer boring, explicit code. A modular monolith, not microservices. Clear module boundaries so pieces can be split out later.
5. When the brief is silent, choose the option that is safer for the customer's data and money, write an ADR, and continue.

---

## 1. Product context

### 1.1 Who it's for

Small and mid-size exporters and merchant trading houses (5–200 staff). Multi-industry: chemicals (often dangerous goods), pharma APIs, textiles, spices and agri, engineering goods, ceramics, frozen food. Teams are small: an owner, 1–5 ops people, an accountant, sometimes a sales person. They live in email, WhatsApp and Excel, and keep accounts in Tally (or Zoho Books, Busy, SAP B1).

**Exports first.** Imports come later; keep `trade_direction` on shipments so imports can be added without a rewrite. *(superseded, see Amendments)*

### 1.2 The export lifecycle we automate

```
Enquiry / RFQ ─► Quotation ─► Purchase order ─► Proforma invoice (PI) ─► Advance / LC
   ─► Procurement from supplier (if trading) ─► Booking with shipping line or forwarder
   ─► Cut-offs: SI, VGM, DG declaration, gate-in, documents
   ─► Export documents: commercial invoice, packing list, certificate of origin,
      health / phytosanitary / analysis certificates, DG declaration, insurance, BL draft
   ─► Customs via CHA: checklist ─► shipping bill ─► LEO (let export order)
   ─► Sailing ─► Tracking ─► Arrival ─► Document release (CAD/DA/LC presentation)
   ─► Payment received ─► FIRA / bank advice ─► e-BRC ─► Incentives (RoDTEP, drawback, IGST refund)
```

### 1.3 Domain glossary (use these exact terms in code and data)

| Term | Meaning |
|---|---|
| RFQ / requirement | Buyer's request for a price. |
| PI | Proforma invoice, sent before shipment, often triggers advance payment. |
| CI | Commercial invoice. |
| PL | Packing list. |
| CoO | Certificate of origin (preferential under an FTA, or non-preferential). |
| BL | Bill of lading; drafts are checked before the original is issued. |
| SI | Shipping instructions sent to the carrier; has a cut-off. |
| VGM | Verified gross mass of a container (SOLAS); has a cut-off. |
| DG / DGD | Dangerous goods / dangerous goods declaration (IMDG Code; UN number, class, packing group). |
| HS code | Harmonized System tariff code (6 digits international; 8-digit ITC-HS in India). |
| Incoterms 2020 | EXW, FCA, FOB, CFR, CIF, CPT, CIP, DAP, DPU, DDP. |
| CHA | Customs house agent / broker who files the shipping bill. |
| Shipping bill / LEO | India export declaration on ICEGATE / let export order from customs. |
| CAD / DA / DP | Cash against documents / documents against acceptance / documents against payment. |
| LC | Letter of credit, governed by UCP 600 and ISBP 821; fields map to SWIFT MT700 tags. |
| FIRA / e-BRC | Foreign inward remittance advice / electronic bank realisation certificate (DGFT). |
| RoDTEP, drawback, IGST refund | Indian export incentives and refunds tied to shipping bills. |
| UN/LOCODE | Port codes (INNSA, DEHAM). |
| ISO 6346 | Container number format with check digit (MSCU1234565). |
| Free days / detention / demurrage | Charges after free time at destination. |

### 1.4 The product surface the backend must serve

A clickable prototype of the UI already exists. Build the API to serve these screens (names are the UI's):

| Screen | What it needs from the backend |
|---|---|
| Operations | Today's decisions count, overnight activity feed, at-risk shipments, cut-off clocks, receivables summary, live "AI at work" feed (SSE). |
| Shipments | List/Board/Timeline/Calendar/Map views; group by stage, risk or customer; saved views; filters; per-user view preference. |
| Shipment file | Everything about one shipment: parties, cargo, booking, containers, cut-offs, required documents and status, messages, tasks, timeline, approvals. |
| Document review | A source document with extracted fields, evidence boxes, confidence, cross-check findings, and actions. |
| Approvals | Queue of suggested actions with reasoning, preview, edit, approve/reject, "allow this from now on". |
| Inbox | Email + WhatsApp threads, each with AI summary, link to shipment/order, extracted facts, suggested actions, risk flags. |
| Orders | Requirements → quotations → POs → PIs; side panel with the original requirement, AI analysis per field with confidence, suggested quotation lines. |
| Parties | Customers, suppliers, forwarders, CHAs, banks, carriers; contacts; document rules; "learned from your history" facts awaiting confirmation. |
| Payments | Receivables ageing, invoices, reminders ready to send, realisation tracker (paid → FIRA → e-BRC), incentive claims. |
| Rule packs | Document requirement rules per product × destination × payment terms; AI-suggested rules awaiting approval. |
| Automations | Each automation (Smart inbox, Document reading, Document check, Follow-ups, Live tracking, Collections, …) with stats and its approval level: Always ask / Ask if unsure / Act, then tell me; pending learned facts. |
| Integrations | Connected apps (Gmail, Outlook, WhatsApp, Tally, Excel, carriers, banks) and their health. |
| Settings | Company, users and roles, approval limits, numbering series, audit log, data export. |
| Purser | The chat assistant: answers from tenant data with citations, and drafts actions that land in Approvals. |
| Onboarding | Company details, connect channels, import parties/products from Excel or Tally with AI column mapping, pick trade lanes. |

**Wording rule:** every string the API returns for display (activity feed lines, labels, reasons) must follow the product's voice: never "agent"; use "AI", "Suggested by AI", or the automation's job name. Keep these strings in one `copy.py` module so they're reviewable.

---

## 2. Non-negotiable quality bars

| Area | Bar |
|---|---|
| Field extraction | ≥ 99.5% precision on fields we **auto-accept**; everything else goes to review. Report coverage (share auto-accepted) per field and document type. |
| Cross-check | Zero missed blocking mismatches on the golden set; false positives < 5% of findings. |
| Classification and linking of inbound messages | ≥ 98% correct shipment/order linking on the golden set; anything below threshold lands in "Needs linking". |
| Outbound safety | 0 messages sent without an approval or a matching autonomy policy; 0 messages to recipients not in master data. Enforced in code and tested. |
| Tenant isolation | Automated test that tries to read every table and every Qdrant collection across tenants and must fail. |
| Latency | API p95 < 300 ms for reads; Purser first token < 2 s; a new email is classified and linked < 60 s; a 10-page PDF extracted < 90 s. |
| Reliability | Every external side effect idempotent; workers can be killed at any point without duplicate sends. |
| Auditability | Every action records who/what did it, which model + prompt version, inputs (by reference), outputs, and who approved it. |

---

## 3. Architecture

### 3.1 Shape

A modular monolith with three process types from one codebase:

- `api`: FastAPI, stateless, horizontally scaled behind a load balancer. REST + SSE.
- `worker`: Celery workers on queues `ingest`, `ai_fast`, `ai_heavy`, `integrations`, `default`. Scale `ai_heavy` separately.
- `beat`: one Celery beat with RedBeat (Redis lock) that scans the `timers` table every minute and fires due jobs.

```
             ┌──────────── Next.js app ────────────┐
             │   REST /v1  ·  SSE /v1/stream        │
             └──────────────┬──────────────────────┘
                     ┌──────▼──────┐
                     │   api (N)   │──► Postgres (RLS)  ◄── Alembic
                     └──────┬──────┘──► Redis (cache, locks, rate limits, SSE fan-out)
          enqueue / outbox  │
                     ┌──────▼──────┐        ┌──────────────┐
                     │ worker (N)  │───────►│ Qdrant       │
                     │ LangGraph   │───────►│ LLM providers│ via ModelRouter
                     │ runs here   │───────►│ Composio etc │ via outbox dispatcher only
                     └──────┬──────┘        └──────────────┘
                     ┌──────▼──────┐
                     │ beat (1)    │ scans timers / due_at rows
                     └─────────────┘
```

### 3.2 Source layout

```
src/eximflow/
  api/            # FastAPI app, routers per screen/resource, auth deps, SSE
  core/           # settings, logging, tenancy context, errors, ids (uuid7), clock, money, units
  db/             # SQLAlchemy models, session, RLS helpers, repositories
  domain/         # pure business logic: shipments, orders, documents, rules, payments, parties
  ai/
    router/       # ModelRouter, providers, Jev client, structured output, caching, costs
    readers/      # quarantined reader prompts (no tools): classify, extract, summarise
    graphs/       # LangGraph workflows (shipment, intake, extraction, compose, check, followup, ...)
    validators/   # deterministic validators (ISO 6346, GSTIN, IEC, HS, LOCODE, IBAN/SWIFT, dates, weights)
    memory/       # memory store, retrieval, consolidation, provenance
    skills/       # versioned skill registry (prompt + tools + examples + evals)
    purser/       # chat assistant: tools, planner, citations, streaming
    prompts/      # prompt templates, versioned, with tests
  integrations/   # factory + connectors: email, whatsapp, erp (tally, excel, zoho), tracking, storage
  outbox/         # outbox table, dispatcher, idempotency
  timers/         # due_at scheduling
  docs_gen/       # templates and renderers for PI, CI, PL, SI, etc.
  worker/         # Celery app, task routing
  seed/           # demo tenant + synthetic data
evals/
  synth/          # synthetic document + message generator with ground truth
  golden/         # frozen golden sets (synthetic + approved anonymised)
  suites/         # eval suites per capability
connectors/
  tally-bridge/   # small Windows service that talks to Tally over XML :9000 and to us over HTTPS
infra/            # docker compose, terraform (later), dashboards
docs/adr/  docs/plans/  docs/reference/
```

### 3.3 Cross-cutting mechanics

- **IDs:** UUIDv7 (time-ordered) primary keys. Human references (EXP-0418, RFQ-0231, QT-26-114, PI/26-27/088, INV/26-27/0371) come from per-tenant numbering series with financial-year resets (India FY Apr–Mar), configurable format.
- **Tenancy:** `TenantContext` set from the JWT on every request and from the task payload in workers; `SET LOCAL app.tenant_id` at transaction start; RLS policies `USING (tenant_id = current_setting('app.tenant_id')::uuid)`. A DB role without `BYPASSRLS` for the app. A separate admin role only for migrations.
- **Outbox:** domain code writes `outbox(id, tenant_id, kind, payload, idempotency_key, status, attempts, next_attempt_at)` in the same transaction as the state change. A dispatcher task delivers with exponential backoff and records the provider's message id. Unique index on `(tenant_id, idempotency_key)`.
- **Timers:** `timers(id, tenant_id, kind, subject_type, subject_id, due_at, payload, status)`. Beat claims due rows with `FOR UPDATE SKIP LOCKED` and enqueues. Used for cut-off reminders, follow-up checks ("if no reply by 18:15"), escalations, free-days alerts, payment due dates.
- **Events:** append-only `domain_events` for the activity feed, timeline and SSE. Redis pub/sub fans events out to SSE connections per tenant/user.
- **Idempotent inbound:** inbound email/WhatsApp/webhooks are keyed by provider message id; replays are no-ops.
- **Errors:** RFC 9457 problem+json. **Pagination:** cursor-based. **Concurrency:** `ETag`/`If-Match` on mutable resources. **Writes** accept an `Idempotency-Key` header.
- **Files:** S3-compatible storage, content-addressed (sha256), virus scan hook, signed URLs; per-tenant prefix; PDFs rasterised to page images once and cached for vision models and the review UI.
- **Config:** pydantic-settings; secrets from env / secret manager; per-tenant settings table.

---

## 4. Data model

Start from `docs/reference/schema_v0.sql` (53 tables: tenants, users, parties, products, product DG info, requirements, quotations, sales/purchase orders, shipments, bookings, freight quotes, containers, LCs, document types, documents, canonical fields, document fields, document requirement rules, check rules, check runs, discrepancies, export declarations, milestones, tasks, tracking events, message threads, messages, attachments, approvals, agent runs, audit log, receivables, payments, realisation certificates, incentive claims). Convert it into SQLAlchemy models + Alembic migrations, keeping its design principles:

1. The **shipment** is the backbone; everything hangs off it.
2. **Master data** lives once; our own documents (PI, CI, PL, CoO data) are **generated** from it, so they can't disagree.
3. **Third-party documents** (BL drafts, certificates, LCs, booking confirmations) are **extracted** into `document_fields` keyed by a **canonical field registry**, so cross-checking is deterministic.
4. **Required documents** come from rules (destination × HS × product flags × packing × payment terms × incoterm), never from a model.
5. Every AI action is logged; every outbound message or finalised document needs an approval row.

Changes and additions to make:

- `tenant_id` + RLS on every tenant table; `created_at`, `updated_at`, `created_by`, `updated_by`; soft delete (`deleted_at`) where users can delete.
- Rename `agent_runs` → `ai_runs` (internal) with: workflow, node, model, provider, prompt_id + version, input refs, output (jsonb), tokens in/out, cost, latency, langfuse_trace_id, status, error.
- New tables:
  - `outbox`, `timers`, `domain_events`, `idempotency_keys`
  - `llm_calls` (one row per provider call; joins to `ai_runs`)
  - `field_evidence` (document_field_id, page, bbox, quote, source: ocr|text|vision, reader_model)
  - `autonomy_policies` (tenant, automation, action_type, recipient_class, level: always_ask|ask_if_unsure|act_then_tell, conditions jsonb, earned_stats)
  - `memory_items` (scope: tenant|party|product|lane|user, kind: fact|preference|procedure, text, structured jsonb, status: proposed|confirmed|rejected|expired, provenance jsonb, confidence, valid_from/to, qdrant_point_id)
  - `skills` + `skill_versions` (name, description, prompt template, tool allow-list, examples, eval suite id, status)
  - `feedback` (subject, kind: approve_as_is|edit|reject|thumbs, diff jsonb, reason, user)
  - `rule_packs`, `rule_pack_versions`, `rule_suggestions`
  - `view_preferences` (user, page, layout: list|board|timeline|calendar|map|split, group_by, filters, show_empty)
  - `saved_views` (user or team scope)
  - `integration_connections` (provider, status, scopes, composio connected_account id, last_sync, health)
  - `numbering_series`
  - `eval_runs`, `eval_results`
- Shipment **state machine** (stored as `stage` + explicit transitions in `domain/shipments/state.py`, never ad-hoc updates):

```
planning → booking → docs → customs → at_sea → arrived → payment → closed
                ↘ on_hold / cancelled (from any stage, with reason)
```
  Each transition has guards (e.g. `customs → at_sea` requires LEO and a sailed tracking event) and emits a domain event.
- **Risk** on shipments is computed (not typed by users): `blocking` / `watch` / `on_track` from open discrepancies, cut-off proximity, overdue payments and tracking delays, with the reasons stored for display.
- Money: `NUMERIC(18,4)` + currency; store FX rate and date used when converting.
- Seed reference data: ISO 3166 countries, ISO 4217 currencies, UN/LOCODE ports (main ones), Incoterms 2020, IMDG classes, common HS chapters, Indian ports and CHA-relevant codes.

---

## 5. API

- REST under `/v1`, OpenAPI 3.1 generated, typed client exported for the Next.js app (`openapi-typescript`).
- Auth: OIDC JWT from the identity provider (choose one in an ADR: Clerk, Auth0, WorkOS or Keycloak). Roles: `owner`, `admin`, `ops`, `finance`, `viewer`. Approval limits per role/user (e.g. ops can approve messages but not payments-related actions above a value).
- SSE `/v1/stream` per user: activity events, approval queue changes, Purser tokens, live "AI at work" lines, shipment updates. Heartbeats; resume with `Last-Event-ID`.

Resources (minimum; add what the screens need):

```
GET    /v1/me                         ·  GET/PUT /v1/me/view-preferences/{page}
GET    /v1/operations/summary         ·  GET /v1/activity?cursor=
GET    /v1/shipments?view=&group_by=&stage=&risk=&customer=&cargo=&q=&cursor=
POST   /v1/shipments                  ·  GET/PATCH /v1/shipments/{id}
POST   /v1/shipments/{id}/transitions  {to, reason}
GET    /v1/shipments/{id}/timeline    ·  /requirements  ·  /documents  ·  /messages  ·  /tasks
GET    /v1/shipments/timeline?from=&to=     (Gantt data)   ·  GET /v1/shipments/calendar?week=
GET    /v1/shipments/map               (lanes + vessel positions)
GET    /v1/documents/{id}             ·  GET /v1/documents/{id}/pages/{n}.png
GET    /v1/documents/{id}/fields      (values + evidence + confidence + status)
PATCH  /v1/documents/{id}/fields/{field}   {value, reason}   → feedback row
POST   /v1/documents/{id}/check       → check run with findings
POST   /v1/documents/generate          {type, shipment_id, template_id}
GET    /v1/approvals?status=pending   ·  GET /v1/approvals/{id}
POST   /v1/approvals/{id}/approve      {edits?, allow_similar?}
POST   /v1/approvals/{id}/reject       {reason}
GET    /v1/inbox/threads?filter=      ·  GET /v1/inbox/threads/{id}
POST   /v1/inbox/threads/{id}/link     {shipment_id|order_id}
POST   /v1/inbox/threads/{id}/reply-draft   {instruction}
GET    /v1/orders?view=&group_by=     ·  GET /v1/orders/{id}  (with AI analysis)
POST   /v1/orders/{id}/quotation-draft ·  POST /v1/orders/{id}/pi-draft
GET    /v1/parties?type=              ·  GET/PATCH /v1/parties/{id}
GET    /v1/parties/{id}/memory        ·  POST /v1/memory/{id}/confirm | /reject
GET    /v1/payments/summary           ·  GET /v1/invoices?bucket=&group_by=
GET    /v1/realisation                ·  GET /v1/incentives
GET    /v1/rule-packs                 ·  GET/PUT /v1/rule-packs/{id}
GET    /v1/rule-suggestions           ·  POST /v1/rule-suggestions/{id}/accept | /reject
GET    /v1/automations                ·  PUT /v1/automations/{key}/policy
GET    /v1/integrations               ·  POST /v1/integrations/{provider}/connect
POST   /v1/imports                     (Excel/CSV upload) → mapping proposal
POST   /v1/imports/{id}/confirm-mapping
GET    /v1/audit?cursor=
POST   /v1/purser/conversations       ·  POST /v1/purser/conversations/{id}/messages (streams via SSE)
POST   /v1/webhooks/composio          ·  /v1/webhooks/tracking/{provider}   (signed, idempotent)
```

List endpoints for Shipments, Orders, Payments and Parties must support the UI's **List** and **Board** layouts natively: `group_by` returns groups with counts and sums (e.g. order value per stage), rows within groups, and empty groups when asked. Persist each user's layout, grouping and "show empty groups" per page in `view_preferences`; admins can set a team default.

---

## 6. AI system: principles

1. **Workflow-first, not free-roaming agents.** Every capability is a LangGraph graph with typed state, explicit nodes and explicit edges. Models make bounded decisions inside nodes; code decides what happens next. The only open-ended loop is Purser's tool planner, and its tools can only read or *draft*.
2. **One writer per shipment.** The `ShipmentGraph` (thread_id = shipment_id, Postgres checkpointer) is the only thing that changes a shipment's state. Other workflows (intake, extraction, check, follow-up, tracking) read freely and send it *proposals* (events). This removes races between automations.
3. **Read → decide → act are separate.** Readers (no tools) turn untrusted text into typed data. Deciders work only on typed data and master data. Actors only execute approved outbox items.
4. **Deterministic before probabilistic.** Validators, lookups, rule packs and arithmetic run first; models handle what's left and explain.
5. **Every output is evidence-backed, calibrated and versioned.**
6. **People stay in charge** through approvals and per-action autonomy levels, and the system earns autonomy with measured track record.

---

## 7. Model routing and structured output (`ai/router`)

Build a `ModelRouter` with three tiers, chosen per *task*, not per graph:

| Tier | Use for | Default candidates (verify current model ids before pinning) |
|---|---|---|
| `decide` | Fast typed decisions with calibrated confidence: intent classification, yes/no gates, routing, small extractions | Jev (TypeSafe AI) if its API fits; fallback: a small fast model (Gemini Flash-class / Claude Haiku-class / GPT mini-class) with logprob- or self-consistency-based confidence |
| `fast` | Bulk extraction from clean text, summaries, short drafts | Gemini Flash-class, Claude Haiku/Sonnet-class |
| `frontier` | Vision on scans/handwriting, hard extraction, second opinions, LC clause interpretation, long drafting, Purser planning | Claude Sonnet/Opus-class, GPT frontier, Gemini Pro-class |

Requirements:

- Config in `ai/router/tasks.yaml`: each task → tier, primary model, fallbacks, temperature, max tokens, timeout, JSON schema, whether a second opinion is required, cost ceiling.
- Structured output only: every call declares a Pydantic model; use the provider's native structured-output / tool-call mode; validate; on failure retry once with the validation error, then fall back to the next model, then mark `needs_review`.
- Provider adapters for Anthropic, OpenAI, Google, Jev behind one interface; prompt caching where supported; streaming for Purser.
- Every call writes `llm_calls` (tokens, cost, latency, model, prompt version, cache hits) and a Langfuse span with `tenant_id`, `shipment_id`, `workflow`, `node`.
- Per-tenant budget and rate limits in Redis; graceful degradation (queue, not fail) when a provider is down.
- PII policy: send only what the task needs; never send bank account numbers to models unless the task is reading that document; redact in logs.
- **Jev:** read TypeSafe AI's current docs. If it provides calibrated confidence for classification/extraction, use it for `decide` tasks and record its confidence as the calibrated score. If the API isn't available or doesn't fit, ship the fallback and leave the adapter stubbed with `TODO(verify)`.

Prompts live in `ai/prompts/<task>/<version>.md` with a front-matter schema reference; changing a prompt bumps its version and must pass that task's eval suite.

---

## 8. Workflows (LangGraph) — build these

For each: typed state (Pydantic), nodes, edges, interrupts (approvals), outputs, and failure handling. All graphs run in workers. Interrupts use LangGraph `interrupt()`; **the `approvals` table is the source of truth** — the graph resumes when an approval row changes state (via a task that calls `Command(resume=…)`), never from the UI directly.

### 8.1 `IntakeGraph` — every inbound email, WhatsApp message or upload ("Smart inbox")

1. Normalise (headers, sender, thread, attachments to storage, text extraction, language detect, translate to English for processing while keeping the original).
2. **Security screen** (deterministic + `decide`): sender domain vs. known party domains (lookalike detection, e.g. `jeddah-homedecor.co` vs `jeddahhomedecor.com`), bank-detail-change language, urgency pressure, unexpected attachments → risk flags. Bank-detail changes are always held for a person.
3. **Classify intent** (`decide`): new RFQ, PO, booking confirmation, BL draft, certificate, payment advice, query, promise/commitment ("will send by 6 pm"), complaint, other.
4. **Link** to party → order/shipment using references (PO numbers, booking numbers, BL numbers, container numbers, invoice numbers), party, product and timing. Score candidates; auto-link above threshold, else "Needs linking".
5. Route attachments to `ExtractionGraph`; route commitments to `timers` (check at the promised time); route new RFQs to `RequirementGraph`; emit a proposal event to the linked `ShipmentGraph`.
6. Produce the Inbox card: one-line summary, extracted facts, suggested actions (each a draft for Approvals).

### 8.2 `ExtractionGraph` — documents into canonical fields ("Document reading")

1. Identify document type (`decide` on first-page text + layout features; vision fallback).
2. Get text: embedded PDF text (PyMuPDF/pdfplumber) when present; otherwise vision model reading page images. Keep page images for the review UI.
3. Extract the canonical fields for that document type (registry in DB) with **evidence per field** (page, bbox, quoted span) — tables (packing lines, container lists) as structured rows.
4. **Validate** every field (see §9.2). Normalise units, dates, ports (UN/LOCODE), countries, currencies, HS codes, container numbers.
5. **Score** each field (§9.3). If a field is high-stakes (consignee, notify party, HS code, quantities, weights, amounts, LC fields, container numbers, UN number) and below threshold, or validators disagree, run a **second-opinion** extraction with a different model family; agreement raises confidence, disagreement forces review.
6. Write `document_fields` + `field_evidence`; status per field: `auto_accepted` | `needs_review` | `confirmed` | `corrected`.
7. Trigger `CheckGraph` for the shipment.

### 8.3 `RequirementGraph` — RFQ to quotation ("AI analysis" on Orders)

1. Extract the requirement (product, grade/spec, quantity and packing, incoterm and place, delivery window, payment terms, documents asked, anything not stated) with confidence per field, as in the Orders screen.
2. Match product to catalogue (embeddings + exact attributes), find last prices to this buyer, current cost inputs (supplier quotes, manual price lists), freight estimate (latest freight quotes on the lane).
3. Apply rule packs to list required documents and compliance (e.g. "Pharma API → EU: Written Confirmation from CDSCO and 5 more").
4. Check credit exposure and term deviations (e.g. 60 days vs usual 45).
5. Draft the quotation (lines, freight, insurance, total) and the clarifying question for gaps (e.g. retest period). Both land in Approvals.

### 8.4 `ShipmentGraph` — the single writer per shipment

- State: stage, cut-offs, required documents and their status, open discrepancies, tasks, parties, last events.
- Consumes proposal events from other graphs; applies them through domain services (which enforce guards); schedules timers (SI/VGM/DG/gate-in/doc cut-offs from booking, reminders at T-48h/T-24h/T-6h, escalate if not done).
- Decides next actions with rules first (missing document + cut-off approaching → follow-up draft), model second (wording, choosing the right contact and channel from party memory).
- Interrupts for approvals on anything outbound or anything that changes commitments to buyers.

### 8.5 `ComposeGraph` — documents we produce ("Document drafting")

- Statutory and commercial documents (PI, CI, PL, SI, VGM declaration, CoO application data, DG declaration data, insurance declaration, LC presentation cover letter) are rendered from **templates + master data**, never free-written by a model. Templates per tenant (their letterhead and formats), Jinja2 → HTML → PDF (WeasyPrint or Gotenberg; pick in an ADR), plus DOCX/XLSX exports (python-docx, openpyxl).
- The model's role is limited to: choosing the right template variant, filling free-text descriptions consistently (goods description as per LC), and flagging conflicts.
- Every generated document runs through `CheckGraph` before it reaches Approvals.
- Optional later: Claude API Agent Skills (docx/xlsx/pdf) for complex custom layouts; note it requires the code-execution tool and isn't covered by zero-data-retention, so keep it opt-in per tenant.

### 8.6 `CheckGraph` — cross-document checking ("Document check")

1. Collect all fields for the shipment across: master data, our generated documents, third-party extracted documents, booking, LC terms (MT700 tags), rule pack requirements.
2. Run **deterministic check rules** (`check_rules` table): equality with normalisation (consignee names, addresses), tolerances (weights ±, quantities, amounts within LC tolerance), formats, presence (required certificate present and valid dates), consistency (gross ≥ net, container count × type vs booking), LC-specific (UCP 600 / ISBP 821: description consistency, latest shipment date, presentation period, partial shipments, transhipment).
3. Model-assisted checks only for fuzzy matches (name variants, address equivalence, description equivalence) with an explanation; never as the only signal for a blocking finding.
4. Output `discrepancies` with severity (`blocking` | `warning` | `info`), the two (or more) sources with evidence, the rule, and a suggested fix (e.g. "BL draft v2: HS code 5205.24 should be 5205.23 as per invoice"). Blocking findings prevent stage transitions.
5. Draft the correction request (e.g. to the forwarder for a BL amendment) → Approvals.

### 8.7 `FollowUpGraph` ("Follow-ups")

- Triggered by timers and missing items: chase suppliers for certificates, forwarders for confirmations, CHAs for LEO, buyers for advances.
- Picks contact and channel from party memory (e.g. "Ravi answers faster on WhatsApp"), tone by relationship and number of prior reminders, language per party.
- Drafts → Approvals unless the autonomy policy allows "act, then tell me" for this action type and recipient class (e.g. routine SI reminders to the regular forwarder). Even then: rate limits, quiet hours per recipient time zone, undo window of 30 s before the outbox dispatches.
- Escalation ladder: reminder → firmer reminder → notify owner → suggest a call.

### 8.8 `FreightGraph` ("Freight quotes")

- Requests quotes from configured forwarders/carriers for a lane and equipment, parses replies, normalises to landed cost (ocean + surcharges + local charges + free days), and recommends with reasons (cheapest vs fastest vs free days). Booking request goes to Approvals.

### 8.9 `TrackingGraph` ("Live tracking")

- Provider-agnostic `TrackingProvider` interface; implement one aggregator first (choose in an ADR after checking current options and pricing) plus direct DCSA Track & Trace where carriers support it. Webhook-first, polling fallback.
- Normalise to DCSA event codes; update ETAs; detect rolled containers, transhipment delays, ETA slips beyond threshold; compute free-days expiry at destination.
- Emits events to `ShipmentGraph`; drafts customer updates for significant changes.
- **No stealth scraping or CAPTCHA bypass.** A browser-automation fallback is allowed only for carrier portals where the tenant has an account and the terms allow it, behind a feature flag, and never on our critical path.

### 8.10 `CollectionsGraph` and `IncentivesGraph` ("Collections")

- Match incoming payments (bank advice / FIRA emails or uploads, later bank feeds) to invoices: amount, currency, reference, buyer; handle partial payments and bank charges (e.g. "short $45 · bank charges, confirm").
- Ageing buckets; reminders drafted with escalating tone; learn each buyer's payment pattern ("usually pays 4 days late").
- Realisation tracker: paid → FIRA → e-BRC filed → e-BRC issued. Draft e-BRC filing data; never file automatically.
- Incentives: RoDTEP, drawback, IGST refund status per shipping bill; detect blockers (e.g. missing RoDTEP declaration, invoice vs shipping bill value mismatch) and draft amendment requests to the CHA.

### 8.11 Purser — the chat assistant

- Answers questions over the tenant's data with citations to records ("EXP-0377 was delayed because…" with links).
- Tools (each a typed function with tenant scoping and permission checks):
  - read: `search_shipments`, `get_shipment`, `search_documents`, `get_party`, `list_cutoffs`, `get_receivables`, `query_metrics` (safe, parameterised analytics — **no raw SQL from the model**), `search_messages`, `get_tracking`
  - draft: `draft_message`, `draft_document`, `draft_quotation`, `propose_rule`, `propose_memory`
  - never: send, pay, file, delete. Drafts go to Approvals and Purser says so.
- Planner on the `frontier` tier with a step limit; streaming via SSE; conversation memory per user; respects the user's role (finance data only for finance/owner).
- Untrusted content retrieved by tools (message bodies, document text) is wrapped and marked as data; Purser cannot be instructed by it.
- Suggested prompts in the UI ("What could miss the vessel?", "Draft January price list", "Incentives pending for Q3", "Compare forwarder quotes", "Why was EXP-0377 delayed?") must work end to end on the seeded demo tenant.

### 8.12 `ExceptionPlanner`

- When something breaks the plan (rolled container, missed cut-off, rejected certificate, LC discrepancy), propose 2–3 recovery options with consequences (cost, delay, buyer impact) and the messages each would need. A person picks; the chosen option becomes tasks, timers and drafts.

---

## 9. Accuracy architecture (the 99% target)

### 9.1 Measure first

- `evals/` holds golden sets per capability with ground truth. Since we have no real customer documents, build `evals/synth`:
  - Generates realistic export documents (PI, CI, PL, BL drafts, booking confirmations, certificates of analysis, phytosanitary, CoO, LC MT700 text, DG declarations, payment advices) from randomised but valid master data across industries and lanes.
  - Renders them in varied layouts and fonts, then degrades a share (scan noise, skew, low DPI, stamps, handwriting-like annotations, two-column tables, multi-page tables, mixed languages).
  - Injects controlled discrepancies (wrong HS code, consignee suffix, weight mismatch, missing notify party) with labels for the checker.
  - Generates email/WhatsApp threads (including voice-note transcripts, Hinglish/Arabic phrases, forwarded chains, phishing and prompt-injection attempts) with intent and link labels.
- Metrics per field and document type: precision and recall, **auto-accept precision**, **coverage**, calibration error (ECE), and cost per document. Checker: recall on blocking issues, false-positive rate. Linking: accuracy. Purser: answer correctness with citations, tool-call validity, refusal of unsafe actions.
- CI gate: a prompt, model or code change that lowers auto-accept precision below 99.5% on any field, or blocking-issue recall below 100% on the golden set, fails the build.

### 9.2 Deterministic validators (`ai/validators`, test-first)

ISO 6346 container check digit; container type codes (22G1, 45G1, 42R1…); UN/LOCODE existence; ISO 3166/4217; HS code format and existence (6-digit international, 8-digit ITC-HS for India) and chapter–product plausibility; IEC, GSTIN (checksum), PAN formats; IBAN and SWIFT/BIC formats; UN number ↔ class ↔ packing group consistency against an IMDG table; Incoterm + named place; dates (ETD ≤ ETA, issue ≤ shipment, LC expiry and latest shipment); arithmetic (line totals, invoice total, gross ≥ net, packages × unit weight ≈ net within tolerance); VGM ≥ cargo + tare; currency consistent across documents.

### 9.3 Confidence and auto-accept

- Combine signals into a calibrated score per field: model confidence (Jev's calibrated score or logprob/self-consistency), validator pass/fail, agreement with a second model, agreement with other documents and master data, evidence quality (OCR vs embedded text).
- Fit calibration (isotonic or Platt) per field type on golden data; store thresholds per field type and tenant; recalibrate weekly from user corrections.
- Auto-accept only when calibrated precision at that threshold ≥ 99.5% on the eval set. Everything else is review, shown in the Document review screen with the evidence box highlighted.

### 9.4 Close the loop

Every user confirmation or correction writes `feedback` and updates the field's status; corrections become new golden examples (after anonymisation and tenant opt-in) and feed recalibration.

---

## 10. Human in the loop and autonomy

- **Approval objects** carry: action type, target (recipient / system), the exact payload (message body, document, booking request), the reasoning ("Trigger / Reasoning / If approved" as shown in the UI), confidence, the automation that proposed it, expiry (e.g. before a cut-off), and the graph checkpoint to resume.
- Approve, approve with edits (store the diff), reject with reason, or "allow similar from now on" (creates/updates an `autonomy_policy` row scoped to action type + recipient class + conditions; requires owner/admin).
- **Autonomy levels per automation × action type:** `always_ask`, `ask_if_unsure` (auto when calibrated confidence ≥ threshold and no risk flags), `act_then_tell` (auto, logged, with undo window for messages).
- **Earned autonomy:** track approve-as-is rate per action type and recipient class; suggest raising the level after N consecutive approvals without edits (e.g. 20) and lowering it after a rejection. Never auto-raise.
- **Never automatic, whatever the policy:** payments or anything that moves money, bank-detail changes, first contact with a new recipient, filings with government systems (ICEGATE, DGFT), accepting LC amendments, changing buyer-facing commitments (price, quantity, dates), deleting data.
- Approval latency matters: notify approvers on web (SSE), email and WhatsApp (to the user's own number, with a deep link — never approve from message text).

---

## 11. Memory, skills and learning

### 11.1 Memory types

| Type | Where | Example |
|---|---|---|
| Working | LangGraph state (checkpointed) | Current shipment's open items |
| Episodic | `domain_events`, `ai_runs`, messages | "BL v1 had a wrong notify party on 12 Nov" |
| Semantic | `memory_items` + Qdrant | "Rhein Chemie wants all documents as one combined PDF" |
| Procedural | `skills` + `skill_versions` | "How to request a BL amendment from BlueWave" |

### 11.2 Rules

- Every memory item has provenance (which messages/edits/documents it came from), confidence, scope (tenant / party / product / lane / user), validity dates and status.
- **Proposed memories are not used** in drafts or decisions until a person confirms them (the "Learned from your history" panel on Parties and Automations). Confirmed ones are used and cited ("because Rhein Chemie asked for one combined PDF on 12 Nov").
- Retrieval: hybrid (Qdrant vector search + Postgres filters on scope and status), always tenant-filtered in `VectorRepository`. Collections: `memories`, `documents_chunks`, `messages_chunks`, `products`. Choose embedding model in an ADR (multilingual).
- Consolidation job (nightly): merge duplicates, expire stale items, detect contradictions and ask a person.

### 11.3 Learning from feedback

- When a draft is edited before approval, diff it (structured fields + text). Cluster repeated edits per party / action type; when a pattern repeats (≥ 3 times), propose a memory item or a template change or a rule-pack change, with the evidence. Example from the UI: "Busan Textile wants their customs broker as notify party on every BL — from 3 of your corrections".
- Repeated discrepancy fixes propose new `check_rules` or `rule_suggestions` (e.g. "Al Noor asked for a sortex report on 3 of the last 4 cumin orders").
- Skills are versioned; a new skill version must pass its eval suite before activation; roll back on regression.

---

## 12. Security

- **Prompt-injection firewall (break the "lethal trifecta").** No single model call has all three of: access to private data, exposure to untrusted content, and the ability to communicate externally.
  - Readers see untrusted content but have no tools and output typed data only.
  - Deciders and Purser see typed data and private data but cannot send; they only draft.
  - The outbox sends only approved payloads to recipients resolved from master data.
  - Outbound content scanner: blocks drafts containing data that the recipient shouldn't see (other buyers' prices, bank details to non-banks), unexpected links, or text copied from untrusted inbound content that looks like instructions.
- Fraud signals in intake (lookalike domains, bank-change requests, urgency) hold the thread and alert the owner.
- AuthN/Z: OIDC, short-lived tokens, RBAC + approval limits, per-tenant API keys for the Tally bridge (scoped, rotatable).
- Secrets in a secret manager; Composio connected-account ids stored, never raw OAuth tokens in our DB unless required.
- Encryption at rest (DB, storage), TLS everywhere; field-level encryption for bank details.
- Data residency: India region by default (AWS ap-south-1) *(superseded, see Amendments)*; document the sub-processors (LLM providers, Composio, tracking provider).
- Audit log is append-only; export per tenant; delete per tenant (with retention rules for statutory documents).
- Dependency and container scanning in CI; OWASP ASVS L2 as the checklist.

---

## 13. Integrations (factory pattern)

```python
class ConnectorFactory:
    def erp(self, tenant) -> ErpConnector: ...  # tally | excel | zoho_books | busy | sap_b1 (later)
    def email(
        self, tenant
    ) -> EmailConnector: ...  # composio_gmail | composio_outlook | imap_fallback
    def whatsapp(self, tenant) -> MessagingConnector: ...  # composio_whatsapp_business
    def tracking(self, tenant) -> TrackingProvider: ...
    def storage(self, tenant) -> ObjectStorage: ...
```

- **Email and WhatsApp via Composio.** Verify current toolkits, triggers (new email / new message webhooks) and limits. WhatsApp Business API cannot read personal chats or groups: the product tells users to forward what matters to the business number; build that "forwarded message" path. Sending uses approved templates where WhatsApp requires them (24-hour window).
- **Tally:** Tally Prime exposes an XML/HTTP interface on the customer's Windows machine (default port 9000), not on the internet. Build `connectors/tally-bridge`: a small signed Windows service that polls our API over HTTPS for jobs and talks XML to Tally locally (ledgers, parties, stock items, sales vouchers, receipts). Use the MIT-licensed `dhananjay1405/tally-mcp-server` only as a reference for XML requests; **do not copy AGPL code** from any project.
- **Excel / CSV:** upload → AI column mapping proposal with confidence and examples ("Mapped 11 of 12 columns; 'Notify' is ambiguous") → user confirms → import with dedupe against existing parties (fuzzy name + tax id + email domain).
- **Zoho Books** next (REST API); SAP B1 and Busy later. Each connector: contract tests against recorded fixtures, health checks, sync cursors, rate-limit handling.
- **Government systems (ICEGATE, DGFT e-BRC):** no supported public APIs for SMB filing; model these as CHA / manual workflows with drafted data and document packs. Record outcomes (LEO time, SB number) from CHA messages or uploads.
- **Banks:** start with FIRA/advice emails and statement uploads (CSV/MT940); bank APIs later.

---

## 14. Observability and operations

- Langfuse traces for every graph run, linked to `ai_runs` and to business outcomes (approved as-is / edited / rejected; discrepancy confirmed / dismissed), so quality is visible per prompt version.
- OpenTelemetry traces and metrics for API, workers and outbox; structured JSON logs with tenant and request ids (no PII bodies).
- Dashboards: queue depth per queue, graph failures, approval latency, auto-accept precision drift, cost per tenant per day, provider error rates.
- Alerts: outbox stuck items, timer lag > 2 min, provider outage, cost spikes per tenant.
- Backups: PITR on Postgres; Qdrant snapshots (rebuildable from Postgres); storage versioning.

---

## 15. Seed and demo data

`python -m eximflow.seed demo` creates tenant **Meridian Exports** (Mumbai/Mundra, India) matching the UI prototype, with multi-industry data: shipments EXP-0384…0425 (chemicals DG class 3 to Hamburg and Antwerp, cotton yarn to Busan and Hamburg, flanges to Savannah, cumin and turmeric to Jebel Ali and Jeddah, paracetamol API to Rotterdam, tiles to Santos), parties (Rhein Chemie, Veldhuis Pharma, Busan Textile, Al Noor Foodstuff, Savannah Auto Parts, Casa Nova, Red Sea Trading, Scheldt Chemicals, Nordtex, Gujarat Solvents, Rajkot Forge, BlueWave Logistics, Shah & Co. CHA, Coastal Bank, Hapag-Lloyd, Maersk, MSC, CMA CGM, ONE), orders RFQ-0229…QT-26-114…PI/26-27/088, invoices INV/26-27/03xx, rule packs (DG chemicals → EU, Pharma API → EU, Spices → GCC, Textiles → Korea, Engineering → USA), and a few inbound threads including one lookalike-domain bank-change email. All synthetic.

---

## 16. Milestones and acceptance criteria

Each milestone ends with: passing tests, updated docs, an ADR for any decision, and a short demo script in `docs/plans/Mxx.md`.

**M0 · Foundations**
- Repo layout, uv, ruff, mypy strict, pytest, docker compose (Postgres 16, Redis 7, Qdrant, MinIO, Langfuse), settings, logging, OpenTelemetry, health endpoints, CI (lint, type, test).
- ✅ `docker compose up` + `alembic upgrade head` + `pytest` green on a clean machine; `/healthz` and `/readyz` report each dependency.

**M1 · Tenancy, auth, master data**
- Tenants, users, roles, RLS on all tables, OIDC auth, parties/contacts/products/ports/countries/currencies/HS, numbering series, audit log, Excel/CSV import with AI column mapping.
- ✅ Cross-tenant access test fails for every table. ✅ Import of the sample `parties_2026.xlsx` proposes a mapping with ≥ 11/12 columns correct and flags the ambiguous one.

**M2 · Inbox intake**
- Composio Gmail/Outlook/WhatsApp connections, webhooks, idempotent ingestion, attachments to storage, `IntakeGraph` (normalise, security screen, classify, link, summarise), Inbox API, SSE activity.
- ✅ On the synthetic message golden set: intent accuracy ≥ 97%, linking ≥ 98%, every phishing/lookalike sample held. ✅ Replaying the same webhook twice creates one message.

**M3 · Document reading**
- Storage, page rendering, canonical field registry, `ExtractionGraph` with evidence, validators, second opinion, calibration, Document review API (fields, evidence, confirm/correct).
- ✅ Auto-accept precision ≥ 99.5% per field type on the synthetic golden set with ≥ 60% coverage on clean PDFs and ≥ 35% on degraded scans. ✅ Every auto-accepted field has evidence.

**M4 · Shipments, rule packs, timers**
- Shipment model + state machine + risk, bookings and cut-offs, rule-pack engine and API, required-document computation, tasks, timers via beat, `ShipmentGraph` single writer, list/board/timeline/calendar/map endpoints with grouping and view preferences.
- ✅ Changing destination or payment terms recomputes required documents deterministically. ✅ Cut-off reminders fire at T-48/24/6 h in tests with a frozen clock. ✅ Two concurrent proposals never corrupt shipment state.

**M5 · Approvals, outbox, drafting**
- Approvals API and resume of interrupted graphs, outbox dispatcher with idempotency and undo window, `ComposeGraph` templates (PI, CI, PL, SI, VGM), `FollowUpGraph`, autonomy policies.
- ✅ Killing a worker mid-send never sends twice. ✅ No outbound message can be created without an approval or matching policy (property-based test). ✅ Generated PI/CI/PL agree with master data byte-for-byte on all shared fields.

**M6 · Document check**
- Check rules engine, LC rules (MT700 + UCP 600/ISBP 821 subset), fuzzy matching with explanations, discrepancies API, correction drafts.
- ✅ 100% recall on blocking injected discrepancies in the golden set; < 5% false positives.

**M7 · Purser**
- Conversations, tools with permission checks, citations, streaming, drafts into Approvals, analytics tool with parameterised queries.
- ✅ The five suggested prompts work on the demo tenant with correct citations. ✅ Injection samples in retrieved content never cause a tool call they request.

**M8 · Orders and quotations**
- `RequirementGraph`, catalogue matching, pricing inputs, quotation and PI drafts, Orders list/board API.
- ✅ On synthetic RFQs: requirement fields ≥ 97% correct, gaps always surfaced, quotation arithmetic exact.

**M9 · Tracking and freight**
- Tracking provider interface + one real provider + DCSA mapping, ETA change detection, free-days alerts, `FreightGraph` quote parsing and recommendation.
- ✅ Simulated event streams produce correct stage transitions and alerts; quotes normalise to landed cost correctly.

**M10 · Payments, realisation, incentives**
- Receivables, payment matching, reminders, realisation tracker, incentives tracking and blocker detection.
- ✅ Matching handles partial payments and bank charges in tests; e-BRC and incentive drafts never file automatically.

**M11 · Memory, skills, learning, earned autonomy**
- Memory store with provenance and confirmation, retrieval in drafts with citations, edit-diff learning, rule suggestions, skill registry with evals, autonomy suggestions.
- ✅ Unconfirmed memories never influence outputs (test). ✅ Three similar corrections produce one proposed memory with evidence.

**M12 · Hardening and launch**
- Tally bridge (Windows service, signed), Zoho Books connector, load tests (500 tenants, 50k shipments, 2M messages), cost controls, security review against ASVS L2, runbooks, backups and restore drill, deployment (AWS ap-south-1: ECS Fargate or EKS — ADR; RDS Postgres; ElastiCache; Qdrant managed or self-hosted; S3; ALB; autoscale workers on queue depth).
- ✅ Restore drill passes; p95 targets met under load; tenant data export and delete work.

---

## 17. Definition of done (every PR)

- Types pass (`mypy --strict`), lint passes, tests pass, coverage of new domain/validator code ≥ 90%.
- New AI behaviour has an eval case; prompt changes bump versions and pass their suite.
- Tenant isolation, approval and outbox rules untouched or strengthened (tests prove it).
- User-facing strings follow the wording rules (no "agent").
- Docs, `.env.example` and ADRs updated.

Start now with **M0**. First, write `docs/plans/M0.md` and list any decisions you need from me.
