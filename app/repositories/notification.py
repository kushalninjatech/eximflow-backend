"""Notifications and notification preferences (tenant-scoped)."""

from __future__ import annotations

import builtins
import uuid
from datetime import datetime

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert

from app.models.notification import Notification, NotificationPreference
from app.repositories.base import BaseRepository


class NotificationRepository(BaseRepository[Notification]):
    model = Notification

    async def add_once(self, row: Notification) -> Notification | None:
        """Insert unless a notification with the same dedupe key exists; None when it did."""
        values = {
            c.key: getattr(row, c.key)
            for c in Notification.__table__.columns
            if c.key not in ("created_at", "updated_at") and getattr(row, c.key) is not None
        }
        stmt = (
            insert(Notification)
            .values(**values)
            .on_conflict_do_nothing(constraint="uq_notifications_dedupe_key")
            .returning(Notification.id)
        )
        new_id = (await self.db.execute(stmt)).scalar_one_or_none()
        if new_id is None:
            return None
        return await self.db.get(Notification, new_id)

    async def get_for(
        self, notification_id: uuid.UUID, recipient_id: uuid.UUID
    ) -> Notification | None:
        stmt = select(Notification).where(
            Notification.id == notification_id, Notification.recipient_id == recipient_id
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def for_recipient(
        self,
        recipient_id: uuid.UUID,
        *,
        unread: bool | None,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[Notification], str | None]:
        stmt = select(Notification).where(
            Notification.recipient_id == recipient_id, Notification.in_app.is_(True)
        )
        if unread is True:
            stmt = stmt.where(Notification.read_at.is_(None))
        elif unread is False:
            stmt = stmt.where(Notification.read_at.is_not(None))
        return await self.page(
            stmt,
            sort=[Notification.created_at, Notification.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    async def unread_count(self, recipient_id: uuid.UUID) -> int:
        stmt = (
            select(func.count())
            .select_from(Notification)
            .where(
                Notification.recipient_id == recipient_id,
                Notification.in_app.is_(True),
                Notification.read_at.is_(None),
            )
        )
        return int((await self.db.execute(stmt)).scalar_one())

    async def mark_all_read(self, recipient_id: uuid.UUID, *, now: datetime) -> int:
        stmt = (
            update(Notification)
            .where(Notification.recipient_id == recipient_id, Notification.read_at.is_(None))
            .values(read_at=now)
            .returning(Notification.id)
        )
        return len((await self.db.execute(stmt)).all())

    async def unread_since(
        self, recipient_id: uuid.UUID, *, since: datetime, limit: int
    ) -> builtins.list[Notification]:
        """For the daily digest: unread in-app notifications created after `since`."""
        stmt = (
            select(Notification)
            .where(
                Notification.recipient_id == recipient_id,
                Notification.in_app.is_(True),
                Notification.read_at.is_(None),
                Notification.created_at >= since,
            )
            .order_by(Notification.created_at.desc(), Notification.id)
            .limit(limit)
        )
        return list((await self.db.execute(stmt)).scalars())


class NotificationPreferenceRepository(BaseRepository[NotificationPreference]):
    model = NotificationPreference

    async def for_user(
        self, user_id: uuid.UUID, *, lock: bool = False
    ) -> NotificationPreference | None:
        stmt = select(NotificationPreference).where(NotificationPreference.user_id == user_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def for_users(
        self, user_ids: builtins.list[uuid.UUID]
    ) -> dict[uuid.UUID, NotificationPreference]:
        if not user_ids:
            return {}
        stmt = select(NotificationPreference).where(NotificationPreference.user_id.in_(user_ids))
        return {p.user_id: p for p in (await self.db.execute(stmt)).scalars()}
