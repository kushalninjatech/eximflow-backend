# 0459 · Autonomy demotion and "report wrong"

- Status: accepted
- Date: 2026-12-07
- Extends: ADR 0210 §5.3 (critical errors lower a policy), ADR 0213 (earned autonomy v2: this is
  "part 2", first half)
- Screens: AI-02, AI-03 · Ticket: #30 (epic E05) · Migration 0592

## Context

ADR 0210 §5.3: "A critical error, or an outbound-scanner block on an automatic item, lowers that
exact policy to `always_ask` at once. It sets `demoted_at`/`demoted_reason` and notifies the
owner. Lowering is safe to automate; raising stays a person's act." Part 1 of ADR 0213 added the
columns (`demoted_at`, `demoted_reason`, `max_auto_per_day`, migration 0122), the reason codes
(`CRITICAL_REASON_CODES`: wrong recipient, record, fact, language) and the gate that counts them.
Nothing lowered a policy yet, and a person had no way to say an automatic item was wrong after its
undo window.

## Decision

1. **Report wrong** is `POST /outbox/{id}/report-wrong` (`approvals:decide`, optional
   `Idempotency-Key`), `ApprovalService.report_wrong`. It works with AI off (a person's act, hard
   rule 12): no `require_ai`.
2. **What it stores.** Only `reject_reason_code` on the automatic approval; its status,
   `reject_reason` (`undone` stays `undone`) and decision stay as they are. The note goes on a
   `Feedback` row (`thumbs_down`, reason = note or code) and in the audit/event. `_learn` is not
   called: an undo already counted one reject, and the gate reads the code (`recent_critical`
   counts every decided approval, automatic ones included).
3. **Which items.** An approval is automatic when `autonomy_policy_id IS NOT NULL AND decided_by
   IS NULL`, in status `approved` (sent or inside its undo window) or `cancelled` (undone).
   Anything else is 409 `not_automatic`; an approval that already carries a code is 409
   `already_reported`. Another tenant's item reads as missing (RLS): 404.
4. **Demotion** is `AutonomyDemotion.demote(policy_id, reason, reason_code, approval_id)`
   (`app/services/autonomy_demotion.py`). It locks the policy row and re-reads it
   (`session.get(..., with_for_update=True, populate_existing=True)`, the same statement as
   `select().with_for_update().execution_options(populate_existing=True)`, which services may not
   build), so an unlocked identity-map copy loaded earlier by `propose` can't be used. At
   `always_ask` it writes nothing and returns False: idempotent and safe under races. Otherwise it
   sets `level = always_ask`, `demoted_at`, `demoted_reason` (`DemotionReason`: `critical_error`
   or `scan_blocked`), `version + 1`, `updated_by`, and writes one audit `UPDATE` and one
   `automation.demoted` event. Conditions, the daily cap and the stats are untouched; no other
   policy is touched.
5. **Triggers.**
   - a report with a critical code → the approval's own policy (`critical_error`);
   - a person's reject with a critical code → `get_exact(automation, action, recipient class)`
     (`critical_error`), skipped without a class or a policy;
   - `propose`, when the scanner blocks a message under a policy above `always_ask`: routing is
     re-run without the flags the scan added (its codes and `scan_blocked`, minus any the caller
     raised itself); if that route would have been automatic, `scan_blocked`. Not in shadow mode,
     which writes nothing. The proposal still goes to a person exactly as before;
   - the dispatcher's re-scan blocking an item with `payload.automatic = true` → the policy of
     its approval (`scan_blocked`), in the claim transaction that fails the item `blocked`.
6. **Notification.** `automation.demoted` → kind `automation_demoted` to members holding
   `settings:manage` (owners, admins), in-app; email follows each member's preferences (not on by
   default). The actor is dropped as for every rule.
7. **Contracts for the follow-ups.** Migration 0592 extends `notifications.kind`
   (`automation_demoted`, `autonomy_digest`) and `approvals.route_reason` (`policy_daily_cap`,
   `workspace_daily_cap`, `anomaly_hold`) from the live CHECK values, so the caps and digest
   tickets need no migration. The downgrade deletes notifications of the two kinds and maps the
   three route reasons to `conditions_not_met`.

## Consequences

- One serious mistake stops an automation acting alone for that exact recipient class until a
  person raises it again (with gate evidence, ADR 0213); the code also blocks the gate for the
  next 200 decisions.
- `demoted_at`/`demoted_reason` stay as history when a person raises the policy again (open
  question for later; `PolicyRead` keeps showing them).
- The `approval.reported_wrong` event is written in `report_wrong` itself, with the same payload
  as `_record` plus `reason_code` and `critical`, so `_record` keeps its signature for every
  other caller.
- Not here: daily caps and the anomaly hold, the "told you" digest, an undo reason code.

<!-- --- #589 autonomy digest -->
## Part 2c: the digest

