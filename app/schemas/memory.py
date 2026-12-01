"""Memory items: what the AI learned, awaiting or holding a person's confirmation (§11.2)."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from app.core.purser_constants import (
    SCOPES_WITH_ID,
    MemoryKind,
    MemoryScope,
    MemorySource,
    MemoryStatus,
)
from app.schemas.common import StrictModel
from app.schemas.pagination import Page

MemoryText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=1000)]
LaneKey = Annotated[str, StringConstraints(pattern=r"^[A-Z0-9]{2,5}-[A-Z0-9]{2,5}$")]
Confidence = Annotated[Decimal, Field(ge=0, le=1, max_digits=5, decimal_places=4)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class ProvenanceEntry(StrictModel):
    """Where a memory came from: an approval edit, a conversation, a discrepancy fix..."""

    kind: Annotated[str, StringConstraints(pattern=r"^[a-z_]{2,40}$")]
    ref: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    summary: Annotated[str, StringConstraints(min_length=1, max_length=500)]
    at: datetime | None = None


class MemoryScopeRef(StrictModel):
    scope: MemoryScope
    scope_id: uuid.UUID | None = None
    scope_key: LaneKey | None = None

    @model_validator(mode="after")
    def _shape(self) -> MemoryScopeRef:
        needs_id = self.scope in SCOPES_WITH_ID
        if needs_id != (self.scope_id is not None):
            raise ValueError("scope_id is required for party, product and user scopes only")
        if (self.scope is MemoryScope.LANE) != (self.scope_key is not None):
            raise ValueError("scope_key is required for lane scope only")
        return self


class MemoryProposal(MemoryScopeRef):
    """A memory to propose. It is never used until a person confirms it."""

    kind: MemoryKind
    text: MemoryText
    structured: dict[str, Any] = Field(default_factory=dict)
    source: MemorySource
    provenance: Annotated[list[ProvenanceEntry], Field(min_length=1, max_length=50)]
    confidence: Confidence = Decimal("0.5")
    valid_from: AwareDatetime | None = None
    valid_to: AwareDatetime | None = None
    dedupe_key: Annotated[str, StringConstraints(min_length=1, max_length=200)] | None = None


class MemoryDecision(StrictModel):
    note: Note | None = None


class MemoryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    scope: MemoryScope
    scope_id: uuid.UUID | None
    scope_key: str | None
    kind: MemoryKind
    text: str
    structured: dict[str, Any]
    status: MemoryStatus
    source: MemorySource
    provenance: list[dict[str, Any]]
    confidence: Decimal
    valid_from: datetime | None
    valid_to: datetime | None
    approval_id: uuid.UUID | None
    confirmed_at: datetime | None
    decided_at: datetime | None
    decision_note: str | None
    needs_review: bool
    conflicts_with_ids: list[uuid.UUID]
    merged_into_id: uuid.UUID | None
    version: int
    created_at: datetime
    updated_at: datetime


class MemoryPage(Page[MemoryRead]):
    pass


class ConsolidationReport(BaseModel):
    merged: int = 0
    expired: int = 0
    contradictions: int = 0
    reindexed: int = 0
