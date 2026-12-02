# 0212 · Shadow mode, comparators and accuracy measurement

- Status: accepted (implements ADR 0210 §6, which is proposed; AG1.2 `shadow-mode`)
- Date: 2026-12-02
- Amends: ADR 0080 §2 (a feature's state gains a mode), ADR 0080 §4 (the router backstop),
  ADR 0026 (`ApprovalService.propose` takes a shadow sink), ADR 0046 (a shadow reading)
- Migration: `0121` (down `0073` after integration)

## Context

ADR 0210 §6 decides that every AI job can run in **shadow**: on real events, calling models, but
writing only what it *would* have done, later compared with what a person did by hand. Autonomy
gates (ADR 0210 §5.1, AG1.3) read the measured agreement; customers see per-job accuracy with
intervals. The core property is that in shadow nothing an AI job produces reaches a record, an
approval or the outbox, and staff see exactly what they see with the feature off.

## Decision

### 1. Modes

- `AIMode` = `off < shadow < on` (`app/core/ai_features.py`). The effective mode is the strictest
  of the deployment default `AI_DEFAULT_MODE`, the deployment's per-feature switch, the
  workspace's `all` switch and the workspace's feature switch.
- `ai_feature_settings.mode` (`off|shadow|on`, NULL on rows written before modes: `on` when
  enabled); a CHECK keeps it equal to `enabled` (`off` ⇔ not enabled). `PUT /ai/features/{key}`
  takes `{enabled}` (ADR 0080) or `{mode}`; `enabled: true` means `on`.
- **`enabled` means `on`.** Every existing check (`require_ai`, worker and timer gates) therefore
  treats shadow as off: a code path that is not shadow-aware can never show or write anything.
  AI-only endpoints answer 409 `ai_feature_disabled` with reason `shadow_for_workspace` /
  `shadow_for_deployment` ("measuring in the background").
- Only features whose jobs run in shadow accept it (`SHADOW_FEATURES`: smart inbox, document
  reading, follow-ups, collections, freight quotes, live tracking). `PUT …{mode: shadow}` on any
  other feature is 409 `ai_shadow_unsupported`; when `all` or the deployment puts one in shadow it
  is **off** (reason `shadow_unsupported`): Purser, memory, skills, document check, drafting and
  import mapping are interactive or write by design and have no unseen form yet.
- **Allowances (ADR 0214).** A used-up `pause` allowance stops a feature that would be `on`
  (mode `off`, reason `allowance_exhausted`); it never stops shadow, which is not billable and
  consumes no allowance. Switches that are off come first, then shadow, then the pause. In
  `ApprovalService.propose` the paused automatic-actions downgrade (`allowance_exhausted`) applies
  before the shadow branch, so a shadow run records the route the proposal would really have taken.
- `AI_DEFAULT_MODE` defaults to `on` in code (local development and the existing AI suites run
  unchanged); design-partner cells set `shadow` in their environment.

### 2. The router backstop

A task whose feature is in shadow may call a model only inside `shadow_scope(job)` for that
feature (`app/core/shadow.py`, a context variable). Anything else raises `AIFeatureDisabledError`
before any `ai_runs` row or provider call. Shadow model calls are recorded in `ai_runs` as usual
(their ids go on the shadow run). `UsageMeter.record` (ADR 0214) records nothing while
`current_shadow()` is set (ADR 0210 §9: shadow is never billable), and the shadow paths that run
outside a scope (a shadow reading's finish, tracking in shadow) skip their meters explicitly.

### 3. Sinks and the seven jobs

`ShadowSink.record(ShadowRunCreate)` is the only thing a job writes in shadow
(`app/services/shadow/sink.py`): `DbShadowSink` writes `shadow_runs` in the caller's transaction,
deduplicated per job output (a partitioned table can't have a unique index without its partition
key, so writers of one key are serialised with a transaction advisory lock). Where each job meets
it:

| Job (`ShadowJob`) | Feature | Shadow path |
|---|---|---|
| `document_reading` | document reading | queued as an extraction run with trigger `shadow`; `DocumentFieldService.write_extracted(shadow=sink)` runs the same registry, evidence and validator checks and records the fields (status each would get) instead of writing them; no check, no event; the run is hidden from the document (`latest`, document types) |
| `intake_linking`, `intake_intent` | smart inbox | the graph runs every node up to classification; a shadow persist records the link decision and the card (intent, holds it would apply, suggestions); no analysis row, no thread change, no commitment, requirement, document or approval; the English rendering is not stored |
| `follow_ups` | follow-ups | the real chase runs in a **dry run**; reminders `ApprovalService.propose` would have created are collected |
| `buyer_updates` | live tracking | events are stored as with the feature off; the automations run in a dry run; buyer updates are collected |
| `payment_matching` | collections | started by intake when a message is a payment advice (`eximflow.shadow.payment_advice`); the suggestion is read-only already |
| `freight_quote_reading` | freight quotes | started by ingest when a forwarder with a requested quote replies (`eximflow.shadow.freight_quote`); `parse_reply` runs in a dry run |

- **`ApprovalService(shadow=sink, shadow_job=…)`**: `propose` resolves the recipient, scans the
  content and decides the route exactly as before, then records a `ProposalShadowOutput` (route,
  reason, recipient class, flags, payload) and returns an outcome with `shadow_run_id`; no
  approval, timer, outbox item, audit entry or event. Its unsaved approval must not be kept
  (Follow-ups store no approval id when `shadow_run_id` is set).
- **Dry run** (`app/db/dry_run.py`): a SAVEPOINT that is always rolled back and drops the
  after-commit callbacks registered inside it, so an event appended there is never published.
  The job runs its real code; everything it wrote disappears; only the collected runs are written
  afterwards. Follow-ups are keyed on the follow-up's own stable key, so each item is measured once
  at its first reminder (the escalation ladder is not simulated). The daily missing-document scan
  timer is still scheduled (it is deterministic bookkeeping).
- With the feature **on**, nothing changes (the existing AI suites pass unchanged). With it
  **off**, no job runs, no model is called and no shadow row is written.

### 4. Comparators (deterministic)

`app/services/shadow/comparators/` — `observe` (read-only queries keyed by trusted ids from the
run's context) and a pure `compare` returning a verdict (`match|partial|miss|false_positive|
no_human_action`), per-field scores and `critical_error`, or "keep waiting" until the job's
observation window (`OBSERVE_WINDOW`) ends:

- Document reading: per field against what the person typed (normalised values, else text
  ignoring case and spacing); compared once every read field is entered, the person stopped for
  two days, or the window ends. Critical: a field that would have been auto-accepted with a wrong
  value.
- Linking: same record. A wrong auto-link is a critical error; "no link needed" against an
  auto-link is a false positive; an unsure decision matching the person's choice is partial.
- Intent: the person's next action (enquiry, payment, sales order, document filed from the
  message, reply) mapped to intents.
- Follow-ups: a message the person sent the same party themselves (approval automation `manual`,
  ADR 0096) within ±24 h → match, later → partial; the item arriving first → false positive.
- Buyer updates: a person's update within ±24 h → match, later → partial; none in the window →
  **false positive** (silence counts against the AI: gates read this rate, and only an update a
  person would also have sent agrees with them).
- Payment matching: amount, currency, value date, payer and allocated invoices against the
  payment the person recorded.
- Freight quote reading: charges (code, side, basis, currency, unit amount) against the quote
  lines the person entered.

No AG1 job produces AI-worded text (ADR 0210 §5.2: v1 outward messages are templates), so no LLM
judge runs; see Deviations.

### 5. Metrics, dashboard, reader, retention

- `eximflow.shadow.compare` (01:23 UTC, fans out per tenant) compares pending runs (one SAVEPOINT
  each) and rolls up; `eximflow.shadow.rollup` (04:11) recomputes the last 40 days of
  `ai_job_metrics_daily` idempotently. Rows per (day of the run, job, action type, recipient
  class, metric): counts (runs, compared, each verdict, critical errors) and rates
  (`match_rate` = match / graded, graded excludes `no_human_action`; `critical_error_rate`;
  `field_accuracy`), each storing `successes` and `n` so a Wilson interval can be computed over
  any period (`app/core/stats.py`, written test-first).
- `GET /ai/accuracy` (any member; counts only) and `GET /ai/accuracy/{job}/samples` (owners and
  admins: it shows record values; bank details always masked) serve screen AI-12. Both read
  history only, so accuracy stays readable with AI off.
- **Reader for autonomy gates** (`app/core/shadow_metrics.py`): `ShadowMetricsReader.agreement(
  action_type, recipient_class, window_days=90, recent=200)` → `ShadowAgreement` (samples, matches,
  Wilson `rate` with `lower_bound`, `critical_errors_recent` over the last `recent` graded items,
  `last_critical_at`). `DbShadowMetrics` implements it in the caller's transaction;
  `StaticShadowMetrics` is a fixed table for tests.
- Retention: `eximflow.shadow.retention` deletes runs older than `SHADOW_RETENTION_DAYS` (180)
  through `purge_shadow_runs`, a scheduler-owned SECURITY DEFINER function returning a count; a
  run's match goes in the same statement. Daily metrics are kept (counts, no record data).
- Sensitive extracted values (bank accounts) are stored in shadow runs encrypted with the field
  cipher (ADR 0067, AAD bound to `shadow_runs.output`), decrypted only to compare.

### 6. Schema (migration 0121)

`ai_feature_settings.mode`; `shadow_runs` (range-partitioned by month with a DEFAULT partition,
`ensure_shadow_partitions` for the maintenance task); `shadow_matches` (unique per run; no foreign
key — one into a partitioned table becomes a constraint per partition, which partition
maintenance and `alembic check` would have to track; retention deletes both); `ai_job_metrics_daily`
(unique per day × job × action × recipient class × metric). All tenant RLS. `extraction_runs.trigger`
gains `shadow`, extended from the live CHECK; the downgrade deletes shadow readings and removes only
that value. The job CHECK lists the seven AG1 jobs; desks (AG2) extend it from the live constraint.

## Deviations

- **`shadow_judge` is not wired.** The task needs router-ext (AG1.5: batch mode,
  `feature_from_caller`, `exclude_family`), and no AG1 job produces AI free text to judge.
  The comparator protocol leaves room for it; the first job with `content_provenance = ai_text`
  adds the task and a judge step behind the same-family refusal.
- **Desk shadow runs** (ADR 0210 §4.5) belong to AG1.1/AG2: desks record through the same
  `ShadowSink` with their own `ShadowJob` values.
- **Follow-ups measure the first reminder per item**, not each escalation step (the ladder's state
  lives in rows a dry run rolls back).

## Consequences

- Turning a feature to `shadow` is always safe: it can only remove what staff see, never add.
- Shadow doubles model spend for a workspace while it runs (ADR 0210 §15); metering must skip
  calls under `current_shadow()`.
- No third-party API is involved, so nothing is left to verify.
