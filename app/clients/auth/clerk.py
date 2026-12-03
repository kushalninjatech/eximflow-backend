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

    async def _call(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        missing_ok: bool = False,
        params: dict[str, str] | None = None,
    ) -> dict[str, Any]:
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
            return {}
        if response.status_code == 429 or response.status_code >= 500:
            raise DirectoryError(f"clerk {response.status_code}", retryable=True)
        if response.status_code >= 400:
            raise DirectoryError(f"clerk refused: {_error_code(response)}", retryable=False)
        if not response.content:
            return {}
        data = response.json()
        return data if isinstance(data, dict) else {}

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
