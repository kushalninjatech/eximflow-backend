"""Shipment execution (C2) request/response schemas: VGM declarations, the packing list, transport
documents, manual requirements, the shipment summary and per-buyer document rules (ADRs
0090-0093)."""

from __future__ import annotations

import itertools
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any

from pydantic import (
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from app.core.execution_constants import (
    BlForm,
    DeadlineKind,
    FreightTerms,
    Legalisation,
    PackingCheck,
    PackingListStatus,
    ReleaseMethod,
    TransportDocumentLevel,
    TransportDocumentStatus,
    TransportDocumentType,
    VgmMassUnit,
)
from app.core.message_constants import MessageChannel
from app.core.rules_constants import Provider, RequirementLevel, RequirementStage, RuleProvider
from app.core.shipment_constants import (
    RiskLevel,
    ShipmentPhase,
    ShipmentStatus,
    Track,
    VgmMethod,
)
from app.rules.requirements import RuleConditions
from app.schemas.common import Decimal4, DecimalIn, ShortText, StrictModel, UnitCode
from app.schemas.messaging import Body, SubjectLine
from app.schemas.shipment import (
    LongText,
    PackageCode,
    Reason,
    Reference,
    RiskReasonRead,
    ShipmentTracks,
    VgmDeclarationRead,
)

Mass = Annotated[DecimalIn, Field(gt=0, max_digits=18, decimal_places=4)]
Measure = Annotated[DecimalIn, Field(ge=0, max_digits=18, decimal_places=4)]
Dimension = Annotated[DecimalIn, Field(gt=0, max_digits=18, decimal_places=4)]
PackageNo = Annotated[int, Field(ge=1, le=10_000_000)]
Copies = Annotated[int, Field(ge=0, le=99)]
DocCode = Annotated[
    str,
    BeforeValidator(lambda v: v.strip().upper() if isinstance(v, str) else v),
    StringConstraints(pattern=r"^[A-Z][A-Z0-9_]{1,31}$"),
]
Notes = Annotated[str, StringConstraints(strip_whitespace=True, max_length=5000)]
_LENGTH_UNITS = frozenset({"MTR", "CMT", "MMT", "INH", "FOT"})
_VOLUME_UNITS = frozenset({"MTQ", "LTR", "FTQ"})
_MASS_UNITS = frozenset({"KGM", "GRM", "TNE", "LBR"})


# ---------------------------------------------------------------- VGM (SHP-12, ADR 0091)


class VgmSignatory(StrictModel):
    """The person duly authorised by the shipper who signs the declaration (MSC.1/Circ.1475
    §6.2: their signature, or their name in capitals)."""

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=200)]
    position: Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] | None = None


class VgmDeclare(StrictModel):
    """Declare a packed container's verified gross mass.

    Method 1: the packed and sealed container was weighed; give `verified_gross_mass` (and the
    weighbridge ticket). Method 2: the packages and cargo items with their packing and securing
    material were weighed and the container's tare added; give `tare_mass` (else the container's),
    `cargo_mass` (else the gross weights of its contents) and `packing_mass` (pallets, dunnage,
    lashing). A `verified_gross_mass` given with method 2 must equal that sum.
    """

    method: VgmMethod
    mass_unit: VgmMassUnit = VgmMassUnit.KGM
    verified_gross_mass: Mass | None = None
    tare_mass: Mass | None = None
    cargo_mass: Mass | None = None
    packing_mass: Measure | None = None
    # The CSC safety approval plate's maximum gross mass (SOLAS VI/5): never exceeded.
    max_gross_mass: Mass | None = None
    weighed_at: AwareDatetime | None = None
    weighing_place: ShortText | None = None
    weighing_reference: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | (
        None
    ) = None
    method_approval_reference: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None
    ) = None
    signatory: VgmSignatory
    signed_at: AwareDatetime | None = None
    # When it was sent to the carrier or terminal (all containers sent -> VGM_SUBMITTED).
    submitted_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def _method(self) -> VgmDeclare:
        if self.method is VgmMethod.METHOD_1 and self.verified_gross_mass is None:
            raise ValueError("Method 1: give the weighed verified gross mass.")
        if self.method is VgmMethod.METHOD_1 and self.method_approval_reference is not None:
            raise ValueError("The method approval reference belongs to method 2.")
        return self


