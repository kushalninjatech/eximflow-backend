"""Claims (ADR 0378, CLM-01/02): field names match the frontend's `Claim`, `ClaimDetail`,
`ClaimCreate`, `ClaimUpdate`, `ClaimTransition`, `ClaimGroup` and `ClaimBoard`.

Money is `{"amount", "currency"}` (`MoneyRead`, 4 decimals on reads). Currency codes, the one
currency per claim and the dates are checked by the service, which answers 422 `claim_currency` /
`claim_dates`. Reads for people who may not see received-claim amounts carry
`amounts_visible: false` and null money.

The evidence, settlement and recovery shapes are the frontend's; they stay empty until the
evidence and settlement work fills them.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    StringConstraints,
    model_validator,
)

from app.core.claim_constants import (
    EVIDENCE_NOTE_MAX,
    REASON_MAX,
    ClaimDirection,
    ClaimEventKind,
    ClaimEvidenceKind,
    ClaimKind,
    ClaimStatus,
    CounterpartyRole,
    RootCause,
)
from app.schemas.approval import MoneyRead
from app.schemas.common import CountryCode, Decimal4, DecimalIn, StrictModel

__all__ = [
    "ClaimBoard",
    "ClaimCounterparty",
    "ClaimCounterpartyRead",
    "ClaimCreate",
    "ClaimDetail",
    "ClaimEventRead",
    "ClaimEvidenceInput",
    "ClaimEvidenceRead",
    "ClaimFilter",
    "ClaimGroup",
    "ClaimMoney",
    "ClaimRead",
    "ClaimSurvey",
    "ClaimSurveyRead",
    "ClaimTransition",
    "ClaimUpdate",
    "MoneyRead",
    "Quantity",
]

_RATE_SCALE = Decimal("0.000001")


def _rate6(value: Decimal) -> str:
    return format(value.quantize(_RATE_SCALE), "f")


# 1 claim currency in the base currency, 6 decimals.
Rate6 = Annotated[Decimal, PlainSerializer(_rate6, return_type=str, when_used="json")]
RateIn = Annotated[DecimalIn, Field(gt=0, max_digits=18, decimal_places=6)]
# Upper-cased here; whether it is an ISO 4217 code is the service's 422 `claim_currency`.
CurrencyIn = Annotated[
    str, StringConstraints(strip_whitespace=True, to_upper=True, min_length=1, max_length=8)
]
AmountIn = Annotated[DecimalIn, Field(ge=0, max_digits=18, decimal_places=4)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
PartyName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
Ref = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
Text5000 = Annotated[str, StringConstraints(strip_whitespace=True, max_length=5000)]
Short200 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
UnitIn = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=16)]
ReasonIn = Annotated[str, StringConstraints(strip_whitespace=True, max_length=REASON_MAX)]


# ================================================================ inputs


class ClaimMoney(StrictModel):
    amount: AmountIn
    currency: CurrencyIn


class ClaimCounterparty(StrictModel):
    """With `party_id`, the name and country come from the party (what is sent is ignored)."""

    party_id: uuid.UUID | None = None
    name: PartyName | None = None
    country: CountryCode | None = None
    role: CounterpartyRole


class Quantity(StrictModel):
    value: Annotated[DecimalIn, Field(gt=0, max_digits=18, decimal_places=4)]
    unit: UnitIn


class ClaimSurvey(StrictModel):
    """The survey block, stored as the claim's `survey` (validated here, both ways)."""

    surveyor: Short200
    appointed_on: date | None = None
    inspected_on: date | None = None
    location: Short200 | None = None
    # The survey report, one of the claim's evidence ids.
    report_evidence_id: uuid.UUID | None = None
    assessed_loss: ClaimMoney | None = None
    findings: Text5000 | None = None


_IGNORED = "Read-only; ignored."


class _Links(StrictModel):
    """The trade the claim belongs to, by id or by its number."""

    shipment_id: uuid.UUID | None = None
    shipment_ref: Ref | None = None
    sales_order_id: uuid.UUID | None = None
    sales_order_ref: Ref | None = None
    invoice_id: uuid.UUID | None = None
    invoice_ref: Ref | None = None
    policy_id: uuid.UUID | None = None
    # Computed from the trade; accepted so a client can send the form back.
    buyer_name: str | None = Field(default=None, exclude=True, description=_IGNORED)


class ClaimCreate(_Links):
    kind: ClaimKind
    direction: ClaimDirection
    title: Title
    counterparty: ClaimCounterparty
    claimed: ClaimMoney
    # 1 claim currency in the base currency; else the workspace FX rule (newest rate <= 30 days).
    fx_rate: RateIn | None = None
    incident_date: date | None = None
    discovered_on: date | None = None
    notified_on: date | None = None
    # Credit insurance: the unpaid invoice's original due date.
    due_date: date | None = None
    # Filed claims against a carrier: the last day to sue, as the person read it.
    suit_due_on: date | None = None
    description: Text5000 | None = None
    quantity_affected: Quantity | None = None
    # Defaults to the person recording the claim.
    owner_id: uuid.UUID | None = None


class ClaimUpdate(_Links):
    """PATCH: only the fields sent change. Status, settlement and recoveries have their own
    endpoints; kind and direction are fixed once recorded."""

    title: Title | None = None
    counterparty: ClaimCounterparty | None = None
    claimed: ClaimMoney | None = None
    assessed: ClaimMoney | None = None
    agreed: ClaimMoney | None = None
    fx_rate: RateIn | None = None
    incident_date: date | None = None
    discovered_on: date | None = None
    notified_on: date | None = None
    due_date: date | None = None
    suit_due_on: date | None = None
    description: Text5000 | None = None
    quantity_affected: Quantity | None = None
    owner_id: uuid.UUID | None = None
    survey: ClaimSurvey | None = None
    root_cause: RootCause | None = None
    corrective_action: Text5000 | None = None

    @model_validator(mode="after")
    def _required_stay(self) -> Self:
        for name in ("title", "counterparty", "claimed"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"`{name}` can't be cleared.")
        return self


