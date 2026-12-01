"""Clerk Backend API adapter for organization invitations and memberships (ADR 0077).

Checked on 2026-12-01 against clerk.com/docs (guides/organizations/add-members/invitations,
reference/backend/organization/*):

- Base `https://api.clerk.com/v1`, header `Authorization: Bearer <secret key>`, JSON bodies.
- `POST /organizations/{organization_id}/invitations` with `email_address`, `role`
  (e.g. `org:member`), `inviter_user_id`, optional `redirect_url` and `public_metadata` (copied to
  the membership after sign-up). Returns the `OrganizationInvitation` (`id`, `email_address`,
  `role`, `status` pending | accepted | revoked | expired). Rate limit 250/hour per instance; 429
  carries `Retry-After`.
- `POST /organizations/{organization_id}/invitations/{invitation_id}/revoke` with
  `requesting_user_id`.

TODO(verify): `expires_in_days` on create; `DELETE /organizations/{organization_id}/memberships/
{user_id}` for removing a member (the documented SDK call is `deleteOrganizationMembership`); and
whether `requesting_user_id` may be omitted on revoke. Clerk roles are always `org:member`: our
roles never travel to Clerk (ADR 0009 §2).
"""

from __future__ import annotations

from typing import Any

import httpx

from app.clients.auth.base import DirectoryError, InvitationRequest, InvitationResult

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
    ) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(
                base_url=self._base,
                headers=self._headers,
                timeout=TIMEOUT_S,
                transport=self._transport,
            ) as client:
                response = await client.request(method, path, json=body)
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
            body["expires_in_days"] = request.expires_in_days  # TODO(verify)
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
        await self._call(  # TODO(verify): endpoint shape
            "DELETE",
            f"/organizations/{org_external_id}/memberships/{user_subject}",
            missing_ok=True,
        )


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
