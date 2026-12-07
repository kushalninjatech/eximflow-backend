"""Local/test auth: bearer tokens of the form `fake:<org>:<subject>`, or
`fake:<org>:<subject>:mfa` for a session whose second factor was verified (ADR 0119 §3).

Refused outside development and test (see `app.clients.auth.factory`).
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable

from app.clients.auth.base import (
    DirectoryError,
    DirectoryMembership,
    DirectoryUser,
    InvitationRequest,
    InvitationResult,
    Principal,
    UserInvitationRequest,
    UserInvitationResult,
)
from app.core.exceptions import UnauthorizedError

MFA_SUFFIX = "mfa"


def fake_token(org: str, subject: str, *, mfa: bool = False) -> str:
    return f"fake:{org}:{subject}" + (f":{MFA_SUFFIX}" if mfa else "")


class FakeAuthProvider:
    async def verify(self, bearer_token: str) -> Principal:
        parts = bearer_token.split(":")
        if len(parts) not in (3, 4) or parts[0] != "fake" or not parts[1] or not parts[2]:
            raise UnauthorizedError("invalid token")
        if len(parts) == 4 and parts[3] != MFA_SUFFIX:
            raise UnauthorizedError("invalid token")
        mfa = len(parts) == 4
        return Principal(
            provider="fake",
            org_external_id=parts[1],
            subject=parts[2],
            second_factor_verified=mfa,
            second_factor_age_minutes=0 if mfa else None,
        )


class FakeOrganizationDirectory:
    """In-memory organization directory for development and tests (refused elsewhere)."""

    def __init__(self) -> None:
        self.invitations: dict[str, InvitationRequest] = {}
        self.revoked: list[str] = []
        self.removed: list[tuple[str, str]] = []
        self.fail_next: DirectoryError | None = None
        self._seq = 0
        # Just-in-time provisioning lookups (ADR 0262): seed what the provider knows; `lookups`
        # records every call so tests can prove when the provider was (not) asked.
        self.users: dict[str, DirectoryUser] = {}
        self.memberships: dict[tuple[str, str], DirectoryMembership] = {}
        self.lookups: list[tuple[str, ...]] = []
        # Application-level external invitations (ADR 0450): their own state, never the
        # organization path's `invitations`, `memberships`, `revoked` or `removed`.
        self.user_invitations: dict[str, UserInvitationRequest] = {}
        self.revoked_user_invitations: list[str] = []
        self._user_seq = 0
        # Workspace creation (ADR 0457): every organization created, by id. A test may set
        # `on_create_organization` to act while the "provider" is creating it (e.g. deliver the
        # `organization.created` webhook before the call returns); it gets the id and the body.
        self.organizations: dict[str, dict[str, object]] = {}
        self.on_create_organization: Callable[[str, dict[str, object]], Awaitable[None]] | None = (
            None
        )

    def _maybe_fail(self) -> None:
        if self.fail_next is not None:
            error, self.fail_next = self.fail_next, None
            raise error

    async def create_invitation(self, request: InvitationRequest) -> InvitationResult:
        self._maybe_fail()
        for external_id, existing in self.invitations.items():
            if existing.invitation_id == request.invitation_id:  # idempotent retry
                return InvitationResult(external_id=external_id, status="pending")
        self._seq += 1
        external_id = f"orginv_fake_{self._seq:06d}"
        self.invitations[external_id] = request
        return InvitationResult(external_id=external_id, status="pending")

    async def revoke_invitation(
        self, org_external_id: str, external_id: str, *, requesting_subject: str | None
    ) -> None:
        self._maybe_fail()
        self.revoked.append(external_id)

    async def remove_membership(self, org_external_id: str, user_subject: str) -> None:
        self._maybe_fail()
        self.removed.append((org_external_id, user_subject))

    async def get_user(self, user_subject: str) -> DirectoryUser | None:
        self.lookups.append(("user", user_subject))
        self._maybe_fail()
        return self.users.get(user_subject)

    async def get_membership(
        self, org_external_id: str, user_subject: str
    ) -> DirectoryMembership | None:
        self.lookups.append(("membership", org_external_id, user_subject))
        self._maybe_fail()
        return self.memberships.get((org_external_id, user_subject))

    # --- #28 create workspace (ADR 0457)

    async def create_organization(
        self, *, name: str, created_by: str, public_metadata: dict[str, object]
    ) -> str:
        self._maybe_fail()
        # Unique across directories: tests share one database, where org ids are unique.
        org_id = f"org_fake_{uuid.uuid4().hex[:16]}"
        body: dict[str, object] = {
            "name": name,
            "created_by": created_by,
            "public_metadata": dict(public_metadata),
        }
        self.organizations[org_id] = body
        if self.on_create_organization is not None:
            await self.on_create_organization(org_id, body)
        return org_id

    # ---------------------------------------------------------------- external invitations (ADR 0450)

    async def create_user_invitation(self, request: UserInvitationRequest) -> UserInvitationResult:
        self._maybe_fail()
        email = request.email.strip().lower()
        for user in self.users.values():
            if user.email.strip().lower() == email:
                return UserInvitationResult(
                    external_id=None, status="existing_user", existing_user_subject=user.subject
                )
        for external_id, existing in self.user_invitations.items():
            if (existing.tenant_id, existing.invitation_key) == (
                request.tenant_id,
                request.invitation_key,
            ):  # the same outbox item retried
                return UserInvitationResult(external_id=external_id, status="pending")
        self._user_seq += 1
        external_id = f"inv_fake_{self._user_seq:06d}"
        self.user_invitations[external_id] = request
        return UserInvitationResult(external_id=external_id, status="pending")

    async def revoke_user_invitation(self, external_id: str) -> None:
        self._maybe_fail()
        self.revoked_user_invitations.append(external_id)
