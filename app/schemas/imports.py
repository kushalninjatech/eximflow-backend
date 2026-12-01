"""Excel/CSV imports: the column-mapping proposal, confirmation, rows and their fixes, templates
(ADR 0037, 0106)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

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


class ImportSummary(BaseModel):
    """Rows per status."""

    pending: int = 0
    valid: int = 0
    invalid: int = 0
    duplicate: int = 0
    created: int = 0
    skipped: int = 0


class ImportRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: ImportKind
    status: ImportStatus
    filename: str
    row_count: int
    headers: list[str]
    proposal: list[ColumnProposal]
    # {"<column index>": "<field>"} as confirmed by a person.
    mapping: dict[str, ImportField] | None
    summary: ImportSummary
    created_at: datetime
    completed_at: datetime | None
    # "Mapped 11 of 12 columns; 'Notify' is ambiguous" / "48 rows ready, 2 to fix, 0 already exist"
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


class RowError(BaseModel):
    field: ImportField | None = Field(description="The field it concerns; null for the row.")
    column: int | None = Field(
        description="The column the value came from; null when a person typed it or no column "
        "is mapped to the field."
    )
    code: str = Field(
        description="Stable code: a validator's (`contact.email_invalid`) or an "
        "import's (`required`, `party_not_found`...)."
    )
    message: str


class ImportRowRead(BaseModel):
    row_number: int = Field(description="As in the spreadsheet: the header is row 1.")
    status: ImportRowStatus
    version: int = Field(description="Send it back as `If-Match` to fix the row.")
    cells: list[str | None] = Field(description="As uploaded.")
    values: dict[ImportField, str] = Field(
        description="What is validated: the mapped cells with a person's fixes applied."
    )
    edited: list[ImportField] = Field(description="Fields whose value a person typed.")
    errors: list[RowError]
    entity_id: uuid.UUID | None = Field(
        description="The record created from this row, or the existing record it duplicates."
    )
    parent_id: uuid.UUID | None = Field(
        description="The record that one belongs to (a contact's party)."
    )
    duplicate_reason: str | None


# The longest cell an upload keeps (`app.services.imports.tabular.MAX_CELL_CHARS`).
CellText = Annotated[str, Field(max_length=2000)]


class ImportRowUpdate(StrictModel):
    """A person's values for some fields of one row; null or empty clears a field."""

    values: Annotated[dict[ImportField, CellText | None], Field(min_length=1, max_length=40)]


class ImportTemplateField(BaseModel):
    field: ImportField
    header: str
    required: bool = Field(description="A row without a value is invalid.")
    note: str
    example: str


class ImportTemplate(BaseModel):
    """An import kind's columns, as in its downloadable template."""

    kind: ImportKind
    fields: list[ImportTemplateField]
    mapping_required: list[ImportField] = Field(description="Columns the mapping must include.")
    mapping_one_of: list[list[ImportField]] = Field(
        description="Groups of columns the mapping must include at least one of."
    )
    ai_mapping: bool = Field(
        description="Whether AI column mapping covers this kind (when it is switched on)."
    )
