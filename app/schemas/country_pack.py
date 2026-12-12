"""Country packs as the settings screen shows them (SET-11, ADR 0105): which packs a workspace
uses and each pack's effective-dated parameters, plus the pack framework v2 facts with their
provenance (ADR 0230)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, Field, StringConstraints

from app.core.constants import TradeDirection
from app.packs.facts import (
    DayCount,
    DeadlineEvent,
    Destination,
    FactStatus,
    FilingParty,
    HolidaySource,
    StartEvent,
    TaxEffect,
    TransportMode,
    TreatmentKind,
    ValueBasis,
    Weekday,
)
from app.schemas.common import Decimal4, StrictModel

PackCode = Annotated[
    str,
    BeforeValidator(lambda v: v.strip().upper() if isinstance(v, str) else v),
    StringConstraints(pattern=r"^[A-Z]{2}$"),
]


class CapabilityRead(BaseModel):
    """How deep the pack goes for one capability (ADR 0127), computed from its data."""

    key: str  # tax_ids, tariff, customs, incentives, realisation, registrations, ...
    label: str
    depth: str  # deep / standard / basic / none
    depth_label: str
    basis: str  # why, from the pack's data


# --- #21 pack tiers
from app.packs.coverage import Tier, TierRow  # noqa: E402


class TierRowRead(BaseModel):
    """One row of the pack's tier (ADR 0300): its depth, why, and what Deep still needs."""

    row: TierRow
    depth: str  # deep / standard / basic
    basis: str  # why, from the pack's data
    missing: str | None  # what Deep still needs, in words; None when the row is Deep


# --- end #21


class CountryPackSummary(BaseModel):
    code: str
    name: str
    default_currency: str
    # The workspace's own country: always on, decides realisation and incentives.
    home: bool
    enabled: bool
    realises_proceeds: bool
    incentive_programmes: int
    parameters: int
    capabilities: list[CapabilityRead]
    # --- #21 pack tiers (ADR 0300): the overall tier and how many of its facts are verified.
    tier: Tier
    tier_label: str
    facts_verified: int
    facts_to_verify: int
    # --- end #21


class CountryPackList(BaseModel):
    home: str
    enabled: list[str]
    items: list[CountryPackSummary]


class ParameterRead(BaseModel):
    key: str
    label: str
    value: str
    unit: str | None
    effective_from: date | None
    effective_to: date | None
    applies_to: str | None
    # In force today (the workspace's date).
    current: bool
    sources: list[str]
    # What still needs a primary source before relying on it.
    verify: str | None


class StageInfo(BaseModel):
    code: str
    name: str
    recorded_by: str
    reference_label: str | None


class CertificateInfo(BaseModel):
    name: str
    completes_stage: str
    sources: list[str]
    notes: list[str]


class RealisationInfo(BaseModel):
    name: str
    stages: list[StageInfo]
    filing_name: str | None
    default_months: int | None
    certificate: CertificateInfo | None
    notes: list[str]
    # --- #283 realisation requests: the kinds the pack allows, filled from the pack (ADR 0375).
    requests: list[RealisationRequestRuleInfo] = Field(default_factory=list)
    # --- end #283


class PurposeInfo(BaseModel):
    code: str
    name: str
    certificate_eligible: bool


class RemittanceInfo(BaseModel):
    name: str
    short_name: str
    reference_label: str
    bank_code_label: str
    branch_code_label: str
    purpose_codes: list[PurposeInfo]
    sources: list[str]
    notes: list[str]


class ClaimWindowInfo(BaseModel):
    anchor: str  # export_date / exit_date / import_date
    months: int
    days: int
    # "MM-DD" of the year after the anchor, instead of a period (China: 04-30).
    next_year_by: str | None
    basis: str
    effective_from: date | None
    effective_to: date | None
    current: bool
    # A claim not filed by the deadline is lost; the tracker blocks it once the date has passed.
    lapses: bool
    verified: bool
    verify: str | None
    sources: list[str]


class ClaimTypeInfo(BaseModel):
    code: str
    name: str
    basis: str
    records: list[str]
    windows: list[ClaimWindowInfo]
    notes: list[str]


class ClaimStepInfo(BaseModel):
    name: str
    by: str
    detail: str


class ReliefInfo(BaseModel):
    authorisation_label: str
    authorisation_fact: str
    debit: str
    discharge: str
    closing: str
    sources: list[str]


class ProgrammeInfo(BaseModel):
    code: str
    name: str
    declaration_fields: list[str]
    # incentive / refund / drawback / relief (ADR 0126).
    kind: str
    direction: str
    effective_from: date | None
    effective_to: date | None
    # Covers declarations dated today (the workspace's date).
    in_force: bool
    windows: list[ClaimWindowInfo]
    claim_types: list[ClaimTypeInfo]
    steps: list[ClaimStepInfo]
    records: list[str]
    relief: ReliefInfo | None
    notes: list[str]
    sources: list[str]
    # False while its dates or process await a primary source; `verify` says what to check.
    verified: bool
    verify: str | None
    scrip: ScripTermsInfo | None = None  # --- #315 scrips (ADR 0377)


