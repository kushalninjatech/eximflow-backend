"""Facility drawdown due dates: on a drawdown's due date, if it is still
outstanding it becomes `overdue`, a `facility_drawdown.overdue` event is written on the facility
and every finance member gets a deadline alert (the notification kind `expiry_reminder`, its
texts and each member's channel preferences; email through the outbox).

Idempotent: a drawdown that is repaid, already overdue, or whose due date moved since the timer was
armed makes the handler a no-op, and the alert carries a key naming the drawdown, so a
re-delivered timer adds nothing.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.core import copy
from app.core.config import get_settings
from app.core.constants import ActorType, AuditAction
from app.core.localization import copy_language
from app.core.logging import get_logger
from app.core.money_constants import (
    FACILITY_DRAWDOWN_TIMER,
    FACILITY_SUBJECT,
    DrawdownStatus,
)
from app.core.permissions import Permission
from app.core.record_constants import (
    NOTIFICATION_EMAIL_KIND,
    NOTIFICATION_EMAIL_SUBJECT,
    NotificationKind,
)
from app.core.tenancy import TenantContext
from app.models.audit import DomainEvent
from app.models.bank_facility import BankFacility, FacilityDrawdown
from app.models.notification import Notification
from app.repositories.bank_facility import BankFacilityRepository
from app.repositories.notification import NotificationPreferenceRepository, NotificationRepository
from app.repositories.records import MemberDirectory
from app.repositories.reliability import OutboxRepository
from app.services.notification_prefs import channels_for
from app.services.payments.money import fmt

if TYPE_CHECKING:
    from app.repositories.unit_of_work import UnitOfWork
    from app.services.timer_handlers import TimerHandlerRegistry, TimerJob

log = get_logger("bank_facilities")

# Who is told: members who may read finance data (the facility is finance-only).
FINANCE = Permission.FINANCE_READ


async def handle_drawdown_due(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
    facilities = uow.repo(BankFacilityRepository)
    expected = str(job.payload.get("due_on", ""))
    # Lock order is facility, then drawdown, as in the service (`repay`), so the two can't deadlock.
    drawdown = await facilities.drawdown_by_id(job.subject_id)
    if drawdown is None:
        log.info("facility_drawdown_due_stale", timer_id=str(job.id))
        return
    facility = await facilities.get_one(drawdown.facility_id, lock=True)
    drawdown = await facilities.drawdown_by_id(job.subject_id, lock=True)
    if (
        facility is None
        or drawdown is None
        or drawdown.status != DrawdownStatus.OUTSTANDING.value
        or drawdown.due_on is None
        or drawdown.due_on.isoformat() != expected
    ):
        log.info("facility_drawdown_due_stale", timer_id=str(job.id))
        return
    drawdown.status = DrawdownStatus.OVERDUE.value
    drawdown.version += 1
    drawdown.updated_by = None
    facility.version += 1
    facility.updated_by = None
    await facilities.flush()
    amount = fmt(drawdown.amount, drawdown.currency)
    due = drawdown.due_on.strftime("%d %b %Y")
    summary = copy.BANK_FACILITIES["drawdown_overdue"].format(
        facility=facility.name,
        amount=amount,
        drawn=drawdown.drawn_on.strftime("%d %b %Y"),
        due=due,
    )
    await uow.audit.record(
        ctx,
        action=AuditAction.UPDATE,
        subject_type=FACILITY_SUBJECT,
        subject_id=facility.id,
        summary=summary[:500],
        changes={"drawdown_status": {"from": DrawdownStatus.OUTSTANDING.value, "to": "overdue"}},
    )
    event = await uow.events.append(
        ctx,
        type="facility_drawdown.overdue",
        subject_type=FACILITY_SUBJECT,
        subject_id=facility.id,
        payload={
            "label": copy.BANK_FACILITY_EVENTS["facility_drawdown.overdue"],
            "name": facility.name,
            "kind": facility.kind,
            "drawdown_id": str(drawdown.id),
            "due_on": drawdown.due_on.isoformat(),
            "actor": ActorType.SYSTEM.value,
        },
    )
    await _notify(ctx, uow, facility, drawdown, event)


async def _notify(
    ctx: TenantContext,
    uow: UnitOfWork,
    facility: BankFacility,
    drawdown: FacilityDrawdown,
    event: DomainEvent,
) -> None:
    members = await uow.repo(MemberDirectory).with_permission(FINANCE)
    if not members:
        return
    prefs = await uow.repo(NotificationPreferenceRepository).for_users([m.user_id for m in members])
    kind = NotificationKind.EXPIRY_REMINDER
    amount = fmt(drawdown.amount, drawdown.currency)
    due = drawdown.due_on.strftime("%d %b %Y") if drawdown.due_on else ""
    key = f"facility_drawdown:{drawdown.id}:overdue"
    email_on = get_settings().mailer_provider != "none"
    notifications = uow.repo(NotificationRepository)
    outbox = uow.repo(OutboxRepository)
    for member in members:
        in_app, email = channels_for(prefs.get(member.user_id), kind)
        email = email and email_on
        if not (in_app or email):
            continue
        # --- #571: the texts in this member's own language (ADR 0419), as `notification_rules`.
        with copy_language(member.language):
            text = copy.NOTIFICATION_TEXT[kind.value]
            title = text["title"].format(
                record=facility.name,
                what=copy.BANK_FACILITIES["overdue_what"].format(amount=amount),
                when=copy.BANK_FACILITIES["overdue_when"].format(date=due),
            )[:300]
            detail = copy.BANK_FACILITIES["overdue_detail"].format(
                amount=amount,
                drawn=drawdown.drawn_on.strftime("%d %b %Y"),
                facility=facility.name,
                due=due,
            )
            body = text["body"].format(detail=detail).strip()[:1000] or None
            footer = copy.NOTIFICATIONS["email_footer"]
        row = await notifications.add_once(
            Notification(
                tenant_id=ctx.tenant_id,
                recipient_id=member.user_id,
                kind=kind.value,
                subject_type=FACILITY_SUBJECT,
                subject_id=facility.id,
                title=title,
                body=body,
                source_event_id=event.id,
                dedupe_key=f"{key}:{member.user_id}"[:200],
                in_app=in_app,
                emailed=email,
            )
        )
        if row is None:
            continue
        if email:
            await outbox.enqueue(
                tenant_id=ctx.tenant_id,
                kind=NOTIFICATION_EMAIL_KIND,
                payload={
                    "to": member.email,
                    "subject": title,
                    "body_text": "\n\n".join(p for p in (title, body, footer) if p),
                    "summary": title,
                    "notification_id": str(row.id),
                },
                idempotency_key=f"notification:{row.id}",
                now=row.created_at,
                subject_type=NOTIFICATION_EMAIL_SUBJECT,
                subject_id=row.id,
            )
        if in_app:
            await uow.events.append(
                ctx,
                type="notification.created",
                subject_type="notification",
                subject_id=row.id,
                payload={
                    "notification_id": str(row.id),
                    "kind": row.kind,
                    "title": row.title,
                    "record_type": FACILITY_SUBJECT,
                    "record_id": str(facility.id),
                    "audience_user_ids": [str(member.user_id)],
                },
            )


def register_facility_timers(registry: TimerHandlerRegistry) -> None:
    registry.register(FACILITY_DRAWDOWN_TIMER, handle_drawdown_due)
