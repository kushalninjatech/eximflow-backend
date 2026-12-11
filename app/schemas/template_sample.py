"""Template from a sample (#662, ADR 0712): the request and the run."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, StringConstraints

from app.core.compose_constants import ComposeDocType
from app.schemas.common import StrictModel
from app.schemas.compose import DocumentTemplateRead, Locale, TemplateName

UnmappedReason = Literal["no_field", "key_not_allowed", "text_too_long"]


class TemplateFromSampleCreate(StrictModel):
    document_id: uuid.UUID
    document_type_code: ComposeDocType
    locale: Locale = "en"
    name: TemplateName | None = None


class UnmappedValueRead(BaseModel):
    text: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    page: int | None = None
    block_id: str | None = None
    cell: str | None = None
    reason: UnmappedReason


class AddedItemRead(BaseModel):
    """An item the draft lacked that the document's agreement check needs (ADR 0052), added with
    its default label: the designer shows it so the person can check the wording."""

    block_id: str
    kind: str
    key: str
    label: str


class TemplateSampleRunRead(BaseModel):
    id: uuid.UUID
    status: Literal["drafted", "failed"]
    document_id: uuid.UUID
    document_type_code: ComposeDocType
    locale: str
    source_mode: Literal["vision", "text"]
    template: DocumentTemplateRead | None
    unmapped: list[UnmappedValueRead]
    added_items: list[AddedItemRead]
    model: str | None
    prompt_version: str | None
    confidence: Decimal | None
    escalated: bool
    cost_usd: Decimal | None
    ai_run_id: uuid.UUID | None
    error_code: str | None
    created_at: datetime
