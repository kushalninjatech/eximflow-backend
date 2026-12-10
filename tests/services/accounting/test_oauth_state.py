"""The accounting OAuth `state` (ADR 0395 "API and sending"): sealed with the field-encryption
key, bound to workspace, member and provider, 10 minutes. Hermetic; single use is proved against
Postgres in `tests/integration/accounting/test_accounting_api.py`."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.clients.kms.fake import fake_key_encryption_keys
from app.clients.kms.local import LocalKeyEncryptionKeys
from app.core.accounting_constants import AccountingProviderKey
from app.services.accounting.oauth_state import (
    STATE_TTL,
    InvalidStateError,
    issue_state,
    open_state,
)

NOW = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
XERO = AccountingProviderKey.XERO
TENANT = uuid.UUID("01970000-0000-7000-8000-000000000001")
MEMBER = uuid.UUID("01970000-0000-7000-8000-000000000002")


def _issue(provider: AccountingProviderKey = XERO) -> str:
    token, _ = issue_state(
        fake_key_encryption_keys(), tenant_id=TENANT, member_id=MEMBER, provider=provider, now=NOW
    )
    return token


def test_round_trip_carries_tenant_member_provider_and_expiry() -> None:
    token, issued = issue_state(
        fake_key_encryption_keys(), tenant_id=TENANT, member_id=MEMBER, provider=XERO, now=NOW
    )
    opened = open_state(fake_key_encryption_keys(), token, provider=XERO, now=NOW)
    assert opened == issued
    assert (opened.tenant_id, opened.member_id, opened.provider) == (TENANT, MEMBER, XERO)
    assert opened.expires_at == NOW + STATE_TTL == NOW + timedelta(minutes=10)
    # It reveals nothing: no id or provider in clear.
    assert str(TENANT) not in token
    assert "xero" not in token
    # Every state is new (its own nonce), even for the same member and second.
    assert _issue() != _issue()


def test_expired_after_ten_minutes() -> None:
    token = _issue()
    keys = fake_key_encryption_keys()
    open_state(keys, token, provider=XERO, now=NOW + timedelta(minutes=9, seconds=59))
    with pytest.raises(InvalidStateError):
        open_state(keys, token, provider=XERO, now=NOW + timedelta(minutes=10))


def test_bound_to_its_provider() -> None:
    with pytest.raises(InvalidStateError):
        open_state(
            fake_key_encryption_keys(), _issue(), provider=AccountingProviderKey.QUICKBOOKS, now=NOW
        )


@pytest.mark.parametrize(
    "mangle",
    [
        lambda t: t[:-2] + ("AA" if not t.endswith("AA") else "BB"),  # a changed byte
        lambda t: t.split(".")[0],  # no sealed part
        lambda t: "",
        lambda t: "not-a-state",
        lambda t: t + ".extra",
        lambda t: "x" * 5000,
    ],
)
def test_tampered_or_malformed_is_refused(mangle: object) -> None:
    assert callable(mangle)
    with pytest.raises(InvalidStateError):
        open_state(fake_key_encryption_keys(), mangle(_issue()), provider=XERO, now=NOW)


def test_another_key_cannot_open_or_forge_it() -> None:
    other = LocalKeyEncryptionKeys({"dev": bytes(32)})  # same key id, another key
    with pytest.raises(InvalidStateError):
        open_state(other, _issue(), provider=XERO, now=NOW)
    forged, _ = issue_state(other, tenant_id=uuid.uuid4(), member_id=MEMBER, provider=XERO, now=NOW)
    with pytest.raises(InvalidStateError):
        open_state(fake_key_encryption_keys(), forged, provider=XERO, now=NOW)
