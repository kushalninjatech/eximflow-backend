"""Development-only workspaces for parallel end-to-end suites (ADR 0120 §5)."""

from __future__ import annotations

import uuid
from typing import Annotated

from pydantic import BaseModel, Field

from app.core.constants import Role
from app.core.setup_constants import SeedProfile
from app.schemas.common import CountryCode, CurrencyCode, ShortText, StrictModel


class DevWorkspaceCreate(StrictModel):
    seed: SeedProfile = Field(
        default=SeedProfile.EMPTY,
        description="`empty`: members only. `demo`: also synthetic parties, products and the "
        "starter document rules.",
    )
    country: CountryCode = "IN"
    base_currency: CurrencyCode | None = Field(
        default=None, description="Defaults to the country pack's currency."
    )
    name: ShortText | None = None
    timezone: Annotated[str, Field(min_length=1, max_length=64)] = "UTC"


class DevWorkspaceUser(BaseModel):
    role: Role
    user_id: uuid.UUID
    subject: str
    email: str
    token: str = Field(description="Bearer token for the fake auth provider.")
    token_mfa: str = Field(description="The same user with a verified second factor.")


class DevWorkspaceRead(BaseModel):
    tenant_id: uuid.UUID
    org: str = Field(description="The fake auth provider's organization id (in every token).")
    slug: str
    name: str
    country: str
    base_currency: str
    seed: SeedProfile
    users: list[DevWorkspaceUser]
    counts: dict[str, int] = Field(default_factory=dict, description="What the seed created.")
