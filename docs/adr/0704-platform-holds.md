# 0704 · Platform holds: EximFlow puts a workspace on hold

- Status: accepted
- Date: 2026-12-09
- Extends: ADR 0457 (workspace creation; `tenants.status = suspended` for a claim without an
  organisation), ADR 0269 (platform operators, the platform workspace), ADR 0146 (API keys),
  ADR 0042 (maintenance fan-outs), ADR 0027 (outbox dispatcher), ADR 0068 (data rights)
- Ticket: #714 (epic E13). #713 (sign-up approval: `pending_approval`, `declined`), #715 (operator
  suspend/resume), #716 and #717 build on it. Migration 0707.

## Context

EximFlow must be able to stop a workspace without deleting it: a sign-up waiting for approval
(#713), a workspace paused for abuse (later non-payment), and a sign-up that was refused. Members
must still sign in and learn **why**; nothing else may work, no AI, no outbound messages, no
background jobs; data is kept, and releasing the hold restores everything at once.

## Decision

1. **A separate column, not `tenants.status`.** `tenants.status = suspended` already means a
   workspace claim whose sign-in organisation isn't created yet (ADR 0457), and every non-active
   status is refused at sign-in with a plain 403. Holds live in `tenants.platform_hold`
   (`pending_approval` | `suspended` | `declined`, null = no hold, CHECK + `PlatformHold` StrEnum),
   with `platform_hold_reason` (internal, ≤ 500) and `platform_hold_at`, and a partial index over
   held rows.
2. **The gate.** `AuthService._account` keeps the member signed in when the workspace is `active`
   but held and carries the hold on `CurrentUser.workspace_hold`. `get_current_user`
   (`app/api/deps.py`) then answers 403 unless the route's (method, path template under the
   `/api/v1` prefix) is in `HOLD_ALLOWED_ROUTES = {("GET", "/me"), ("GET", "/workspace/access")}`.
   Matching on method and path, not the handler's function name, means a renamed handler or another
   route sharing a name can't open the gate; `PATCH /me` is refused. Every permission check depends on
   `get_current_user`, so a viewer gets the same hold code as the owner. Tenant isolation and RLS
   are unchanged: a hold on A never touches B.
3. **Error contract.** 403 problem with `details.code` = `workspace_pending_approval` |
   `workspace_suspended` | `workspace_declined` (`HOLD_ERROR_CODES`) and `detail` from
   `copy.WORKSPACE_HOLD`. A genuine API key of a held workspace gets the same 403 from
   `ApiKeyAuthenticator`, after the key is verified (an unknown or wrong key still gets 401 and
   learns nothing about the hold).
4. **What members see.** `GET /me` gains `workspace_hold`; `GET /workspace/access` (any member,
   ST-04) returns the hold, its copy, `since` and `settings.support_inbox_address`. The operator's
   reason is never shown to members and never written to the tenant's audit or events.
5. **Background work.**
   - `MaintenanceRepository.active_tenant_ids` excludes held workspaces, so every fan-out built on
     it (AI usage rollup, credit cycle, insights) skips them.
   - `OutboxRepository.claim_for_dispatch` skips a held workspace's items: they stay pending and
     go out after release (unless #713's decline deletes the workspace).
   - `TimerRepository.claim_due` skips a held workspace's timers (they fire after release), except
     the kinds in `HOLD_EXEMPT_TIMER_KINDS` = **every `DataRightsTimer` kind** (`workspace.purge`,
     `workspace.retention_purge`, `workspace.export_expire`). The purge must run so a declined
     sign-up is deleted on schedule. After it runs, the workspace is `deleted` with its hold still
     set (and `release` answers 404), and the purge schedules `workspace.retention_purge` timers
     for the statutory records it kept. Those must fire too, or the retained data would never be
     purged. This covers every claimer of `claim_due` (the generic dispatcher and approval expiry).
   - The scheduler's due-work lookups (`due_timer_tenants`, `due_outbox_tenants`, SECURITY DEFINER,
     as 0057 left them) skip held workspaces (migration 0707), so held tenants never fill the scan
     slots ahead of working ones. `due_timer_tenants` mirrors the claim rule: a held tenant with a
     due data-rights timer is still returned. The scheduler role gets `SELECT (id, platform_hold)
     ON tenants` and nothing more.
6. **Service API.** `WorkspaceHoldService(sessions).hold(tenant_id, hold, reason=, actor_label=)`
   and `.release(tenant_id, expected=, note=, actor_label=)` lock the tenant row, write one tenant
   audit row and one `workspace.held` / `workspace.released` event (`{hold}`, system context,
   `subject_type = tenant`) in the tenant's transaction and return `HoldState`. The tenant's audit row says
   `by: "EximFlow"`, never the operator's identity; `actor_label` goes to the server log and to
   the caller's `ops_audit`. 404
   `workspace_not_found` for an unknown, deleted or the platform workspace; 409
   `workspace_already_held` when a hold is on; 409 `workspace_not_held` when the current hold is
   not `expected`. The operator audit (`ops_audit`) and the release note are the caller's job.

## Not covered yet

These entry points don't go through `get_current_user`, the outbox, timers or
`active_tenant_ids`, so they still run for a held workspace (follow-up ticket):

- Tally bridge authentication (`eftb_…` keys, ADR 0115).
- Composio inbound webhooks, which feed AI triage of incoming email and WhatsApp.
- Lead-intake tokens (`/lead-intake/{token}`).
- Container tracking polls (`due_tracking_poll_tenants`).

## Consequences

- One extra indexed EXISTS on `tenants` in the outbox and timer claims and in both due-work
  lookups.
- A hold set mid-request takes effect on the next request.
- Outbox items of a held workspace include member emails (e.g. invitations); they wait too. A
  ticket that must email a held workspace (#713's decision emails) sends outside the workspace's
  outbox or releases first.
