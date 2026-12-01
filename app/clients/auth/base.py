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


class AuthProvider(Protocol):
    async def verify(self, bearer_token: str) -> Principal:
        """Return the principal or raise `UnauthenticatedError`."""
        ...
