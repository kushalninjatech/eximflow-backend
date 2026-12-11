"""Applying a playbook to a shipment (TSK-04, ADR 0390): the result lists what was created and
what was skipped, and why."""

from __future__ import annotations

import uuid
from enum import StrEnum

from pydantic import BaseModel

from app.schemas.records import TaskRead


class PlaybookSkipReason(StrEnum):
    # The step's anchor date isn't known yet on this shipment; apply again once it is.
    ANCHOR_UNKNOWN = "anchor_unknown"
    # An earlier apply already made this step's task on this shipment.
    ALREADY_APPLIED = "already_applied"


class PlaybookSkippedStep(BaseModel):
    step_id: uuid.UUID
    reason: PlaybookSkipReason


class PlaybookApplyResult(BaseModel):
    created: list[TaskRead]
    skipped: list[PlaybookSkippedStep]
