"""Authentication interface (ADR 0004). The provider proves identity; roles live in our DB."""

from __future__ import annotations

from typing import Protocol

from pydantic import BaseModel, ConfigDict


class Principal(BaseModel):
    """Who the token belongs to, in the provider's terms.

    `org_external_id` maps to our tenant and `subject` to our user via lookup
    tables (M1); provider ids never become our primary keys.
    """

    model_config = ConfigDict(frozen=True)

    provider: str
    subject: str
    org_external_id: str | None
    email: str | None = None
    # A second factor was verified in this session (ADR 0119 §3): Clerk's `fva` claim, or `mfa`
    # in the standard `amr` claim. Its age in minutes when the provider reports one.
    second_factor_verified: bool = False
    second_factor_age_minutes: int | None = None


class AuthProvider(Protocol):
    async def verify(self, bearer_token: str) -> Principal:
        """Return the principal or raise `UnauthenticatedError`."""
        ...


# ---------------------------------------------------------------- organization directory (ADR 0077)
#
# The auth provider also owns organization invitations and memberships: an invitation emails the
# invitee a link; accepting it creates the provider's membership, which reaches us through the
# provider's webhook (ADR 0037). Roles still live only in our database. Called only by the outbox
# (hard rule 4): `app/clients/auth/sender.py` carries out the `auth.*` outbox kinds.


class InvitationRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    org_external_id: str
    email: str
    # Our invitation id, echoed in the provider's metadata (correlation only, never a role).
    invitation_id: str
    inviter_subject: str | None = None
    redirect_url: str | None = None
    expires_in_days: int | None = None


class InvitationResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    external_id: str
    status: str


class DirectoryUser(BaseModel):
    """A user as the auth provider's directory knows them (ADR 0262). Read from the provider's
    backend API, never from token claims."""

    model_config = ConfigDict(frozen=True)

    subject: str
    email: str  # the primary email address, lowercased
    first_name: str | None = None
    last_name: str | None = None


class DirectoryMembership(BaseModel):
    """A user's membership of an organization in the auth provider (ADR 0262). `role` is the
    provider's role key (e.g. Clerk's `org:admin`); our roles never come from it (ADR 0009)."""

    model_config = ConfigDict(frozen=True)

    org_external_id: str
    user_subject: str
    role: str
    # Who created the organization, when the provider says: its creator becomes the owner of a
    # workspace that has none, exactly as the membership webhook decides (ADR 0077).
    org_created_by: str | None = None


class DirectoryError(Exception):
    """The provider refused (`retryable` False) or could not be reached (`retryable` True)."""

    def __init__(self, message: str, *, retryable: bool) -> None:
        super().__init__(message)
        self.retryable = retryable


class OrganizationDirectory(Protocol):
    async def create_invitation(self, request: InvitationRequest) -> InvitationResult: ...

    async def revoke_invitation(
        self, org_external_id: str, external_id: str, *, requesting_subject: str | None
    ) -> None:
        """Revoke a pending invitation. An invitation that is already gone is not an error."""
        ...

    async def remove_membership(self, org_external_id: str, user_subject: str) -> None:
        """Remove the user from the organization. Not a member any more is not an error."""
        ...

    async def get_user(self, user_subject: str) -> DirectoryUser | None:
        """The user, or None when the provider has no such user (or none with an email).
        Raises `DirectoryError` when the provider refuses or can't be reached (ADR 0262)."""
        ...

    async def get_membership(
        self, org_external_id: str, user_subject: str
    ) -> DirectoryMembership | None:
        """The user's membership of the organization, or None when they are not a member (or
        the organization doesn't exist). Raises `DirectoryError` like `get_user` (ADR 0262)."""
        ...

    # --- #28 create workspace (ADR 0457)

    async def create_organization(
        self, *, name: str, created_by: str, public_metadata: dict[str, object]
    ) -> str:
        """Create an organization with `created_by` as its first member; returns its id.
        Raises DirectoryError (retryable for network/429/5xx)."""
        ...

    # --- #410 application-level external invitations (ADR 0450)
    # An outside person (broker, forwarder, buyer or supplier contact) is invited to the
    # application, never to an organization: accepting creates a sign-in and no membership.

    async def create_user_invitation(self, request: UserInvitationRequest) -> UserInvitationResult:
        """Invite the person to the application, never to an organization. When the address
        already has a user, creates nothing and answers status "existing_user". Idempotent per
        invitation_key. Raises DirectoryError (retryable or not) like the other calls."""
        ...

    async def revoke_user_invitation(self, external_id: str) -> None:
        """Revoke a pending application invitation. One that no longer exists is not an error."""
        ...


from typing import Literal  # noqa: E402

from pydantic import Field  # noqa: E402


class UserInvitationRequest(BaseModel):
    """An application-level invitation (ADR 0450): lets the person create a sign-in, joins no
    organization, carries no role."""

    model_config = ConfigDict(frozen=True)

    email: str
    # Set by the sender from the outbox item's TenantContext, never from the payload.
    tenant_id: str
    # Our external_users.id (#173); correlation only.
    external_user_id: str
    # The outbox item's idempotency key: a retry of the same item reuses the invitation.
    invitation_key: str
    redirect_url: str | None = None
    expires_in_days: int | None = Field(default=None, ge=1, le=365)


class UserInvitationResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    # The provider's invitation id; None when none was created.
    external_id: str | None
    status: Literal["pending", "existing_user"]
    # Set only with status "existing_user".
    existing_user_subject: str | None = None
