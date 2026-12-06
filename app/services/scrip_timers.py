"""Scrip expiry timers (ADR 0377): 60 and 15 days before `expires_on` a scrip with a balance raises a
task for finance and a notification to finance members; on `expires_on` a scrip with a balance
becomes `expired` (the rest lapsed).

Idempotent: each timer is keyed `scrip:<id>:expiry:<n>`; the task and the notifications carry a
key with the expiry date, so a re-delivered timer adds nothing. A timer whose expiry date no
longer matches the scrip's (the date moved), or whose scrip is used up, transferred, already
expired or archived, does nothing.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.core import copy
from app.core.config import get_settings
from app.core.constants import ActorType, AuditAction
from app.core.localization import copy_language
from app.core.logging import get_logger
from app.core.permissions import Permission
from app.core.record_constants import (
    NOTIFICATION_EMAIL_KIND,
    NOTIFICATION_EMAIL_SUBJECT,
    NotificationKind,
)
from app.core.shipment_constants import TaskSource, TaskStatus
from app.core.tenancy import TenantContext
from app.models.audit import DomainEvent
from app.models.notification import Notification
from app.models.scrip import (
    OPEN_SCRIP_STATUSES,
    SCRIP_EXPIRY_TIMER,
    SCRIP_SUBJECT,
    Scrip,
    ScripStatus,
    scrip_timer_key,
)
from app.models.task import Task
from app.packs.registry import get_pack
from app.repositories.identity import TenantRepository
from app.repositories.notification import NotificationPreferenceRepository, NotificationRepository
from app.repositories.records import MemberDirectory
from app.repositories.reliability import OutboxRepository
from app.repositories.scrip import ScripRepository
from app.repositories.shipment import TaskRepository
from app.services.notification_prefs import channels_for
from app.services.payments.money import fmt
from app.services.payments_support import tenant_zone
from app.services.scrip_service import emit_event, short_name, timer_due_at

if TYPE_CHECKING:
    from app.repositories.unit_of_work import UnitOfWork
    from app.services.timer_handlers import TimerHandlerRegistry, TimerJob

log = get_logger("scrips")

# Who is told and who acts: members who can use or transfer a scrip.
FINANCE = Permission.FINANCE_WRITE


async def handle_scrip_expiry(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
    scrips = uow.repo(ScripRepository)
    scrip = await scrips.get_one(job.subject_id, lock=True)
    expected = str(job.payload.get("expires_on", ""))
    try:
        days = int(str(job.payload.get("days_before", "")))
    except ValueError:
        days = -1
    if (
        scrip is None
        or scrip.expires_on.isoformat() != expected
        or days < 0
        or ScripStatus(scrip.status) not in OPEN_SCRIP_STATUSES
        or scrip.balance_amount <= 0
    ):
        log.info("scrip_expiry_stale", timer_id=str(job.id))
        return
    if days == 0:
        await _expire(ctx, uow, scrip)
    else:
        key = f"{job.dedupe_key or scrip_timer_key(scrip.id, days)}:{expected}"
        await _remind(ctx, uow, scrip, days, key)


async def _expire(ctx: TenantContext, uow: UnitOfWork, scrip: Scrip) -> None:
    before = scrip.status
    scrip.status = ScripStatus.EXPIRED.value
    scrip.version += 1
    scrip.updated_by = None
    await uow.repo(ScripRepository).flush()
    await uow.audit.record(
        ctx,
        action=AuditAction.UPDATE,
        subject_type=SCRIP_SUBJECT,
        subject_id=scrip.id,
        summary=copy.SCRIPS["expired"].format(
            number=scrip.number, balance=fmt(scrip.balance_amount, scrip.currency)
        )[:500],
        changes={"status": {"from": before, "to": scrip.status}},
    )
    await emit_event(
        ctx,
        uow.events,
        scrip,
        "scrip.expired",
        expires_on=scrip.expires_on.isoformat(),
        actor=ActorType.SYSTEM.value,
    )


async def _remind(ctx: TenantContext, uow: UnitOfWork, scrip: Scrip, days: int, key: str) -> None:
    tasks = uow.repo(TaskRepository)
    if await tasks.get_by_dedupe_key(key) is not None:
        return
    tenant = await uow.repo(TenantRepository).get(ctx.tenant_id)
    program = get_pack(scrip.pack_code).incentive_program(scrip.programme_code)
    name = short_name(program) if program is not None else scrip.programme_code
    when = scrip.expires_on.strftime("%d %b %Y")
    balance = fmt(scrip.balance_amount, scrip.currency)
    title = copy.SCRIPS["expiring_task"].format(number=scrip.number, programme=name, date=when)
    detail = copy.SCRIPS["expiring_detail"].format(balance=balance, date=when, days=days)
    # A task for finance (the team, not a person): it lives on the scrip, which only members
    # with finance access can open.
    task = await tasks.add(
        Task(
            tenant_id=ctx.tenant_id,
            record_type=SCRIP_SUBJECT,
            record_id=scrip.id,
            subject_type=SCRIP_SUBJECT,
            subject_id=scrip.id,
            title=title[:300],
            detail=detail,
            status=TaskStatus.OPEN.value,
            # Due when the scrip lapses: local midnight on the expiry date, as the expiry timer.
            due_at=timer_due_at(scrip.expires_on, 0, tenant_zone(tenant)),
            source=TaskSource.TIMER.value,
            dedupe_key=key[:200],
        )
    )
    await uow.audit.record(
        ctx, action=AuditAction.CREATE, subject_type="task", subject_id=task.id, summary=title
    )
    event = await uow.events.append(
        ctx,
        type="scrip.expiring",
        subject_type=SCRIP_SUBJECT,
        subject_id=scrip.id,
        payload={
            "label": copy.SCRIP_EVENTS["scrip.expiring"],
            "task_id": str(task.id),
            "number": scrip.number,
            "programme_code": scrip.programme_code,
            "status": scrip.status,
            "expires_on": scrip.expires_on.isoformat(),
            "days_left": days,
            "actor": ActorType.SYSTEM.value,
        },
    )
    await _notify(ctx, uow, scrip, event, days, key, f"{name} {scrip.number}", balance)


async def _notify(
    ctx: TenantContext,
    uow: UnitOfWork,
    scrip: Scrip,
    event: DomainEvent,
    days: int,
    key: str,
    record: str,
    balance: str,
) -> None:
    """The expiry notification to every finance member (ADR 0076's kind `expiry_reminder`, its
    texts and each member's channel preferences; email through the outbox)."""
    members = await uow.repo(MemberDirectory).with_permission(FINANCE)
    if not members:
        return
    prefs = await uow.repo(NotificationPreferenceRepository).for_users([m.user_id for m in members])
    kind = NotificationKind.EXPIRY_REMINDER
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
            when = copy.EXPIRY_WHEN["expiring"].format(days=days, date=scrip.expires_on.isoformat())
            what = copy.SCRIPS["expiring_notification_what"].format(number=scrip.number)
            title = text["title"].format(record=record, what=what, when=when).strip()[:300]
            detail = copy.SCRIPS["expiring_detail"].format(
                balance=balance, date=scrip.expires_on.strftime("%d %b %Y"), days=days
            )
            body = text["body"].format(detail=detail).strip()[:1000] or None
            footer = copy.NOTIFICATIONS["email_footer"]
        row = await notifications.add_once(
            Notification(
                tenant_id=ctx.tenant_id,
                recipient_id=member.user_id,
                kind=kind.value,
                subject_type=SCRIP_SUBJECT,
                subject_id=scrip.id,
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
                    "record_type": SCRIP_SUBJECT,
                    "record_id": str(scrip.id),
                    "audience_user_ids": [str(member.user_id)],
                },
            )


def register_scrip_timers(registry: TimerHandlerRegistry) -> None:
    registry.register(SCRIP_EXPIRY_TIMER, handle_scrip_expiry)
