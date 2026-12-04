"""Carries out the `auth.*` outbox kinds through the organization directory (ADR 0077).

The outbox dispatcher hands each claimed item to `send` (hard rule 4: nothing calls the auth
provider from a request). A refused call fails the item for good; an unreachable provider is
retried with backoff. The provider's invitation id comes back as the item's provider message id,
which is how a later revoke finds it.
"""

from __future__ import annotations

from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, JsonValue, ValidationError

from app.clients.auth.base import (
    DirectoryError,
    InvitationRequest,
    OrganizationDirectory,
    UserInvitationRequest,
)
from app.clients.channels.base import SendError, SendResult
from app.core.access_constants import AuthOutboxKind
from app.core.tenancy import TenantContext


class _Payload(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class RevokePayload(_Payload):
    org_external_id: str
    external_id: str
    requesting_subject: str | None = None


class RemoveMemberPayload(_Payload):
    org_external_id: str
    user_subject: str


class ExternalInvitePayload(_Payload):
    """`auth.external_invitation.create` (ADR 0450). The tenant and the invitation key come
    from the outbox item, never from here: a `tenant_id` or `invitation_key` is ignored."""

    email: str
    external_user_id: str
    redirect_url: str | None = None
    expires_in_days: int | None = None


class ExternalRevokePayload(_Payload):
    external_id: str


class OrganizationActionSender:
    def __init__(self, directory: OrganizationDirectory) -> None:
        self._directory = directory

    @property
    def kinds(self) -> frozenset[str]:
        return frozenset(k.value for k in AuthOutboxKind)

    async def send(
        self,
        ctx: TenantContext,
        kind: str,
        payload: Mapping[str, JsonValue],
        *,
        idempotency_key: str,
    ) -> SendResult:
        try:
            match kind:
                case AuthOutboxKind.INVITE:
                    request = InvitationRequest.model_validate(dict(payload))
                    result = await self._directory.create_invitation(request)
                    return SendResult(provider=None, provider_message_id=result.external_id)
                case AuthOutboxKind.REVOKE:
                    revoke = RevokePayload.model_validate(dict(payload))
                    await self._directory.revoke_invitation(
                        revoke.org_external_id,
                        revoke.external_id,
                        requesting_subject=revoke.requesting_subject,
                    )
                    return SendResult(provider=None, provider_message_id=revoke.external_id)
                case AuthOutboxKind.REMOVE_MEMBER:
                    remove = RemoveMemberPayload.model_validate(dict(payload))
                    await self._directory.remove_membership(
                        remove.org_external_id, remove.user_subject
                    )
                    return SendResult(provider=None, provider_message_id=None)
                case AuthOutboxKind.EXTERNAL_INVITE:
                    invite = ExternalInvitePayload.model_validate(dict(payload))
                    user_invitation = UserInvitationRequest(
                        email=invite.email,
                        tenant_id=str(ctx.tenant_id),
                        external_user_id=invite.external_user_id,
                        invitation_key=idempotency_key,
                        redirect_url=invite.redirect_url,
                        expires_in_days=invite.expires_in_days,
                    )
                    created = await self._directory.create_user_invitation(user_invitation)
                    # None for an existing user: no invitation exists, nothing to revoke later.
                    return SendResult(provider=None, provider_message_id=created.external_id)
                case AuthOutboxKind.EXTERNAL_REVOKE:
                    withdraw = ExternalRevokePayload.model_validate(dict(payload))
                    await self._directory.revoke_user_invitation(withdraw.external_id)
                    return SendResult(provider=None, provider_message_id=withdraw.external_id)
        except ValidationError as exc:
            raise SendError("malformed auth outbox payload", retryable=False) from exc
        except DirectoryError as exc:
            raise SendError(str(exc), retryable=exc.retryable) from exc
        raise SendError(f"unsupported kind {kind}", retryable=False)