class ClaimFilter(BaseModel):
    """What `GET /claims` narrows by (frontend `ClaimFilters`)."""

    model_config = ConfigDict(frozen=True)

    q: str | None = None
    kind: ClaimKind | None = None
    direction: ClaimDirection | None = None
    statuses: tuple[ClaimStatus, ...] | None = None
    party_id: uuid.UUID | None = None
    shipment_id: uuid.UUID | None = None
    policy_id: uuid.UUID | None = None
    # True: not settled, rejected or withdrawn; False: only those.
    open: bool | None = None
    include_archived: bool = False


class ClaimTransition(StrictModel):
    """`settled` is accepted only to answer 422 `use_settlement`."""

    to: ClaimStatus
    reason: ReasonIn | None = None


# ================================================================ reads


class ClaimCounterpartyRead(BaseModel):
    party_id: uuid.UUID | None
    name: str
    country: str | None
    role: CounterpartyRole


class QuantityRead(BaseModel):
    value: Decimal4
    unit: str


class ClaimSurveyRead(BaseModel):
    surveyor: str
    appointed_on: date | None
    inspected_on: date | None
    location: str | None
    report_evidence_id: uuid.UUID | None
    # Null when the reader may not see the claim's amounts.
    assessed_loss: MoneyRead | None
    findings: str | None


class ClaimEvidenceRead(BaseModel):
    id: uuid.UUID
    kind: str
    file_name: str
    size_bytes: int
    content_type: str
    note: str | None
    uploaded_at: datetime
    uploaded_by_name: str
    document_id: uuid.UUID


class ClaimEvidenceInput(StrictModel):
    """The form fields of an evidence upload (`file` or `document_id`, the kind, a note)."""

    kind: ClaimEvidenceKind
    document_id: uuid.UUID | None = None
    note: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=EVIDENCE_NOTE_MAX)]
        | None
    ) = None


class ClaimSettlementApprovalRead(BaseModel):
    status: str
    by_name: str | None
    at: datetime | None
    reason: str | None


class ClaimSettlementRead(BaseModel):
    method: str
    amount: MoneyRead | None
    settled_on: date
    reference: str | None
    credit_note_id: uuid.UUID | None
    credit_note_ref: str | None
    note: str | None
    proposed_by_name: str
    proposed_at: datetime
    approval: ClaimSettlementApprovalRead


class ClaimRecoveryRead(BaseModel):
    id: uuid.UUID
    source: str
    from_name: str
    amount: MoneyRead | None
    received_on: date
    reference: str | None


class ClaimEventRead(BaseModel):
    at: datetime
    by_name: str | None
    kind: ClaimEventKind
    from_: ClaimStatus | None = Field(serialization_alias="from")
    to: ClaimStatus | None
    text: str | None


class ClaimRead(BaseModel):
    """A list row (frontend `Claim`), plus the deadlines the time bar is made of."""

    id: uuid.UUID
    ref: str
    kind: ClaimKind
    direction: ClaimDirection
    status: ClaimStatus
    status_label: str
    title: str
    counterparty: ClaimCounterpartyRead
    # The buyer of the trade (also on filed claims, for context).
    buyer_name: str | None
    shipment_id: uuid.UUID | None
    shipment_ref: str | None
    sales_order_id: uuid.UUID | None
    sales_order_ref: str | None
    invoice_id: uuid.UUID | None
    invoice_ref: str | None
    policy_id: uuid.UUID | None
    policy_no: str | None
    currency: str
    claimed: MoneyRead | None
    assessed: MoneyRead | None
    agreed: MoneyRead | None
    settled: MoneyRead | None
    recovered: MoneyRead | None
    net: MoneyRead | None
    # `claimed` in the workspace base currency at `fx_rate`; null without a rate.
    claimed_base: MoneyRead | None
    fx_rate: Rate6 | None
    incident_date: date | None
    discovered_on: date | None
    notified_on: date | None
    due_date: date | None
    notice_due_on: date | None
    suit_due_on: date | None
    # The nearest open deadline.
    time_bar: date | None
    owner_id: uuid.UUID | None
    owner_name: str | None
    evidence_count: int
    settlement_pending: bool
    # False when a received claim's amounts are hidden (no `finance:read` and no `trade:write`).
    amounts_visible: bool
    version: int
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ClaimDetail(ClaimRead):
    description: str | None
    quantity_affected: QuantityRead | None
    root_cause: RootCause | None
    corrective_action: str | None
    survey: ClaimSurveyRead | None
    settlement: ClaimSettlementRead | None
    recoveries: list[ClaimRecoveryRead]
    evidence: list[ClaimEvidenceRead]
    rejection_reason: str | None
    withdrawal_reason: str | None
    events: list[ClaimEventRead]


class ClaimGroup(BaseModel):
    key: str
    label: str
    count: int
    # Claimed totals per currency, never one mixed total (visible amounts only).
    totals: list[MoneyRead]
    items: list[ClaimRead]


class ClaimBoard(BaseModel):
    groups: list[ClaimGroup]
    total: int


def money(amount: Decimal | None, currency: str) -> MoneyRead | None:
    return None if amount is None else MoneyRead(amount=amount, currency=currency)
