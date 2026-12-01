"""Freight quotes: entry, requests to forwarders, parsed replies, landed cost and comparison."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Any

from pydantic import BaseModel, Field, StringConstraints, field_validator

from app.core.approval_constants import ApprovalRoute
from app.core.tracking_constants import (
    ChargeBasis,
    ChargeCode,
    ChargeSide,
    FreightQuoteSource,
    FreightQuoteStatus,
    QuoteExclusion,
    RecommendationTag,
)
from app.schemas.common import CurrencyCode, Decimal4, PositiveMoney, StrictModel
from app.schemas.pagination import Page
from app.schemas.shipment import SizeType, Unlocode
from app.schemas.tracking import MoneyOut
from app.validators.iso import validate_currency

Days = Annotated[int, Field(ge=0, le=365)]
Count = Annotated[int, Field(ge=1, le=1000)]


def _tradable(value: str) -> str:
    result = validate_currency(value, tradable=True)
    if not result.ok or result.value is None:
        raise ValueError(result.message or "Not a valid currency.")
    return result.value


class MoneyIn(StrictModel):
    amount: PositiveMoney
    currency: CurrencyCode

    @field_validator("currency")
    @classmethod
    def _currency(cls, v: str) -> str:
        return _tradable(v)


class FreightChargeIn(StrictModel):
    code: ChargeCode
    side: ChargeSide
    basis: ChargeBasis = ChargeBasis.PER_CONTAINER
    unit_amount: PositiveMoney
    currency: CurrencyCode
    description: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None = (
        None
    )

    @field_validator("currency")
    @classmethod
    def _currency(cls, v: str) -> str:
        return _tradable(v)


class FreightQuoteCreate(StrictModel):
    """A quote entered by hand (or corrected after AI reading)."""

    shipment_id: uuid.UUID | None = None
    provider_party_id: uuid.UUID
    origin: Unlocode
    destination: Unlocode
    equipment: SizeType
    container_count: Count = 1
    carrier_name: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] | None
    ) = None
    valid_until: date | None = None
    transit_days: Annotated[int, Field(ge=0, le=200)] | None = None
    free_days_origin: Days | None = None
    free_days_destination: Days | None = None
    per_diem: MoneyIn | None = None
    notes: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] | None = None
    charges: Annotated[list[FreightChargeIn], Field(min_length=1, max_length=40)]


class FreightLineRead(BaseModel):
    line_no: int
    charge_code: ChargeCode
    side: ChargeSide
    basis: ChargeBasis
    description: str | None
    unit_amount: Decimal4
    quantity: int
    currency: str
    amount: Decimal4
    evidence: str | None


class SideTotals(BaseModel):
    freight: list[MoneyOut]
    origin: list[MoneyOut]
    destination: list[MoneyOut]


class FreightQuoteRead(BaseModel):
    id: uuid.UUID
    shipment_id: uuid.UUID | None
    provider_party_id: uuid.UUID
    provider_name: str | None
    origin: str
    destination: str
    equipment: str
    container_count: int
    status: FreightQuoteStatus
    source: FreightQuoteSource
    carrier_name: str | None
    valid_until: date | None
    transit_days: int | None
    free_days_origin: int | None
    free_days_destination: int | None
    per_diem: MoneyOut | None
    # Ocean + surcharges + local charges; null when the lines use several currencies.
    landed: MoneyOut | None
    totals: list[MoneyOut]
    by_side: SideTotals
    pricing_issues: list[str]
    needs_review: bool
    confidence: Decimal4 | None
    evidence: list[dict[str, Any]]
    source_message_id: uuid.UUID | None
    request_approval_id: uuid.UUID | None
    booking_approval_id: uuid.UUID | None
    received_at: datetime | None
    notes: str | None
    lines: list[FreightLineRead]
    created_at: datetime
    version: int


class FreightQuotePage(Page[FreightQuoteRead]):
    pass


class Lane(StrictModel):
    origin: Unlocode
    destination: Unlocode


class FreightQuoteRequest(StrictModel):
    """Ask forwarders/carriers for a rate (each request is a draft that needs approval)."""

    lane: Lane
    equipment: SizeType
    container_count: Count = 1
    shipment_id: uuid.UUID | None = None
    # Default: every active forwarder and shipping line with an email contact (at most 10).
    provider_party_ids: Annotated[list[uuid.UUID], Field(max_length=10)] | None = None
    cargo_ready_date: date | None = None


class SkippedProvider(BaseModel):
    party_id: uuid.UUID
    name: str | None
    reason: str


class FreightRequestResult(BaseModel):
    quotes: list[FreightQuoteRead]
    skipped: list[SkippedProvider]


class FreightReplyParse(StrictModel):
    message_id: uuid.UUID


class FreightCompareRequest(StrictModel):
    lane: Lane
    equipment: SizeType
    shipment_id: uuid.UUID | None = None
    # Values free days for quotes that state no per diem of their own.
    assumed_per_diem: MoneyIn | None = None


class ComparedQuote(BaseModel):
    quote: FreightQuoteRead
    landed: MoneyOut | None
    free_days_value: MoneyOut | None
    adjusted: MoneyOut | None
    tags: list[RecommendationTag]
    reasons: list[str]
    excluded: QuoteExclusion | None
    excluded_reason: str | None


class FreightComparison(BaseModel):
    origin: str
    destination: str
    equipment: str
    currency: str | None
    baseline_free_days: int | None
    recommended_quote_id: uuid.UUID | None
    recommendation: list[str]
    quotes: list[ComparedQuote]


class QuoteSelectionResult(BaseModel):
    """`POST /freight-quotes/{id}/select`: the decision waiting in Approvals (ADR 0063)."""

    quote: FreightQuoteRead
    approval_id: uuid.UUID
    route: ApprovalRoute


class BookingRequestResult(BaseModel):
    quote: FreightQuoteRead
    approval_id: uuid.UUID
    route: ApprovalRoute
