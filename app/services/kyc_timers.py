"""KYC file expiry reminders (ADR 0131): a timer per reminder day raises a task on the party and a
`party_kyc.expiring|expired` event, which notifies the members who keep master data.

Idempotent: the task carries the timer's dedupe key, so a re-delivered timer adds nothing; a
reminder for an archived file, a file of an archived or merged party, or one whose expiry date
changed since it was scheduled does nothing."""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from typing import TYPE_CHECKING

from app.core import copy
from app.core.constants import ActorType, AuditAction
from app.core.logging import get_logger
from app.core.masters_constants import KYC_EXPIRY_TIMER
from app.core.shipment_constants import TaskSource, TaskStatus
from app.core.subjects import SubjectType
from app.core.tenancy import TenantContext
from app.models.task import Task
from app.repositories.party import PartyRepository
from app.repositories.party_kyc import PartyKycRepository
from app.repositories.shipment import TaskRepository

if TYPE_CHECKING:
    from app.repositories.unit_of_work import UnitOfWork
    from app.services.timer_handlers import TimerJob

log = get_logger("kyc")
KYC_SUBJECT = "party_kyc_document"


async def handle_kyc_expiry(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
    row = await uow.repo(PartyKycRepository).get_live(job.subject_id)
    expires_on = str(job.payload.get("expires_on", ""))
    if row is None or row.expires_on is None or row.expires_on.isoformat() != expires_on:
        log.info("kyc_reminder_stale", timer_id=str(job.id))
        return
    party = await uow.repo(PartyRepository).get(row.party_id)
    if party is None or party.archived_at is not None:
        log.info("kyc_reminder_party_gone", timer_id=str(job.id))
        return
    offset = job.payload.get("offset")
    key = job.dedupe_key or f"{KYC_EXPIRY_TIMER}:{row.id}:{expires_on}:{offset}"
    tasks = uow.repo(TaskRepository)
    if await tasks.get_by_dedupe_key(key) is not None:
        return
    days_left = (row.expires_on - job.due_at.date()).days
    kind = copy.KYC_KIND_LABELS.get(row.kind, row.kind)
    template = "expired_task" if days_left < 0 else "expiring_task"
    title = copy.KYC[template].format(
        party=party.display_name or party.legal_name, kind=kind, date=_date(row.expires_on)
    )
    task = await tasks.add(
        Task(
            tenant_id=ctx.tenant_id,
            # The task lives on the party (its page and Files and KYC tab show it, ADR 0075).
            record_type=SubjectType.PARTY.value,
            record_id=party.id,
            subject_type=KYC_SUBJECT,
            subject_id=row.id,
            title=title[:300],
            detail=copy.KYC["expiring_detail"],
            status=TaskStatus.OPEN.value,
            due_at=datetime.combine(row.expires_on, time(0), tzinfo=UTC),
            source=TaskSource.TIMER.value,
            dedupe_key=key,
        )
    )
    await uow.audit.record(
        ctx, action=AuditAction.CREATE, subject_type="task", subject_id=task.id, summary=title[:500]
    )
    await uow.events.append(
        ctx,
        type="party_kyc.expired" if days_left < 0 else "party_kyc.expiring",
        subject_type=KYC_SUBJECT,
        subject_id=row.id,
        payload={
            "task_id": str(task.id),
            "party_id": str(party.id),
            "kind": row.kind,
            "label": kind,
            "valid_to": row.expires_on.isoformat(),
            "days_left": days_left,
            "offset": offset,
            "detail": copy.KYC["expiring_detail"],
            "actor": ActorType.SYSTEM.value,
        },
    )


def _date(value: date) -> str:
    return value.strftime("%d %b %Y")
