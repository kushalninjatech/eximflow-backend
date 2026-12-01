"""Local/test auth: bearer tokens of the form `fake:<org>:<subject>`.

Refused outside development and test (see `app.clients.auth.factory`).
"""

from __future__ import annotations

from app.clients.auth.base import Principal
from app.core.exceptions import UnauthorizedError


class FakeAuthProvider:
    async def verify(self, bearer_token: str) -> Principal:
        parts = bearer_token.split(":")
        if len(parts) != 3 or parts[0] != "fake" or not parts[1] or not parts[2]:
            raise UnauthorizedError("invalid token")
        return Principal(provider="fake", org_external_id=parts[1], subject=parts[2])
