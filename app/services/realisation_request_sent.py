"""Post-send hook of the realisation request letter (ADR 0750, ADR 0375, #291).

The letter goes through an approval whose subject is the request. When the outbox delivers the
approved email, the dispatcher calls `mark_request_sent` in the delivery's transaction: the draft
request becomes `sent` and `realisation_request.sent` is emitted. It never calls the network, is
idempotent (a request already sent, or no longer a draft, is left alone) and ignores an approval
that is not the request's current one (an older, rejected attempt).
"""

from __future__ import annotations

from app.core import copy
from app.core.constants import AuditAction
from app.core.tenancy import TenantContext
from app.models.approval import Approval
from app.models.outbox import OutboxItem
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.approval import ApprovalRepositories
from app.repositories.realisation_request import RealisationRequestRepository
from app.schemas.realisation_request import RealisationRequestStatus

SUBJECT = "realisation_request"


async def mark_request_sent(
    ctx: TenantContext, repos: ApprovalRepositories, approval: Approval, item: OutboxItem
) -> None:
    if approval.subject_id is None:
        return
    session = repos.session
    requests = RealisationRequestRepository(session)
    request = await requests.get_one(approval.subject_id, lock=True)
    if (
        request is None
        or request.approval_id != approval.id
        or request.status != RealisationRequestStatus.DRAFT.value
    ):
        return
    request.status = RealisationRequestStatus.SENT.value
    request.version += 1
    request.updated_by = ctx.actor_id
    await requests.flush()
    summary = copy.REALISATION_REQUESTS["letter_sent"].format(ref=request.ref)
    await AuditRepository(session).record(
        ctx,
        action=AuditAction.UPDATE,
        subject_type=SUBJECT,
        subject_id=request.id,
        summary=summary[:300],
        changes={"status": {"from": RealisationRequestStatus.DRAFT.value, "to": request.status}},
    )
    await EventRepository(session).append(
        ctx,
        type="realisation_request.sent",
        subject_type=SUBJECT,
        subject_id=request.id,
        payload={
            "ref": request.ref,
            "kind": request.kind,
            "status": request.status,
            "label": copy.REALISATION_REQUEST_EVENTS["realisation_request.sent"],
            "approval_id": str(approval.id),
            "outbox_item_id": str(item.id),
        },
    )