class VgmDeclarationResult(BaseModel):
    """The declaration, what tare + contents add up to (method 1, for comparison only: the State
    sets the accuracy standards) and the VGM document drafted through compose."""

    declaration: VgmDeclarationRead
    expected_gross_mass: Decimal4 | None
    difference: Decimal4 | None
    generated_document_id: uuid.UUID
    document_id: uuid.UUID
    approval_id: uuid.UUID | None


# ---------------------------------------------------------------- packing list (SHP-11, ADR 0092)


class PackageRowWrite(StrictModel):
    """A range of identical packages of one cargo line: numbers, marks, batch, pallet, quantity,
    net/gross weight and dimensions (or volume) per package."""

    shipment_line_id: uuid.UUID
    container_id: uuid.UUID | None = None
    package_from: PackageNo
    package_to: PackageNo
    package_type: PackageCode | None = None
    marks: LongText | None = None
    batch: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)] | (
        None
    ) = None
    pallet_no: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)] | None
    ) = None
    quantity_per_package: Mass | None = None
    quantity_unit: UnitCode | None = None
    net_weight_per_package: Measure | None = None
    gross_weight_per_package: Measure | None = None
    weight_unit: UnitCode | None = None
    length: Dimension | None = None
    width: Dimension | None = None
    height: Dimension | None = None
    dimension_unit: UnitCode | None = None
    volume_per_package: Measure | None = None
    volume_unit: UnitCode | None = None
    # Take the per-package figures (type, quantity, weights, dimensions) from this packing of the
    # line's product; figures given here win (ADR 0092).
    product_packing_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _valid(self) -> PackageRowWrite:
        if self.package_to < self.package_from:
            raise ValueError("The last package number can't be below the first.")
        if (self.quantity_per_package is None) != (self.quantity_unit is None):
            raise ValueError("Give the quantity per package with its unit.")
        weights = (self.net_weight_per_package, self.gross_weight_per_package)
        if any(w is not None for w in weights) and self.weight_unit is None:
            raise ValueError("Give the weight unit (for example KGM) with the weights.")
        if self.weight_unit is not None and self.weight_unit not in _MASS_UNITS:
            raise ValueError("The weight unit must be a mass (KGM, GRM, TNE or LBR).")
        net, gross = weights
        if net is not None and gross is not None and gross < net:
            raise ValueError("Gross weight can't be less than net weight.")
        dims = (self.length, self.width, self.height)
        if any(d is not None for d in dims):
            if any(d is None for d in dims) or self.dimension_unit is None:
                raise ValueError("Give length, width and height with their unit (for example CMT).")
            if self.dimension_unit not in _LENGTH_UNITS:
                raise ValueError("The dimension unit must be a length (MTR, CMT, MMT, INH or FOT).")
            if self.volume_per_package is not None:
                raise ValueError("Give the dimensions or the volume per package, not both.")
        if (self.volume_per_package is None) != (self.volume_unit is None):
            raise ValueError("Give the volume per package with its unit (for example MTQ).")
        if self.volume_unit is not None and self.volume_unit not in _VOLUME_UNITS:
            raise ValueError("The volume unit must be MTQ, LTR or FTQ.")
        return self

    @property
    def count(self) -> int:
        return self.package_to - self.package_from + 1


class PackingListWrite(StrictModel):
    """The whole packing list (PUT replaces it). A final list can only be changed with a reason;
    it goes back to draft."""

    packages: Annotated[list[PackageRowWrite], Field(max_length=2000)]
    shipping_marks: LongText | None = None
    notes: Notes | None = None
    # Declared totals instead of the computed ones (kg, m³), with why.
    total_net_weight_kg: Measure | None = None
    total_gross_weight_kg: Measure | None = None
    total_volume_m3: Measure | None = None
    override_reason: Reason | None = None
    revision_reason: Reason | None = None

    @model_validator(mode="after")
    def _valid(self) -> PackingListWrite:
        overrides = (self.total_net_weight_kg, self.total_gross_weight_kg, self.total_volume_m3)
        if any(o is not None for o in overrides) and self.override_reason is None:
            raise ValueError("Give the reason for declaring totals other than the computed ones.")
        net, gross = self.total_net_weight_kg, self.total_gross_weight_kg
        if net is not None and gross is not None and gross < net:
            raise ValueError("The gross total can't be less than the net total.")
        ranges = sorted((p.package_from, p.package_to) for p in self.packages)
        for (a_from, a_to), (b_from, b_to) in itertools.pairwise(ranges):
            if b_from <= a_to:
                raise ValueError(
                    f"Package numbers {a_from}-{a_to} and {b_from}-{b_to} overlap: each package"
                    " number can be used once."
                )
        return self


