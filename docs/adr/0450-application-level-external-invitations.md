# 0450 · Application-level external invitations (no organization membership)

- Status: accepted
- Date: 2026-12-04
- Implements: #410 (E11, Build Map BM-169 prerequisite); screens SET-06b, POR-02…06 consume it later
- Extends: ADR 0009 (identity: roles never travel to the provider), ADR 0037 (Clerk webhooks),
  ADR 0077 (roles, invitations and memberships), ADR 0262 (just-in-time provisioning)
- Unblocks: #173 (outside people, portal foundation) / ADR 0410 (proposed in #173)

## Context

Outside people (a customs broker, a forwarder, a buyer's or supplier's contact) need an EximFlow
sign-in to use the portal, but they must never become members of the workspace that invites them.

The only invitation the auth directory could send was an organization invitation:
`OrganizationDirectory.create_invitation` → `ClerkOrganizationDirectory.create_invitation` →
`POST /organizations/{id}/invitations` with `role: "org:member"`. When the invitee accepts, Clerk
sends `organizationMembership.created`, and `ClerkSyncService._membership` calls
`ensure_membership`, which creates a `Membership` with the role of the person's open member
invitation, else `viewer`. Just-in-time provisioning (ADR 0262) does the same on the first request.
#173 stopped on exactly this finding (ADR 0410 draft, branch `t/173-outside-people`, commit
`5cf729d`).

Three options were weighed there:

- **A. A Clerk application invitation** (`POST /v1/invitations`): the person gets a sign-in and
  joins no organization. **Chosen.**
- B. Tag an organization invitation and teach the webhook and JIT to skip it. Rejected: unsafe by
  default. The person would still be a Clerk organization member (a seat, the organization
  switcher, `org_id` in their token), and any path that forgets the tag makes them a member.
- C. Send our own invitation email and let the person sign up normally. Rejected: duplicates what
  Clerk already does (link expiry, revocation, the hosted sign-up), with no gain.

## Decision

### 1. Two outbox kinds, two directory methods

`AuthOutboxKind` gains `auth.external_invitation.create` and `auth.external_invitation.revoke`,
carried out by the existing `OrganizationActionSender` (so `build_action_senders` wires both
without a factory change). `OrganizationDirectory` gains:

- `create_user_invitation(UserInvitationRequest) -> UserInvitationResult`
- `revoke_user_invitation(external_id) -> None`

