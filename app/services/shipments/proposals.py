"""Typed proposals: the only way anything asks for a shipment to change (ADR 0002, ADR 0021).

API endpoints, timers and (later) AI workflows build one of these and hand it to
`ShipmentCoordinator.apply`. Nothing else writes shipment tables.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, model_validator

from app.core.execution_constants import VgmMassUnit
from app.core.shipment_constants import TRACK_STATES, CutoffKind, TaskSource, Track, VgmMethod
from app.schemas.common import StrictModel
from app.schemas.inland_trip import InlandTripCreate, InlandTripUpdate  # --- #186
from app.schemas.shipment import (
    BookingConfirm,
    BookingCreate,
    BookingRolloverRequest,
    BookingUpdate,
    ContainerContentCreate,
    ContainerContentUpdate,
    ContainerCreate,
    ContainerUpdate,
    MilestoneRecord,
    MilestoneUpdate,
    ShipmentLineCreate,
    ShipmentLineUpdate,
    ShipmentUpdate,
    TaskCreate,
    TaskUpdate,
)
from app.schemas.shipment_execution import (
    PackingListWrite,
    RequirementCreate,
    RequirementUpdate,
    TransportDocumentCreate,
    TransportDocumentIssue,
    TransportDocumentRelease,
    TransportDocumentUpdate,
)


class TransitionRequested(StrictModel):
    """A person (or an API client) moves one status track, or the shipment itself (ADR 0071)."""

    kind: Literal["transition"] = "transition"
    track: Track
    to: str
    reason: str | None = None

    @model_validator(mode="after")
    def _known_state(self) -> TransitionRequested:
        if self.to not in TRACK_STATES[self.track]:
            raise ValueError(f"{self.track.value} has no state {self.to!r}")
        return self


class OpeningBalanceRecorded(StrictModel):
    """Where an imported shipment stood when the workspace started (ADR 0113): the state of each
    parallel track, set once on a new shipment whose tracks haven't moved. Only the open-shipments
    import proposes it; it has no API route."""

    kind: Literal["opening_balance"] = "opening_balance"
    states: dict[Track, str]
    reason: Annotated[str, Field(min_length=1, max_length=500)]

    @model_validator(mode="after")
    def _known_states(self) -> OpeningBalanceRecorded:
        for track, state in self.states.items():
            if track is Track.SHIPMENT:
                raise ValueError("an opening balance sets the parallel tracks only")
            if state not in TRACK_STATES[track]:
                raise ValueError(f"{track.value} has no state {state!r}")
        return self


class TracksRefreshRequested(StrictModel):
    """Facts another module records changed (invoices, payments, realisation, incentive claims,
    document reviews): refresh required-document statuses and derive the tracks (ADR 0071)."""

    kind: Literal["tracks_refresh"] = "tracks_refresh"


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


# --- #128 destination requirements (ADR 0285)
class ReferenceRecorded(StrictModel):
    """A person records the reference a destination requirement asks for (EG ACID, EUDR DDS)."""

    kind: Literal["reference_recorded"] = "reference_recorded"
    document_type_code: Annotated[str, Field(min_length=2, max_length=32)]
    value: Annotated[str, Field(min_length=1, max_length=120)]


# --- end #128


# ---------------------------------------------------------------- shipment execution (C2)


class BookingRolledOver(StrictModel):
    """The carrier rolled the booking to another sailing (ADR 0090)."""

    kind: Literal["booking_rolled_over"] = "booking_rolled_over"
    booking_id: uuid.UUID
    rollover: BookingRolloverRequest


class BookingCancelled(StrictModel):
    kind: Literal["booking_cancelled"] = "booking_cancelled"
    booking_id: uuid.UUID
    reason: Annotated[str, Field(min_length=1, max_length=500)]


class ContainerArchived(StrictModel):
    """Remove a container from the shipment (archive; refused while anything points at it)."""

    kind: Literal["container_archived"] = "container_archived"
    container_id: uuid.UUID


class ContainerContentUpdated(StrictModel):
    kind: Literal["container_content_updated"] = "container_content_updated"
    content_id: uuid.UUID
    changes: ContainerContentUpdate


class ContainerContentRemoved(StrictModel):
    kind: Literal["container_content_removed"] = "container_content_removed"
    content_id: uuid.UUID


class MilestoneUpdated(StrictModel):
    kind: Literal["milestone_updated"] = "milestone_updated"
    milestone_id: uuid.UUID
    changes: MilestoneUpdate


class MilestoneRemoved(StrictModel):
    kind: Literal["milestone_removed"] = "milestone_removed"
    milestone_id: uuid.UUID


class RequirementAdded(StrictModel):
    """A person adds a document the rules don't ask for (DOC-12, ADR 0093)."""

    kind: Literal["requirement_added"] = "requirement_added"
    requirement: RequirementCreate


class RequirementUpdated(StrictModel):
    kind: Literal["requirement_updated"] = "requirement_updated"
    document_type_code: Annotated[str, Field(min_length=2, max_length=32)]
    changes: RequirementUpdate


