# Foundation building blocks (reuse, do not re-invent)

Moved from `docs/AGENT_BRIEF.md` to keep the brief small. Read only the bullets your ticket uses. Style reference: `apollo-backend/app` (ADR 0008); table design starts from `docs/reference/schema_v0.sql`.


- Auth + tenancy (`app/api/deps/base.py`, re-exported by `app.api.deps`): `require(Permission.X)` as an endpoint/router dependency; `DB` (= `Depends(get_db, scope="function")`, the request's RLS tenant transaction, committed before the response); `get_tenant_context` gives the `TenantContext` (tenant, actor, request id). Permissions live in `app/core/permissions.py`; add new ones there if a module needs them.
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

## Tests (each layer)



- unit (hermetic, no Docker): schemas/validation, service logic with fakes, pure functions (parametrised, edge cases, property-style where useful), endpoint behaviour via `app.dependency_overrides`.
- integration (`tests/integration/`, real Postgres via the existing fixtures): repositories, migrations, RLS isolation for EVERY new tenant table (tenant A can't read/write tenant B's rows), API end to end with auth, pagination, filters, `If-Match` conflicts, idempotency, permission denials, 404s, validation errors.
- Aim for coverage of new code ≥ 90%. Many small, precisely named tests beat a few broad ones.

