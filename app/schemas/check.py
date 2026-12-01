"""Document checks: check rules, check runs and discrepancies."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.rules_constants import (
    CheckOperator,
    CheckRunTrigger,
    DiscrepancyStatus,
    RuleOrigin,
    Severity,
)
from app.rules.checks.model import EvidenceSource, FieldMatrix, ParamValue, SourceKey
from app.schemas.common import StrictModel


class CheckRunRequest(StrictModel):
    shipment_id: uuid.UUID
    # {field_key: {source: value | {value, document_id, evidence_ref}}}; sources are MASTER,
    # BOOKING, LC, PRESENTATION or a document type code (CI, BL_DRAFT), optionally "#n".
    fields: Annotated[FieldMatrix, Field(max_length=500)]
    documents: Annotated[list[SourceKey], Field(max_length=100)] = Field(default_factory=list)
    lc_id: uuid.UUID | None = None
    # The date LC deadlines are measured against. Defaults to today (UTC).
    as_of: date | None = None
    trigger: CheckRunTrigger = CheckRunTrigger.MANUAL


class DiscrepancyRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    shipment_id: uuid.UUID
    check_run_id: uuid.UUID
    last_check_run_id: uuid.UUID
    check_rule_id: uuid.UUID | None
    rule_key: str
    rule_name: str
    field_key: str
    operator: CheckOperator
    severity: Severity
    reference: str | None
    subject_source: str | None
    subject_document_id: uuid.UUID | None = None
    sources: list[EvidenceSource]
    explanation: str
    suggested_fix: str | None
    fingerprint: str
    status: DiscrepancyStatus
    resolved_by: uuid.UUID | None
    resolved_at: datetime | None
    resolution_note: str | None
    created_at: datetime
    updated_at: datetime


class CheckRunRead(BaseModel):
    id: uuid.UUID
    shipment_id: uuid.UUID
    lc_id: uuid.UUID | None
    trigger: CheckRunTrigger
    as_of: date
    started_at: datetime
    finished_at: datetime
    rules_source: Literal["tenant", "starter"]
    rules_evaluated: int
    blocking_count: int
    warning_count: int
    info_count: int
    # Every discrepancy this run found (new, still open, or previously accepted/dismissed).
    discrepancies: list[DiscrepancyRead]
    # Open discrepancies this run no longer finds: now `fixed`.
    fixed_discrepancy_ids: list[uuid.UUID] = Field(default_factory=list)


class DiscrepancyDecision(StrictModel):
    note: Annotated[str, Field(max_length=2000)] | None = None


class CheckRuleRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    rule_key: str
    name: str
    field_key: str
    sources: list[str]
    operator: CheckOperator
    params: dict[str, ParamValue]
    only_when_lc: bool
    severity: Severity
    reference: str | None
    is_active: bool
    origin: RuleOrigin
    version: int


class CheckRuleUpdate(StrictModel):
    is_active: bool | None = None
    severity: Severity | None = None
