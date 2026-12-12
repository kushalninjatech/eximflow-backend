"""Insurance declarations (ADR 0354 "Declarations", INS-01, SHP-03).

Amounts are `{amount, currency}` (the insurance policy `Money`: the amount a string at the
currency's minor unit); percentages are strings with 4 decimals. The figures a declaration shows
(CIF value, insured value, premium) are computed by the server from the policy and never taken
from the client.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator

from app.core.shipment_constants import IncotermCode, TransportMode
from app.models.insurance_declaration import (
    InsuranceDeclarationStatus as InsuranceDeclarationStatus,
)
from app.schemas.common import Decimal4, StrictModel
from app.schemas.insurance import Money, Pct, PositiveMoney
from app.schemas.pagination import Page

Text120 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Goods = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=5000)]
CertificateNo = Annotated[str, StringConstraints(strip_whitespace=True, max_length=60)]
CancelReason = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=5, max_length=500)
]


class InsuranceDeclarationCreate(StrictModel):
    policy_id: uuid.UUID
    shipment_id: uuid.UUID
    # Left out (or empty), these are filled in from the shipment: its customer, ports and lines.
    buyer_name: Text120 | None = None
    origin: Text120 | None = None
    destination: Text120 | None = None
    mode: TransportMode
    departure_date: date
    goods_description: Goods | None = None
    incoterm: IncotermCode
    invoice_value: PositiveMoney
    freight: PositiveMoney | None = None
    # Defaults to the policy's uplift.
    uplift_pct: Pct | None = None
    # Derived from the shipment; accepted so a client can echo the read shape, and ignored.
    shipment_ref: str | None = Field(default=None, exclude=True, description="Read-only; ignored.")


class InsuranceDeclarationUpdate(StrictModel):
    """PATCH, draft only: only the fields sent change. The figures are recomputed from the policy's
    current terms. The policy and the shipment can't change (cancel and declare again)."""

    buyer_name: Text120 | None = None
    origin: Text120 | None = None
    destination: Text120 | None = None
    mode: TransportMode | None = None
    departure_date: date | None = None
    goods_description: Goods | None = None
    incoterm: IncotermCode | None = None
    invoice_value: PositiveMoney | None = None
    freight: PositiveMoney | None = None
    uplift_pct: Pct | None = None

    @model_validator(mode="after")
    def _required(self) -> InsuranceDeclarationUpdate:
        for name in (
            "buyer_name",
            "origin",
            "destination",
            "mode",
            "departure_date",
            "goods_description",
            "incoterm",
            "invoice_value",
            "uplift_pct",
        ):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} can't be empty.")
        return self


class ToDeclared(StrictModel):
    to: Literal["declared"]


class ToCertified(StrictModel):
    to: Literal["certified"]
    # Required, but checked by the service so the answer is the named 422 `certificate_no_required`.
    certificate_no: CertificateNo | None = None


class InsuranceDeclarationToCancelled(StrictModel):
    to: Literal["cancelled"]
    reason: CancelReason


InsuranceDeclarationTransition = Annotated[
    ToDeclared | ToCertified | InsuranceDeclarationToCancelled, Field(discriminator="to")
]


class InsuranceDeclarationRead(BaseModel):
    id: uuid.UUID
    ref: str
    policy_id: uuid.UUID
    policy_no: str
    shipment_id: uuid.UUID
    shipment_ref: str
    buyer_name: str
    origin: str
    destination: str
    mode: str
    departure_date: date
    goods_description: str
    incoterm: str
    invoice_value: Money
    freight: Money | None
    cif_value: Money
    uplift_pct: Decimal4
    insured_value: Money
    rate_pct: Decimal4
    premium: Money
    status: InsuranceDeclarationStatus
    certificate_no: str | None
    declared_at: datetime | None
    declared_by_name: str | None
    # Declared after the sailing date plus the policy's declare-within days; for a draft: it
    # would be late if declared today (so the list can flag it before it is).
    late: bool
    # Over the policy's per-shipment limit, or (declared total + this) over its annual limit.
    # Recorded, never refused: the insurer decides what to do with an over-limit shipment.
    over_limit: bool
    over_limit_kind: Literal["per_shipment", "annual"] | None
    cancel_reason: str | None
    version: int
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime


InsuranceDeclarationPage = Page[InsuranceDeclarationRead]
