# 0760 · AI credit policy: platform defaults and per-workspace overrides in /ops

- Status: accepted
- Date: 2026-12-10
- Extends: ADR 0702 (AI credits), ADR 0269 (platform operators, `/ops/v1`), ADR 0435 (billing)
- Ticket: #741 (epic E13), with #707 (Early access grant). Migration 0791. Consumers: #709
  (pause at 0, runaway pause and the `over_cap` support alert; §5), #710 (`pauses_at_zero`), #713 (its key
  in `platform_settings`).

## Context

The owner (2026-12-09): "don't restrict early users — bad experience. Defaults are generous and
non-blocking; every limit is configurable from the admin portal, as a platform default plus a
per-workspace override." Until now the monthly grant was a plan entitlement, roll-over an env
setting and the low line a constant (`LOW_RATIO`).

## Decision

1. **Five policy fields.** `monthly_grant` (credits, 0 to 1,000,000, 0 = no monthly grant),
   `rollover`, `at_zero` (`continue_and_alert` | `pause`), `runaway_multiple` (1 to 1000) and
   `low_ratio` (0 ≤ x < 1, 0 = never "low"). Code defaults (`DEFAULT_CREDIT_POLICY`):
   1,500 / false / `continue_and_alert` / 5 / 0.2. Validation is a typo guard, never a business
   limit.
2. **Platform default** = one row of the global table `platform_settings` (key `ai_credit_policy`,
   value a JSON object, amounts as decimal strings). No row = the code defaults; the migration
   seeds nothing. A missing or invalid field in the stored object falls back to the code default
   for that field alone and logs `credit_policy_invalid_setting` (never a 500).
   `platform_settings` is shared: #713 adds its sign-up switch as another key.
3. **Per-workspace override** = at most one row of the tenant table `ai_credit_policy_overrides`
   (FORCE RLS), every policy column nullable. Resolution is per field:
   `effective.x = override.x if override.x is not None else default.x`. Nothing else (plan,
   environment) takes part. `effective_policy` in `app/core/ai_credit_policy.py` is the only place
   the effective numbers come from; `load_effective_policy(session)` reads both rows (two indexed
   reads, no locks) inside the workspace's tenant session.
4. **When a change takes effect.**
   - Low line, at-zero mode, runaway cap: on the next read (cached at most for one ledger or
     service instance).
   - Grant and roll-over: at the workspace's next monthly cycle (#707). A posted grant
     (`grant:early_access:<YYYY-MM>`) is never re-posted or changed. One exception (decided on
     #707's build note): when the effective grant is **raised** during the current period, the
     next run of the cycle job posts the difference once, as a grant with source key
     `grant:early_access:<YYYY-MM>:topup`. This also covers a workspace that joined while the
     grant was 0 (skipped `no_grant`, its period already started). A lowered grant and a
     roll-over change wait for the next cycle; a second raise in the same month waits too (an
     operator top-up, #711, covers anything more urgent).
5. **Runaway cap** = `runaway_multiple × max(monthly_grant, cycle_credited)`. When both are 0 there
   is nothing to multiply: the cap is `None` (off) and `over_cap` is false. Usage compared to it is
   the cycle's charged + unfunded credits (`AICreditRepository.cycle_usage`). This ADR provides
   `runaway_cap` / `over_cap`; #709 consumes them, for both the pause and the alert:
   - **Pause:** `credit_pause` (`app/services/ai_feature_service.py`) refuses the features in
     `CREDIT_PAUSABLE` with reason `credits_cap_reached` (ADR 0080 amendment), in either at-zero
     mode; automatic actions wait in Approvals.
   - **Alert:** a usage debit that leaves the cycle at or over the cap queues one `support.email`
     to the support inbox (`CreditLedger._cap_alert`, outbox key
     `ai-credits-cap:<account>:<cycle_started_at>`): once per account per cycle, in either mode.
     #708 does not alert on it.
   - **At 0** (`at_zero`), also #709: `pause` refuses with `credits_exhausted` and tells the
     members; `continue_and_alert` keeps AI working and emails the support inbox once per
     exhaustion (`ai-credits-exhausted:<account>:<armed_at>`).
6. **Rate card stays platform-wide** (owner, 2026-12-10). Operators add a row from `/ops`
   (`POST /ops/v1/credits/rates`), effective now or up to 366 days ahead, never in the past
   (60 s of clock skew allowed). The app role gets `INSERT` only on `ai_credit_rates` (no UPDATE,
   no DELETE), and the trigger `ai_credit_rates_not_retroactive` refuses an app-role row whose
   `effective_from` is more than a minute before `now()`. The migration role (seed,
   `scripts/ai_credits.py set-rate`) is not affected. Past debits never change (ADR 0702 §1).
   Per-workspace generosity is done with grants and top-ups, not rates.
7. **Audit.** Every change writes one `ops_audit` row in the same transaction:
   `credit_policy.defaults_changed` (target `platform_setting` / `ai_credit_policy`, before/after
   effective defaults), `credit_policy.override_set` / `credit_policy.override_cleared` (target
   `workspace` / tenant id, before/after override and the note), `credit_rate.added` (target
   `credit_rate` / meter, with the previous rate). An override change also writes, in the target
   workspace's transaction as the system, one tenant audit row and the event
   `ai_credits.policy_changed` (`{"fields": [...], "cleared": bool}`, no operator email).
8. **The `monthly_credit_grant` entitlement** of the `early_access` plan stays in the database but
   is no longer read; `Settings.ai_credits_rollover` is removed.

## Consequences

- With no rows the system behaves exactly as before: 1,500 a month, no roll-over, low at 20%,
  nothing pauses.
- `PUT /ops/v1/workspaces/{id}/credits/policy` is a full replace under `If-Match` (`W/"0"`
  creates); `DELETE` is the normal way back to the defaults.
- The ledger resolves the policy lazily, only when a balance change is compared with the low line,
  after the account lock (ADR 0702's lock order is unchanged).
- #711's operator account view (`credit_state` there) and #710's member status still use the
  default low line until they read `load_effective_policy` (#710 is planned to).
