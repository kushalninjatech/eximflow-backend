# 0410 · External identities and portal scoping

- Status: accepted (the §0 prerequisite landed with #410 / ADR 0450)
- Date: 2026-12-04
- Implements: #173 (E11, Build Map BM-169); screens SET-06b (outside people), POR-02…06 (consumers)
- Extends: ADR 0009 (identity), 0037 (Clerk webhooks), 0077 (roles, invitations), 0145 (field
  policy), 0146 (non-member principals), 0262 (just-in-time provisioning)

## 0. Prerequisite: an invitation that never makes a member (resolved by #410, ADR 0450)

#173 says an outside person is invited through the auth provider's invitation **and** that an
outside person is never a member. When #173 was first picked up (`dev` d4dc8ceb) those two
decisions couldn't both hold:

1. The only invitation the auth directory could send was an **organization** invitation
   (`OrganizationDirectory.create_invitation` → Clerk `POST /v1/organizations/{id}/invitations`
   with `role: "org:member"`, outbox kind `auth.invitation.create`).
2. Accepting it makes the person a member of the Clerk organization: `organizationMembership.created`
   → `ClerkSyncService._membership` → `ensure_membership` creates a `Membership` (the open member
   invitation's role, else `viewer`), and just-in-time provisioning (ADR 0262) does the same.
3. So an outside person invited that way would have become a `viewer` member: listed in
   `/members`, a seat, able to read costs, suppliers and bank details.

Three options were weighed: **A**, an application-level Clerk invitation (`POST /v1/invitations`,
no organization); B, tag an organization invitation and skip it in the webhook and JIT (rejected:
the person is still a Clerk organization member, so one missed check makes them a member); C, our
own email (rejected: a second invitation channel, the account is still a Clerk account).

**Resolution.** Option A shipped as the prerequisite #410 (PR #412, ADR 0450): the outbox kinds
`auth.external_invitation.create` / `auth.external_invitation.revoke`, carried out by
`OrganizationActionSender` through `OrganizationDirectory.create_user_invitation` /
`revoke_user_invitation`. ADR 0450 §5 proves end to end that an accepted external invitation
creates no membership. #173 uses only those kinds and never `auth.invitation.*`:

- **Invite** (create, resend): one `auth.external_invitation.create` item with payload
  `{"email", "external_user_id", "redirect_url": null, "expires_in_days", "summary"}`,
  idempotency key `external-user:<id>:invite:<n>` (n = 1 for the first invitation, +1 per
  resend), subject `external_user` / id. `expires_in_days` is the workspace invitation lifetime
  (`INVITATION_EXPIRY_DAYS`, 7 by default) and `invite_expires_at` = now + that lifetime.
  `redirect_url` stays null (Clerk's hosted sign-up) until the portal sign-in ticket gives the
  portal its own address.
- **Withdraw** (resend; archive of anyone who never signed in, i.e. `auth_subject` is null,
  whether `invited` or suspended before signing in): the previous invite item is cancelled if still
  pending; if it was already sent with a provider id, one `auth.external_invitation.revoke` item
  (`{"external_id", "summary"}`, key `external-user:<id>:revoke:<n>`) withdraws it. A sent item
  without a provider id (the address already had a Clerk user, ADR 0450 §3) has nothing to revoke.
- **Mid-send**: an invite item the dispatcher is sending (`dispatching`, also when it claims the
  item between our read and the cancel) can't be cancelled and has no provider id yet to revoke.
  Archive and resend then answer 409 `external_user_invite_sending` and change nothing; the
  caller retries once the item has been sent (seconds; at most the dispatch lease if a worker
  died), and the retry revokes it. Refusing keeps the rule "every invitation we sent is withdrawn"
  without a hook in the dispatcher.
- `external_users.invitation_external_id` records the provider's invitation id whenever a write
  sees it on the sent item; the outbox item stays the source of truth.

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
  provider invitation withdrawn through the outbox (§0). One live row per (tenant, lower(email)).
- A member changes status only between "can use the portal" and "suspended": PATCH
  `status=suspended` suspends an `invited` or `active` row; PATCH `status=active` lifts a
  suspension, back to `active` if the person has signed in (`auth_subject` set) and back to
  `invited` if not (only the sign-in resolver makes a row `active` for the first time). `active`
  on a row that isn't suspended changes nothing. `resend-invite` is for `invited` rows only (409
  `external_user_not_invited`): it withdraws the previous invitation, sends a new one and moves
  `invite_expires_at`. An archived row takes no PATCH or resend (409 `subject_archived`).
- The address is stored trimmed and lower-cased in `varchar(320)` (as `invitations.email`), and
  the live-address index is on `lower(email)`. The ticket's `citext` would add a Postgres
  extension the database doesn't have yet for no gain over that index.
- Every write is audited and emits `external_user.invited`, `external_user.updated` or
  `external_user.archived`. PATCH/DELETE take `If-Match`; POST takes `Idempotency-Key`.

## 2. Access modes

- `all_for_party`: every record where their party plays their role, evaluated at read time (a new
  shipment for that party is visible without a new grant). No grant rows are stored.
- `selected`: exactly the records in `external_access_grants` (`subject_type` `shipment` or
  `purchase_order`, `subject_id`). Each id must be a live record of that party in the role that
  matches the kind, else 422 `access_record_not_found`; PATCH replaces the whole set in one
  transaction. Switching to `all_for_party` deletes the set, and ids sent with `all_for_party`
  are ignored (none are stored; the read shows empty lists, so a client sees what was kept).
- `external_access_grants` is indexed on `(tenant_id, subject_type, subject_id)` for the portal
  read tickets' "who outside can see this record".
- What a selected id must be (checked on create and on every access change, live records only):

  | kind | `shipment_ids` | `purchase_order_ids` |
  |---|---|---|
  | `cha` | `shipments.cha_id` = the party | none allowed |
  | `forwarder` | `shipments.forwarder_id` = the party | none allowed |
  | `buyer` | `shipments.customer_id` = the party | none allowed (a buyer never sees purchase orders, §4) |
  | `supplier` | `shipments.shipper_id` = the party | `purchase_orders.supplier_id` = the party |

  Anything else, including an archived record or another tenant's id, is 422
  `access_record_not_found` with the offending ids. Repeated ids are stored once.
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

- #173 builds on #410's external invitation kinds; the tables, `ExternalUserRead`, the routes and
  the rules above are the contract the portal tickets of #12 rely on.
- One more provider call kind and one more outbox kind to monitor (ADR 0450).
- Member and portal identities never share a resolution path, so a bug in one can't widen the
  other.
