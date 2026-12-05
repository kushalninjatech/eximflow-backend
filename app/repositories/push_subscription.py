"""Push subscriptions (tenant-scoped, ADR 0432)."""

from __future__ import annotations

import builtins
import uuid
from collections import defaultdict
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.db.field_encryption import get_field_cipher, is_ciphertext, value_aad
from app.models.push_subscription import PushSubscription
from app.repositories.base import BaseRepository


class PushSubscriptionRepository(BaseRepository[PushSubscription]):
    model = PushSubscription

    async def by_endpoint(self, endpoint: str, *, lock: bool = False) -> PushSubscription | None:
        stmt = select(PushSubscription).where(PushSubscription.endpoint == endpoint)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def add_once(self, row: PushSubscription) -> PushSubscription | None:
        """Insert unless the workspace already has this endpoint; None when it does."""
        values = {
            c.key: getattr(row, c.key)
            for c in PushSubscription.__table__.columns
            if c.key not in ("created_at", "updated_at") and getattr(row, c.key) is not None
        }
        # A Core INSERT does not fire the mapper's before_insert event, so seal the keys here.
        cipher = get_field_cipher()
        for column in ("p256dh", "auth"):
            value = values[column]
            if not is_ciphertext(value):
                aad = value_aad(row.tenant_id, PushSubscription.__tablename__, column)
                values[column] = cipher.encrypt(value, aad=aad)
        stmt = (
            insert(PushSubscription)
            .values(**values)
            .on_conflict_do_nothing(constraint="uq_push_subscriptions_endpoint")
            .returning(PushSubscription.id)
        )
        new_id = (await self.db.execute(stmt)).scalar_one_or_none()
        return None if new_id is None else await self.db.get(PushSubscription, new_id)

    async def flush(self) -> None:
        await self.db.flush()

    async def active_for_users(
        self, user_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[PushSubscription]]:
        """Each user's subscriptions that are still on, oldest first (one query for all users)."""
        if not user_ids:
            return {}
        stmt = (
            select(PushSubscription)
            .where(
                PushSubscription.user_id.in_(list(user_ids)),
                PushSubscription.disabled_at.is_(None),
            )
            .order_by(PushSubscription.created_at, PushSubscription.id)
        )
        found: dict[uuid.UUID, builtins.list[PushSubscription]] = defaultdict(list)
        for row in (await self.db.execute(stmt)).scalars():
            found[row.user_id].append(row)
        return dict(found)

    async def get_locked(self, subscription_id: uuid.UUID) -> PushSubscription | None:
        return await self.get_for_update(subscription_id)
