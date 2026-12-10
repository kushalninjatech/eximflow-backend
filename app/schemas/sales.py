"""Request/response schemas for the sales work of C1 (ADRs 0086-0089): the costing calculator and
cost sheets, the pipeline, quotation versions, margin approvals and buyer responses, sales-order
versions, fulfilment and required documents, and references to generated documents.

Amounts, quantities and rates are strings on the wire (never JSON floats). Everything about costs
and margins is visible only to roles that may see costs (ADR 0025).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    StringConstraints,
    model_validator,
)

from app.core import copy
from app.core.compose_constants import ComposeDocType, GeneratedStatus
from app.core.order_constants import IncotermCode
from app.core.sales_constants import (
    CancellationKind,
    CostBasis,
    CostElementCode,
    CostStage,
    FxSource,
    MarginApprovalStatus,
    MarginDecision,
    PipelineKind,
    ResponseChannel,
    ResponseDecision,
    ResponseOutcome,
)
from app.rules.requirements import RequiredDocument
from app.schemas.common import (
    CurrencyCode,
    Decimal4,
    DecimalIn,
    ShortText,
    StrictModel,
    UnitCode,
)
from app.schemas.rule_pack import PackUsed
from app.validators.iso import validate_currency


def _upper(value: object) -> object:
    return value.strip().upper() if isinstance(value, str) else value


def _tradeable(code: str) -> str:
    result = validate_currency(code, tradable=True)
    if not result.ok:
        raise ValueError(result.issues[0].message)
    return code


def _plain(value: Decimal) -> str:
    """An exchange rate as entered, without trailing zeros (83.25, not 83.25000000)."""
    return format(value.normalize(), "f")


Currency = Annotated[CurrencyCode, AfterValidator(_tradeable)]
Amount = Annotated[DecimalIn, Field(ge=0, max_digits=18, decimal_places=4)]
Price = Annotated[DecimalIn, Field(gt=0, max_digits=18, decimal_places=4)]
Quantity = Annotated[DecimalIn, Field(gt=0, max_digits=18, decimal_places=4)]
RatePct = Annotated[DecimalIn, Field(ge=0, lt=100, max_digits=8, decimal_places=4)]
CoverPct = Annotated[DecimalIn, Field(ge=100, le=200, max_digits=8, decimal_places=4)]
MarginPct = Annotated[DecimalIn, Field(gt=-100, lt=100, max_digits=8, decimal_places=4)]
FxRateValue = Annotated[DecimalIn, Field(gt=0, max_digits=18, decimal_places=8)]
# An exchange rate keeps its own precision on output (8 decimals stored).
DecimalStr = Annotated[Decimal, PlainSerializer(_plain, return_type=str, when_used="json")]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
LongNote = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
ProgramCode = Annotated[
    str, BeforeValidator(_upper), StringConstraints(pattern=r"^[A-Z][A-Z0-9_]{1,31}$")
]
Ref = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
# Digits of a national tariff code (dots and spaces are dropped).
TariffCode = Annotated[
    str,
    BeforeValidator(lambda v: "".join(v.split()).replace(".", "") if isinstance(v, str) else v),
    StringConstraints(pattern=r"^[0-9]{2,12}$"),
]
CountryCode = Annotated[str, BeforeValidator(_upper), StringConstraints(pattern=r"^[A-Z]{2}$")]


class _Read(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------- costing (QUO-03, ADR 0086)


class FxRateIn(StrictModel):
    """1 `base` = `rate` `quote` (as on the FX rates screen)."""

    base: Currency
    quote: Currency
    rate: FxRateValue

    @model_validator(mode="after")
    def _distinct(self) -> FxRateIn:
        if self.base == self.quote:
            raise ValueError("An exchange rate needs two different currencies.")
        return self


class CostElementIn(StrictModel):
    code: CostElementCode
    basis: CostBasis
    # per_unit / per_lot: an amount in `currency` (the sheet currency when omitted).
    amount: Amount | None = None
    currency: Currency | None = None
    # percent: a share of the price at each term (insurance: of `cover_pct` of the price).
    rate_pct: RatePct | None = None
    cover_pct: CoverPct | None = None
    # `other` only: where the cost arises on the ladder (default: at origin, every term).
    stage: CostStage | None = None
    # The element belongs to one line (1-based) instead of the whole sheet.
    line: Annotated[int, Field(ge=1, le=200)] | None = None
    label: ShortText | None = None


class IncentiveSource(StrEnum):
    # A rate a person typed (% of the FOB value).
    MANUAL = "manual"
    # The rate the country pack notifies per line's export tariff code, date and destination
    # (ADR 0138).
    PACK = "pack"


class IncentiveRateIn(StrictModel):
    """An export incentive programme of the workspace's country pack: a typed rate (% of FOB), or
    `source: pack` to take each line's rate from the pack's dated data. Unverified pack rates are
    shown but applied only with `confirm_unverified`."""

    code: ProgramCode
    source: IncentiveSource = IncentiveSource.MANUAL
    rate_pct: RatePct | None = None
    confirm_unverified: bool = False

    @model_validator(mode="after")
    def _rate_by_source(self) -> IncentiveRateIn:
        if self.source is IncentiveSource.MANUAL and self.rate_pct is None:
            raise ValueError(copy.COSTING["incentive_manual_needs_rate"].format(code=self.code))
        if self.source is IncentiveSource.PACK and self.rate_pct is not None:
            raise ValueError(copy.COSTING["incentive_pack_no_rate"].format(code=self.code))
        return self


class CostingLineIn(StrictModel):
    description: ShortText | None = None
    quantity: Quantity
    unit: UnitCode
    unit_cost: Amount = Decimal(0)
    packing_cost: Amount = Decimal(0)
    cost_currency: Currency | None = None
    # Reverse calculation: the price per unit wanted at `target_incoterm`.
    target_unit_price: Price | None = None
    ref: Ref | None = None
    # The national export tariff code, for incentive rates from pack data (ADR 0138).
    tariff_code: TariffCode | None = None


class _CostingOptions(StrictModel):
    margin_pct: MarginPct | None = None
    target_incoterm: IncotermCode | None = None
    elements: Annotated[list[CostElementIn], Field(max_length=100)] = Field(default_factory=list)
    fx_rates: Annotated[list[FxRateIn], Field(max_length=20)] = Field(default_factory=list)
    incentives: Annotated[list[IncentiveRateIn], Field(max_length=20)] = Field(default_factory=list)
    # Pack rates are read as of this date (default today) for this destination (default: the
    # buyer's country on a quotation; none on the calculator).
    rates_on: date | None = None
    destination_country: CountryCode | None = None


class CostingRequest(_CostingOptions):
    """`POST /costing/calculate`: nothing is stored."""

    currency: Currency
    incoterm: IncotermCode | None = None
    lines: Annotated[list[CostingLineIn], Field(min_length=1, max_length=200)]


class FxUsed(BaseModel):
    base: str
    quote: str
    rate: DecimalStr
    source: FxSource
    rate_date: date | None = None


class CostComponentRead(BaseModel):
    code: str
    stage: CostStage
    label: str
    amount: Decimal4
    percent: bool


class CostLineRead(BaseModel):
    ref: str | None
    quantity: Decimal4
    unit: str
    unit_price: Decimal4
    line_total: Decimal4
    # Everything but the margin, per unit.
    unit_cost: Decimal4


class IncentiveLineAmountRead(BaseModel):
    ref: str | None
    rate_pct: Decimal4
    amount: Decimal4
    capped: bool


class IncentiveAmountRead(BaseModel):
    code: str
    name: str
    # None when the rate is per line (from pack data); see `lines`.
    rate_pct: Decimal4 | None
    amount: Decimal4
    lines: list[IncentiveLineAmountRead] = Field(default_factory=list)


class IncentiveLineRateRead(BaseModel):
    """The pack rate found for one line of a programme taken from pack data (ADR 0138), with its
    source, dates and whether it is verified; `applied` says whether the sheet counts it."""

    programme: str
    ref: str | None
    line_no: int
    tariff_code: str | None
    code_source: str
    status: str
    status_label: str
    applied: bool
    confirmed: bool
    rate_pct: Decimal4 | None = None
    notified_rate_pct: Decimal4 | None = None
    cap_amount: Decimal4 | None = None
    cap_currency: str | None = None
    cap_unit: str | None = None
    matched_prefix: str | None = None
    valid_from: date | None = None
    valid_to: date | None = None
    verified: bool | None = None
    sources: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class LadderTermRead(BaseModel):
    incoterm: IncotermCode
    selected: bool
    lines: list[CostLineRead]
    components: list[CostComponentRead]
    cost_total: Decimal4
    percent_total: Decimal4
    price_total: Decimal4
    margin_amount: Decimal4
    margin_pct: Decimal4 | None
    incentives: list[IncentiveAmountRead]
    incentives_total: Decimal4
    margin_with_incentives: Decimal4
    margin_with_incentives_pct: Decimal4 | None


class LineMarginRead(BaseModel):
    ref: str | None
    margin_pct: Decimal4
    from_target: bool


class CostingResultRead(BaseModel):
    currency: str
    minor_units: int
    ladder: list[LadderTermRead]
    margins: list[LineMarginRead]
    fx: list[FxUsed]
    # Pack rates per line for programmes taken from pack data (ADR 0138).
    incentive_rates: list[IncentiveLineRateRead] = Field(default_factory=list)
    rates_on: date | None = None
    destination_country: str | None = None


class IncentiveProgramRead(BaseModel):
    code: str
    name: str


class IncentiveRatesPreview(BaseModel):
    """The rates the workspace's country pack notifies for each line of a quotation (ADR 0138)."""

    quotation_id: uuid.UUID
    country: str | None
    rates_on: date
    destination_country: str | None
    # Programmes the pack holds rate data for.
    programmes: list[IncentiveProgramRead]
    rates: list[IncentiveLineRateRead]


