"""Template candidates of an onboarding import (IMX-05, ADR 0724, #692)."""

from __future__ import annotations

import uuid

from pydantic import BaseModel


class TemplateCandidateRead(BaseModel):
    """One kind of document the customer issues again and again, with the file to hand to
    template from a sample."""

    doc_type: str
    files: int
    sample_file_id: uuid.UUID
    filename: str
    page_count: int


class TemplateCandidates(BaseModel):
    items: list[TemplateCandidateRead]
