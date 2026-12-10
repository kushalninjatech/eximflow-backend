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
5. **Seats** are checked in `AccessService.invite` (`usage_limit_gate.check_seat_available`).
   `alert_only` lets the invite through and appends `usage_limits.seat_limit_exceeded`.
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
- Members added outside the invite path (Clerk-synced joins, `ProvisioningService.add_member`) are
  not refused; a follow-up can alert there.
- Daily caps stay out of scope (owner: monthly).
