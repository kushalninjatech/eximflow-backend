"""Onboarding import read models and inputs (ADR 0724). The routes (#682, #690) return these."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, StringConstraints

from app.core.onboarding_constants import (
    FileReason,
    FileStatus,
    OnboardingImportStatus,
    ProposalKind,
    ProposalSource,
    ProposalStatus,
    SourceKind,
)
from app.schemas.common import Decimal4, StrictModel


class OnboardingImportCreate(StrictModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)] | (
        None
    ) = None


class FileCounts(BaseModel):
    queued: int
    reading: int
    read: int
    needs_manual: int
    failed: int
    total: int


class ProposalCounts(BaseModel):
    proposed: int
    created: int
    linked: int
    rejected: int


class AIReading(BaseModel):
    enabled: bool
    # The `FeatureReason` value of `onboarding_import`.
    reason: str


class OnboardingImportRead(BaseModel):
    id: uuid.UUID
    name: str | None
    status: OnboardingImportStatus
    # Any file queued or reading.
    reading: bool
    files: FileCounts
    proposals: ProposalCounts
    proposals_by_kind: dict[ProposalKind, ProposalCounts]
    home_country: str
    budget_usd: Decimal4
    cost_usd: Decimal4
    ai: AIReading
    summary: dict[str, Any]
    created_at: datetime
    created_by: uuid.UUID | None
    closed_at: datetime | None
    last_consolidated_at: datetime | None
    version: int


class OnboardingFileRead(BaseModel):
    id: uuid.UUID
    onboarding_import_id: uuid.UUID
    filename: str
    mime_type: str
    size_bytes: int
    source_kind: SourceKind
    status: FileStatus
    reason: FileReason | None
    # `copy.ONBOARDING_IMPORT["file_reason.<reason>"]` when a reason is set.
    message: str | None
    doc_type: str | None
    facts: dict[str, str]
    page_count: int | None
    proposals_count: int
    import_id: uuid.UUID | None
    cost_usd: Decimal4
    created_at: datetime
    read_at: datetime | None


class OnboardingImportEvidenceRead(BaseModel):
    file_id: uuid.UUID | None
    filename: str | None
    page: int | None
    field: str
    quote: str


class FieldIssue(BaseModel):
    field: str | None
    code: str
    message: str


class RecordRef(BaseModel):
    type: str
    id: uuid.UUID
    label: str | None = None


class OnboardingProposalRead(BaseModel):
    id: uuid.UUID
    onboarding_import_id: uuid.UUID
    kind: ProposalKind
    status: ProposalStatus
    source: ProposalSource
    # Values with edits applied; bank fields masked without `bank:reveal`.
    values: dict[str, str]
    edited_fields: list[str]
    confidence: float | None
    field_confidence: dict[str, float]
    # Bank quotes masked without `bank:reveal`.
    evidence: list[OnboardingImportEvidenceRead]
    occurrences: int
    errors: list[FieldIssue]
    warnings: list[FieldIssue]
    duplicate_of: RecordRef | None
    duplicate_reason: str | None
    created_record: RecordRef | None
    decided_by: uuid.UUID | None
    decided_at: datetime | None
    version: int
    updated_at: datetime
