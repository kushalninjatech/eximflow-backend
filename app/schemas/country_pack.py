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


class ProgrammeInfo(BaseModel):
    code: str
    name: str
    declaration_fields: list[str]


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
