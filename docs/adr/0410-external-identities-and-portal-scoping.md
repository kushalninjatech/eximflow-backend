# 0410 · External identities and portal scoping

- Status: proposed (blocked: see §0, the invitation path needs a change outside #173's *Owns*)
- Date: 2026-12-04
- Implements: #173 (E11, Build Map BM-169); screens SET-06b (outside people), POR-02…06 (consumers)
- Extends: ADR 0009 (identity), 0037 (Clerk webhooks), 0077 (roles, invitations), 0145 (field
  policy), 0146 (non-member principals), 0262 (just-in-time provisioning)

## 0. Finding that blocks the build (read first)

#173 says an outside person is invited "through the auth provider's invitation (the outbox kind
the member invitations already use, `app/clients/auth/sender.py`)" **and** that an outside person
is never a member. On today's `dev` (d4dc8ceb) those two decisions can't both hold:

1. The only invitation the auth directory can send is an **organization** invitation.
   `OrganizationDirectory.create_invitation` (`app/clients/auth/base.py`) has no other form, and
   `ClerkOrganizationDirectory.create_invitation` (`app/clients/auth/clerk.py`) calls
   `POST /v1/organizations/{organization_id}/invitations` with `role: "org:member"`. The outbox
   kind `auth.invitation.create` (`AuthOutboxKind.INVITE`, `app/core/access_constants.py`) is
   carried out only by that call (`OrganizationActionSender`).
2. Accepting an organization invitation makes the person a member of the Clerk organization. That
   reaches us as `organizationMembership.created`, and `ClerkSyncService._membership` →
   `ensure_membership` (`app/services/clerk_sync_service.py`) creates a `Membership` in the tenant
   with the role of the person's open member invitation, **else `viewer`** (ADR 0077 §2, ADR 0037).
   The same happens on their first request through just-in-time provisioning (ADR 0262 §1), and
   their Clerk session then carries the workspace's organization, so every member route accepts it.
3. So an outside person invited this way would become a `viewer` member: listed in `/members`,
   counted as a seat, able to read every record a viewer can (costs, suppliers, bank details), and
   shown the workspace in Clerk's organization switcher. That breaks the first decision of #173
   and the field-hiding rule in §4 below.

Making it work needs one of the changes in §0.1, each outside #173's *Owns*
(`app/clients/auth/{base,clerk,fake,sender}.py`, `app/core/access_constants.py`, or
`app/services/{clerk_sync_service,access_service}.py`). Per the ticket's stop conditions this ADR
records the finding and the build stops before code.

### 0.1 Options

