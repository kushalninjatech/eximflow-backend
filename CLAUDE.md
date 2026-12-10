# EximFlow — repository rules for Claude Code

EximFlow (eximflow.online) is a multi-tenant SaaS that runs the trade back office of small and mid-size exporters, importers and trading companies worldwide with AI: it reads email and WhatsApp, extracts and checks documents, drafts the next message or document, tracks containers and cut-offs, and chases payments, with a person approving anything that leaves the company.

The full build brief is `docs/BUILD_PROMPT.md` (historical; its Amendments box lists what is superseded). Current state: `docs/HANDOFF.md`. Tickets follow `docs/agents/TICKET_STANDARD.md`; agent rules are in `docs/AGENT_BRIEF.md`. **ADRs in `docs/adr/` override the brief where they conflict** (read them all first). The starting database schema is `docs/reference/schema_v0.sql`.

Key decisions already made (see ADRs):
- 0001: four repos (backend, frontend, landing, app); backend publishes `openapi.json`, clients generate their types.
- 0002: shipment state has one writer, `ShipmentCoordinator` (plain code + `SELECT … FOR UPDATE` + `version`). LangGraph only for short workflows; an approval ends a run, it never pauses one.
- 0003: global from day one. Jurisdiction logic lives in country packs (`app/packs/<iso2>/`, `_global` default). Imports and exports share one model (`trade_direction`). Production runs as regional cells; every query, key, message, object and vector carries `tenant_id`.
- 0004: every third-party service behind an interface in `app/clients/<service>/base.py` with a real implementation, a fake and a factory. Services and AI code never import vendor SDKs.
- 0005: Qdrant, one collection per data kind, `tenant_id` partitioned, only via `VectorRepository`.
- 0006: no Postgres enums, `FORCE ROW LEVEL SECURITY`, app role is not the table owner, UUIDv7, monthly partitions for large append-only tables, one Alembic head.
- 0007: RustFS for local S3 (MinIO no longer publishes images).
- 0008: layout and conventions follow `apollo-backend`: endpoint (thin) → service (returns schemas) → repository (only DB layer) → model; `api/deps/` assembles; `clients/<x>/{base,<vendor>,fake,factory}.py`.
- 0250: owner decisions, December 2026 (`docs/adr/0250-owner-decisions-2026-12.md`).

## Layout (ADR 0008)

```
app/main.py  api/{deps/, v1/router.py, v1/endpoints/, webhooks/}  services/  repositories/  models/
schemas/  clients/<service>/  core/  db/  workers/  ai/  packs/<iso2>/
alembic/  tests/ (mirrors app/; tests/integration/ needs Docker)  scripts/  Makefile
```

