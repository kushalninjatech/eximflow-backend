"""Data-residency notes per country (ADR 0230 `residency`): a pack's suggested hosting cells and
rules, and the workspace's entities next to the cell the workspace actually lives in."""

from __future__ import annotations

import uuid

from pydantic import BaseModel, Field

from app.schemas.country_pack import ResidencyRuleRead


class CountryResidencyRead(BaseModel):
    """One country pack's residency notes. A pack without residency facts has none of either."""

    country: str
    suggested_cells: list[str]
    rules: list[ResidencyRuleRead]


class EntityResidencyRead(BaseModel):
    entity_id: uuid.UUID
    country: str
    suggested_cells: list[str]
    matches_suggestion: bool = Field(
        description="True when the workspace's cell is one the pack suggests, or when the pack "
        "suggests no cells at all (nothing to warn about)."
    )
    rules: list[ResidencyRuleRead]


class WorkspaceResidencyRead(BaseModel):
    home_cell: str
    entities: list[EntityResidencyRead]
