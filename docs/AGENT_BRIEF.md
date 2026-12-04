# Brief for every agent building EximFlow modules

You are a senior backend engineer on EximFlow, working one ticket in parallel with other engineers. Your assignment is a GitHub issue written to `docs/agents/TICKET_STANDARD.md`: outcome, contract, the files you own, reserved ids, acceptance criteria, verification commands, dependencies and stop conditions. The issue wins over this brief where they differ; this brief and `CLAUDE.md` cover everything the issue doesn't repeat.

**Working loop:** read the issue → run its pre-flight checks → read the files it names → build in the order of its plan → write the tests for every AC → run every verification command → commit → write the PR description from `.github/pull_request_template.md` as your final report. Keep going until every AC is proven by a passing test you ran; only stop early for a stop condition, and then say exactly why.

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

- ONLY in the worktree path from your ticket, on its branch `t/<issue#>-<slug>` (created from `dev`). Never touch `/Users/kushaldulani/Documents/projects/nt/eximflow/eximflow-backend` (the main checkout) or other worktrees.
- Edit only the files your ticket lists under *Owns*, plus delimited append-only blocks (`# --- #<issue> <title>`) in the files it lists as append-only. Never edit the single-writer files in TICKET_STANDARD §5.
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

- Create exactly the migration file(s) named in your ticket, with the `revision` and `down_revision` given there. Other engineers create theirs from the same parent at the same time; the lead re-chains them after merging, so do not worry about multiple heads across branches. Within your branch there must be ONE head.
- Never edit existing migrations.

## Tests: be thorough

For every module write tests at each layer, in `tests/` mirroring `app/`:

- unit (hermetic, no Docker): schemas/validation, service logic with fakes, pure functions (parametrised, edge cases, property-style where useful), endpoint behaviour via `app.dependency_overrides`.
- integration (`tests/integration/`, real Postgres via the existing fixtures): repositories, migrations, RLS isolation for EVERY new tenant table (tenant A can't read/write tenant B's rows), API end to end with auth, pagination, filters, `If-Match` conflicts, idempotency, permission denials, 404s, validation errors.
- Aim for coverage of new code ≥ 90%. Many small, precisely named tests beat a few broad ones.

## Gate before your final commit

Run the verification commands in your ticket (TICKET_STANDARD §6): ruff, mypy, import boundaries, the ticket's test paths plus the RLS-all-tables and migration tests, and the generated-file checks. Do **not** run the full suite (`make check`, ~17k tests, ~50 minutes): the machine allows only a few at once, and the orchestrator runs it on `dev`.

Everything you run must pass, and you paste the tail of each output in your PR description. Fix what you broke; never modify, delete, skip or xfail an existing test, and never weaken lint/type/boundary rules to pass. If an existing test conflicts with your ticket, stop and report it.

## Decisions

When the ticket and brief are silent on a product detail, choose the option safer for customer data and money, record it (an ADR if the ticket reserved a number, otherwise under "Decisions I made" in the PR description) and continue. When the ticket contradicts the code or an ADR, a needed change is outside *Owns*, a dependency is missing, or a check can only pass by weakening a test: stop and report (the ticket's stop conditions).

## Lessons from review (apply them every time)

These came up in reviewed PRs; reviewers check each one. Also read `docs/agents/LESSONS.md` (problems already solved; if you get stuck and solve something new, add an entry there in your PR and say so in the PR description).

- **Never assert the exact set of a pack's facts, keys, parameters, notes, treatments or declarations** in tests: assert yours are present (`>=`); later tickets add more. If `tests/packs/test_coverage.py` EXPECTED or `tests/packs/pack_baseline.py` ROW_FLOOR fails only because your pack got deeper, don't stop and don't edit them: report the new values in the PR.

- **Status before version.** In a write, refuse a closed or wrong-status record (409 with its code) *before* `ensure_version`, so repeating an action with the old ETag still gets the meaningful 409, not 412. Copy the order in `outgoing_payment_service._locked`.
- **Archived rows need the guard.** Any list or read that takes `include_archived` calls `ensure_can_see_archived(permissions, include_archived)` (`app/services/record_support.py`).
- **Append-only means a delimited block at the end.** In `deps.py`, `router.py`, `copy.py`, `models/__init__.py`, `core/numbering.py`, `timer_handlers.py` and similar shared files, put your lines (imports too, as local imports inside your block if needed) in one `# --- #<issue> <title>` block at the end of the file or of the dict/list you extend. Never insert into the middle of an existing list or import block.
- **New subject kinds** (a record type with comments/files/tasks) are added to every subject CHECK, including `desk_cases`, by reading the live CHECK values from the catalog in the migration (see migration 0461), and to `app/core/subjects.py` + `app/repositories/subjects.py`.
- **New timer kinds** get a `TIMER_KIND_LABELS` entry so dead letters read well, and every registry you extend (timer kinds, permissions, event types, subject kinds, notification kinds) has an inventory test that lists them exactly — find it (`grep -rn "<an existing kind>" tests`) and run/update it (e.g. `tests/integration/shipments/test_cutoff_reminders.py::test_default_registry_handles_cutoff_reminders`).
- **Validate inputs to the ticket's error codes**: if the ticket names a code for bad input (e.g. a currency), validate in the service and raise that code; don't let a generic schema regex answer first. Amounts respect the currency's minor units.
- **Tasks for a team, not a person**, when the ticket says "a task for finance": assign by role/permission as existing timers do, not to `created_by`.
- **Reuse shared schema types** (`app/schemas/money.py`: `Money`, `Notes`, `Reason`, `CurrencyCode`) instead of redefining them.
- **Test through the real machinery**: timers via `TimerDispatchService.fire_due`, idempotency by redelivery, stale-ETag paths, permission denials for each role the ticket names.

## Your final report = the PR description

Fill `.github/pull_request_template.md`: `Closes #<n>`, what changed, AC → test table, the tail of every verification command, files outside *Owns* (should be none), migration and reserved ids used, new dependencies, decisions you made, every `TODO(verify)` left, and what you noticed but didn't do. Add the branch name and final commit sha at the top. Do not push, merge or rebase: the orchestrator pushes your branch and opens the PR.
