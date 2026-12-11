"""The Collections desk (ADR 0210 §4.1 row 3, ADR 0456 "Collections desk (#82)").

Gets every invoice paid and closed: one case per invoice, following due → overdue, payments from
the buyer not matched yet, short payments, unapplied advances, the export-proceeds (realisation)
deadline of the workspace's pack, blocked incentive claims and the maturity of a bill under an
LC. It proposes payment reminders and messages, asks a person to decide short payments, and
pauses the reminder ladder while a complaint is open. With the desk off the same items are the
invoice's Next steps.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from pydantic import JsonValue

from app.ai.desks.base import CaseRef, Desk, DeskScope, LinkSpec
from app.ai.desks.candidates import AskPerson, CandidateType, OpenItem
from app.ai.desks.collections.candidates import candidates_for
from app.ai.desks.collections.items import is_done, items_for
from app.ai.desks.collections.snapshot import linked_records, read_snapshot
from app.ai.desks.snapshot import Snapshot
from app.core import clock
from app.core.ai_features import AIFeature
from app.core.approval_constants import AutomationKey
from app.core.desk_constants import DeskKey
from app.core.subjects import SubjectType

RECORD_TASK = "tasks.add"


class CollectionsDesk(Desk):
    key = DeskKey.COLLECTIONS
    feature = AIFeature.COLLECTIONS_DESK
    automation = AutomationKey.COLLECTIONS_DESK
    subject_type = SubjectType.INVOICE
    selector_task = "desk_plan_collections"
    commands = frozenset({RECORD_TASK})
    jobs = frozenset()
    ask_command = RECORD_TASK
    opens_on = frozenset({"invoice.finalized", "invoice.issued"})
    wakes_on = frozenset(
        {
            "invoice.overdue",
            "invoice.paid",
            "invoice.credited",
            "invoice.cancelled",
            "invoice.reopened",
            "invoice.updated",
            "payment.recorded",
            "payment.allocated",
            "payment.allocation_reversed",
            "payment.auto_allocated",
            "advance.held",
            "advance.applied",
            "realisation.stage_recorded",
            "realisation.certified",
            "realisation.extension_approved",
            "incentive.blocked",
            "bank_submission.matured",
            # A complaint linked to the case closes: the reminder ladder resumes.
            "claim.status_changed",
            "case.status_changed",
        }
    )
    # --- #883 bank advice chase
    # A remittance mapped to (or unmapped from) the invoice stops (or restarts) the bank chase.
    wakes_on = wakes_on | frozenset({"remittance.allocated", "remittance.allocation_reversed"})
    # --- end #883

    async def snapshot(self, scope: DeskScope, case: CaseRef, *, now: datetime) -> Snapshot:
        return await read_snapshot(scope, case, now=now)

    async def links(self, scope: DeskScope, case: CaseRef) -> Sequence[LinkSpec]:
        return [
            LinkSpec(subject_type=t, subject_id=i)
            for t, i in await linked_records(scope, case, clock.now())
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
        """A task for a person on the invoice (`tasks.add`, #673)."""
        return {
            "subject_type": SubjectType.INVOICE.value,
            "subject_id": str(case.subject_id),
            "task": {
                "title": ask.title,
                "detail": ask.detail,
                "due_at": ask.due_at.isoformat() if ask.due_at else None,
                "assignee_type": "human",
                "assignee_user_id": str(ask.assignee_user_id) if ask.assignee_user_id else None,
            },
        }