class PackageRowRead(BaseModel):
    id: uuid.UUID
    seq: int
    shipment_line_id: uuid.UUID
    line_no: int | None
    line_description: str | None
    container_id: uuid.UUID | None
    container_number: str | None
    package_from: int
    package_to: int
    package_count: int
    package_type: str | None
    marks: str | None
    batch: str | None
    pallet_no: str | None
    quantity_per_package: Decimal4 | None
    quantity_unit: str | None
    net_weight_per_package: Decimal4 | None
    gross_weight_per_package: Decimal4 | None
    weight_unit: str | None
    length: Decimal4 | None
    width: Decimal4 | None
    height: Decimal4 | None
    dimension_unit: str | None
    volume_per_package: Decimal4 | None
    volume_unit: str | None
    product_packing_id: uuid.UUID | None = None
    # Derived: count x per-package values (weights in kg, volume in m³).
    total_quantity: Decimal4 | None
    net_weight_kg: Decimal4 | None
    gross_weight_kg: Decimal4 | None
    volume_m3: Decimal4 | None


class PackingSuggestionRead(BaseModel):
    """How a cargo line packs in its product's default packing (products-pricing's
    `plan_packing`): what to put on the packing list for it."""

    shipment_line_id: uuid.UUID
    line_no: int
    product_packing_id: uuid.UUID
    packing_name: str
    package_type: str
    quantity: Decimal4
    quantity_unit: str
    packages: int
    full_packages: int
    last_package_quantity: Decimal4 | None
    net_weight: Decimal4 | None
    gross_weight: Decimal4 | None
    weight_unit: str | None
    volume_cbm: Decimal | None
    pallets: int | None


class PackingTotalsRead(BaseModel):
    """Totals of the packages; `None` when a row lacks that value."""

    packages: int
    net_weight_kg: Decimal4 | None
    gross_weight_kg: Decimal4 | None
    volume_m3: Decimal4 | None


class PackingCheckRead(BaseModel):
    code: PackingCheck
    blocking: bool
    message: str
    data: dict[str, Any] = Field(default_factory=dict)


class PackingListRead(BaseModel):
    shipment_id: uuid.UUID
    # False until the first PUT: an empty draft is shown (no write on read).
    exists: bool
    status: PackingListStatus
    revision: int
    shipping_marks: str | None
    notes: str | None
    total_net_weight_kg: Decimal4 | None
    total_gross_weight_kg: Decimal4 | None
    total_volume_m3: Decimal4 | None
    override_reason: str | None
    revision_reason: str | None
    finalized_at: datetime | None
    finalized_by: uuid.UUID | None
    document_id: uuid.UUID | None
    generated_document_id: uuid.UUID | None
    packages: list[PackageRowRead]
    # Computed from the packages, and what prints (a declared total wins).
    computed: PackingTotalsRead
    declared: PackingTotalsRead
    checks: list[PackingCheckRead]
    can_finalize: bool
    # Cargo lines whose product has packings: how they pack in the default one.
    suggestions: list[PackingSuggestionRead] = Field(default_factory=list)
    updated_at: datetime | None


class PackingListFinalized(BaseModel):
    packing_list: PackingListRead
    # The packing list document drafted through compose (waits for finalize in Approvals).
    generated_document_id: uuid.UUID
    document_id: uuid.UUID
    approval_id: uuid.UUID | None


# ---------------------------------------------------------------- transport documents (SHP-14)


class _TransportFields(StrictModel):
    level: TransportDocumentLevel | None = None
    number: Reference | None = None
    issuer_id: uuid.UUID | None = None
    booking_id: uuid.UUID | None = None
    bl_form: BlForm | None = None
    originals_count: Copies | None = None
    copies_count: Copies | None = None
    freight_terms: FreightTerms | None = None
    place_of_issue: ShortText | None = None
    issue_date: date | None = None
    on_board_date: date | None = None
    draft_document_id: uuid.UUID | None = None
    amendment_notes: Notes | None = None
    notes: Notes | None = None


