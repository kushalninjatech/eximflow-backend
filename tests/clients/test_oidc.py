"""OIDC/Clerk token verification with locally generated keys (no network)."""

from __future__ import annotations

import time
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from pydantic import SecretStr

from app.clients.auth.oidc import OIDCAuthProvider, claim_at, second_factor
from app.core.config import Settings
from app.core.exceptions import ConfigError, UnauthorizedError

ISSUER = "https://synthetic-app.clerk.accounts.dev"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class _SigningKey:
    def __init__(self, key: Any) -> None:
        self.key = key


class FakeJWKS:
    """Stands in for PyJWKClient: returns our public key for any token."""

    def __init__(self, key: rsa.RSAPrivateKey = KEY) -> None:
        self._public = key.public_key()

    def get_signing_key_from_jwt(self, token: str) -> _SigningKey:
        return _SigningKey(self._public)


def settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "auth_provider": "clerk",
        "auth_issuer": ISSUER,
        "auth_jwks_url": f"{ISSUER}/.well-known/jwks.json",
    }
    base.update(overrides)
    return Settings(_env_file=None, **base)  # type: ignore[call-arg]


def token(
    claims: dict[str, Any] | None = None, *, key: Any = KEY, alg: str = "RS256", **extra: Any
) -> str:
    now = int(time.time())
    payload = {
        "iss": ISSUER,
        "sub": "user_synthetic",
        "iat": now,
        "exp": now + 60,
        **(claims or {}),
        **extra,
    }
    return jwt.encode(payload, key, algorithm=alg)


def provider(**overrides: Any) -> OIDCAuthProvider:
    return OIDCAuthProvider(settings(**overrides), jwks_client=FakeJWKS())  # type: ignore[arg-type]


async def test_clerk_v2_org_claim() -> None:
    p = await provider().verify(token({"o": {"id": "org_v2", "rol": "admin"}}))
    assert p.subject == "user_synthetic"
    assert p.org_external_id == "org_v2"
    assert p.provider == "clerk"


async def test_clerk_v1_flat_org_claim() -> None:
    p = await provider().verify(token({"org_id": "org_v1"}))
    assert p.org_external_id == "org_v1"


async def test_v2_wins_over_v1_when_both_present() -> None:
    p = await provider().verify(token({"o": {"id": "org_new"}, "org_id": "org_old"}))
    assert p.org_external_id == "org_new"


async def test_no_org_claim_gives_none() -> None:
    assert (await provider().verify(token())).org_external_id is None


async def test_custom_claim_path_for_other_providers() -> None:
    p = await provider(auth_org_claims=["https://example.test/org"]).verify(
        token({"https://example.test/org": "org_custom"})
    )
    # Dotted paths split on "."; a URL-style claim needs a path without dots.
    assert p.org_external_id is None
    p = await provider(auth_org_claims=["tenant"]).verify(token({"tenant": "t-1"}))
    assert p.org_external_id == "t-1"


async def test_email_claim_is_optional() -> None:
    assert (await provider().verify(token(email="a@example.test"))).email == "a@example.test"
    assert (await provider().verify(token(email=42))).email is None


@pytest.mark.parametrize(
    ("make", "reason"),
    [
        (lambda: token(exp=int(time.time()) - 120), "expired"),
        (lambda: token(iss="https://evil.example"), "issuer"),
        (lambda: token(key=OTHER_KEY), "signature"),
        (
            lambda: jwt.encode(
                {"iss": ISSUER, "sub": "x", "iat": 1, "exp": 9999999999},
                "secret",
                algorithm="HS256",
            ),
            "hs256",
        ),
        (
            lambda: jwt.encode(
                {"iss": ISSUER, "sub": "x", "iat": int(time.time()), "exp": int(time.time()) + 60},
                None,
                algorithm="none",
            ),
            "none",
        ),
        (lambda: token(sub=None), "no-sub"),
        (lambda: "not.a.jwt", "garbage"),
    ],
)
async def test_bad_tokens_are_rejected(make: Any, reason: str) -> None:
    tok = make()
    if reason == "no-sub":
        now = int(time.time())
        tok = jwt.encode({"iss": ISSUER, "iat": now, "exp": now + 60}, KEY, algorithm="RS256")
    with pytest.raises(UnauthorizedError):
        await provider().verify(tok)


async def test_leeway_tolerates_small_clock_skew() -> None:
    p = await provider(auth_leeway_s=30).verify(token(exp=int(time.time()) - 5))
    assert p.subject == "user_synthetic"


