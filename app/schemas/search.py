"""Open a record by its number (SH-03) and search across records (SH-04)."""

from __future__ import annotations

import uuid

from pydantic import BaseModel

from app.core.subjects import SubjectType
from app.schemas.records import SubjectRefRead


class SearchHitRead(BaseModel):
    subject: SubjectRefRead
    subject_type: SubjectType
    subject_id: uuid.UUID
    matched_on: str
    matched_on_label: str
    matched_text: str
    score: float


class LookupRead(BaseModel):
    """Exact matches of a reference; usually one, more when two kinds share a number."""

    ref: str
    matches: list[SearchHitRead]


class SearchPage(BaseModel):
    items: list[SearchHitRead]
    next_cursor: str | None = None
