"""Merging a duplicate party into the survivor (PTY-09; ADR 0131)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.core.masters_constants import MergeFieldChoice
from app.schemas.common import StrictModel
from app.schemas.party import PartyRead


class MergeRequest(StrictModel):
    into_party_id: uuid.UUID
    # Profile fields to take from the duplicate (`source`) instead of the survivor; others keep
    # the survivor's value, or the duplicate's when the survivor has none.
    fields: dict[str, MergeFieldChoice] = Field(default_factory=dict)
    # Verified bank accounts of the duplicate move only when this is true: they become
    # unverified and a second person checks them again before any payment (ADR 0079).
    reverify_bank_accounts: bool = False


class MergeField(BaseModel):
    field: str
    source: Any
    target: Any
    result: Any
    taken_from: MergeFieldChoice | None
    note: str


class MergeMove(BaseModel):
    """How many rows of one kind move to the survivor."""

    table: str
    column: str
    label: str
    count: int


class MergeConflict(BaseModel):
    code: str
    message: str


class MergePreview(BaseModel):
    source: PartyRead
    target: PartyRead
    fields: list[MergeField]
    moves: list[MergeMove]
    conflicts: list[MergeConflict]
    # Verified bank accounts of the duplicate that would have to be verified again.
    bank_accounts_to_reverify: int
    # Why the merge can't run as asked (codes); empty: it can.
    blockers: list[str]


class MergeResult(BaseModel):
    merge_id: uuid.UUID
    source_party_id: uuid.UUID
    target: PartyRead
    merged_at: datetime
    moves: list[MergeMove]
    conflicts: list[MergeConflict]
