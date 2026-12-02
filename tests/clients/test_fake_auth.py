"""The fake auth provider's tokens, including a verified second factor (ADR 0119 §3)."""

from __future__ import annotations

import pytest

from app.clients.auth.fake import FakeAuthProvider, fake_token
from app.core.exceptions import UnauthorizedError


async def test_plain_token_has_no_second_factor() -> None:
    p = await FakeAuthProvider().verify(fake_token("org_1", "user_1"))
    assert (p.provider, p.org_external_id, p.subject) == ("fake", "org_1", "user_1")
    assert p.second_factor_verified is False
    assert p.second_factor_age_minutes is None


async def test_mfa_token_has_a_verified_second_factor() -> None:
    token = fake_token("org_1", "user_1", mfa=True)
    assert token == "fake:org_1:user_1:mfa"
    p = await FakeAuthProvider().verify(token)
    assert p.second_factor_verified is True
    assert p.second_factor_age_minutes == 0


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "fake",
        "fake:org",
        "fake::user",
        "fake:org:",
        "fake:org:user:otp",
        "real:org:user",
        "fake:org:user:mfa:extra",
    ],
)
async def test_malformed_tokens_are_refused(bad: str) -> None:
    with pytest.raises(UnauthorizedError):
        await FakeAuthProvider().verify(bad)