class NamedCode(BaseModel):
    code: str
    name: str


# ---------------------------------------------------------------------------------------------
# Pack framework v2 facts (ADR 0230). Every fact says where it comes from and whether it has been
# read on a primary source; "to_verify" facts are shown with what still needs checking.


class FactRead(BaseModel):
    status: FactStatus
    sources: list[str]
    # What still needs a primary source (to_verify facts only).
    verify: str | None
    effective_from: date | None
    effective_to: date | None
    # In force today (the workspace's date).
    current: bool
    # EU pack: the member state the fact applies to (None: the whole union).
    member_state: str | None


class DeadlineRead(BaseModel):
    start: StartEvent
    days: int | None
    months: int | None
    day_count: DayCount
    end_of_month: bool
    # The deadline is this day of the month the period ends in (None: no fixed day).
    day_of_month: int | None
    rule: str


class EvidenceRead(FactRead):
    documents: list[str]
    # Alternatives: every code of at least one of these sets is needed too (empty: no choice).
    any_of: list[list[str]] = []
    deadline: DeadlineRead | None
    consequence: str | None


class TaxTreatmentRead(FactRead):
    code: str
    name: str
    kind: TreatmentKind
    effect: TaxEffect | None
    direction: TradeDirection
    destinations: list[Destination]
    buyer_registered: bool | None
    applies_when: str
    legal_basis: str
    legend: str | None
    legend_required: bool
    # The statute's own wording, printed exactly (else EximFlow's wording citing the provision).
    legend_verbatim: bool
    required_registrations: list[str]
    buyer_ids: list[str]
    invoice_fields: list[str]
    e_invoice: str | None
    evidence: EvidenceRead | None
    notes: list[str]


class EInvoicePhaseRead(BaseModel):
    starts: date
    scope: str
    threshold: Decimal4 | None
    currency: str | None


class EInvoiceSchemeRead(FactRead):
    code: str
    name: str
    issued_through: str
    destinations: list[Destination]
    covers_exports: bool
    reference_label: str | None
    reference_pattern: str | None
    phases: list[EInvoicePhaseRead]
    issue_deadline: DeadlineRead | None
    foreign_buyer_id: str | None
    self_billed_imports: bool
    foreign_supplier_id: str | None
    notes: list[str]


class RetentionRuleRead(FactRead):
    code: str
    name: str
    years: int
    start: StartEvent
    legal_basis: str
    document_types: list[str]
    direction: TradeDirection | None
    notes: list[str]


class ImportLevyRead(FactRead):
    code: str
    name: str
    # Components summed into the base: "VALUE" (the customs value) or earlier levies' codes.
    base: list[str]
    # Percentage of the base; None: the tariff line's rate.
    rate: Decimal | None
    recoverable: bool | None
    # Percent of the customs value added to this levy's base only (never a duty line or landed
    # cost); None: no uplift.
    base_uplift: Decimal | None
    # ISO alpha-2 origins whose goods get no uplift.
    uplift_exempt_origins: list[str]
    # "origin": the origin alone exempts; "origin_and_export": origin and export country both.
    uplift_exempt_when: str


class CustomsValueRead(FactRead):
    basis: ValueBasis
    description: str
    legal_basis: str
    levies: list[ImportLevyRead]
    specific_duty_basis: str | None
    notes: list[str]


class FilingDeadlineRead(BaseModel):
    mode: TransportMode
    variant: str
    condition: str | None
    event: DeadlineEvent
    hours_before: int | None
    end_of_day_offset: int | None
    origins: list[str]
    rule: str


class AdvanceFilingRead(FactRead):
    code: str
    name: str
    direction: TradeDirection
    filed_by: list[FilingParty]
    system: str | None
    applies_to: str | None
    deadlines: list[FilingDeadlineRead]
    notes: list[str]


class CalendarRead(FactRead):
    weekend: list[Weekday]
    holiday_source: HolidaySource
    holiday_country: str | None
    holiday_subdivision: str | None
    notes: list[str]


class ResidencyRuleRead(FactRead):
    code: str
    summary: str
    legal_basis: str
    records_in_country: bool
    authorisation: str | None
    tenant_duty: str | None


class ResidencyRead(BaseModel):
    suggested_cells: list[str]
    rules: list[ResidencyRuleRead]


class DocumentLanguageRead(FactRead):
    document: str
    languages: list[str]
    rule: str
    conclusive: str | None
    translations_allowed: bool


class NumberingRuleRead(FactRead):
    document: str
    rule: str
    pattern: str | None
    max_length: int | None
    example: str | None