Adding a resource: `models/x.py` (mixins from `db/base.py`, `TenantMixin` for tenant data) → Alembic migration that also runs `tenant_rls_sql("x")` → `repositories/x.py` (`BaseRepository[X]`) → `schemas/x.py` (`XCreate`/`XUpdate`/`XRead`) → `services/x_service.py` → `get_x_service` in `api/deps/x.py` → `api/v1/endpoints/x.py` with `router` + `ROUTER_ORDER` (discovered; `router.py`, `models/__init__.py`, `core/copy/__init__.py` and `api/deps/__init__.py` are never edited, #799; strings go in `core/copy/x.py`) → tests at each layer + a row in the cross-tenant isolation test.

## Stack (do not swap without an ADR)

- Python 3.12, `uv` for dependencies, FastAPI, Pydantic v2, SQLAlchemy 2.x (async, asyncpg), Alembic
- PostgreSQL 16 (system of record, row-level security), Redis 7 (broker, cache, rate limits, locks)
- Celery 5 + Celery beat (RedBeat scheduler) for background work; FastAPI behind a load balancer, stateless
- LangGraph for short, bounded AI workflows (Postgres checkpointer for in-run resume only)
- Qdrant (separate deployment) for vectors only; Postgres stays the source of truth
- LLM providers: Anthropic Claude, OpenAI, Google Gemini, behind our own `ModelRouter`; TypeSafe AI "Jev" for fast, calibrated structured decisions, behind the same router
- Composio for Gmail, Outlook and WhatsApp Business connections
- Langfuse (self-hosted) for LLM tracing; OpenTelemetry for everything else
- S3-compatible object storage (RustFS locally, ADR 0007) for files
- Auth: Clerk (OIDC JWT) behind `AuthProvider`; roles and permissions live in our DB
- Frontend is a separate Next.js app (separate repo); this repo serves it a typed REST + SSE API

## Commands

```
uv sync                 # install
make up                 # docker compose: postgres, redis, qdrant, rustfs
make migrate            # alembic upgrade head (owner role)
make run                # uvicorn app.main:app --reload  → /api/v1/healthz, /api/v1/readyz, /docs
make worker / make beat # Celery worker (all queues) / RedBeat scheduler
make check              # the gate: ruff + mypy --strict + import boundaries + pytest
make openapi            # write openapi.json for the client repos
make api-coverage       # refresh docs/product/API_PLAN.md statuses from the live routes (ADR 0081)
uv run pytest evals -m eval   # LLM evals against golden sets (costs money; from M1)
```

## Hard rules

1. **Tenant isolation everywhere.** Every tenant-owned table has `tenant_id` and a Postgres RLS policy. Every request and every Celery task opens its transaction with `SET LOCAL app.tenant_id`. Every Qdrant query goes through `VectorRepository`, which always adds the tenant filter. Never query Qdrant or the DB around these layers.
2. **Nothing leaves the company without an approval** unless the tenant's autonomy policy explicitly allows that exact action type for that exact recipient class. Sending money, changing bank details, first contact with a new recipient and filing anything with a government system are never automatic.
3. **Untrusted content never drives actions.** Text from email, WhatsApp, PDFs and web pages is read only by "reader" model calls that have no tools and return typed data. Recipients, amounts and accounts come from master data, never from message text.
4. **Every side effect goes through the outbox** (`outbox` table, idempotency key, retry with backoff). No direct calls to Gmail, WhatsApp, carriers or ERPs from request handlers or graph nodes.
5. **Every AI output that becomes data carries evidence** (document, page, bounding box or quoted span), a confidence, and the model and prompt version that produced it.
6. **Deterministic first.** Rules, validators, check digits and lookups run before any model; models fill gaps and explain. Required documents are computed by the rule-pack engine, never by an LLM.
7. **User-facing strings never say "agent".** Say "AI", "AI analysis", "Suggested by AI", or name the job ("Document check", "Follow-ups"). Internal code may use "agent".
8. **Money** is `NUMERIC(18,4)` + ISO 4217 currency; never floats. **Quantities** always carry a unit. **Times** are `timestamptz` in UTC; render in the tenant's time zone.
9. **Nothing jurisdiction-specific in the core.** Tax ids, customs declarations, incentives, tariff digits, fiscal years and government workflows belong to a country pack. Government filings are always drafted, never automatic.
10. **No real customer data in the repo, fixtures, prompts or logs.** Use the synthetic generator in `evals/synth`.
11. **Verify library APIs before using them.** LangGraph, Composio, Langfuse, provider SDKs and Jev change often; read the current docs (web search or context7) and pin versions. Never invent an endpoint; if something can't be verified, build it behind an interface with a fake adapter and a `TODO(verify)` note.
12. **Every AI action has a manual twin.** A person can always do by hand what an AI feature or automation does, from the same screens, with AI switched off. Every AI feature sits behind a switch (`AI_ENABLED` + `AI_<FEATURE>_ENABLED`, and the workspace's own switches via `/ai/features`, ADR 0080): with a feature off no model is called, no automation proposes, AI-only endpoints answer 409 `ai_feature_disabled`, and the manual path keeps working. A new AI task names its feature in `tasks.yaml`; a new AI endpoint depends on `require_ai`.

## Working agreement

- Work is dispatched as tickets (`docs/agents/TICKET_STANDARD.md`, `docs/AGENT_BRIEF.md`). One ticket = one branch = one PR to `dev`. Run the scoped verification the ticket lists; the full gate runs on `dev`. Git flow: ticket branch, PR, `dev`, `stage`, `main`; agents do not push or merge.
- Small, reviewable commits. Tests in the same commit as the code. Validators and parsers are test-first.
- Record any architecture decision or deviation as an ADR in `docs/adr/NNNN-title.md`.
- Ask before adding a new infrastructure dependency or a paid service.
- Keep `README.md` and `.env.example` current.
- Type everything (`mypy --strict` on `app/`). No `Any` at module boundaries.
