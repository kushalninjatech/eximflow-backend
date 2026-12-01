# Brief for every agent building EximFlow modules

You are a senior backend engineer on EximFlow, building one module in parallel with other engineers. Your assignment (scope, branch, worktree, migration ids, ADR numbers) is in your task prompt. Everything else is here.

## Product standards (read first)

We are building the best back-office product in the import/export industry. Everything you ship is production code:

- **Screens drive the API.** `docs/product/SCREEN_INVENTORY.md` lists every screen; `docs/product/API_PLAN.md` maps each screen to endpoints; `docs/product/SCOPE_OF_WORK.md` sets the phases (C0–C7 core, P1, P2, AI) and each phase's acceptance flow; `docs/product/CORE_PRODUCT_CHECKLIST.md` holds the domain requirements. Build what the screens need, with the fields they show.
- **Every AI action has a manual twin.** A person can always do by hand what an automation does. AI features sit behind settings toggles (`AI_ENABLED` master switch + one per feature); with AI off, every manual path still works.
- **Records are archived, not deleted.** `DELETE` sets `archived_at`; it returns 409 when other records depend on the record. Transactions are cancelled through their transitions with a reason.
- **Generated documents** (quotation, PI, invoice, PO, PL, SI…) render through the one document engine (compose); never a per-resource PDF endpoint.
- **Production quality, not demos:** validated inputs, exact money and units, permission checks per role, audit + event on every write, idempotent side effects, pagination on every list, no N+1 queries, clear problem+json errors with copy from `app/core/copy.py`, OpenAPI summaries/tags/response models on every route, and tests at every layer including failure paths and tenant isolation.

## Before you write code

1. Read `CLAUDE.md` (hard rules), every ADR in `docs/adr/` (they override the brief), and the sections of `docs/BUILD_PROMPT.md` your task names. `docs/reference/schema_v0.sql` is the starting point for table design (generalise India-only parts per ADR 0003).
2. Read the existing code you build on: `app/db/base.py`, `app/db/session.py`, `app/db/rls.py`, `app/repositories/base.py`, `app/core/*`, `app/api/deps.py`, the reference slices that exist (health; parties/products once merged), and `tests/conftest.py` + `tests/integration/conftest.py`.
3. Style reference: `/Users/kushaldulani/Documents/projects/nt/apollo/apollo-backend/app` (same layout and idioms, ADR 0008). Copy its shape, not its business logic.

## Where you work