class CostSheetLineIn(StrictModel):
    quotation_line_id: uuid.UUID
    unit_cost: Amount = Decimal(0)
    packing_cost: Amount = Decimal(0)
    cost_currency: Currency | None = None
    target_unit_price: Price | None = None


class CostSheetPut(_CostingOptions):
    """Replaces the quotation's cost sheet. Quantities, units and currency come from the quotation.
    `apply_to_quotation` (drafts only) writes the prices of the quotation's Incoterm onto its
    lines, with freight and insurance as the quotation's charges."""

    lines: Annotated[list[CostSheetLineIn], Field(min_length=1, max_length=200)]
    apply_to_quotation: bool = False


class CostSheetLineRead(BaseModel):
    quotation_line_id: uuid.UUID
    line_no: int
    description: str
    quantity: Decimal4
    unit: str
    unit_cost: Decimal4
    packing_cost: Decimal4
    cost_currency: str | None
    target_unit_price: Decimal4 | None


class CostSheetRead(BaseModel):
    quotation_id: uuid.UUID
    # False until the first PUT (lines are then prefilled from the quotation's costs).
    exists: bool
    currency: str
    incoterm: IncotermCode | None
    margin_pct: Decimal4 | None
    target_incoterm: IncotermCode | None
    lines: list[CostSheetLineRead]
    elements: list[dict[str, Any]]
    fx_rates: list[dict[str, Any]]
    incentives: list[dict[str, Any]]
    result: CostingResultRead | None
    computed_at: datetime | None
    applied_at: datetime | None
    version: int
    # Export incentive programmes the workspace's country pack offers (ADR 0045).
    available_incentives: list[IncentiveProgramRead]


