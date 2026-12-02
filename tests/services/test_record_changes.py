"""`apply_record_change` (ADR 0211): which shipment changes AI may propose, the payload, and the
applier's refusals. The database path is in tests/integration/desks."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

from app.core.approval_constants import ActionType
from app.core.constants import Role
from app.core.exceptions import (
    BadRequestError,
    ConflictError,
    PermissionDeniedError,
    PreconditionFailedError,
)
from app.core.permissions import Permission, permissions_for
from app.schemas.auth import CurrentUser
from app.schemas.record_change import EvidenceRef, RecordChangePayload
from app.schemas.shipment import BookingUpdate, ShipmentUpdate
from app.services.approval_service import InternalDecision
from app.services.record_changes import (
    SHIPMENT_CHANGE_KINDS,
    RecordChangeApplier,
    RecordChangeError,
    ShipmentRecordChanges,
    shipment_change,
    shipment_change_payload,
)
from app.services.shipments.proposals import (
    BookingUpdated,
    DetailsUpdated,
    ShipmentProposal,
)

ETD = datetime(2026, 12, 12, 6, 0, tzinfo=UTC)
SHIPMENT = uuid.UUID("01890000-0000-7000-8000-000000000001")
EVIDENCE = [EvidenceRef(kind="document", id=uuid.uuid4(), page=1, quote="ETD 12 DEC")]


def member(role: Role) -> CurrentUser:
    return CurrentUser(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        role=role,
        email="someone@example.test",
        permissions=permissions_for(role),
    )


@pytest.mark.parametrize(
    "change",
    [
        {"kind": "details_updated", "changes": {"etd": ETD.isoformat()}},
        {"kind": "details_updated", "changes": {"eta": ETD.isoformat()}},
        {"kind": "schedule_updated", "eta": ETD.isoformat(), "vessel_name": "SYNTHETIC STAR"},
        {"kind": "container_added", "container": {"container_number": "CSQU3054383"}},
        {"kind": "cutoff_changed", "booking_id": str(uuid.uuid4()), "cutoff": "si", "at": None},
    ],
)
def test_allowed_shipment_changes_parse(change: dict[str, Any]) -> None:
    assert shipment_change(change).kind in SHIPMENT_CHANGE_KINDS


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"kind": "transition", "track": "shipment", "to": "cancelled", "reason": "x"}, "kind"),
        ({"kind": "booking_cancelled", "booking_id": str(uuid.uuid4()), "reason": "x"}, "kind"),
        ({"kind": "container_archived", "container_id": str(uuid.uuid4())}, "kind"),
        ({"kind": "line_removed", "line_id": str(uuid.uuid4())}, "kind"),
        ({"kind": "requirement_waived", "document_type_code": "COO", "reason": "x"}, "kind"),
        ({"kind": "task_added", "task": {"title": "x"}}, "kind"),
        ({"kind": "details_updated", "changes": {"incoterm": "CIF"}}, "field"),
        ({"kind": "details_updated", "changes": {"payment_terms_days": 90}}, "field"),
        ({"kind": "details_updated", "changes": {"etd": ETD.isoformat(), "notes": "x"}}, "field"),
        ({"kind": "details_updated", "changes": {}}, "field"),
        ({"kind": "nope"}, "invalid"),
        ({"no": "kind"}, "invalid"),
    ],
)
def test_other_changes_are_refused(change: dict[str, Any], code: str) -> None:
    with pytest.raises(RecordChangeError) as caught:
        shipment_change(change)
    expected = {
        "kind": "record_change_kind_not_allowed",
        "field": "record_change_field_not_allowed",
        "invalid": "record_change_invalid",
    }[code]
    assert caught.value.code == expected
    assert caught.value.http_status == 400


def test_a_booking_status_is_never_changed_this_way() -> None:
    proposal = BookingUpdated(
        booking_id=uuid.uuid4(), changes=BookingUpdate.model_validate({"status": "cancelled"})
    )
    with pytest.raises(RecordChangeError):
        shipment_change_payload(
            shipment_id=SHIPMENT, expected_version=3, change=proposal, evidence=EVIDENCE
        )
    ok = BookingUpdated(
        booking_id=uuid.uuid4(), changes=BookingUpdate.model_validate({"vessel_name": "STAR"})
    )
    shipment_change_payload(shipment_id=SHIPMENT, expected_version=3, change=ok, evidence=EVIDENCE)


def test_the_payload_carries_record_version_change_and_evidence() -> None:
    payload = shipment_change_payload(
        shipment_id=SHIPMENT,
        expected_version=7,
        change=DetailsUpdated(changes=ShipmentUpdate(etd=ETD)),
        evidence=EVIDENCE,
    )
    parsed = RecordChangePayload.model_validate(payload)
    assert parsed.record.type == "shipment"
    assert parsed.record.expected_version == 7
    assert parsed.change["kind"] == "details_updated"
    proposal = shipment_change(parsed.change)
    assert isinstance(proposal, DetailsUpdated)
    assert proposal.changes.model_fields_set == {"etd"}
    assert proposal.changes.etd == ETD
    assert len(parsed.evidence) == 1
    with pytest.raises(ValueError, match="evidence"):
        RecordChangePayload.model_validate({**payload, "evidence": []})


class FakeCoordinator:
    def __init__(self, error: Exception | None = None) -> None:
        self.applied: list[tuple[uuid.UUID, ShipmentProposal, int | None]] = []
        self.error = error

    async def apply(
        self, shipment_id: uuid.UUID, proposal: ShipmentProposal, *, expected_version: int | None
    ) -> None:
        if self.error is not None:
            raise self.error
        self.applied.append((shipment_id, proposal, expected_version))


def decision(payload: dict[str, Any], *, approved: bool = True) -> InternalDecision:
    return InternalDecision(
        approval_id=uuid.uuid4(),
        action_type=ActionType.APPLY_RECORD_CHANGE,
        subject_type="shipment",
        subject_id=SHIPMENT,
        payload=payload,
        approved=approved,
    )


def etd_payload(version: int = 4) -> dict[str, Any]:
    return shipment_change_payload(
        shipment_id=SHIPMENT,
        expected_version=version,
        change=DetailsUpdated(changes=ShipmentUpdate(etd=ETD)),
        evidence=EVIDENCE,
    )


def applier(coordinator: FakeCoordinator) -> RecordChangeApplier:
    return RecordChangeApplier({"shipment": ShipmentRecordChanges(coordinator)})  # type: ignore[arg-type]


async def test_approving_applies_the_change_at_the_version_ai_saw() -> None:
    coordinator = FakeCoordinator()
    await applier(coordinator).apply(decision(etd_payload(4)), member(Role.OPERATIONS))
    [(shipment_id, proposal, version)] = coordinator.applied
    assert (shipment_id, version) == (SHIPMENT, 4)
    assert isinstance(proposal, DetailsUpdated)
    assert proposal.changes.etd == ETD


async def test_rejecting_changes_nothing() -> None:
    coordinator = FakeCoordinator()
    await applier(coordinator).apply(decision(etd_payload(), approved=False), member(Role.OWNER))
    assert coordinator.applied == []


async def test_a_record_changed_since_is_a_409() -> None:
    stale = PreconditionFailedError("changed", details={"current_version": 5})
    with pytest.raises(ConflictError) as caught:
        await applier(FakeCoordinator(stale)).apply(decision(etd_payload(4)), member(Role.OWNER))
    assert caught.value.details == {
        "code": "record_changed",
        "expected_version": 4,
        "current_version": 5,
    }


async def test_only_people_who_may_change_shipments_can_approve() -> None:
    coordinator = FakeCoordinator()
    with pytest.raises(PermissionDeniedError):
        await applier(coordinator).apply(decision(etd_payload()), member(Role.FINANCE))
    assert Permission.APPROVALS_DECIDE in permissions_for(Role.FINANCE)
    assert coordinator.applied == []


async def test_applier_refusals() -> None:
    coordinator = FakeCoordinator()
    owner = member(Role.OWNER)
    wrong = InternalDecision(
        approval_id=uuid.uuid4(),
        action_type=ActionType.ADOPT_RULE,
        subject_type=None,
        subject_id=None,
        payload=etd_payload(),
        approved=True,
    )
    with pytest.raises(ConflictError):
        await applier(coordinator).apply(wrong, owner)
    with pytest.raises(BadRequestError):
        await applier(coordinator).apply(decision({"record": "nope"}), owner)
    other = {
        **etd_payload(),
        "record": {"type": "invoice", "id": str(SHIPMENT), "expected_version": 1},
    }
    with pytest.raises(ConflictError):
        await applier(coordinator).apply(decision(other), owner)
    sneaky = {
        **etd_payload(),
        "change": {"kind": "booking_cancelled", "booking_id": str(SHIPMENT), "reason": "x"},
    }
    with pytest.raises(RecordChangeError):
        await applier(coordinator).apply(decision(sneaky), owner)
    assert coordinator.applied == []
