"""Cloud drives (ADR 0418), hermetic parts: names on the drive, the proposal a save makes, the
action and recipient class it is routed as, and the outbox sender's payload checks."""

from __future__ import annotations

import uuid
from typing import Any, cast

import pytest

from app.clients.channels.base import SendError
from app.clients.drives.fake import FakeDrive
from app.core.approval_constants import (
    ACTIONS,
    NEVER_AUTOMATIC,
    SENSITIVE_RECIPIENT_CLASSES,
    ActionType,
    AutomationKey,
    AutonomyLevel,
    RecipientClass,
    action_spec,
    may_propose,
)
from app.core.autonomy import ActionView, PolicyView, RecipientView, decide_route
from app.core.autonomy_gates import gate_allows, gate_for
from app.core.constants import ActorType
from app.core.provenance import ContentProvenance, Provenance
from app.core.tenancy import TenantContext
from app.models.drive import DriveConnection, ShipmentDriveSync
from app.repositories.drive import FinalDocument
from app.schemas.approval import ProposalCreate
from app.services.approval_service import ApprovalService
from app.services.drive_service import (
    SAVE_KIND,
    DriveSaveSender,
    drive_file_name,
    folder_names,
    propose_save,
    safe_part,
)

TENANT = uuid.UUID("01890000-0000-7000-8000-0000000000aa")


def doc(code: str = "CI", number: str | None = "CI/26/0311", version: int = 2) -> FinalDocument:
    return FinalDocument(uuid.uuid4(), version, code, number, "application/pdf", 1000)


# ---------------------------------------------------------------- names


def test_file_names_are_type_number_version() -> None:
    assert drive_file_name(doc()) == "CI-CI-26-0311-v2.pdf"
    assert drive_file_name(doc("PL", None, 1)) == "PL-v1.pdf"
    image = FinalDocument(uuid.uuid4(), 3, "BL", "MAEU 123", "image/png", 10)
    assert drive_file_name(image) == "BL-MAEU-123-v3.png"


def test_every_file_name_has_an_extension() -> None:
    def named(mime: str) -> str:
        return drive_file_name(FinalDocument(uuid.uuid4(), 1, "CI", "1", mime, 10))

    assert named("image/tiff") == "CI-1-v1.tif"
    assert named("text/plain") == "CI-1-v1.txt"  # the standard table
    assert named("application/x-eximflow-unknown") == "CI-1-v1.bin"


def test_names_carry_no_separators_or_quotes() -> None:
    assert safe_part("PI/26-27/088") == "PI-26-27-088"
    assert safe_part("A'B\"C\\D") == "A-B-C-D"
    assert safe_part("///") == "-"
    assert folder_names(2026, "EXP-0418") == ("2026", "EXP-0418")
    assert folder_names(2027, "EXP/27/1") == ("2027", "EXP-27-1")


# ---------------------------------------------------------------- action and routing


def test_save_to_drive_is_an_outbox_action_to_own_storage() -> None:
    spec = action_spec(ActionType.SAVE_TO_DRIVE)
    assert spec.outbox_kind == SAVE_KIND == "approval.save_to_drive"
    assert not spec.sends_message
    assert not spec.applies_internally
    assert not spec.affects_money
    assert ActionType.SAVE_TO_DRIVE in ACTIONS
    assert ActionType.SAVE_TO_DRIVE not in NEVER_AUTOMATIC
    assert RecipientClass.OWN_STORAGE not in SENSITIVE_RECIPIENT_CLASSES
    assert may_propose(AutomationKey.DOCUMENT_DRAFTING, ActionType.SAVE_TO_DRIVE)
    assert not may_propose(AutomationKey.FOLLOW_UPS, ActionType.SAVE_TO_DRIVE)


def _view(trigger: Provenance = Provenance.PERSON) -> ActionView:
    return ActionView(
        AutomationKey.DOCUMENT_DRAFTING,
        ActionType.SAVE_TO_DRIVE,
        None,
        None,
        None,
        None,
        trigger,
        ContentProvenance.TEMPLATE,
    )