# ---------------------------------------------------------------- pipeline (SAL-01, ADR 0089)


class CurrencyAmount(BaseModel):
    currency: str
    amount: Decimal4


class PipelineFx(BaseModel):
    """The rate used to show `currency` in the base currency: 1 `currency` = `rate` base."""

    currency: str
    rate: DecimalStr
    rate_date: date
    rate_id: uuid.UUID | None


class SalesPipelineStage(BaseModel):
    kind: PipelineKind
    status: str
    label: str
    count: int
    totals: list[CurrencyAmount]
    value_base: Decimal4 | None
    # Currencies with no recent rate: left out of `value_base`.
    unconverted: list[str]


class PipelineGroup(BaseModel):
    kind: PipelineKind
    label: str
    count: int
    value_base: Decimal4 | None
    unconverted: list[str]
    stages: list[SalesPipelineStage]


class Pipeline(BaseModel):
    base_currency: str
    as_of: date
    fx: list[PipelineFx]
    groups: list[PipelineGroup]


# ---------------------------------------------------------------- generated documents


class GeneratedDocumentRef(BaseModel):
    """The latest generated version of a record's document (compose, ADR 0052)."""

    generated_document_id: uuid.UUID
    document_id: uuid.UUID
    document_type_code: ComposeDocType
    doc_number: str
    document_version: int
    status: GeneratedStatus
    created_at: datetime


# ---------------------------------------------------------------- quotations (QUO-05/07/08)


class QuotationVersionRead(_Read):
    id: uuid.UUID
    revision: int
    status: str
    status_label: str
    revision_reason: str | None
    supersedes_id: uuid.UUID | None
    valid_until: date | None
    sent_at: datetime | None
    decided_at: datetime | None
    decision_reason: str | None
    currency: str
    total_amount: Decimal4 | None
    costs_visible: bool = False
    margin_pct: Decimal4 | None = None
    line_count: int
    archived_at: datetime | None
    created_at: datetime
    created_by: uuid.UUID | None
    # This is the revision the request named.
    requested: bool = False


class QuotationVersions(BaseModel):
    ref: str
    versions: list[QuotationVersionRead]


class MarginApprovalRequest(StrictModel):
    decision: MarginDecision
    note: Note | None = None


class MarginApprovalRead(BaseModel):
    status: MarginApprovalStatus | None
    label: str | None
    # The margin approved (an edit that lowers the margin below it needs a new approval).
    approved_margin_pct: Decimal4 | None
    note: str | None
    by: uuid.UUID | None
    at: datetime | None
    floor_pct: Decimal4 | None
    below_floor: bool
    # True while the quotation can't be sent or accepted.
    required: bool


