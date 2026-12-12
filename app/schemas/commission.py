"""Commission agreements with sales representatives, and a sales order's representative
(ADR 0411).

Rates are percentages with 4 decimals; fixed amounts are NUMERIC(18,4) strings with their currency.
Which fields a basis takes, the currency, the countries and the buyers are checked by the service,
which answers with the codes ADR 0411 lists (`basis_fields_invalid`, `currency_invalid`...), so a
generic pattern error never answers first. For readers who can't see costs and margins on sales
orders, `rate_pct` and `amount` read as null.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from app.core.access_policy import FieldClass
from app.core.money_constants import CommissionAccrualStatus
from app.core.order_constants import (
    CommissionAgreementStatus,
    CommissionBasis,
    CommissionEarnedOn,
)
from app.schemas.common import Decimal4, DecimalIn, StrictModel
from app.schemas.money import Notes
from app.schemas.orders import SalesOrderRead


def _upper(value: object) -> object:
    return value.strip().upper() if isinstance(value, str) else value


AgreementName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
]
# Loose shapes: the service validates them to their own codes.
CountryIn = Annotated[str, BeforeValidator(_upper), StringConstraints(min_length=1, max_length=8)]
CurrencyIn = Annotated[str, BeforeValidator(_upper), StringConstraints(min_length=1, max_length=8)]
RatePct = Annotated[DecimalIn, Field(max_digits=9, decimal_places=4)]
Amount = Annotated[DecimalIn, Field(max_digits=18, decimal_places=4)]
BuyerIds = Annotated[list[uuid.UUID], Field(max_length=200)]
Countries = Annotated[list[CountryIn], Field(max_length=250)]


class CommissionAgreementCreate(StrictModel):
    # A party with the role `agent`.
    agent_id: uuid.UUID
    name: AgreementName
    # Buyers (customer parties) covered; empty covers every buyer.
    scope_buyer_ids: BuyerIds = Field(default_factory=list)
    # Destination countries (ISO 3166 alpha-2) covered; empty covers every country.
    scope_countries: Countries = Field(default_factory=list)
    basis: CommissionBasis
    # Percent, for `fob_value` and `invoice_value` (2.5000 = 2.5%).
    rate_pct: RatePct | None = None
    # Fixed amount and its currency, for `fixed_per_unit` and `fixed_per_order`.
    amount: Amount | None = None
    currency: CurrencyIn | None = None
    earned_on: CommissionEarnedOn = CommissionEarnedOn.PAYMENT_RECEIVED
    valid_from: date
    valid_to: date | None = None
    status: CommissionAgreementStatus = CommissionAgreementStatus.ACTIVE
    notes: Notes | None = None


class CommissionAgreementUpdate(StrictModel):
    """PATCH: only the fields sent change. The representative can't change (add a new agreement);
    a new basis needs its rate or amount in the same request."""

    name: AgreementName | None = None
    scope_buyer_ids: BuyerIds | None = None
    scope_countries: Countries | None = None
    basis: CommissionBasis | None = None
    rate_pct: RatePct | None = None
    amount: Amount | None = None
    currency: CurrencyIn | None = None
    earned_on: CommissionEarnedOn | None = None
    valid_from: date | None = None
    valid_to: date | None = None
    status: CommissionAgreementStatus | None = None
    notes: Notes | None = None

    @model_validator(mode="after")
    def _required_stay_set(self) -> CommissionAgreementUpdate:
        empty = sorted(
            name
            for name in ("name", "basis", "earned_on", "valid_from", "status")
            if name in self.model_fields_set and getattr(self, name) is None
        )
        if empty:
            raise ValueError(f"These fields can't be emptied: {', '.join(empty)}.")
        # A null scope would be ambiguous (keep it, or cover everyone?): [] covers everyone.
        null_scope = sorted(
            name
            for name in ("scope_buyer_ids", "scope_countries")
            if name in self.model_fields_set and getattr(self, name) is None
        )
        if null_scope:
            raise ValueError(
                f"Send a list, not null, for {', '.join(null_scope)}: an empty list covers every "
                "buyer or country."
            )
        return self


class CommissionAgreementRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    agent_id: uuid.UUID
    agent_name: str | None = None
    name: str
    scope_buyer_ids: list[uuid.UUID]
    scope_countries: list[str]
    basis: CommissionBasis
    # Null for readers who can't see costs and margins on sales orders (ADR 0411).
    rate_pct: Decimal4 | None
    amount: Decimal4 | None
    currency: str | None
    earned_on: CommissionEarnedOn
    valid_from: date
    valid_to: date | None
    status: CommissionAgreementStatus
    notes: str | None
    version: int
    # Whether the caller sees the terms; false means `rate_pct` and `amount` are null because
    # they are hidden, not because they are empty (ADR 0411, the ADR 0145 flags).
    costs_visible: bool = False
    # Field classes (cost, margin) on sales orders hidden from the caller; the terms are hidden
    # when either is.
    hidden_fields: list[FieldClass] = Field(default_factory=list)


class AgreementCandidate(BaseModel):
    """One of several agreements that match an order (409 `agreement_ambiguous`): no terms."""

    id: uuid.UUID
    name: str
    valid_from: date
    valid_to: date | None


class SalesOrderAgentSet(StrictModel):
    # The sales representative (a party with the role `agent`); null removes it and the agreement.
    agent_id: uuid.UUID | None
    # Pick the agreement explicitly; omitted, the one active agreement that covers the order.
    commission_agreement_id: uuid.UUID | None = None


class CommissionWarning(BaseModel):
    code: str
    message: str


class SalesOrderAgentRead(SalesOrderRead):
    """The order after setting its representative, with what the person should know (no
    agreement matched, so no commission is set)."""

    warnings: list[CommissionWarning] = Field(default_factory=list)


# --- #260 commissions payable (ADR 0411)
class CommissionAccrualRead(BaseModel):
    """One earning of a sales representative. `basis_amount` and `amount` read as null for readers
    who can't see costs and margins on sales orders (`costs_visible: false`)."""

    id: uuid.UUID
    agent_id: uuid.UUID
    agent_name: str | None
    agreement_id: uuid.UUID
    sales_order_id: uuid.UUID
    order_ref: str | None
    invoice_id: uuid.UUID
    invoice_number: str | None
    source_event: str
    # The credit note that took this earning back (its source row, exactly); null otherwise.
    reversed_by_note_id: uuid.UUID | None = None
    reversed_by_note_number: str | None = None
    basis_amount: Decimal4 | None
    amount: Decimal4 | None
    currency: str
    status: CommissionAccrualStatus
    outgoing_payment_id: uuid.UUID | None
    created_at: datetime
    costs_visible: bool = True


class CommissionSummaryRow(BaseModel):
    """What one sales representative is owed in one currency."""

    agent_id: uuid.UUID
    agent_name: str | None
    currency: str
    accrued: Decimal4 | None
    in_settlement: Decimal4 | None
    settled: Decimal4 | None
    costs_visible: bool = True


class CommissionSettleRequest(StrictModel):
    accrual_ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=200)]


class CommissionSettleResult(BaseModel):
    outgoing_payment_id: uuid.UUID
    accruals: list[CommissionAccrualRead]


# --- end #260