def test_a_save_asks_a_person_by_default_and_a_policy_can_allow_later_ones() -> None:
    own = RecipientView(RecipientClass.OWN_STORAGE)
    assert not decide_route(_view(), None, None, [], own).automatic
    always = PolicyView(
        AutomationKey.DOCUMENT_DRAFTING,
        ActionType.SAVE_TO_DRIVE,
        RecipientClass.OWN_STORAGE,
        AutonomyLevel.ALWAYS_ASK,
        None,
        {},
    )
    assert not decide_route(_view(), always, None, [], own).automatic
    allowed = PolicyView(
        AutomationKey.DOCUMENT_DRAFTING,
        ActionType.SAVE_TO_DRIVE,
        RecipientClass.OWN_STORAGE,
        AutonomyLevel.ACT_THEN_TELL,
        None,
        {},
    )
    assert decide_route(_view(Provenance.DETERMINISTIC), allowed, None, [], own).automatic
    # The gate exists only for the workspace's own drive.
    assert gate_for(ActionType.SAVE_TO_DRIVE, RecipientClass.OWN_STORAGE) is not None
    assert gate_allows(
        ActionType.SAVE_TO_DRIVE, RecipientClass.OWN_STORAGE, AutonomyLevel.ACT_THEN_TELL
    )
    assert gate_for(ActionType.SAVE_TO_DRIVE, RecipientClass.CUSTOMER) is None


# ---------------------------------------------------------------- the proposal


class _Approvals:
    def __init__(self) -> None:
        self.proposed: list[ProposalCreate] = []

    async def propose(self, data: ProposalCreate) -> Any:
        self.proposed.append(data)
        return "outcome"


async def test_a_save_proposes_the_files_and_folder_from_records_only() -> None:
    approvals = _Approvals()
    sync = ShipmentDriveSync(id=uuid.uuid4(), shipment_id=uuid.uuid4(), connection_id=uuid.uuid4())
    connection = DriveConnection(
        id=sync.connection_id, provider="google_drive", root_folder_name="EximFlow"
    )
    docs = [doc(), doc("PL", "PL-9", 1)]
    outcome = await propose_save(
        cast(ApprovalService, approvals),
        sync,
        connection,
        "EXP-0418",
        2026,
        docs,
        trigger=Provenance.DETERMINISTIC,
        dedupe_key="drive:x",
    )
    assert outcome == "outcome"
    [p] = approvals.proposed
    assert (p.automation, p.action_type) == (
        AutomationKey.DOCUMENT_DRAFTING,
        ActionType.SAVE_TO_DRIVE,
    )
    assert (p.subject_type, p.subject_id) == ("shipment", sync.shipment_id)
    assert p.recipient_party_id is None
    assert p.channel is None
    assert (p.trigger_provenance, p.content_provenance) == (
        Provenance.DETERMINISTIC,
        ContentProvenance.TEMPLATE,
    )
    assert p.dedupe_key == "drive:x"
    assert p.payload["folder"] == ["2026", "EXP-0418"]
    assert p.payload["documents"] == [
        {"document_id": str(docs[0].id), "version": 2, "file_name": "CI-CI-26-0311-v2.pdf"},
        {"document_id": str(docs[1].id), "version": 1, "file_name": "PL-PL-9-v1.pdf"},
    ]
    assert "EximFlow/2026/EXP-0418" in p.reasoning.if_approved
    assert "agent" not in (p.summary + p.reasoning.trigger + p.reasoning.reasoning).lower()


# ---------------------------------------------------------------- the sender


async def test_the_sender_refuses_a_malformed_item_for_good() -> None:
    sender = DriveSaveSender(cast(Any, None), {}, cast(Any, None))
    assert sender.kinds == frozenset({"approval.save_to_drive"})
    ctx = TenantContext(tenant_id=TENANT, actor_type=ActorType.SYSTEM)
    with pytest.raises(SendError) as exc:
        await sender.send(ctx, SAVE_KIND, {"payload": {"sync_id": "nope"}}, idempotency_key="k")
    assert exc.value.retryable is False
    assert FakeDrive().provider.value == "google_drive"