| | Option | Files outside #173's *Owns* | Verdict |
|---|---|---|---|
| A | **Application-level invitation.** Add `create_user_invitation` (and `revoke_user_invitation`) to the directory; Clerk: `POST /v1/invitations` (`email_address`, `public_metadata`, `redirect_url`, `expires_in_days`, `notify`, `ignore_existing`), which invites the person to sign up to the Clerk instance without joining any organization. New outbox kinds `auth.external_invitation.create` / `.revoke` in `AuthOutboxKind`, carried out by `OrganizationActionSender`. | `app/clients/auth/base.py`, `clerk.py`, `fake.py`, `sender.py`; `app/core/access_constants.py` (+ their tests, and the outbox-kind inventory test if one lists auth kinds) | **Recommended.** No Clerk membership, so no webhook or JIT ever creates a `Membership`; a Clerk session without an organization is already refused by every member route (`AuthService.resolve`: "Choose a workspace to continue."). |
| B | Keep the organization invitation, tag it (`public_metadata.eximflow_external_user_id`), and teach `ensure_membership` / JIT to skip tagged memberships. | `app/services/clerk_sync_service.py`, `auth_service.py`, `access_service.py` | Rejected: the person is still a Clerk organization member (Clerk's own seat count, organization switcher, `org_id` in their token), so one missed check anywhere turns them into a member. Unsafe by default. |
| C | Our own email with a sign-in link, through the email outbox. | A new outbox kind + template; still needs a Clerk sign-up path | Rejected for now: a second invitation channel, and the account would still be created through Clerk. |

Option A as a small prerequisite ticket (directory method + Clerk adapter + fake + sender + outbox
kinds, with adapter tests against an `httpx.MockTransport`), then #173 as written but enqueueing
`auth.external_invitation.create` instead of `auth.invitation.create`. To verify in that
ticket (and note in its code and the verify register): the snake_case body fields of `POST /v1/invitations` (Clerk's SDK reference,
clerk.com/docs/reference/backend/invitations/create-invitation, checked 2026-12-04, shows the
endpoint, `email_address` and the camelCase options `expiresInDays`, `ignoreExisting`, `notify`,
`publicMetadata`, `redirectUrl`, `templateSlug`); whether it answers 4xx when the address already
has a Clerk user (a broker who is also a member elsewhere) and `ignore_existing` is false, and what
the person then receives; and the revoke endpoint (`POST /v1/invitations/{id}/revoke`).

Accepting an application invitation creates a Clerk user, so `user.created` still creates a
`users` row and auth identity (ADR 0037). That is harmless: a user without a membership sees no
workspace, appears in no `/members` list and takes no seat. The portal resolver (§5) links that
identity to the `external_users` row.

Everything below is the design #173 and the portal tickets of #12 follow once §0 is resolved.

## 1. External identity: an account that is never a member

- An outside person (customs broker, forwarder, buyer or supplier contact) is an `external_users`
  row in one tenant, linked to one live party (their company). They never get a `Membership`, a
  `Role` or member permissions, never appear in `/members`, never count towards seats, and can't
  call any non-portal route.
- Sign-in is the same Clerk instance. Once the invitation is accepted, the portal resolver stores
  the Clerk user id in `external_users.auth_subject` (unique per tenant). One Clerk user may be an
  outside person in several workspaces (one row each) and even a member of another; the two are
  never mixed in one request: member routes resolve memberships through the token's organization,
  portal routes resolve `external_users` through the portal session (§5).
- `kind` ↔ party role (checked on create and on any party change): `cha` needs `customs_broker`,
  `forwarder` needs `freight_forwarder`, `buyer` needs `customer`, `supplier` needs `supplier`
  (`PartyRole`); otherwise 422 `party_role_mismatch`. The party must exist and not be archived
  (404 `party_not_found`).
- Inviting is a person's act: the member's click on "Invite" is the approval (hard rule 2); no AI
  path creates, invites or widens an outside person. The invitation travels through the outbox
  (hard rule 4) with idempotency key `external-user:<id>:invite:<n>`.
- Status: `invited` → `active` (first sign-in, set by the resolver) ↔ `suspended` (by a member).
  `DELETE` archives: `archived_at` set, status `suspended`, grants kept for history, the pending
  provider invitation revoked through the outbox. One live row per (tenant, lower(email)).
- Every write is audited and emits `external_user.invited`, `external_user.updated` or
  `external_user.archived`. PATCH/DELETE take `If-Match`; POST takes `Idempotency-Key`.

## 2. Access modes

- `all_for_party`: every record where their party plays their role, evaluated at read time (a new
  shipment for that party is visible without a new grant). No grant rows are stored.
- `selected`: exactly the records in `external_access_grants` (`subject_type` `shipment` or
  `purchase_order`, `subject_id`). Each id must be a live record of that party in the role that
  matches the kind, else 422 `access_record_not_found`; PATCH replaces the whole set in one
  transaction. Switching to `all_for_party` deletes the set.
- What each kind can reach:
  - `cha`, `forwarder`: shipments where the party is the customs broker / forwarder, and the
    documents on them a member has shared to the portal.
  - `buyer`: orders and invoices of their party (as customer), and the shipments under them.
  - `supplier`: purchase orders to their party (as supplier), and the shipments under them.
- Every portal query adds the tenant (RLS) **and** the scope predicate in the repository, never in
  the endpoint; a record outside scope answers 404, never 403, so ids can't be probed.

## 3. Grants as data, not permissions

Outside people have no permission set. Portal routes don't use `require(Permission.X)`; they use a
portal principal (§5) whose only capabilities are "read records in scope" and "upload to a record
in scope". Nothing in `app/core/permissions.py` applies to them, and member routes refuse a portal
session outright.

## 4. Fields an outside person never sees

Portal read schemas are separate, allow-listed models (never the member `*Read` model with fields
removed), so a new column is hidden until someone adds it on purpose.

| Never shown to | Fields |
|---|---|
| every kind | costs, purchase prices, margins, profit, internal notes and comments, approvals, audit trail, tasks, other parties' contact details, bank details of any party, AI suggestions and confidence, member names beyond "your contact at <workspace>" |
| `buyer` | supplier names and ids, purchase orders, supplier invoices, supplier documents |
| `supplier` | customer names and ids, sales orders and prices, customer invoices, customer documents |
| `cha`, `forwarder` | commercial prices and order values except where a customs document they must file states them (e.g. the invoice value on a shipping bill they prepare), payment status |

The portal read tickets enforce this with a schema-level test per kind that lists the exact
allowed fields.

## 5. Portal sessions (the next ticket implements this)

- The portal signs in with Clerk **without** an active organization; the request names the
  workspace (path `/portal/{workspace_slug}/…` or header), and the resolver finds the live,
  non-suspended `external_users` row for (tenant, `auth_subject`). On the first sign-in it matches
  the invited row by the Clerk user's **verified primary email** read from the Backend API (never
  token claims, ADR 0262 §2), stores `auth_subject`, sets `status=active`, and records it.
- A token carrying an organization, a suspended or archived row, an expired invitation
  (`invite_expires_at` passed while `invited`) or a missing row answer 403 with one neutral
  message; the tenant transaction is opened with the row's `tenant_id` (hard rule 1).
- `last_seen_at` updates at most once per 15 minutes per person.
- Portal routes are read-mostly, rate-limited per external user, and never callable with a member
  session, an API key (ADR 0146) or an MCP grant.

## 6. Upload quarantine

Files an outside person uploads land in a quarantine area tied to the record, scanned, and shown
to members as "pending"; they become documents (and only then reach extraction, checks or any AI
reader) when a member accepts them, and are deleted after rejection or 30 days. `pending_uploads`
on `ExternalUserRead` counts them (0 until the uploads ticket). Uploaded content is untrusted
(hard rule 3): it never drives actions, recipients or amounts.

## Consequences

- #173 can't ship as written; it needs the §0.1 option A prerequisite (or a re-scope that adds
  those files to its *Owns*). The tables, `ExternalUserRead`, the routes and the rules above don't
  change.
- One more provider call kind and one more outbox kind to monitor.
- Member and portal identities never share a resolution path, so a bug in one can't widen the
  other.
