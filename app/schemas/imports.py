"""Excel/CSV imports: the column-mapping proposal, confirmation and per-row results."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.integration_constants import ImportField, ImportKind, ImportRowStatus, ImportStatus
from app.schemas.common import StrictModel

MappingSource = Literal["synonym", "values", "ai", "none"]


class ColumnProposal(BaseModel):
    column: int
    header: str
    field: ImportField | None
    confidence: float
    source: MappingSource
    ambiguous: bool
    alternatives: list[ImportField] = Field(default_factory=list)
    examples: list[str] = Field(default_factory=list)
    note: str | None = None
    # Evidence for AI-suggested mappings (hard rule 5): which model and prompt version proposed it.
    model: str | None = None
    prompt_version: str | None = None


class ImportRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: ImportKind
    status: ImportStatus
    filename: str
    row_count: int
    headers: list[str]
    proposal: list[ColumnProposal]
    mapping: dict[str, ImportField] | None
    summary: dict[str, Any]
    created_at: datetime
    completed_at: datetime | None
    # "Mapped 11 of 12 columns; 'Notify' is ambiguous"
    message: str = ""


class ColumnChoice(StrictModel):
    column: Annotated[int, Field(ge=0, le=500)]
    field: ImportField


class ConfirmMapping(StrictModel):
    columns: Annotated[list[ColumnChoice], Field(min_length=1, max_length=500)]

    @model_validator(mode="after")
    def _unique(self) -> ConfirmMapping:
        columns = [c.column for c in self.columns]
        if len(set(columns)) != len(columns):
            raise ValueError("Each column can be mapped once.")
        fields = [c.field for c in self.columns if c.field is not ImportField.IGNORE]
        if len(set(fields)) != len(fields):
            raise ValueError("Each field can come from one column only.")
        return self


class RowResult(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    row_number: int
    status: ImportRowStatus
    errors: list[str]
    entity_id: uuid.UUID | None
    duplicate_reason: str | None


class ImportResult(ImportRead):
    rows: list[RowResult]
