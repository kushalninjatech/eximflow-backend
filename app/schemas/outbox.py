"""Outbox actions on an automatic item: "this was wrong" (ADR 0210 §5.3, ADR 0459)."""

from __future__ import annotations

import uuid
from typing import Annotated

from pydantic import BaseModel, StringConstraints

from app.core.approval_constants import RejectReasonCode
from app.schemas.common import StrictModel

ReportNote = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class ReportWrongCreate(StrictModel):
    """Why an item that ran on its own was wrong. A critical code (wrong recipient, record, fact
    or language) sets its policy back to "always ask"."""

    reason_code: RejectReasonCode
    note: ReportNote | None = None


class ReportWrongRead(BaseModel):
    outbox_item_id: uuid.UUID
    approval_id: uuid.UUID
    reason_code: RejectReasonCode
    # True only when this report lowered the policy (an already lowered one stays as it is).
    demoted: bool
    # The policy the item ran under.
    policy_id: uuid.UUID | None
