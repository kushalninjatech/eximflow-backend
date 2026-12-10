"""The Documentation desk (ADR 0210 §4.1 row 1, ADR 0456 "Documentation desk (#80)").

Keeps every shipment's paperwork moving: required documents still missing, the transport
document from draft to issue, open document-check findings, the LC presentation window and the
bank set; hands the shipment's invoices to Collections once the transport document is issued.
With the desk switched off the same items are the shipment's Next steps.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from app.ai.desks.base import CaseRef, Desk, DeskScope, LinkSpec
from app.ai.desks.candidates import CandidateType, OpenItem
from app.ai.desks.documentation.candidates import candidates_for
from app.ai.desks.documentation.items import is_done, items_for
from app.ai.desks.documentation.snapshot import linked_records, read_snapshot
from app.ai.desks.snapshot import Snapshot
from app.core.ai_features import AIFeature
from app.core.approval_constants import AutomationKey
from app.core.desk_constants import HANDOFF_COMMAND, DeskKey
from app.core.subjects import SubjectType


class DocumentationDesk(Desk):
    key = DeskKey.DOCUMENTATION
    feature = AIFeature.DOCUMENTATION_DESK
    automation = AutomationKey.DOCUMENTATION_DESK
    subject_type = SubjectType.SHIPMENT
    selector_task = "desk_plan_documentation"
    commands = frozenset(
        {
            "shipment.task_add",
            "shipment.task_update",
            "shipment.requirements_refresh",
            HANDOFF_COMMAND,
        }
    )
    jobs = frozenset()
    ask_command = "shipment.task_add"
    opens_on = frozenset({"shipment.created"})
    wakes_on = frozenset(
        {
            "shipment.requirements_changed",
            "shipment.requirement_updated",
            "shipment.requirement_waived",
            "shipment.requirement_unwaived",
            "shipment.transport_document_recorded",
            "shipment.transport_document_updated",
            "shipment.transport_document_draft_approved",
            "shipment.transport_document_issued",
            "shipment.transport_document_released",
            "shipment.booking_confirmed",
            "shipment.cutoff_changed",
            "document.uploaded",
            "document.version_added",
            "document.finalized",
            "document.issued",
            "letter_of_credit.linked",
            "letter_of_credit.updated",
            "letter_of_credit.amendment_received",
        }
    )

    async def snapshot(self, scope: DeskScope, case: CaseRef, *, now: datetime) -> Snapshot:
        return await read_snapshot(scope, case, now=now)

    async def links(self, scope: DeskScope, case: CaseRef) -> Sequence[LinkSpec]:
        return [
            LinkSpec(subject_type=t, subject_id=i) for t, i in await linked_records(scope, case)
        ]

    def open_items(self, snapshot: Snapshot, *, now: datetime) -> list[OpenItem]:
        return items_for(snapshot, now)

    def candidates(
        self, snapshot: Snapshot, items: Sequence[OpenItem], *, now: datetime
    ) -> list[CandidateType]:
        return candidates_for(snapshot, items, now)

    def done(self, snapshot: Snapshot) -> bool:
        return is_done(snapshot)