class TransportDocumentCreate(_TransportFields):
    """Record a transport document when its draft arrives (draft received)."""

    document_type_code: TransportDocumentType = TransportDocumentType.BL
    draft_received_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def _valid(self) -> TransportDocumentCreate:
        if self.bl_form is not None and self.document_type_code is not TransportDocumentType.BL:
            raise ValueError("bl_form applies to bills of lading only.")
        return self


class TransportDocumentUpdate(_TransportFields):
    """Correct the record. A new draft (or any other change) after the draft was approved needs
    approving again; once issued only notes and the issued copy can change."""

    document_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _valid(self) -> TransportDocumentUpdate:
        if "level" in self.model_fields_set and self.level is None:
            raise ValueError("level can't be empty.")
        return self


class TransportDocumentIssue(StrictModel):
    """The carrier issued it: its number, date and place of issue, on-board date, originals."""

    number: Reference | None = None
    issue_date: date
    place_of_issue: ShortText | None = None
    on_board_date: date | None = None
    originals_count: Copies | None = None
    copies_count: Copies | None = None
    document_id: uuid.UUID | None = None


class TransportDocumentRelease(StrictModel):
    """Released to the buyer or bank: originals couriered, telex release, sea waybill …"""

    method: ReleaseMethod
    released_at: AwareDatetime | None = None
    reference: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None = (
        None
    )
    released_to_id: uuid.UUID | None = None


class TransportDocumentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    shipment_id: uuid.UUID
    booking_id: uuid.UUID | None
    document_type_code: TransportDocumentType
    document_type_name: str = ""
    level: TransportDocumentLevel
    number: str | None
    issuer_id: uuid.UUID | None
    status: TransportDocumentStatus
    status_label: str = ""
    bl_form: BlForm | None
    originals_count: int | None
    copies_count: int | None
    freight_terms: FreightTerms | None
    place_of_issue: str | None
    issue_date: date | None
    on_board_date: date | None
    draft_document_id: uuid.UUID | None
    document_id: uuid.UUID | None
    draft_received_at: datetime
    draft_approved_at: datetime | None
    draft_approved_by: uuid.UUID | None
    issued_at: datetime | None
    released_at: datetime | None
    release_method: ReleaseMethod | None
    release_reference: str | None
    released_to_id: uuid.UUID | None
    amendment_notes: str | None
    notes: str | None
    created_at: datetime
    updated_at: datetime


# ---------------------------------------------------------------- shipping instructions (SHP-13)


class ShippingInstructionsSend(StrictModel):
    """Send the shipment's shipping instructions to its forwarder (`POST /messages` underneath:
    recipients from master data, the person's send is the approval). Everything defaults: the
    forwarder's first contact with an address on the channel, the current SI document, a short
    covering text."""

    channel: MessageChannel = MessageChannel.EMAIL
    contact_ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=10)] | None = None
    document_id: uuid.UUID | None = None
    template_id: uuid.UUID | None = None
    subject: SubjectLine | None = None
    body: Body | None = None
    send_at: AwareDatetime | None = None
    confirm_first_contact: bool = False


# ---------------------------------------------------------------- manual requirements (DOC-12)


class RequirementCreate(StrictModel):
    """A document the rules don't ask for but this shipment needs (ADR 0093)."""

    document_type_code: DocCode
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)] | (
        None
    ) = None
    level: RequirementLevel = RequirementLevel.MANDATORY
    needed_by_stage: RequirementStage
    provider: Provider = Provider.US
    owner_user_id: uuid.UUID | None = None
    due_at: AwareDatetime | None = None
    note: Notes | None = None


class RequirementUpdate(StrictModel):
    """Owner, due date and note for any required document; name, level, stage and provider only
    for one a person added (the rules decide the others)."""

    owner_user_id: uuid.UUID | None = None
    due_at: AwareDatetime | None = None
    note: Notes | None = None
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)] | (
        None
    ) = None
    level: RequirementLevel | None = None
    needed_by_stage: RequirementStage | None = None
    provider: Provider | None = None

    @model_validator(mode="after")
    def _valid(self) -> RequirementUpdate:
        for name in ("level", "needed_by_stage", "provider", "name"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} can't be empty.")
        return self

    def rule_fields(self) -> set[str]:
        return {"name", "level", "needed_by_stage", "provider"} & self.model_fields_set


# ---------------------------------------------------------------- summary (SHP-03, SHP-03a)


