"""The alerts feed (HOM-04, HOM-01, ADR 0700): one list of what needs attention, per record."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, Field, model_validator

from app.core.alert_constants import AlertKind
from app.core.money_constants import AlertSeverity
from app.schemas.common import Decimal4, StrictModel


class AlertSubject(BaseModel):
    """The record the alert is about, with its frontend path."""

    type: str
    id: uuid.UUID
    ref: str | None
    href: str


class AlertAmount(BaseModel):
    currency: str
    # None when the member can't see money.
    amount: Decimal4 | None


class AlertAction(BaseModel):
    code: Literal["open", "snooze", "assign"]
    label: str
    href: str | None = None


class AlertItem(BaseModel):
    # "{kind}:{subject_type}:{subject_id}", stable across reads.
    key: str
    kind: AlertKind
    kind_label: str
    severity: AlertSeverity
    severity_label: str
    title: str
    message: str | None
    due_on: date | None
    # Negative once the date has passed.
    days_left: int | None
    subject: AlertSubject
    amount: AlertAmount | None
    assignee_user_id: uuid.UUID | None
    assignee_name: str | None
    snoozed_until: datetime | None
    # Always "open"; "snooze" and "assign" only with the source's write permission.
    actions: list[AlertAction]


class AlertCounts(BaseModel):
    total: int
    critical: int
    warning: int
    info: int
    assigned_to_me: int
    snoozed: int


class AlertPage(BaseModel):
    items: list[AlertItem]
    next_cursor: str | None
    # Ignore the cursor and the limit; honour the filters.
    counts: AlertCounts


class AlertSnoozeRequest(StrictModel):
    until: AwareDatetime | None = None
    days: Annotated[int, Field(ge=1, le=90)] | None = None

    @model_validator(mode="after")
    def _one(self) -> Self:
        if (self.until is None) == (self.days is None):
            raise ValueError("Give either `until` or `days`.")
        return self


class AlertAssignRequest(StrictModel):
    assignee_user_id: uuid.UUID | None
