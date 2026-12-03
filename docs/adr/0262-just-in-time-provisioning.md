# 0262 · Just-in-time provisioning from the auth provider

- Status: accepted
- Date: 2026-12-03
- Implements: #22 (E03); screens ACC-01, ACC-02, ACC-04
- Extends: ADR 0037 (Clerk webhooks), ADR 0077 (roles, invitations and memberships), ADR 0120
  (sign-up screening)

## Context

Users, auth identities and memberships reach us through Clerk's webhooks (`ClerkSyncService`,
ADR 0037/0077). Svix delivers them with a delay that is usually seconds but can be minutes when it
retries. Until they arrive, `AuthService.resolve` answers 401 "This account isn't set up yet." (no
auth identity) or 403 "You don't have access to this workspace." (no membership), so the first
screens after sign-up or after accepting an invitation failed at random.

## Decision

### 1. Webhooks stay primary; the first request fills the gap

When a **verified** token's identity or membership is missing, `AuthService.resolve` asks the
auth provider's directory and creates what is missing, then answers the request normally. Both
paths write through the same helpers, extracted from `ClerkSyncService` without changing webhook
behaviour:

- `ensure_user(sessions, provider=, subject=, email=, name=, update=)`: the user behind the auth
  identity, linked by email when a user with that email exists, created otherwise.
- `ensure_membership(sessions, tenant_id, user_id, email=, is_creator=, active=, reactivate=)`:
  a new membership takes the role of the user's open invitation, else `viewer` (disabled when the
  latest invitation was revoked), except the organization's creator in a workspace with no owner,
  who becomes `owner`; audited (`membership`, "Member added as …" / "… joined as …") and, for an
  accepted invitation, the `invitation.accepted` event.

Whichever comes first creates the rows; the other finds them (one identity, one membership). A
later `organizationMembership.created` is a no-op. JIT passes `reactivate=False`, so a member
disabled here is never re-enabled by a request; only a **missing** membership is created.

### 2. Only for Clerk, only after verification, never the tenant

- JIT runs only when the principal's provider is `clerk` (`Principal.provider`, from the OIDC
  verifier's `AUTH_PROVIDER`) **and** a directory is configured (`AUTH_PROVIDER=clerk` and
  `CLERK_SECRET_KEY` set: `jit_directory()`). With `fake` or `oidc` nothing changes and the
  directory is never asked.
- Email, names and membership come from Clerk's Backend API, never from token claims:
  `GET /v1/users/{user_id}` (the primary email, lowercased, as the `user.*` webhook chooses;
  without a primary only a **verified** address, `verification.status == "verified"`, because the
  email links an existing user and claims open invitations) and `GET /v1/organizations/{organization_id}/memberships?user_id=…`
  (the membership's `role` and `organization.created_by`). Verified on 2026-12-03 against Clerk's
  Backend API reference (`clerk/openapi-specs`, `bapi/2026-08-20.yml`). The adapter accepts only an
  item whose `public_user_data.user_id` is the token's subject and whose `organization.id` is the
  token's organization (an item without one is refused); the service checks the same again.
- Our role never comes from Clerk's role key (`org:admin`, `org:member`): roles live in our
  database (ADR 0009 §2). The key is carried on `DirectoryMembership.role` for diagnostics only.
  `DirectoryMembership.org_created_by` (optional) lets JIT apply the webhook's creator rule.
- The tenant is never created just in time (a workspace exists only after screening: the
  `organization.*` webhook or `POST /workspaces`). A membership is created only in the tenant
  whose `external_org_id` is the token's organization.
- A refused (screened-out) organization answers 403 `workspace_refused` before anything is asked,
  including for a user whose identity hasn't arrived yet (the answer they get once the `user.*`
  webhook lands).

### 3. Bounded cost and failure

- A negative answer (no such user / membership, or an answer about another user or organization)
  and a provider failure (`DirectoryError`: 429, 5xx, timeouts, refusals) are remembered per process
  for 60 seconds, keyed by the lookup and (`provider`, `subject`, `org`) (`NegativeCache`, at most
  10 000 entries: expired ones are dropped first, then the oldest). Within that minute the request
  answers today's 401/403 without calling Clerk.
- Failures are logged (`jit_lookup_failed`, with the lookup and organization, never an email) and
  answered with today's 401/403, never a 500.
- Clerk calls happen outside any database transaction.

### 4. Parallel first requests converge

An app that has just signed in fires several requests at once, and the webhook can land at the
same moment, so several writers often find the same rows missing. The unique keys
(`users.email`, `auth_identities (provider, subject)`, `memberships (tenant_id, user_id)`) keep
one row each; a JIT write they refuse re-reads the identity (or membership) once and, when the
winner's row is there, carries on with it (`jit_user_converged` / `jit_membership_converged`), so
every request answers normally. Only when no row exists is the failure raised (the existing
409/500 handling).

### 5. Wiring

`AuthService(sessions, directory=None)`: the default looks up the configured directory lazily, only
when a row is missing, so `get_current_user` in `deps.py` is unchanged.

## Consequences

- The first request after sign-up or invitation acceptance succeeds without waiting for webhooks;
  webhooks still converge every row (names, removals, re-joins).
- At most two Clerk Backend API calls per new person, and at most one per (lookup, person,
  organization) per minute per process for a bad client; Clerk's rate limits apply to the instance.
- Parallel first requests, or JIT racing the webhook, all succeed with one identity and one
  membership (§4); the losers' transactions roll back, so only the winner's audit row remains.
- Known gap: the `user.*` webhook (`clerk_sync_service.primary_email`, unchanged by this ADR)
  still falls back to the first address without checking its verification when a user has no
  primary email; JIT does not. Aligning the webhook is left to a follow-up.
- The negative cache is per process: with N API processes a bad client can cause up to N lookups
  per minute.
