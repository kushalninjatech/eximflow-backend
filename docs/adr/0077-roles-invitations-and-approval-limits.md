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

`TODO(verify)`: Clerk's `expires_in_days` on create, `DELETE /organizations/{id}/memberships/
{user_id}` and whether `requesting_user_id` is optional on revoke (see `app/clients/auth/clerk.py`).
