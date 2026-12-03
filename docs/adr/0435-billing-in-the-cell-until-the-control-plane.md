# 0435 · Billing data in the cell until the control plane exists

- Status: accepted
- Date: 2026-12-03
- Extends: ADR 0003 §4 (billing belongs to the global control plane), 0004 (ports), 0006 (no
  enums, FORCE RLS), 0214 (AI meters; plans set the allowances later)
- Build Map: BM-206 · Screens: SET-16 · Migration: `0570`

## Context

EximFlow needs to say what it sells (plans, their prices per currency and what each includes) and
who bought what (one subscription per workspace) before the subscription lifecycle, the payment
provider, invoices, `GET /billing` and entitlement checks can be built. ADR 0003 §4 puts billing in
a thin global control plane next to the tenant directory, but the owner has parked cells, so there
is no control plane yet: today everything runs in one cell database. Prices are not decided
(GLOBAL_PLAN §5.10, owner decision 4); the merchant of record is not chosen.

## Decision

1. **Cell-hosted for now, shaped for the control plane.** Four tables live in the cell database
   (migration 0570):
   - `billing_plans`, `billing_plan_prices`, `billing_plan_entitlements`: global reference data
     (`reference_table_sql`). The app role can only `SELECT`; migrations, the seed and the ops
     script (separate ticket) write them as the owner role.
   - `workspace_subscriptions`: tenant-owned with FORCE RLS (`tenant_rls_sql`). A workspace reads
     its own row; nothing else.
2. **System-only writes.** No workspace member writes a billing row through the API. The
   subscription is written only by system code (the subscription lifecycle, provider webhooks, ops
   scripts) inside the tenant's RLS transaction with a system actor. Member-facing changes (change
   plan, billing email, cancel) are requests the lifecycle service validates and applies; they
   never map a request body onto the row.
3. **No business data.** The tables hold plan codes, money, dates, statuses, a billing email, a
   pointer to one of the workspace's tax registrations and opaque provider references. Nothing
   about shipments, parties or documents, so the tables can leave the cell without a data
   migration of business records.
4. **One row per workspace; history in audit and events.** `UNIQUE (tenant_id)` rather than a
   partial unique on live rows. A cancelled workspace keeps its row (status `cancelled`) and is
   reactivated in place, so "the workspace's subscription" is always one indexed read with no
   status filter, and the row lock in `get_mine(lock=True)` serialises every lifecycle step for a
   workspace. Plan changes, cancellations and reactivations are recorded by the lifecycle service
   in `audit_log` and `events` (old and new values), which is where history belongs in this
   codebase; a second "history" shape in the subscription table would duplicate it.
5. **Provider-agnostic (ADR 0004).** `provider` is one of `fake|stripe|razorpay|paddle`
   (`BillingProviderKey`); `provider_customer_id` and `provider_subscription_id` are opaque
   strings, unique per provider when set. No vendor field names appear in our tables.
6. **Money and keys.** Prices are rows per plan, currency and `effective_from` (NUMERIC(18,4) +
   ISO 4217), never a JSON blob of floats; the price on a date is the row with the latest
   `effective_from` on or before it. Entitlement keys are typed and CHECKed against
   `BillingEntitlementKey`: `seats_included` and `meter:<m>` hold a quantity per month in
   `int_value` (NULL = unlimited / no allowance), `feature:<key>` holds a `bool_value`. A unit test
   fails when a `Meter` is added without its `meter:` key, so a new meter cannot be forgotten.
7. **Placeholders.** Migration 0570 seeds `starter`, `growth` and `scale` (monthly) with USD and
   INR prices and their seats and meter allowances, every row marked
   `placeholder: owner sets real prices`. The owner sets real prices through the ops script.

## Moving to the control plane

When the control plane exists, the three reference tables move whole (they have no tenant data)
and become the control plane's catalogue, replicated read-only to cells. `workspace_subscriptions`
rows move keyed by `tenant_id` (UUIDv7, globally unique, ADR 0003 §4); the cell keeps a read
replica of its tenants' rows (or asks the control plane) for entitlement checks. Because only
system code writes these tables and no business table references them, the move changes the
writers' connection, not the API. `tax_registration_id` points at a cell table
(`company_registrations`); at the move it becomes a copied snapshot (country, type, number) on
the subscription, which the control plane needs for our own invoices anyway.

## Out of scope

Real prices (owner decision), tax on our own service and invoices (the tax-rules and invoice
tickets; hard rule 9: nothing jurisdiction-specific here), the provider port and webhooks, the
lifecycle and its timers, `GET /billing`, entitlement checks, and applying plan entitlements to
`ai_usage_allowances` (the lifecycle ticket).

## Consequences

- Every E13 ticket builds on these table and column names, the enums in
  `app/core/billing_constants.py` and the repository methods in `app/repositories/billing.py`.
- `test_rls_all_tables` declares `billing_plan*` as reference data, and checks forced RLS on
  `workspace_subscriptions` like every tenant table.
- Yearly plans are separate plan codes (one interval per plan); none are seeded yet.
- A webhook arrives without a tenant. Under RLS, `by_provider_subscription` finds a row only
  inside that tenant's transaction, so migration 0570 also adds
  `tenant_for_provider_subscription(provider, provider_subscription_id)`: a SECURITY DEFINER
  function owned by the scheduler role that returns the tenant id only (the ADR 0009 §6 pattern of
  `tenant_for_composio_account` and `tenant_for_tally_bridge_key`). The provider ticket calls
  `WorkspaceSubscriptionRepository.tenant_for_provider_subscription` in a session without a
  tenant, then opens that tenant's transaction to read and change the row.
- `tax_registration_id` is a plain FK, like every FK in the codebase. FK checks bypass RLS, so the
  database alone would accept another workspace's registration id; the lifecycle service must
  load the registration in the tenant's own session before it sets the pointer.
