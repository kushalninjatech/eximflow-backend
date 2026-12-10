"""The OAuth `state` of an accounting connect (ADR 0395 "API and sending").

The callback is unauthenticated, so the state alone says which workspace, member and provider a
returning browser belongs to. It is sealed (AES-GCM through the field-encryption key-encryption
key, ADR 0067: authenticated, so it can't be forged or altered, and encrypted, so it reveals
nothing) with the provider and purpose bound as associated data, carries a random nonce and
expires 10 minutes after it was made. Single use is enforced by the caller, which records the
nonce in the workspace's own transaction (`AccountingOAuthCallback`).

A state is a secret: never logged.
"""

from __future__ import annotations

import base64
import binascii
import json
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final

from app.clients.kms.base import KeyEncryptionKeys, KeyUnavailableError
from app.core.accounting_constants import AccountingProviderKey

STATE_TTL: Final = timedelta(minutes=10)
_AAD_PREFIX: Final = b"eximflow:accounting_oauth_state:v1:"
_MAX_STATE: Final = 4096


class InvalidStateError(Exception):
    """The state is malformed, forged, for another provider, or expired."""


@dataclass(frozen=True)
class OAuthState:
    tenant_id: uuid.UUID
    member_id: uuid.UUID
    provider: AccountingProviderKey
    nonce: str
    expires_at: datetime


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _aad(provider: AccountingProviderKey) -> bytes:
    return _AAD_PREFIX + provider.value.encode()


def issue_state(
    keys: KeyEncryptionKeys,
    *,
    tenant_id: uuid.UUID,
    member_id: uuid.UUID,
    provider: AccountingProviderKey,
    now: datetime,
) -> tuple[str, OAuthState]:
    """A new sealed state for this member's connect, and what it carries."""
    state = OAuthState(
        tenant_id=tenant_id,
        member_id=member_id,
        provider=provider,
        nonce=secrets.token_urlsafe(24),
        expires_at=now + STATE_TTL,
    )
    payload = json.dumps(
        {
            "t": str(tenant_id),
            "m": str(member_id),
            "p": provider.value,
            "n": state.nonce,
            "e": int(state.expires_at.timestamp()),
        },
        separators=(",", ":"),
    ).encode()
    kid, sealed = keys.wrap(payload, aad=_aad(provider))
    return f"{_b64(kid.encode())}.{_b64(sealed)}", state


def open_state(
    keys: KeyEncryptionKeys, token: str, *, provider: AccountingProviderKey, now: datetime
) -> OAuthState:
    """What a state carries, if it was made here for `provider` and hasn't expired."""
    if not token or len(token) > _MAX_STATE or token.count(".") != 1:
        raise InvalidStateError("malformed")
    kid_part, sealed_part = token.split(".")
    try:
        kid = _unb64(kid_part).decode("ascii")
        sealed = _unb64(sealed_part)
        payload = keys.unwrap(kid, sealed, aad=_aad(provider))
        data = json.loads(payload)
        state = OAuthState(
            tenant_id=uuid.UUID(str(data["t"])),
            member_id=uuid.UUID(str(data["m"])),
            provider=AccountingProviderKey(str(data["p"])),
            nonce=str(data["n"]),
            expires_at=datetime.fromtimestamp(int(data["e"]), tz=UTC),
        )
    except (
        KeyUnavailableError,
        binascii.Error,
        UnicodeDecodeError,
        ValueError,
        KeyError,
        TypeError,
    ):
        raise InvalidStateError("not ours") from None
    if state.provider is not provider:
        raise InvalidStateError("other provider")
    if state.expires_at <= now:
        raise InvalidStateError("expired")
    return state
