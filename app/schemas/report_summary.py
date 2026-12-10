"""AI highlights on a report (#107): `POST /reports/{key}/summary`. Every figure comes from code."""

from __future__ import annotations

import datetime
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, JsonValue, StringConstraints


class HighlightTone(StrEnum):
    OK = "ok"
    WARN = "warn"
    BLOCK = "block"
    NEUTRAL = "neutral"


class ReportSummaryQuery(BaseModel):
    """The same query as `GET /reports/{key}`: filters as a JSON object, grouping, sort."""

    model_config = ConfigDict(extra="forbid")

    filters: dict[str, JsonValue] = {}
    group_by: Annotated[str | None, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,31}$")] = None
    sort: Annotated[str | None, StringConstraints(pattern=r"^-?[a-z][a-z0-9_]{0,38}$")] = None


class ReportSummaryCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: ReportSummaryQuery = ReportSummaryQuery()


class ReportHighlightFigure(BaseModel):
    column: str
    # An exact decimal as a string, in the currency the text names.
    value: str


class ReportHighlight(BaseModel):
    text: str
    tone: HighlightTone
    # Rows of the report the line is built from, so the person can check it.
    row_ids: list[str]
    figure: ReportHighlightFigure | None


class ReportSummaryRead(BaseModel):
    key: str
    highlights: list[ReportHighlight]
    # A ratio from 0 to 1 set by code from what was kept, never by the model.
    confidence: float
    # Lines the model returned that code refused (unknown fact, or a number not in its fact).
    dropped: int = 0
    generated_at: datetime.datetime
