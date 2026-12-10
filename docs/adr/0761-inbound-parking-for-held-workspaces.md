# 0761 · Inbound items for held workspaces are accepted and parked

- Status: accepted
- Date: 2026-12-10
- Extends: ADR 0704 (platform holds, its "Not covered yet" list), ADR 0022 (timers), ADR 0042
  (timer retries), ADR 0028 (after-commit work)
- Ticket: #730 (epic E13): inbound email/WhatsApp (Composio), lead intake and tracking polls.
  #747 builds the Tally bridge part on this ADR. Migration 0792.

## Context

ADR 0704 stops a held workspace's tenant routes, API keys, fan-outs, outbox and timers. Four entry
points still ran for it: the Tally bridge, Composio inbound webhooks (ingest and AI triage), lead
intake (`/lead-intake/{token}`) and container tracking polls. The owner's goal is "suspend/resume a
workspace: members see a suspended notice; no AI, no outbound, no background jobs; data kept".

Owner decision (2026-12-10, final): **accept and park.** "While a workspace is on hold (pending
approval, suspended or declined), inbound items (Tally bridge pushes, inbound email/WhatsApp
webhooks via Composio, lead intake) are stored but not processed until the hold is released. On
release, the parked items are processed. Tracking polls stop for held workspaces."

## Decision

1. **Webhooks are never refused.** The sender (Composio, a website form, a marketplace) can't act
   on a 403, and a refusal would lose the item. Authentication still runs first and answers
   exactly as before (bad Composio signature 401, unknown lead token 404, bad lead signature 401,
   unreadable lead body 400); the parked answer equals the live one, so a sender never learns that
   a workspace is on hold.
2. **Park on a timer that is due now.** At receipt, inside the workspace's own tenant transaction
   (RLS on), a pending timer is written with `due_at = now`. #714 made `TimerRepository.claim_due`
   and `due_timer_tenants` skip every timer of a held workspace except the data-rights kinds, so
   the timer:
   - waits while the hold is on, with no new table, column or status;
   - fires on the first timer dispatch after `WorkspaceHoldService.release`, with no release hook,
     using the dispatcher's retries and per-item savepoints;
   - waits again if the workspace is held again before it fires;
   - is deleted with the workspace when a declined sign-up is purged (`timers` is a tenant table),
     so parked personal data doesn't outlive the workspace;
   - is a tenant row under RLS.

   Neither parked kind is in `HOLD_EXEMPT_TIMER_KINDS`, and neither may be added there.
3. **Kinds** (`app/core/platform_ops_constants.py` `ParkedInboundTimer`):
   - `inbound.parked_message` (subject `integration_connection`): the payload is exactly the
     `ingest` task payload. The raw event is already in the workspace's object storage
     (`webhooks/composio/<sha>.json`), so only its key is parked, as in the queue today. Dedupe
     key `inbound.message:<sha256(webhook id)[:40]>`. The handler enqueues the ingest task after
     the timer's transaction commits; `IntakeService`'s message-key claim makes a re-ingest a no-op.
   - `inbound.parked_lead` (subject `lead_source`): the mapped lead values and `received_at`
     (UTC ISO-8601). The body is at most 64 KB and lands in `requirements.lead` on release anyway.
     **No dedupe key** (a dedupe key would overwrite a pending timer's payload): a lead retried
     during the hold goes through live duplicate detection when it fires and counts as a
     duplicate, just as it would live. The email + product window is measured from the lead's
     `received_at`, not from the release, so a hold longer than the window doesn't turn a
     retried lead into a second enquiry. The handler runs `accept_lead` in the timer's transaction
     (no network), so a crash rolls back the enquiry and the timer together. A source that is
     missing, archived or disabled by then drops the lead (`parked_lead_dropped`, timer fired).
4. **Tracking polls stop.** `due_tracking_poll_tenants` (migration 0792, mirroring 0707) and
   `TrackingSubscriptionRepository.claim_due` skip held workspaces. Subscriptions keep their
   past-due `next_poll_at`, so polling resumes on the first scan after release.
5. **No AI on the park path.** The Smart inbox analysis starts only from the ingest task, after
   release. Parked lead values are stored as data and never interpreted (hard rule 3).

| Path | Held | Not held |
|---|---|---|
| `POST /webhooks/composio` (message) | 200 `enqueued`; raw event stored; one `inbound.parked_message` timer; no task | 200 `enqueued`; ingest task enqueued |
| Composio connection expiry / other types | as live | as live |
| `POST /lead-intake/{token}` | 202 `accepted`; `last_lead_at` set; one `inbound.parked_lead` timer; no enquiry, no event | 202 `accepted` / `duplicate` |
| Tracking polls | not scanned, not claimed | as live |
| Tally bridge (#747) | no leases while held; pushed results parked on a `tally.parked_result` timer; after release, leasing waits while one is pending | as live |

The HTTP contract is unchanged: no new route, field, status or error code.

## Alternatives rejected

- **403 `workspace_<hold>`** on the inbound routes: the sender can't act on it, and items are lost.
- **`webhook_events`**: global (no tenant, no RLS), no payload by design ("never payloads"), and
  Composio-only.
- **The outbox**: it is for outbound effects, and parked items would show up in delivery reporting.
- **A new parking table**: duplicates what pending timers already give (claim rule, retries,
  purge, RLS) and needs its own release processing.
- **An event hook on `workspace.released`**: it would run inside the operator's release
  transaction, without the timer's retries and per-item isolation.

## Known gaps

- An item already queued to `ingest` (or `INTAKE_TASK`) when a hold lands is not recalled.
- Tracking push webhooks (`/webhooks/tracking/{provider}`) still record events for a held
  workspace; a separate ticket if the owner wants them parked.
- The parked message's ingest enqueue runs after commit, and `run_after_commit` is best effort
  (ADR 0028): if the enqueue fails once the timer has committed as `fired`, the message is not
  ingested. Its raw event stays in the workspace's object storage (`event_key` in the fired
  timer's payload), so it can be recovered by hand.
- A future Meta Cloud WhatsApp webhook (ADR 0217) must park the same way (`park_message`).

## Consequences

- One extra indexed EXISTS on `tenants` in the tracking poll scan and claim.
- A hold set mid-request takes effect on the next request (ADR 0704).
- Parked timers show raw kind ids if they ever dead-letter (no `TIMER_KIND_LABELS` entry: `copy.py`
  was outside this ticket's scope).
