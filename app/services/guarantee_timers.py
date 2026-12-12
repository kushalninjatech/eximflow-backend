"""Bank guarantee deadlines (#284): one timer kind with a threshold in its payload.

- `expiry_30` and `expiry_7`: 30 and 7 days before the expiry date, every finance member gets a
  deadline alert (the notification kind `expiry_reminder`, its texts and each member's channel
  preferences; email through the outbox).
- `claim_end`: the day the claim period ends (the expiry date itself without a claim period), the
  same alert.
- `lapse`: the day after the last claim day, a guarantee still in force (or part-paid, `claimed`
  with an amount outstanding) becomes `expired`.

Idempotent: a guarantee no longer in force, or whose dates moved since the timer was armed, makes
the handler a no-op; an alert carries a key naming the guarantee, threshold and day, so a
re-delivered timer adds neither a second event nor a second notification.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import TYPE_CHECKING

from app.core import copy
from app.core.config import get_settings
from app.core.constants import ActorType, AuditAction
from app.core.localization import copy_language
from app.core.logging import get_logger
from app.core.money_constants import (
    GUARANTEE_DEADLINE_TIMER,
    GUARANTEE_SUBJECT,
    GuaranteeDeadline,
    GuaranteeStatus,
    guarantee_timer_key,
)
from app.core.permissions import Permission
from app.core.record_constants import (
    NOTIFICATION_EMAIL_KIND,
    NOTIFICATION_EMAIL_SUBJECT,
    NotificationKind,
)
from app.core.tenancy import TenantContext
from app.models.audit import DomainEvent
from app.models.bank_guarantee import BankGuarantee
from app.models.notification import Notification
from app.repositories.bank_guarantee import BankGuaranteeRepository
from app.repositories.identity import TenantRepository
from app.repositories.notification import NotificationPreferenceRepository, NotificationRepository
from app.repositories.records import MemberDirectory
from app.repositories.reliability import OutboxRepository, TimerRepository
from app.services.bank_guarantee_service import (
    deadline_dates,
    label_of,
    outstanding_amount,
    times_out,
)
from app.services.notification_prefs import channels_for
from app.services.payments.money import fmt
from app.services.payments_support import tenant_today

if TYPE_CHECKING:
    from app.repositories.unit_of_work import UnitOfWork
    from app.services.timer_handlers import TimerHandlerRegistry, TimerJob

log = get_logger("bank_guarantees")

# Who is told: members who may read finance data (guarantees are finance-only).
FINANCE = Permission.FINANCE_READ
SUBJECT = GUARANTEE_SUBJECT


async def handle_deadline(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
    guarantees = uow.repo(BankGuaranteeRepository)
    g = await guarantees.get_one(job.subject_id, lock=True)
    try:
        threshold = GuaranteeDeadline(str(job.payload.get("threshold", "")))
    except ValueError:
        log.info("bank_guarantee_deadline_stale", timer_id=str(job.id))
        return
    on = str(job.payload.get("on", ""))
    if g is None:
        log.info("bank_guarantee_deadline_stale", timer_id=str(job.id))
        return
    history = (await guarantees.events([g.id])).get(g.id, [])
    if not times_out(GuaranteeStatus(g.status), outstanding_amount(g.amount, history)):
        log.info("bank_guarantee_deadline_stale", timer_id=str(job.id))
        return
    if deadline_dates(g.expiry_date, g.claim_period_end)[threshold].isoformat() != on:
        log.info("bank_guarantee_deadline_stale", timer_id=str(job.id))
        return
    if threshold == GuaranteeDeadline.LAPSE:
        await _lapse(ctx, uow, g)
    else:
        await _alert(ctx, uow, g, threshold, date.fromisoformat(on))


async def _lapse(ctx: TenantContext, uow: UnitOfWork, g: BankGuarantee) -> None:
    before = g.status
    g.status = GuaranteeStatus.EXPIRED.value
    g.version += 1
    g.updated_by = None
    await uow.repo(BankGuaranteeRepository).flush()
    await uow.repo(TimerRepository).cancel_for_subject(SUBJECT, g.id)
    last = max(g.expiry_date, g.claim_period_end or g.expiry_date)
    await uow.audit.record(
        ctx,
        action=AuditAction.UPDATE,
        subject_type=SUBJECT,
        subject_id=g.id,
        summary=copy.BANK_GUARANTEES["expired"].format(label=label_of(g), date=_date(last))[:500],
        changes={"status": {"from": before, "to": g.status}},
    )
    await uow.events.append(
        ctx,
        type="bank_guarantee.expired",
        subject_type=SUBJECT,
        subject_id=g.id,
        payload={
            "label": copy.BANK_GUARANTEE_EVENTS["bank_guarantee.expired"],
            "ref": label_of(g),
            "direction": g.direction,
            "actor": ActorType.SYSTEM.value,
        },
    )


def _date(value: date) -> str:
    return value.strftime("%d %b %Y")


async def _alert(
    ctx: TenantContext,
    uow: UnitOfWork,
    g: BankGuarantee,
    threshold: GuaranteeDeadline,
    on: date,
) -> None:
    key = guarantee_timer_key(g.id, threshold.value, on.isoformat())
    if await uow.repo(BankGuaranteeRepository).deadline_recorded(g.id, key):
        return
    amount = fmt(g.amount, g.currency)
    label = label_of(g)
    today = tenant_today(await uow.repo(TenantRepository).get(ctx.tenant_id))

    def texts() -> tuple[str, str]:
        # Rendered per recipient (#571), so it runs inside that member's `copy_language`.
        if threshold == GuaranteeDeadline.CLAIM_END:
            return (
                copy.BANK_GUARANTEES["when_claim_end"].format(date=_date(on)),
                copy.BANK_GUARANTEES["detail_claim_end"].format(
                    amount=amount, label=label, date=_date(on)
                ),
            )
        return (
            copy.BANK_GUARANTEES["when_expiry"].format(
                date=_date(g.expiry_date), days=(g.expiry_date - today).days
            ),
            copy.BANK_GUARANTEES["detail_expiry"].format(
                amount=amount, label=label, date=_date(g.expiry_date)
            ),
        )

    event = await uow.events.append(
        ctx,
        type="bank_guarantee.deadline",
        subject_type=SUBJECT,
        subject_id=g.id,
        payload={
            "label": copy.BANK_GUARANTEE_EVENTS["bank_guarantee.deadline"],
            "ref": label,
            "direction": g.direction,
            "threshold": threshold.value,
            "on": on.isoformat(),
            "key": key,
            "actor": ActorType.SYSTEM.value,
        },
    )
    await _notify(ctx, uow, g, event, key=key, what=amount, texts=texts)


async def _notify(
    ctx: TenantContext,
    uow: UnitOfWork,
    g: BankGuarantee,
    event: DomainEvent,
    *,
    key: str,
    what: str,
    texts: Callable[[], tuple[str, str]],
) -> None:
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
            when, detail = texts()
            title = text["title"].format(
                record=label_of(g),
                what=copy.BANK_GUARANTEES["what"].format(amount=what),
                when=when,
            )[:300]
            body = text["body"].format(detail=detail).strip()[:1000] or None
            footer = copy.NOTIFICATIONS["email_footer"]
        row = await notifications.add_once(
            Notification(
                tenant_id=ctx.tenant_id,
                recipient_id=member.user_id,
                kind=kind.value,
                subject_type=SUBJECT,
                subject_id=g.id,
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
                    "record_type": SUBJECT,
                    "record_id": str(g.id),
                    "audience_user_ids": [str(member.user_id)],
                },
            )


def register_guarantee_timers(registry: TimerHandlerRegistry) -> None:
    registry.register(GUARANTEE_DEADLINE_TIMER, handle_deadline)