class MoneyAmount(BaseModel):
    currency: str
    amount: Decimal4


class DocumentsSummary(BaseModel):
    required: int
    approved: int
    waived: int
    in_review: int
    received: int
    missing: int
    # Approved or waived, out of the required documents (0-100).
    percent_complete: int
    outstanding_mandatory: list[str]
    overdue: int
    transport_document_id: uuid.UUID | None
    transport_document_status: TransportDocumentStatus | None
    transport_document_number: str | None
    packing_list_status: PackingListStatus | None
    containers: int
    containers_with_vgm: int


class MoneySummary(BaseModel):
    # Amounts are shown to people who may see money (finance:read).
    visible: bool
    cargo_value: list[MoneyAmount]
    invoices: int
    invoiced: list[MoneyAmount]
    settled: list[MoneyAmount]
    outstanding: list[MoneyAmount]
    overdue_invoices: int
    payment_overdue: bool


class RegulatorySummary(BaseModel):
    outstanding_for_customs: list[str]
    clearance_recorded: bool
    realisation_required: bool
    realisations: int
    realisations_complete: int
    incentive_claims_open: int


class DeadlineRead(BaseModel):
    kind: DeadlineKind
    track: Track
    at: datetime
    label: str
    ref: str | None = None
    overdue: bool


class ShipmentSummary(BaseModel):
    shipment_id: uuid.UUID
    ref: str
    status: ShipmentStatus
    phase: ShipmentPhase
    phase_label: str
    tracks: ShipmentTracks
    risk_level: RiskLevel
    risk_reasons: list[RiskReasonRead]
    customer_id: uuid.UUID
    customer_name: str | None
    pol: str | None
    pod: str | None
    pol_name: str | None
    pod_name: str | None
    vessel_name: str | None
    voyage_no: str | None
    booking_number: str | None
    rollovers: int
    etd: datetime | None
    eta: datetime | None
    documents: DocumentsSummary
    money: MoneySummary
    regulatory: RegulatorySummary
    next_deadlines: list[DeadlineRead]
    open_tasks: int
    overdue_tasks: int
    version: int


# ---------------------------------------------------------------- per-buyer rules (PTY-08)


class _BuyerRuleFields(StrictModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)] | (
        None
    ) = None
    level: RequirementLevel | None = None
    needed_by_stage: RequirementStage | None = None
    provider: RuleProvider | None = None
    lead_time_days: Annotated[int, Field(ge=0, le=365)] | None = None
    originals: Copies | None = None
    copies: Copies | None = None
    legalisation: Legalisation | None = None
    wording: Notes | None = None
    labelling: Notes | None = None
    notes: Notes | None = None
    conditions: RuleConditions | None = None
    is_active: bool | None = None


class PartyDocumentRequirementCreate(_BuyerRuleFields):
    document_type_code: DocCode
    level: RequirementLevel | None = RequirementLevel.MANDATORY
    needed_by_stage: RequirementStage | None = RequirementStage.DOCS
    provider: RuleProvider | None = RuleProvider.SELLER
    is_active: bool | None = True

    @model_validator(mode="after")
    def _valid(self) -> PartyDocumentRequirementCreate:
        for name in ("level", "needed_by_stage", "provider", "is_active"):
            if getattr(self, name) is None:
                raise ValueError(f"{name} can't be empty.")
        return self


class PartyDocumentRequirementUpdate(_BuyerRuleFields):
    @model_validator(mode="after")
    def _valid(self) -> PartyDocumentRequirementUpdate:
        for name in ("level", "needed_by_stage", "provider", "is_active", "conditions"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} can't be empty.")
        return self


class PartyDocumentRequirementRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    party_id: uuid.UUID
    document_type_code: str
    document_type_name: str = ""
    name: str | None
    level: RequirementLevel
    needed_by_stage: RequirementStage
    provider: RuleProvider
    lead_time_days: int | None
    originals: int | None
    copies: int | None
    legalisation: Legalisation | None
    wording: str | None
    labelling: str | None
    notes: str | None
    conditions: dict[str, Any]
    is_active: bool
    archived_at: datetime | None
    version: int
    created_at: datetime
    updated_at: datetime


class PartyDocumentRequirementWrite(BaseModel):
    """The rule after a write, and how many of the buyer's open shipments were refreshed."""

    rule: PartyDocumentRequirementRead
    shipments_refreshed: int
