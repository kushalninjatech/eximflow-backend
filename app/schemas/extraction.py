"""Document reading runs, field signals, auto-accept thresholds and the document check workflow."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints

from app.core.document_constants import EvidenceSource, FieldStatus
from app.core.extraction_constants import (
    ExtractionStatus,
    ExtractionTrigger,
    ReviewReason,
    SecondOpinion,
    TextMode,
    ThresholdMethod,
    TypeMethod,
)
from app.schemas.check import CheckRunRead
from app.schemas.common import StrictModel

FieldKeyStr = Annotated[
    str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)*$", max_length=80)
]
Probability = Annotated[Decimal, Field(ge=0, le=1, max_digits=5, decimal_places=4)]
Threshold = Annotated[Decimal, Field(ge=Decimal("0.5"), le=1, max_digits=5, decimal_places=4)]

# ---------------------------------------------------------------- extraction runs


class FieldSignalsRead(BaseModel):
    """One value the AI read and every signal that decided whether it auto-accepts."""

    key: str
    row: int | None
    value: str | None
    quote: str | None
    page: int
    model: str
    provider: str | None
    prompt_version: str
    ai_run_id: uuid.UUID | None
    model_confidence: float
    evidence_source: EvidenceSource
    evidence_page: int | None
    evidence_found: bool
    evidence_aligned: bool
    evidence_quality: float
    normalized: JsonValue
    validator_passed: bool | None
    validator_issues: list[str]
    second_opinion: SecondOpinion | None
    score: float | None
    threshold: float | None
    status: FieldStatus | None
    review_reasons: list[ReviewReason]


class ExtractionRunRead(BaseModel):
    id: uuid.UUID
    document_id: uuid.UUID
    status: ExtractionStatus
    trigger: ExtractionTrigger
    document_type_code: str | None
    type_method: TypeMethod | None
    type_confidence: float | None
    detected_type: str | None = None
    type_conflict: bool = False
    text_mode: TextMode | None
    current_step: str | None
    fields_written: int
    auto_accepted: int
    needs_review: int
    instructions_detected: bool = False
    dropped_keys: list[str] = Field(default_factory=list)
    cost_usd: Decimal
    ai_run_ids: list[uuid.UUID]
    attempts: int
    reason: str | None
    error: str | None
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime
    fields: list[FieldSignalsRead] = Field(default_factory=list)


# ---------------------------------------------------------------- thresholds


class ThresholdRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    field_key: str
    threshold: Decimal
    method: ThresholdMethod
    calibrated_precision: Decimal | None
    coverage: Decimal | None
    support: int | None
    calibrated_at: datetime | None
    note: str | None
    version: int
    updated_at: datetime


class ThresholdSet(StrictModel):
    threshold: Threshold
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] | None = None


class LabelledScore(StrictModel):
    score: Annotated[float, Field(ge=0, le=1)]
    correct: bool


class CalibrationRequest(StrictModel):
    """Scored, labelled examples per field type (from evals or reviewed fields). A threshold is
    stored only where the accepted set reaches `target_precision` with `min_support` examples."""

    examples: Annotated[
        dict[FieldKeyStr, Annotated[list[LabelledScore], Field(min_length=1, max_length=100_000)]],
        Field(min_length=1, max_length=200),
    ]
    target_precision: Annotated[float, Field(ge=0.9, le=1)] = 0.995
    min_support: Annotated[int, Field(ge=10, le=100_000)] = 50


class CalibrationResult(BaseModel):
    applied: list[ThresholdRead]
    # field key -> why no threshold was stored (that field type keeps needing review)
    skipped: dict[str, str]


# ---------------------------------------------------------------- document check workflow


class DiscrepancyAIReviewRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    discrepancy_id: uuid.UUID
    check_run_id: uuid.UUID
    kind: str
    equivalent: bool
    confidence: Decimal
    explanation: str
    model: str
    prompt_version: str
    ai_run_id: uuid.UUID
    created_at: datetime


class CorrectionDraftRead(BaseModel):
    source: str
    document_id: uuid.UUID | None
    discrepancy_ids: list[uuid.UUID]
    approval_id: uuid.UUID | None
    route: str | None
    skipped: str | None
    skipped_reason: str | None = None


class CheckWorkflowRead(BaseModel):
    shipment_id: uuid.UUID
    check_run: CheckRunRead
    ai_reviews: list[DiscrepancyAIReviewRead]
    corrections: list[CorrectionDraftRead]
    ai_run_ids: list[uuid.UUID]
    cost_usd: Decimal
