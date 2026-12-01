"""OIDC JWT verification against the provider's JWKS. Clerk is configured through this.

Clerk session tokens (v2) carry the active organization at `o.id`; v1 tokens used a flat `org_id`.
`AUTH_ORG_CLAIMS` lists dotted claim paths tried in order, so either works and other providers
(Auth0 `org_id`, WorkOS `org_id`) are a config change.
Source: https://clerk.com/docs/guides/sessions/session-tokens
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
        return Principal(
            provider=self._provider,
            subject=str(claims["sub"]),
            org_external_id=org,
            email=email if isinstance(email, str) else None,
        )