The "told you" digest of ADR 0210 §5.3: owners and admins get one notification (and an email by
default) listing what automations did on their own since the last digest.

1. **A timer, not a beat task.** ADR 0210 names a Celery task `eximflow.autonomy.digest`. It is a
   timer of kind `autonomy.digest` instead: it needs no cross-tenant scan or SECURITY DEFINER
   function, and a workspace with no automatic actions never gets one. This deviates from the
   ADR text on purpose.
2. **Scheduling.** `ApprovalService._run_automatically` calls `schedule_digest` after the approval
   is recorded. It computes the next slot strictly after now in the tenant's local time and
   schedules the timer (subject `autonomy_digest` / tenant id, payload `{"since": <previous
   slot>}`, dedupe key `autonomy.digest:<tenant>:<slot epoch seconds>`), so all actions of one
   slot share one timer. The timer keeps the `since` it was first scheduled with: if the setting changes
   cadence before it fires, later actions of that slot do not move it, so no item falls between two
   digests. Two first actions racing on the dedupe key are safe: the loser's insert runs in a
   savepoint and is dropped. With `ai_workspace_settings.digest = off` nothing is scheduled; with no
   settings row the default (`daily`) applies. A proposal routed to a person schedules nothing.
3. **Slots (tenant local time).** `daily` 18:00; `twice_daily` 12:00 and 18:00; `weekly` Friday
   18:00. `next_slot` / `previous_slot` are pure and build local wall times with `zoneinfo`, so a
   DST change moves nothing locally. A time exactly on a slot belongs to the following slot.
4. **Firing.** The handler re-reads the setting (`off` now: nothing), lists automatic approvals
   (`autonomy_policy_id` set, no `decided_by`) decided in `(since, due_at]` (`decided_at`, from the
   same clock that picks the slot; open at `since`, closed at `due_at`), the newest 50 plus
   the true count, and writes one `autonomy.digest_ready` event. No items: nothing. A timer keeps
   the `since` it was scheduled with, even if the setting changed meanwhile. A slot that already
   has its event gets no second one.
5. **Notification.** Rule `autonomy.digest_ready` -> kind `autonomy_digest` to members holding
   `settings:manage`, key per slot (`autonomy_digest:<tenant>:<until>`). Email is on by default
   (`EMAIL_BY_DEFAULT`); a member can turn it off. The body (`period` in #30's text) is the first
   five summaries, joined by "; ".
6. **Undo and report.** The undo window (30 s) has closed by digest time; `undo_open` is computed
   but in practice false. Each item carries `outbox_item_id` for "this was wrong"
   (`POST /outbox/{id}/report-wrong`). Items undone are listed with `status = cancelled`.
7. No endpoint, no migration. WhatsApp delivery is AG3.
<!-- --- end #589 -->


## Part 2b: caps and the anomaly hold

Ticket #590 (ADR 0210 §5.1 "a daily cap per policy", §5.2 "Caps"). No endpoint, no migration:
it uses the route reasons `policy_daily_cap`, `workspace_daily_cap` and `anomaly_hold` from 0592.

1. **What counts.** An automatic approval (`autonomy_policy_id IS NOT NULL AND decided_by IS
   NULL`) counts on the workspace's local day of its `created_at` (`tenants.timezone`,
   `local_midnight`), whatever its status: undone and reported items count too.
2. **Policy cap.** Held when today's count for the policy is at least `max_auto_per_day`, or the
   gate's `cap_per_day` when that is unset.
3. **Workspace cap.** Held when today's count across the workspace is at least
   `ai_workspace_settings.daily_auto_cap` (100 without a row).
4. **Anomaly.** Only when `anomaly_hold` is on (on without a row). Over the 30 local days before
   today, active days are those with at least one item; with at least 7 of them, held when today's
   count is above 3 × their median. Fewer than 7 active days: no anomaly hold.
5. **Order.** Policy cap, workspace cap, anomaly; the first that holds names the route reason.
6. **Where.** `ApprovalService.propose`, right after the allowance pause and before the shadow
   branch, only when the route is automatic. A held item is a normal pending approval
   (`require_approval`), never dropped; shadow mode records the held route too. Routes already
   for a person run no count query.
7. **Race safety.** `AutonomyCaps.hold_reason` first takes
   `pg_advisory_xact_lock(hashtextextended('autonomy_caps:' || tenant_id, 0))`, so two concurrent
   proposals cannot both take the last slot. Counts run on the tenant session (RLS); a system
   session is never used.
8. **Queries.** `AutonomyCountRepository.automatic_today` (one query, two `count(case …)`) and
   `automatic_by_local_day` (group by `date_trunc('day', created_at AT TIME ZONE :tz)`, the zone a
   bound parameter). They filter on `tenant_id` and `created_at` (`ix_approvals_automation`); no
   new index. An unknown time zone name falls back to UTC, as `local_midnight` does.
