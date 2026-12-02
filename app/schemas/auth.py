"""Who is calling, their workspace and its members."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core import copy
from app.core.constants import MembershipStatus, Role, TradeRole
from app.core.permissions import Permission
from app.schemas.common import (
    CountryCode,
    CurrencyCode,
    Decimal4,
    DecimalIn,
    ShortText,
    StrictModel,
)
from app.schemas.company import Address, Signatory, SignatoryIn


class CurrentUser(BaseModel):
    """The authenticated principal resolved to our tenant, user and role."""

    model_config = ConfigDict(frozen=True)

    user_id: uuid.UUID
    tenant_id: uuid.UUID
    membership_id: uuid.UUID
    role: Role
    email: str
    permissions: frozenset[Permission]
    # A second factor was verified in this session (ADR 0119 §3).
    two_factor: bool = False
    # Legal entities (ADR 0130 §3): the ones this member may work in (None: every entity) and
    # the one new records default to (the entity switcher, else a restricted member's home).
    entity_ids: frozenset[uuid.UUID] | None = None
    entity_id: uuid.UUID | None = None


class TenantRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
    country: str
    base_currency: str
    timezone: str
    locale: str
    fiscal_year_start_month: int
    trade_roles: list[TradeRole]
    home_cell: str
    created_at: datetime
    # Company profile (SET-02, ADR 0078).
    legal_name: str | None = None
    trade_name: str | None = None
    registered_address: Address | None = None
    signatories: list[Signatory] = Field(default_factory=list)
    has_logo: bool = False
    has_letterhead: bool = False
    # Every member must sign in with a second factor (ADR 0119 §3; `/workspace/security`).
    require_two_factor: bool = False


class TenantUpdate(StrictModel):
    name: ShortText | None = None
    country: CountryCode | None = None
    base_currency: CurrencyCode | None = None
    timezone: Annotated[str, Field(min_length=1, max_length=64)] | None = None
    locale: Annotated[str, Field(min_length=2, max_length=16)] | None = None
    fiscal_year_start_month: Annotated[int, Field(ge=1, le=12)] | None = None
    trade_roles: Annotated[list[TradeRole], Field(min_length=1)] | None = None
    legal_name: Annotated[str, Field(min_length=1, max_length=300)] | None = None
    trade_name: ShortText | None = None
    registered_address: Address | None = None
    # Replaces the list; exactly one default when there are any.
    signatories: Annotated[list[SignatoryIn], Field(max_length=10)] | None = None

    @model_validator(mode="after")
    def _one_default_signatory(self) -> TenantUpdate:
        if self.signatories and sum(1 for s in self.signatories if s.is_default) != 1:
            raise ValueError(copy.COMPANY["signatory_default_one"])
        return self


class MeRead(BaseModel):
    user_id: uuid.UUID
    email: str
    full_name: str
    role: Role
    permissions: list[Permission]
    tenant: TenantRead
    phone: str | None = None
    timezone: str | None = None
    language: str | None = None
    has_signature: bool = False


class MemberRead(BaseModel):
    membership_id: uuid.UUID
    user_id: uuid.UUID
    email: str
    full_name: str
    role: Role
    status: MembershipStatus
    approval_limit_amount: Decimal4 | None
    approval_limit_currency: str | None


class MemberUpdate(StrictModel):
    role: Role | None = None
    status: MembershipStatus | None = None
    approval_limit_amount: (
        Annotated[DecimalIn, Field(ge=0, max_digits=18, decimal_places=4)] | None
    ) = None
    approval_limit_currency: CurrencyCode | None = None

    @model_validator(mode="after")
    def _limit_has_currency(self) -> MemberUpdate:
        mismatched = (self.approval_limit_amount is None) != (self.approval_limit_currency is None)
        touched = {"approval_limit_amount", "approval_limit_currency"} & self.model_fields_set
        if mismatched and touched:
            raise ValueError("Set the approval limit amount and its currency together.")
        return self


class TenantProvision(StrictModel):
    """Data to create a workspace and its first owner (sign-up, Clerk webhook, seed)."""

    name: ShortText
    slug: Annotated[str, Field(pattern=r"^[a-z0-9](?:[a-z0-9-]{1,78}[a-z0-9])$")]
    country: CountryCode
    base_currency: CurrencyCode
    timezone: str = "UTC"
    trade_roles: Annotated[list[TradeRole], Field(min_length=1)] = Field(
        default_factory=lambda: [TradeRole.EXPORTER]
    )
    external_org_id: str | None = None
    owner_email: str
    owner_name: ShortText
    owner_auth_provider: str
    owner_auth_subject: str


class SecurityPolicyRead(BaseModel):
    """Sign-in security of the workspace (SET-15, ADR 0119 §3)."""

    require_two_factor: bool = Field(
        description="Every request needs a second factor verified in the member's session."
    )
    session_two_factor: bool = Field(
        description="Your current session has a verified second factor (required before you can "
        "turn the policy on)."
    )
    sso: str = Field(
        description="Single sign-on is set up with the sign-in provider's enterprise connections "
        "(SAML or OIDC), not through this API."
    )


class SecurityPolicyUpdate(StrictModel):
    require_two_factor: bool