# --- #109 export-control contracts
class ExportControlRegimeRead(FactRead):
    """A control list products are classified against (ADR 0284)."""

    code: str
    name: str
    authority: str
    list_name: str
    list_version: str
    # The shape of a listed code, applied from the start of the code (Python `re.match`).
    code_pattern: str
    # The regime's own "not on the list" code (EAR99); None where it has none.
    not_listed_code: str | None
    # Open or general licences usable as a licence (UK OGELs, India's GAET).
    general_licences: list[str]
    # Code of the export-control treatment whose legend controlled shipments print (US DCS).
    legend_treatment: str | None
    notes: list[str]


# --- end #109


class PackFactsRead(BaseModel):
    """The nine v2 fields; an empty list means the pack states nothing yet."""

    tax_treatments: list[TaxTreatmentRead]
    e_invoice: list[EInvoiceSchemeRead]
    retention: list[RetentionRuleRead]
    customs_value: list[CustomsValueRead]
    advance_filings: list[AdvanceFilingRead]
    calendar: list[CalendarRead]
    residency: ResidencyRead | None
    document_languages: list[DocumentLanguageRead]
    numbering: list[NumberingRuleRead]
    export_control_regimes: list[ExportControlRegimeRead]  # --- #109 (ADR 0284)


# --- #283 realisation requests
from pydantic import model_validator  # noqa: E402

# --- end #283


class CountryPackDetail(PackFactsRead, CountryPackSummary):
    fiscal_year_start_month: int
    tariff: str
    tax_ids: list[NamedCode]
    declarations: list[NamedCode]
    registrations: list[NamedCode]
    customs_systems: list[str]
    programmes: list[ProgrammeInfo]
    realisation: RealisationInfo | None
    remittance: RemittanceInfo | None
    parameters_list: list[ParameterRead]
    notes: list[str]
    sources: list[str]
    tier_rows: list[TierRowRead]  # --- #21 pack tiers

    # --- #283 realisation requests
    @model_validator(mode="after")
    def _fill_request_rules(self) -> CountryPackDetail:
        if self.realisation is not None and not self.realisation.requests:
            self.realisation.requests = request_rules_info(self.code)
        return self

    # --- end #283


class WorkspacePacksUpdate(StrictModel):
    """The destination packs to enable (the home pack is always on)."""

    codes: Annotated[list[PackCode], Field(max_length=40)]


# --- #315 scrips (ADR 0377)
class ScripTermsInfo(BaseModel):
    """How a programme's duty-credit scrips live, when it pays in scrips."""

    validity_months: int
    # What the validity counts from ("creation": the day the scrip is created).
    validity_from: str
    transferable: bool
    sources: list[str]
    verified: bool
    verify: str | None


ProgrammeInfo.model_rebuild()
# CountryPackDetail is rebuilt at the end of the module, once every forward reference
# (RealisationRequestRuleInfo, #283) exists.


# --- #283 realisation requests
from app.packs.base import RealisationRequestRule, RequestLimit  # noqa: E402
from app.packs.registry import get_pack  # noqa: E402


class RequestLimitInfo(BaseModel):
    """A limit the regulator publishes for a request kind; advisory (ADR 0375)."""

    key: str
    label: str
    measure: str
    value: str
    unit: str
    currency: str | None
    effective_from: date | None
    effective_to: date | None
    sources: list[str]
    accessed_on: date | None
    verified: bool
    verify: str | None


class RealisationRequestRuleInfo(BaseModel):
    """What the pack allows for one kind of realisation request (extension, write-off,
    reduction): who decides, its limits, the documents and the sources."""

    kind: str
    authority: str
    limits: list[RequestLimitInfo]
    required_documents: list[str]
    letter_template: str | None
    notes: list[str]
    sources: list[str]
    accessed_on: date | None
    verified: bool
    verify: str | None


def _limit_info(limit: RequestLimit) -> RequestLimitInfo:
    return RequestLimitInfo(
        key=limit.key,
        label=limit.label,
        measure=limit.measure.value,
        value=format(limit.value, "f"),
        unit=limit.unit,
        currency=limit.currency,
        effective_from=limit.effective_from,
        effective_to=limit.effective_to,
        sources=list(limit.sources),
        accessed_on=limit.accessed_on,
        verified=limit.verified,
        verify=limit.verify,
    )


def request_rule_info(rule: RealisationRequestRule) -> RealisationRequestRuleInfo:
    return RealisationRequestRuleInfo(
        kind=rule.kind.value,
        authority=rule.authority,
        limits=[_limit_info(limit) for limit in rule.limits],
        required_documents=list(rule.required_documents),
        letter_template=rule.letter_template,
        notes=list(rule.notes),
        sources=list(rule.sources),
        accessed_on=rule.accessed_on,
        verified=rule.verified,
        verify=rule.verify,
    )


def request_rules_info(code: str) -> list[RealisationRequestRuleInfo]:
    """The request rules of the pack's realisation scheme, as `GET /country-packs/{code}` shows
    them."""
    scheme = get_pack(code).realisation
    return [request_rule_info(r) for r in scheme.requests] if scheme is not None else []


RealisationInfo.model_rebuild()
CountryPackDetail.model_rebuild()
# --- end #283
