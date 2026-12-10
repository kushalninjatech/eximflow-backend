"""The Sales desk (ADR 0210 §4.1 row 4, ADR 0456 "Sales desk (#83)").

Moves every enquiry (`requirement`) to an order: the gaps in the RFQ and the clarifying question,
the quotation to draft, the draft ready to send, the follow-up before the quotation's validity
ends, the buyer's counter-offer, and the buyer's PO to compare. Sending a quotation or a PI is
always a person's approval and prices never come from a model. With the desk switched off the
same items are the enquiry's Next steps.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from pydantic import JsonValue

from app.ai.desks.base import CaseRef, Desk, DeskScope, LinkSpec
from app.ai.desks.candidates import AskPerson, CandidateType, OpenItem
from app.ai.desks.sales.candidates import candidates_for
from app.ai.desks.sales.items import is_done, items_for
from app.ai.desks.sales.snapshot import linked_records, read_snapshot
from app.ai.desks.snapshot import Snapshot
from app.core.ai_features import AIFeature
from app.core.approval_constants import AutomationKey
from app.core.desk_constants import DeskKey
from app.core.subjects import SubjectType

RECORD_TASK = "tasks.add"


class SalesDesk(Desk):
    key = DeskKey.SALES
    feature = AIFeature.SALES_DESK
    automation = AutomationKey.SALES_DESK
    subject_type = SubjectType.REQUIREMENT
    selector_task = "desk_plan_sales"
    commands = frozenset({RECORD_TASK})
    jobs = frozenset()
    ask_command = RECORD_TASK
    opens_on = frozenset({"requirement.created"})
    # Verified on dev. Quotation status changes are `quotation.<status>` (sent, expired,
    # rejected); the buyer PO's events are on its sales order.
    wakes_on = frozenset(
        {
            "requirement.analysed",
            "requirement.updated",
            "requirement.status_changed",
            "quotation.created",
            "quotation.drafted",
            "quotation.updated",
            "quotation.revised",
            "quotation.costed",
            "quotation.response_recorded",
            "quotation.sent",
            "quotation.expired",
            "quotation.rejected",
            "quotation.accepted",
            "sales_order.buyer_po_captured",
            "sales_order.buyer_po_read",
            "sales_order.buyer_po_updated",
            "sales_order.buyer_po_decided",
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

    def ask_args(self, case: CaseRef, ask: AskPerson) -> dict[str, JsonValue]:
        """A task on the enquiry (`tasks.add`, #673), for its owner when it has one."""
        return {
            "subject_type": SubjectType.REQUIREMENT.value,
            "subject_id": str(case.subject_id),
            "task": {
                "title": ask.title,
                "detail": ask.detail,
                "due_at": ask.due_at.isoformat() if ask.due_at else None,
                "assignee_type": "human",
                "assignee_user_id": str(ask.assignee_user_id) if ask.assignee_user_id else None,
            },
        }