Payloads (what #173 enqueues; unknown keys are ignored):

- create: `{"email", "external_user_id", "redirect_url" | null, "expires_in_days" | null,
  "summary"}`. The sender sets `tenant_id = str(ctx.tenant_id)` and `invitation_key =` the outbox
  item's idempotency key. A `tenant_id` or `invitation_key` in the payload is ignored. The item's
  `provider_message_id` is Clerk's invitation id, or **None** when the address already has a user
  (no invitation exists, so there is nothing to revoke later).
- revoke: `{"external_id", "summary"}`; `provider_message_id` = `external_id`.

A malformed payload fails the item for good; a `DirectoryError` keeps its retryability. The
invitation carries **no** role, organization id or inviter (ADR 0009 §2).

### 2. Clerk endpoints (verified)

Sources, all accessed 2026-12-04: the OpenAPI spec `github.com/clerk/openapi-specs` file
`bapi/2026-08-20.yml` (operations `CreateInvitation`, `ListInvitations`, `RevokeInvitation`,
`GetUserList`); clerk.com/docs/reference/backend-api/tag/invitations;
clerk.com/docs/reference/backend/invitations/create-invitation;
clerk.com/docs/reference/backend/invitations/revoke-invitation; clerk.com/docs/guides/users/inviting.

- `POST /v1/invitations` (`CreateInvitation`): "Creates a new invitation for the given email
  address and sends the invitation email." Body (`additionalProperties: false`): `email_address`
  (required), `public_metadata` ("Once the user accepts the invitation and signs up, these
  metadata will end up in the user's public metadata"), `redirect_url`, `notify` (default true),
  `ignore_existing` (default false: "Whether an invitation should be created if there is already
  an existing invitation for this email address, or it's claimed by another user"),
  `expires_in_days` (1–365, default 30), `template_slug`. 200 `Invitation` (`id`,
  `email_address`, `public_metadata`, `revoked`, `status` pending | accepted | revoked | expired,
  `url`, `expires_at`, `created_at`, `updated_at`); 400 `ClerkErrors`; 422. The guide: "Invitations
  are only used to invite users to your application"; nothing adds the user to an organization.
- `GET /v1/invitations?email_address=<e>&status=pending` (`ListInvitations`): a JSON **array** of
  `Invitation` (without `paginated=true`); `email_address` accepts up to 100 addresses.
- `GET /v1/users?email_address=<e>&limit=1` (`GetUserList`): a JSON **array** of `User`; "Any email
  addresses not found are ignored".
- `POST /v1/invitations/{invitation_id}/revoke` (`RevokeInvitation`): no body; 200 `Invitation`
  with `revoked: true`; 400 `ClerkErrors`; 404 `ResourceNotFound`. "Revoking an invitation will
  prevent the user from using the invitation link that was sent to them. However, it doesn't
  prevent the user from signing up if they follow the sign up flow. Only active (i.e. non-revoked)
  invitations can be revoked."
- `DELETE /v1/invitations/{invitation_id}` (`DeleteInvitation`) also exists: it removes the
  invitation record and Clerk's stored copies of the email (a data-erasure request from someone
  who never signed up). Not used yet.

### 3. The create algorithm

`ClerkOrganizationDirectory.create_user_invitation(request)`, in this order:

1. **Existing user?** `GET /users?email_address=<email>&limit=1`. A non-empty array → status
   `existing_user` with the first user's id, and **no POST**. Clerk refuses an invitation for an
   existing address anyway, and an existing user (a broker serving two exporters) needs no new
   sign-in; telling them they were given access is #173's or the portal's job, through the email
   outbox.
2. **Same outbox item retried?** `GET /invitations?email_address=<email>&status=pending`. An item
   whose `public_metadata.eximflow_invitation_key` **and** `eximflow_tenant_id` equal the request's
   → return it as `pending`, no POST. A retry after a timeout never sends a second email.
3. **Otherwise** `POST /invitations` with `email_address`, the metadata, `notify: true`,
   `ignore_existing: true`, and `redirect_url` / `expires_in_days` only when set. `ignore_existing`
   because another workspace's, or an earlier resend's, pending invitation for the same address
   must not block this one; existing users were handled in step 1. An answer without a non-empty
   string `id` is a non-retryable `DirectoryError`.
4. **Never** an `/organizations/...` path, and never `role`, `organization_id`, `inviter_user_id`,
   `private_metadata` or `template_slug`.

Errors map as for the organization calls: network, 429 and 5xx are retryable; any other 4xx is
refused for good with Clerk's error `code` only (never the message, which may echo the address).
A 404 is tolerated only by revoke (already gone); a lookup that answers 404 is an error, never "no
user" (which would invite an existing user). The array endpoints are read by a sibling of `_call`
(`_call_list`) that keeps only object items; `_call` is unchanged for its existing callers.

The fake (`FakeOrganizationDirectory`) keeps separate state (`user_invitations` with ids
`inv_fake_<6 digits>`, `revoked_user_invitations`), answers `existing_user` when a seeded user has
the same email (any case), is idempotent on `(tenant_id, invitation_key)`, honours `fail_next`, and
never writes the organization path's `invitations`, `memberships`, `revoked` or `removed`.

### 4. Metadata is correlation only

Exactly four keys, nothing else:

```json
{"eximflow_kind": "external", "eximflow_tenant_id": "<uuid>",
 "eximflow_external_user_id": "<uuid>", "eximflow_invitation_key": "<idempotency key>"}
```

Clerk copies them to the user's public metadata on sign-up, where the user can read them. No code
reads them to make an authorization decision. The portal resolver (a later #12 ticket) matches the
invited row by the Clerk user's verified primary email from the Backend API (ADR 0262 §2,
ADR 0410 §5). The metadata never holds names, emails, party ids or roles.

### 5. Why an accepted external invitation can never create a membership

Without an organization nothing can create one, and this ticket changes none of these:

- The membership webhook needs `organizationMembership.*`, which Clerk only sends for an
  organization. `user.created` / `user.updated` create the user and auth identity only.
- `AuthService.resolve` refuses a principal without `org_external_id` with 403 "Choose a workspace
  to continue." before any lookup or JIT.
- JIT creates a membership only when Clerk's `GET /organizations/{org}/memberships?user_id=`
  returns one for the token's organization. A token naming the inviting workspace's organization
  gets none, so 403 "You don't have access to this workspace."

Proven end to end (real dispatcher, database, signed webhook and auth dependency with JIT) by
`tests/integration/access/test_external_invitation_no_membership.py::test_ac7_external_invitee_never_becomes_a_member`:
the item is sent with one application invitation and no organization invitation; `user.created`
with the invitation's metadata creates the user and identity and no membership; a no-organization
session gets 403 "Choose a workspace to continue." with no directory lookup; a session naming the
workspace's organization gets 403 "You don't have access to this workspace." on `/me` and a
member route after JIT asked and got no membership; afterwards there is still no membership row
and no membership audit row.

## Still to verify

Each is also a note in `app/clients/auth/clerk.py` and an entry in
`docs/reference/verify_register.yaml` (ENG-CLERK-APP-INVITE-*).

- TODO(verify): the Clerk error `code` returned when the address already has a user, or already
  has a pending invitation, while `ignore_existing` is false. The design does not depend on it.
- TODO(verify): whether `GET /v1/users?email_address=` also matches a user's secondary or
  unverified addresses. Any match is treated as "existing user".
- TODO(verify): what Clerk does with `ignore_existing: true` for an address that belongs to an
  existing user: is an email still sent, and where does the link lead? The step-1 lookup avoids
  this except in a race.
- TODO(verify): the error `code` when revoking an invitation that is already accepted, revoked or
  expired (the documented 400). It fails the outbox item for good either way; #173 only revokes
  while its row is `invited`.
- TODO(verify): the instance's "Membership required" setting, **a configuration prerequisite for
  the portal sign-in ticket**. Clerk organizations created on or after 2025-08-22 default to
  "Membership required" (clerk.com/docs/guides/organizations/configure,
  clerk.com/docs/guides/configure/session-tasks): a user with no organization gets a
  `choose-organization` session task after sign-in, so an external invitee would be asked to
  create or choose an organization. Creating one goes through the normal new-workspace path
  (`organization.created`, sign-up screening) and is never a membership of the inviting
  workspace, so the invariant above holds, but the portal would be unusable. No setting is
  changed here.

## Consequences

- #173 enqueues `auth.external_invitation.create` / `.revoke` with the payloads above instead of a
  member invitation. The kind names, the payload shapes and `provider_message_id` (the Clerk
  invitation id, or None for an existing user) are a contract; changing them needs the
  orchestrator.
- No route, table, column, setting, event type or migration. The member-invitation path
  (`auth.invitation.*`, `auth.membership.remove`, `AccessService`, ADR 0077) is unchanged.
