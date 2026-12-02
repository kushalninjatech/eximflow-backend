# 0214 · AI usage meters and allowances

- Status: accepted (the meters and allowances; prices stay the owner's decision, ADR 0210 §14 item 4)
- Date: 2026-12-02
- Implements: ADR 0210 §9 (proposed), `docs/plans/AI-agentic.md` §3 N8, §8 and AG1.4
- Amends: ADR 0080 §2 (a fifth reason, `allowance_exhausted`) and ADR 0026 (a route reason of the
  same name)
- Migration: `0123` (down `0057`)

## Context

ADR 0210 decided "meters, not prices": nine meters recorded per workspace, plan allowances with a
workspace choice at 100%, and internal cost for margin reporting. Nothing on `main` counted AI
use: `ai_runs` (ADR 0015) records model calls and their cost, but a model call is not what a
customer buys (a 3-page document is three pages whether it took two calls or five), runs include
shadow runs, evals and deferrals that must never be billed, and a redelivered Celery task can
repeat a run. Billing (C0) has no provider yet, so nothing may assume one.

## Decision

### 1. The meters (`app/core/ai_usage.py`)

The nine meters of ADR 0210 §9 with their units: `document_pages_read` (page),
`messages_analysed` (message), `ai_drafts` (draft), `autonomous_actions` (action),
`assistant_questions` (question), `voice_minutes` (minute, steps of 0.1, rounded up),
`ai_managed_records` (record-month), `external_agent_calls` (call), `tracked_containers`
(container-month). All nine are in the CHECK constraints now, so later waves add no migration.

Quantities are exact `Decimal` (NUMERIC(18,4)); a float, zero, a negative or a value finer than
the meter's step is refused as a bug.

### 2. Counting is idempotent and happens with the work

`UsageMeter.on(ctx, session).record(meter, quantity, idempotency_key, *, feature, subject_type,
subject_id, ai_run_ids, occurred_at)` runs **inside the transaction that finishes the counted
work**, so a rollback uncounts it. Keys are built by `usage_key(meter, *ids)` from ids only and
start with their meter. Within one transaction:

1. `pg_advisory_xact_lock(hashtextextended('ai_usage:<tenant>:<key>'))` serialises writers of one
   key (a unique constraint on a partitioned table must include the partition key, which a
   redelivery would not reproduce);
2. a look-up of the key across partitions (index `(tenant_id, idempotency_key)`): seen → nothing
   is added and `duplicate=True` is returned;
3. the period's `ai_usage_monthly` row is created if missing and locked; the overage of this event
   is computed against the allowance (`overage_for`), the event is inserted and the running totals
   are updated.

Lock order is always key → monthly row, after whatever the caller holds; nothing takes a caller's
locks after a monthly row, so there is no cycle.

Where each meter is counted, and its key (`app/services/ai_usage_emitters.py`):

| Meter | Counted in | Key |
|---|---|---|
| `document_pages_read` | `ExtractionRunner._finish`, status `succeeded` or `needs_review`, quantity = pages read | extraction run id |
| `messages_analysed` | `IntakeGraph._persist`, any card except `deferred` | message id |
| `assistant_questions` | `PurserService._store_answer`, status `complete` | answer id |
| `autonomous_actions` | `OutboxDispatcher` when an item with `automatic: true` is marked sent (its undo window passed) | outbox item id |
| `tracked_containers` | `TrackingService.ingest` once Live tracking applies data (feature on, shipment not closed) | shipment + opaque(container) + period |
| `ai_drafts`, `voice_minutes`, `ai_managed_records`, `external_agent_calls` | stub emitters, wired by AG2–AG4 | draft / transcript / record + period / call id |

A redelivered task, or a second worker resuming the same extraction run, builds the same key and
counts nothing. Shadow runs, evals, regulatory watch and deferred or failed runs are never counted:
the emitters sit only on the outcomes above. Events carry ids, counts, the feature and the AI run
ids, never message text, document content or names (container numbers enter keys as a SHA-256
prefix).

`tracked_containers` counts only when Live tracking *applies* data, not when a provider
subscription merely delivers it: with the feature off, tracking events are stored and shown and
no usage is recorded (AI off means no usage events). The provider's own per-container charge, if
any, is a plan matter.

### 3. Periods are local calendar months, stamped once

A period is the calendar month in the workspace's time zone (`tenants.timezone`) — what the owner
sees as "this month". It is computed when the event is recorded and stored on the event, so a
later time-zone change never moves past usage between months. `ai_usage_events` is partitioned by
UTC month on `occurred_at` (ADR 0006; `ensure_ai_usage_partitions`, run by the maintenance task);
a period and a partition may differ by a few hours at the edges, which only the rollup and the
export care about, and both select by `period`.

### 4. Allowances, the 80% notice and the two behaviours

`ai_usage_allowances` holds, per meter, `included_quantity` (NULL = no allowance) and `behaviour`
(`pause`, the default, or `continue`). The plan sets `included_quantity` (billing later;
`scripts/ai_allowances.py` until then; never a workspace endpoint). The workspace chooses the
behaviour on screen AI-14 (`PUT /ai/usage/allowances/{meter}`, owners and admins, audited).

- **Notices.** When a record takes the period's usage to ≥ 80% (and again to ≥ 100%) of a
  positive allowance, the meter appends `ai_usage.allowance_warning` / `ai_usage.allowance_exhausted`
  once per period and meter (`warned_at` / `exhausted_at`). The notification rules turn them into
  an `ai_allowance` notification for members with `settings:manage` (in-app; email per their
  preferences). Notices are written as the system, so a person whose Purser question crossed the
  line is told too. Changing the allowance re-arms the notices the new allowance puts back under.
- **`pause`.** Once used ≥ included, the meter's features stop with the reason
  **`allowance_exhausted`** — a new fifth `FeatureReason` (ADR 0080 §2), checked after the four
  switch reasons by `decide(...)`, so every existing gate applies it unchanged: `require_ai`
  (409 `ai_feature_disabled` with `reason: allowance_exhausted`, e.g. `POST
  /documents/{id}/extract`), `AIFeatureGate` in workers (a queued reading closes `skipped` with
  that reason; an inbound message stays unanalysed), `feature_enabled` in timers and tracking, the
  router's `FeatureGate` backstop (no `ai_runs` row, no provider call), and `GET /ai/features`
  shows it. A run already under way when the allowance runs out is closed `skipped` the same way.
  Manual twins carry on. It clears by itself when the period ends or the allowance changes.
  Which features a meter pauses is `MeterSpec.pauses`; keys of features later waves add (desks,
  `voice_notes`, `external_agents`, `form_drafts`) take effect when those keys exist.
  `autonomous_actions` has no feature: while it is paused, a proposal `decide_route` would have
  run automatically is routed to a person instead, with route reason `allowance_exhausted`.
- **`continue`.** Nothing stops; each event records the part beyond the allowance as
  `overage_quantity`, summed on the monthly row. Under `pause` an event can still carry overage
  (the item that crossed the line); whether that is charged is a pricing matter.

The check is one query (allowances ⋈ monthly ⋈ tenants for the zone) per gate decision, made only
when the deployment allows the feature.

### 5. Monthly rollup and internal cost

`ai_usage_monthly` is kept in step by every record, which makes allowance checks one row read and
the overage exact. The nightly `eximflow.ai_usage.rollup_scan` fans out
`eximflow.ai_usage.rollup_tenant`, which recomputes this period and the previous one from their
events (logging any drift) and adds `cost_usd`: the model cost of the distinct `ai_runs` the
events name (ADR 0015). Each monthly row is locked before its events are summed, so the rollup is
safe alongside live recording. `cost_usd` is internal and never returned by the API.

### 6. API (screen AI-14) and the cost report

- `GET /ai/usage?period=2027-01` — every meter: used, included, remaining, overage, percent,
  status (`no_allowance|within|warning|exhausted`), behaviour, whether it is paused now, the
  features it pauses; and the paused feature keys. With AI off (or no usage) every meter reads
  zero.
- `GET /ai/usage/export?period=&meter=` — the period's events as CSV (time, period, meter, unit,
  quantity, overage, feature, subject type and id). Capped at 100,000 rows (409
  `ai_usage_export_too_large`: export one meter at a time).
