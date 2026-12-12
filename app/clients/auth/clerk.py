"""Clerk Backend API adapter for organization invitations and memberships (ADR 0077).

Checked on 2026-12-01 against clerk.com/docs (reference/backend/organization/
create-organization-invitation, revoke-organization-invitation, delete-organization-membership;
guides/how-clerk-works/system-limits):

- Base `https://api.clerk.com/v1`, header `Authorization: Bearer <secret key>`, JSON bodies.
- `POST /organizations/{organization_id}/invitations`: `email_address` and `role` required;
  optional `inviter_user_id`, `expires_in_days` (1-365, default 30), `redirect_url`,
  `public_metadata` (copied to the membership after sign-up) and `private_metadata`. Returns the
  `OrganizationInvitation` (`id`, `email_address`, `role`, `status` pending | accepted | revoked |
  expired). Rate limit 250 requests/hour per instance; a 429 carries `Retry-After`.
- `POST /organizations/{organization_id}/invitations/{invitation_id}/revoke`: optional
  `requesting_user_id` (who revokes).
- `DELETE /organizations/{organization_id}/memberships/{user_id}` removes a member.

Just-in-time provisioning lookups (ADR 0262), checked on 2026-12-03 against Clerk's Backend API
reference (clerk.com/docs/reference/backend-api, generated from github.com/clerk/openapi-specs
`bapi/2026-08-20.yml`, operations `GetUser` and `ListOrganizationMemberships`) and
clerk.com/docs/reference/backend/organization/get-organization-membership-list:

- `GET /users/{user_id}` returns the `User` (`id`, `first_name`, `last_name`,
  `primary_email_address_id`, `email_addresses[]` of `{id, email_address}`); 404 when unknown.
- `GET /organizations/{organization_id}/memberships?user_id=<id>&limit=<n>`: `user_id` is an array
  filter ("Returns users with the user IDs specified", up to 100); answers `{data, total_count}`
  with `OrganizationMembership` items (`role`, `organization` with `id` and `created_by`,
  `public_user_data.user_id`).

Clerk roles are always `org:member`: our roles never travel to Clerk (ADR 0009 §2).

Application-level (external) invitations (ADR 0450), checked on 2026-12-04 against
github.com/clerk/openapi-specs `bapi/2026-08-20.yml` (operations `CreateInvitation`,
`ListInvitations`, `RevokeInvitation`, `GetUserList`), clerk.com/docs/reference/backend-api/tag/
invitations, clerk.com/docs/reference/backend/invitations/create-invitation and
revoke-invitation, and clerk.com/docs/guides/users/inviting:

- `POST /invitations` invites to the application, never to an organization ("Invitations are only
  used to invite users to your application"). Body (`additionalProperties: false`):
  `email_address` (required), `public_metadata` (copied to the user's public metadata on
  sign-up), `redirect_url`, `notify` (default true), `ignore_existing` (default false: "Whether an
  invitation should be created if there is already an existing invitation for this email address,
  or it's claimed by another user"), `expires_in_days` (1-365, default 30), `template_slug`.
  Returns the `Invitation` (`id`, `email_address`, `public_metadata`, `revoked`, `status` pending |
  accepted | revoked | expired, `url`, `expires_at`); 400 `ClerkErrors`; 422.
- `GET /invitations?email_address=<e>&status=pending` answers a JSON array of `Invitation`
  (without `paginated=true`); `email_address` accepts up to 100 addresses.
- `GET /users?email_address=<e>&limit=1` answers a JSON array of `User` ("Any email addresses not
  found are ignored").
- `POST /invitations/{invitation_id}/revoke`, no body: 200 `Invitation` (`revoked: true`); 400 for
  an invitation that is no longer active; 404 when unknown. Revoking stops the link, not a sign-up
  through the normal flow.
- `DELETE /invitations/{invitation_id}` (data erasure) exists and is not used yet.

Never `role`, `organization_id`, `inviter_user_id`, `private_metadata` or `template_slug` on an
application invitation, and never an `/organizations/...` path: an outside person joins no
organization, so nothing can create a membership for them (ADR 0450).

Workspace creation from the app (ADR 0457), checked on 2026-12-07 against
github.com/clerk/openapi-specs `bapi/2026-08-20.yml` (operation `CreateOrganization`, schemas
`Organization` and `OrganizationMembership`) and
clerk.com/docs/reference/backend/organization/create-organization:

- `POST /organizations`, body `name` (required, max 256, no URLs or HTML), `created_by` ("The ID
  of the User who will become the administrator for the new organization"), `public_metadata`
  ("read-only from the Frontend API and fully accessible (read/write) from the Backend API"),
  optional `slug`, `private_metadata`, `max_allowed_memberships`, `role_set_key`. Answers 200 with
  the `Organization` (`id`, `public_metadata`, `created_by`); 400 `ClerkErrors`, 402, 403, 422.
- We send exactly `name`, `created_by` and `public_metadata` (never a `slug`: our slug is ours).
- The `OrganizationMembership` object (webhook `organizationMembership.*` data) embeds the full
  `Organization`, whose `public_metadata` is required: the webhook can adopt a claimed workspace
  from `public_metadata.eximflow_tenant_id` whichever event arrives first.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

import httpx

from app.clients.auth.base import (
    DirectoryError,
    DirectoryMembership,
    DirectoryUser,
    InvitationRequest,
    InvitationResult,
    UserInvitationRequest,
    UserInvitationResult,
)

CLERK_MEMBER_ROLE = "org:member"
TIMEOUT_S = 10.0


class ClerkOrganizationDirectory:
    def __init__(
        self,
        secret_key: str,
        *,
        base_url: str = "https://api.clerk.com/v1",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._headers = {"Authorization": f"Bearer {secret_key}", "Accept": "application/json"}
        self._transport = transport

    async def _send(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None,
        *,
        missing_ok: bool,
        params: dict[str, str] | None,
    ) -> httpx.Response | None:
        """The answer, or None for a 404 when `missing_ok`. Network, 429 and 5xx are retryable;
        any other 4xx is a refusal carrying Clerk's error code only."""
        try:
            async with httpx.AsyncClient(
                base_url=self._base,
                headers=self._headers,
                timeout=TIMEOUT_S,
                transport=self._transport,
            ) as client:
                response = await client.request(method, path, json=body, params=params)
        except httpx.HTTPError as exc:
            raise DirectoryError(
                f"clerk unreachable: {type(exc).__name__}", retryable=True
            ) from exc
        if response.status_code == 404 and missing_ok:
            return None
        if response.status_code == 429 or response.status_code >= 500:
            raise DirectoryError(f"clerk {response.status_code}", retryable=True)
        if response.status_code >= 400:
            raise DirectoryError(f"clerk refused: {_error_code(response)}", retryable=False)
        return response

    async def _call(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        missing_ok: bool = False,
        params: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        response = await self._send(method, path, body, missing_ok=missing_ok, params=params)
        if response is None or not response.content:
            return {}
        data = response.json()
        return data if isinstance(data, dict) else {}

    async def _call_list(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        """For endpoints that answer a JSON array (`GetUserList`, `ListInvitations`): its object
        items; anything else in it is ignored."""
        response = await self._send(method, path, None, missing_ok=False, params=params)
        if response is None or not response.content:
            return []
        data = response.json()
        if not isinstance(data, list):
            return []
        return [item for item in data if isinstance(item, dict)]

    async def create_invitation(self, request: InvitationRequest) -> InvitationResult:
        body: dict[str, Any] = {
            "email_address": request.email,
            "role": CLERK_MEMBER_ROLE,
            "public_metadata": {"eximflow_invitation_id": request.invitation_id},
        }
        if request.inviter_subject:
            body["inviter_user_id"] = request.inviter_subject
        if request.redirect_url:
            body["redirect_url"] = request.redirect_url
        if request.expires_in_days:
            body["expires_in_days"] = request.expires_in_days
        data = await self._call(
            "POST", f"/organizations/{request.org_external_id}/invitations", body
        )
        external_id = data.get("id")
        if not isinstance(external_id, str) or not external_id:
            raise DirectoryError("clerk answered without an invitation id", retryable=False)
        status = data.get("status")
        return InvitationResult(
            external_id=external_id, status=status if isinstance(status, str) else "pending"
        )

    async def revoke_invitation(
        self, org_external_id: str, external_id: str, *, requesting_subject: str | None
    ) -> None:
        body = {"requesting_user_id": requesting_subject} if requesting_subject else {}
        await self._call(
            "POST",
            f"/organizations/{org_external_id}/invitations/{external_id}/revoke",
            body,
            missing_ok=True,
        )

    async def remove_membership(self, org_external_id: str, user_subject: str) -> None:
        await self._call(
            "DELETE",
            f"/organizations/{org_external_id}/memberships/{user_subject}",
            missing_ok=True,
        )

    async def get_user(self, user_subject: str) -> DirectoryUser | None:
        data = await self._call("GET", f"/users/{_segment(user_subject)}", missing_ok=True)
        if data.get("id") != user_subject:
            return None
        email = _primary_email(data)
        if email is None:
            return None
        return DirectoryUser(
            subject=user_subject,
            email=email,
            first_name=_text(data.get("first_name")),
            last_name=_text(data.get("last_name")),
        )

    async def get_membership(
        self, org_external_id: str, user_subject: str
    ) -> DirectoryMembership | None:
        data = await self._call(
            "GET",
            f"/organizations/{_segment(org_external_id)}/memberships",
            params={"user_id": user_subject, "limit": "10"},
            missing_ok=True,
        )
        items = data.get("data")
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict):
                continue
            member = item.get("public_user_data")
            org = item.get("organization")
            role = item.get("role")
            # The filter is Clerk's; we still only accept the exact user in the exact org.
            if not isinstance(member, dict) or member.get("user_id") != user_subject:
                continue
            if not isinstance(org, dict) or org.get("id") != org_external_id:
                continue
            return DirectoryMembership(
                org_external_id=org_external_id,
                user_subject=user_subject,
                role=role if isinstance(role, str) else "",
                org_created_by=_text(org.get("created_by")),
            )
        return None

    # --- #28 create workspace (ADR 0457)

    async def create_organization(
        self, *, name: str, created_by: str, public_metadata: dict[str, object]
    ) -> str:
        body: dict[str, Any] = {
            "name": name,
            "created_by": created_by,
            "public_metadata": public_metadata,
        }
        data = await self._call("POST", "/organizations", body)
        org_id = data.get("id")
        if not isinstance(org_id, str) or not org_id:
            raise DirectoryError("clerk answered without an organization id", retryable=False)
        return org_id

    # ---------------------------------------------------------------- external invitations (ADR 0450)

    async def create_user_invitation(self, request: UserInvitationRequest) -> UserInvitationResult:
        """Look up an existing user, then a pending invitation of the same outbox item, then
        create one. Never an organization path, a role or an inviter (ADR 0450)."""
        # TODO(verify): the instance's "Membership required" setting (default for Clerk
        # organizations created on or after 2025-08-22) gives an organization-less user a
        # `choose-organization` session task after sign-in. Never a membership of the inviting
        # workspace, but the portal is unusable until the portal sign-in ticket configures it.
        # 1. Existing user: no invitation (Clerk refuses one for an existing address anyway).
        # TODO(verify): whether `GET /users?email_address=` also matches a user's secondary or
        # unverified addresses; any match is treated as "existing user".
        users = await self._call_list(
            "GET", "/users", params={"email_address": request.email, "limit": "1"}
        )
        if users:
            subject = users[0].get("id")
            if not isinstance(subject, str) or not subject:
                raise DirectoryError("clerk answered a user without an id", retryable=False)
            return UserInvitationResult(
                external_id=None, status="existing_user", existing_user_subject=subject
            )

        # 2. The same outbox item retried (a timeout after Clerk created it): reuse it, no email.
        pending = await self._call_list(
            "GET", "/invitations", params={"email_address": request.email, "status": "pending"}
        )
        for item in pending:
            meta = item.get("public_metadata")
            external_id = item.get("id")
            if (
                isinstance(meta, dict)
                and meta.get(META_INVITATION_KEY) == request.invitation_key
                and meta.get(META_TENANT_ID) == request.tenant_id
                and item.get("status", "pending") == "pending"
                and isinstance(external_id, str)
                and external_id
            ):
                return UserInvitationResult(external_id=external_id, status="pending")

        # 3. A new invitation. `ignore_existing`: another workspace's, or an earlier resend's,
        # pending invitation for the same address must not block this one; existing users were
        # handled in step 1.
        # TODO(verify): the Clerk error `code` when the address already has a user, or already
        # has a pending invitation, while `ignore_existing` is false (not relied on here).
        # TODO(verify): what Clerk does with `ignore_existing: true` for an address that belongs
        # to an existing user (is an email still sent, where does the link lead); step 1 avoids
        # it except in a race.
        body: dict[str, Any] = {
            "email_address": request.email,
            "public_metadata": external_metadata(request),
            "notify": True,
            "ignore_existing": True,
        }
        if request.redirect_url:
            body["redirect_url"] = request.redirect_url
        if request.expires_in_days:
            body["expires_in_days"] = request.expires_in_days
        data = await self._call("POST", "/invitations", body)
        external_id = data.get("id")
        if not isinstance(external_id, str) or not external_id:
            raise DirectoryError("clerk answered without an invitation id", retryable=False)
        return UserInvitationResult(external_id=external_id, status="pending")

    async def revoke_user_invitation(self, external_id: str) -> None:
        # TODO(verify): the Clerk error `code` of the documented 400 when the invitation is
        # already accepted, revoked or expired; it fails the item for good either way.
        await self._call("POST", f"/invitations/{_segment(external_id)}/revoke", missing_ok=True)


# Clerk copies these to the user's public metadata on sign-up, where the user can read them:
# correlation only, never an authorization input (ADR 0450).
META_KIND = "eximflow_kind"
META_TENANT_ID = "eximflow_tenant_id"
META_EXTERNAL_USER_ID = "eximflow_external_user_id"
META_INVITATION_KEY = "eximflow_invitation_key"
EXTERNAL_KIND = "external"


def external_metadata(request: UserInvitationRequest) -> dict[str, str]:
    """Exactly the four correlation keys: no name, email, party id or role."""
    return {
        META_KIND: EXTERNAL_KIND,
        META_TENANT_ID: request.tenant_id,
        META_EXTERNAL_USER_ID: request.external_user_id,
        META_INVITATION_KEY: request.invitation_key,
    }


def _segment(value: str) -> str:
    """One URL path segment: an id can never reach another endpoint."""
    return quote(value, safe="")


def _text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text or None


def _primary_email(user: dict[str, Any]) -> str | None:
    """The primary email address, as the `user.*` webhook chooses it
    (`clerk_sync_service.primary_email`), so both paths store the same address. Without a primary,
    only a verified address (`verification.status == "verified"`): the email links an existing
    user and claims open invitations, so an unverified one is never used (ADR 0262 §2)."""
    emails = user.get("email_addresses")
    if not isinstance(emails, list):
        return None
    found = [e for e in emails if isinstance(e, dict) and _text(e.get("email_address"))]
    primary = user.get("primary_email_address_id")
    chosen = next((e for e in found if e.get("id") == primary), None)
    if chosen is None:
        chosen = next((e for e in found if _verified(e)), None)
    if chosen is None:
        return None
    return str(chosen["email_address"]).strip().lower()


def _verified(email: dict[str, Any]) -> bool:
    verification = email.get("verification")
    return isinstance(verification, dict) and verification.get("status") == "verified"


def _error_code(response: httpx.Response) -> str:
    """Clerk's machine code of the first error (never the message, which may echo input)."""
    try:
        data = response.json()
    except ValueError:
        return str(response.status_code)
    errors = data.get("errors") if isinstance(data, dict) else None
    if isinstance(errors, list) and errors and isinstance(errors[0], dict):
        code = errors[0].get("code")
        if isinstance(code, str):
            return code[:100]
    return str(response.status_code)
