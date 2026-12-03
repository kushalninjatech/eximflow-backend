"""Insurance policies (ADR 0354, INS-01).

Amounts are `{amount, currency}` with the amount as a string at the currency's minor unit
(`"500000.00"`, JPY `"500000"`); percentages are strings with 4 decimals (`"0.0750"` = 0.075 %).
Which terms block goes with which kind, and that every amount is in the policy currency, are the
service's 422 `policy_terms_mismatch` / `policy_currency_mismatch`, not generic schema errors.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    Field,
    PlainSerializer,
    StringConstraints,
    field_serializer,
    model_validator,
)

from app.core.insurance_constants import (
    BuyerLimitStatus,
    DeductibleKind,
    MarineClause,
    PolicyKind,
    PolicyStatus,
)
from app.core.shipment_constants import TransportMode
from app.schemas.common import CurrencyCode, DecimalIn, StrictModel
from app.schemas.pagination import Page
from app.validators.iso import minor_units

_FOUR = Decimal("0.0001")


def _fixed4(value: Decimal) -> str:
    return format(value.quantize(_FOUR), "f")


# 0..100, 4 decimals, never a float.
Pct = Annotated[
    DecimalIn,
    Field(ge=0, le=100, max_digits=7, decimal_places=4),
    PlainSerializer(_fixed4, return_type=str, when_used="json"),
]
DeductibleAmount = Annotated[
    DecimalIn,
    Field(ge=0, max_digits=18, decimal_places=4),
    PlainSerializer(_fixed4, return_type=str, when_used="json"),
]
PolicyNo = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
PartyName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
PolicyNotes = Annotated[str, StringConstraints(strip_whitespace=True, max_length=5000)]
Days = Annotated[int, Field(ge=0, le=36500)]


class Money(StrictModel):
    # Local on purpose: freight.MoneyIn needs a positive amount and has no minor-unit string
    # serializer, and a policy needs zero amounts (deductible, premium floor) and the read shape.
    amount: Annotated[DecimalIn, Field(ge=0, max_digits=18, decimal_places=4)]
    currency: CurrencyCode

    @field_serializer("amount", when_used="json")
    def _amount(self, value: Decimal) -> str:
        places = minor_units(self.currency)
        quantum = Decimal(1).scaleb(-(2 if places is None else places))
        return format(value.quantize(quantum), "f")


def _positive(value: Money) -> Money:
    if value.amount <= 0:
        raise ValueError("Enter an amount above zero.")
    return value


PositiveMoney = Annotated[Money, AfterValidator(_positive)]


class Deductible(StrictModel):
    kind: DeductibleKind
    amount: DeductibleAmount | None = None
    percent: Pct | None = None

    @model_validator(mode="after")
    def _matches_kind(self) -> Self:
        if self.kind is DeductibleKind.AMOUNT and (self.amount is None or self.percent is not None):
            raise ValueError("An amount deductible takes `amount` and no `percent`.")
        if self.kind is DeductibleKind.PERCENT and (
            self.percent is None or self.amount is not None
        ):
            raise ValueError("A percent deductible takes `percent` and no `amount`.")
        return self


class MarineTerms(StrictModel):
    clauses: Annotated[list[MarineClause], Field(min_length=1)]
    modes: Annotated[list[TransportMode], Field(min_length=1)]
    per_shipment_limit: PositiveMoney
    annual_limit: PositiveMoney | None = None
    rate_pct: Pct
    min_premium: Money | None = None
    deductible: Deductible
    uplift_pct: Pct = Decimal(10)
    declare_within_days: Days
    notice_days: Days

    @model_validator(mode="after")
    def _distinct(self) -> Self:
        if len(set(self.clauses)) != len(self.clauses) or len(set(self.modes)) != len(self.modes):
            raise ValueError("List each clause and each transport mode once.")
        return self


class BuyerLimitIn(StrictModel):
    """Rows are matched by `party_id`. `id`, `party_name` and `country` are accepted so a client
    can echo the read shape back; they are ignored."""

    id: uuid.UUID | None = Field(default=None, exclude=True, description="Read-only; ignored.")
    party_name: str | None = Field(default=None, exclude=True, description="Read-only; ignored.")
    country: str | None = Field(default=None, exclude=True, description="Read-only; ignored.")
    party_id: uuid.UUID
    limit: Money
    # A limit the insurer hasn't confirmed yet doesn't count as cover.
    status: BuyerLimitStatus = BuyerLimitStatus.PENDING
    valid_to: date | None = None


class BuyerLimitRead(BaseModel):
    id: uuid.UUID
    party_id: uuid.UUID
    party_name: str
    country: str
    limit: Money
    status: BuyerLimitStatus
    valid_to: date | None


class _CreditCore(StrictModel):
    insured_pct: Annotated[
        DecimalIn,
        Field(ge=1, le=100, max_digits=7, decimal_places=4),
        PlainSerializer(_fixed4, return_type=str, when_used="json"),
    ]
    max_credit_days: Annotated[int, Field(gt=0, le=3650)]
    notification_days: Days
    waiting_days: Days
    discretionary_limit: PositiveMoney | None = None


class CreditTerms(_CreditCore):
    """As stored in the policy's `credit` block (the buyer limits are rows of their own)."""


class CreditTermsIn(_CreditCore):
    buyer_limits: list[BuyerLimitIn] = Field(default_factory=list)

    @model_validator(mode="after")
    def _one_per_buyer(self) -> Self:
        parties = [b.party_id for b in self.buyer_limits]
        if len(set(parties)) != len(parties):
            raise ValueError("Give each buyer one limit per policy.")
        return self


class CreditTermsRead(_CreditCore):
    buyer_limits: list[BuyerLimitRead]


class InsurancePolicyCreate(StrictModel):
    kind: PolicyKind
    policy_no: PolicyNo
    insurer_party_id: uuid.UUID | None = None
    # Required unless the insurer is a party; then it defaults to the party's name.
    insurer_name: PartyName | None = None
    broker_name: PartyName | None = None
    currency: CurrencyCode
    valid_from: date
    valid_to: date
    marine: MarineTerms | None = None
    credit: CreditTermsIn | None = None
    notes: PolicyNotes | None = None


class InsurancePolicyUpdate(StrictModel):
    """PATCH: only the fields sent change; `kind` can't. A terms block is replaced as sent, except
    that a `credit` block without `buyer_limits` keeps the stored limits (`[]` clears them)."""

    policy_no: PolicyNo | None = None
    insurer_party_id: uuid.UUID | None = None
    insurer_name: PartyName | None = None
    broker_name: PartyName | None = None
    currency: CurrencyCode | None = None
    valid_from: date | None = None
    valid_to: date | None = None
    marine: MarineTerms | None = None
    credit: CreditTermsIn | None = None
    notes: PolicyNotes | None = None

    @model_validator(mode="after")
    def _required(self) -> Self:
        for name in ("policy_no", "insurer_name", "currency", "valid_from", "valid_to"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} can't be empty.")
        return self


class InsurancePolicyRead(BaseModel):
    id: uuid.UUID
    kind: PolicyKind
    policy_no: str
    insurer_party_id: uuid.UUID | None
    insurer_name: str
    broker_name: str | None
    currency: str
    valid_from: date
    valid_to: date
    status: PolicyStatus
    marine: MarineTerms | None
    credit: CreditTermsRead | None
    notes: str | None
    declared_total: Money
    declarations_count: int
    # Stays 0 until claims exist (E09).
    open_claims_count: int
    version: int
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime


InsurancePolicyPage = Page[InsurancePolicyRead]
