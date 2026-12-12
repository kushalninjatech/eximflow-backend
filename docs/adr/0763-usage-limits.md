# ADR 0763: Usage limits (monthly caps on every AI meter, plus seats)

Status: accepted, 2026-12-10 (ticket #717; owner decision 2026-12-09)

## Context

The owner wants cost protection without restricting early users: every limit is configurable
from `/ops`, as a platform default plus a per-workspace override, and **nothing is capped by
default**.

## Decision

1. **Keys:** the nine AI meters (ADR 0214), counted per calendar month in the workspace's time
   zone, and `seats` (members per workspace, with live invitations).
2. **Default: unlimited.** A cap has a mode: `alert_only` (default once a cap is set; usage
   carries on, the owner is told at 80% and 100%) or `pause` (the meter's AI features pause at the
   cap, manual work carries on; seats: an invite is refused with 409 `seat_limit_reached`).
3. **Platform default:** `platform_settings` key `usage_limits`
   (`{"limits": {"<key>": {"limit": "300", "mode": "pause"}}}`, #741's `PlatformSettingsRepository`).
   **Override:** tenant table `workspace_usage_limits` (FORCE RLS; a row replaces the default for
   its key, `limit_value` NULL = unlimited for this workspace). Effective = override, else
   default (`app.core.usage_limits.effective_limit`).
4. **Enforcement reuses the allowance machinery.** `AIUsageRepository.effective_allowances`
   resolves each meter in order: operator override > plan (a cap in the allowance row, ADR 0214)
   > platform default > unlimited. Why: an operator's explicit choice for one workspace beats
   everything; a plan the workspace pays for beats a blanket platform default (which only fills the
   gap where nothing was agreed). `GET /ops/v1/workspaces/{id}/limits` reports the same winner
   (`source`: `workspace`, `plan` or `platform`) through the same `resolve_allowance`. `alert_only` is `continue`, `pause` is `pause`. `UsageMeter.record`,
   the 80%/100% notices, `GET /ai/usage` and `paused_meters` all read it, so there is one
   enforcement path. A cap EximFlow set (override or default) is **locked**: the workspace's
   `PUT /ai/usage/allowances/{meter}` answers 409 `allowance_locked` and `GET /ai/usage` shows
   `locked: true`.
5. **Seats** are checked on every path that adds an active member, through
   `usage_limit_gate.check_seat_available`: `AccessService.invite`, the Clerk-synced and
   just-in-time join and a re-enable by the webhook (`ensure_membership`), an owner re-enabling a
   member (`TenantService.update_member`), and `ProvisioningService.add_member`. `alert_only` lets
   the member in and appends `usage_limits.seat_limit_exceeded` on each of them. A person joining
   on their own open invitation does not count twice (the invitation already held the seat).
   **Staff provisioning is exempt in `pause` mode:** `add_member` is run by EximFlow staff and
   tools (seeds, the dev workspace tool), not by the customer, so refusing there would only block
   our own support work and tests, not a customer's growth. It logs a `seat_limit_exempt` warning
   instead and also appends `usage_limits.seat_limit_exceeded`. The first owner of a new workspace
   (including the creator who becomes owner of an empty organisation) is not checked: an empty
   workspace has no seat to protect, and a cap of 0 must not brick it.
6. **Audit:** every `/ops` write writes an `ops_audit` row (`usage_limits.defaults_changed`,
   `workspace.limit_set`, `workspace.limit_cleared`) in the same transaction as the change; a
   workspace override also writes the tenant audit row and `usage_limits.changed`.

## Consequences

- Notices: a workspace-level change re-arms this month's 80% and 100% notices for the affected
  meters (as `set_allowance` does). A change to the platform default does not walk every
  workspace; its notices re-arm at the next month or at a workspace-level change.
- The seat check is not serialised: two concurrent invites can both pass a `pause` cap. Accepted
  for V1. The seat `used` in `/ops` is active members plus live invitations, as the check counts.

- No migration touches `ai_usage_allowances`; plan caps keep working underneath overrides.
- A Clerk-synced join refused in `pause` mode answers the webhook 409 and the whole transaction,
  including the replay claim, is rolled back, so nothing records the refused event. Svix retries
  on its fixed schedule and then gives up; raising the cap later does not replay it. The person
  appears on their next sign-in through the just-in-time path (which asks Clerk and re-checks the
  seat), and the refusal is visible only in logs. A just-in-time sign-in refused in `pause` mode
  gets 409 `seat_limit_reached`.
- Daily caps stay out of scope (owner: monthly).
