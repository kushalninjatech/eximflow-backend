"""Desk cases and turns as the API returns them (screens AI-10 "Next steps", AI-11 "Desk case")."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any

from pydantic import BaseModel, StringConstraints

from app.core.desk_constants import (
    CandidateKind,
    CandidateOutcome,
    DeskCaseStatus,
    DeskKey,
    DeskLinkRole,
    Provenance,
    SelectionReason,
    SelectionSource,
    TurnStatus,
    TurnTrigger,
)
from app.schemas.common import Decimal4, StrictModel
from app.schemas.pagination import Page


class OpenItemRead(BaseModel):
    """One line of the plan: the "Next steps" a person works from, AI on or off."""

    key: str
    title: str
    deadline: datetime | None
    depends_on: list[str]
    priority: int
    waiting_on: str | None
    provenance: Provenance
    provenance_label: str


class DeskCaseLinkRead(BaseModel):
    subject_type: str
    subject_id: uuid.UUID
    role: DeskLinkRole


class DeskCaseRead(BaseModel):
    id: uuid.UUID
    desk: DeskKey
    desk_name: str
    subject_type: str
    subject_id: uuid.UUID
    status: DeskCaseStatus
    status_label: str
    # Is the desk's AI switch on for this workspace (ADR 0080)? Off: the case is kept and
    # readable, and no turn runs.
    ai_enabled: bool
    open_items: list[OpenItemRead]
    links: list[DeskCaseLinkRead]
    next_wake_at: datetime | None
    last_turn_id: uuid.UUID | None
    last_turn_at: datetime | None
    last_turn_status: TurnStatus | None
    last_turn_status_label: str | None
    turn_count: int
    # Selector spend this calendar month against the case's monthly budget (USD).
    budget_usd_month: Decimal4
    spent_usd_month: Decimal
    paused_at: datetime | None
    paused_by: uuid.UUID | None
    pause_reason: str | None
    closed_at: datetime | None
    created_at: datetime
    updated_at: datetime
    version: int


class DeskCasePage(Page[DeskCaseRead]):
    pass


class CandidateRead(BaseModel):
    """A candidate as code built it, with everything it would do (`data`)."""

    id: str
    item_key: str
    kind: CandidateKind
    label: str
    priority: int
    trigger_provenance: Provenance
    data: dict[str, Any]


class SelectedRead(BaseModel):
    candidate_id: str
    defer_until: datetime | None
    reason_code: SelectionReason


class SelectionRead(BaseModel):
    source: SelectionSource
    selected: list[SelectedRead]
    # Shown as "why", labelled "Suggested by AI" when the selector chose. Nothing acts on it.
    note: str | None
    note_label: str | None


class TurnResultRead(BaseModel):
    candidate_id: str | None
    item_key: str
    kind: CandidateKind | None
    outcome: CandidateOutcome
    outcome_label: str
    detail: str | None
    # The approval, task or job this produced.
    ref: uuid.UUID | None


class DeskTurnRead(BaseModel):
    id: uuid.UUID
    case_id: uuid.UUID
    seq: int
    trigger: TurnTrigger
    trigger_label: str
    status: TurnStatus
    status_label: str
    status_reason: str | None
    reason_label: str | None
    snapshot_hash: str | None
    record_versions: list[dict[str, Any]]
    items: list[OpenItemRead]
    candidates: list[CandidateRead]
    selection: SelectionRead | None
    results: list[TurnResultRead]
    ai_run_id: uuid.UUID | None
    cost_usd: Decimal
    started_at: datetime
    finished_at: datetime


class DeskTurnPage(Page[DeskTurnRead]):
    pass


class DeskCasePause(StrictModel):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None = None


class DeskWakeRead(BaseModel):
    case_id: uuid.UUID
    # When the case's next turn is due (now, unless an earlier wake was already pending).
    wake_at: datetime
