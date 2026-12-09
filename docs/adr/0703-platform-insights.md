# 0703 · Platform insights: daily per-workspace snapshots for operators, aggregates only

- Status: Accepted
- Date: 2026-12-10
- Extends: ADR 0269 (`/ops/v1`, platform operators), 0702 (AI credits), 0214 (AI meters and the
  internal cost report), 0006 (FORCE RLS), 0042 (fan-out maintenance jobs)
- Ticket: #708 · Migration: `0706`

## Context

The owner wants insights across every workspace ("let all users use the platform and I'll get
insights"): who is active, how far each workspace got in onboarding, which features and AI meters
they use, credits and our internal model cost, plus alerts. Operators must never get a session
inside a tenant or see customer content.

## Decision

1. **Snapshots, not live cross-tenant SQL.** A global table `ops_workspace_stats` holds one row per
   workspace per UTC day (`workspace_id`, `day` primary key; FK `tenants.id` ON DELETE CASCADE;
   app role `SELECT, INSERT, UPDATE`, no DELETE; counts and amounts CHECKed `>= 0`). The collector (`OpsInsightsService.collect_tenant`)
   reads the workspace inside **its own tenant transaction with a SYSTEM context** (RLS applies),
   then upserts the aggregate in a separate **system** transaction. No session ever spans two
   tenants. Operators read only the snapshot table (plus `tenants.name/slug/country/created_at`).
2. **Schedule.** Beat `ops-insights-daily` (02:41 UTC) runs `eximflow.ops_insights.scan`, which
   enqueues `eximflow.ops_insights.collect_tenant` per active, non-platform workspace for the UTC
   day that just ended. `POST /ops/v1/insights/refresh` (role `operator`; an `ops_audit` row)
   enqueues the same task for today. Re-running a day recomputes and overwrites its row.
3. **Definitions.**
   - *Active member*: a person with at least one `audit_log` row (`actor_type = 'human'`) that day;
     `active_members_7d` over the 7 days ending that day; `last_active_at` the latest such row.
     Reads are not tracked.
   - *Funnel*: created (`tenants.created_at`), first party (min `parties.created_at`), first
     shipment (min `shipments.created_at`), first document issued (min `documents.locked_at`),
     first AI use (min `ai_usage_events.occurred_at`), first approval (min `approvals.decided_at`).
     A timestamp, once found, is carried forward from the previous snapshot and never recomputed.
   - *Feature families*: `domain_events.type` up to the first `.`, counted per day.
   - *Month to date* is the **UTC** month (consistent with UTC days, so month resets in range sums
     line up). `cost_usd_mtd` is all `ai_runs` cost (`AIUsageRepository.task_costs`, metered or
     not, e.g. onboarding import). `meters_mtd` per meter: quantity and cost from
     `AIUsageRepository.meter_costs` (the same sum of events and their runs that the nightly
     rollup writes to `ai_usage_monthly.cost_usd`, computed live so it does not depend on the
     rollup having run, nor on the workspace's time zone), and credits spent from the ledger.
   - *Credits*: the ledger never goes negative (ADR 0702), so usage = Σ(−amount + unfunded) over
     `usage` entries, per day and since the cycle start; the unfunded part is kept too
     (`credits_unfunded_day`, `credits_unfunded_cycle`, row field `credits_unfunded_range`).
     `credit_state` is `app.core.ai_credits.credit_state` on the account.
   - *Range sums*: `credits_used_range`, `credits_unfunded_range` and `ai_events_range` sum the
     daily columns; `cost_usd_range` sums the daily increases of `cost_usd_mtd` (a day with no
     earlier snapshot in its month counts its whole month-to-date value). Point-in-time fields
     (members, balance, state, funnel) come from the latest snapshot in the range.
4. **Alerts** (on the latest snapshot in the range; reference time = min(now, end of `to`)):
   `near_zero` (state `low`), `exhausted`, `inactive_7d` (no active member for `inactive_days` and
   the workspace older than that), `stalled_onboarding` (older than `stalled_days` and fewer than
   `stalled_min_steps` funnel steps, "created" counting). The thresholds are query parameters
   (defaults 7, 7, 3; owner rule). `over_cap` is added by the credit-policy ticket.
5. **Privacy.** A snapshot holds counts, timestamps, ids, meter keys and amounts, and the
   workspace's own name/slug/country. Never party names, document numbers, message text, file
   names or member names. The reader selects only aggregates (`count`, `min`, `max`, `sum`) and
   `split_part(type)`; no content column is read.
6. **Scope.** Only active workspaces are collected and shown: the platform workspace and any
   suspended or deleted workspace are skipped by the collector and the fan-out and hidden from
   every read (404 `workspace_not_found` on detail). Once #714 merges, held workspaces get no new
   snapshots either. The fan-out stops at 5000 workspaces and logs a warning with the count.
   A refresh writes its `ops_audit` row (committed) before anything is enqueued.
7. **Retention.** Keep 400 days; the purge job is a follow-up (the app role has no DELETE).
8. **Partitioned tables** (`audit_log`, `domain_events`, `ai_usage_events`, `ai_runs`) are always
   queried with a time range: the day, 7 days, the month, or since the previous snapshot's
   `last_active_at` (at most 366 days back); first AI use is bounded by the workspace's creation.

## Why not live cross-tenant queries

A live query across tenants needs either an RLS bypass for the request (an operator inside every
tenant) or a SECURITY DEFINER function per figure. Snapshots keep the tenant boundary intact (each
read is a normal RLS transaction), make the operator pages cheap and stable, give history for
trends without re-reading partitions, and are the input #712's weekly digest reads.

## Consequences

- Figures are at most a day old unless an operator refreshes; balances in a past day's row are as
  of when it was computed, not end of day.
- One collect task per workspace per night: fine at early-access volume; batching can come later.
