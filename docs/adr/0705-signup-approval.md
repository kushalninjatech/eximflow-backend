# 0705 · Sign-up approval behind a platform switch

- Status: accepted
- Date: 2026-12-10
- Extends: ADR 0704 (platform holds), ADR 0457 (workspace creation), ADR 0435 / 0702 (early access
  plan and AI credits), ADR 0068 (data rights), ADR 0269 (platform operators)
- Ticket: #713 (epic E13). No migration: `platform_settings` is #741's (migration 0791). The operator console is FE #266, the customer's pending
  screen FE #268.

## Context

Sign-up stays open at launch. In case spammers appear, the owner can flip "Require approval for
new sign-ups" in the admin portal: a new workspace then waits for an operator's decision, and
nothing runs for it until then.

## Decision

1. **The switch.** `platform_settings` (global table of #741, migration 0791; key, JSONB value,
   `updated_at`, `updated_by`) holds `signup_approval_required` = `{"value": bool}`. No row
   means off. `GET/PUT /ops/v1/settings/signup-approval`; a change writes an `ops_audit` row
   (`settings.signup_approval_changed`). Flipping it never changes an existing workspace.
2. **Pending is a hold.** `WorkspaceCreationService._claim` reads the switch in the same
   transaction that inserts the tenant row and sets `platform_hold = pending_approval` on it when
   it is on, so the decision is made at insert, not later. Only `POST /workspaces` sign-ups pend;
   `ProvisioningService` (staff-made workspaces) never does. Members sign in, see the hold copy
   (ADR 0704) and nothing else runs. The Clerk organisation adoption (`activate_workspace`) looks at
   `status` and the organisation only, so it is unaffected by the hold.
3. **No grant while held.** `EarlyAccessService.ensure_cycle` returns `skipped = "held"` for a
   workspace with any hold, before it reads or creates a subscription. A pending workspace
   therefore has no subscription row, and the first `ensure_cycle` after the release starts the
   plan and posts the grant of the month it runs in. It never waits for the next period (the
   "period at or before `current_period_start`" skip cannot apply, because there is no earlier
   period). The hold also keeps the workspace out of the monthly job's fan-out.
4. **Approve** (`POST /ops/v1/signups/{id}/approve`): `WorkspaceHoldService.release(expected =
   pending_approval)`, then in the workspace's own transaction as the system: `ensure_cycle` (the
   first 1,500-credit grant), the welcome email to the creator in the workspace's outbox
   (`notification.email`; the workspace is released, so it is sent), tenant audit and
   `workspace.signup_approved`, and the `ops_audit` row `signup.approved`.
5. **Decline** (`.../decline`, a reason of 1 to 500 characters): `WorkspaceHoldService.switch`
   (`pending_approval` to `declined`), then `DataRightsService.schedule_delete_by_platform`
   (a `delete` data request and the purge timer after `workspace_delete_grace_days`; no name
   confirmation, no member as requester), tenant audit and `workspace.signup_declined`, and the
   `ops_audit` row `signup.declined` (reason and deletion date). Members get 403
   `workspace_declined`. The purge timer fires while held (ADR 0704); nothing is deleted
   synchronously.
6. **Why the decline email uses the platform outbox.** The declined workspace's own outbox is held
   (ADR 0704), so an email queued there would never go. It is queued in the platform workspace's
   outbox as `operator.email`, carried out by `OperatorEmailSender`. A `notification.email` would
   be refused at send time: that kind re-checks that the recipient is an active member of the
   outbox's own workspace, and the creator is not a member of the platform workspace. The address
   is read from our `users` row by the operator's own action, never from a request body.
7. **The list.** `GET /ops/v1/signups?status=pending|active|declined|all` lists tenants with
   `creation_key IS NOT NULL`, never the platform workspace or a deleted one, newest first, with
   the creator's email (`created_by_user_id`) and the latest decision from `ops_audit`.
   Approve/decline of a workspace that isn't pending is 409 `signup_not_pending`; an unknown,
   platform or staff-provisioned id is 404 `workspace_not_found`.

## Consequences

- **Approve is one transaction (#796).** `WorkspaceHoldService.release(in_txn=...)` runs the first
  grant, the welcome email (the workspace's own outbox), the tenant audit and event and the
  `ops_audit` row in the hold's own tenant transaction. If any of them fails the release rolls
  back: the sign-up is still pending and the operator decides again (no lost audit or email, no
  409 on the retry).
- **Decline keeps a retry path, on purpose.** The hold change (`switch`) is its own transaction;
  then the decline email is queued; then the deletion, the tenant audit and event and the
  `ops_audit` row share one transaction. Reasons it is not all in the hold's transaction: (a) the
  email goes to the platform workspace's outbox, another tenant, so it cannot share the declined
  workspace's transaction (RLS); (b) the decision that the sign-up is declined must stand even if
  scheduling the deletion fails (pinned by `test_decline_is_retryable_after_the_deletion_fails`),
  and the `ops_audit` row records the deletion date, so it is written with the deletion, never
  before it. A failure after the hold changed leaves it `declined` with no deletion, no audit and
  event; repeating the decline detects that (hold already `declined`, no delete scheduled) and
  finishes the steps. The email has one idempotency key, queued before the deletion step so a
  retry can never lose it and never sends it twice. Once the deletion is scheduled a repeat is
  409 `signup_not_pending`; so is the loser of two racing retries (its transaction is rolled back,
  so it writes no second audit, event or `ops_audit` row). Trade-offs accepted: (a) because the
  email is queued before the deletion, it can go out ("deleted in N days") while the deletion is
  not yet scheduled, if scheduling keeps failing, until an operator retries the decline; (b) a
  retry with a different `reason` leaves the email and the tenant row with the first reason,
  while `ops_audit` gets the new one.
- Approving twice, or a
  second operator racing, gets 409 from the hold's row lock.
- A pending workspace is never auto-expired in V1.
- Un-declining is manual (contact support).
- `OperatorEmailSender` is the one `operator.email` sender; #712's operator notices may reuse it.