- `PUT /ai/usage/allowances/{meter}` `{behaviour}`.

All three need `settings:manage` (owners and admins): usage and overage are billing information.
Meters only — no prices and no cost.

`scripts/ai_cost_report.py` (our staff) shows per tenant: per meter the quantity, events, model
cost, cost per unit and, with a prices file, revenue and margin; per job (task) the runs and cost,
metered or not; and an alert when a meter's cost per item rises ≥ 50% week over week
(`--fail-on-alert` exits 2 for cron). The ops console (AG6) will reuse `app/services/ai_cost_report.py`.

## Consequences

- Every AI job a later wave adds names its meter and calls one emitter in the transaction that
  finishes its work; the stubs fix the keys now (AG2 drafts and desks, AG3 voice, AG4 external
  calls). A job that cannot name its meter is not billable by design (shadow, evals).
- Gates do one more indexed query per decision; test doubles of `AIFeatureSettingRepository` need
  `paused_features(at)` (the in-repo fakes have it).
- A hot monthly row per (tenant, period, meter) serialises recording for one meter of one
  workspace for the length of the counted transaction's tail; at small-business volumes this is
  milliseconds. If it ever matters, recording can move to append-only with the rollup as the only
  writer of totals and the allowance check reading a cached sum.
- Downgrading 0123 deletes `ai_allowance` notifications and maps approvals routed
  `allowance_exhausted` to `conditions_not_met` before narrowing the constraints.

## Not decided here

Prices per meter, plan contents and which meters are billed (owner decision 4); whether
`needs_review` re-reads by a person are charged (the meter records them; pricing may exempt them);
the billing provider (C0).