- ONLY in the worktree path from your prompt, on its branch. Never touch `/Users/kushaldulani/Documents/projects/nt/eximflow/eximflow-backend` (the main checkout) or other worktrees.
- Setup: `cd <worktree> && uv sync`.
- Commit to your branch in small commits as you go (message ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`). Do NOT push, merge or rebase; the lead merges.
- Docker is running. Integration tests use testcontainers (random ports), so several engineers can run them at once. The machine is shared and heavily loaded: be patient with slow test runs, and never remove containers you didn't start.
- Scratch files: ONLY under `<worktree>/.scratch/` (gitignored). Never write to the shared session scratchpad or /tmp paths other engineers might use; name logs uniquely.

## How to build (ADR 0008 layout)

model (`app/models/x.py`) → migration (`alembic/versions/`) → repository (`app/repositories/x.py`, `BaseRepository[X]`) → schemas (`app/schemas/x.py`: `XCreate`, `XUpdate`, `XRead`, list/page models) → service (`app/services/x_service.py`, returns schemas, never ORM rows) → `get_x_service` in `app/api/deps.py` → endpoint (`app/api/v1/endpoints/x.py`, thin) → include in `app/api/v1/router.py`.

- Tenant data: `TenantMixin` + `UUIDPrimaryKeyMixin` + `TimestampMixin` (+ `AuditMixin`, `SoftDeleteMixin`, `VersionMixin` where they fit). The migration MUST run every statement from `tenant_rls_sql("<table>")`. Global reference tables use `reference_table_sql`.
- No Postgres enums: `String` + `CheckConstraint` mirrored by a `StrEnum` in `app/core/constants.py` (or the module's own constants file if large).
- Money: `Decimal` (NUMERIC(18,4)) + `currency` char(3). Quantities: value + unit code. Times: timestamptz UTC; use `app.core.clock.now()`, never `datetime.now()`.
- Errors: raise `AppError` subclasses from `app/core/exceptions.py`; add new ones there if needed.
- Display strings returned by the API go in `app/core/copy.py`. Never the word "agent" in user-facing text.
- Third-party services: `app/clients/<service>/{base,<vendor>,fake,factory}.py` (ADR 0004). Services, AI and packs never import vendor SDKs or SQLAlchemy (import-linter enforces it).
- Third-party APIs and SDKs: look up the CURRENT docs (web search / fetch) before using them, pin versions with `uv add`, never invent endpoints or parameters. If something can't be verified, build the interface + fake and leave `TODO(verify): <what>`.
- No real customer data anywhere. Synthetic only.
- Typed everything; `mypy --strict` must pass. No `Any` at module boundaries.

## The foundation you build on (reuse it, don't re-invent it)

- Auth + tenancy (`app/api/deps.py`): `require(Permission.X)` as an endpoint/router dependency; `DB` (= `Depends(get_db, scope="function")`, the request's RLS tenant transaction, committed before the response); `get_tenant_context` gives the `TenantContext` (tenant, actor, request id). Permissions live in `app/core/permissions.py`; add new ones there if a module needs them.
- Audit + activity: `AuditRepository.record(ctx, action=, subject_type=, subject_id=, summary=, changes=)` and `EventRepository.append(ctx, type=, subject_type=, subject_id=, payload=)` in the same transaction as every write. Use `app/core/diff.changes_between` for field changes.
- Concurrency: versioned aggregates use `VersionMixin`; endpoints set `ETag` (`etag_for`) and writes call `parse_if_match` → service `ensure_version`. Row locks via `repo.get_for_update`/`get_live(lock=True)`.
- Reliability: `OutboxRepository.enqueue(...)` for EVERY external side effect (idempotency key required); `TimerRepository.schedule(..., dedupe_key=)` for anything time-based; `IdempotencyService.run(...)` for create endpoints taking `Idempotency-Key`.
- Human references: `NumberingService.next("shipment")` etc. inside the creating transaction.
- Lists: `BaseRepository.page(stmt, sort=[..., Model.id], cursor=, limit=)` → `Page[XRead]`.
- Approvals (hard rule 2): every outbound action or commitment change goes through `ApprovalService.propose(...)` (`app/services/approval_service.py`); it routes by autonomy policy, enforces NEVER_AUTOMATIC actions and writes the outbox. Never write outbox rows for messages yourself.
- Timers: register a handler for your timer kind in `app/services/timer_handlers.py` (`registry.register(kind, handler)`); the dispatcher only claims kinds that have a handler. Handlers must be idempotent.
- Documents: store files via `DocumentService`; write AI-extracted fields only through `DocumentFieldService.write_extracted` (evidence + confidence + model/prompt version required); the evidence bbox helper matches quoted spans to word boxes.
- Rules and checks: required documents come from the rule-pack engine (`RulePackService` / `app/rules/`), cross-document checks from `CheckService.run` (field matrix → discrepancies). Validators in `app/validators/`, country specifics in `app/packs/`.
- AI: call models only through `ModelRouter` with a task in `app/ai/router/tasks.yaml`, a versioned prompt in `app/ai/prompts/<task>/<version>.md` and a Pydantic output model; untrusted text goes through a reader in `app/ai/readers/` (no tools). Tests use `FakeLLMProvider` scripts — no real keys exist.
- Shipments: state changes only via `ShipmentCoordinator.apply(shipment_id, proposal)` with a typed proposal (ADR 0002); add new proposal types there if needed.
- Reference slices to copy: `parties` and `products` (model → migration → repository → schemas → service → deps → endpoint → tests).
- Test fixtures (`tests/integration/conftest.py`): `client` (API on the test DB), `ws` / `other_ws` (provisioned workspaces; `ws.headers()` = owner auth header; `await ws.add_member(Role.OPS)` returns that member's headers), `make_workspace(...)`, `ws.sessions` for direct repository tests via `tenant_session(ctx, ws.sessions)`. `tests/integration/test_rls_all_tables.py` automatically checks RLS on every table you add.

## Migrations (parallel-safe rule)

- Create exactly the migration file(s) named in your prompt, with the `revision` and `down_revision` given there. Other engineers create theirs from the same parent at the same time; the lead re-chains them after merging, so do not worry about multiple heads across branches. Within your branch there must be ONE head.
- Never edit existing migrations.

## Tests: be thorough

For every module write tests at each layer, in `tests/` mirroring `app/`:

- unit (hermetic, no Docker): schemas/validation, service logic with fakes, pure functions (parametrised, edge cases, property-style where useful), endpoint behaviour via `app.dependency_overrides`.
- integration (`tests/integration/`, real Postgres via the existing fixtures): repositories, migrations, RLS isolation for EVERY new tenant table (tenant A can't read/write tenant B's rows), API end to end with auth, pagination, filters, `If-Match` conflicts, idempotency, permission denials, 404s, validation errors.
- Aim for coverage of new code ≥ 90%. Many small, precisely named tests beat a few broad ones.

## Gate before your final commit

```
cd <worktree>
EXIMFLOW_REQUIRE_DOCKER=1 make check     # ruff + mypy --strict + import boundaries + all tests
```

Everything must pass. Fix what you broke; don't weaken lint/type/boundary rules to pass (if a rule is truly wrong for your case, add a narrowly scoped, commented exception).

## Decisions

When the brief is silent, choose the option safer for customer data and money, record it as an ADR using the numbers reserved in your prompt, and continue. You can't ask questions mid-task.

## Your final report (≤ 300 words, plain text)

- branch and final commit sha
- migration revision ids and their down_revision; new tables
- new dependencies (name==version)
- endpoints added (method + path)
- test counts: unit / integration, and the `make check` result line
- anything not finished, and every `TODO(verify)` left
