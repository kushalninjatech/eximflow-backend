"""Timer handlers owned by the Smart inbox (ADR 0022 registry, ADR 0050). Both are idempotent.

- `intake.commitment_check` fires at the promised time + 15 minutes. If an inbound message (with a
  file, when a document was promised) arrived in the conversation since the promise, the
  commitment is fulfilled. Otherwise a follow-up is drafted from a template and proposed through
  `ApprovalService` (Follow-ups); on a held conversation, or with no contact on record, it is
  only marked overdue for a person.
- `products.index` (re)indexes one product in the `products` vector collection, or removes it
  when the product is gone.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from typing import TYPE_CHECKING

from app.clients.embeddings.factory import get_embeddings
from app.clients.vectors.factory import get_vector_store
from app.core import clock, copy
from app.core.approval_constants import ActionType, AutomationKey
from app.core.config import get_settings
from app.core.constants import Channel
from app.core.delivery import recipient_time_zone
from app.core.exceptions import AppError
from app.core.intake_constants import CommitmentStatus
from app.core.integration_constants import ThreadChannel
from app.core.logging import get_logger
from app.core.tenancy import TenantContext
from app.db.vectors import VectorRepository
from app.repositories.activity import EventRepository
from app.repositories.identity import TenantRepository
from app.repositories.unit_of_work import UnitOfWork
from app.schemas.approval import ProposalCreate, Reasoning
from app.services.approval_service import ApprovalService, ApprovalSettings
from app.services.intake.commitments import zone
from app.services.intake.drafts import follow_up_body, local_label
from app.services.product_index_service import ProductIndexService

if TYPE_CHECKING:  # timer_handlers imports this module to build its registry
    from app.services.timer_handlers import TimerHandler, TimerJob

log = get_logger("intake.timers")

SUBJECT = "message_thread"


def default_approval_settings() -> ApprovalSettings:
    settings = get_settings()
    return ApprovalSettings(
        undo_window=timedelta(seconds=settings.outbox_undo_window_s),
        raise_after=settings.approvals_raise_after,
        app_link_domains=frozenset(d.lower() for d in settings.app_link_domains),
    )


def make_commitment_check(
    settings: Callable[[], ApprovalSettings] = default_approval_settings,
) -> TimerHandler:
    async def handle(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
        repos = uow.intake
        commitment = await repos.commitments.get_for_update(job.subject_id)
        if commitment is None or commitment.status != CommitmentStatus.OPEN.value:
            return
        promise_message = await repos.lookup.message(commitment.message_id)
        after = promise_message.created_at if promise_message else commitment.created_at
        received = await repos.lookup.later_inbound(
            commitment.thread_id, after, with_attachments=commitment.involves_document
        )
        events = EventRepository(uow.timers.db)
        now = clock.now()
        if received is not None:
            commitment.status = CommitmentStatus.FULFILLED.value
            commitment.resolved_at = now
            commitment.resolved_by_message_id = received.id
            await repos.commitments.flush()
            return
        thread = await repos.lookup.thread(commitment.thread_id)
        party_id = thread.party_id if thread else None
        contact = None
        channel = (
            Channel.WHATSAPP
            if thread is not None and thread.channel == ThreadChannel.WHATSAPP.value
            else Channel.EMAIL
        )
        if thread is not None and party_id is not None and not thread.held:
            sender = promise_message.from_address if promise_message else None
            contact = await repos.lookup.reply_contact(party_id, sender, channel.value)
        if thread is None or party_id is None or contact is None:
            commitment.status = CommitmentStatus.OVERDUE.value
            await repos.commitments.flush()
            await events.append(
                ctx,
                type="inbox.commitment_overdue",
                subject_type=SUBJECT,
                subject_id=commitment.thread_id,
                payload={"commitment_id": str(commitment.id), "follow_up": False},
            )
            return
        tenant = await TenantRepository(uow.timers.db).get(ctx.tenant_id)
        party = await repos.lookup.party(party_id)
        name = (party.display_name or party.legal_name) if party else ""
        # The promise was made in the sender's zone; say it back in that zone.
        tz = recipient_time_zone(
            party.country if party else None, tenant.timezone if tenant else "UTC"
        )
        due = local_label(commitment.due_at.astimezone(zone(tz)))
        what = "the promised documents" if commitment.involves_document else "the promised update"
        proposal = ProposalCreate(
            automation=AutomationKey.FOLLOW_UPS,
            action_type=ActionType.SEND_REMINDER,
            summary=copy.INTAKE["follow_up_summary"].format(party=name, promise=what)[:300],
            subject_type=SUBJECT,
            subject_id=thread.id,
            channel=channel,
            recipient_party_id=party_id,
            recipient_contact_ids=[contact.id],
            payload={
                "subject": f"Re: {thread.subject}"[:300] if thread.subject else None,
                "body": follow_up_body(
                    contact.name,
                    involves_document=commitment.involves_document,
                    due_local=due,
                ),
            },
            reasoning=Reasoning(
                trigger=copy.INTAKE["follow_up_trigger"].format(party=name, promise=what, due=due)[
                    :2000
                ],
                reasoning=copy.INTAKE["follow_up_reasoning"],
                if_approved=copy.INTAKE["follow_up_if_approved"].format(contact=contact.name),
            ),
            confidence=commitment.confidence,
            dedupe_key=f"commitment:{commitment.id}:follow_up",
        )
        try:
            async with uow.savepoint():
                outcome = await ApprovalService(ctx, uow.approvals, settings=settings()).propose(
                    proposal
                )
        except AppError as exc:
            log.warning("follow_up_refused", error=type(exc).__name__)
            commitment.status = CommitmentStatus.OVERDUE.value
            await repos.commitments.flush()
            return
        commitment.status = CommitmentStatus.FOLLOW_UP_PROPOSED.value
        commitment.approval_id = outcome.approval.id
        await repos.commitments.flush()
        await events.append(
            ctx,
            type="inbox.commitment_overdue",
            subject_type=SUBJECT,
            subject_id=thread.id,
            payload={
                "commitment_id": str(commitment.id),
                "follow_up": True,
                "approval_id": str(outcome.approval.id),
            },
        )

    return handle


def default_product_index() -> ProductIndexService:
    return ProductIndexService(VectorRepository(get_vector_store()), get_embeddings())


def make_product_index(
    build: Callable[[], ProductIndexService] = default_product_index,
) -> TimerHandler:
    async def handle(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
        items = await uow.intake.lookup.products([job.subject_id])
        service = build()
        if items:
            await service.index(ctx, items[0])
        else:
            await service.remove(ctx, job.subject_id)

    return handle
