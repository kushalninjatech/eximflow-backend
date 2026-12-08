"""Desk cases and turns as the API returns them (screens AI-10 "Next steps", AI-11 "Desk case")."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, StringConstraints

from app.core.desk_constants import (
    CandidateKind,
    CandidateOutcome,
    DeskCaseStatus,
    DeskKey,
    DeskLinkRole,
    OpenItemState,
    Provenance,
    SelectionReason,
    SelectionSource,
    TurnStatus,
    TurnTrigger,
)
from app.schemas.automation import MeasuredRate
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


class DeskNextActionRead(BaseModel):
    candidate_id: str
    kind: CandidateKind
    label: str


class DeskPlanItemRead(OpenItemRead):
    """A plan step on a case, with what is happening to it now (derived at read time)."""

    state: OpenItemState
    state_label: str
    # The newest approval / task the desk created for this item (any status).
    approval_id: uuid.UUID | None
    task_id: uuid.UUID | None
    # Set only when state is `scheduled`.
    scheduled_for: datetime | None
    # Set only on `done_items`.
    done_at: datetime | None
    # Null on done items and on items with no candidate.
    next_action: DeskNextActionRead | None
    # True when the desk created an approval or task for this item.
    proposed_by_desk: bool
    # The member who decided the item's approval (null: no approval, undecided, decided by a
    # policy, or no longer a member).
    decided_by_name: str | None


class DeskCaseLinkRead(BaseModel):
    subject_type: str
    subject_id: uuid.UUID
    role: DeskLinkRole
    # The record's reference and title (null when the caller can't read its kind, the kind is
    # unknown or the record isn't found).
    ref: str | None
    label: str | None


class DeskCaseRead(BaseModel):
    id: uuid.UUID
    desk: DeskKey
    desk_name: str
    subject_type: str
    subject_id: uuid.UUID
    # The record's reference ("EXP-0418") and registry title (null for shipments today).
    subject_ref: str | None
    subject_label: str | None
    status: DeskCaseStatus
    status_label: str
    # Is the desk's AI switch on for this workspace (ADR 0080)? Off: the case is kept and
    # readable, and no turn runs.
    ai_enabled: bool
    open_items: list[DeskPlanItemRead]
    # The steps the desk has finished: state always `done`, newest `done_at` first.
    done_items: list[DeskPlanItemRead]
    links: list[DeskCaseLinkRead]
    next_wake_at: datetime | None
    last_turn_id: uuid.UUID | None
    last_turn_at: datetime | None
    last_turn_status: TurnStatus | None
    last_turn_status_label: str | None
    turn_count: int
    # Turns that ran (status other than `skipped`) since 00:00 UTC, against the daily cap.
    turns_today: int
    turns_per_day: int
    # Selector spend this calendar month against the case's monthly budget (USD).
    budget_usd_month: Decimal4
    spent_usd_month: Decimal
    paused_at: datetime | None
    paused_by: uuid.UUID | None
    # The pauser's name while they are an active member of this workspace.
    paused_by_name: str | None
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


class TurnSelectionRead(BaseModel):
    """What a turn chose for one item and what happened, flat (the case screen's turn log)."""

    candidate_id: str
    item_key: str
    kind: CandidateKind
    # The candidate's label.
    label: str
    reason_code: SelectionReason
    defer_until: datetime | None
    # The result with this candidate id; null if none.
    outcome: CandidateOutcome | None
    outcome_label: str | None
    # The result's ref when the kind is `propose_approval` / `ask_person`.
    approval_id: uuid.UUID | None
    task_id: uuid.UUID | None


class DeskTurnRead(BaseModel):
    id: uuid.UUID
    case_id: uuid.UUID
    desk: DeskKey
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
    items_count: int
    # True when the selector model chose (`selection.source == "model"`).
    used_model: bool
    # `selection.selected` in stored order; ids not among the turn's candidates are skipped.
    selections: list[TurnSelectionRead]


class DeskTurnPage(Page[DeskTurnRead]):
    pass


class DeskCasePause(StrictModel):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None = None


class DeskWakeRead(BaseModel):
    case_id: uuid.UUID
    # When the case's next turn is due (now, unless an earlier wake was already pending).
    wake_at: datetime


# --- #67 desks overview and next steps


class DeskSummaryRead(BaseModel):
    """One desk on the overview: its mode, its cases by bucket, spend and accuracy."""

    key: DeskKey
    name: str
    # The AI switch that governs the desk.
    feature_key: str
    # False until the desk is built: it reads as off whatever its switch says.
    available: bool
    mode: Literal["off", "shadow", "on"]
    mode_label: str
    # Active cases; they split into waiting_for_you + scheduled + in_progress.
    open_cases: int
    paused_cases: int
    waiting_for_you: int
    scheduled: int
    in_progress: int
    # Cases closed in the last 7 days.
    done_7d: int
    cases_over_budget: int
    spent_usd_month: Decimal
    last_turn_at: datetime | None
    # Share of people's decisions on the desk's approvals that approved as-is (last 90 days).
    accuracy: MeasuredRate | None
    jobs: list[str]
    action_types: list[str]


class NextStepItemRead(DeskPlanItemRead):
    desk: DeskKey
    desk_name: str


class NextStepsRead(BaseModel):
    """The desks' open items on one record, computed from its facts: no model is called."""

    subject_type: str
    subject_id: uuid.UUID
    items: list[NextStepItemRead]
    # True when a desk's AI is planning this record now (an active case, its switch on).
    ai_planning: bool
    generated_at: datetime
