"""Typed output of the import column-mapping reader (BUILD_PROMPT §13, Onboarding)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from app.core.integration_constants import ImportField


class ColumnMapping(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    column: int = Field(ge=0, le=500, description="Index of the column, as given in the input.")
    field: ImportField = Field(description="Target field, or `ignore` when none fits.")
    confidence: float = Field(ge=0, le=1)
    ambiguous: bool = Field(description="True when two or more fields fit about equally well.")
    alternatives: list[ImportField] = Field(max_length=3)
    reason: str = Field(max_length=200, description="Short reason, citing the header or values.")


class ImportColumnMapping(BaseModel):
    """Data only: a mapping proposal a person confirms. Nothing here is acted on directly."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    columns: list[ColumnMapping] = Field(max_length=100)