class ResponseLineIn(StrictModel):
    line_id: uuid.UUID
    decision: ResponseDecision
    counter_unit_price: Amount | None = None
    counter_quantity: Quantity | None = None
    note: Note | None = None

    @model_validator(mode="after")
    def _counter(self) -> ResponseLineIn:
        has_values = self.counter_unit_price is not None or self.counter_quantity is not None
        if self.decision is ResponseDecision.COUNTER and not has_values:
            raise ValueError("A counter-offer needs a price or a quantity.")
        if self.decision is not ResponseDecision.COUNTER and has_values:
            raise ValueError("Only a counter-offer carries a price or quantity.")
        return self


class QuotationResponseCreate(StrictModel):
    received_at: AwareDatetime | None = None
    channel: ResponseChannel | None = None
    note: LongNote | None = None
    lines: Annotated[list[ResponseLineIn], Field(min_length=1, max_length=200)]


class QuotationResponseLineRead(BaseModel):
    line_id: uuid.UUID | None
    line_no: int
    decision: ResponseDecision
    decision_label: str
    counter_unit_price: Decimal4 | None
    counter_quantity: Decimal4 | None
    note: str | None


class QuotationResponseRead(BaseModel):
    id: uuid.UUID
    quotation_id: uuid.UUID
    outcome: ResponseOutcome
    outcome_label: str
    channel: ResponseChannel | None
    received_at: datetime
    note: str | None
    lines: list[QuotationResponseLineRead]
    created_at: datetime
    created_by: uuid.UUID | None


# ---------------------------------------------------------------- sales orders (SO-02b/c/g, SO-05)


class SalesOrderVersionRead(_Read):
    version_no: int
    reason: str | None
    # {field: {from, to}}; line fields as `lines.<line_no>.<field>`.
    changes: dict[str, Any]
    # The order and its lines after this version (amounts as strings).
    snapshot: dict[str, Any]
    created_at: datetime
    created_by: uuid.UUID | None


class SalesOrderVersions(BaseModel):
    sales_order_id: uuid.UUID
    ref: str
    amendment_no: int
    versions: list[SalesOrderVersionRead]


class LineCancelRequest(StrictModel):
    """Cancel `qty` of a line, or (without `qty`) short-close its whole open balance."""

    qty: Quantity | None = None
    reason: Note


class LineCancellationRead(_Read):
    id: uuid.UUID
    sales_order_line_id: uuid.UUID
    kind: CancellationKind
    quantity: Decimal4
    unit: str
    reason: str
    created_at: datetime
    created_by: uuid.UUID | None


class FulfilmentShipment(BaseModel):
    shipment_id: uuid.UUID
    ref: str
    status: str
    ops_state: str
    quantity: Decimal4
    unit: str
    shipped: bool


class FulfilmentLine(BaseModel):
    line_id: uuid.UUID
    line_no: int
    product_id: uuid.UUID
    description: str
    unit: str
    ordered: Decimal4
    cancelled: Decimal4
    # On live shipments (any stage) / on shipments that have sailed. Both include what shipped
    # before the workspace started (`opening_shipped`, an imported open order, ADR 0114).
    allocated: Decimal4
    shipped: Decimal4
    opening_shipped: Decimal4 = Decimal(0)
    # ordered - cancelled - shipped: still to ship.
    balance: Decimal4
    # ordered - cancelled - allocated: not yet on any shipment (negative = over-allocated).
    unallocated: Decimal4
    purchased: Decimal4
    shipments: list[FulfilmentShipment]
    cancellations: list[LineCancellationRead]
    # Shipment units that couldn't be converted to the line's unit (left out of the sums).
    unconverted_units: list[str]


class Fulfilment(BaseModel):
    sales_order_id: uuid.UUID
    ref: str
    status: str
    fully_shipped: bool
    lines: list[FulfilmentLine]


class OrderRequirementFacts(BaseModel):
    trade_direction: str
    origin_country: str
    destination_country: str
    transport_mode: str
    incoterm: str | None
    payment_method: str | None
    lc_present: bool | None
    hs_codes: list[str]
    product_categories: list[str]
    product_flags: list[str]
    on_date: date | None = None


class OrderRequiredDocument(RequiredDocument):
    # From the order's documents and its shipments' (current versions).
    status: str
    document_id: uuid.UUID | None = None


class OrderRequirements(BaseModel):
    sales_order_id: uuid.UUID
    source: str
    packs: list[PackUsed]
    facts: OrderRequirementFacts
    documents: list[OrderRequiredDocument]
