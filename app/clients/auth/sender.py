"""Carries out the `auth.*` outbox kinds through the organization directory (ADR 0077).

The outbox dispatcher hands each claimed item to `send` (hard rule 4: nothing calls the auth
provider from a request). A refused call fails the item for good; an unreachable provider is
retried with backoff. The provider's invitation id comes back as the item's provider message id,
which is how a later revoke finds it.
"""

from __future__ import annotations

from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, JsonValue, ValidationError

from app.clients.auth.base import DirectoryError, InvitationRequest, OrganizationDirectory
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
        except ValidationError as exc:
            raise SendError("malformed auth outbox payload", retryable=False) from exc
        except DirectoryError as exc:
            raise SendError(str(exc), retryable=exc.retryable) from exc
        raise SendError(f"unsupported kind {kind}", retryable=False)
