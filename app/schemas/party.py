"""Party, address and contact request/response schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.access_constants import PartyGroupBy
from app.core.constants import AddressKind, Channel, PartyRole
from app.core.order_constants import IncotermCode
from app.core.setup_constants import TaxIdCheck, TaxIdStatus
from app.packs.tax_id_check import TaxIdAssessment, assess_tax_ids
from app.schemas.common import (
    CountryCode,
    CurrencyCode,
    Decimal4,
    Email,
    EmailDomain,
    Name,
    PhoneE164,
    PositiveMoney,
    ShortText,
    StrictModel,
    TaxId,
)

Roles = Annotated[list[PartyRole], Field(min_length=1, max_length=len(PartyRole))]


def _unique_roles(roles: list[PartyRole] | None) -> list[PartyRole] | None:
    if roles is None:
        return None
    seen: list[PartyRole] = []
    for r in roles:
        if r not in seen:
            seen.append(r)
    return seen


class _CreditLimit(StrictModel):
    credit_limit_amount: PositiveMoney | None = None
    credit_limit_currency: CurrencyCode | None = None

    @model_validator(mode="after")
    def _limit_has_currency(self) -> _CreditLimit:
        touched = {"credit_limit_amount", "credit_limit_currency"} & self.model_fields_set
        if touched and (self.credit_limit_amount is None) != (self.credit_limit_currency is None):
            raise ValueError("Set the credit limit amount and its currency together.")
        return self


class PartyCreate(_CreditLimit):
    legal_name: Name
    display_name: ShortText | None = None
    roles: Roles
    country: CountryCode
    tax_ids: Annotated[list[TaxId], Field(max_length=10)] = Field(default_factory=list)
    email_domains: Annotated[list[EmailDomain], Field(max_length=20)] = Field(default_factory=list)
    website: Annotated[str, Field(max_length=300)] | None = None
    default_currency: CurrencyCode | None = None
    payment_terms_days: Annotated[int, Field(ge=0, le=365)] | None = None
    preferred_channel: Channel | None = None
    language: Annotated[str, Field(min_length=2, max_length=16)] | None = None
    notes: Annotated[str, Field(max_length=5000)] | None = None
    default_incoterm: IncotermCode | None = None
    default_incoterm_place: ShortText | None = None
    payment_term_id: uuid.UUID | None = None
    # --- #299 salesperson: an active member of the workspace (422 `salesperson_not_member`)
    salesperson_user_id: uuid.UUID | None = None

    @field_validator("roles")
    @classmethod
    def _dedupe_roles(cls, v: list[PartyRole] | None) -> list[PartyRole] | None:
        return _unique_roles(v)


class PartyUpdate(_CreditLimit):
    legal_name: Name | None = None
    display_name: ShortText | None = None
    roles: Roles | None = None
    country: CountryCode | None = None
    tax_ids: Annotated[list[TaxId], Field(max_length=10)] | None = None
    email_domains: Annotated[list[EmailDomain], Field(max_length=20)] | None = None
    website: Annotated[str, Field(max_length=300)] | None = None
    default_currency: CurrencyCode | None = None
    payment_terms_days: Annotated[int, Field(ge=0, le=365)] | None = None
    preferred_channel: Channel | None = None
    language: Annotated[str, Field(min_length=2, max_length=16)] | None = None
    notes: Annotated[str, Field(max_length=5000)] | None = None
    is_active: bool | None = None
    default_incoterm: IncotermCode | None = None
    default_incoterm_place: ShortText | None = None
    payment_term_id: uuid.UUID | None = None
    # --- #299 salesperson: an active member of the workspace (422 `salesperson_not_member`)
    salesperson_user_id: uuid.UUID | None = None

    @field_validator("roles")
    @classmethod
    def _dedupe_roles(cls, v: list[PartyRole] | None) -> list[PartyRole] | None:
        return _unique_roles(v)

    @model_validator(mode="after")
    def _required_stay_set(self) -> PartyUpdate:
        for name in ("legal_name", "roles", "country"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} can't be empty.")
        return self


class TaxIdIssue(BaseModel):
    """Why a tax id is invalid (`error`), or what to double-check (`warning`)."""

    code: str
    severity: Literal["error", "warning"]
    message: str


class TaxIdRead(BaseModel):
    """A tax id as its country pack sees it now (ADR 0119 §1): computed on every read."""

    type: str
    value: str
    status: TaxIdStatus = TaxIdStatus.UNVERIFIED
    check: TaxIdCheck = Field(
        default=TaxIdCheck.NONE, description="What the party's country pack can check."
    )
    name: str | None = Field(default=None, description="The pack's name for this kind of id.")
    issue: TaxIdIssue | None = None

    @classmethod
    def of(cls, a: TaxIdAssessment) -> TaxIdRead:
        issue = (
            TaxIdIssue(
                code=a.issue.code.value, severity=a.issue.severity.value, message=a.issue.message
            )
            if a.issue is not None
            else None
        )
        return cls(
            type=a.type, value=a.value, status=a.status, check=a.check, name=a.name, issue=issue
        )


class PartyRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    legal_name: str
    display_name: str | None
    roles: list[PartyRole]
    country: str
    tax_ids: list[TaxIdRead]
    email_domains: list[str]
    website: str | None
    default_currency: str | None
    payment_terms_days: int | None
    credit_limit_amount: Decimal4 | None
    credit_limit_currency: str | None
    preferred_channel: Channel | None
    language: str | None
    notes: str | None
    is_active: bool
    default_incoterm: IncotermCode | None = None
    default_incoterm_place: str | None = None
    payment_term_id: uuid.UUID | None = None
    version: int
    created_at: datetime
    updated_at: datetime
    # Set while archived (ADR 0074); archived parties appear only with `include_archived`.
    archived_at: datetime | None = None
    # Merged into another party (ADR 0131): open that one instead; this one is read-only.
    merged_into_id: uuid.UUID | None = None
    merged_at: datetime | None = None
    # --- #299 salesperson: the member who looks after this buyer, and their name
    salesperson_user_id: uuid.UUID | None = None
    salesperson_name: str | None = None

    @model_validator(mode="after")
    def _assess_tax_ids(self) -> PartyRead:
        """Statuses follow the country pack as it is today, so ids stored before validation
        (or before a pack got stricter) show up flagged `invalid` instead of being hidden."""
        entries: list[dict[str, object]] = [
            {"type": t.type, "value": t.value} for t in self.tax_ids
        ]
        self.tax_ids = [TaxIdRead.of(a) for a in assess_tax_ids(self.country, entries)]
        return self


class AddressCreate(StrictModel):
    kind: AddressKind
    line1: Name
    line2: Name | None = None
    city: ShortText
    region: ShortText | None = None
    postal_code: Annotated[str, Field(max_length=32)] | None = None
    country: CountryCode
    is_default: bool = False


class AddressUpdate(StrictModel):
    kind: AddressKind | None = None
    line1: Name | None = None
    line2: Name | None = None
    city: ShortText | None = None
    region: ShortText | None = None
    postal_code: Annotated[str, Field(max_length=32)] | None = None
    country: CountryCode | None = None
    is_default: bool | None = None


class AddressRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    party_id: uuid.UUID
    kind: AddressKind
    line1: str
    line2: str | None
    city: str
    region: str | None
    postal_code: str | None
    country: str
    is_default: bool


class ContactCreate(StrictModel):
    name: ShortText
    title: ShortText | None = None
    email: Email | None = None
    phone: PhoneE164 | None = None
    whatsapp: PhoneE164 | None = None
    preferred_channel: Channel | None = None
    language: Annotated[str, Field(min_length=2, max_length=16)] | None = None
    is_primary: bool = False
    notes: Annotated[str, Field(max_length=5000)] | None = None

    @model_validator(mode="after")
    def _reachable(self) -> ContactCreate:
        if not (self.email or self.phone or self.whatsapp):
            raise ValueError("Add at least an email, phone or WhatsApp number.")
        return self


class ContactUpdate(StrictModel):
    name: ShortText | None = None
    title: ShortText | None = None
    email: Email | None = None
    phone: PhoneE164 | None = None
    whatsapp: PhoneE164 | None = None
    preferred_channel: Channel | None = None
    language: Annotated[str, Field(min_length=2, max_length=16)] | None = None
    is_primary: bool | None = None
    notes: Annotated[str, Field(max_length=5000)] | None = None


class ContactRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    party_id: uuid.UUID
    name: str
    title: str | None
    email: str | None
    phone: str | None
    whatsapp: str | None
    preferred_channel: Channel | None
    language: str | None
    is_primary: bool
    notes: str | None
    archived_at: datetime | None = None


class PartyDetail(PartyRead):
    addresses: list[AddressRead]
    contacts: list[ContactRead]


# ---------------------------------------------------------------- board and summary (ADR 0078)


class PartyGroup(BaseModel):
    key: str
    label: str
    count: int
    items: list[PartyRead]
    # Load more of this group: the list endpoint with this group's filter and `cursor`.
    next_cursor: str | None = None


class PartyBoard(BaseModel):
    group_by: PartyGroupBy
    groups: list[PartyGroup]


class MoneyTotal(BaseModel):
    currency: str
    count: int
    amount: Decimal4
    overdue_amount: Decimal4


class PartySummary(BaseModel):
    """Counts and totals across modules for one party (PTY-03a)."""

    party_id: uuid.UUID
    open_quotations: int
    open_sales_orders: int
    open_sales_order_value: list[MoneyTotal]
    open_purchase_orders: int
    active_shipments: int
    shipments_in_transit: int
    # Empty for people who can't see money (finance:read).
    receivables: list[MoneyTotal]
    receivables_visible: bool
    open_invoices: int
    overdue_invoices: int
    last_contact_at: datetime | None
    bank_accounts: int
    unverified_bank_accounts: int
