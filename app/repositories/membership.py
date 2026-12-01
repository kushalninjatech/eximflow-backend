"""Membership data access (tenant-scoped)."""

from __future__ import annotations

import uuid

from sqlalchemy import select

from app.models.membership import Membership
from app.models.user import User
from app.repositories.base import BaseRepository


class MembershipRepository(BaseRepository[Membership]):
    model = Membership

    async def get_by_user(self, user_id: uuid.UUID) -> Membership | None:
        stmt = select(Membership).where(Membership.user_id == user_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def list_with_users(self) -> list[tuple[Membership, User]]:
        stmt = (
            select(Membership, User)
            .join(User, User.id == Membership.user_id)
            .order_by(User.full_name, Membership.id)
        )
        return [(m, u) for m, u in (await self.db.execute(stmt)).all()]

    async def count_owners(self) -> int:
        stmt = select(Membership.id).where(
            Membership.role == "owner", Membership.status == "active"
        )
        return len((await self.db.execute(stmt)).all())
