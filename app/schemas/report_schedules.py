"""Report schedules (RPT-15, ADR 0393).

The wire shape follows the frontend's `ReportSchedule`, `ReportScheduleCreate`,
`ReportScheduleUpdate`, `ScheduleCadence`, `ScheduleRecipient` and `ScheduleTarget`
(`lib/api/reports/types.ts`). The cadence is checked by the service (`cadence_invalid` names the
field), so a bad weekday or day of the month answers with the ticket's code rather than a generic
schema error. A recipient's `name` and `external` are the server's: they may be sent back as read
and are ignored.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.core.record_constants import ExportFormat

# Re-exported for the endpoints, which don't import models.
from app.models.report_schedule import ScheduleRunStatus as ScheduleRunStatus
from app.models.report_schedule import ScheduleStatus as ScheduleStatus
from app.schemas.common import Email, StrictModel
from app.services.report_schedule_cadence import ScheduleFrequency

MAX_RECIPIENTS = 20
MAX_SUBJECT = 200
MAX_MESSAGE = 2000

ScheduleName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]
Subject = Annotated[str, StringConstraints(strip_whitespace=True, max_length=MAX_SUBJECT)]
Message = Annotated[str, StringConstraints(max_length=MAX_MESSAGE)]


class ReportTarget(StrictModel):
    kind: Literal["report"]
    report_key: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    saved_view_id: uuid.UUID | None = None


class DashboardTarget(StrictModel):
    kind: Literal["dashboard"]
    dashboard_id: uuid.UUID


ScheduleTarget = Annotated[ReportTarget | DashboardTarget, Field(discriminator="kind")]


class ScheduleCadenceIn(StrictModel):
    """Checked by the service. `timezone` defaults to the creator's own (their profile's, else
    the workspace's)."""

    frequency: Annotated[str, StringConstraints(max_length=16)]
    weekdays: Annotated[list[int], Field(max_length=7)] | None = None
    day_of_month: int | None = None
    time: Annotated[str, StringConstraints(max_length=8)]
    timezone: Annotated[str, StringConstraints(max_length=64)] | None = None


class ScheduleCadenceRead(BaseModel):
    frequency: ScheduleFrequency
    weekdays: list[int] | None = None
    day_of_month: int | None = None
    time: str
    timezone: str


class ScheduleRecipientIn(StrictModel):
    """A member by `user_id` (their address comes from the member record, never from here), or
    an email address. An address that is an active member's counts as that member."""

    user_id: uuid.UUID | None = None
    email: Email | None = None
    # Echoed from a read; the server sets both.
    name: Annotated[str, StringConstraints(max_length=200)] | None = None
    external: bool | None = None


class ScheduleRecipientRead(BaseModel):
    user_id: uuid.UUID | None
    email: str
    name: str | None
    # Not a member of this workspace: the schedule needs a person's approval to send to it.
    external: bool


Recipients = Annotated[list[ScheduleRecipientIn], Field(min_length=1, max_length=MAX_RECIPIENTS)]


class ReportScheduleCreate(StrictModel):
    name: ScheduleName
    target: ScheduleTarget
    cadence: ScheduleCadenceIn
    format: ExportFormat
    recipients: Recipients
    subject: Subject | None = None
    message: Message | None = None
    skip_if_empty: bool = False


class ReportScheduleUpdate(StrictModel):
    """Only the fields sent change. A change to the target, format, outside recipients, subject
    or message of a schedule with outside recipients asks for a new approval."""

    name: ScheduleName | None = None
    target: ScheduleTarget | None = None
    cadence: ScheduleCadenceIn | None = None
    format: ExportFormat | None = None
    recipients: Recipients | None = None
    subject: Subject | None = None
    message: Message | None = None
    skip_if_empty: bool | None = None


class ReportScheduleRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    target: ReportTarget | DashboardTarget = Field(discriminator="kind")
    cadence: ScheduleCadenceRead
    format: ExportFormat
    recipients: list[ScheduleRecipientRead]
    subject: str | None
    message: str | None
    skip_if_empty: bool
    status: ScheduleStatus
    # The approval asked for outside recipients (status `pending_approval`, or the last decided).
    approval_id: uuid.UUID | None
    rejection_reason: str | None
    next_run_at: datetime | None
    last_run_at: datetime | None
    last_run_status: ScheduleRunStatus | None
    created_by: uuid.UUID
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None
    version: int


# --- #281 schedule runs
from app.models.report_schedule import ScheduleRunTrigger as ScheduleRunTrigger  # noqa: E402


class ScheduleRunRead(BaseModel):
    """One run of a schedule: on time (`schedule`, with its slot) or a person's "Send now"
    (`manual`). `error` is a code the frontend words (`creator_no_access`, `external_not_sent`,
    ...); a `sent` run may carry `external_not_sent` when outside recipients were left out."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    schedule_id: uuid.UUID
    ran_at: datetime
    scheduled_for: datetime | None
    status: ScheduleRunStatus
    trigger: ScheduleRunTrigger
    recipient_count: int
    row_count: int | None
    file_name: str | None
    error: str | None


# --- end #281
