"""What the "done for you" digest reads (#589, ADR 0459 part 2c): the automatic approvals of a
window, with whether their undo is still open, and whether a slot's digest was already written."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.models.approval import Approval
from app.models.audit import DomainEvent
from app.models.outbox import OutboxItem, Timer
from app.repositories.base import BaseRepository
from app.repositories.reliability import TimerRepository

DIGEST_EVENT = "autonomy.digest_ready"
DIGEST_SUBJECT = "autonomy_digest"


def _window(since: datetime, until: datetime) -> list[Any]:
    # An automatic approval is decided by a policy, never by a person; an undo keeps it, as
    # `cancelled`. The window is closed at `until`: an item decided exactly then belongs to it.
    return [
        Approval.autonomy_policy_id.is_not(None),
        Approval.decided_by.is_(None),
        Approval.decided_at > since,
        Approval.decided_at <= until,
    ]


class AutonomyDigestRepository(BaseRepository[Approval]):
    model = Approval

    async def window(
        self, since: datetime, until: datetime, *, limit: int, now: datetime
    ) -> tuple[int, list[dict[str, Any]]]:
        """The true total of automatic approvals in `(since, until]` and the newest `limit` of
        them, newest first, as digest items."""
        where = _window(since, until)
        # The digest covers the whole workspace, whoever's session reads it (#631).
        count = (
            select(func.count())
            .select_from(Approval)
            .where(*where)
            .execution_options(entity_scope=False)
        )
        total = int((await self.db.execute(count)).scalar_one())
        if total == 0:
            return 0, []
        stmt = (
            select(Approval, OutboxItem.not_before)
            .outerjoin(OutboxItem, OutboxItem.id == Approval.outbox_item_id)
            .where(*where)
            .order_by(Approval.decided_at.desc(), Approval.id.desc())
            .limit(limit)
            .execution_options(entity_scope=False)
        )
        items = [
            {
                "approval_id": str(approval.id),
                "outbox_item_id": str(approval.outbox_item_id) if approval.outbox_item_id else None,
                "automation": approval.automation,
                "action_type": approval.action_type,
                "summary": approval.summary,
                "status": approval.status,
                "undo_open": not_before is not None and not_before > now,
                "created_at": approval.created_at.isoformat(),
            }
            for approval, not_before in (await self.db.execute(stmt)).all()
        ]
        return total, items

    async def already_written(self, tenant_id: uuid.UUID, until: datetime) -> bool:
        """Whether the digest ending at `until` already has its event."""
        stmt = (
            select(DomainEvent.id)
            .where(
                DomainEvent.subject_type == DIGEST_SUBJECT,
                DomainEvent.subject_id == tenant_id,
                DomainEvent.type == DIGEST_EVENT,
                DomainEvent.payload["until"].astext == until.isoformat(),
            )
            .limit(1)
        )
        return (await self.db.execute(stmt)).first() is not None

    async def schedule_once(
        self,
        *,
        tenant_id: uuid.UUID,
        kind: str,
        due_at: datetime,
        since: datetime,
        dedupe_key: str,
    ) -> None:
        """Schedule the slot's timer unless it exists (a pending one keeps its original `since`).
        Two first actions of a slot can race on the unique dedupe key: the loser's insert fails
        inside a savepoint and is dropped, so the automatic run itself is never rolled back."""
        timers = TimerRepository(self.db)
        found = await self.db.execute(select(Timer.id).where(Timer.dedupe_key == dedupe_key))
        if found.first() is not None:
            return
        try:
            async with self.db.begin_nested():
                await timers.schedule(
                    tenant_id=tenant_id,
                    kind=kind,
                    subject_type=DIGEST_SUBJECT,
                    subject_id=tenant_id,
                    due_at=due_at,
                    payload={"since": since.isoformat()},
                    dedupe_key=dedupe_key,
                )
        except IntegrityError:
            return
