"""What the "done for you" digest reads (#589, ADR 0459 part 2c): the automatic approvals of a
window, with whether their undo is still open, and whether a slot's digest was already written."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import func, select

from app.models.approval import Approval
from app.models.audit import DomainEvent
from app.models.outbox import OutboxItem
from app.repositories.base import BaseRepository

DIGEST_EVENT = "autonomy.digest_ready"


def _window(since: datetime, until: datetime) -> list[Any]:
    # An automatic approval is decided by a policy, never by a person; an undo keeps it, as
    # `cancelled`. The window is closed at `until`: an item created exactly then belongs to it.
    return [
        Approval.autonomy_policy_id.is_not(None),
        Approval.decided_by.is_(None),
        Approval.created_at > since,
        Approval.created_at <= until,
    ]


class AutonomyDigestRepository(BaseRepository[Approval]):
    model = Approval

    async def window(
        self, since: datetime, until: datetime, *, limit: int, now: datetime
    ) -> tuple[int, list[dict[str, Any]]]:
        """The true total of automatic approvals in `(since, until]` and the newest `limit` of
        them, newest first, as digest items."""
        where = _window(since, until)
        count = select(func.count()).select_from(Approval).where(*where)
        total = int((await self.db.execute(count)).scalar_one())
        if total == 0:
            return 0, []
        stmt = (
            select(Approval, OutboxItem.not_before)
            .outerjoin(OutboxItem, OutboxItem.id == Approval.outbox_item_id)
            .where(*where)
            .order_by(Approval.created_at.desc(), Approval.id.desc())
            .limit(limit)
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

    async def already_written(self, until: datetime) -> bool:
        """Whether the digest ending at `until` already has its event."""
        stmt = (
            select(DomainEvent.id)
            .where(
                DomainEvent.type == DIGEST_EVENT,
                DomainEvent.payload["until"].astext == until.isoformat(),
            )
            .limit(1)
        )
        return (await self.db.execute(stmt)).first() is not None