async def test_audience_enforced_when_configured() -> None:
    with pytest.raises(UnauthorizedError):
        await provider(auth_audience="eximflow-api").verify(token())
    p = await provider(auth_audience="eximflow-api").verify(token(aud="eximflow-api"))
    assert p.subject == "user_synthetic"


async def test_authorized_party_enforced_when_configured() -> None:
    strict = provider(auth_authorized_parties=["https://app.eximflow.online"])
    with pytest.raises(UnauthorizedError):
        await strict.verify(token(azp="https://evil.example"))
    p = await strict.verify(token(azp="https://app.eximflow.online"))
    assert p.subject == "user_synthetic"


def test_requires_issuer_and_jwks() -> None:
    with pytest.raises(ConfigError):
        OIDCAuthProvider(settings(auth_issuer=None))
    with pytest.raises(ConfigError):
        OIDCAuthProvider(settings(auth_jwks_url=None))


@pytest.mark.parametrize(
    ("claims", "path", "expected"),
    [
        ({"o": {"id": "org_1"}}, "o.id", "org_1"),
        ({"o": {"id": ""}}, "o.id", None),
        ({"o": "flat"}, "o.id", None),
        ({"o": {"id": 7}}, "o.id", None),
        ({}, "org_id", None),
        ({"a": {"b": {"c": "deep"}}}, "a.b.c", "deep"),
    ],
)
def test_claim_at(claims: dict[str, Any], path: str, expected: str | None) -> None:
    assert claim_at(claims, path) == expected


def test_secret_settings_are_not_leaked_in_repr() -> None:
    s = settings(auth_webhook_secret=SecretStr("whsec_synthetic"))
    assert "whsec_synthetic" not in repr(s)


# ---------------------------------------------------------------- token edge cases (ADR 0066)


def _without(claim: str) -> str:
    now = int(time.time())
    payload = {"iss": ISSUER, "sub": "user_synthetic", "iat": now, "exp": now + 60}
    payload.pop(claim)
    return jwt.encode(payload, KEY, algorithm="RS256")


@pytest.mark.parametrize("claim", ["exp", "iat"])
async def test_tokens_missing_required_time_claims_are_rejected(claim: str) -> None:
    with pytest.raises(UnauthorizedError):
        await provider().verify(_without(claim))


async def test_not_yet_valid_tokens_are_rejected() -> None:
    with pytest.raises(UnauthorizedError):
        await provider().verify(token(nbf=int(time.time()) + 3600))


async def test_expiry_beyond_the_leeway_is_rejected() -> None:
    with pytest.raises(UnauthorizedError):
        await provider().verify(token(exp=int(time.time()) - 60))


async def test_a_token_signed_with_an_allowed_alg_but_unknown_key_is_rejected() -> None:
    with pytest.raises(UnauthorizedError):
        await provider().verify(token(key=OTHER_KEY))


# ---------------------------------------------------------------- second factor (ADR 0119 §3)


@pytest.mark.parametrize(
    ("claims", "verified", "age"),
    [
        ({"fva": [7, 3]}, True, 3),
        ({"fva": [7, 0]}, True, 0),
        ({"fva": [7, -1]}, False, None),  # no second factor in this session (Clerk docs example)
        ({"fva": [7]}, False, None),
        ({"fva": ["7", "3"]}, False, None),
        ({"fva": [True, True]}, False, None),
        ({"fva": None}, False, None),
        ({"amr": ["pwd", "mfa"]}, True, None),  # RFC 8176, other OIDC providers
        ({"amr": ["pwd"]}, False, None),
        ({}, False, None),
    ],
)
def test_second_factor_from_claims(claims: dict[str, Any], verified: bool, age: int | None) -> None:
    assert second_factor(claims) == (verified, age)


def test_clerk_fva_wins_over_amr() -> None:
    assert second_factor({"fva": [5, -1], "amr": ["mfa"]}) == (False, None)


async def test_principal_carries_the_second_factor() -> None:
    p = await provider().verify(token({"o": {"id": "org_v2"}, "fva": [12, 4]}))
    assert p.second_factor_verified is True
    assert p.second_factor_age_minutes == 4
    p = await provider().verify(token({"o": {"id": "org_v2"}, "fva": [12, -1]}))
    assert p.second_factor_verified is False
    assert p.second_factor_age_minutes is None