class VgmFacts(StrictModel):
    """A VGM declaration as the VGM service validated and computed it (ADR 0091)."""

    method: VgmMethod
    mass_unit: VgmMassUnit
    verified_gross_mass: Decimal
    tare_mass: Decimal | None = None
    cargo_mass: Decimal | None = None
    packing_mass: Decimal | None = None
    max_gross_mass: Decimal | None = None
    weighed_at: AwareDatetime | None = None
    weighing_place: str | None = None
    weighing_reference: str | None = None
    method_approval_reference: str | None = None
    signatory_name: str
    signatory_position: str | None = None
    signed_at: AwareDatetime
    submitted_at: AwareDatetime | None = None
    doc_number: str | None = None
    document_id: uuid.UUID | None = None
    generated_document_id: uuid.UUID | None = None


class VgmDeclared(StrictModel):
    kind: Literal["vgm_declared"] = "vgm_declared"
    container_id: uuid.UUID
    declaration: VgmFacts


class PackingListSaved(StrictModel):
    """The packing list's packages and header replaced (SHP-11, ADR 0092)."""

    kind: Literal["packing_list_saved"] = "packing_list_saved"
    packing_list: PackingListWrite


class PackingListFinalized(StrictModel):
    kind: Literal["packing_list_finalized"] = "packing_list_finalized"
    document_id: uuid.UUID | None = None
    generated_document_id: uuid.UUID | None = None


class TransportDocumentRecorded(StrictModel):
    kind: Literal["transport_document_recorded"] = "transport_document_recorded"
    document: TransportDocumentCreate


class TransportDocumentUpdated(StrictModel):
    kind: Literal["transport_document_updated"] = "transport_document_updated"
    transport_document_id: uuid.UUID
    changes: TransportDocumentUpdate


class TransportDocumentDraftApproved(StrictModel):
    kind: Literal["transport_document_draft_approved"] = "transport_document_draft_approved"
    transport_document_id: uuid.UUID


class TransportDocumentIssued(StrictModel):
    kind: Literal["transport_document_issued"] = "transport_document_issued"
    transport_document_id: uuid.UUID
    issue: TransportDocumentIssue


class TransportDocumentReleased(StrictModel):
    kind: Literal["transport_document_released"] = "transport_document_released"
    transport_document_id: uuid.UUID
    release: TransportDocumentRelease


# --- #186 inland trips (ADR 0350)
class TripRecorded(StrictModel):
    """A person records an inland trip (truck or rail leg) of the shipment."""

    kind: Literal["trip_recorded"] = "trip_recorded"
    trip: InlandTripCreate


class TripUpdated(StrictModel):
    """A person changes a trip or moves it along (dispatched, in transit, delivered, cancelled).
    `if_match_version` is the trip's version the person last saw."""

    kind: Literal["trip_updated"] = "trip_updated"
    trip_id: uuid.UUID
    changes: InlandTripUpdate
    if_match_version: int


# --- end #186


ShipmentProposal = Annotated[
    TransitionRequested
    | OpeningBalanceRecorded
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
    | ReferenceRecorded  # --- #128
    | TracksRefreshRequested
    | ScheduleUpdated
    | BookingRolledOver
    | BookingCancelled
    | ContainerArchived
    | ContainerContentUpdated
    | ContainerContentRemoved
    | MilestoneUpdated
    | MilestoneRemoved
    | RequirementAdded
    | RequirementUpdated
    | VgmDeclared
    | PackingListSaved
    | PackingListFinalized
    | TransportDocumentRecorded
    | TransportDocumentUpdated
    | TransportDocumentDraftApproved
    | TransportDocumentIssued
    | TransportDocumentReleased
    | TripRecorded  # --- #186
    | TripUpdated,
    Field(discriminator="kind"),
]

# Proposals handled by the execution handlers (`app/services/shipments/execution.py`).
EXECUTION_PROPOSALS = (
    BookingRolledOver,
    BookingCancelled,
    ContainerArchived,
    ContainerContentUpdated,
    ContainerContentRemoved,
    MilestoneUpdated,
    MilestoneRemoved,
    RequirementAdded,
    RequirementUpdated,
    VgmDeclared,
    PackingListSaved,
    PackingListFinalized,
    TransportDocumentRecorded,
    TransportDocumentUpdated,
    TransportDocumentDraftApproved,
    TransportDocumentIssued,
    TransportDocumentReleased,
)


# --- #199 split merge (ADR 0351)
# Both span several shipments, so they aren't in `ShipmentProposal` (one shipment per `apply`):
# `ShipmentCoordinator.split` and `ShipmentCoordinator.merge` apply them, locking every shipment
# involved in ascending id order. Lines move under those locks; nothing else writes them.
from app.schemas.shipment_split import ShipmentSplitLine  # noqa: E402


class ShipmentSplit(StrictModel):
    """Move some cargo lines (whole, or part of their quantity) to a new shipment copied from
    the source's parties, route and terms."""

    kind: Literal["shipment_split"] = "shipment_split"
    lines: Annotated[list[ShipmentSplitLine], Field(min_length=1)]
    reason: Annotated[str, Field(max_length=500)] | None = None


class ShipmentsMerged(StrictModel):
    """Append the lines of `from_shipment_ids` to `into_shipment_id`, then cancel each source
    through its normal transition, pointing it at the target."""

    kind: Literal["shipments_merged"] = "shipments_merged"
    into_shipment_id: uuid.UUID
    from_shipment_ids: Annotated[list[uuid.UUID], Field(min_length=1)]
    reason: Annotated[str, Field(min_length=1, max_length=500)]


# --- end #199
