"""OIDC JWT verification against the provider's JWKS. Clerk is configured through this.

Clerk session tokens (v2) carry the active organization at `o.id`; v1 tokens used a flat `org_id`.
`AUTH_ORG_CLAIMS` lists dotted claim paths tried in order, so either works and other providers
(Auth0 `org_id`, WorkOS `org_id`) are a config change.
Source: https://clerk.com/docs/guides/sessions/session-tokens

Second factor (ADR 0119 §3, checked against that page on 2026-12-02): Clerk session tokens v2
carry `fva`, "factor verification age": two integers, the minutes since the first and the second
factor were last verified in this session; the second is -1 when no second factor was verified
(the user has none, or never used it). Other OIDC providers report multi-factor sign-in in the
standard `amr` claim (RFC 8176 value `mfa`); no age is known then.
TODO(verify): how `fva` reports a sign-in through an enterprise SSO connection (the identity
provider's own MFA is not visible to Clerk); workspaces on SSO enforce MFA at their provider.
"""

from __future__ import annotations

import asyncio
from typing import Any

import jwt
from jwt import PyJWKClient

from app.clients.auth.base import Principal
from app.core.config import Settings
from app.core.exceptions import ConfigError, UnauthorizedError

ALLOWED_ALGORITHMS = ["RS256", "ES256"]


def second_factor(claims: dict[str, Any]) -> tuple[bool, int | None]:
    """(verified, age in minutes) from Clerk's `fva` or the standard `amr` claim."""
    fva = claims.get("fva")
    if (
        isinstance(fva, list)
        and len(fva) == 2
        and all(isinstance(v, int) and not isinstance(v, bool) for v in fva)
    ):
        age = fva[1]
        return (age >= 0, age if age >= 0 else None)
    amr = claims.get("amr")
    if isinstance(amr, list) and "mfa" in amr:
        return (True, None)
    return (False, None)


def claim_at(claims: dict[str, Any], path: str) -> str | None:
    node: Any = claims
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node if isinstance(node, str) and node else None


class OIDCAuthProvider:
    def __init__(self, settings: Settings, jwks_client: PyJWKClient | None = None) -> None:
        if not settings.auth_issuer or not settings.auth_jwks_url:
            raise ConfigError("AUTH_ISSUER and AUTH_JWKS_URL are required for OIDC auth.")
        self._provider = settings.auth_provider
        self._issuer = settings.auth_issuer
        self._audience = settings.auth_audience
        self._org_claims = settings.auth_org_claims
        self._leeway = settings.auth_leeway_s
        self._authorized_parties = settings.auth_authorized_parties
        self._jwks = jwks_client or PyJWKClient(settings.auth_jwks_url, cache_keys=True)

    async def verify(self, bearer_token: str) -> Principal:
        try:
            # PyJWKClient fetches over HTTP (cached); keep it off the event loop.
            key = await asyncio.to_thread(self._jwks.get_signing_key_from_jwt, bearer_token)
            claims: dict[str, Any] = jwt.decode(
                bearer_token,
                key.key,
                algorithms=ALLOWED_ALGORITHMS,
                issuer=self._issuer,
                audience=self._audience,
                leeway=self._leeway,
                options={
                    "require": ["exp", "iat", "sub"],
                    "verify_aud": self._audience is not None,
                },
            )
        except jwt.PyJWTError as exc:
            raise UnauthorizedError(
                "Invalid or expired token.", context={"reason": type(exc).__name__}
            ) from exc

        # Clerk's `azp`: the origin the token was minted for. Enforce it when configured.
        if self._authorized_parties and claims.get("azp") not in self._authorized_parties:
            raise UnauthorizedError("Invalid or expired token.", context={"reason": "azp"})

        org = next((v for p in self._org_claims if (v := claim_at(claims, p))), None)
        email = claims.get("email")
        verified, age = second_factor(claims)
        return Principal(
            provider=self._provider,
            subject=str(claims["sub"]),
            org_external_id=org,
            email=email if isinstance(email, str) else None,
            second_factor_verified=verified,
            second_factor_age_minutes=age,
        )
