"""`apply_record_change`: a change AI proposes to a record, applied by the person who approves
it through the record's single writer, at the version AI saw (ADR 0210 §4.4, ADR 0211).

`RecordChangeApplier` is the approval's `ApprovalApplier`: on approval it parses the payload,
finds the handler for the record type and applies the change as the approving person; on
rejection nothing happens. A record changed since the proposal is a 409 `record_changed` (the
approval stays pending; the desk re-plans from the change that made it stale).

Shipments allow only facts read from documents and carriers: ETD/ETA, the sailing schedule,
booking details (never its status: cancelling is a person's act), cut-offs, containers and
milestones. Nothing that deletes, archives, cancels, waives or moves a status track, and nothing
a buyer agreed to (Incoterm, payment terms, quantities, prices) can be proposed this way
(ADR 0210 §11 items 4 and 6).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Protocol

from pydantic import JsonValue, TypeAdapter, ValidationError

from app.core import copy
from app.core.approval_constants import ActionType
from app.core.exceptions import (
    BadRequestError,
    ConflictError,
    PermissionDeniedError,
    PreconditionFailedError,
)
from app.core.permissions import Permission
from app.schemas.auth import CurrentUser
from app.schemas.record_change import ChangeLine, EvidenceRef, RecordChangePayload, RecordRef
from app.services.approval_service import InternalDecision
from app.services.shipments.coordinator import ShipmentCoordinator
from app.services.shipments.proposals import (
    BookingUpdated,
    DetailsUpdated,
    ShipmentProposal,
)

SHIPMENT = "shipment"

# The shipment proposal kinds a record change may carry.
SHIPMENT_CHANGE_KINDS = frozenset(
    {
        "details_updated",
        "schedule_updated",
        "booking_recorded",
        "booking_confirmed",
        "booking_updated",
        "cutoff_changed",
        "container_added",
        "container_updated",
        "milestone_recorded",
    }
)
# Of the shipment's own details, only the sailing dates.
SHIPMENT_DETAIL_FIELDS = frozenset({"etd", "eta"})

_proposals: TypeAdapter[ShipmentProposal] = TypeAdapter(ShipmentProposal)


class RecordChangeError(BadRequestError):
    """The change isn't one AI may propose (or doesn't parse)."""

    def __init__(self, code: str) -> None:
        super().__init__(copy.DESK_ERRORS["record_change_not_allowed"], details={"code": code})
        self.code = code


def shipment_change(change: Mapping[str, JsonValue]) -> ShipmentProposal:
    """Parse and allow-list a shipment change (`RecordChangeError` otherwise)."""
    try:
        proposal = _proposals.validate_python(dict(change))
    except ValidationError as exc:
        raise RecordChangeError("record_change_invalid") from exc
    if proposal.kind not in SHIPMENT_CHANGE_KINDS:
        raise RecordChangeError("record_change_kind_not_allowed")
    if isinstance(proposal, DetailsUpdated):
        fields = proposal.changes.model_fields_set
        if not fields or not fields <= SHIPMENT_DETAIL_FIELDS:
            raise RecordChangeError("record_change_field_not_allowed")
    if isinstance(proposal, BookingUpdated) and "status" in proposal.changes.model_fields_set:
        raise RecordChangeError("record_change_field_not_allowed")
    return proposal


def shipment_change_payload(
    *,
    shipment_id: uuid.UUID,
    expected_version: int,
    change: ShipmentProposal,
    evidence: list[EvidenceRef],
    lines: list[ChangeLine] | None = None,
) -> dict[str, JsonValue]:
    """The approval payload for a shipment change, checked now so a desk can't build one a
    person would only see refused at approval time."""
    data: dict[str, JsonValue] = change.model_dump(mode="json", exclude_unset=True)
    data["kind"] = change.kind
    shipment_change(data)
    payload = RecordChangePayload(
        record=RecordRef.model_validate(
            {"type": SHIPMENT, "id": shipment_id, "expected_version": expected_version}
        ),
        change=data,
        evidence=evidence,
        lines=lines or [],
    )
    result: dict[str, JsonValue] = payload.model_dump(mode="json")
    return result


class RecordChangeHandler(Protocol):
    async def apply(self, payload: RecordChangePayload, actor: CurrentUser) -> None: ...


class ShipmentRecordChanges:
    """Applies a shipment change through `ShipmentCoordinator`, as the approving person."""

    def __init__(self, coordinator: ShipmentCoordinator) -> None:
        self._coordinator = coordinator

    async def apply(self, payload: RecordChangePayload, actor: CurrentUser) -> None:
        if Permission.TRADE_WRITE not in actor.permissions:
            raise PermissionDeniedError("You don't have permission to do that.")
        proposal = shipment_change(payload.change)
        try:
            await self._coordinator.apply(
                payload.record.id, proposal, expected_version=payload.record.expected_version
            )
        except PreconditionFailedError as exc:
            raise ConflictError(
                copy.DESK_ERRORS["record_changed"],
                details={
                    "code": "record_changed",
                    "expected_version": payload.record.expected_version,
                    **(exc.details or {}),
                },
            ) from exc


class RecordChangeApplier:
    """The `ApprovalApplier` for `apply_record_change` (one handler per record type)."""

    def __init__(self, handlers: Mapping[str, RecordChangeHandler]) -> None:
        self._handlers = dict(handlers)

    async def apply(self, decision: InternalDecision, actor: CurrentUser) -> None:
        if decision.action_type is not ActionType.APPLY_RECORD_CHANGE:
            raise ConflictError(copy.APPROVAL_ERRORS["no_applier"])
        if not decision.approved:
            return  # nothing was written when it was proposed: rejecting changes nothing
        try:
            payload = RecordChangePayload.model_validate(decision.payload)
        except ValidationError as exc:
            raise RecordChangeError("record_change_invalid") from exc
        handler = self._handlers.get(payload.record.type)
        if handler is None:
            raise ConflictError(copy.APPROVAL_ERRORS["no_applier"])
        await handler.apply(payload, actor)
