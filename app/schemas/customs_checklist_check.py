"""The broker's checklist compared field by field with our records (#647, ADR 0720; CUS-03)."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.core.customs_constants import (
    ChecklistStatus,
    CheckResult,
    FindingDecision,
    RoundStatus,
)
from app.schemas.common import StrictModel
from app.schemas.customs import CorrectionRead, Note


class ChecklistFindingRead(BaseModel):
    """One field or item line. `checklist_value` is the broker's text as read: data, shown as is."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    field_key: str
    label: str
    row_ref: str | None
    result: CheckResult
    rule: str
    checklist_value: str | None
    our_value: str | None
    our_source: str | None
    document_field_id: uuid.UUID | None
    # A person confirmed or typed the checklist's value (else it is as read, unreviewed).
    checklist_confirmed: bool
    round_status: RoundStatus | None
    decision: FindingDecision | None
    decision_note: str | None
    decided_by: uuid.UUID | None
    decided_at: datetime | None
    version: int


class ChecklistComparisonSummary(BaseModel):
    match: int = 0
    blocking: int = 0
    check: int = 0
    not_read: int = 0
    no_reference: int = 0
    # Blocking findings nobody settled: undecided, or asked of the broker (approval waits).
    open_blocking: int = 0
    fixed: int = 0
    still_open: int = 0
    changed_unasked: int = 0


class ChecklistComparisonRead(BaseModel):
    checklist_id: uuid.UUID
    version_no: int
    document_id: uuid.UUID
    status: ChecklistStatus
    compared_at: datetime | None
    previous_version_no: int | None
    summary: ChecklistComparisonSummary
    findings: list[ChecklistFindingRead]
    # One per finding asked of the broker, ready to send as `corrections` with a return.
    suggested_corrections: list[CorrectionRead]


class FindingDecisionIn(StrictModel):
    decision: FindingDecision
    note: Note | None = None
