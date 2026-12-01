"""Typed proposals: the only way anything asks for a shipment to change (ADR 0002, ADR 0021).

API endpoints, timers and (later) AI workflows build one of these and hand it to
`ShipmentCoordinator.apply`. Nothing else writes shipment tables.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field

from app.core.shipment_constants import CutoffKind, ShipmentStage, TaskSource
from app.schemas.common import StrictModel
from app.schemas.shipment import (
    BookingConfirm,
    BookingCreate,
    BookingUpdate,
    ContainerContentCreate,
    ContainerCreate,
    ContainerUpdate,
    MilestoneRecord,
    ShipmentLineCreate,
    ShipmentLineUpdate,
    ShipmentUpdate,
    TaskCreate,
    TaskUpdate,
)


class TransitionRequested(StrictModel):
    kind: Literal["transition"] = "transition"
    to: ShipmentStage
    reason: str | None = None


class DetailsUpdated(StrictModel):
    kind: Literal["details_updated"] = "details_updated"
    changes: ShipmentUpdate


class LineAdded(StrictModel):
    kind: Literal["line_added"] = "line_added"
    line: ShipmentLineCreate


class LineUpdated(StrictModel):
    kind: Literal["line_updated"] = "line_updated"
    line_id: uuid.UUID
    changes: ShipmentLineUpdate


class LineRemoved(StrictModel):
    kind: Literal["line_removed"] = "line_removed"
    line_id: uuid.UUID


class BookingRecorded(StrictModel):
    kind: Literal["booking_recorded"] = "booking_recorded"
    booking: BookingCreate


class BookingConfirmed(StrictModel):
    kind: Literal["booking_confirmed"] = "booking_confirmed"
    booking_id: uuid.UUID
    confirmation: BookingConfirm


class BookingUpdated(StrictModel):
    kind: Literal["booking_updated"] = "booking_updated"
    booking_id: uuid.UUID
    changes: BookingUpdate


class CutoffChanged(StrictModel):
    kind: Literal["cutoff_changed"] = "cutoff_changed"
    booking_id: uuid.UUID
    cutoff: CutoffKind
    at: AwareDatetime | None


class MilestoneRecorded(StrictModel):
    kind: Literal["milestone_recorded"] = "milestone_recorded"
    milestone: MilestoneRecord


class ContainerAdded(StrictModel):
    kind: Literal["container_added"] = "container_added"
    container: ContainerCreate


class ContainerUpdated(StrictModel):
    kind: Literal["container_updated"] = "container_updated"
    container_id: uuid.UUID
    changes: ContainerUpdate


class ContainerContentAdded(StrictModel):
    kind: Literal["container_content_added"] = "container_content_added"
    container_id: uuid.UUID
    content: ContainerContentCreate


class TaskAdded(StrictModel):
    kind: Literal["task_added"] = "task_added"
    task: TaskCreate
    source: TaskSource = TaskSource.MANUAL
    # Tasks created by automations pass a key so a retry never adds the task twice.
    dedupe_key: Annotated[str, Field(max_length=200)] | None = None


class TaskUpdated(StrictModel):
    kind: Literal["task_updated"] = "task_updated"
    task_id: uuid.UUID
    changes: TaskUpdate


class RiskSignalsUpdated(StrictModel):
    """Sent by the document check and payments modules."""

    kind: Literal["risk_signals_updated"] = "risk_signals_updated"
    open_blocking_discrepancies: Annotated[int, Field(ge=0)] | None = None
    payment_overdue: bool | None = None


class CutoffReminderDue(StrictModel):
    """A cut-off reminder timer fired (ADR 0022)."""

    kind: Literal["cutoff_reminder_due"] = "cutoff_reminder_due"
    booking_id: uuid.UUID
    cutoff: CutoffKind
    cutoff_at: AwareDatetime
    hours_before: int
    dedupe_key: Annotated[str, Field(max_length=200)]


class ScheduleUpdated(StrictModel):
    """Live tracking learned a new ETD/ETA or vessel (ADR 0056). Applied to the current booking
    and the shipment's dates; the first ETA seen becomes the baseline the delay is measured from."""

    kind: Literal["schedule_updated"] = "schedule_updated"
    etd: AwareDatetime | None = None
    eta: AwareDatetime | None = None
    vessel_name: Annotated[str, Field(max_length=120)] | None = None
    voyage_no: Annotated[str, Field(max_length=32)] | None = None


class RiskRefreshRequested(StrictModel):
    """Recompute risk only (time passing changes cut-off proximity)."""

    kind: Literal["risk_refresh"] = "risk_refresh"


class RequirementWaived(StrictModel):
    """A person decided this shipment doesn't need a required document (ADR 0041)."""

    kind: Literal["requirement_waived"] = "requirement_waived"
    document_type_code: Annotated[str, Field(min_length=2, max_length=32)]
    reason: Annotated[str, Field(min_length=1, max_length=1000)]


class RequirementUnwaived(StrictModel):
    kind: Literal["requirement_unwaived"] = "requirement_unwaived"
    document_type_code: Annotated[str, Field(min_length=2, max_length=32)]


class RequirementsRefreshRequested(StrictModel):
    """Recompute required documents and their statuses (rule packs or documents changed)."""

    kind: Literal["requirements_refresh"] = "requirements_refresh"


ShipmentProposal = Annotated[
    TransitionRequested
    | DetailsUpdated
    | LineAdded
    | LineUpdated
    | LineRemoved
    | BookingRecorded
    | BookingConfirmed
    | BookingUpdated
    | CutoffChanged
    | MilestoneRecorded
    | ContainerAdded
    | ContainerUpdated
    | ContainerContentAdded
    | TaskAdded
    | TaskUpdated
    | RiskSignalsUpdated
    | CutoffReminderDue
    | RiskRefreshRequested
    | RequirementWaived
    | RequirementUnwaived
    | RequirementsRefreshRequested
    | ScheduleUpdated,
    Field(discriminator="kind"),
]
