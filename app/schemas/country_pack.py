"""Country packs as the settings screen shows them (SET-11, ADR 0105): which packs a workspace
uses and each pack's effective-dated parameters."""

from __future__ import annotations

from datetime import date
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, Field, StringConstraints

from app.schemas.common import StrictModel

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


class NamedCode(BaseModel):
    code: str
    name: str


class CountryPackDetail(CountryPackSummary):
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


class WorkspacePacksUpdate(StrictModel):
    """The destination packs to enable (the home pack is always on)."""

    codes: Annotated[list[PackCode], Field(max_length=40)]
