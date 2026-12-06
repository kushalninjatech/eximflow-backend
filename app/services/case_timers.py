"""Case response deadlines (BM-168): one timer per active case fires at `due_at`; if the case is
still unresolved the owner gets one deadline alert (the notification kind `expiry_reminder`, its
texts and the member's channel preferences; email through the outbox) and a `case.overdue` event
lands on the case.

Idempotent: the timer's dedupe key names the case and its due time, so a moved deadline arms a new
timer and cancels the stale one; the alert carries a key naming the case and due time, so a
re-delivered timer adds nothing; a case that was resolved, archived or whose `due_at` moved since
the timer was armed does nothing.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core import copy
from app.core.config import get_settings
from app.core.constants import (
    CASE_ACTIVE_STATUSES,
    CASE_OVERDUE_TIMER,
    CASE_SUBJECT,
    ActorType,
    CaseStatus,
    TimerStatus,
)
from app.core.localization import copy_language
from app.core.logging import get_logger
from app.core.record_constants import (
    NOTIFICATION_EMAIL_KIND,
    NOTIFICATION_EMAIL_SUBJECT,
    NotificationKind,
)
from app.core.tenancy import TenantContext
from app.models.case import Case
from app.models.notification import Notification
from app.repositories.case import CaseRepository
from app.repositories.notification import NotificationPreferenceRepository, NotificationRepository
from app.repositories.records import MemberDirectory
from app.repositories.reliability import OutboxRepository, TimerRepository
from app.services.notification_prefs import channels_for

if TYPE_CHECKING:
    from app.repositories.unit_of_work import UnitOfWork
    from app.services.timer_handlers import TimerHandlerRegistry, TimerJob

log = get_logger("cases")


def is_overdue(status: str, due_at: datetime | None, now: datetime) -> bool:
    return due_at is not None and due_at < now and CaseStatus(status) in CASE_ACTIVE_STATUSES


def timer_key(case_id: uuid.UUID, due_at: datetime) -> str:
    return f"case:{case_id}:overdue:{due_at.isoformat()}"


async def sync_overdue_timer(timers: TimerRepository, case: Case) -> None:
    """Arm the timer for the case's current deadline; cancel any other pending one."""
    wanted = (
        timer_key(case.id, case.due_at)
        if case.due_at is not None
        and case.archived_at is None
        and CaseStatus(case.status) in CASE_ACTIVE_STATUSES
        else None
    )
    for timer in await timers.pending_for_subject(CASE_SUBJECT, case.id):
        if timer.kind == CASE_OVERDUE_TIMER and timer.dedupe_key != wanted:
            timer.status = TimerStatus.CANCELLED.value
    await timers.flush()
    if wanted is None or case.due_at is None:
        return
    await timers.schedule(
        tenant_id=case.tenant_id,
        kind=CASE_OVERDUE_TIMER,
        subject_type=CASE_SUBJECT,
        subject_id=case.id,
        due_at=case.due_at,
        payload={"due_at": case.due_at.isoformat()},
        dedupe_key=wanted,
        rearm=True,
    )


async def handle_case_overdue(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
    case = await uow.repo(CaseRepository).get_one(job.subject_id)
    expected = str(job.payload.get("due_at", ""))
    if (
        case is None
        or case.archived_at is not None
        or case.due_at is None
        or case.due_at.isoformat() != expected
        or CaseStatus(case.status) not in CASE_ACTIVE_STATUSES
    ):
        log.info("case_overdue_stale", timer_id=str(job.id))
        return
    event = await uow.events.append(
        ctx,
        type="case.overdue",
        subject_type=CASE_SUBJECT,
        subject_id=case.id,
        payload={
            "label": copy.CASE_EVENTS["case.overdue"],
            "ref": case.ref,
            "status": case.status,
            "priority": case.priority,
            "due_at": case.due_at.isoformat(),
            "owner_id": str(case.owner_id) if case.owner_id else None,
            "actor": ActorType.SYSTEM.value,
        },
    )
    if case.owner_id is None:
        return
    member = (await uow.repo(MemberDirectory).by_ids([case.owner_id])).get(case.owner_id)
    if member is None:
        return
    prefs = await uow.repo(NotificationPreferenceRepository).for_users([member.user_id])
    kind = NotificationKind.EXPIRY_REMINDER
    in_app, email = channels_for(prefs.get(member.user_id), kind)
    email = email and get_settings().mailer_provider != "none"
    if not (in_app or email):
        return
    tz_name, _country = await uow.repo(CaseRepository).locale(ctx.tenant_id)
    try:
        zone = ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError):
        zone = ZoneInfo("UTC")
    due = case.due_at.astimezone(zone).strftime("%d %b %Y %H:%M %Z")
    # --- #571: the texts in the owner's own language (ADR 0419), as `notification_rules`.
    with copy_language(member.language):
        text = copy.NOTIFICATION_TEXT[kind.value]
        title = text["title"].format(
            record=case.ref,
            what=copy.CASES["overdue_what"].format(subject=case.subject),
            when=copy.CASES["overdue_when"].format(date=due),
        )[:300]
        body = text["body"].format(
            detail=copy.CASES["overdue_detail"].format(ref=case.ref, date=due)
        )
        footer = copy.NOTIFICATIONS["email_footer"]
    row = await uow.repo(NotificationRepository).add_once(
        Notification(
            tenant_id=ctx.tenant_id,
            recipient_id=member.user_id,
            kind=kind.value,
            subject_type=CASE_SUBJECT,
            subject_id=case.id,
            title=title,
            body=body.strip()[:1000] or None,
            source_event_id=event.id,
            dedupe_key=f"{timer_key(case.id, case.due_at)}:{member.user_id}"[:200],
            in_app=in_app,
            emailed=email,
        )
    )
    if row is None:
        return
    if email:
        await uow.repo(OutboxRepository).enqueue(
            tenant_id=ctx.tenant_id,
            kind=NOTIFICATION_EMAIL_KIND,
            payload={
                "to": member.email,
                "subject": title,
                "body_text": "\n\n".join(p for p in (title, row.body, footer) if p),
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
                "record_type": CASE_SUBJECT,
                "record_id": str(case.id),
                "audience_user_ids": [str(member.user_id)],
            },
        )


def register_case_timers(registry: TimerHandlerRegistry) -> None:
    registry.register(CASE_OVERDUE_TIMER, handle_case_overdue)
