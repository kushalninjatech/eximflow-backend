"""The Logistics desk: keeps every shipment on its vessel (ADR 0210 §4.1 row 2, ADR 0456).

The booking and its cut-offs (SI, VGM, documents, gate-in), the cargo-ready date, tracking
alerts, open exceptions and roll-overs. It proposes reminders, SI submission, buyer updates, a
freight quote choice and booking-confirmation record changes; with the desk off the same items
are the shipment's Next steps. The deterministic cut-off reminder tasks (`shipment.cutoff_reminder`)
exist with or without it; the desk offers the outward step for the same deadlines.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from app.ai.desks.base import CaseRef, Desk, DeskScope, LinkSpec
from app.ai.desks.candidates import CandidateType, OpenItem
from app.ai.desks.logistics.candidates import candidates_for
from app.ai.desks.logistics.items import items_for
from app.ai.desks.logistics.snapshot import latest_confirmation, read_snapshot
from app.ai.desks.snapshot import Snapshot
from app.core.ai_features import AIFeature
from app.core.approval_constants import AutomationKey
from app.core.desk_constants import DeskKey
from app.core.shipment_constants import OpsState
from app.core.subjects import SubjectType

TERMINAL = frozenset({"closed", "cancelled"})
DEPARTED = frozenset({OpsState.SAILED.value, OpsState.ARRIVED.value, OpsState.DELIVERED.value})


class LogisticsDesk(Desk):
    key = DeskKey.LOGISTICS
    feature = AIFeature.LOGISTICS_DESK
    automation = AutomationKey.LOGISTICS_DESK
    subject_type = SubjectType.SHIPMENT
    selector_task = "desk_plan_logistics"
    commands = frozenset({"shipment.task_add", "shipment.task_update", "shipment.risk_refresh"})
    jobs: frozenset[str] = frozenset()
    opens_on = frozenset({"shipment.created"})
    wakes_on = frozenset(
        {
            "shipment.booking_recorded",
            "shipment.booking_confirmed",
            "shipment.booking_updated",
            "shipment.booking_cancelled",
            "shipment.booking_rolled_over",
            "shipment.cutoff_changed",
            "shipment.si_updated",
            "shipment.vgm_declared",
            "shipment.milestone_recorded",
            "shipment.schedule_changed",
            "shipment.exception_opened",
            "shipment.exception_resolved",
            "shipment.risk_changed",
            "tracking.alert",
            "document.fields_extracted",
        }
    )

    async def snapshot(self, scope: DeskScope, case: CaseRef, *, now: datetime) -> Snapshot:
        return await read_snapshot(scope, case, now=now)

    async def links(self, scope: DeskScope, case: CaseRef) -> Sequence[LinkSpec]:
        """The booking confirmation the reader fills: its `document.fields_extracted` wakes
        the case."""
        doc = await latest_confirmation(scope, case.subject_id)
        if doc is None:
            return ()
        return (LinkSpec(subject_type="document", subject_id=doc.id),)

    def open_items(self, snapshot: Snapshot, *, now: datetime) -> list[OpenItem]:
        return items_for(snapshot, now)

    def candidates(
        self, snapshot: Snapshot, items: Sequence[OpenItem], *, now: datetime
    ) -> list[CandidateType]:
        return candidates_for(snapshot, items, now)

    def done(self, snapshot: Snapshot) -> bool:
        """Closed or cancelled, or departed with no open exception."""
        if snapshot.value("shipment.status") in TERMINAL:
            return True
        departed = (
            snapshot.value("shipment.ops_state") in DEPARTED
            or snapshot.value("milestone.sailed") is True
        )
        return departed and not snapshot.value("exceptions.open")
