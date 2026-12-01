# 0077 · Fixed roles, invitations through the auth provider, approval limits

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0009 (roles live in our DB), 0037 (Clerk webhooks), 0026 (approvals)

## Decisions

1. **Seven fixed roles** (C0): owner, admin, sales, operations, purchasing, finance, viewer
   (`app/core/permissions.py`, `GET /roles`). `ops` is renamed `operations`: migration 0042 rewrites
   stored rows, `Role.OPS` stays an alias and `Role("ops")` still parses, so callers and seed data
   keep working. Sales and operations share the coarse trade permissions until custom roles (P1).
   Three bank permissions are new: `bank:reveal` (owner, finance), `bank:write` (owner, admin,
   finance, purchasing), `bank:verify` (owner, finance). Admins no longer verify payees or see full
   bank numbers.
2. **Invitations are ours; the provider only emails them.** `POST /workspace/invitations` writes an
   `invitations` row (email, role, expiry) and an outbox item `auth.invitation.create` (hard rule
   4). The dispatcher calls the `OrganizationDirectory` port (`app/clients/auth/`: Clerk Backend
   API adapter, fake, factory); Clerk always gets `org:member` — our role never travels. The
   provider's invitation id comes back as the outbox item's provider message id. Revoking cancels
   a still-pending item, or enqueues `auth.invitation.revoke`. One open invitation per address.
   Status shown = stored status refined by the outbox (`sent`, `failed`) and the clock (`expired`).
3. **Acceptance uses the existing webhook path.** `organizationMembership.created` creates the
   membership with the role of the member's open, unexpired invitation (then marked accepted);
   without one it stays `viewer` (ADR 0037); when their latest invitation was **revoked**, the
   membership is created **disabled** (a revoke raced with acceptance). `.updated` never re-enables
   a member we removed.
4. **Removing a member** (`DELETE /workspace/members/{id}`) disables access in the same request and
   enqueues `auth.membership.remove`. Never the last active owner, never yourself; only an owner
   removes an owner.
5. **Approval limits** (`GET/PUT /settings/approval-limits`, one row per tenant, `If-Match`,
   owner-only writes): a limit per role (used when a member has no personal limit; owners never
   need one), the quotation margin floor (a quotation whose known margin is below it can't be
   sent: 409 `below_margin_floor`; QUO-07's approval request is C1) and a payment threshold
   (move-money approvals at or above it get the `large_payment` risk flag and only an owner may
   approve them).
6. **Workspace switcher**: `GET /me/workspaces` reads memberships across tenants through the
   `user_workspaces(user_id)` SECURITY DEFINER function owned by the scheduler role (returns tenant
   ids, roles and statuses only), like the due-work functions (ADR 0009 §6).

Clerk Backend API calls (checked against clerk.com/docs on 2026-12-01, `app/clients/auth/clerk.py`):
create invitation with `expires_in_days` (1-365; we send `INVITATION_EXPIRY_DAYS`, 1-30), revoke
with an optional `requesting_user_id`, and `DELETE /organizations/{id}/memberships/{user_id}` to
remove a member.

## Amendment A1 (2026-12-01): workspace data-rights paths (ADR 0081)

ADR 0081 left the workspace routes to this work. No aliases; the old paths answer 404.

| Before | After |
|---|---|
| `POST /workspace/export` | `POST /workspace/exports` → 202 + the request (`queued`), `Location: /api/v1/workspace/data-requests/{data_request_id}` (`create_workspace_export`) |
| `POST /workspace/delete {confirm_name}` | `POST /workspace/deletion-request {confirm_name}` → 202 + the request (`scheduled`, `scheduled_for`, `retention_basis`); 409 when one is open (`request_workspace_deletion`) |
| — | `GET /workspace/deletion-request` → the open deletion request (scheduled or running) with `retention_basis`; 404 when none (`get_workspace_deletion_request`) |
| `POST /workspace/delete/cancel` | `DELETE /workspace/deletion-request` → 200 + the request, now `cancelled`; 404 when none is open, 409 once the purge is running (`cancel_workspace_deletion`) |
| `/workspace/members/{membership_id}` | `/workspace/members/{member_id}` (PATCH, DELETE; same id) |
| `/workspace/data-requests/{request_id}` | `/workspace/data-requests/{data_request_id}` |

The deletion request is a singleton sub-resource of the workspace (at most one open, partial
unique index from ADR 0068), so it has no id in its path; its row id still appears in
`GET /workspace/data-requests`. All of them stay owner-only (`workspace:data`).

The new routes of this work follow the same scheme: `/bank-accounts/{bank_account_id}`,
`/parties/{party_id}/bank-accounts/{bank_account_id}` (+ `POST …/verify`),
`/payment-terms/{payment_term_id}`, `/registrations/{registration_id}`,
`/workspace/invitations/{invitation_id}`, and the registration type catalogue is its own
collection, `GET /registration-types` (not `/registrations/types`, which shared a path segment
with `{registration_id}`).
