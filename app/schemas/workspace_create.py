"""Creating a workspace from the app (`POST /workspaces`, ADR 0457): sign-up step 2 (ACC-02) and
"add a workspace" (ACC-05)."""

from __future__ import annotations

import re
import uuid
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
)

from app.core import copy
from app.core.constants import TradeRole
from app.schemas.common import CountryCode, CurrencyCode, StrictModel
from app.validators.iso import is_country, validate_currency


def _iso2(value: str) -> str:
    if not is_country(value):
        raise ValueError(copy.WORKSPACE_CREATION["country_invalid"].format(code=value))
    return value


def _iso4217(value: str) -> str:
    result = validate_currency(value)
    if not result.ok or result.value is None:
        raise ValueError(copy.WORKSPACE_CREATION["currency_invalid"].format(code=value))
    return result.value


# The sign-in provider refuses organization names with URLs or HTML (Clerk `CreateOrganization`:
# "May not contain URLs or HTML"): refused here, before anything is created.
_URL_OR_HTML = re.compile(
    r"[<>]|[a-z][a-z0-9+.-]*://|\bwww\.|\b[a-z0-9-]+\.(?:com|net|org|io|co|app|xyz|info|biz)\b",
    re.IGNORECASE,
)


def _plain_name(value: str) -> str:
    if _URL_OR_HTML.search(value):
        raise ValueError(copy.WORKSPACE_CREATION["name_invalid"])
    return value


WorkspaceName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=2, max_length=120),
    AfterValidator(_plain_name),
]
Region = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]


class WorkspaceCreate(StrictModel):
    name: WorkspaceName
    country: Annotated[CountryCode, AfterValidator(_iso2)] = Field(
        description="ISO 3166-1 alpha-2; a country without its own pack uses the global one."
    )
    base_currency: Annotated[CurrencyCode, AfterValidator(_iso4217)] = Field(description="ISO 4217")
    trade_roles: list[TradeRole] = Field(min_length=1, max_length=3)
    data_region: Region | None = Field(
        default=None, description="Where the workspace's data lives; this deployment's region."
    )

    @field_validator("trade_roles")
    @classmethod
    def _unique_roles(cls, value: list[TradeRole]) -> list[TradeRole]:
        if len(set(value)) != len(value):
            raise ValueError(copy.WORKSPACE_CREATION["trade_roles_duplicate"])
        return value


class WorkspaceCreated(BaseModel):
    tenant_id: uuid.UUID
    # The auth provider's organization id: the frontend activates it to switch to the workspace.
    external_org_id: str
    name: str
    slug: str
    country: str
    base_currency: str
    trade_roles: list[TradeRole]
    fiscal_year_start_month: int
    data_region: str
    screening: Literal["clear", "review"]


class SignedInUser(BaseModel):
    """A verified person who may have no workspace yet (`get_signed_in_user`, ADR 0457)."""

    model_config = ConfigDict(frozen=True)

    user_id: uuid.UUID
    provider: str
    subject: str
    email: str
