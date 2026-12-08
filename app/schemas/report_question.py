"""A question answered as a report (ADR 0456, #99): the report query that answers it, never data."""

from __future__ import annotations

import uuid
from typing import Annotated

from pydantic import BaseModel, ConfigDict, JsonValue, StringConstraints

from app.core.ai_assist_constants import ReportQuestionStatus
from app.core.report_constants import ReportKey

QUESTION_MIN = 3
QUESTION_MAX = 500


class ReportAskCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=QUESTION_MIN, max_length=QUESTION_MAX),
    ]


class ReportAskQuery(BaseModel):
    # Canonical: `ReportRequest.filters_json()` of the filters that were kept.
    filters: dict[str, JsonValue]
    group_by: str | None
    # "-column" for descending; None when the model gave none (no default is filled in).
    sort: str | None


class ReportAskAlternative(BaseModel):
    report_key: ReportKey
    title: str
    explanation: str


class ReportAskDropped(BaseModel):
    # A filter key, or "group_by" / "sort".
    key: str
    # not_offered | duplicate | invalid_filter | unknown_filter | unknown_group | unknown_sort
    # | not_a_number_filter
    reason: str


class ReportAskRead(BaseModel):
    id: uuid.UUID
    question: str
    status: ReportQuestionStatus
    report_key: ReportKey | None
    title: str | None
    query: ReportAskQuery
    explanation: str
    # A ratio from 0 to 1 set by the validator, never by the model.
    confidence: float
    alternatives: list[ReportAskAlternative]
    dropped: list[ReportAskDropped]
