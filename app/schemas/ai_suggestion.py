"""AI suggestions (#179, ADR 0080 amendment): what an AI twin proposes for one record, and a
person's decision on it. Statuses are `open | accepted | dismissed | superseded`; none means
"clear" or "final"."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, JsonValue, StringConstraints, model_validator

from app.models.ai_suggestion import AISuggestionStatus
from app.schemas.common import StrictModel
from app.schemas.pagination import Page

__all__ = [
    "AISuggestionCreate",
    "AISuggestionDismiss",
    "AISuggestionPage",
    "AISuggestionRead",
    "AISuggestionStatus",
    "EvidenceItem",
]


class EvidenceItem(StrictModel):
    """One piece of evidence (CLAUDE.md hard rule 5): what it was read from (`source_id`: a
    document, message, list entry or record id) and where in it: a verbatim `quote`, a `locator`
    (page, bounding box, field, list entry...), or both. At least one of the two is required."""

    source_type: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,39}$")] | None = None
    source_id: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
    ]
    quote: Annotated[str, StringConstraints(min_length=1, max_length=4000)] | None = None
    locator: dict[str, JsonValue] | None = None

    @model_validator(mode="after")
    def _quote_or_locator(self) -> EvidenceItem:
        if self.quote is None and not self.locator:
            raise ValueError("evidence needs a quote or a locator")
        return self


class AISuggestionCreate(StrictModel):
    """What a twin hands `AISuggestionService.create` (no route creates suggestions). The service,
    not this schema, refuses a suggestion without evidence (422 `ai_suggestion_evidence_required`)
    or with an item that isn't an `EvidenceItem` (422 `ai_suggestion_evidence_invalid`), so every
    caller gets the same named code."""

    subject_type: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,39}$")]
    subject_id: uuid.UUID
    field: Annotated[str, StringConstraints(min_length=1, max_length=120)] | None = None
    suggested_value: JsonValue
    evidence: list[dict[str, JsonValue]]
    confidence: Decimal
    ai_run_id: uuid.UUID | None = None
    job: Annotated[str, StringConstraints(min_length=1, max_length=64)]


class AISuggestionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    subject_type: str
    subject_id: uuid.UUID
    field: str | None
    suggested_value: JsonValue
    evidence: list[dict[str, JsonValue]]
    confidence: Decimal
    ai_run_id: uuid.UUID | None
    job: str
    status: AISuggestionStatus
    status_label: str
    decided_by: uuid.UUID | None
    decided_at: datetime | None
    decision_reason: str | None
    created_at: datetime


AISuggestionPage = Page[AISuggestionRead]


class AISuggestionDismiss(StrictModel):
    reason: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
        | None
    ) = None
