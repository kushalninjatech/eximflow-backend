"""LC clause review (#200): what `POST /letters-of-credit/{id}/clause-review` answers."""

from __future__ import annotations

import uuid

from pydantic import BaseModel, Field

from app.schemas.ai_suggestion import AISuggestionRead


class LCClauseReviewRead(BaseModel):
    """The findings kept, each an open AI suggestion on the LC with its verbatim quote. Findings
    whose quote was not in their clause were dropped (`dropped`). Earlier open findings of the
    review on this LC were superseded (`superseded`). The scrutiny checklist is not changed."""

    letter_of_credit_id: uuid.UUID
    ai_run_id: uuid.UUID
    clauses_reviewed: int = Field(ge=0)
    findings: list[AISuggestionRead]
    dropped: int = Field(ge=0)
    superseded: int = Field(ge=0)
